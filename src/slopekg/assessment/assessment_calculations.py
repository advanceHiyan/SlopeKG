"""Source-specific, deterministic trial calculations, independent of storage/models.

For D30, W/Q are total forces for the explicitly supplied out-of-plane
``width_m``.  Cohesion (kPa = kN/m²) is therefore multiplied by that width.
3334 uses force per metre and must not be supplied the D30 force convention.
These methods evaluate a supplied geometry; none searches for a critical slip
surface or infers engineering parameters or applicability from missing data.
"""
from __future__ import annotations

from copy import deepcopy
from functools import lru_cache
import math
from typing import Any


VERSION = "1.0.0-trial"
PROJECT_VERSION = "1.1.0-project-20261127-formula"
PROJECT_METHODS = {"circular_project_20261127", "planar_project_20261127"}
NORMAL_SCENARIOS = {"normal", "natural"}


class _Missing(ValueError):
    def __init__(self, *paths: str):
        self.paths = list(paths)
        super().__init__("缺少输入：" + "、".join(paths))


class _NotApplicable(ValueError):
    """An explicit input lies outside a method's supported trial scope."""


def _number(obj: dict, key: str, path: str = "", *, minimum=None,
            positive=False, maximum=None) -> float:
    name = path + key
    if key not in obj or obj[key] is None:
        raise _Missing(name)
    value = obj[key]
    try:
        finite = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        finite = False
    if not finite:
        raise ValueError(f"{name} 必须是有限数值（不接受布尔值或数字字符串）")
    if positive and value <= 0 or minimum is not None and value < minimum:
        raise ValueError(f"{name} 超出允许的下界")
    if maximum is not None and value > maximum:
        raise ValueError(f"{name} 超出允许的上界")
    return float(value)


def _keys(obj: dict, allowed: set[str], path: str = "") -> None:
    extra = obj.keys() - allowed
    if extra:
        raise ValueError(f"{path}含未支持的字段：{', '.join(sorted(extra))}")


def _scenario(data: dict) -> None:
    if not data.get("scenario"):
        raise _Missing("scenario")
    if not isinstance(data["scenario"], str):
        raise ValueError("scenario 必须为字符串")


def _angles(row: dict, prefix: str) -> tuple[float, float]:
    alpha = _number(row, "alpha_deg", prefix)
    phi = _number(row, "phi_deg", prefix, minimum=0)
    if not -90 < alpha < 90 or phi >= 90:
        raise ValueError(f"{prefix}倾角应在(-90,90)°，摩擦角应在[0,90)°")
    return math.radians(alpha), math.radians(phi)


def _slices(data: dict, method: str) -> list[dict]:
    if "slices" not in data or data["slices"] is None:
        raise _Missing("slices")
    raw = data["slices"]
    if not isinstance(raw, list) or not raw or len(raw) > 10000:
        raise ValueError("slices 必须为非空条分数组，最多10000条")
    fields = {
        "bishop_d30": {"b_m", "c_kpa", "phi_deg", "alpha_deg", "w_kn", "q_kn"},
        "imbalance_d30": {"l_m", "c_kpa", "phi_deg", "alpha_deg", "wq_kn"},
        "thrust_3334": {"l_m", "c_kpa", "phi_deg", "alpha_deg", "w_kn_m"},
    }[method]
    missing = [f"slices[{i}].{k}" for i, row in enumerate(raw) if isinstance(row, dict)
               for k in sorted(fields) if k not in row or row[k] is None]
    if missing:
        raise _Missing(*missing)
    result = []
    for i, row in enumerate(raw):
        prefix = f"slices[{i}]."
        if not isinstance(row, dict):
            raise ValueError(prefix + "必须为对象")
        _keys(row, fields, prefix)
        a, phi = _angles(row, prefix)
        item = {"alpha": a, "tan_phi": math.tan(phi),
                "c": _number(row, "c_kpa", prefix, minimum=0)}
        if method == "bishop_d30":
            item["length"] = _number(row, "b_m", prefix, positive=True)
            w = _number(row, "w_kn", prefix, positive=True)
            q = _number(row, "q_kn", prefix)
            item["weight"] = w + q
            if item["weight"] <= 0:
                raise ValueError(prefix + "w_kn+q_kn 必须为正")
        else:
            item["length"] = _number(row, "l_m", prefix, positive=True)
            item["weight"] = _number(row, "wq_kn" if method == "imbalance_d30" else "w_kn_m",
                                     prefix, positive=True)
        if not math.isfinite(item["weight"]):
            raise ValueError(prefix + "合力超过数值范围")
        result.append(item)
    return result


