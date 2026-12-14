"""Read-only review suggestions based on accepted, typed archive facts."""
from collections import defaultdict
import json

from .evidence_binding import INVENTORY, canonical_part, excluded_reason, part_of, slot_issue, subject_id
from .rule_inputs import archive_parameters, input_slots, qualitative_gap, reviewed_contract, rule_fields


STAGE = {"current": "现状", "as_built": "竣工", "design": "设计", "historical": "历史"}
ROLE = {"observed": "观测", "computed": "计算结果", "requirement": "要求值",
        "design": "拟建", "judgement": "资料判断"}


def scope_hint(row):
    scope = row.get("fact_scope") or {}
    parts = [(scope.get("subject") or {}).get("part_raw"), row.get("item_key"),
             STAGE.get(scope.get("stage"), "阶段不详"), ROLE.get(scope.get("role"), "用途不详"),
             scope.get("symbol"), scope.get("mode"), scope.get("method"),
             (scope.get("scenario") or {}).get("raw") or ("工况不适用" if
              (scope.get("scenario") or {}).get("status") == "not_applicable" else "工况不详")]
    for key, label in (("observation_time", "观测时间"), ("report_time", "报告时间")):
        period = scope.get(key) or {}
        value = period.get("raw") or " 至 ".join(dict.fromkeys(filter(None, (period.get("start"), period.get("end")))))
        if value:
            parts.append(f"{label}：{value}")
    return " · ".join(dict.fromkeys(p for p in parts if p))


def _available(rule):
    revision = rule.get("revision")
    return (type(revision) is int and revision > 0 and revision == rule.get("latest_revision", revision)
            and rule.get("mode") in {"context", "trial"}
            and rule.get("source_status") == "current" and rule.get("context_available", True)
            and not rule.get("stale") and not rule.get("source_stale"))


def _usable(row):
    return (row.get("attribute_record_id") and row.get("field_code") and row.get("admissible")
            and row.get("source_kind") in {"document_excerpt", "field_observation"}
            and not row.get("issues") and row.get("identity_ready")
            and row.get("review_status") == "archive_adopted"
            and isinstance(row.get("quote"), str) and row["quote"].strip())


def _hazards(rows):
    names = set()
    for row in rows:
        code, value = row["field_code"], row["value"]
        if code in {"disaster_history.disaster_types", "hazard_site.type"}:
            for kind in ("滑坡", "崩塌", "泥石流"):
                if kind in (value if isinstance(value, list) else [value]):
                    names.add(kind)
    return names


def _candidates(group, rules, part_raw, target_id, hazards):
    # Use the same slot predicate as case creation. A group describes one
    # observed scope, but it never fills a missing scenario or observation date.
    fact = group[0]["fact_scope"]
    scope = {"subject": {"part_raw": part_raw, "subject_id": target_id,
                         "canonical_object_id": fact["subject"]["canonical_object_id"]},
             "scenario": {"code": fact["scenario"]["code"] or "not_applicable"},
             "time": fact["observation_time"]}
    for rule in rules:
        if not _available(rule):
            continue
        slots = input_slots(rule)
        if rule["kind"] == "deterministic":
            if not rule.get("executable") or not archive_parameters(rule):
                continue
        elif rule["kind"] == "qualitative":
            if rule.get("branch") == "standard":
                if not hazards.intersection(rule.get("hazard_types", [])):
                    continue
            elif rule.get("branch") != "macro" or rule.get("evaluation_policy"):
                continue
        else:
            continue
        relevant = [row for row in group if any(
            slot["kind"] in {"evidence", "parameter"} and key not in rule.get("method_parameters", {})
            and not slot_issue(row, scope, key, slot) for key, slot in slots.items())]
        codes = {row["field_code"] for row in relevant}
        if rule["kind"] == "qualitative" and (codes <= INVENTORY or qualitative_gap(rule, codes)):
            continue
        if relevant:
            yield rule, relevant


