"""Published method parameters and per-case measurements have distinct owners."""
from copy import deepcopy
import json
import unittest

from slopekg.assessment.assessment_calculations import (
    calculate, methods, prepare_rule_inputs, validate_rule_parameters,
)
from slopekg.assessment.assessment_rule_library import get_entry, save_entry
from slopekg.config import PATHS
from tests import test_assessment_rule_library as fixtures


class RuleParametersTests(unittest.TestCase):
    def setUp(self):
        self.fixed = {"unit": "deg", "bands": [
            {"lower": 20, "upper": 40, "lower_inclusive": True, "upper_inclusive": False,
             "score": 1, "label": "试验分档"}
        ]}

    def test_identical_frozen_table_can_be_echoed_only_in_a_case(self):
        inputs = {**deepcopy(self.fixed), "x": 35}
        with self.assertRaises(ValueError):
            prepare_rule_inputs("interval_score", self.fixed, inputs)
        self.assertEqual(prepare_rule_inputs("interval_score", self.fixed, inputs, allow_fixed=True), inputs)
        for key, value in [("score", 9), ("score", True), ("lower_inclusive", 1)]:
            bad = deepcopy(inputs)
            bad["bands"][0][key] = value
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                prepare_rule_inputs("interval_score", self.fixed, bad, allow_fixed=True)
        for x in [-1, 91, "32", True, None, float("nan"), 10 ** 500]:
            with self.subTest(x=x), self.assertRaises(ValueError):
                prepare_rule_inputs("interval_score", self.fixed, {"x": x}, allow_fixed=True)

    def test_versioned_tables_keep_both_gaps_and_overlaps(self):
        package = json.loads((PATHS.root / "data/standards/assessment_rules.20261203.review.json").read_text(encoding="utf-8"))
        current = next(item["entry"]["method_parameters"] for item in package["items"]
                       if item["rule_id"] == "APPENDIX-10-ANGLE")
        for fixed, x, count in [(self.fixed, 40, 0), (current, 25, 2), (current, 32, 1)]:
            for echo in (False, True):
                args = prepare_rule_inputs("interval_score", fixed, {"x": x}, allow_fixed=echo)
                result = calculate("interval_score", args)
                self.assertEqual(len(result["intermediates"]["matches"]), count)
                self.assertEqual(result["status"], "ok" if count == 1 else "unresolved_rule")

    def test_partial_constants_follow_the_published_method(self):
        for row in methods():
            if row["id"] != "interval_score":
                validate_rule_parameters(row["id"], row["example"])
        for method, fixed in [
            ("interval_score", {}), ("interval_score", {**self.fixed, "unit": " "}),
            ("interval_score", {**self.fixed, "bands": [{"score": 25}]}),
            ("interval_score", {**self.fixed, "x": 30}),
            ("stability_gb", {"unknown": 1}), ("stability_gb", {"fst": 1}),
            ("stability_3334", {"ks": False}), ("bishop_d30", {"solver": {"max_iterations": -1}}),
            ("imbalance_d30", {"bracket": [2, 1]}), ("imbalance_d30", {"bracket": [1, 2], "fs": 1}),
            ("circular_project_20261127", {"slices": [{}]}),
        ]:
            with self.subTest(method=method, fixed=fixed), self.assertRaises(ValueError):
                validate_rule_parameters(method, fixed)

    def test_supplied_measurements_checked_without_inventing_missing_values(self):
        for allow_fixed in (True, False):
            for inputs in [{"fs": -1}, {"fs": True}, {"fs": "1"}, {"fs_typo": 1}]:
                with self.subTest(inputs=inputs, allow_fixed=allow_fixed), self.assertRaises(ValueError):
                    prepare_rule_inputs("stability_gb", {}, inputs, allow_fixed=allow_fixed)
            args = prepare_rule_inputs("stability_gb", {}, {"fs": 1.3}, allow_fixed=allow_fixed)
            self.assertEqual(calculate("stability_gb", args)["missing"], ["fst"])

    def test_invalid_draft_can_be_repaired_but_not_enabled_or_used(self):
        workspace = fixtures.AssessmentRuleLibraryTests()
        workspace.setUp()
        self.addCleanup(workspace.doCleanups)
        changes = dict(kind="deterministic", method_id="interval_score", method_parameters={})
        workspace.write_seed([{**workspace.record, **changes, "mode": "trial"}])
        original = get_entry(workspace.paths, "QUAL-A")
        self.assertFalse(original["executable"])
        self.assertFalse(original["context_available"])
        self.assertIn("分档", original["parameter_error"])
        with self.assertRaisesRegex(ValueError, "固定参数"):
            save_entry(workspace.paths, workspace.request(**changes, mode="trial"))
        draft = save_entry(workspace.paths, workspace.request(**changes, mode="candidate"))
        self.assertEqual(draft["revision"], 2)
        saved = save_entry(workspace.paths, {**workspace.request(mode="trial", method_parameters=self.fixed),
                                           "expected_revision": 2})
        self.assertTrue(saved["executable"])
        self.assertFalse(get_entry(workspace.paths, "QUAL-A", 1)["executable"])
