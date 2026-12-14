"""Source-frozen assessment over the existing slope library and assessment store.

Identity, evidence adoption, numerical calculations and proposed judgment are
separate operations. No live monitoring or external-event inference runs here.

当前页面研判主线：sources 取资料，create 冻结案例，evaluate 执行规则辅助
研判，review 记录人工复核；staleness 检查来源变化。
模型研判在 assessment_agent，确定性计算在 assessment_calculations；本模块
依赖 standard_assessment 的存储和版本契约，因此该包仍属于当前依赖。
"""
from __future__ import annotations

import copy
from collections import defaultdict
from datetime import datetime, timezone
import logging
import threading
import uuid

from ..library import slope_library
from ..standard_assessment.contract import VersionConflict, encoded, identity
from ..standard_assessment.store import HybridAssessmentStore
from ..core.storage import read_json, write_json
from .evidence_freshness import EvidenceChecks, requirements
from .evidence_binding import (
    archive_slots, bind_parameters, canonical_part, local_observation, parameter, part_of, target_use,
    excluded_reason, same_target, subject_id, is_special,
)
from .evidence_contract import (
    PROTOCOL_VERSION,
    SCENARIOS,
    assessment_period,
    has_unresolved_calculation,
    is_v2,
    normalize_fact_scope,
    review_items,
    check_reference_scope,
)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(label + "不能为空")
    return value.strip()


def _scope(body, slope_id):
    period = assessment_period(body.get("time"))
    scenario = _text(body.get("scenario"), "评价工况")
    if scenario not in SCENARIOS:
        raise ValueError("请选择有效的评价工况")
    subject = {"canonical_object_id": slope_id, "part_raw": canonical_part(body.get("part_raw", ""))}
    if body.get("subject_id"):
        subject["subject_id"] = _text(body["subject_id"], "局部对象编号")
    elif subject["part_raw"]:
        raise ValueError("所选证据的部位或对象缺少已采用的局部编号")
    return {"subject": subject,
            "time": period, "scenario": {"code": scenario}}


def _require_known_scenario(case):
    if case["packet"].get("scope", {}).get("scenario", {}).get("code") in {"unknown", "other"}:
        raise ValueError("工况待核对：证据已保存，请核对工况并建立新评价后再开始研判")


