"""Read-only review suggestions. Text clues route records, never decide conditions."""
from collections import defaultdict
import json
import re


_SCENARIO = re.compile(r"工况|天然|自然状态|正常状态|现状|暴雨|降雨|饱和|地震")
_DATE = re.compile(r"\d{4}年?|\d+月|\d+日|期间|雨季")
_HAZARD = re.compile(r"崩塌|滑坡|泥石流")
_TYPE_FIELD = re.compile(r"灾害类型|灾害类别|灾种|灾害名称")
_DEFORMATION = re.compile(r"变形|裂缝|拉裂|开裂|错动|错台|沉降|鼓胀|位移|滑移(?!式)|蠕变")
_FACILITY = re.compile(r"挡墙|抗滑桩|支挡|防护|衬砌|排水沟|工程结构")
_FEATURE = re.compile(r"危岩|掉块|落石|裂隙|破坏|发育|发展趋势|松动|堵塞|冲淤|物源")
_OBSERVATION = re.compile(r"迹象|现象|发展趋势|变形特征|边坡状态|坡体状态|裂缝|破坏特征|现场描述")
_FACTOR = re.compile(r"稳定(?:性)?系数|安全系数|稳定性评价|[FK]s\b", re.I)
_NON_OBSERVATION = re.compile(r"建议|处治方案|设计方案|拟建|拟采用|模拟|风险等级|位置描述|桩号|坐标")


def _text(value):
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return "" if value is None else str(value).strip()


def scope_hint(row):
    """Retain the original wording, including legacy scenarios stored as time."""
    raw = row.get("reported_scope") or {}
    scope = row.get("fact_scope") or {}
    parts = []
    for key, label in (("scope", "范围"), ("time", "时间"), ("condition", "条件说明")):
        value = _text(raw.get(key))
        if not value:
            continue
        if _SCENARIO.search(value) and (key != "scope" or "工况" in value):
            label = "时间和工况" if _DATE.search(value) else "工况"
        parts.append(f"{label}线索：{value}")
    if parts:
        return "待核对 · " + " · ".join(parts)
    part = (scope.get("subject") or {}).get("part_raw")
    scenario = (scope.get("scenario") or {}).get("raw")
    for name, value in (("部位", part), ("原文工况", scenario)):
        if value:
            parts.append(f"{name}：{value}")
    for key, label in (("observation_time", "观测时间"), ("report_time", "报告时间")):
        period = scope.get(key) or {}
        value = period.get("raw") or " 至 ".join(dict.fromkeys(filter(None, (period.get("start"), period.get("end")))))
        if value:
            parts.append(f"{label}：{value}")
    return " · ".join(parts) or "部位、观测时间和工况待核对"


def _group(row):
    # Even with the same slope ID, a section, a rock block and a slope are distinct.
    raw = row.get("reported_scope") or {}
    return (row.get("binding_id") or row.get("slope_id"), row.get("snapshot_id"), row.get("source_hash"),
            _text(row.get("fact_scope")), _text(raw.get("scope")), _text(raw.get("time")),
            _text(raw.get("condition")) if _SCENARIO.search(_text(raw.get("condition"))) else "",
            tuple(_SCENARIO.findall(_text(row.get("field")) + row["quote"])), row.get("observed_at"))


def _hazards(row):
    field = _text(row.get("field"))
    label = _text(row.get("label"))
    if _TYPE_FIELD.search(field):
        label += " " + _text(row.get("value"))
    elif _OBSERVATION.search(field):
        label += " " + row["quote"]
    if re.search(r"未见|未发现|排除|无(?:明显)?(?:滑坡|崩塌|泥石流)", label):
        return set()
    return set(_HAZARD.findall(label))


def _matches(rule, hazards, text):
    """Suggest only descriptive comparisons, never an automatic grade or trial."""
    branch, kind = rule.get("branch"), rule.get("output_kind")
    types = set(rule.get("hazard_types") or ())
    if branch == "standard" and types & hazards:
        if kind == "deformation_stage":
            return bool(_DEFORMATION.search(text))
        if kind == "blockage":
            return "堵塞" in text
        return kind == "development" and "量化" not in rule["title"]
    if branch == "macro" and ("边坡" in types or types & hazards):
        if kind == "structural_condition":
            return bool(_FACILITY.search(text) and re.search(r"变形|破坏|失效|开裂|损坏", text))
        return kind == "deformation_possible" and bool(_DEFORMATION.search(text)) and not _FACILITY.search(text)
    return False


def _available(rule):
    version = rule.get("revision")
    return (type(version) is int and version > 0 and version == rule.get("latest_revision", version)
            and rule.get("kind") == "qualitative" and rule.get("mode") == "context"
            and rule.get("source_status") == "current" and rule.get("context_available", True)
            and not rule.get("stale") and not rule.get("source_stale"))


