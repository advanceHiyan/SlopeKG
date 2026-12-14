"""Rule inputs are addressed by reviewed revision and parameter, never by title."""
from functools import lru_cache
import json
from pathlib import Path


SPECIAL_METHODS = frozenset({"bishop_d30", "imbalance_d30", "thrust_3334",
                             "circular_project_20261127", "planar_project_20261127"})
PARAMETERS = {
    "fs": ("stability.factor", "computed", "1"),
    "fst": ("stability.requirement", "requirement", "1"),
    "ks": ("stability.requirement", "requirement", "1"),
    "x": ("slope_gradient", "observed", "°"),
}
METHOD_INPUTS = {
    "stability_gb": ("fs", "fst"), "stability_3334": ("fs", "ks"), "interval_score": ("x",),
}
INPUT_FILE = Path(__file__).resolve().parents[3] / "config" / "assessment-inputs.json"


@lru_cache(maxsize=1)
def reviewed():
    data = json.loads(INPUT_FILE.read_text(encoding="utf8"))
    ids = set()
    for rid, rule in data.items():
        if type(rule["revision"]) is not int or rule["revision"] < 1 or not rule["slots"]:
            raise ValueError("规则输入定义缺少修订或参数：" + rid)
        for key, slot in rule["slots"].items():
            fields = slot["fields"]
            if (slot["id"] in ids or not key or len(fields) != len(set(fields))
                    or any(not code or code.endswith(".") or code in {"design_note", "remarks"} for code in fields)):
                raise ValueError("规则输入定义重复或包含不适用字段：" + rid + " / " + key)
            ids.add(slot["id"])
    return data


def reviewed_contract(rule):
    rid = rule.get("rule_id") or rule.get("id")
    spec = reviewed().get(rid)
    if (spec and spec["revision"] == rule.get("revision")
            and spec["method"] == (rule.get("method_id") or "")):
        return spec


def external_gap(rule, key):
    """Project-wide standards stay advisory until their application can be verified."""
    spec = reviewed_contract(rule)
    if spec and spec["reference"] == "R07" and key == "standard":
        return "尚无已核实适用对象和时段的预警标准，不能据此提出高风险候选"
    return ""


def qualitative_gap(rule, codes):
    """A reviewed supporting parameter need not be a deciding observation."""
    contract = reviewed_contract(rule)
    if not contract or not codes:
        return ""
    ref = contract["reference"]
    if ref in {"R08", "R10"} and not codes - {"stability.factor"}:
        return "稳定系数仅供复核，缺同一对象的变形调查依据"
    if ref == "R07":
        if "conclusion" not in codes:
            return "仅有量测值不能认定既有正式预警，须核对预警记录、日期及采用标准"
        return external_gap(rule, "standard")
    if ref in {"R01", "R02", "R03"}:
        if all(c in {"slope_gradient", "slope_aspect_deg", "free_face_height_m", "groundwater",
                     "stability.factor", "stability.requirement", "stability.conclusion"}
               or c.startswith("disaster_history.") for c in codes):
            return "坡面几何、水文、历史或稳定系数不能代替现地发育及变形特征的综合核查"
    return ""


def _angle_binding(rule):
    if rule.get("method_parameters", {}).get("unit") != "deg":
        return False
    binding = rule.get("context", {}).get("archive_inputs")
    if binding is not None:
        return binding == {"x": "slope_gradient"}
    # The two immutable first-edition tables state their angle input in full.
    return (rule.get("id", rule.get("rule_id")) in {"APPENDIX-9-ANGLE", "APPENDIX-10-ANGLE"}
            and rule.get("revision") in {1, 2}
            and rule.get("input_requirements") == ["已核定的原始坡度字段x（deg），范围0～90°"])


def archive_parameters(rule):
    method = rule.get("method_id")
    if method == "interval_score" and not _angle_binding(rule):
        return ()
    spec = reviewed_contract(rule)
    if spec:
        return tuple(key for key, s in spec["slots"].items() if s["kind"] == "parameter")
    rid = rule.get("rule_id") or rule.get("id")
    if rid in reviewed() and not (method == "interval_score" and rule.get("revision") == 1
                                  and reviewed()[rid]["method"] == method):
        return ()
    # For independently created trial rules the method itself defines exact
    # parameter types. A generic degree table must opt in to slope gradient.
    return METHOD_INPUTS.get(method, ())


def input_slots(rule):
    """All requirements including constants, specialist data and outputs."""
    spec = reviewed_contract(rule)
    if spec:
        return spec["slots"]
    if rule.get("method_id"):
        return {key: {"label": key, "fields": [PARAMETERS[key][0]], "kind": "parameter",
                      "scenario": "none" if key == "x" else "required"}
                for key in archive_parameters(rule)}
    # A local, unregistered qualitative rule can explicitly declare exact
    # field codes. An edited revision never inherits the previous binding.
    if (rule.get("rule_id") or rule.get("id")) in reviewed():
        return {}
    explicit = rule.get("context", {}).get("archive_inputs", {})
    return {key: {"label": key, "fields": [code], "kind": "evidence", "scenario": "conditional"}
            for key, code in explicit.items()
            if isinstance(code, str) and code and not code.endswith(".") and code not in {"design_note", "remarks"}}


def archive_slots(rule):
    """Only human-checkable field slots appear in the archive picker."""
    if rule.get("kind") == "incomplete":
        return []
    fixed = rule.get("method_parameters", {})
    return [(k, slot["label"], tuple(slot["fields"])) for k, slot in input_slots(rule).items()
            if slot["fields"] and slot["kind"] in {"parameter", "evidence"} and k not in fixed
            and (slot["kind"] != "parameter" or k in archive_parameters(rule))]


def rule_fields(rule):
    return tuple(dict.fromkeys(code for _, _, fields in archive_slots(rule) for code in fields))


def is_special(rule):
    return rule.get("method_id") in SPECIAL_METHODS and bool(reviewed_contract(rule))


def archive_guide(rule, fields):
    catalog = {f["code"]: f for f in fields if f["selectable"]}
    slots = [{"name": label, "slot": key, "codes": [c for c in codes if c in catalog]}
             for key, label, codes in archive_slots(rule)]
    used = {code for slot in slots for code in slot["codes"]}
    special = is_special(rule)
    inputs = input_slots(rule)
    return {"slots": slots, "standalone_only": bool(rule.get("method_id") and not slots and not special),
            "special": special, "input_count": len(inputs), "parameters": list(archive_parameters(rule)),
            "fields": {k: {"label": f["label_path"], "description": f["description"], "unit": f.get("unit", "")}
                       for k, f in catalog.items() if k in used}}