class HybridAssessment:
    def __init__(self, paths, *, runner=None):
        self.paths = paths
        self.store = HybridAssessmentStore(paths.output_dir / "assessment-workspace/assessment.sqlite")
        self.runner = runner

    def sources(self, slope_id):
        """Read-only display hints stay outside the source hash and frozen packet."""
        from .assessment_rule_library import catalog
        from .assessment_suggestions import scope_hint, suggest
        from .special_inputs import material_input

        with EvidenceChecks(self.paths) as checks:
            selection = self._selection(slope_id, checks=checks)
            records = checks.sources(slope_id).records.values()
            selection["excluded_records"] = [
                {"field": r["field_label"], "value": r["raw_value"], "unit": r.get("unit"),
                 "reason": "；".join(r["issues"]) if r.get("issues") else
                           ("拟设计内容仅供查阅，不能替代实况" if r["field_code"] == "design_note" or
                            r["fact_scope"].get("stage") == "design" else "未形成可用于研判的档案属性")}
                for r in records if not r.get("assessment_eligible") and r.get("collection_kind") == "attribute"]
        rows = selection["evidence"]
        parts = defaultdict(list)
        for row in rows:
            row["scope_hint"] = scope_hint(row)
            row["part_raw"] = row.get("subject_path") or part_of(row["fact_scope"])
            row["local_observation"] = local_observation(row)
            row["excluded_reason"] = excluded_reason(row)
            if row["excluded_reason"]:
                row["admissible"] = False
            row["parameter"] = parameter(row)
            row["material_input"] = material_input(row) if row["admissible"] else None
            if subject_id(row):
                parts[subject_id(row)].append(row)
        try:
            rules = catalog(self.paths)["entries"] if rows else []
        except (OSError, ValueError, KeyError):
            logging.getLogger(__name__).warning("读取研判建议所需的规则失败", exc_info=True)
            rules = []
        selection["suggestions"] = suggest(rows, rules)
        selection["parts"] = []
        for _, group in sorted(parts.items()):
            sid = subject_id(group[0])
            part = next((r["part_raw"] for r in group if r["part_raw"]), "")
            selection["parts"].append({
                "part_raw": part, "subject_id": sid,
                "suggestions": suggest(group, rules, part_raw=part, target_id=sid),
                "parameters": {r["evidence_id"]: p for r in group
                               if (p := parameter(r, part_raw=part, target_id=sid))},
            })
        return selection

    def field_report(self, slope_id):
        from ..library.field_report import project

        detail = slope_library.detail(self.paths, slope_id=slope_id)
        return project(detail, self._selection(slope_id, detail=detail))

    def _selection(self, slope_id, *, detail=None, checks=None):
        """One verified adopted value per archive record. Excerpts stay attached."""
        if checks is None:
            with EvidenceChecks(self.paths) as checks:
                return self._selection(slope_id, detail=detail, checks=checks)
        latest = checks.sources(slope_id, detail)
        detail = latest.detail
        rows = list(latest.adopted.values())
        return {"slope": detail["slope"], "identity": detail["identity"],
                "evidence": rows, "selection_version": identity("source_selection_",
                    {"identity": detail["identity"], "rows": rows})}

    def create(self, body):
        with EvidenceChecks(self.paths) as checks:
            return self._create(body, checks)

    def _create(self, body, checks):
        from .assessment_calculations import methods, prepare_rule_inputs
        from .assessment_conditions import get_policy, SCREENING_RULE_IDS
        from .assessment_agent import validate_packet
        slope_id = _text(body.get("slope_id"), "边坡")
        actor, reason = _text(body.get("actor"), "核对人"), _text(body.get("reason"), "核对说明")
        if body.get("evidence_reviewed") is not True:
            raise ValueError("请先核对所选证据的来源、对象和评价时段")
        current = self._selection(slope_id, checks=checks)
        if body.get("selection_version") != current["selection_version"]:
            raise VersionConflict("资料或归属已变化，请刷新后核对")
        selected = body.get("evidence_ids")
        if not isinstance(selected, list) or not selected or len(selected) != len(set(selected)):
            raise ValueError("请选择至少一项已采用的档案证据，不能重复选择")
        available = {e["evidence_id"]: e for e in current["evidence"]}
        scope = _scope(body, slope_id)
        if sid := scope["subject"].get("subject_id"):
            group = [r for r in available.values() if subject_id(r) == sid]
            if not group:
                raise ValueError("该局部对象不属于本处已采用档案")
            scope["subject"]["part_raw"] = group[0]["subject_path"]
            scope["subject"]["kind"] = group[0]["subject_kind"]
        evidence = []
        for eid in selected:
            row = copy.deepcopy(available.get(eid))
            if not row:
                raise ValueError("只能选择本坡可核验的已采用属性，请先在资料库保存")
            if row["source_kind"] == "document_excerpt":
                if row["page"] > len(checks.document(row["source_hash"])):
                    raise ValueError("原页定位超出文件范围")
            row["fact_scope"] = normalize_fact_scope(row["fact_scope"], object_id=slope_id)
            if reason_blocked := excluded_reason(row):
                raise ValueError(reason_blocked)
            row["scope_use"] = target_use(row, scope)
            row["case_selection_review"] = {"actor": actor, "reason": reason, "at": now()}
            evidence.append(row)
        stages = {r["fact_scope"].get("stage") for r in evidence}
        if len(stages) == 1:
            scope["stage"] = stages.pop()
        for row in evidence:
            check_reference_scope(row, {"scope": scope, "protocol_version": PROTOCOL_VERSION})
        refs = body.get("rule_refs")
        if not isinstance(refs, list) or not refs:
            raise ValueError("请选择本次使用的规则")
        rules = []
        for ref in refs:
            rule = checks.rule(ref["id"])
            if rule["revision"] != ref["revision"]:
                raise VersionConflict("规则已更新，请重新核对")
            if rule.get("parameter_error"):
                raise ValueError("规则参数需要核对：" + rule["parameter_error"])
            if (rule.get("mode") == "disabled" or rule.get("source_status") == "unavailable"
                    or rule.get("stale") or rule.get("source_stale")):
                raise ValueError("规则已停用或来源变化，需先核对：" + rule["title"])
            if rule.get("kind") == "incomplete":
                raise ValueError("本项只有流程说明，没有判据，不能作为研判输入：" + rule["title"])
            if rule.get("method_id") and not archive_slots(rule) and not is_special(rule):
                raise ValueError("该方法缺少逐参数的档案依据，仅可独立试算：" + rule["title"])
            if rule.get("kind") != "incomplete" and rule.get("mode") not in {"context", "trial"}:
                raise ValueError("规则尚未选定用于上下文或试算：" + rule["title"])
            rules.append({**rule, "rule_id": rule["id"]})
        if len({r["rule_id"] for r in rules}) != len(rules):
            raise ValueError("规则不能重复选择")
        if any(get_policy(r) for r in rules):
            selected_ids = {r["rule_id"] for r in rules}
            for rid in SCREENING_RULE_IDS:
                if rid in selected_ids:
                    continue
                rule = checks.rule(rid)
                if (rule.get("mode") not in {"context", "trial"} or rule.get("kind") != "qualitative"
                        or rule.get("source_status") == "unavailable" or rule.get("stale") or rule.get("source_stale")):
                    raise ValueError("低风险前置中高风险规则不可用，请先核对：" + rule["title"])
                rules.append({**rule, "rule_id": rule["id"], "auto_included": True,
                              "auto_included_reason": "低风险条款要求先核查中高风险"})
        for rule in rules:
            policy = get_policy(rule)
            if policy:
                rule["evaluation_policy"] = policy
        requests = copy.deepcopy(body.get("calculation_requests", []))
        if not isinstance(requests, list):
            raise ValueError("计算参数应为列表")
        method_ids = {m["id"] for m in methods()}
        selected_rows = {row["evidence_id"]: row for row in evidence}
        calculations = []
        for i, request in enumerate(requests):
            if (not isinstance(request, dict) or request.get("method_id") not in method_ids
                    or not isinstance(request.get("inputs"), dict)):
                raise ValueError("未知计算方法或参数格式错误")
            matches = [r for r in rules if r.get("method_id") == request["method_id"]
                       and r.get("executable") and (not request.get("rule_id") or request["rule_id"] == r["rule_id"])]
            if len(matches) != 1:
                raise ValueError("计算需绑定本次唯一选定的可试算规则")
            rule = matches[0]
            request["inputs"] = prepare_rule_inputs(request["method_id"], rule.get("method_parameters", {}),
                                                     request["inputs"], allow_fixed=True)
            if ("scenario" in request["inputs"]
                    and request["inputs"]["scenario"] != scope["scenario"]["code"]):
                raise ValueError("计算工况与本次评价工况不一致，请核对后分别建案")
            request.update(rule_id=rule["rule_id"], rule_revision=rule["revision"])
            refs = request.get("evidence_ids")
            if (not isinstance(refs, list) or not refs or not all(isinstance(k, str) for k in refs)
                    or len(set(refs)) != len(refs) or not set(refs) <= selected_rows.keys()):
                raise ValueError("计算参数必须绑定本次已核对证据")
            request["parameter_evidence"] = bind_parameters(request, rule, selected_rows, scope)
            if is_special(rule):
                from .special_inputs import input_provenance
                request["input_provenance"] = input_provenance(request["inputs"], rule,
                                                              request["parameter_evidence"])
            elif "special" in request or "input_provenance" in request:
                raise ValueError("通用试算不能携带未核验的专项计算书")
            key = (rule["rule_id"], request["inputs"], set(refs), request.get("special"))
            if key in calculations:
                raise ValueError("同一规则、参数和证据已加入计算，请移除重复项")
            calculations.append(key)
            _text(request.get("parameter_basis"), "参数取值依据")
            request.update(request_id="calc_" + str(i + 1), scope=scope, reviewed_by=actor)
        case_id = "hybrid_" + uuid.uuid4().hex
        target = part_of(scope)
        visible = sum(1 for row in available.values()
                      if same_target(row, scope) or (not target and not scope["subject"].get("subject_id") and local_observation(row)))
        packet = {"protocol_version": PROTOCOL_VERSION, "case_id": case_id, "scope": scope, "rules": rules, "evidence": evidence,
                  "calculation_requests": requests, "calculations": [],
                  "coverage": {"selected": len(evidence), "available": visible},
                  "requirements": requirements(rules, evidence, scope, requests),
                  "limits": "仅评价已选资料的对应时段；不进行实时监测和外力动态推演。"}
        validate_packet(packet)
        case = {"case_id": case_id, "slope_id": slope_id, "slope_name": current["slope"]["name"],
                "created_at": now(), "actor": actor, "reason": reason, "packet": packet,
                "packet_hash": identity("packet_", packet), "previous_case_id": body.get("previous_case_id"),
                "identity_revision": current["identity"]["revision"],
                "dependencies": checks.dependencies(packet, available.values()),
                "test_only": bool(self.paths.assessment_test_only)}
        if type(body.get("test_run", False)) is not bool:
            raise ValueError("测试标记必须明确选择")
        case["test_run"] = body.get("test_run", False)
        if case["previous_case_id"]:
            previous = self.store.get("hybrid_case", case["previous_case_id"])
            if previous["slope_id"] != slope_id:
                raise ValueError("修订不能改成另一处边坡")
            if previous.get("test_run"):
                case["test_run"] = True
        with self.store.transaction() as db:
            self.store.put("hybrid_case", case, db)
        return self._get(case_id, checks)

    def staleness(self, case):
        with EvidenceChecks(self.paths) as checks:
            return checks.inspect(case)["stale_reasons"]

    def get(self, case_id):
        with EvidenceChecks(self.paths) as checks:
            return self._get(case_id, checks)

    def _get(self, case_id, checks):
        case = self.store.get("hybrid_case", case_id)
        return {"case": case, **checks.inspect(case),
                "read_only": not is_v2(case["packet"]),
                "read_only_reason": "旧评价使用历史证据协议；原结果保留，重新选择资料可建立新版本。" if not is_v2(case["packet"]) else "",
                "results": [r for r in self.store.rows("hybrid_result") if r["case_id"] == case_id],
                "reviews": [r for r in self.store.rows("hybrid_review") if r["case_id"] == case_id]}

    def history(self, slope_id):
        cases = [r for r in self.store.rows("hybrid_case") if r["slope_id"] == slope_id]
        with EvidenceChecks(self.paths) as checks:
            return [{**{k: r[k] for k in ("case_id", "created_at", "reason", "previous_case_id")},
                     "part_raw": part_of(r["packet"].get("scope", {})),
                     "subject_id": r["packet"].get("scope", {}).get("subject", {}).get("subject_id"),
                     "test_run": bool(r.get("test_run")), "test_only": bool(r.get("test_only")),
                     "read_only": not is_v2(r["packet"]), "stale_reasons": checks.inspect(r)["stale_reasons"]}
                    for r in reversed(cases)]

    def evaluate(self, body):
        from .assessment_calculations import calculate
        from .assessment_agent import packet_hash, validate_packet
        case = self.store.get("hybrid_case", body["case_id"])
        if not is_v2(case["packet"]):
            raise VersionConflict("旧评价只读，请重新选择资料建立新版本；原结果不会重写")
        _require_known_scenario(case)
        stale = self.staleness(case)
        if stale:
            raise VersionConflict("；".join(stale))
        question = body.get("question", "").strip()
        previous = None
        if question:
            previous = self.store.get("hybrid_result", body.get("result_id", ""))
            if previous["case_id"] != case["case_id"] or previous.get("status") != "completed":
                raise ValueError("追问必须对应本案例已经完成的研判")
        packet = copy.deepcopy(validate_packet(case["packet"]))
        calculations = []
        if not question:
            for request in packet["calculation_requests"]:
                result = calculate(request["method_id"], request["inputs"])
                receipt = {"request_id": request["request_id"], "method_id": request["method_id"],
                           "rule_id": request["rule_id"], "rule_revision": request["rule_revision"],
                           "inputs": request["inputs"], "evidence_ids": request["evidence_ids"], "result": result}
                receipt["receipt_id"] = "calculation_" + packet_hash(receipt)[:24]
                calculations.append(receipt)
        else:
            calculations = copy.deepcopy(previous.get("calculations", []))
        if body.get("calculate_only") and not calculations:
            raise ValueError("未加入有档案依据的试算参数，无法仅计算")
        if body.get("calculate_only") and question:
            raise ValueError("计算操作不能同时追问")
        if body.get("calculate_only"):
            answer = {"status": "calculated", "assessment": None, "errors": []}
        else:
            runner = self.runner
            if runner is None:
                from .assessment_agent import run_assessment
                runner = run_assessment
            try:
                answer = runner(self.paths, packet, question=question,
                                previous_result=previous["agent"] if previous else None)
            except Exception as exc:
                answer = {"status": "failed", "assessment": None, "errors": [str(exc)]}
        result = {"result_id": "hybrid_result_" + uuid.uuid4().hex, "case_id": case["case_id"],
                  "created_at": now(), "packet_hash": case["packet_hash"], "question": question,
                  "reply_to": previous["result_id"] if previous else None, "calculations": calculations,
                  "agent": answer, "status": answer["status"], "assessment": answer.get("assessment"),
                  "formal_assessment_enabled": False, "review_status": "pending"}
        result["review_items"] = review_items(result["assessment"], calculations)
        result["validation"] = {"provenance": "passed" if result["status"] in {"completed", "calculated"} else "failed",
                                "semantic_review": "pending"}
        # The model or calculation may have run across an archive change.
        changed = self.staleness(case)
        if changed:
            result.update(stale_reasons=changed, review_status="stale")
        with self.store.transaction() as db:
            self.store.put("hybrid_result", result, db)
        return result

    def review(self, body):
        result = self.store.get("hybrid_result", body["result_id"])
        if result.get("question") or result["status"] not in {"completed", "calculated"}:
            raise ValueError("请选择完成的研判或计算结果复核")
        case = self.store.get("hybrid_case", result["case_id"])
        if not is_v2(case["packet"]):
            raise VersionConflict("旧评价只读，请重新选择资料建立新版本后逐项核对")
        if result.get("stale_reasons") or self.staleness(case):
            raise VersionConflict("资料或规则已变化，请先新建评价版本")
        decision = body.get("decision")
        if decision not in {"agree", "disagree", "needs_evidence"}:
            raise ValueError("请选择认可、不同意或待补证")
        if decision == "agree" and has_unresolved_calculation(result):
            raise ValueError("计算回执尚无有效结果，不能整体同意。可逐项记录核对意见并选择不同意或需要补充证据。")
        targets = {item["item_id"]: item for item in result.get("review_items", [])}
        items = body.get("items", [])
        if not isinstance(items, list):
            raise ValueError("逐项复核应为列表")
        seen = set()
        for item in items:
            if not isinstance(item, dict) or item.get("item_id") not in targets or item["item_id"] in seen:
                raise ValueError("逐项复核对象无效或重复")
            seen.add(item["item_id"])
            if item.get("decision") not in {"accept", "reject", "needs_evidence"}:
                raise ValueError("逐项意见须为采用、不采用或待补证")
            _text(item.get("reason"), "逐项核对依据")
        row = {"review_id": "review_" + uuid.uuid4().hex, "case_id": case["case_id"],
               "result_id": result["result_id"], "created_at": now(), "decision": decision,
               "actor": _text(body.get("actor"), "复核人"), "reason": _text(body.get("reason"), "复核依据"),
               "professional_acceptance": False, "items": copy.deepcopy(items),
               "review_contract": PROTOCOL_VERSION}
        with self.store.transaction() as db:
            latest = {}
            for previous_review in self.store.rows("hybrid_review", db):
                if previous_review["result_id"] == result["result_id"]:
                    latest.update({i["item_id"]: i for i in previous_review.get("items", [])})
            latest.update({i["item_id"]: i for i in items})
            if decision == "agree" and (not targets or any(latest.get(k, {}).get("decision") != "accept" for k in targets)):
                raise ValueError("同意整体结果前，请逐项核对并采用全部判断、条件和资料缺项；未决项不能被整体同意覆盖")
            self.store.put("hybrid_review", row, db)
        return row