def _settings(data: dict) -> dict:
    raw = data.get("solver", {})
    if not isinstance(raw, dict):
        raise ValueError("solver 必须为对象")
    _keys(raw, {"initial_fs", "relative_tolerance", "max_iterations"}, "solver.")
    settings = {"initial_fs": 1.5, "relative_tolerance": 1e-9, "max_iterations": 200, **raw}
    _number(settings, "initial_fs", "solver.", positive=True)
    _number(settings, "relative_tolerance", "solver.", positive=True, maximum=1e-3)
    if type(settings["max_iterations"]) is not int or not 1 <= settings["max_iterations"] <= 10000:
        raise ValueError("solver.max_iterations 必须为1到10000的整数")
    return settings


def _finite(value: float) -> float:
    if not math.isfinite(value):
        raise ArithmeticError("计算中产生非有限数值")
    return value


def _ok(value: Any, unit: str, intermediates: dict, message: str = "计算完成") -> dict:
    return {"status": "ok", "value": value, "unit": unit,
            "intermediates": intermediates, "missing": [], "message": message}


def _failed(message: str, intermediates: dict) -> dict:
    return {"status": "nonconvergent", "value": None, "unit": "1",
            "intermediates": intermediates, "missing": [], "message": message}


def _bishop(data: dict) -> dict:
    _keys(data, {"scenario", "width_m", "slices", "solver"})
    width = _number(data, "width_m", positive=True)
    slices = _slices(data, "bishop_d30")
    settings = _settings(data)
    driving = _finite(math.fsum(s["weight"] * math.sin(s["alpha"]) for s in slices))
    if driving <= 0:
        raise ValueError("给定方向的总下滑分力必须为正，不能据此计算有效Fs")

    def evaluate(fs):
        rows = []
        for i, s in enumerate(slices):
            correction = math.sin(s["alpha"]) * s["tan_phi"]
            if fs == 0 and correction != 0:
                raise ArithmeticError("Fs=0时无法计算m_alpha")
            m = math.cos(s["alpha"]) + (correction / fs if correction else 0)
            if m <= 0:
                raise ArithmeticError("m_alpha非正，当前迭代不在支持的有效范围")
            resistance = s["c"] * s["length"] * width + s["weight"] * s["tan_phi"]
            term = _finite(resistance / m)
            rows.append({"slice": i + 1, "m_alpha": m, "resistance_term_kn": term})
        rhs = _finite(math.fsum(r["resistance_term_kn"] for r in rows) / driving)
        return rhs, rows

    fs = float(settings["initial_fs"])
    history = []
    for iteration in range(1, settings["max_iterations"] + 1):
        next_fs, _ = evaluate(fs)
        rhs, rows = evaluate(next_fs)
        residual = rhs - next_fs
        delta = abs(next_fs - fs)
        history.append({"iteration": iteration, "fs": next_fs,
                        "delta": delta, "fixed_point_residual": residual})
        tolerance = settings["relative_tolerance"] * max(1.0, abs(next_fs))
        if delta <= tolerance and abs(residual) <= tolerance:
            return _ok(next_fs, "1", {"solver": settings, "iterations": history,
                       "slices": rows, "driving_kn": driving, "width_m": width},
                       "给定滑面Bishop迭代收敛；未搜索最危险滑面")
        fs = next_fs
    return _failed("达到最大迭代次数，未返回有效Fs",
                   {"solver": settings, "iterations": history, "driving_kn": driving})


def _initial_angle(data: dict, force: float) -> float | None:
    if force != 0 or "alpha0_deg" in data:
        value = _number(data, "alpha0_deg")
        if not -90 < value < 90:
            raise ValueError("alpha0_deg 必须在(-90,90)°")
        return math.radians(value)
    return None


def _bracket_bounds(bracket):
    if not isinstance(bracket, list) or len(bracket) != 2:
        raise ValueError("bracket必须为两个正数构成的求根区间")
    lo = _number({"lower": bracket[0]}, "lower", "bracket.", positive=True)
    hi = _number({"upper": bracket[1]}, "upper", "bracket.", positive=True)
    if lo >= hi:
        raise ValueError("bracket下界必须小于上界")
    return lo, hi


