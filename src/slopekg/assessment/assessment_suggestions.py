"""Read-only review suggestions based on accepted, typed archive facts."""
from collections import defaultdict
import json

from .evidence_binding import archive_parameters, canonical_part, matches, parameter, part_of, rule_fields
from .assessment_calculations import NORMAL_SCENARIOS


STAGE = {"current": "现状", "as_built": "竣工", "design": "设计", "historical": "历史"}
ROLE = {"observed": "观测", "computed": "计算结果", "requirement": "要求值",
        "design": "拟建", "judgement": "资料判断"}


def scope_hint(row):
    scope = row.get("fact_scope") or {}
    parts = [(scope.get("subject") or {}).get("part_raw"), row.get("item_key"),
             STAGE.get(scope.get("stage"), "阶段不详"), ROLE.get(scope.get("role"), "用途不详"),
             scope.get("symbol"), scope.get("mode"), (scope.get("scenario") or {}).get("raw") or "工况不详"]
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
        if code == "disaster_history.disaster_types":
            for kind in ("滑坡", "崩塌", "泥石流"):
                if kind in (value if isinstance(value, list) else [value]):
                    names.add(kind)
    return names


def _candidates(group, rules, part_raw):
    hazards = _hazards(group)
    for r in rules:
        if not _available(r):
            continue
        relevant = [e for e in group if matches(e["field_code"], rule_fields(r))]
        if not relevant:
            continue
        if r["kind"] == "deterministic":
            if not r.get("executable") or not archive_parameters(r):
                continue
            if group[0]["fact_scope"]["scenario"]["code"] not in NORMAL_SCENARIOS:
                continue
            relevant = [e for e in relevant if parameter(e, part_raw=part_raw)]
            if not relevant:
                continue
        elif r["kind"] == "qualitative":
            relevant = [e for e in relevant if e["fact_scope"]["role"] == "observed"]
            if not relevant:
                continue
            if r.get("branch") == "standard":
                if len(hazards) != 1 or not hazards.intersection(r.get("hazard_types", [])):
                    continue
            elif r.get("branch") != "macro" or r.get("evaluation_policy"):
                continue
        else:
            continue
        yield r, relevant


def suggest(rows, rules, *, part_raw=""):
    part_raw = canonical_part(part_raw)
    result = {"evidence_ids": [], "rule_ids": [], "reasons": [], "gaps": []}
    gaps = result["gaps"]
    groups = defaultdict(list)
    pending = 0
    other_parts = False
    seen = set()
    for row in rows:
        if not _usable(row) or row["attribute_record_id"] in seen:
            continue
        if part_of(row.get("fact_scope") or {}) != part_raw:
            other_parts = True
            continue
        seen.add(row["attribute_record_id"])
        fact = row.get("fact_scope") or {}
        scenario = (fact.get("scenario") or {}).get("code")
        if not scenario or scenario in {"unknown", "other"} or fact.get("stage") not in STAGE or fact.get("role") not in ROLE:
            pending += 1
            continue
        key = (fact["subject"]["canonical_object_id"], part_raw, fact["stage"],
               scenario, fact.get("mode"), json.dumps(fact.get("observation_time"), sort_keys=True))
        groups[key].append(row)
    if other_parts:
        gaps.append("其他部位和单体请切换「研判对象」分开核对。")
    if pending:
        gaps.append(f"{pending} 项采用值的阶段、用途或工况未明确，未自动勾选。")
    candidates = []
    for group in groups.values():
        links = list(_candidates(group, rules, part_raw))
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
    result["scenario"] = fact["scenario"]["code"]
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
