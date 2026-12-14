"""Versioned evidence scope and review contract, not a semantic truth checker.

The assessment window says what is being asked.  It is never copied into an
observation's date, location or scenario.  Unknown source metadata stays unknown.
"""
from __future__ import annotations

import calendar
import copy
from datetime import date
import re


PROTOCOL_VERSION = "slopekg.hybrid-evidence/2"
BASIS_KINDS = {"direct_source", "calculation", "interpretation", "missing_evidence"}
SOURCE_KINDS = {"document_excerpt", "field_observation", "manual"}
SCENARIOS = {"natural", "normal", "rainfall", "saturated", "storm", "seismic", "unknown", "other", "not_applicable"}
STAGES = {"current", "design", "as_built", "historical", "unknown"}
ROLES = {"observed", "computed", "requirement", "design", "judgement", "unknown"}


def is_v2(packet):
    return packet.get("protocol_version") == PROTOCOL_VERSION


def object_id(scope):
    subject = scope.get("subject", {})
    return subject.get("canonical_object_id") if isinstance(subject, dict) else subject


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


def assessment_period(value):
    """Keep the requested window as supplied. It never sets an evidence observation date."""
    if not isinstance(value, dict):
        raise ValueError('请选择资料对应的评价时段')
    precision = value.get('precision', 'day')
    if precision not in ('day', 'month', 'unknown'):
        raise ValueError('评价时段请选择日期、月份或时间不详')
    if precision != 'unknown' and (not value.get('start') or not value.get('end')):
        raise ValueError('请填写评价时段的起止日期或月份')
    period = _time({**value, 'precision': precision}, '评价时段')
    if precision == 'day':
        return {'start': period['start'], 'end': period['end']}
    return period


