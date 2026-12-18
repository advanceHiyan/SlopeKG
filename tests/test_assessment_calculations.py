"""Independent force-balance examples and input/algorithm failure boundaries.

All numerical examples below are synthetic software checks, not signed
engineering cases or approval of a site's parameters.
"""
from copy import deepcopy
import json
import math
import unittest

from slopekg.assessment.assessment_calculations import calculate, methods, _thrust_transfer
from tests.calculation_examples import EXAMPLE_STATUS, example


class CalculationTests(unittest.TestCase):
    def ok(self, method, inputs):
        result = calculate(method, inputs)
        self.assertEqual(result["status"], "ok", result)
        json.dumps(result, allow_nan=False)
        return result

    def test_all_schemas_examples_and_copy_isolation(self):
        metadata = methods()
        self.assertEqual({m["id"] for m in metadata}, {
            "bishop_d30", "imbalance_d30", "thrust_3334", "stability_gb", "stability_3334", "interval_score",
            "circular_project_20261127", "planar_project_20261127"})
        self.assertEqual(EXAMPLE_STATUS, "synthetic_software_example")
        for m in metadata:
            with self.subTest(method=m["id"]):
                self.assertNotIn("example", m)
                self.assertNotIn("example_status", m)
                inputs = example(m["id"])
                self.ok(m["id"], inputs)
                self.assertTrue(set(m["input_schema"]["required"]) <= inputs.keys())
        metadata[0]["input_schema"]["properties"]["scenario"]["enum"].append("test")
        self.assertNotIn("test", methods()[0]["input_schema"]["properties"]["scenario"]["enum"])

    def test_bishop_matches_single_block_force_balance(self):
        # The one-block solution is independently obtained from resisting
        # shear / driving force along a plane of length b/cos(alpha).
        data = example("bishop_d30")
        s = data["slices"][0]
        alpha, phi = math.radians(s["alpha_deg"]), math.radians(s["phi_deg"])
        total = s["w_kn"] + s["q_kn"]
        resistance = s["c_kpa"] * s["b_m"] / math.cos(alpha) + total * math.cos(alpha) * math.tan(phi)
        expected = resistance / (total * math.sin(alpha))
        result = self.ok("bishop_d30", data)
        self.assertAlmostEqual(result["value"], expected, places=8)
        final = result["intermediates"]["iterations"][-1]
        self.assertLess(abs(final["fixed_point_residual"]), 1e-8)

    def test_bishop_two_cohesive_blocks_hand_solution(self):
        # phi=0, two identical 30-degree blocks: total c*b=40kN,
        # plane force balance gives Fs=40/(200*sin30*cos30).
        row = {"b_m": 2, "c_kpa": 10, "phi_deg": 0, "alpha_deg": 30, "w_kn": 100, "q_kn": 0}
        data = {"scenario": "normal", "width_m": 1, "slices": [row, deepcopy(row)]}
        # Total c*b is 40, total W is 200.
        expected = 40 / (200 * .5 * (math.sqrt(3) / 2))
        result = self.ok("bishop_d30", data)
        self.assertAlmostEqual(result["value"], expected, places=12)
        self.assertEqual(len(result["intermediates"]["slices"]), 2)

    def test_bishop_scales_with_explicit_section_width(self):
        original = example("bishop_d30")
        widened = deepcopy(original)
        widened["width_m"] = 3
        for s in widened["slices"]:
            s["w_kn"] *= 3
            s["q_kn"] *= 3
        self.assertAlmostEqual(self.ok("bishop_d30", original)["value"],
                               self.ok("bishop_d30", widened)["value"], places=12)

    def test_bishop_zero_shear_capacity(self):
        data = example("bishop_d30")
        data["slices"][0].update(c_kpa=0, phi_deg=0)
        self.assertEqual(self.ok("bishop_d30", data)["value"], 0)

    def test_bishop_reports_nonconvergence_without_valid_fs(self):
        data = example("bishop_d30")
        data["solver"] = {"initial_fs": 4, "max_iterations": 1}
        result = calculate("bishop_d30", data)
        self.assertEqual(result["status"], "nonconvergent")
        self.assertIsNone(result["value"])
        self.assertEqual(len(result["intermediates"]["iterations"]), 1)

    def test_bishop_zero_driving_force_rejected(self):
        data = example("bishop_d30")
        data["slices"][0]["alpha_deg"] = 0
        self.assertEqual(calculate("bishop_d30", data)["status"], "invalid_input")

    def test_imbalance_collinear_blocks_hand_solution(self):
        # Two 30-degree frictionless blocks, each drive=50 and cohesive
        # resistance=20. At Fs=1 each contributes +30kN: terminal=60kN.
        row = {"l_m": 2, "c_kpa": 10, "phi_deg": 0, "alpha_deg": 30, "wq_kn": 100}
        data = {"scenario": "natural", "width_m": 1, "e0_kn": 0,
                "slices": [row, deepcopy(row)], "fs": 1}
        result = self.ok("imbalance_d30", data)
        self.assertAlmostEqual(result["value"], 60)
        self.assertEqual(result["unit"], "kN")
        data.pop("fs")
        data["bracket"] = [.1, 2]
        # Independent plane-force balance: Fs=40/100=0.4.
        solved = self.ok("imbalance_d30", data)
        self.assertAlmostEqual(solved["value"], .4, places=8)
        self.assertLess(abs(solved["intermediates"]["terminal_residual_kn"]), 1e-6)

    def test_imbalance_width_changes_cohesive_force_consistently(self):
        row = {"l_m": 2, "c_kpa": 10, "phi_deg": 0, "alpha_deg": 30, "wq_kn": 100}
        data = {"scenario": "normal", "width_m": 1, "e0_kn": 0, "slices": [row], "fs": 1}
        base = self.ok("imbalance_d30", data)["value"]
        data["width_m"] = 2
        data["slices"][0]["wq_kn"] = 200
        self.assertAlmostEqual(self.ok("imbalance_d30", data)["value"], base * 2)

    def test_imbalance_preserves_negative_transmitted_force(self):
        row = {"l_m": 2, "c_kpa": 10, "phi_deg": 0, "alpha_deg": 30, "wq_kn": 100}
        data = {"scenario": "normal", "width_m": 1, "e0_kn": 0,
                "slices": [row, deepcopy(row)], "fs": .2}
        result = self.ok("imbalance_d30", data)
        self.assertAlmostEqual(result["value"], -100)
        self.assertAlmostEqual(result["intermediates"]["slices"][1]["incoming_kn"], -50)

    def test_folded_slip_planes_keep_source_specific_transfer_coefficients(self):
        # Hand reduction with phi=30deg, alpha=(30,60)deg, W=100,
        # c=0, Fs/Ks=2: D30 terminal=56.25*sqrt(3) kN, whereas
        # 3334 terminal=350/sqrt(3) kN/m. They are not Fs multiples.
        base = [{"l_m": 1, "c_kpa": 0, "phi_deg": 30, "alpha_deg": a} for a in (30, 60)]
        d30 = {"scenario": "normal", "width_m": 1, "e0_kn": 0, "fs": 2,
               "slices": [{**s, "wq_kn": 100} for s in base]}
        thrust = {"scenario": "normal", "ks": 2, "t0_kn_m": 0,
                  "slices": [{**s, "w_kn_m": 100} for s in base]}
        self.assertAlmostEqual(self.ok("imbalance_d30", d30)["value"], 56.25 * math.sqrt(3), places=10)
        self.assertEqual(calculate("thrust_3334", thrust)["status"], "invalid_input")
        self.assertAlmostEqual(_thrust_transfer(thrust, thrust["ks"])["value"], 350 / math.sqrt(3), places=10)

    def test_nonzero_initial_force_requires_direction(self):
        for method, field, force in [("imbalance_d30", "e0_kn", 20), ("thrust_3334", "t0_kn_m", 20)]:
            with self.subTest(method=method):
                data = example(method)
                data[field] = force
                result = calculate(method, data)
                self.assertEqual(result["status"], "missing_input")
                self.assertIn("alpha0_deg", result["missing"])
                data["alpha0_deg"] = 20
                result = calculate(method, data)
                self.assertNotEqual(result["status"], "missing_input")

    def test_imbalance_roots_require_a_bracket_and_residual(self):
        data = example("imbalance_d30")
        data["bracket"] = [10, 20]
        result = calculate("imbalance_d30", data)
        self.assertEqual(result["status"], "nonconvergent")
        self.assertIsNone(result["value"])
        data["bracket"] = [.5, 4]
        data["solver"] = {"max_iterations": 1}
        self.assertEqual(calculate("imbalance_d30", data)["status"], "nonconvergent")
        data["fs"] = 1
        self.assertEqual(calculate("imbalance_d30", data)["status"], "invalid_input")

    def test_thrust_two_blocks_clamps_negative_before_transmission(self):
        # Block1: 1*100*sin30 -100*2 = -150 ->0; block2:50+0=50.
        data = {"scenario": "normal", "ks": 1, "t0_kn_m": 0, "slices": [
            {"l_m": 2, "c_kpa": 100, "phi_deg": 0, "alpha_deg": 30, "w_kn_m": 100},
            {"l_m": 2, "c_kpa": 0, "phi_deg": 0, "alpha_deg": 30, "w_kn_m": 100}]}
        self.assertEqual(calculate("thrust_3334",data)["status"],"invalid_input")
        result = _thrust_transfer(data, data["ks"])
        self.assertAlmostEqual(result["value"], 50)
        first = result["intermediates"]["slices"][0]
        self.assertAlmostEqual(first["raw_thrust_kn_m"], -150)
        self.assertTrue(first["negative_clamped"])
        self.assertEqual(result["unit"], "kN/m")

    def test_thrust_does_not_accept_total_force_units(self):
        data = example("thrust_3334")
        row = data["slices"][0]
        row["w_kn"] = row.pop("w_kn_m")
        self.assertEqual(calculate("thrust_3334", data)["status"], "missing_input")
        data = example("thrust_3334")
        data["width_m"] = 1
        self.assertEqual(calculate("thrust_3334", data)["status"], "invalid_input")

    def test_stability_sources_have_distinct_endpoints(self):
        self.assertEqual(self.ok("stability_gb", {"fs": 1})["value"], "不稳定")
        self.assertEqual(self.ok("stability_3334", {"scenario": "normal", "fs": 1})["value"], "欠稳定")
        for fs, expected in [(0.99, "不稳定"), (1.049, "欠稳定"), (1.05, "基本稳定"), (1.2, "稳定")]:
            self.assertEqual(self.ok("stability_3334", {"scenario": "normal", "fs": fs, "grade":"Ⅱ级", "ks": 1.2})["value"], expected)
        self.assertEqual(self.ok("stability_gb", {"fs": 1.2, "fst": 1.2})["value"], "欠稳定")
        self.assertEqual(self.ok("stability_gb", {"fs": 1.2001, "fst": 1.2})["value"], "稳定")
        self.assertEqual(calculate("stability_gb", {"fs": 1.1})["status"], "missing_input")
        self.assertEqual(calculate("stability_3334", {"scenario": "normal", "fs": 1, "ks": 1})["status"], "invalid_input")

    def test_3334_design_bands_and_temporary_works(self):
        for method in ["thrust_3334","stability_3334"]:
            data=example(method)
            if method=="stability_3334":
                data["fs"]=1.05
                self.assertEqual(calculate(method,dict(scenario="normal",fs=1.05))["status"],"missing_input")
            natural = calculate(method,dict(data,scenario="natural"))
            if method == "stability_3334":
                self.assertEqual(natural["status"], "not_applicable")
            else:
                self.assertIn("条件试算", natural["message"])
            self.assertEqual(calculate(method,dict(data,grade=None))["status"],"missing_input")
            for grade,low,high in [("Ⅰ级",1.20,1.30),("Ⅱ级",1.15,1.20),("Ⅲ级",1.10,1.15),
                                   ("临时工程（按注4取值）",1.05,1.05)]:
                for ks in (low,high):
                    result=self.ok(method,dict(data,grade=grade,ks=ks))
                    if method=="stability_3334":
                        self.assertEqual(result["value"], "稳定" if ks==1.05 else "基本稳定")
                for ks in (low-.001,high+.001,99):
                    self.assertEqual(calculate(method,dict(data,grade=grade,ks=ks))["status"],"invalid_input")

    def test_explicit_scenario_no_invented_seismic_formula(self):
        for method in ("bishop_d30", "imbalance_d30", "thrust_3334", "stability_3334"):
            with self.subTest(method=method):
                data = example(method)
                data.pop("scenario")
                self.assertEqual(calculate(method, data)["status"], "missing_input")
                data["scenario"] = "earthquake"
                self.assertEqual(calculate(method, data)["status"], "not_applicable")

    def test_wet_inputs_are_not_reduced_twice(self):
        for method in ("bishop_d30", "imbalance_d30", "thrust_3334"):
            data = example(method)
            baseline = self.ok(method, data)["value"]
            for scenario in ("rain", "rainstorm", "storm", "saturated"):
                wet = dict(data, scenario=scenario)
                self.assertIn("未注明", self.ok(method, wet)["message"])
                r = self.ok(method, dict(wet, parameter_basis="reduced"))
                self.assertEqual(r["value"], baseline)
                for label in ("采用饱和参数折减", "未计入动水压力", "未计入裂隙水压力"):
                    self.assertIn(label, r["message"])
                    self.assertIn(label, r["intermediates"]["工况与水作用"])
        self.assertEqual(calculate("stability_3334", dict(scenario="storm", fs=1))["status"], "not_applicable")

    def test_nonfinite_boolean_string_and_unknown_fields_rejected(self):
        for bad in (True, False, "1.2", float("nan"), float("inf"), -1):
            self.assertEqual(calculate("stability_gb", {"fs": bad})["status"], "invalid_input")
        self.assertEqual(calculate("made_up", {})["status"], "invalid_input")
        self.assertEqual(calculate([], {})["status"], "invalid_input")
        self.assertEqual(calculate("bishop_d30", [1])["status"], "invalid_input")
        for bad in (0, -1, True, "2"):
            data = example("bishop_d30")
            data["width_m"] = bad
            self.assertEqual(calculate("bishop_d30", data)["status"], "invalid_input")
        data = example("bishop_d30")
        data["slices"][0]["pore_pressure_kpa"] = 20
        self.assertEqual(calculate("bishop_d30", data)["status"], "invalid_input")

    def test_missing_slice_fields_are_reported_without_defaulting_zero(self):
        data = example("bishop_d30")
        data["slices"][0].pop("q_kn")
        data["slices"][0].pop("c_kpa")
        result = calculate("bishop_d30", data)
        self.assertEqual(result["status"], "missing_input")
        self.assertEqual(set(result["missing"]), {"slices[0].q_kn", "slices[0].c_kpa"})

    def test_invalid_angles_and_solver_settings_rejected(self):
        for key, value in [("alpha_deg", 90), ("alpha_deg", -90), ("phi_deg", -1), ("phi_deg", 90)]:
            data = example("bishop_d30")
            data["slices"][0][key] = value
            self.assertEqual(calculate("bishop_d30", data)["status"], "invalid_input")
        for solver in ({"max_iterations": True}, {"max_iterations": 0}, {"relative_tolerance": 0}, {"initial_fs": -1}):
            data = example("bishop_d30")
            data["solver"] = solver
            self.assertEqual(calculate("bishop_d30", data)["status"], "invalid_input")


