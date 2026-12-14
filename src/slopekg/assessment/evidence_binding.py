"""Typed links from an adopted fact to a trial parameter or rule condition.

An exact code is a type restriction, not proof of an engineering conclusion.
Unclassified, qualified and out-of-scope data can document gaps, never a number.
"""
from collections import defaultdict
from decimal import Decimal, InvalidOperation

from .assessment_calculations import NORMAL_SCENARIOS
from .evidence_contract import _bounds, check_reference_scope, PROTOCOL_VERSION


from .rule_inputs import (
    PARAMETERS, archive_guide, archive_parameters, archive_slots, input_slots, is_special,
    reviewed, rule_fields,
)


MEASUREMENT = ("cracks.items.offset_mm", "cracks.items.width_mm", "cracks.items.length_m",
               "monitoring.measurement")
INVENTORY = {"protection_engineering.has_protection", "protection_engineering.drainage_facility_types",
             "protection_engineering.protection_facilities.category",
             "protection_engineering.protection_facilities.subtype"}
STABILITY = {"stability.factor", "stability.requirement", "stability.conclusion"}


def _incompatible_body(row):
    return row.get("subject_kind") == "body" or "body" in row.get("ancestor_kinds", [])


def matches(code, fields):
    return code in fields


def subject_id(row):
    embedded = row.get("fact_scope", {}).get("subject", {}).get("subject_id")
    if embedded and embedded != row.get("subject_id"):
        raise ValueError("证据的局部对象编号与采用记录不一致")
    return row.get("subject_id") or ""


def same_target(row, scope):
    target = scope["subject"].get("subject_id")
    actual = subject_id(row)
    if target or actual:
        return target == actual
    return part_of(row["fact_scope"]) == part_of(scope)


def excluded_reason(row):
    fact = row["fact_scope"]
    if (row["field_code"] == "design_note" or fact.get("stage") == "design"
            or fact.get("role") == "design"):
        return "拟设计内容仅供查阅，不能替代实况"
    if fact.get("scope_kind") not in {"whole", "local"}:
        return "原件未明确适用整坡还是局部"
    if fact.get("scope_kind") == "local" and not subject_id(row):
        return "局部对象缺少已确认的归属"
    if fact.get("scope_kind") == "whole" and (subject_id(row) or part_of(fact)):
        return "整坡事实不能挂到局部对象"
    return ""


def canonical_part(value):
    from ..library.slope_attributes import part_key

    if not isinstance(value, str):
        raise ValueError("请从已采用值选择研判对象")
    # Share whole-slope aliases with the archive. Keep a named part's exact
    # label so that one member cannot be substituted for a similar one.
    return value.strip() if part_key(value) else ""


def part_of(scope):
    subject = scope.get("subject")
    return canonical_part(subject.get("part_raw", "")) if isinstance(subject, dict) else ""


def local_observation(row):
    fact = row["fact_scope"]
    return bool((subject_id(row) or part_of(fact)) and fact.get("role") == "observed"
                and row.get("source_kind") in {"document_excerpt", "field_observation"}
                and not row["field_code"].startswith("stability."))


def target_use(row, scope):
    """Scope always comes from the adopted fact, never from a client annotation."""
    target = part_of(scope)
    if same_target(row, scope):
        return "target"
    if not target and not scope["subject"].get("subject_id") and local_observation(row):
        return "local_observation"
    raise ValueError("所选证据的部位或对象与本次研判不同，请分开研判")


def validate_target_use(row, scope):
    use = target_use(row, scope)
    if row.get("scope_use", "target") != use:
        raise ValueError("证据用途与研判对象不符，局部观察只可作补充")
    return use


def fact_context(row):
    scope = row["fact_scope"]
    return (subject_id(row) or part_of(scope), scope.get("stage", ""), scope.get("mode", ""),
            scope.get("method", ""), scope["scenario"]["code"])


