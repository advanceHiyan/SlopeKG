"""Source-specific, deterministic trial calculations, independent of storage/models.

For D30, W/Q are total forces for the explicitly supplied out-of-plane
``width_m``.  Cohesion (kPa = kN/m²) is therefore multiplied by that width.
3334 uses force per metre and must not be supplied the D30 force convention.
These methods evaluate a supplied geometry; none searches for a critical slip
surface or infers engineering parameters or applicability from missing data.
"""
from __future__ import annotations

from copy import deepcopy
import math
from typing import Any


PROJECT_METHODS = {"circular_project_20261127", "planar_project_20261127"}
MECHANICS = PROJECT_METHODS | {"bishop_d30", "imbalance_d30", "thrust_3334"}
SCENARIOS = {"normal": "正常", "natural": "天然", "rain": "降雨", "storm": "暴雨",
             "saturated": "饱和", "water": "其他水作用", "rainfall": "降雨", "rainstorm": "暴雨",
             "暴雨": "暴雨", "连续降雨": "连续降雨", "饱和": "饱和"}
RAIN_SCENARIOS = {"rain", "rainfall", "storm", "rainstorm", "暴雨", "连续降雨"}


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
        extra = _EXTRA_LOAD.get(method)
        _keys(row, fields | {extra} if extra else fields, prefix)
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
            if extra in row:
                item["weight"] += _number(row, extra, prefix)
                if item["weight"] <= 0:
                    raise ValueError(prefix + "计入附加荷载后的竖向合力必须为正")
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


def _target(data, count):
    # One-based, measured at the downstream boundary of the indicated slice.
    index = data.get("target_slice", count)
    if type(index) is not int or not 1 <= index <= count:
        raise ValueError(f"请指定第 1 至 {count} 条块的出口位置")
    return index


def _imbalance(data: dict) -> dict:
    _keys(data, {"scenario", "width_m", "slices", "e0_kn", "alpha0_deg", "fs", "bracket", "solver", "target_slice"})
    width = _number(data, "width_m", positive=True)
    initial = _number(data, "e0_kn")
    initial_angle = _initial_angle(data, initial)
    slices = _slices(data, "imbalance_d30")
    target = _target(data, len(slices))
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
        return _ok(rows[target-1]["remaining_kn"], "kN", {"fs": fs, "slices": rows, "width_m": width,
                   "target_slice": target, "terminal_kn": force, "negative_force_policy": "preserve"},
                   f"给定 Fs 时第 {target} 条块出口剩余推力，保留负值")
    bracket = data["bracket"]
    lo, hi = _bracket_bounds(bracket)
    f_lo, rows_lo = evaluate(lo)
    f_hi, rows_hi = evaluate(hi)
    scale = max(1.0, abs(initial), math.fsum(s["weight"] + s["c"] * s["length"] * width for s in slices))
    force_tolerance = settings["relative_tolerance"] * scale
    details = {"solver": settings, "bracket": list(bracket), "force_tolerance_kn": force_tolerance,
               "negative_force_policy": "preserve", "iterations": []}
    def solved(root, rows, force):
        detail = {**details, "slices": rows, "terminal_residual_kn": force}
        message = "按给定滑面末条剩余推力为零反算 Fs"
        if "target_slice" in data:
            remaining = rows[target-1]["remaining_kn"]
            detail.update(target_slice=target, target_remaining_kn=remaining)
            message += f"，该 Fs 下第 {target} 条块出口剩余推力 {remaining:.6g} kN"
        return _ok(root, "1", detail, message)

    # Exact endpoint roots are accepted; a merely small residual does not bypass
    # the sign-change requirement and silently select an arbitrary Fs.
    if f_lo == 0 or f_hi == 0:
        root, rows = (lo, rows_lo) if f_lo == 0 else (hi, rows_hi)
        return solved(root, rows, 0.0)
    if (f_lo > 0) == (f_hi > 0):
        return _failed("给定区间未形成根包围，不能自动扩展区间或报告Fs",
                       {**details, "endpoint_residuals_kn": [f_lo, f_hi]})
    for iteration in range(1, settings["max_iterations"] + 1):
        mid = lo + (hi - lo) / 2
        force, rows = evaluate(mid)
        details["iterations"].append({"iteration": iteration, "fs": mid, "terminal_residual_kn": force})
        if force == 0 or (hi - lo <= settings["relative_tolerance"] * max(1.0, mid)
                          and abs(force) <= force_tolerance):
            return solved(mid, rows, force)
        if (force > 0) == (f_lo > 0):
            lo, f_lo = mid, force
        else:
            hi, f_hi = mid, force
    return _failed("终端推力求根未收敛，未返回有效Fs", details)


# JTG/T 3334—2018 表5.2.3 正常工况。注4 单列临时工程，不能将其并入普通区间。
_NORMAL_KS = {"Ⅰ级": (1.20, 1.30), "Ⅱ级": (1.15, 1.20), "Ⅲ级": (1.10, 1.15),
              "临时工程（按注4取值）": (1.05, 1.05)}