def _leads(rows, rules):
    """Expose cited observations that cannot yet support an assessment.

    Keep references grouped by scope, never promoting local records to the
    slope or treating an absent stage as a present-day observation.
    """
    index = defaultdict(list)
    for rule in rules:
        binding = reviewed_contract(rule)
        if binding and rule.get("kind") == "qualitative" and rule.get("allowed_outputs") and _available(rule):
            for code in rule_fields(rule):
                index[code].append(binding["reference"])
    for row in rows:
        refs = index.get(row.get("field_code"))
        fact = row.get("fact_scope", {})
        # In these reviewed rules only a warning-specific conclusion can
        # supply a warning slot. Ordinary engineering conclusions stay in
        # the archive without false links to a colour warning.
        if row.get("field_code") == "conclusion" and "预警" not in fact.get("topic", ""):
            continue
        if (not refs or row.get("review_status") != "archive_adopted" or not row.get("identity_ready")
                or row.get("source_kind") not in {"document_excerpt", "field_observation"} or row.get("issues")
                or "design" in {fact.get("stage"), fact.get("role")}):
            continue
        missing = []
        if reason := excluded_reason(row):
            missing.append(reason)
        if fact.get("stage") not in STAGE:
            missing.append("缺资料阶段")
        if fact.get("role") not in ROLE:
            missing.append("缺取值用途")
        if row["field_code"] == "stability.factor":
            missing.append("稳定系数不能单独证明变形")
        if missing:
            yield {"evidence_id":row["evidence_id"], "references":refs,
                   "reason":"，".join(missing), "part":row.get("subject_path") or part_of(fact)}


def suggest(rows, rules, *, part_raw="", target_id=""):
    part_raw = canonical_part(part_raw)
    result = {"evidence_ids": [], "rule_ids": [], "reasons": [], "gaps": []}
    result["leads"] = list(_leads(rows, rules))
    gaps = result["gaps"]
    groups = defaultdict(list)
    pending = 0
    other_parts = False
    seen = set()
    hazards = set()
    for row in rows:
        if not _usable(row) or row["attribute_record_id"] in seen:
            continue
        if subject_id(row) != target_id or (not target_id and part_of(row.get("fact_scope") or {}) != part_raw):
            other_parts = True
            continue
        seen.add(row["attribute_record_id"])
        fact = row.get("fact_scope") or {}
        scenario = (fact.get("scenario") or {}).get("code")
        if excluded_reason(row) or fact.get("stage") not in STAGE or fact.get("role") not in ROLE:
            pending += 1
            continue
        hazards.update(_hazards([row]))
        key = (fact["subject"]["canonical_object_id"], target_id or part_raw, fact["stage"],
               scenario, fact.get("mode"), fact.get("method"), json.dumps(fact.get("observation_time"), sort_keys=True))
        groups[key].append(row)
    if other_parts:
        gaps.append("其他部位和单体请切换「研判对象」分开核对。")
    if pending:
        gaps.append(f"{pending} 项采用值须按范围、阶段或用途分开核实，未自动勾选。")
    candidates = []
    for group in groups.values():
        links = list(_candidates(group, rules, part_raw, target_id, hazards))
        if links:
            ids = {r["evidence_id"] for _, linked in links for r in linked}
            candidates.append(([r for r in group if r["evidence_id"] in ids], [r for r, _ in links]))
    if not candidates:
        gaps.append("缺少同范围、可与规则对应的已采用值。请先在资料库核对依据。")
        return result
    selected, rules = max(candidates, key=lambda pair: len(pair[0]))
    result["evidence_ids"] = [r["evidence_id"] for r in selected]
    result["rule_ids"] = [r["id"] for r in rules]
    fact = selected[0]["fact_scope"]
    result["scenario"] = fact["scenario"]["code"] or "not_applicable"
    result["time"] = fact["observation_time"]
    titles = "、".join(f"{r['title']}（第{r['revision']}版）" for r in rules)
    result["reasons"].append(f"请核对{scope_hint(selected[0])}下的档案依据及{titles}。")
    if len(candidates) > 1:
        gaps.append("其他部位、阶段、工况或时段请分开核对。")
    if fact["observation_time"]["precision"] == "unknown":
        gaps.append("观测时间不详，不用报告日期推定观测日。")
    if any(r["kind"] == "deterministic" for r in rules):
        gaps.append("试算仍需逐项核对参数依据。")
    if any(r.get("branch") == "standard" for r in rules):
        gaps.append("灾害历史仅供查找条款，请另行核对本次对象的灾种和适用性。")
    return result