def applicable(row, scope, *, scenario="conditional"):
    """Absence of a conflict does not prove a match."""
    if reason := excluded_reason(row):
        raise ValueError(reason)
    if row.get("source_kind") == "manual":
        raise ValueError("人工填写仅作补充说明，不能代替原件或现场观测")
    if validate_target_use(row, scope) != "target":
        raise ValueError("局部观察只可作补充，不能替代整坡参数、判断或核查条件的依据")
    fact = row["fact_scope"]
    check_reference_scope(row, {"scope": scope, "protocol_version": PROTOCOL_VERSION},
                          check_scenario=scenario != "none")
    requires = scenario == "required" or row["field_code"] in STABILITY
    if requires and (fact["scenario"]["status"] != "known"
                     or not fact["scenario"]["code"] or fact["scenario"]["code"] in {"unknown", "other"}
                     or scope["scenario"]["code"] in {"unknown", "other", "not_applicable"}):
        raise ValueError("本项缺少可对应的原文工况")
    if fact.get("stage") == "historical" and not scope.get("time", {}).get("start"):
        raise ValueError("历史资料须选择当时的评价时段")
    if fact.get("stage") in {None, "", "unknown"}:
        raise ValueError("资料阶段不详，不能作为该阶段的判断依据")
    if fact.get("role") in {None, "", "unknown"}:
        raise ValueError("资料用途不详，请区分观测、计算、设计和标准要求")
    if scope.get("time", {}).get("start") and not _bounds(fact["observation_time"]):
        raise ValueError("观测时段不详，不能证明属于指定评价时段")


def exact_measurement(row):
    value = row.get("normalized_value")
    if isinstance(value, dict):
        if set(value) - {"value", "unit"} or not value.get("unit"):
            return None
        unit = value["unit"]
        value = value.get("value")
    else:
        unit = row.get("unit")
    if isinstance(value, bool) or value is None or not unit:
        return None
    try:
        number = Decimal(str(value))
        if number.is_finite():
            return number, unit
    except InvalidOperation:
        pass
    return None


def parameter(row, *, part_raw="", target_id=""):
    fact = row["fact_scope"]
    if subject_id(row) != target_id or (not target_id and part_of(fact) != canonical_part(part_raw)):
        return None
    if excluded_reason(row) or row.get("source_kind") == "manual" or fact.get("stage") in {None, "", "unknown"}:
        return None
    if row["field_code"] != "slope_gradient" and (_incompatible_body(row) or
                                                 fact["scenario"]["code"] not in NORMAL_SCENARIOS):
        return None
    quantity = exact_measurement(row)
    if quantity is None:
        return None
    value, unit = quantity
    for key, (code, role, expected) in PARAMETERS.items():
        if row["field_code"] != code or role != fact.get("role"):
            continue
        if key != "x" and fact.get("symbol", "").casefold() != key:
            continue
        if unit != expected and not (expected == "°" and unit == "deg"):
            continue
        if not value.is_finite() or value < 0 or (key == "x" and value > 90):
            continue
        # No rounding of a source value to fit the JSON trial input.
        if Decimal(str(float(value))) == value:
            return {"name": key, "value": float(value), "unit": expected}
    return None