def _imbalance(data: dict) -> dict:
    _keys(data, {"scenario", "width_m", "slices", "e0_kn", "alpha0_deg", "fs", "bracket", "solver"})
    width = _number(data, "width_m", positive=True)
    initial = _number(data, "e0_kn")
    initial_angle = _initial_angle(data, initial)
    slices = _slices(data, "imbalance_d30")
    if "fs" in data and "bracket" in data:
        raise ValueError("fs正算与bracket反算只能选择一种")
    if "fs" not in data and "bracket" not in data:
        raise _Missing("fs或bracket")
    settings = _settings(data)

    def evaluate(fs):
        force, preceding_angle = initial, initial_angle
        rows = []
        for i, s in enumerate(slices):
            psi = None if preceding_angle is None else (
                math.cos(preceding_angle - s["alpha"]) - s["tan_phi"] / fs * math.sin(preceding_angle - s["alpha"]))
            incoming = 0.0 if psi is None else force * psi
            driving = s["weight"] * math.sin(s["alpha"])
            resistance = s["c"] * s["length"] * width + s["weight"] * math.cos(s["alpha"]) * s["tan_phi"]
            force = _finite(driving - resistance / fs + incoming)
            rows.append({"slice": i + 1, "psi": psi, "incoming_kn": incoming,
                         "driving_kn": driving, "resistance_kn": resistance, "remaining_kn": force})
            preceding_angle = s["alpha"]
        return force, rows

    if "fs" in data:
        fs = _number(data, "fs", positive=True)
        force, rows = evaluate(fs)
        return _ok(force, "kN", {"fs": fs, "slices": rows, "width_m": width,
                   "negative_force_policy": "preserve"}, "给定Fs的末条剩余推力；D30本式保留负值")
    bracket = data["bracket"]
    lo, hi = _bracket_bounds(bracket)
    f_lo, rows_lo = evaluate(lo)
    f_hi, rows_hi = evaluate(hi)
    scale = max(1.0, abs(initial), math.fsum(s["weight"] + s["c"] * s["length"] * width for s in slices))
    force_tolerance = settings["relative_tolerance"] * scale
    details = {"solver": settings, "bracket": list(bracket), "force_tolerance_kn": force_tolerance,
               "negative_force_policy": "preserve", "iterations": []}
    # Exact endpoint roots are accepted; a merely small residual does not bypass
    # the sign-change requirement and silently select an arbitrary Fs.
    if f_lo == 0 or f_hi == 0:
        root, rows = (lo, rows_lo) if f_lo == 0 else (hi, rows_hi)
        return _ok(root, "1", {**details, "slices": rows, "terminal_residual_kn": 0.0})
    if (f_lo > 0) == (f_hi > 0):
        return _failed("给定区间未形成根包围，不能自动扩展区间或报告Fs",
                       {**details, "endpoint_residuals_kn": [f_lo, f_hi]})
    for iteration in range(1, settings["max_iterations"] + 1):
        mid = lo + (hi - lo) / 2
        force, rows = evaluate(mid)
        details["iterations"].append({"iteration": iteration, "fs": mid, "terminal_residual_kn": force})
        if force == 0 or (hi - lo <= settings["relative_tolerance"] * max(1.0, mid)
                          and abs(force) <= force_tolerance):
            return _ok(mid, "1", {**details, "slices": rows, "terminal_residual_kn": force},
                       "给定正值区间内终端推力求根完成；未搜索其他滑面或区间")
        if (force > 0) == (f_lo > 0):
            lo, f_lo = mid, force
        else:
            hi, f_hi = mid, force
    return _failed("终端推力求根未收敛，未返回有效Fs", details)


def _thrust(data: dict) -> dict:
    _keys(data, {"scenario", "ks", "t0_kn_m", "alpha0_deg", "slices"})
    ks = _number(data, "ks", positive=True)
    force = _number(data, "t0_kn_m", minimum=0)
    previous_angle = _initial_angle(data, force)
    rows = []
    for i, s in enumerate(_slices(data, "thrust_3334")):
        psi = None if previous_angle is None else (
            math.cos(previous_angle - s["alpha"]) - math.sin(previous_angle - s["alpha"]) * s["tan_phi"])
        incoming = 0.0 if psi is None else force * psi
        raw = _finite(ks * s["weight"] * math.sin(s["alpha"])
                      - s["weight"] * math.cos(s["alpha"]) * s["tan_phi"]
                      - s["c"] * s["length"] + incoming)
        force = max(0.0, raw)
        rows.append({"slice": i + 1, "psi": psi, "incoming_kn_m": incoming,
                     "raw_thrust_kn_m": raw, "remaining_kn_m": force, "negative_clamped": raw < 0})
        previous_angle = s["alpha"]
    return _ok(force, "kN/m", {"ks": ks, "slices": rows,
               "maximum_at_supplied_boundaries_kn_m": max(r["remaining_kn_m"] for r in rows),
               "negative_force_policy": "clamp_to_zero_each_slice"},
               "正常工况给定条块的末条设计推力；Ks为输入设计值，非反算Fs")


def _stability_gb(data: dict) -> dict:
    _keys(data, {"fs", "fst"})
    fs = _number(data, "fs", minimum=0)
    fst = _number(data, "fst", positive=True) if "fst" in data else None
    if fst is not None and fst <= 1:
        raise ValueError("GB表4的Fst必须大于1，避免区间重叠")
    if fs <= 1:
        label = "不稳定"
    else:
        if fst is None:
            raise _Missing("fst")
        label = "欠稳定" if fs <= fst else "稳定"
    return _ok(label, "state", {"fs": fs, "fst": fst}, "仅GB表4稳定系数列，不等于发育程度或风险等级")


