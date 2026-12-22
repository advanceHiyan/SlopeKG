"""Source identity, time, stage and scenario shared by recognition and dossier entry."""
from datetime import date
import re

from ..models.prompts import FormFeedback


SCENARIOS = {"natural", "normal", "rainfall", "saturated", "storm", "seismic", "unknown", "other", "not_applicable"}
STAGES = {"current", "design", "as_built", "historical", "unknown"}
ROLES = {"observed", "computed", "requirement", "design", "judgement", "unknown"}


def _string(value, field, *, required=False):
    if value is None and not required:
        return ""
    if not isinstance(value, str) or (required and not value.strip()):
        raise ValueError(field + "必须是" + ("非空" if required else "") + "文字")
    return value.strip()


def _time(value, field):
    if value is None:
        value = {}
    if not isinstance(value, dict):
        raise ValueError(field + "必须分别记录原文、日期和精度")
    precision = value.get("precision", "unknown")
    if precision not in {"unknown", "day", "month", "year", "range"}:
        raise ValueError(field + "的日期精度无效")
    raw = _string(value.get("raw", ""), field + "原文")
    start, end = value.get("start") or None, value.get("end") or None
    if precision == "unknown":
        if start is not None or end is not None:
            raise ValueError(field + "未知时不能填写推测日期")
    else:
        pattern = {"year": r"\d{4}", "month": r"\d{4}-\d{2}"}.get(precision, r"\d{4}-\d{2}-\d{2}")
        if not isinstance(start, str) or not re.fullmatch(pattern, start):
            raise ValueError(field + "的日期必须保留原文精度")
        end = end or start
        if not isinstance(end, str) or not re.fullmatch(pattern, end):
            raise ValueError(field + "的结束日期必须保留相同精度")
        for text in (start, end):
            date.fromisoformat(text + ("-01-01" if precision == "year" else "-01" if precision == "month" else ""))
        if start > end:
            raise ValueError(field + "的起止日期倒置")
    return {"raw": raw, "start": start, "end": end, "precision": precision}


def normalize_fact_scope(value=None, *, object_id=None):
    """Normalize source metadata without inferring dates or conditions.

    ``object_id`` may be supplied only by a resolved library identity.  Callers
    cannot use it to overwrite a conflicting object already in the source scope.
    """
    if value is None:
        value = {}
    if not isinstance(value, dict):
        raise ValueError("事实范围必须是结构化记录")
    subject = value.get("subject") or {}
    scenario = value.get("scenario") or {}
    if not isinstance(subject, dict) or not isinstance(scenario, dict):
        raise ValueError("事实对象和工况必须分别记录")
    supplied_id = subject.get("canonical_object_id")
    if supplied_id and object_id and supplied_id != object_id:
        raise ValueError("事实对象与边坡身份不一致")
    identifier = supplied_id or object_id
    _string(identifier, "事实所属边坡", required=True)
    status = scenario.get("status", "unknown")
    if status not in {"known", "unknown", "not_applicable"}:
        raise ValueError("事实工况状态无效")
    raw = _string(scenario.get("raw", ""), "工况原文")
    code = _string(scenario.get("code", ""), "工况编码")
    if status == "known" and not raw:
        raise ValueError(FormFeedback.KNOWN_SCENARIO)
    if status == "unknown" and code:
        raise ValueError(FormFeedback.UNKNOWN_SCENARIO)
    if status == "not_applicable" and (raw or code):
        raise ValueError(FormFeedback.NOT_APPLICABLE)
    result = {
        "subject": {"canonical_object_id": identifier,
                    "part_raw": _string(subject.get("part_raw", ""), "部位原文")},
        "scope_kind": "unknown",
        "observation_time": _time(value.get("observation_time"), "观测时间"),
        "report_time": _time(value.get("report_time"), "报告时间"),
        "scenario": {"raw": raw, "status": status, "code": code},
    }
    if "key" in scenario:
        # A separate, explicitly declared load/test condition. Keep the original
        # heading in raw so changes in its wording never alter the declaration.
        key = _string(scenario["key"], "工况限定")
        if key:
            if status != "known" or len(key) > 500 or len(key.splitlines()) != 1:
                raise ValueError("工况限定须与已知工况一起填写，且为单行短文本")
            result["scenario"]["key"] = key
    if subject.get("subject_id") is not None:
        result["subject"]["subject_id"] = _string(subject["subject_id"], "局部对象编号", required=True)
    if "calculation_unit" in value:
        unit = _string(value["calculation_unit"], "计算单元")
        if len(unit) > 200 or "\n" in unit or "\r" in unit:
            raise ValueError(FormFeedback.CALCULATION_UNIT)
        if unit:
            result["calculation_unit"] = unit
    if "related_subjects" in value:
        members = value["related_subjects"]
        if not isinstance(members, list):
            raise ValueError(FormFeedback.MEMBER_LIST)
        ids = [_string(s, "组合成员编号", required=True) for s in members]
        if ids:
            if len(ids) < 2 or len(set(ids)) != len(ids):
                raise ValueError(FormFeedback.DISTINCT_MEMBERS)
            result["related_subjects"] = sorted(ids)
    if "measurement" in value:
        measurement = value["measurement"]
        allowed = {"metric", "type", "basis", "direction", "datum", "start"}
        if (not isinstance(measurement, dict) or set(measurement) - allowed
                or any(not isinstance(v, str) for v in measurement.values())):
            raise ValueError("监测量说明无效")
        result["measurement"] = {k: _string(v, "监测量说明") for k, v in measurement.items()}
    for key, label, options in (("stage", "阶段", STAGES), ("role", "取值用途", ROLES),
                                ("scope_kind", "范围类别", {"whole", "local", "unknown"}),
                                ("symbol", "原文符号", None), ("mode", "破坏模式", None),
                                ("method", "计算方法", None), ("topic", "主题", None),
                                ("parameter_kind", "参数定义", None), ("measure_kind", "设防类别", None),
                                ("note", "范围说明", None)):
        if key in value:
            text = _string(value[key], label)
            if text and options is not None and text not in options:
                raise ValueError(label + "无效")
            if text:
                result[key] = text
    return result
