"""Synthetic calculation inputs shared by the software tests."""
from copy import deepcopy


EXAMPLE_STATUS = "synthetic_software_example"
_EXAMPLES = {
    "bishop_d30": {"scenario": "normal", "width_m": 1, "slices": [{"b_m": 2, "c_kpa": 5, "phi_deg": 30, "alpha_deg": 20, "w_kn": 100, "q_kn": 10}]},
    "imbalance_d30": {"scenario": "normal", "width_m": 1, "e0_kn": 0, "bracket": [0.5, 4], "slices": [{"l_m": 2, "c_kpa": 5, "phi_deg": 30, "alpha_deg": 20, "wq_kn": 110}]},
    "thrust_3334": {"scenario": "normal", "grade": "Ⅱ级", "ks": 1.2, "t0_kn_m": 0, "slices": [{"l_m": 2, "c_kpa": 5, "phi_deg": 10, "alpha_deg": 30, "w_kn_m": 100}]},
    "stability_gb": {"fs": 1, "fst": 1.2},
    "stability_3334": {"scenario": "normal", "fs": 1, "grade": "Ⅱ级", "ks": 1.2},
    "interval_score": {"x": 20, "unit": "deg", "bands": [{"lower": 0, "upper": 30, "lower_inclusive": True, "upper_inclusive": False, "score": 85, "label": "示例区间"}]},
    "circular_project_20261127": {"scenario": "normal", "slices": [
        {"g_kn_m": 100, "gb_kn_m": 10, "pw_kn_m": 0, "c_kpa": 5, "phi_deg": 25, "l_m": 2, "base_angle_deg": 15},
        {"g_kn_m": 150, "gb_kn_m": 0, "pw_kn_m": 0, "c_kpa": 8, "phi_deg": 30, "l_m": 3, "base_angle_deg": 40}]},
    "planar_project_20261127": {"scenario": "normal", "g_kn_m": 100, "gb_kn_m": 0, "pw_kn_m": 0,
                              "c_kpa": 0, "phi_deg": 45, "l_m": 2, "base_angle_deg": 45},
}


def example(method):
    """Return a fresh copy so tests can vary individual inputs independently."""
    return deepcopy(_EXAMPLES[method])