class IntervalScoreTests(unittest.TestCase):
    @staticmethod
    def band(lo, hi, score, *, lc=True, hc=True):
        return {"lower": lo, "upper": hi, "lower_inclusive": lc, "upper_inclusive": hc,
                "score": score, "label": str(score)}

    def test_overlap_is_not_silently_assigned_to_one_grade(self):
        bands = [self.band(0, 30, 3), self.band(30, 70, 2), self.band(70, 100, 1)]
        for x in (30, 70):
            result = calculate("interval_score", {"x": x, "unit": "score", "bands": bands})
            self.assertEqual(result["status"], "unresolved_rule")
            self.assertIsNone(result["value"])
            self.assertEqual(len(result["intermediates"]["matches"]), 2)

    def test_uncovered_86_is_not_default_weak(self):
        bands = [self.band(116, 130, 3), self.band(87, 115, 2), self.band(None, 86, 1, hc=False)]
        result = calculate("interval_score", {"x": 86, "unit": "score", "bands": bands})
        self.assertEqual(result["status"], "unresolved_rule")
        self.assertEqual(result["intermediates"]["matches"], [])

    def test_explicit_open_closed_endpoints_and_zero(self):
        bands = [self.band(None, 30, 85, hc=False), self.band(30, 40, 55), self.band(40, None, 20, lc=False)]
        for x, score in [(0, 85), (29.99, 85), (30, 55), (40, 55), (40.01, 20)]:
            result = calculate("interval_score", {"x": x, "unit": "deg", "bands": bands})
            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["value"], score)

    def test_missing_endpoint_semantics_is_not_guessed(self):
        band = self.band(0, 30, 85)
        band.pop("upper_inclusive")
        result = calculate("interval_score", {"x": 20, "unit": "deg", "bands": [band]})
        self.assertEqual(result["status"], "missing_input")
        self.assertIn("bands[0].upper_inclusive", result["missing"])

    def test_invalid_band_or_unit(self):
        data = {"x": 1, "unit": "deg", "bands": [self.band(2, 1, 10)]}
        self.assertEqual(calculate("interval_score", data)["status"], "invalid_input")
        data["bands"] = [self.band(0, 30, True)]
        self.assertEqual(calculate("interval_score", data)["status"], "invalid_input")
        data["bands"] = [self.band(0, 30, 10)]
        data.pop("unit")
        self.assertEqual(calculate("interval_score", data)["status"], "missing_input")


if __name__ == "__main__":
    unittest.main()