def _stability_3334(data: dict) -> dict:
    _keys(data, {"scenario", "fs", "ks"})
    fs = _number(data, "fs", minimum=0)
    ks = _number(data, "ks", minimum=1.05)
    label = "不稳定" if fs < 1 else "欠稳定" if fs < 1.05 else "基本稳定" if fs < ks else "稳定"
    return _ok(label, "state", {"fs": fs, "ks": ks}, "3334表5.1.5正常工况稳定状态")


def _validated_bands(data: dict):
    """Validate each published interval without resolving gaps or overlaps."""
    if not data.get("unit"):
        raise _Missing("unit")
    if not isinstance(data["unit"], str) or not data["unit"].strip() or len(data["unit"]) > 64:
        raise ValueError("unit必须为明确的单位字符串")
    if "bands" not in data:
        raise _Missing("bands")
    bands = data["bands"]
    if not isinstance(bands, list) or not bands or len(bands) > 1000:
        raise ValueError("bands必须为非空区间数组，最多1000项")
    for i, band in enumerate(bands):
        prefix = f"bands[{i}]."
        if not isinstance(band, dict):
            raise ValueError(prefix + "必须为对象")
        _keys(band, {"lower", "upper", "lower_inclusive", "upper_inclusive", "score", "label"}, prefix)
        absent = [prefix + k for k in ("lower", "upper", "lower_inclusive", "upper_inclusive", "score", "label") if k not in band]
        if absent:
            raise _Missing(*absent)
        lower = None if band["lower"] is None else _number(band, "lower", prefix)
        upper = None if band["upper"] is None else _number(band, "upper", prefix)
        for name in ("lower_inclusive", "upper_inclusive"):
            if type(band[name]) is not bool:
                raise ValueError(prefix + name + "必须显式为布尔值")
        if lower is not None and upper is not None and (lower > upper or (
                lower == upper and not (band["lower_inclusive"] and band["upper_inclusive"]))):
            raise ValueError(prefix + "为空或反向区间")
        score = _number(band, "score", prefix)
        if not isinstance(band["label"], str) or not band["label"].strip():
            raise ValueError(prefix + "label必须非空")
        yield i, band, lower, upper, score


def _interval(data: dict) -> dict:
    _keys(data, {"x", "unit", "bands"})
    x = _number(data, "x")
    matches = []
    for i, band, lower, upper, score in _validated_bands(data):
        left = lower is None or x > lower or x == lower and band["lower_inclusive"]
        right = upper is None or x < upper or x == upper and band["upper_inclusive"]
        if left and right:
            matches.append({"band_index": i, "label": band["label"], "score": score})
    detail = {"x": x, "input_unit": data["unit"], "matches": matches}
    if len(matches) != 1:
        return {"status": "unresolved_rule", "value": None, "unit": "score", "intermediates": detail,
                "missing": [], "message": "数值落在重叠区间" if matches else "原规则未覆盖该数值"}
    return _ok(matches[0]["score"], "score", detail, "按显式区间得到分项分值；未自动加权或分总等级")


_PROJECT_FIELDS = ("g_kn_m", "gb_kn_m", "pw_kn_m", "c_kpa", "phi_deg", "l_m", "base_angle_deg")


def _project_forces(row: dict, prefix: str, index: int) -> dict:
    """Evaluate the supplied PPT literally, using explicitly supplied water force.

    Angles share the source's section orientation. Pw is a force per metre,
    not pore pressure; this function does not derive it from a water level.
    """
    g = _number(row, "g_kn_m", prefix, positive=True)
    gb = _number(row, "gb_kn_m", prefix, minimum=0)
    pw = _number(row, "pw_kn_m", prefix, minimum=0)
    cohesion = _number(row, "c_kpa", prefix, minimum=0)
    phi = _number(row, "phi_deg", prefix, minimum=0)
    length = _number(row, "l_m", prefix, positive=True)
    base_angle = _number(row, "base_angle_deg", prefix)
    if phi >= 90 or not -90 < base_angle < 90:
        raise ValueError(prefix + "底面倾角应在(-90,90)°，摩擦角应在[0,90)°")
    water_angle = None
    if pw != 0 or "water_surface_angle_deg" in row:
        water_angle = _number(row, "water_surface_angle_deg", prefix, minimum=-90, maximum=90)
    weight = _finite(g + gb)
    angle = math.radians(base_angle)
    # When Pw=0 the water angle is irrelevant, including for existing dry inputs.
    delta = math.radians(water_angle - base_angle) if water_angle is not None else 0.0
    water_normal = _finite(pw * math.sin(delta))
    water_driving = _finite(pw * math.cos(delta))
    normal = _finite(weight * math.cos(angle) + water_normal)
    driving = _finite(weight * math.sin(angle) + water_driving)
    if normal <= 0:
        raise _NotApplicable(prefix + "法向力非正，超出本版试算范围，需核对受力及适用条件")
    resistance = _finite(normal * math.tan(math.radians(phi)) + cohesion * length)
    return {"slice": index + 1, "n_kn_m": normal, "t_kn_m": driving, "r_kn_m": resistance,
            "water_normal_kn_m": water_normal, "water_driving_kn_m": water_driving}


