"""Typed links from an adopted fact to a trial parameter or rule condition.

An exact code is a type restriction, not proof of an engineering conclusion.
Unclassified, qualified and out-of-scope data can document gaps, never a number.
"""
from collections import defaultdict
from decimal import Decimal, InvalidOperation

from .assessment_calculations import NORMAL_SCENARIOS
from .evidence_contract import _bounds, check_reference_scope, PROTOCOL_VERSION


# The only parameters currently represented by the archive contract. Other
# methods remain available for independent trial, without an assessment claim.
PARAMETERS = {
    "fs": ("stability.factor", "computed", "1"),
    "fst": ("stability.requirement", "requirement", "1"),
    "ks": ("stability.requirement", "requirement", "1"),
    "x": ("slope_gradient", "observed", "°"),
}
METHOD_INPUTS = {
    "stability_gb": ("fs", "fst"), "stability_3334": ("fs", "ks"), "interval_score": ("x",),
}

DEFORMATION = ("overall_slope_deformation_severity", "vegetation_condition.deformation_description",
               "vegetation_condition.has_deformation_sign", "cracks.", "uplifts.", "collapses.")
FACILITY = ("facility_damages.", "protection_engineering.")
MEASUREMENT = ("cracks.items.offset_mm", "cracks.items.width_mm", "cracks.items.length_m", "collapses.items.volume_m3")
DRAINAGE = ("piping_or_seepage.", "protection_engineering.drainage_facility_types")
STABILITY = ("stability.factor", "stability.conclusion")
IMPACT = ("traffic_condition", "disaster_history.", "road_slope_relation")
HAZARD = ("disaster_history.disaster_types", "collapses.exists", "collapses.items.")
CONDITION_FIELDS = {
    "deformation_stage": DEFORMATION,
    "creep_confirmed": DEFORMATION + MEASUREMENT,
    "screen_deformation_color": ("conclusion",),
    "screen_deformation_large": DEFORMATION,
    "screen_deformation_medium": DEFORMATION,
    "screen_structure_large": ("facility_damages.",),
    "screen_structure_medium": ("facility_damages.",),
    "deformation_minor_local": DEFORMATION,
    "deformation_no_overall_signs": DEFORMATION,
    "trend_multiple_periods": MEASUREMENT,
    "trend_slow_accumulation": MEASUREMENT,
    "trend_nonaccelerating": MEASUREMENT,
    "facilities_inventory": FACILITY,
    "facilities_function": ("facility_damages.",),
    "stability_conditions_checked": STABILITY,
    "natural_drainage_checked": DRAINAGE,
    "consequences_minor": IMPACT,
    "evidence_consistent": DEFORMATION + MEASUREMENT,
}


def matches(code, patterns):
    return any(code.startswith(p) if p.endswith(".") else code == p for p in patterns)


def archive_parameters(rule):
    """A generic interval table cannot identify what x measures from units alone."""
    method = rule.get("method_id")
    if method == "interval_score":
        if rule.get("method_parameters", {}).get("unit") != "deg":
            return ()
        binding = rule.get("context", {}).get("archive_inputs")
        # The two published angle tables predate typed bindings. Their seed
        # hashes are pinned by a subsequent, versioned standards update.
        if binding is None and rule.get("id", rule.get("rule_id")) in {"APPENDIX-9-ANGLE", "APPENDIX-10-ANGLE"}:
            if rule.get("input_requirements") == ["已核定的原始坡度字段x（deg），范围0～90°"]:
                binding = {"x": "slope_gradient"}
        if binding != {"x": "slope_gradient"}:
            return ()
    return METHOD_INPUTS.get(method, ())


def rule_fields(rule):
    if rule.get("kind") == "incomplete":
        return ()
    if rule.get("evaluation_policy"):
        return tuple(dict.fromkeys(k for fields in CONDITION_FIELDS.values() for k in fields))
    if rule.get("method_id"):
        return tuple(PARAMETERS[k][0] for k in archive_parameters(rule)
                     if k not in rule.get("method_parameters", {}))
    return {
        "deformation_stage": DEFORMATION + DRAINAGE, "deformation_possible": DEFORMATION,
        "risk": ("conclusion",),
        "score": ("slope_height_m", "slope_gradient", "slope_structure", "material_nature"),
        "structural_condition": ("facility_damages.",), "development": HAZARD + DEFORMATION + STABILITY + DRAINAGE + ("body.failure_mode", "slope_gradient"),
        "blockage": ("river_relation.", "collapses.", "piping_or_seepage."),
        "stability": STABILITY,
    }.get(rule.get("output_kind"), ())


def archive_slots(rule):
    """The same named slots drive the picker, frozen gaps and rule reader."""
    if rule.get("kind") == "incomplete":
        return []
    policy = rule.get("evaluation_policy")
    if policy:
        return [(c["id"], c["title"], CONDITION_FIELDS[c["id"]]) for c in policy["conditions"]]
    if rule.get("method_id"):
        labels = {"fs": "计算结果 Fs", "fst": "校核要求 Fst（Fs 大于 1 时）",
                  "ks": "校核要求 Ks", "x": "精确坡度（°）"}
        return [(key, labels[key], (PARAMETERS[key][0],)) for key in archive_parameters(rule)
                if key not in rule.get("method_parameters", {})]
    fields = rule_fields(rule)
    return [("judgment", "核查线索", fields)] if fields else []