def bind_parameters(request, rule, selected, scope):
    """Derive the unique per-parameter mapping. Never trust client-written links."""
    method = request["method_id"]
    if is_special(rule):
        from .special_inputs import bind_special
        return bind_special(request, rule, selected, scope)
    parameters = archive_parameters(rule)
    if not parameters or method != rule.get("method_id"):
        raise ValueError("该方法还缺逐参数的档案依据，只能在独立试算中使用")
    if method != "interval_score" and scope["scenario"]["code"] not in NORMAL_SCENARIOS:
        raise ValueError("该条款要求正常或天然工况")
    fixed = rule.get("method_parameters", {})
    inputs = request["inputs"]
    needed = set(inputs) - fixed.keys() - {"scenario"}
    if not needed or not needed <= set(parameters):
        raise ValueError("试算参数与该规则不匹配")
    if method == "stability_gb" and inputs.get("fs", 0) > 1 and "fst" not in inputs:
        raise ValueError("Fs 大于 1 时须有校核要求 Fst 的档案依据或条款固定值")
    if method == "interval_score" and inputs.get("unit") != "deg":
        raise ValueError("坡度试算要求角度单位")
    if any(inputs.get(k) != v for k, v in fixed.items()):
        raise ValueError("试算不得改写固定参数")
    rows = [selected[i] for i in request["evidence_ids"]]
    bindings = {}
    for row in rows:
        applicable(row, scope, scenario="none" if method == "interval_score" else "required")
        p = parameter(row, part_raw=part_of(scope), target_id=scope["subject"].get("subject_id") or "")
        if p is None or p["name"] not in needed or inputs[p["name"]] != p["value"]:
            raise ValueError("试算参数须对应同一用途、符号、单位和数值的已采用档案值")
        issue = slot_issue(row, scope, p["name"], input_slots(rule)[p["name"]])
        if issue:
            raise ValueError(issue)
        if p["name"] in bindings:
            raise ValueError("一个试算参数只能引用一项已核对的值")
        bindings[p["name"]] = row["evidence_id"]
    if len({fact_context(r) for r in rows}) != 1:
        raise ValueError("试算参数属于不同部位、阶段、方法或对象")
    periods = [_bounds(r["fact_scope"]["observation_time"]) for r in rows]
    if len(periods) > 1 and (not all(periods) or max(p[0] for p in periods) > min(p[1] for p in periods)):
        raise ValueError("试算参数的适用时段无法对应，请核对原文")
    if needed != bindings.keys():
        raise ValueError("试算参数缺少对应档案依据：" + "、".join(sorted(needed - bindings.keys())))
    return bindings


def disjoint_references(row):
    support = {r["evidence_id"] for r in row["support"]}
    contrary = {r["evidence_id"] for r in row["counterevidence"]}
    if support & contrary:
        raise ValueError("同一档案事实不能同时支持和反驳同一判断")
    if len(support) != len(row["support"]) or len(contrary) != len(row["counterevidence"]):
        raise ValueError("同一档案事实不能重复计作多条证据")


def slot_issue(row, scope, key, slot):
    """Same decision in preview, packet requirements and citation validation."""
    if row["field_code"] not in slot["fields"]:
        return "字段不对应"
    try:
        applicable(row, scope, scenario=slot["scenario"])
    except ValueError as exc:
        return str(exc)
    code = row["field_code"]
    fact = row["fact_scope"]
    role = fact.get("role")
    if code == "monitoring.measurement" and (key.startswith("trend_") or key in {"creep_confirmed","evidence_consistent"}):
        m = fact.get("measurement", {})
        if (not m.get("metric") or not m.get("direction") or m.get("type") not in {"绝对", "累计", "绝对值", "累计量"}
                or not (m.get("basis") or m.get("datum") or m.get("start"))):
            return "量测须明确测项、方向、绝对或累计口径和共同基准，增量数据需另行核算"
    if slot["kind"] == "parameter":
        if code in STABILITY and _incompatible_body(row):
            return "危岩体的系数不能作为滑坡稳定系数试算"
        if code != "slope_gradient" and not fact.get("method") and slot.get("id"):
            return "须从计算书核实方法和适用对象"
        p = parameter(row, part_raw=part_of(scope), target_id=scope["subject"].get("subject_id") or "")
        if not p or p["name"] != key:
            return "需核对精确值、用途、单位、工况和原文符号"
    elif code in STABILITY:
        if role != {"stability.factor": "computed", "stability.requirement": "requirement",
                    "stability.conclusion": "judgement"}[code]:
            return "计算值、校核要求与原文判断须分开"
    elif role not in ({"judgement", "observed"} if code in {"conclusion", "deformation_signs", "facility_function"}
                      else {"observed"}):
        return "用途不符，需有实际调查依据"
    if code == "conclusion" and key in {"warning", "screen_deformation_color"}:
        if "预警" not in fact.get("topic", ""):
            return "必须是现有正式预警，其他主题的结论不能代替"
    return ""