def _project_calculation(data: dict, *, circular: bool) -> dict:
    if circular:
        _keys(data, {"scenario", "slices"})
        if "slices" not in data or data["slices"] is None:
            raise _Missing("slices")
        raw = data["slices"]
        if not isinstance(raw, list) or not raw or len(raw) > 10000:
            raise ValueError("slices 必须为非空条块数组，最多10000条")
    else:
        _keys(data, {"scenario", *_PROJECT_FIELDS, "water_surface_angle_deg"})
        raw = [{k: v for k, v in data.items() if k != "scenario"}]
    missing = []
    for i, row in enumerate(raw):
        prefix = f"slices[{i}]." if circular else ""
        if not isinstance(row, dict):
            raise ValueError(prefix + "条块参数必须为对象")
        _keys(row, {*_PROJECT_FIELDS, "water_surface_angle_deg"}, prefix)
        missing.extend(prefix + key for key in _PROJECT_FIELDS if key not in row or row[key] is None)
        if (type(row.get("pw_kn_m")) in (int, float) and math.isfinite(row["pw_kn_m"])
                and row["pw_kn_m"] > 0 and row.get("water_surface_angle_deg") is None):
            missing.append(prefix + "water_surface_angle_deg")
    if missing:
        raise _Missing(*missing)
    rows = [_project_forces(row, f"slices[{i}]." if circular else "", i)
            for i, row in enumerate(raw)]
    totals = {key: _finite(math.fsum(row[key] for row in rows))
              for key in ("n_kn_m", "t_kn_m", "r_kn_m")}
    detail = {"slices": rows, "totals": totals, "force_unit": "kN/m",
              "source_symbol": "K_s", "scope": "supplied_ppt_static_forces",
              "aggregation": "sum_resistance_over_sum_driving" if circular else "resistance_over_driving"}
    if totals["t_kn_m"] <= 0:
        return {"status": "not_applicable", "value": None, "unit": "1",
                "intermediates": detail, "missing": [],
                "message": "总下滑力非正，超出本版试算范围；不能返回无穷大或稳定结论"}
    factor = _finite(totals["r_kn_m"] / totals["t_kn_m"])
    return _ok(factor, "1", detail,
               "按来件PPT原式计算稳定性系数K_s；各项受力见下表。该数值不是风险等级。")


def _project_circular(data: dict) -> dict:
    return _project_calculation(data, circular=True)


def _project_planar(data: dict) -> dict:
    return _project_calculation(data, circular=False)


_FUNCTIONS = {"bishop_d30": _bishop, "imbalance_d30": _imbalance, "thrust_3334": _thrust,
              "stability_gb": _stability_gb, "stability_3334": _stability_3334, "interval_score": _interval,
              "circular_project_20261127": _project_circular, "planar_project_20261127": _project_planar}


def calculate(method_id: str, inputs: dict) -> dict:
    """Return a JSON-safe trial receipt, never raise for invalid user input."""
    result = {"method_id": method_id if isinstance(method_id, str) else None,
              "method_version": PROJECT_VERSION if isinstance(method_id, str) and method_id in PROJECT_METHODS else VERSION,
              "status": "invalid_input", "value": None,
              "unit": None, "intermediates": {}, "missing": [], "message": "",
              "engineering_validation": "not_established"}
    try:
        if not isinstance(method_id, str) or method_id not in _FUNCTIONS:
            raise ValueError("未注册的计算方法")
        if not isinstance(inputs, dict):
            raise ValueError("inputs必须为对象")
        if method_id in {"bishop_d30", "imbalance_d30", "thrust_3334", "stability_3334"} | PROJECT_METHODS:
            _scenario(inputs)
            if inputs["scenario"] not in NORMAL_SCENARIOS:
                return {**result, "status": "not_applicable", "message": "本方法仅支持明确的正常/天然工况，不补造水或地震作用"}
        result.update(_FUNCTIONS[method_id](inputs))
    except _Missing as exc:
        result.update(status="missing_input", missing=exc.paths, message=str(exc))
    except _NotApplicable as exc:
        result.update(status="not_applicable", message=str(exc))
    except (ValueError, TypeError) as exc:
        result["message"] = str(exc)
    except ArithmeticError as exc:
        result.update(status="invalid_input" if method_id in PROJECT_METHODS else "nonconvergent", message=str(exc))
    return result


