"""Independent synthetic arithmetic for the supplied PPT, not engineering validation."""
from copy import deepcopy
import json
import math
import unittest

from slopekg.assessment.assessment_calculations import calculate, methods


CIRCULAR = "circular_project_20261127"
PLANAR = "planar_project_20261127"


def block(**changes):
    return {"g_kn_m": 100, "gb_kn_m": 0, "pw_kn_m": 0, "c_kpa": 0,
            "phi_deg": 45, "l_m": 2, "base_angle_deg": 45, **changes}


def inputs(method, rows=None):
    rows = rows or [block()]
    return {"scenario": "normal", **({"slices": rows} if method == CIRCULAR else rows[0])}


class ProjectCalculationTests(unittest.TestCase):
    def ok(self, method, data):
        before = deepcopy(data)
        result = calculate(method, data)
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(data, before)
        self.assertEqual(result["engineering_validation"], "not_established")
        self.assertEqual(result["unit"], "1")
        json.dumps(result, allow_nan=False)
        return result

    def test_single_block_circular_and_planar_match_independent_unity_case(self):
        for method in (CIRCULAR, PLANAR):
            result = self.ok(method, inputs(method))
            self.assertAlmostEqual(result["value"], 1, places=14)
            row = result["intermediates"]["slices"][0]
            for key in ("n_kn_m", "t_kn_m", "r_kn_m"):
                self.assertAlmostEqual(row[key], 50 * math.sqrt(2), places=12)
            self.assertEqual(result["intermediates"]["source_symbol"], "K_s")

    def test_multiple_blocks_sum_forces_not_individual_coefficients(self):
        rows = [block(base_angle_deg=30, phi_deg=0, c_kpa=10),
                block(g_kn_m=200, base_angle_deg=60, phi_deg=0, c_kpa=10, l_m=4)]
        result = self.ok(CIRCULAR, inputs(CIRCULAR, rows))
        total_t = 50 + 100 * math.sqrt(3)
        expected = 60 / total_t
        mean = (20 / 50 + 40 / (100 * math.sqrt(3))) / 2
        self.assertAlmostEqual(result["value"], expected, places=13)
        self.assertNotAlmostEqual(result["value"], mean, places=4)
        totals = result["intermediates"]["totals"]
        self.assertAlmostEqual(totals["r_kn_m"], 60)
        self.assertAlmostEqual(totals["t_kn_m"], total_t)
        self.assertAlmostEqual(totals["n_kn_m"], 50 * math.sqrt(3) + 100)
        self.assertAlmostEqual(result["intermediates"]["slices"][0]["r_kn_m"], 20)
        self.assertAlmostEqual(result["intermediates"]["slices"][1]["r_kn_m"], 40)

    def test_ppt_identity_not_bishop_on_two_block_example(self):
        metadata = {m["id"]: m for m in methods()}
        data = metadata[CIRCULAR]["example"]
        result = self.ok(CIRCULAR, data)
        self.assertAlmostEqual(result["value"], 1.200172620106702, places=12)
        bishop = {"scenario": "normal", "width_m": 1, "slices": [
            {"w_kn": r["g_kn_m"], "q_kn": r["gb_kn_m"], "b_m": r["l_m"] * math.cos(math.radians(r["base_angle_deg"])),
             "c_kpa": r["c_kpa"], "phi_deg": r["phi_deg"], "alpha_deg": r["base_angle_deg"]}
            for r in data["slices"]]}
        other = self.ok("bishop_d30", bishop)
        self.assertAlmostEqual(other["value"], 1.2503036260211435, places=10)
        self.assertNotAlmostEqual(other["value"], result["value"], places=3)

    def test_negative_slice_driving_force_is_preserved_when_total_positive(self):
        rows = [block(base_angle_deg=-30, c_kpa=5, phi_deg=0),
                block(g_kn_m=300, base_angle_deg=30, c_kpa=5, phi_deg=0)]
        result = self.ok(CIRCULAR, inputs(CIRCULAR, rows))
        self.assertAlmostEqual(result["intermediates"]["slices"][0]["t_kn_m"], -50)
        self.assertAlmostEqual(result["intermediates"]["totals"]["t_kn_m"], 100)
        self.assertAlmostEqual(result["value"], .2)

    def test_water_pressure_missing_zero_and_nonzero_are_distinct(self):
        for method in (CIRCULAR, PLANAR):
            data = inputs(method)
            row = data["slices"][0] if method == CIRCULAR else data
            row.pop("pw_kn_m")
            missing = calculate(method, data)
            self.assertEqual(missing["status"], "missing_input")
            self.assertIn(("slices[0]." if method == CIRCULAR else "") + "pw_kn_m", missing["missing"])
            row["pw_kn_m"] = 0
            self.ok(method, data)
            for nonzero in [1, 1e-12]:
                row["pw_kn_m"] = nonzero
                result = calculate(method, data)
                self.assertEqual(result["status"], "missing_input")
                self.assertIsNone(result["value"])
                self.assertTrue(result["missing"][0].endswith("water_surface_angle_deg"))
            row.update(pw_kn_m=-1, water_surface_angle_deg=0)
            self.assertEqual(calculate(method, data)["status"], "invalid_input")

    def test_missing_building_load_is_not_invented_as_zero(self):
        data = inputs(CIRCULAR, [block(), block()])
        data["slices"][0].pop("gb_kn_m")
        data["slices"][1].pop("l_m")
        result = calculate(CIRCULAR, data)
        self.assertEqual(result["status"], "missing_input")
        self.assertEqual(set(result["missing"]), {"slices[0].gb_kn_m", "slices[1].l_m"})

    def test_unsupported_force_direction_has_no_valid_coefficient(self):
        for angle in [0, -30]:
            for method in (CIRCULAR, PLANAR):
                result = calculate(method, inputs(method, [block(base_angle_deg=angle)]))
                self.assertEqual(result["status"], "not_applicable")
                self.assertIsNone(result["value"])
                self.assertLessEqual(result["intermediates"]["totals"]["t_kn_m"], 0)
        # Exact cancellation cannot be changed into an absolute-value sum.
        result = calculate(CIRCULAR, inputs(CIRCULAR, [block(base_angle_deg=-30), block(base_angle_deg=30)]))
        self.assertEqual(result["status"], "not_applicable")
        # A finite subnormal weight can underflow to N=0 near the angle bound.
        result = calculate(PLANAR, inputs(PLANAR, [block(g_kn_m=5e-324, base_angle_deg=89.999999)]))
        self.assertEqual(result["status"], "not_applicable")
        self.assertIsNone(result["value"])

    def test_water_angle_is_optional_only_for_explicit_zero_force(self):
        self.ok(PLANAR, inputs(PLANAR))
        data = inputs(PLANAR)
        data["water_surface_angle_deg"] = 0
        self.assertAlmostEqual(self.ok(PLANAR, data)["value"], 1)
        data["water_surface_angle_deg"] = "0"
        self.assertEqual(calculate(PLANAR, data)["status"], "invalid_input")

    def test_nonzero_water_force_matches_independent_special_angle_arithmetic(self):
        # theta=alpha=45: Pw contributes only to T; N=R=50*sqrt(2).
        for method in (CIRCULAR, PLANAR):
            result = self.ok(method, inputs(method, [block(pw_kn_m=20, water_surface_angle_deg=45)]))
            expected_n = 50 * math.sqrt(2)
            self.assertAlmostEqual(result["value"], expected_n / (expected_n + 20), places=13)
            row = result["intermediates"]["slices"][0]
            self.assertAlmostEqual(row["n_kn_m"], expected_n)
            self.assertAlmostEqual(row["water_normal_kn_m"], 0)
            self.assertAlmostEqual(row["water_driving_kn_m"], 20)

    def test_horizontal_water_surface_uses_signed_difference_not_absolute_angle(self):
        # theta=45, alpha=0, Pw=20: N=40*sqrt(2), T=60*sqrt(2).
        result = self.ok(PLANAR, inputs(PLANAR, [block(pw_kn_m=20, water_surface_angle_deg=0)]))
        self.assertAlmostEqual(result["value"], 2 / 3, places=13)
        row = result["intermediates"]["slices"][0]
        self.assertAlmostEqual(row["n_kn_m"], 40 * math.sqrt(2))
        self.assertAlmostEqual(row["t_kn_m"], 60 * math.sqrt(2))
        self.assertLess(row["water_normal_kn_m"], 0)

    def test_mixed_wet_dry_blocks_and_nonpositive_normal_force(self):
        result = self.ok(CIRCULAR, inputs(CIRCULAR, [block(), block(pw_kn_m=20, water_surface_angle_deg=0)]))
        self.assertAlmostEqual(result["value"], 9 / 11, places=13)
        bad = calculate(PLANAR, inputs(PLANAR, [block(pw_kn_m=200, water_surface_angle_deg=0)]))
        self.assertEqual(bad["status"], "not_applicable")
        for angle in [True, "0", float("nan"), -91, 91]:
            self.assertEqual(calculate(PLANAR, inputs(PLANAR, [block(pw_kn_m=20, water_surface_angle_deg=angle)]))["status"], "invalid_input")

    def test_old_total_force_width_and_design_coefficient_fields_are_rejected(self):
        for field in ["width_m", "w_kn", "q_kn", "b_m", "ks", "alpha_deg", "unit"]:
            for method in (CIRCULAR, PLANAR):
                data = inputs(method)
                row = data["slices"][0] if method == CIRCULAR else data
                row[field] = 1
                self.assertEqual(calculate(method, data)["status"], "invalid_input", field)
        data = inputs(CIRCULAR)
        data["width_m"] = 1
        self.assertEqual(calculate(CIRCULAR, data)["status"], "invalid_input")

    def test_invalid_values_and_bounds_are_rejected_without_json_nan(self):
        mutations = [(key, value) for key in block() for value in [True, "1", float("nan"), float("inf")]]
        mutations += [("g_kn_m", 0), ("g_kn_m", -1), ("gb_kn_m", -1), ("c_kpa", -1),
                      ("l_m", 0), ("phi_deg", -1), ("phi_deg", 90), ("base_angle_deg", -90), ("base_angle_deg", 90)]
        for method in (CIRCULAR, PLANAR):
            for field, value in mutations:
                with self.subTest(method=method, field=field, value=value):
                    data = inputs(method, [block(**{field: value})])
                    result = calculate(method, data)
                    self.assertEqual(result["status"], "invalid_input")
                    self.assertIsNone(result["value"])
                    json.dumps(result, allow_nan=False)

    def test_normal_natural_explicit_and_unsupported_scenario(self):
        for method in (CIRCULAR, PLANAR):
            data = inputs(method)
            data.pop("scenario")
            self.assertEqual(calculate(method, data)["status"], "missing_input")
            data["scenario"] = "rainfall"
            result = calculate(method, data)
            self.assertEqual(result["status"], "not_applicable")
            self.assertIsNone(result["value"])
            data["scenario"] = "natural"
            self.ok(method, data)

    def test_circular_invalid_or_missing_rows(self):
        self.assertEqual(calculate(CIRCULAR, {"scenario": "normal"})["status"], "missing_input")
        for raw in [[], {}, "rows", [None], [True], [1], [block()] * 10001]:
            self.assertEqual(calculate(CIRCULAR, {"scenario": "normal", "slices": raw})["status"], "invalid_input")

    def test_overflow_cannot_return_nonfinite_result_or_iterative_failure(self):
        for changes in [{"g_kn_m": 1e308, "gb_kn_m": 1e308}, {"c_kpa": 1e308, "l_m": 1e308}]:
            result = calculate(PLANAR, inputs(PLANAR, [block(**changes)]))
            self.assertEqual(result["status"], "invalid_input")
            self.assertIsNone(result["value"])
            json.dumps(result, allow_nan=False)

    def test_zero_resistance_is_valid_arithmetic_not_a_risk_label(self):
        result = self.ok(PLANAR, inputs(PLANAR, [block(phi_deg=0, c_kpa=0)]))
        self.assertEqual(result["value"], 0)
        self.assertNotIn("risk", result)

    def test_metadata_units_required_values_and_legacy_version_unchanged(self):
        metadata = {m["id"]: m for m in methods()}
        circular = metadata[CIRCULAR]
        planar = metadata[PLANAR]
        fields = circular["input_schema"]["properties"]["slices"]
        self.assertEqual(fields["ui_hint"], "slice_table")
        self.assertEqual(fields["items"]["required"], list(block()))
        self.assertEqual(fields["items"]["properties"]["pw_kn_m"]["minimum"], 0)
        self.assertIn("water_surface_angle_deg", fields["items"]["properties"])
        self.assertNotIn("default", fields["items"]["properties"]["pw_kn_m"])
        self.assertEqual(fields["items"]["properties"]["g_kn_m"]["unit"], "kN/m")
        self.assertEqual(circular["slide_pages"], [1])
        self.assertEqual(planar["slide_pages"], [2])
        self.assertNotIn("pdf_pages", circular)
        self.assertEqual(metadata["bishop_d30"]["method_version"], "1.0.0-trial")
        self.assertNotEqual(circular["method_version"], metadata["bishop_d30"]["method_version"])
        for method in [CIRCULAR, PLANAR]:
            self.assertEqual(self.ok(method, metadata[method]["example"])["method_version"], metadata[method]["method_version"])
        fields["items"]["properties"]["g_kn_m"]["unit"] = "wrong"
        self.assertEqual(next(m for m in methods() if m["id"] == CIRCULAR)["input_schema"]["properties"]["slices"]["items"]["properties"]["g_kn_m"]["unit"], "kN/m")


if __name__ == "__main__":
    unittest.main()
