"""Source-frozen assessment over the existing slope library and assessment store.

Identity, evidence adoption, numerical calculations and proposed judgment are
separate operations. No live monitoring or external-event inference runs here.
"""
from __future__ import annotations

import copy
from datetime import date, datetime, timezone
import re
import threading
import uuid

from . import slope_library
from .standard_assessment.contract import VersionConflict, encoded, identity
from .standard_assessment.store import AssessmentStore
from .storage import read_json, write_json


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(label + "不能为空")
    return value.strip()


def _scope(body, slope_id):
    period = body.get("time", {})
    start, end = period.get("start"), period.get("end")
    if not isinstance(start, str) or not isinstance(end, str):
        raise ValueError("请选择资料对应的评价时段")
    if date.fromisoformat(start) > date.fromisoformat(end):
        raise ValueError("评价开始日期不能晚于结束日期")
    scenario = _text(body.get("scenario"), "评价工况")
    return {"subject": {"canonical_object_id": slope_id},
            "time": {"start": start, "end": end}, "scenario": {"code": scenario}}


class HybridAssessment:
    def __init__(self, paths, *, runner=None):
        self.paths = paths
        self.store = AssessmentStore(paths.output_dir / "assessment-workspace/assessment.sqlite")
        self.runner = runner

    def sources(self, slope_id):
        """Expose the latest snapshot per binding; select sources, not merged fields."""
        detail = slope_library.detail(self.paths, slope_id=slope_id)
        rows, sources = [], []
        for binding in detail["sources"]:
            if not binding["versions"]:
                continue
            version = binding["versions"][0]
            source = {"binding_id": binding["id"], "revision": binding["revision"],
                      "snapshot_id": version["id"], "source_hash": binding["source_hash"],
                      "identity_ready": binding["identity_ready"], "label": binding["label"],
                      "document": version["document"], "pdf_url": version["pdf_url"],
                      "issues": binding["identity_issues"]}
            sources.append(source)
            for index, fact in enumerate(version["object"]["facts"]):
                raw = fact["raw"]
                for j, evidence in enumerate(fact["evidence"]):
                    page = evidence.get("physical_page", evidence.get("page"))
                    quote = evidence.get("quote", "")
                    row_id = identity("ev_", [binding["id"], version["id"], index, j])
                    rows.append({"evidence_id": row_id, **source,
                                 "page": page, "quote": quote,
                                 "field": fact.get("field_label") or raw.get("field") or raw.get("property", "观察"),
                                 "value": raw.get("value"), "unit": raw.get("unit", ""),
                                 "reported_scope": {k: raw.get(k) for k in ("scope", "time", "condition", "role", "object", "parent_subject")},
                                 "image_url": evidence.get("image_url"),
                                 "admissible": bool(binding["identity_ready"] and not fact["issues"]
                                                    and type(page) is int and page > 0 and isinstance(quote, str) and quote.strip()),
                                 "issues": fact["issues"]})
        version = identity("source_selection_", {"identity": detail["identity"], "sources": sources, "rows": rows})
        return {"slope": detail["slope"], "identity": detail["identity"], "sources": sources,
                "evidence": rows, "selection_version": version}

    def create(self, body):
        from .assessment_rule_library import get_entry
        from .assessment_calculations import methods
        from .assessment_conditions import get_policy, SCREENING_RULE_IDS
        from .assessment_agent import validate_packet
        slope_id = _text(body.get("slope_id"), "边坡")
        actor, reason = _text(body.get("actor"), "核对人"), _text(body.get("reason"), "核对说明")
        if body.get("evidence_reviewed") is not True:
            raise ValueError("请先核对所选证据的原页、对象和评价时段")
        current = self.sources(slope_id)
        if body.get("selection_version") != current["selection_version"]:
            raise VersionConflict("资料或归属已变化，请刷新后核对")
        selected = body.get("evidence_ids")
        if not isinstance(selected, list) or not selected or len(selected) != len(set(selected)):
            raise ValueError("请选择至少一条互不重复的原页证据")
        available = {e["evidence_id"]: e for e in current["evidence"]}
        scope = _scope(body, slope_id)
        evidence = []
        for eid in selected:
            row = copy.deepcopy(available.get(eid))
            if not row or not row["admissible"]:
                raise ValueError("所选证据无效或归属/原文尚有冲突：" + str(eid))
            source = slope_library.source_file(self.paths, row["source_hash"])
            import fitz
            with fitz.open(source) as pdf:
                if row["page"] > len(pdf):
                    raise ValueError("原页定位超出文件范围")
            row.update(scope=scope, review_status="human_selected", review={"actor": actor, "reason": reason, "at": now()})
            evidence.append(row)
        refs = body.get("rule_refs")
        if not isinstance(refs, list) or not refs:
            raise ValueError("请选择本次使用的规则")
        rules = []
        for ref in refs:
            rule = get_entry(self.paths, ref["id"])
            if rule["revision"] != ref["revision"]:
                raise VersionConflict("规则已更新，请重新核对")
            if (rule.get("mode") == "disabled" or rule.get("source_status") == "unavailable"
                    or rule.get("stale") or rule.get("source_stale")):
                raise ValueError("规则已停用或来源变化，需先核对：" + rule["title"])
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
                rule = get_entry(self.paths, rid)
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
        for i, request in enumerate(requests):
            if request.get("method_id") not in method_ids or not isinstance(request.get("inputs"), dict):
                raise ValueError("未知计算方法或参数格式错误")
            matches = [r for r in rules if r.get("method_id") == request["method_id"]
                       and r.get("executable") and (not request.get("rule_id") or request["rule_id"] == r["rule_id"])]
            if len(matches) != 1:
                raise ValueError("计算需绑定本次唯一选定的可试算规则")
            rule = matches[0]
            fixed = rule.get("method_parameters", {})
            for key, value in fixed.items():
                if key in request["inputs"] and request["inputs"][key] != value:
                    raise ValueError("不能通过参数覆盖规则中的固定判据：" + key)
            request["inputs"] = {**fixed, **request["inputs"]}
            if ("scenario" in request["inputs"]
                    and request["inputs"]["scenario"] != scope["scenario"]["code"]):
                raise ValueError("计算工况与本次评价工况不一致，请核对后分别建案")
            request.update(rule_id=rule["rule_id"], rule_revision=rule["revision"])
            if not request.get("evidence_ids") or not set(request["evidence_ids"]) <= set(selected):
                raise ValueError("计算参数必须绑定本次已核对证据")
            _text(request.get("parameter_basis"), "参数取值依据")
            request.update(request_id="calc_" + str(i + 1), scope=scope, reviewed_by=actor)
        case_id = "hybrid_" + uuid.uuid4().hex
        packet = {"case_id": case_id, "scope": scope, "rules": rules, "evidence": evidence,
                  "calculation_requests": requests, "calculations": [],
                  "coverage": {"selected": len(evidence), "available": len(available),
                               "excluded_ids": sorted(set(available) - set(selected))},
                  "limits": "仅评价已选资料的对应时段；不进行实时监测和外力动态推演。"}
        validate_packet(packet)
        case = {"case_id": case_id, "slope_id": slope_id, "slope_name": current["slope"]["name"],
                "created_at": now(), "actor": actor, "reason": reason, "packet": packet,
                "packet_hash": identity("packet_", packet), "previous_case_id": body.get("previous_case_id"),
                "identity_revision": current["identity"]["revision"],
                "test_only": bool(self.paths.assessment_test_only)}
        if case["previous_case_id"]:
            previous = self.store.get("hybrid_case", case["previous_case_id"])
            if previous["slope_id"] != slope_id:
                raise ValueError("修订不能改成另一处边坡")
        with self.store.transaction() as db:
            self.store.put("hybrid_case", case, db)
        return self.get(case_id)

    def staleness(self, case):
        from .assessment_rule_library import get_entry
        issues = []
        try:
            latest = slope_library.detail(self.paths, slope_id=case["slope_id"])
            if latest["identity"]["revision"] != case.get("identity_revision"):
                issues.append("边坡身份已经修改，请核对后新建评价版本")
            bindings = {b["id"]: b for b in latest["sources"]}
            for e in case["packet"]["evidence"]:
                b = bindings.get(e["binding_id"])
                if not b or not b["identity_ready"] or b["revision"] != e["revision"]:
                    issues.append("资料归属已经改变，请核对后新建评价版本")
                elif not b["versions"] or b["versions"][0]["id"] != e["snapshot_id"]:
                    issues.append("识别证据已有新版本，请核对后新建评价版本")
                slope_library.source_file(self.paths, e["source_hash"])
        except (KeyError, OSError, ValueError):
            issues.append("原始资料不可用或指纹已经变化")
        for r in case["packet"]["rules"]:
            try:
                current = get_entry(self.paths, r["rule_id"])
                if (current["revision"] != r["revision"] or current.get("source_status") == "unavailable"
                        or current.get("snapshot_hash") != r.get("snapshot_hash")
                        or current.get("stale") or current.get("source_stale")):
                    issues.append("规则或其原件已更新，请新建评价版本")
            except (KeyError, ValueError, OSError):
                issues.append("规则来源不可用，请先核对")
        return sorted(set(issues))

    def get(self, case_id):
        case = self.store.get("hybrid_case", case_id)
        return {"case": case, "stale_reasons": self.staleness(case),
                "results": [r for r in self.store.rows("hybrid_result") if r["case_id"] == case_id],
                "reviews": [r for r in self.store.rows("hybrid_review") if r["case_id"] == case_id]}

    def history(self, slope_id):
        cases = [r for r in self.store.rows("hybrid_case") if r["slope_id"] == slope_id]
        return [{k: r[k] for k in ("case_id", "created_at", "reason", "previous_case_id")} for r in reversed(cases)]

    def supplement(self, body):
        """A correction/new quote creates a new frozen case, never edits recognition."""
        old = self.store.get("hybrid_case", body["case_id"])
        if self.staleness(old):
            raise VersionConflict("资料或规则已更新，请从资料库重新建案")
        if body.get("source_reviewed") is not True:
            raise ValueError("请先核对原页")
        actor, reason = _text(body.get("actor"), "核对人"), _text(body.get("reason"), "修改依据")
        packet = copy.deepcopy(old["packet"])
        source_hash = body.get("source_hash")
        anchors = [e for e in packet["evidence"] if e["source_hash"] == source_hash]
        if not anchors:
            raise ValueError("补证必须来自本案已核对归属的原件；新原件请回资料库关联")
        replacement = body.get("evidence_id")
        if replacement and replacement not in {e["evidence_id"] for e in anchors}:
            raise ValueError("纠错目标与来源不符")
        page, quote = body.get("page"), _text(body.get("quote"), "原文引句")
        if type(page) is not int or page < 1:
            raise ValueError("请填写有效物理页码")
        import fitz
        with fitz.open(slope_library.source_file(self.paths, source_hash)) as pdf:
            if page > len(pdf):
                raise ValueError("页码超出原件范围")
            text = pdf[page - 1].get_text()
        compact = lambda s: re.sub(r"\s+", "", s)
        if len(compact(text)) >= 20 and compact(quote) not in compact(text):
            raise ValueError("引句未在该原页文字中找到，请核对页码和原句")
        row = copy.deepcopy(next((e for e in anchors if e["evidence_id"] == replacement), anchors[0]))
        row.update(evidence_id="ev_manual_" + uuid.uuid4().hex, page=page, quote=quote,
                   field=_text(body.get("field"), "字段"), value=body.get("value"), unit=body.get("unit", ""),
                   image_url=f"/api/slope-library/page?source={source_hash}&page={page}",
                   supersedes_evidence_id=replacement, review_status="human_corrected",
                   review={"actor": actor, "reason": reason, "at": now()},
                   reported_scope={"human_scope_note": _text(body.get("scope_note"), "证据适用部位/时段说明")})
        packet["evidence"] = [e for e in packet["evidence"] if e["evidence_id"] != replacement] + [row]
        packet["calculations"] = []
        packet["calculation_requests"] = []  # changed evidence never silently reuses numerical inputs
        packet["coverage"] = {**packet["coverage"], "selected": len(packet["evidence"]), "manual_revision": True}
        case = {**copy.deepcopy(old), "case_id": "hybrid_" + uuid.uuid4().hex,
                "created_at": now(), "actor": actor, "reason": reason, "previous_case_id": old["case_id"]}
        packet["case_id"] = case["case_id"]
        case.update(packet=packet, packet_hash=identity("packet_", packet))
        with self.store.transaction() as db:
            self.store.put("hybrid_case", case, db)
        return self.get(case["case_id"])

    def evaluate(self, body):
        from .assessment_calculations import calculate
        from .assessment_agent import packet_hash
        case = self.store.get("hybrid_case", body["case_id"])
        question = body.get("question", "").strip()
        previous = None
        if question:
            previous = self.store.get("hybrid_result", body.get("result_id", ""))
            if previous["case_id"] != case["case_id"] or previous.get("status") != "completed":
                raise ValueError("追问必须对应本案例已经完成的研判")
        else:
            stale = self.staleness(case)
            if stale:
                raise VersionConflict("；".join(stale))
        packet = copy.deepcopy(case["packet"])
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
        with self.store.transaction() as db:
            self.store.put("hybrid_result", result, db)
        return result

    def review(self, body):
        result = self.store.get("hybrid_result", body["result_id"])
        if result.get("question") or result["status"] not in {"completed", "calculated"}:
            raise ValueError("请选择完成的研判或计算结果复核")
        case = self.store.get("hybrid_case", result["case_id"])
        if self.staleness(case):
            raise VersionConflict("资料或规则已变化，请先新建评价版本")
        decision = body.get("decision")
        if decision not in {"agree", "disagree", "needs_evidence"}:
            raise ValueError("请选择认可、不同意或待补证")
        row = {"review_id": "review_" + uuid.uuid4().hex, "case_id": case["case_id"],
               "result_id": result["result_id"], "created_at": now(), "decision": decision,
               "actor": _text(body.get("actor"), "复核人"), "reason": _text(body.get("reason"), "复核依据"),
               "professional_acceptance": False}
        with self.store.transaction() as db:
            self.store.put("hybrid_review", row, db)
        return row