def _num(title, unit, **limits):
    return {"type": "number", "title": title, "unit": unit, **limits}


def _object(properties, required):
    return {"type": "object", "properties": properties, "required": required, "additionalProperties": False}


_SCENARIO = {"type": "string", "title": "工况", "enum": ["normal", "natural"]}
_ANGLE_FIELDS = {"c_kpa": _num("黏聚力", "kPa", minimum=0),
                 "phi_deg": _num("摩擦角", "deg", minimum=0, exclusiveMaximum=90),
                 "alpha_deg": _num("底滑面倾角", "deg", exclusiveMinimum=-90, exclusiveMaximum=90)}
_SOLVER = _object({"initial_fs": _num("迭代初值", "1", exclusiveMinimum=0, default=1.5),
                   "relative_tolerance": _num("数值收敛容差", "1", exclusiveMinimum=0, maximum=1e-3, default=1e-9),
                   "max_iterations": {"type": "integer", "minimum": 1, "maximum": 10000, "default": 200}}, [])


def methods() -> list[dict]:
    """Describe the exact accepted units/fields; callers may safely edit copies."""
    slice_fields = {
        "bishop_d30": {**_ANGLE_FIELDS, "b_m": _num("条宽", "m", exclusiveMinimum=0),
                       "w_kn": _num("土条重力", "kN", exclusiveMinimum=0), "q_kn": _num("竖向外力（向下为正）", "kN")},
        "imbalance_d30": {**_ANGLE_FIELDS, "l_m": _num("滑面长度", "m", exclusiveMinimum=0),
                          "wq_kn": _num("土条重力与竖向荷载之和", "kN", exclusiveMinimum=0)},
        "thrust_3334": {**_ANGLE_FIELDS, "l_m": _num("滑面长度", "m", exclusiveMinimum=0),
                        "w_kn_m": _num("每米宽滑块重力", "kN/m", exclusiveMinimum=0)},
    }
    entries = []
    metadata = {
        "bishop_d30": ("简化Bishop法", "JTG D30—2015 3.6.9", [21, 22]),
        "imbalance_d30": ("不平衡推力法", "JTG D30—2015 3.6.10", [22]),
        "thrust_3334": ("正常工况设计推力", "JTG/T 3334—2018 5.4.9", [38, 39]),
    }
    for method, (title, source, pages) in metadata.items():
        props = {"scenario": _SCENARIO, "slices": {"type": "array", "minItems": 1, "maxItems": 10000,
                                                  "items": _object(slice_fields[method], list(slice_fields[method]))}}
        required = ["scenario", "slices"]
        if method != "thrust_3334":
            props.update(width_m=_num("断面外宽度；W/Q按该宽度计总力", "m", exclusiveMinimum=0), solver=_SOLVER)
            required.append("width_m")
        if method == "imbalance_d30":
            props.update(e0_kn=_num("初始传入力", "kN"), alpha0_deg=_num("初始传入力方向倾角，非零e0时必填", "deg", exclusiveMinimum=-90, exclusiveMaximum=90),
                         fs=_num("给定稳定系数（正算）", "1", exclusiveMinimum=0),
                         bracket={"type": "array", "minItems": 2, "maxItems": 2, "items": {"type": "number", "exclusiveMinimum": 0}, "title": "反算Fs的正值区间；与fs互斥"})
            required.append("e0_kn")
        elif method == "thrust_3334":
            props.update(ks=_num("设计稳定安全系数", "1", exclusiveMinimum=0), t0_kn_m=_num("初始传入推力", "kN/m", minimum=0),
                         alpha0_deg=_num("初始推力方向倾角，非零t0时必填", "deg", exclusiveMinimum=-90, exclusiveMaximum=90))
            required += ["ks", "t0_kn_m"]
        schema = _object(props, required)
        if method == "imbalance_d30":
            schema["oneOf"] = [{"required": ["fs"], "not": {"required": ["bracket"]}},
                               {"required": ["bracket"], "not": {"required": ["fs"]}}]
        entries.append({"id": method, "title": title, "source": source, "pdf_pages": pages,
                        "input_schema": schema, "method_version": VERSION})
    entries += [
        {"id": "stability_gb", "title": "GB表4稳定系数列", "source": "GB/T 40112—2021 表4", "pdf_pages": [10],
         "input_schema": _object({"fs": _num("稳定系数", "1", minimum=0), "fst": _num("稳定安全系数；Fs>1时必填", "1", exclusiveMinimum=1)}, ["fs"])},
        {"id": "stability_3334", "title": "3334正常工况稳定状态", "source": "JTG/T 3334—2018 表5.1.5", "pdf_pages": [34],
         "input_schema": _object({"scenario": _SCENARIO, "fs": _num("稳定系数", "1", minimum=0), "ks": _num("设计稳定安全系数", "1", minimum=1.05)}, ["scenario", "fs", "ks"])},
        {"id": "interval_score", "title": "显式区间分项取分", "source": "调用方指定已核原表及区间，未内置权重", "pdf_pages": [],
         "input_schema": _object({"x": _num("原值", "由unit声明"), "unit": {"type": "string", "minLength": 1, "maxLength": 64},
            "bands": {"type": "array", "minItems": 1, "maxItems": 1000, "items": _object({
                "lower": {"type": ["number", "null"]}, "upper": {"type": ["number", "null"]},
                "lower_inclusive": {"type": "boolean"}, "upper_inclusive": {"type": "boolean"},
                "score": {"type": "number"}, "label": {"type": "string", "minLength": 1}},
                ["lower", "upper", "lower_inclusive", "upper_inclusive", "score", "label"])}}, ["x", "unit", "bands"])},
    ]
    project_fields = {
        "g_kn_m": _num("滑体自重G（单位宽度）", "kN/m", exclusiveMinimum=0),
        "gb_kn_m": _num("建筑物自重Gb（无荷载也须有依据填0）", "kN/m", minimum=0),
        "pw_kn_m": _num("动水压力Pw（单位宽度力，无水作用时明确填0）", "kN/m", minimum=0),
        "c_kpa": _num("滑面黏结强度c", "kPa", minimum=0),
        "phi_deg": _num("滑面内摩擦角φ", "deg", minimum=0, exclusiveMaximum=90),
        "l_m": _num("滑动面长度l（非条宽）", "m", exclusiveMinimum=0),
        "base_angle_deg": _num("底面倾角θ", "deg", exclusiveMinimum=-90, exclusiveMaximum=90),
        "water_surface_angle_deg": _num("地下水位面倾角α（Pw>0时必填，与θ采用同一方向约定）", "deg", minimum=-90, maximum=90),
    }
    project_limitations = ["按给定滑面和静力参数代入原式；不计算动水压力、不搜索滑面。",
                           "Pw为kN/m而非kPa；非零时须给地下水位面倾角α，所有角度采用同一方向约定。",
                           "输出系数及N/T/R，不将系数直接改名为风险等级。"]
    entries += [
        {"id": "circular_project_20261127", "title": "来件PPT圆弧滑动法",
         "source": "解析计算方法.pptx 幻灯片第1页（2026-11-27来件）", "source_type": "pptx", "slide_pages": [1],
         "formula_lines": ["Ks = ΣRi / ΣTi", "Ni = (Gi + Gbi) cosθi + Pwi sin(αi − θi)",
                           "Ti = (Gi + Gbi) sinθi + Pwi cos(αi − θi)", "Ri = Ni tanφi + ci li"],
         "limitations": project_limitations,
         "input_schema": _object({"scenario": _SCENARIO,
                                  "slices": {"type": "array", "title": "条块参数", "ui_hint": "slice_table",
                                             "minItems": 1, "maxItems": 10000,
                                             "items": _object(project_fields, list(_PROJECT_FIELDS))}}, ["scenario", "slices"])},
        {"id": "planar_project_20261127", "title": "来件PPT平面滑动法",
         "source": "解析计算方法.pptx 幻灯片第2页（2026-11-27来件）", "source_type": "pptx", "slide_pages": [2],
         "formula_lines": ["Ks = R / T", "N = (G + Gb) cosθ + Pw sin(α − θ)",
                           "T = (G + Gb) sinθ + Pw cos(α − θ)", "R = N tanφ + c l"],
         "limitations": project_limitations,
         "input_schema": _object({"scenario": _SCENARIO, **project_fields}, ["scenario", *_PROJECT_FIELDS])},
    ]
    examples = {
        "bishop_d30": {"scenario": "normal", "width_m": 1, "slices": [{"b_m": 2, "c_kpa": 5, "phi_deg": 30, "alpha_deg": 20, "w_kn": 100, "q_kn": 10}]},
        "imbalance_d30": {"scenario": "normal", "width_m": 1, "e0_kn": 0, "bracket": [0.5, 4], "slices": [{"l_m": 2, "c_kpa": 5, "phi_deg": 30, "alpha_deg": 20, "wq_kn": 110}]},
        "thrust_3334": {"scenario": "normal", "ks": 1.2, "t0_kn_m": 0, "slices": [{"l_m": 2, "c_kpa": 5, "phi_deg": 10, "alpha_deg": 30, "w_kn_m": 100}]},
        "stability_gb": {"fs": 1, "fst": 1.2},
        "stability_3334": {"scenario": "normal", "fs": 1, "ks": 1.2},
        "interval_score": {"x": 20, "unit": "deg", "bands": [{"lower": 0, "upper": 30, "lower_inclusive": True, "upper_inclusive": False, "score": 85, "label": "示例区间"}]},
        "circular_project_20261127": {"scenario": "normal", "slices": [
            {"g_kn_m": 100, "gb_kn_m": 10, "pw_kn_m": 0, "c_kpa": 5, "phi_deg": 25, "l_m": 2, "base_angle_deg": 15},
            {"g_kn_m": 150, "gb_kn_m": 0, "pw_kn_m": 0, "c_kpa": 8, "phi_deg": 30, "l_m": 3, "base_angle_deg": 40}]},
        "planar_project_20261127": {"scenario": "normal", "g_kn_m": 100, "gb_kn_m": 0, "pw_kn_m": 0,
                                  "c_kpa": 0, "phi_deg": 45, "l_m": 2, "base_angle_deg": 45},
    }
    for row in entries:
        row["method_version"] = PROJECT_VERSION if row["id"] in PROJECT_METHODS else VERSION
        row["example"] = examples[row["id"]]
        row["example_status"] = "synthetic_software_example"
        row["engineering_validation"] = "not_established"
    return deepcopy(entries)