_LOCK = threading.Lock()
_ACTIVE = {}


def start_job(paths, body):
    service = HybridAssessment(paths)
    case = service.store.get("hybrid_case", body["case_id"])
    if not is_v2(case["packet"]):
        raise VersionConflict("旧评价只读，请重新选择资料建立新版本")
    _require_known_scenario(case)
    # Reject stale browser submissions before starting a job. The worker checks
    # the sources again when it runs, including for follow-up questions.
    if case["packet"].get("evidence"):
        stale = service.staleness(case)
        if stale:
            raise VersionConflict("；".join(stale))
    job_id = "hybrid_job_" + uuid.uuid4().hex
    path = paths.output_dir / "assessment-workspace/tasks" / (job_id + ".json")
    key = (str(paths.output_dir.resolve()), body["case_id"])
    from ..core.task_state import execution
    job = {"job_id": job_id, "case_id": body["case_id"], "status": "running", "started_at": now(), "execution":execution()}
    worker_started = False
    cancelled = False

    def release():
        with _LOCK:
            if _ACTIVE.get(key) == job_id:
                del _ACTIVE[key]

    def work():
        nonlocal worker_started
        try:
            with _LOCK:
                if cancelled or _ACTIVE.get(key) != job_id:
                    return
                worker_started = True
            try:
                result = service.evaluate(body)
                if result.get("stale_reasons"):
                    job["stale_reasons"] = result["stale_reasons"]
                job.update(status="failed" if result["status"] == "failed" else "completed", result_id=result["result_id"])
            except Exception as exc:
                job.update(status="failed", error=str(exc))
            finally:
                if job["status"] == "running":
                    job.update(status="interrupted", error="任务执行异常中断；请先检查已有结果后再重试。")
                job["finished_at"] = now()
                try:
                    write_json(path, job)
                except Exception as exc:
                    # evaluate has already committed its result. A failed status
                    # write must not replace that outcome when the retry succeeds.
                    job["persistence_warning"] = "任务状态首次保存失败：" + str(exc)
                    write_json(path, job)
        finally:
            release()

    try:
        with _LOCK:
            if key in _ACTIVE:
                raise VersionConflict("这份评价正在处理，请等待当前任务完成")
            _ACTIVE[key] = job_id
        write_json(path, job)
        threading.Thread(target=work, daemon=True, name=job_id).start()
    except BaseException as exc:
        with _LOCK:
            # start() may raise after the worker has already taken ownership.
            if worker_started or _ACTIVE.get(key) != job_id:
                raise
            cancelled = True
        try:
            job.update(status="failed", error="任务未能启动：" + str(exc), finished_at=now())
            write_json(path, job)
        except Exception:
            logging.getLogger(__name__).exception("未能保存评价任务 %s 的启动失败状态", job_id)
        finally:
            release()
        raise
    return job


def get_job(paths, job_id):
    if not isinstance(job_id, str) or not job_id.startswith("hybrid_job_") or not job_id[11:].isalnum():
        raise ValueError("无效任务编号")
    path = paths.output_dir / "assessment-workspace/tasks" / (job_id + ".json")
    job = read_json(path)
    if not job:
        raise KeyError("任务不存在")
    with _LOCK:
        active = job_id in _ACTIVE.values()
    if job["status"] == "running" and not active:
        # The worker may have saved its final state between the first read and
        # the active check. Do not turn that completed result into an interruption.
        job = read_json(path) or job
        if job["status"] == "running":
            job = {**job, "status": "interrupted", "error": "未找到本次任务的活动记录，任务可能已中断或最终状态未能保存；请先检查已有结果后再重试。"}
    return job