_RAIN_KS = {"Ⅰ级": (1.10, 1.20), "Ⅱ级": (1.10, 1.15), "Ⅲ级": (1.05, 1.10)}


def _design_ks(data):
    ks = _number(data, "ks", minimum=1.05, maximum=1.30)
    grade = data.get("grade")
    if grade is None:
        raise _Missing("grade")
    if not isinstance(grade, str) or grade not in _NORMAL_KS:
        raise ValueError("请按表5.2.3选择滑坡防治安全等级或临时工程。")
    low, high = _NORMAL_KS[grade]
    if not low <= ks <= high:
        bounds = f"{low:.2f}～{high:.2f}" if low != high else f"{low:.2f}"
        raise ValueError(f"{grade}的正常工况设计安全系数应为{bounds}，请核对选值依据。")
    return ks


def _thrust(data: dict) -> dict:
    _keys(data, {"scenario", "grade", "ks", "t0_kn_m", "alpha0_deg", "slices", "target_slice"})
    if data["scenario"] == "normal":
        return _thrust_transfer(data, _design_ks(data))
    # The force recurrence can be studied independently of a code compliance check.
    ks = _number(data, "ks", positive=True)
    result = _thrust_transfer(data, ks)
    note = "按给定 Ks 条件试算，未作正常工况设计判定"
    if data["scenario"] in RAIN_SCENARIOS and data.get("grade") in _RAIN_KS:
        lo, hi = _RAIN_KS[data["grade"]]
        note += f"。若按非正常Ⅰ，{data['grade']}要求 {lo:.2f}～{hi:.2f}"
        if not lo <= ks <= hi:
            note += "，所给 Ks 在区间外"
    result["message"] += "。" + note
    return result


def _thrust_transfer(data: dict, ks: float) -> dict:
    """Transfer mechanics for a supplied Ks, independently of engineering selection."""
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
    target = _target(data, len(rows))
    return _ok(rows[target-1]["remaining_kn_m"], "kN/m", {"ks": ks, "slices": rows,
               "target_slice": target, "terminal_kn_m": force,
               "maximum_at_supplied_boundaries_kn_m": max(r["remaining_kn_m"] for r in rows),
               "negative_force_policy": "clamp_to_zero_each_slice"},
               f"第 {target} 条块出口设计推力（Ks={ks:g}）")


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
    _keys(data, {"scenario", "fs", "ks", "grade"})
    fs = _number(data, "fs", minimum=0)
    if fs < 1.05 and "ks" not in data:
        if "grade" in data and data["grade"] not in tuple(_NORMAL_KS):
            raise ValueError("请核对滑坡防治安全等级。")
        return _ok("不稳定" if fs < 1 else "欠稳定", "state", {"fs":fs},
                   "3334 表5.1.5 正常工况，Fs＜1.05 的分档不需要设计安全系数。")
    ks = _design_ks(data)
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


_EXTRA_LOAD = {"imbalance_d30": "extra_kn", "thrust_3334": "extra_kn_m"}


def _mechanics(method, inputs):
    scenario = inputs["scenario"]
    if scenario not in SCENARIOS:
        raise _NotApplicable("该式未提供所选工况的作用项，请核对荷载与工况。")
    data = dict(inputs)
    basis = data.pop("parameter_basis", None)
    result = _FUNCTIONS[method](data)
    if result["status"] != "ok":
        return result
    rows = data.get("slices", [data])
    dynamic = method in PROJECT_METHODS and any(row["pw_kn_m"] > 0 for row in rows)
    strength = {"reduced": "采用饱和参数折减（输入值已折减，不再重复折减）",
                "original": "采用原参数，未作饱和折减"}.get(basis, "按输入参数计算，未注明是否已作饱和折减")
    water = "已计入给定动水压力合力 Pw" if dynamic else "未计入动水压力"
    scope = f"{SCENARIOS[scenario]}工况，{strength}，{water}，未计入裂隙水压力和独立孔压项"
    result["intermediates"]["工况与水作用"] = scope
    if method in _EXTRA_LOAD:
        extra = _EXTRA_LOAD[method]
        unit = "kN" if extra == "extra_kn" else "kN/m"
        loads = [f"第 {i} 条块 {r[extra]:g} {unit}" for i, r in enumerate(rows, 1) if r.get(extra)]
        if loads:
            scope += "。另加竖向荷载 " + "、".join(loads)
    result["message"] = f"{scope}。{result['message']}"
    return result


def calculate(method_id: str, inputs: dict) -> dict:
    """Return a JSON-safe trial receipt, never raise for invalid user input."""
    result = {"method_id": method_id if isinstance(method_id, str) else None,
              "status": "invalid_input", "value": None,
              "unit": None, "intermediates": {}, "missing": [], "message": ""}
    try:
        if not isinstance(method_id, str) or method_id not in _FUNCTIONS:
            raise ValueError("未注册的计算方法")
        if not isinstance(inputs, dict):
            raise ValueError("inputs必须为对象")
        if method_id in MECHANICS or method_id == "stability_3334":
            _scenario(inputs)
        if method_id == "stability_3334" and inputs["scenario"] != "normal":
            raise _NotApplicable("本式限 3334 第5.2.2条所指正常工况，仅写天然不能确认适用。")
        result.update(_mechanics(method_id, inputs) if method_id in MECHANICS else _FUNCTIONS[method_id](inputs))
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