@lru_cache(maxsize=1)
def _input_schemas():
    return {method["id"]: method["input_schema"] for method in methods()}


def _check_parameters(data, schema, prefix="", *, frozen=False):
    """Check supplied fields only. The calculator reports any missing measurements."""
    fields = schema["properties"]
    _keys(data, set(fields), prefix)
    for key, value in data.items():
        spec = fields[key]
        if spec["type"] == "number":
            number = _number(data, key, prefix, minimum=spec.get("minimum"), maximum=spec.get("maximum"))
            if (number <= spec.get("exclusiveMinimum", -math.inf)
                    or number >= spec.get("exclusiveMaximum", math.inf)):
                raise ValueError(f"{prefix}{spec.get('title', key)}超出允许范围")
        elif "enum" in spec and value not in spec["enum"]:
            raise ValueError(f"{spec.get('title', key)}应为已支持的选项")
        elif key == "solver":
            _settings(data)
        elif key == "bracket":
            if "fs" in data:
                raise ValueError("正算稳定系数和反算区间只能选择一种")
            _bracket_bounds(value)
        elif key == "slices":
            if not isinstance(value, list) or not spec["minItems"] <= len(value) <= spec["maxItems"]:
                raise ValueError("条块数量不符合要求")
            for i, row in enumerate(value):
                if not isinstance(row, dict):
                    raise ValueError(f"第 {i + 1} 个条块参数应为对象")
                if frozen and not set(spec["items"]["required"]) <= row.keys():
                    raise ValueError(f"第 {i + 1} 个固定条块缺少必要参数")
                _check_parameters(row, spec["items"], f"第 {i + 1} 个条块 · ")
                if frozen and row.get("pw_kn_m", 0) > 0 and "water_surface_angle_deg" not in row:
                    raise ValueError(f"第 {i + 1} 个条块缺少地下水位面倾角")