def normalize_fact_scope(value=None, *, object_id=None):
    """Normalize supplied metadata without deriving observation dates from a case.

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
        raise ValueError("已知工况须保留原文")
    if status == "unknown" and code:
        raise ValueError("未知工况不能填写推测编码")
    if status == "not_applicable" and (raw or code):
        raise ValueError("工况不适用时不能填写工况原文或编码")
    result = {
        "subject": {"canonical_object_id": identifier,
                    "part_raw": _string(subject.get("part_raw", ""), "部位原文")},
        "scope_kind": "unknown",
        "observation_time": _time(value.get("observation_time"), "观测时间"),
        "report_time": _time(value.get("report_time"), "报告时间"),
        "scenario": {"raw": raw, "status": status, "code": code},
    }
    if subject.get("subject_id") is not None:
        result["subject"]["subject_id"] = _string(subject["subject_id"], "局部对象编号", required=True)
    if "measurement" in value:
        measurement = value["measurement"]
        allowed = {"metric", "type", "basis", "direction", "datum", "start"}
        if not isinstance(measurement, dict) or set(measurement) - allowed:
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


def validate_fact_scope(scope, *, object_id=None):
    if not isinstance(scope, dict) or not isinstance(scope.get("subject"), dict):
        raise ValueError("证据须保留独立事实范围，不能使用评价范围代替")
    if not scope["subject"].get("canonical_object_id"):
        raise ValueError("事实范围缺少已核对边坡身份")
    return normalize_fact_scope(scope, object_id=object_id)


def _bounds(period):
    """Bounds are used only to detect disjoint periods, never saved as observations."""
    if period["precision"] == "unknown":
        return None
    first, last = period["start"], period["end"]
    if period["precision"] == "year":
        return date.fromisoformat(first + "-01-01"), date.fromisoformat(last + "-12-31")
    if period["precision"] == "month":
        year, month = map(int, last.split("-"))
        return date.fromisoformat(first + "-01"), date(year, month, calendar.monthrange(year, month)[1])
    return date.fromisoformat(first), date.fromisoformat(last)


def check_reference_scope(row, packet, *, check_scenario=True):
    """Reject known conflicts; unknown scope does not become a proven match."""
    if not is_v2(packet):
        if row.get("scope") != packet["scope"]:
            raise ValueError("evidence must match case object, time and scenario")
        return
    actual = validate_fact_scope(row.get("fact_scope"), object_id=object_id(packet["scope"]))
    wanted_scenario = packet["scope"].get("scenario", {})
    wanted_code = wanted_scenario.get("code") if isinstance(wanted_scenario, dict) else wanted_scenario
    actual_code = actual["scenario"]["code"]
    wanted_part = packet["scope"].get("subject", {}).get("part_raw")
    wanted_stage = packet["scope"].get("stage")
    wanted_id = packet["scope"].get("subject", {}).get("subject_id")
    if wanted_id and row.get("subject_id") != wanted_id:
        raise ValueError("证据属于其他局部对象")
    if not wanted_id and wanted_part and actual["subject"]["part_raw"] != wanted_part:
        raise ValueError("原文部位与本次评价不同，请按部位分别核查")
    if wanted_stage and actual.get("stage") != wanted_stage:
        raise ValueError("原文阶段与本次评价不同，设计与现状不能混用")
    if (check_scenario and actual_code and wanted_code not in {None, "", "unknown", "not_applicable"}
            and actual_code != wanted_code):
        raise ValueError("原文已知工况与本次评价不同，不能作为同工况依据")
    actual_time = _bounds(actual["observation_time"])
    wanted_time = packet["scope"].get("time", {})
    if actual_time and isinstance(wanted_time, dict) and wanted_time.get("start") and wanted_time.get("end"):
        start, end = _bounds({"precision": "day", **wanted_time})
        if actual_time[1] < start or actual_time[0] > end:
            raise ValueError("原文观测时间与评价时段不相交，不能作为同时段依据")


def validate_basis(row, *, condition=False, calculation_ids=()):
    kind = row.get("basis_kind")
    if kind not in BASIS_KINDS:
        raise ValueError("逐项依据须声明 basis_kind：direct_source、calculation、interpretation 或 missing_evidence")
    if kind == "missing_evidence":
        if not condition or row.get("status") != "unknown":
            raise ValueError("缺证据只能记录为 unknown，不能据此否定条件或提出候选")
    refs = row.get("calculation_refs", [])
    if not isinstance(refs, list) or any(not isinstance(r, str) or r not in calculation_ids for r in refs):
        raise ValueError("逐项计算依据必须引用本次已校验回执")
    if kind == "calculation" and not refs:
        raise ValueError("计算依据缺少本项计算回执")
    if refs and kind != "calculation":
        raise ValueError("引用计算回执的项目应明确标记为 calculation")


def has_unresolved_calculation(result):
    """A successful job can contain a receipt with no usable value, including a rule gap."""
    for receipt in result.get("calculations", []):
        calculation = receipt.get("result") or {}
        if calculation.get("status") != "ok" or calculation.get("value") is None:
            return True
    return False


def review_items(assessment, calculations=()):
    """Stable targets within one immutable result; not automatic fact approval."""
    answer = assessment or {}
    rows = []
    for index, judgment in enumerate(answer.get("judgments", [])):
        rows.append({"item_id": f"judgment:{index}", "kind": "judgment",
                     "title": judgment["label"], "rule_id": judgment["rule_id"],
                     "basis_kind": judgment.get("basis_kind"), "reason": judgment.get("reason", ""),
                     "support": copy.deepcopy(judgment.get("support", [])),
                     "counterevidence": copy.deepcopy(judgment.get("counterevidence", []))})
    for check in answer.get("rule_checks", []):
        for item in check["conditions"]:
            rows.append({"item_id": f"condition:{check['rule_id']}:{item['condition_id']}",
                         "kind": "condition", "rule_id": check["rule_id"],
                         "title": item.get("title", item["condition_id"]), "proposed_status": item["status"],
                         "basis_kind": item.get("basis_kind"), "reason": item.get("reason", ""),
                         "support": copy.deepcopy(item.get("support", [])),
                         "counterevidence": copy.deepcopy(item.get("counterevidence", []))})
    for index, missing in enumerate(answer.get("missing", [])):
        if isinstance(missing, dict):
            rows.append({"item_id": f"missing:{index}", "kind": "missing",
                         "title": "本次选定证据未提供：" + missing["item"],
                         "rule_id": missing["rule_id"], "reason": missing.get("reason", "")})
    if not assessment:
        for receipt in calculations:
            rows.append({"item_id": "calculation:" + receipt["receipt_id"], "kind": "calculation",
                         "title": "核对计算输入、工况与回执", "receipt_id": receipt["receipt_id"]})
    return rows
