"""Freeze an engineer-supplied calculation sheet with explicit archive links.

Only exact adopted material readings can be copied from the archive. Geometry,
loading and iteration controls belong to this trial; they never become archive
facts. The user confirms which readings apply to each row of the sheet.
"""
from decimal import Decimal
import re

from .assessment_calculations import NORMAL_SCENARIOS, _input_schemas, prepare_rule_inputs
from .evidence_binding import applicable, exact_measurement, same_target
from .rule_inputs import input_slots, is_special


MATERIALS = {"material.cohesion": ("c_kpa", {"kPa", "kN/m²"}),
             "material.friction_angle": ("phi_deg", {"°", "deg"})}


def material_input(row):
    definition = MATERIALS.get(row["field_code"])
    if (not definition or row["fact_scope"].get("role") != "observed"
            or row.get("source_kind") == "manual" or row["fact_scope"].get("stage") in {None, "", "unknown"}):
        return None
    quantity = exact_measurement(row)
    if not quantity or quantity[1] not in definition[1] or quantity[0] < 0:
        return None
    if Decimal(str(float(quantity[0]))) != quantity[0]:
        return None
    return {"name": definition[0], "value": float(quantity[0]), "unit": quantity[1]}


def _require_inputs(data, schema, prefix=""):
    properties = schema["properties"]
    required = list(schema.get("required", []))
    if data.get("pw_kn_m"):
        required.append("water_surface_angle_deg")
    if data.get("t0_kn_m") or data.get("e0_kn"):
        required.append("alpha0_deg")
    missing = [properties[k].get("title", k) for k in required if k not in data]
    if missing:
        raise ValueError(prefix + "专项计算缺少" + "、".join(missing) + "，未填写不能算作零")
    if schema.get("oneOf") and sum(set(option["required"]) <= data.keys() for option in schema["oneOf"]) != 1:
        raise ValueError("请选择给定稳定系数正算或给定区间反算，二者只可填一项")
    for i, row in enumerate(data.get("slices", []), 1):
        _require_inputs(row, properties["slices"]["items"], f"第 {i} 个条块")


def bind_special(request, rule, selected, scope):
    method = request["method_id"]
    if method != rule.get("method_id") or not is_special(rule):
        raise ValueError("未核定此方法和规则修订的专项参数")
    inputs = request["inputs"]
    fixed = rule.get("method_parameters", {})
    if inputs != prepare_rule_inputs(method, fixed, inputs, allow_fixed=True):
        raise ValueError("试算输入与当时的指标定义不一致")
    _require_inputs(inputs, _input_schemas()[method])
    if inputs.get("scenario") not in NORMAL_SCENARIOS or inputs["scenario"] != scope["scenario"]["code"]:
        raise ValueError("专项计算要求与本次评价相同的明确正常或天然工况")
    sheet = request.get("special")
    if not isinstance(sheet, dict) or set(sheet) != {"section", "surface", "links"}:
        raise ValueError("专项计算需明确剖面、滑面与每项取值出处")
    if not all(isinstance(v, str) and v.strip() for v in
               [sheet["section"], sheet["surface"], request.get("parameter_basis")]):
        raise ValueError("请填写剖面、滑面以及本次专项参数的计算书出处或给定依据")
    links = sheet["links"]
    if (not isinstance(links, dict) or not links
            or not all(isinstance(eid, str) for eid in links.values())
            or set(links.values()) != set(request["evidence_ids"])):
        raise ValueError("专项计算需逐项关联已采用的材料参数，纯手工输入请使用独立试算")
    slots = input_slots(rule)
    stages = set()
    groups = {}
    for key, eid in links.items():
        match = re.fullmatch(r"(?:slices\[(0|[1-9][0-9]{0,3})\]\.)?(c_kpa|phi_deg)", key)
        if not match:
            raise ValueError("专项档案参数名无效")
        index, name = match.groups()
        if index is not None:
            if "slices" in fixed or int(index) >= len(inputs.get("slices", [])):
                raise ValueError("条分序号超出原表或企图改写固定参数")
            data = inputs["slices"][int(index)]
            slot = "slices[]." + name
        else:
            data, slot = inputs, name
        row = selected[eid]
        if key in fixed or row["field_code"] not in slots.get(slot, {}).get("fields", []):
            raise ValueError("该计算方法不接受此档案字段")
        if not same_target(row, scope):
            raise ValueError("专项参数的归属与本次对象不一致")
        applicable(row, scope, scenario="required")
        param = material_input(row)
        if not param or param["name"] != name or data.get(name) != param["value"]:
            raise ValueError("专项参数值、单位、限定或用途与档案不一致")
        fact = row["fact_scope"]
        stages.add(fact.get("stage"))
        # The row can contain c and phi only from the same material, test
        # purpose and observation. Separate slices may use different strata.
        group = (row.get("subject_id"), row.get("item_key"), fact.get("mode"), fact.get("method"),
                 fact.get("parameter_kind"), fact.get("observation_time", {}).get("start"),
                 fact.get("observation_time", {}).get("end"))
        if groups.setdefault(index, group) != group:
            raise ValueError("同一条分不能混用不同材料、时点或取值依据")
    if len(stages) != 1:
        raise ValueError("专项计算不能混用不同阶段的材料参数")
    return dict(links)


def input_provenance(inputs, rule, links):
    """Account for each literal, even an explicit zero or a solver override."""
    paths = {}

    def visit(value, path):
        if isinstance(value, dict):
            for key, element in value.items():
                visit(element, path + "." + key if path else key)
        elif isinstance(value, list):
            for i, element in enumerate(value):
                visit(element, f"{path}[{i}]")
        else:
            key = path.partition("[")[0].partition(".")[0]
            if key in rule.get("method_parameters", {}):
                paths[path] = {"source": "rule"}
            elif path in links:
                paths[path] = {"source": "archive", "evidence_id": links[path]}
            else:
                paths[path] = {"source": "case_input"}

    visit(inputs, "")
    return paths
