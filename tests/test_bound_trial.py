"""Rule-bound independent trials use published inputs and never save an assessment."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.parse import urlparse

from slopekg.assessment.hybrid_assessment_http import route


class RuleTrialTests(TestCase):
    def setUp(self):
        self.rule = {
            "id": "slope-table", "revision": 3, "executable": True, "method_id": "interval_score",
            "method_parameters": {"unit": "deg", "bands": [
                {"label": "0～40", "score": 25, "lower": 0, "lower_inclusive": True,
                 "upper": 40, "upper_inclusive": True},
                {"label": "40～50", "score": 55, "lower": 40, "lower_inclusive": True,
                 "upper": 50, "upper_inclusive": True}
            ]},
        }
        self.body = {"method_id": "interval_score", "rule_id": "slope-table", "rule_revision": 3, "inputs": {"x": 32}}
        lookup = patch("slopekg.assessment.assessment_rule_library.get_entry", return_value=self.rule)
        self.lookup = lookup.start()
        self.addCleanup(lookup.stop)

    def trial(self, body, status=200):
        handler = SimpleNamespace(command="POST", write_json=Mock(), read_json_body=lambda: body)
        self.assertTrue(route(handler, urlparse("/api/slope-assessment/calculate"), None))
        data = handler.write_json.call_args
        self.assertEqual(data.kwargs.get("status", 200), status, data)
        return data.args[0]

    def test_bound_receipt_distinguishes_single_overlap_and_gap(self):
        receipt = self.trial(self.body)
        self.lookup.assert_called_once_with(None, "slope-table")
        self.assertEqual((receipt["value"], receipt["rule_id"], receipt["rule_revision"]), (25, "slope-table", 3))
        for x, matches in [(40, [25, 55]), (51, [])]:
            result = self.trial({**self.body, "inputs": {"x": x}})
            self.assertEqual(result["status"], "unresolved_rule")
            self.assertIsNone(result["value"])
            self.assertEqual([m["score"] for m in result["intermediates"]["matches"]], matches)

    def test_no_version_or_calculation_fallback(self):
        self.trial({**self.body, "rule_revision": 2}, status=409)
        for changes in [{"rule_revision": 3.0}, {"rule_revision": True}, {"rule_id": None},
                        {"method_id": "stability_gb"}, {"inputs": {"x": 40, "unit": "deg"}},
                        {"inputs": {"x": 40, "bands": []}}]:
            self.trial({**self.body, **changes}, status=400)
        for value in (None, False, -1, 91, "32", float("inf")):
            self.trial({**self.body, "inputs": {"x": value}}, status=400)
        for field in ["rule_id", "rule_revision"]:
            self.trial({k: v for k, v in self.body.items() if k != field}, status=400)
        self.rule["executable"] = False
        self.trial(self.body, status=400)

    def test_fixed_parameters_are_protected_for_other_methods_too(self):
        self.rule.update(method_id="stability_gb", method_parameters={"fst": 1.2})
        body = {**self.body, "method_id": "stability_gb", "inputs": {"fs": 1.15}}
        self.assertEqual(self.trial(body)["status"], "ok")
        self.trial({**body, "inputs": {"fs": 1.15, "fst": 1.3}}, status=400)
        self.lookup.reset_mock()
        free = self.trial({"method_id": "stability_gb", "inputs": {"fs": 1.0}})
        self.assertNotIn("rule_id", free)
        self.lookup.assert_not_called()
