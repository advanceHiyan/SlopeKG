"""Allowed inputs, operators and priorities for manual screening rules."""
from copy import deepcopy
from typing import Any


RULE_FIELD_SPECS: list[dict[str, Any]] = [
    {"code": "hazard_type", "label": "灾害类型", "type": "text"},
    {"code": "hazard_body", "label": "灾害体/隐患体", "type": "text"},
    {"code": "slope_type", "label": "边坡类型", "type": "text"},
    {"code": "material_nature", "label": "材料类型", "type": "text"},
    {"code": "slope_height_m", "label": "坡高（m）", "type": "number"},
    {"code": "slope_gradient_deg", "label": "坡度（°）", "type": "number"},
    {"code": "slope_aspect_deg", "label": "坡向（°）", "type": "number"},
    {"code": "slope_structure_code", "label": "斜坡结构", "type": "text"},
    {"code": "overall_slope_deformation_severity", "label": "总体变形严重程度", "type": "text"},
    {"code": "observed_terms", "label": "异常迹象", "type": "text"},
    {"code": "stability_factor", "label": "稳定系数 Fs", "type": "number"},
    {"code": "stability_status", "label": "稳定状态", "type": "text"},
    {"code": "consequence_level", "label": "暴露后果等级", "type": "text"},
    {"code": "protection_condition", "label": "防护设施现状", "type": "text"},
    {"code": "rainfall", "label": "近期降雨", "type": "text"},
    {"code": "groundwater", "label": "近期地下水/渗水", "type": "text"},
]

RULE_FIELDS = {row["code"]: row for row in RULE_FIELD_SPECS}

RULE_OPERATORS = {
    "eq": "等于", "neq": "不等于", "contains": "包含", "in": "属于任一值",
    "gt": "大于", "gte": "大于等于", "lt": "小于", "lte": "小于等于", "exists": "已有值",
}


def manual_schema() -> dict[str, Any]:
    payload = {
        "rule_fields": RULE_FIELD_SPECS,
        "rule_operators": [{"code": code, "label": label} for code, label in RULE_OPERATORS.items()],
        "rule_outputs": [
            {"code": "P1", "label": "P1 优先复核"}, {"code": "P2", "label": "P2 重点复核"},
            {"code": "P3", "label": "P3 常规复核"}, {"code": "P4", "label": "P4 资料补录"},
        ],
        "boundary": "结构化规则只影响P1-P4人工复核优先级，不生成正式风险等级。复杂公式和自然语言逻辑可登记，但不会自动执行。",
    }
    return deepcopy(payload)