_LOCK = threading.Lock()
_ACTIVE = {}


def start_job(paths, body):
    service = HybridAssessment(paths)
    service.store.get("hybrid_case", body["case_id"])
    job_id = "hybrid_job_" + uuid.uuid4().hex
    path = paths.output_dir / "assessment-workspace/tasks" / (job_id + ".json")
    key = (str(paths.output_dir.resolve()), body["case_id"])
    job = {"job_id": job_id, "case_id": body["case_id"], "status": "running", "started_at": now()}
    with _LOCK:
        if key in _ACTIVE:
            raise VersionConflict("这份评价正在处理，请等待当前任务完成")
        _ACTIVE[key] = job_id
        write_json(path, job)

    def work():
        try:
            result = service.evaluate(body)
            job.update(status="failed" if result["status"] == "failed" else "completed", result_id=result["result_id"])
        except Exception as exc:
            job.update(status="failed", error=str(exc))
        finally:
            job["finished_at"] = now()
            write_json(path, job)
            with _LOCK:
                _ACTIVE.pop(key, None)
    threading.Thread(target=work, daemon=True, name=job_id).start()
    return job


def get_job(paths, job_id):
    if not isinstance(job_id, str) or not job_id.startswith("hybrid_job_") or not job_id[11:].isalnum():
        raise ValueError("无效任务编号")
    job = read_json(paths.output_dir / "assessment-workspace/tasks" / (job_id + ".json"))
    if not job:
        raise KeyError("任务不存在")
    with _LOCK:
        active = job_id in _ACTIVE.values()
    if job["status"] == "running" and not active:
        job = {**job, "status": "interrupted", "error": "服务已重启，本次任务未完成；原资料和已有结果保留，可重试。"}
    return job