def archive_guide(rule, fields):
    """Labels may be edited; never infer a machine binding from a displayed name."""
    slots = []
    for key, label, patterns in archive_slots(rule):
        codes = [f["code"] for f in fields if f["selectable"] and matches(f["code"], patterns)]
        slots.append({"name": label, "slot": key, "codes": codes})
    used = {code for slot in slots for code in slot["codes"]}
    return {"slots": slots, "standalone_only": bool(rule.get("method_id") and not slots),
            "parameters": list(archive_parameters(rule)),
            "fields": {f["code"]: {"label": f["label_path"], "description": f["description"],
                                     "unit": f.get("unit", "")} for f in fields if f["code"] in used}}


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
    return bool(part_of(fact) and fact.get("role") == "observed"
                and row.get("source_kind") in {"document_excerpt", "field_observation"}
                and not row["field_code"].startswith("stability."))


def target_use(row, scope):
    """Scope always comes from the adopted fact, never from a client annotation."""
    target = part_of(scope)
    if part_of(row["fact_scope"]) == target:
        return "target"
    if not target and local_observation(row):
        return "local_observation"
    raise ValueError("所选证据的部位或对象与本次研判不同，请分开研判")


def validate_target_use(row, scope):
    use = target_use(row, scope)
    if row.get("scope_use", "target") != use:
        raise ValueError("证据用途与研判对象不符，局部观察只可作补充")
    return use


def fact_context(row):
    scope = row["fact_scope"]
    return (part_of(scope), scope.get("stage", ""), scope.get("mode", ""),
            scope["scenario"]["code"])


def applicable(row, scope):
    """Absence of a conflict does not prove a match."""
    if row.get("source_kind") == "manual":
        raise ValueError("人工填写仅作补充说明，不能代替原件或现场观测")
    if validate_target_use(row, scope) != "target":
        raise ValueError("局部观察只可作补充，不能替代整坡参数、判断或核查条件的依据")
    check_reference_scope(row, {"scope": scope, "protocol_version": PROTOCOL_VERSION})
    fact = row["fact_scope"]
    if not fact["scenario"]["code"] or fact["scenario"]["code"] in {"unknown", "other"}:
        raise ValueError("缺少可对应的原文工况，请在档案中核对")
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


def parameter(row, *, part_raw=""):
    fact = row["fact_scope"]
    if part_of(fact) != canonical_part(part_raw):
        return None
    if row.get("source_kind") == "manual" or fact.get("stage") in {None, "", "unknown"}:
        return None
    if fact["scenario"]["code"] not in NORMAL_SCENARIOS:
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
    parameters = archive_parameters(rule)
    if not parameters or method != rule.get("method_id"):
        raise ValueError("该方法还缺逐参数的档案依据，只能在独立试算中使用")
    if scope["scenario"]["code"] not in NORMAL_SCENARIOS:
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
        applicable(row, scope)
        p = parameter(row, part_raw=part_of(scope))
        if p is None or p["name"] not in needed or inputs[p["name"]] != p["value"]:
            raise ValueError("试算参数须对应同一用途、符号、单位和数值的已采用档案值")
        if p["name"] in bindings:
            raise ValueError("一个试算参数只能引用一项已核对的值")
        bindings[p["name"]] = row["evidence_id"]
    if len({(*fact_context(r), r.get("item_key", "")) for r in rows}) != 1:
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


def check_types(item, evidence, scope, *, fields):
    disjoint_references(item)
    rows = [evidence[r["evidence_id"]] for r in item["support"] + item["counterevidence"]]
    for row in rows:
        applicable(row, scope)
        if fields and not matches(row["field_code"], fields):
            raise ValueError("引用字段与该判断或条件所需的证据类型不符：" + row["field"])
    if len({fact_context(r)[:2] for r in rows}) > 1:
        raise ValueError("不可把不同评价部位或阶段合为一个判断")
    return rows


def check_condition(item, evidence, scope):
    cid = item["condition_id"]
    if item.get("basis_kind") == "calculation":
        raise ValueError("本组定性核查条件未绑定计算方法，不能用其他条款的回执代替调查依据")
    rows = check_types(item, evidence, scope, fields=CONDITION_FIELDS[cid])
    if item["status"] == "unknown":
        return
    if any(r["fact_scope"].get("role") in {"requirement", "design"} for r in rows):
        raise ValueError("设计或要求值不能充当现场核查依据")
    if not scope.get("time", {}).get("start") or any(not _bounds(r["fact_scope"]["observation_time"]) for r in rows):
        raise ValueError("核查条件须有可对应的评价和观测时段，缺少时应标为未知")
    if cid.startswith("trend_") or cid in {"creep_confirmed", "evidence_consistent"}:
        dates = defaultdict(list)
        for r in rows:
            measure = exact_measurement(r)
            if matches(r["field_code"], MEASUREMENT) and measure and r["fact_scope"].get("role") == "observed":
                dates[(r["field_code"], r.get("item_key"), measure[1])].append(_bounds(r["fact_scope"]["observation_time"]))
        if not any(any(a[1] < b[0] for a in periods for b in periods) for periods in dates.values()):
            raise ValueError("趋势核查须有同一对象、同一量测项、至少两个不重叠的观测时段")
        if cid == "trend_nonaccelerating" and not any(
                any(any(a[1] < b[0] for a in periods) and any(b[1] < c[0] for c in periods)
                    for b in periods) for periods in dates.values()):
            raise ValueError("两个读数只有一个变化区间，比较速率至少须有三个不重叠的观测时段")
        if not cid.startswith("trend_") and not any(not matches(r["field_code"], MEASUREMENT) for r in rows):
            raise ValueError("该条件须同时引用调查和趋势量测依据")