def check_types(item, evidence, scope, *, fields, slots=None):
    disjoint_references(item)
    rows = [evidence[r["evidence_id"]] for r in item["support"] + item["counterevidence"]]
    for row in rows:
        if not matches(row["field_code"], fields):
            raise ValueError("引用字段与该判断或条件所需的证据类型不符：" + row["field"])
        if slots:
            issues = [slot_issue(row, scope, key, slot) for key, slot in slots.items()
                      if row["field_code"] in slot["fields"] and slot["kind"] in {"parameter", "evidence"}]
            if not issues or all(issues):
                raise ValueError(issues[0] if issues else "本项缺少可引用的对应字段")
        else:
            applicable(row, scope)
    if len({fact_context(r)[:2] for r in rows}) > 1:
        raise ValueError("不可把不同评价部位或阶段合为一个判断")
    return rows


def check_condition(item, evidence, scope):
    cid = item["condition_id"]
    if item.get("basis_kind") == "calculation":
        raise ValueError("本组定性核查条件未绑定计算方法，不能用其他条款的回执代替调查依据")
    slot = reviewed()["PROJECT-DEFORMATION-LOW-GAP"]["slots"][cid]
    rows = check_types(item, evidence, scope, fields=slot["fields"], slots={cid: slot})
    if item["status"] == "unknown":
        return
    if cid == "screen_deformation_color" and not any(r["field_code"] == "conclusion" for r in rows):
        raise ValueError("量测值不能替代正式预警核查依据")
    if cid in {"facilities_function", "screen_structure_large", "screen_structure_medium"}:
        if not any(r["field_code"] not in INVENTORY for r in rows):
            raise ValueError("仅凭有无设施不能判定损毁情况或使用功能")
    if any(r["fact_scope"].get("role") in {"requirement", "design"} for r in rows):
        raise ValueError("设计或要求值不能充当现场核查依据")
    if not scope.get("time", {}).get("start") or any(not _bounds(r["fact_scope"]["observation_time"]) for r in rows):
        raise ValueError("核查条件须有可对应的评价和观测时段，缺少时应标为未知")
    if cid.startswith("trend_") or cid in {"creep_confirmed", "evidence_consistent"}:
        series = defaultdict(list)
        for r in rows:
            measure = exact_measurement(r)
            if matches(r["field_code"], MEASUREMENT) and measure and r["fact_scope"].get("role") == "observed":
                owner = subject_id(r) or r.get("item_key")
                if not owner:
                    raise ValueError("量测须对应同一测点或裂缝")
                group = (r["field_code"], owner, measure[1],
                         tuple(sorted(r["fact_scope"].get("measurement", {}).items())))
                series[group].append((*_bounds(r["fact_scope"]["observation_time"]), measure[0]))
        if not any(any(a[1] < b[0] for a in periods for b in periods) for periods in series.values()):
            raise ValueError("趋势核查须有同一对象、同一量测项、至少两个不重叠的观测时段")
        if cid == "trend_nonaccelerating" and item["status"] == "met":
            for records in series.values():
                points = sorted(records)
                if len(points) < 3:
                    raise ValueError("两个读数只有一个变化区间，比较速率至少须有三个不重叠的观测时段")
                if any(start != end for start, end, _ in points):
                    raise ValueError("观测时段无法确定量测速率，需要明确的观测日期")
                for a, b, c in zip(points, points[1:], points[2:]):
                    first, second = (b[0]-a[0]).days, (c[0]-b[0]).days
                    if min(first, second) <= 0:
                        raise ValueError("同日重复量测不能代替多个观测时段")
                    if abs(c[2]-b[2])*first > abs(b[2]-a[2])*second:
                        raise ValueError("相邻时段量测变化速率增大，不能确认速率平稳或减小，请核实测期和异常原因")
            if not any(r["field_code"] == "deformation_signs" for r in rows):
                raise ValueError("速率记录不能代替变形范围是否异常扩展的现场调查")
        if not cid.startswith("trend_") and not any(not matches(r["field_code"], MEASUREMENT) for r in rows):
            raise ValueError("该条件须同时引用调查和趋势量测依据")