def _usable(row):
    if (not row.get("admissible") or row.get("issues") or row.get("identity_ready") is False
            or not isinstance(row.get("quote"), str) or not row["quote"].strip()):
        return False
    if row.get("source_kind") == "field_observation" or row.get("attribute_record_id"):
        return row.get("review_status") == "human_adopted"
    return row.get("review_status") not in ("pending", "rejected", "legacy_unverified")


def _related_rows(group):
    # A dictionary label can be a wrong candidate mapping. Match phenomena
    # against excerpts, then retain same-field disagreements such as “未见异常”.
    fields = {_text(r.get("field")) for r in group if _TYPE_FIELD.search(_text(r.get("field")))
              or any(p.search(r["quote"]) for p in (_HAZARD, _DEFORMATION, _FEATURE, _FACILITY))}
    return [row for row in group if _text(row.get("field")) in fields]


def suggest(rows, rules):
    reasons, gaps = [], []
    result = {"evidence_ids": [], "rule_ids": [], "reasons": reasons, "gaps": gaps}
    groups = defaultdict(list)
    skipped, archived, factors, mixed = 0, 0, 0, 0
    for row in rows:
        if not _usable(row):
            if (row.get("review_status") == "archive_adopted" and row.get("admissible")
                    and row.get("identity_ready") and row.get("quote") and not row.get("issues")):
                archived += 1
            else:
                skipped += 1
            continue
        field = _text(row.get("field"))
        if _FACTOR.search(field + " " + row["quote"]):
            factors += 1
            continue
        if (_NON_OBSERVATION.search(field)
                or (row.get("reported_scope") or {}).get("role") in ("design", "computed", "citation")):
            continue
        context = field + " " + row["quote"] + " " + scope_hint(row)
        if re.search(r"天然|正常工况|现状工况", context) and re.search(r"暴雨|降雨|饱和|地震", context):
            mixed += 1
            continue
        groups[_group(row)].append(row)
    if skipped:
        gaps.append(f"{skipped} 条记录的归属、原文或采用状态待核对，未列入建议。")
    if archived:
        gaps.append(f"{archived} 条档案采用值未自动勾选。需要引用时可在「全部」中核对来源并选入。")
    if factors:
        gaps.append("请另行核对系数和稳定性评价的部位、工况，不能据此判定整坡风险。")
    if mixed:
        gaps.append("有记录同时提及不同工况，需分开核对。")
    related = [matched for group in groups.values() if (matched := _related_rows(group))]
    if not related:
        if archived != len(rows) or not archived:
            gaps.append("请先关联并核对原文或现场记录。" if not rows else "未找到可直接对照的灾种或变形记录，请核对原文。")
        return result

    candidates = []
    for group in related:
        hazards = set().union(*(_hazards(r) for r in group))
        if len(hazards) > 1:
            gaps.append("同一范围有多种灾害描述，请先区分对象和灾种。")
            continue
        text = " ".join(r["quote"] for r in group)
        matches = [r for r in rules if _matches(r, hazards, text) and _available(r)]
        if matches:
            # Priority depends on provenance, never on a positive or negative finding.
            priority = (any(r.get("attribute_record_id") for r in group),
                        any(_OBSERVATION.search(_text(r.get("field"))) for r in group),
                        any((r.get("reported_scope") or {}).get("role") == "observed" for r in group),
                        any(_TYPE_FIELD.search(_text(r.get("field"))) for r in group), len(group))
            candidates.append((priority, group, matches))
    if not candidates:
        gaps.append("未匹配到来源可用的定性条款，请核对灾种、原文和规则版本。")
        return result

    _, selected, matches = max(candidates, key=lambda item: item[0])
    result["evidence_ids"] = [r["evidence_id"] for r in selected]
    result["rule_ids"] = [r["id"] for r in matches]
    first = selected[0]
    subject = first.get("label") or first.get("field") or "本处边坡"
    titles = "、".join(f"{r['title']}（第{r['revision']}版）" for r in matches)
    fields = "、".join(dict.fromkeys(_text(r.get("field")) for r in selected))
    reasons.append(f"建议对照{titles}，先核对“{subject}”的{fields}。")
    if any(_TYPE_FIELD.search(_text(r.get("field"))) for r in selected):
        gaps.append("灾种只用于查找条款，请补核相应部位的实际迹象及变化记录。")
    if any((r.get("reported_scope") or {}).get("role") == "judgement" for r in selected):
        gaps.append("请区分报告里的实测现象和趋势推测。")
    values = defaultdict(set)
    for row in selected:
        values[_text(row.get("field"))].add((_text(row.get("value")), _text(row.get("unit"))))
    if any(len(v) > 1 for v in values.values()):
        gaps.append("同一观察项有不同取值，已并列保留，请核对分歧后再采用。")
    if len(related) > 1:
        gaps.append("其他部位、来源或时段请分开核对，留意相反证据。")
    scope = first.get("fact_scope") or {}
    if ((scope.get("observation_time") or {}).get("precision", "unknown") == "unknown"
            or (scope.get("scenario") or {}).get("status") != "known"):
        gaps.append("观测时间或工况待核对，不能用报告日期代替观测日期。")
    return result