_CONDITIONS = {
    "scenario": {"type": "string", "title": "工况", "enum": ["normal", "natural", "rain", "storm", "saturated", "water"]},
    "parameter_basis": {"type": "string", "title": "抗剪参数取值（按输入值计算）", "enum": ["reduced", "original"]},
}
_NORMAL_3334 = {"type": "string", "title": "工况（须核实）", "enum": ["normal"]}
_GRADE_3334 = {"type": "string", "title": "滑坡防治安全等级或临时工程", "enum": list(_NORMAL_KS)}
_KS_3334 = _num("设计稳定安全系数 Ks", "1", minimum=1.05, maximum=1.30)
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
        "thrust_3334": ("滑坡支挡设计推力与工况试算", "JTG/T 3334—2018 5.4.9", [39, 40]),
    }
    for method, (title, source, pages) in metadata.items():
        fields = slice_fields[method]
        props = {**_CONDITIONS}
        required = ["scenario", "slices"]
        if method in _EXTRA_LOAD:
            props["target_slice"] = {"type": "integer", "minimum": 1, "title": "取推力的条块序号（出口，默认末条）"}
            extra = _EXTRA_LOAD[method]
            unit = "kN" if extra == "extra_kn" else "kN/m"
            fields = {**fields, extra: _num("另加竖向荷载（已计入时留空）", unit)}
        props["slices"] = {"type": "array", "minItems": 1, "maxItems": 10000,
                           "items": _object(fields, list(slice_fields[method]))}
        if method != "thrust_3334":
            props.update(width_m=_num("断面外宽度；W/Q按该宽度计总力", "m", exclusiveMinimum=0), solver=_SOLVER)
            required.append("width_m")
        if method == "imbalance_d30":
            props.update(e0_kn=_num("初始传入力", "kN"), alpha0_deg=_num("初始传入力方向倾角，非零e0时必填", "deg", exclusiveMinimum=-90, exclusiveMaximum=90),
                         fs=_num("给定稳定系数（正算）", "1", exclusiveMinimum=0),
                         bracket={"type": "array", "minItems": 2, "maxItems": 2, "items": {"type": "number", "exclusiveMinimum": 0}, "title": "反算Fs的正值区间；与fs互斥"})
            required.append("e0_kn")
        elif method == "thrust_3334":
            props.update(grade=_GRADE_3334, ks=_num("设计稳定安全系数 Ks", "1", exclusiveMinimum=0), t0_kn_m=_num("初始传入推力", "kN/m", minimum=0),
                         alpha0_deg=_num("初始推力方向倾角，非零t0时必填", "deg", exclusiveMinimum=-90, exclusiveMaximum=90))
            required += ["ks", "t0_kn_m"]
        schema = _object(props, required)
        if method == "thrust_3334":
            schema.update({"if": {"properties": {"scenario": {"const": "normal"}}}, "then": {"required": ["grade"]}})
        if method == "imbalance_d30":
            schema["oneOf"] = [{"required": ["fs"], "not": {"required": ["bracket"]}},
                               {"required": ["bracket"], "not": {"required": ["fs"]}}]
        entries.append({"id": method, "title": title, "source": source, "pdf_pages": pages,
                        "input_schema": schema})
    entries += [
        {"id": "stability_gb", "title": "GB表4稳定系数列", "source": "GB/T 40112—2021 表4", "pdf_pages": [10],
         "input_schema": _object({"fs": _num("稳定系数", "1", minimum=0), "fst": _num("稳定安全系数；Fs>1时必填", "1", exclusiveMinimum=1)}, ["fs"])},
        {"id": "stability_3334", "title": "3334正常工况稳定状态", "source": "JTG/T 3334—2018 表5.1.5", "pdf_pages": [35],
         "input_schema": _object({"scenario": _NORMAL_3334, "fs": _num("实算稳定系数 Fs", "1", minimum=0),
                                  "grade": _GRADE_3334, "ks": _KS_3334}, ["scenario", "fs"])},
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
         "input_schema": _object({**_CONDITIONS,
                                  "slices": {"type": "array", "title": "条块参数", "ui_hint": "slice_table",
                                             "minItems": 1, "maxItems": 10000,
                                             "items": _object(project_fields, list(_PROJECT_FIELDS))}}, ["scenario", "slices"])},
        {"id": "planar_project_20261127", "title": "来件PPT平面滑动法",
         "source": "解析计算方法.pptx 幻灯片第2页（2026-11-27来件）", "source_type": "pptx", "slide_pages": [2],
         "formula_lines": ["Ks = R / T", "N = (G + Gb) cosθ + Pw sin(α − θ)",
                           "T = (G + Gb) sinθ + Pw cos(α − θ)", "R = N tanφ + c l"],
         "limitations": project_limitations,
         "input_schema": _object({**_CONDITIONS, **project_fields}, ["scenario", *_PROJECT_FIELDS])},
    ]
    return deepcopy(entries)