def validate_rule_parameters(method_id, fixed):
    """A rule may freeze part of a method, but must supply the entire scoring table."""
    if not isinstance(method_id, str) or method_id not in _input_schemas():
        raise ValueError("未注册的计算方法")
    if not isinstance(fixed, dict):
        raise ValueError("规则固定参数应为对象")
    if method_id == "interval_score":
        if set(fixed) != {"unit", "bands"}:
            raise ValueError("规则须设置分档与单位，测量值由试算时填写。")
        for _ in _validated_bands(fixed):
            pass
    else:
        _check_parameters(fixed, _input_schemas()[method_id], frozen=True)


def prepare_rule_inputs(method_id, fixed, inputs, *, allow_fixed=False):
    """Bind a trial or assessment to authoritative fixed values from its rule revision."""
    validate_rule_parameters(method_id, fixed)
    if not isinstance(inputs, dict):
        raise ValueError("计算输入应为对象")
    supplied = inputs.keys() & fixed.keys()
    if supplied:
        if not allow_fixed:
            raise ValueError("请只填写本次测量参数，规则固定项不能更改。")
        if any(inputs[key] != fixed[key] for key in supplied):
            raise ValueError("不能通过参数覆盖规则中的固定判据")
    # Validate echoed values too: Python equality alone accepts True for 1.
    submitted = {**fixed, **inputs}
    if method_id == "interval_score":
        if supplied:
            validate_rule_parameters(method_id, {key: submitted[key] for key in fixed})
        if set(submitted) != {"x", "unit", "bands"}:
            raise ValueError("请填写一个有效数值，分档与单位由规则提供。")
        x = _number(submitted, "x")
        if fixed["unit"] == "deg" and not 0 <= x <= 90:
            raise ValueError("坡度应在 0° 到 90° 之间。")
    else:
        _check_parameters(submitted, _input_schemas()[method_id])
    return {**inputs, **fixed}
