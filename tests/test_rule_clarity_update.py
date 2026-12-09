"""Source corrections and rule revisions must not rewrite historical snapshots."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest

from slopekg.assessment import assessment_rule_library as library
from slopekg.assessment.assessment_rule_updates import apply_update, preview_update
from slopekg.assessment.assessment_calculations import calculate
from slopekg.config import PATHS


PACKAGE = PATHS.root / "data/standards/assessment_rules.20261203.review.json"


class RuleClarityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="slopekg-rule-clarity-")
        self.addCleanup(self.tmp.cleanup)
        self.paths = replace(PATHS, output_dir=Path(self.tmp.name))
        self.package = json.loads(PACKAGE.read_text(encoding="utf-8"))
        history = library._read_revisions(PATHS)
        expected = {item["rule_id"]: item["expected_revision"] for item in self.package["items"]}
        # Only copy small rule histories, never assessments, PDFs or source catalogs.
        baseline = {rid: {"revisions": revisions[:expected.get(rid, len(revisions))]}
                    for rid, revisions in history.items()}
        self.paths.manual_dir.mkdir(parents=True)
        library._manual_file(self.paths).write_text(json.dumps({"schema_version": library.SCHEMA_VERSION,
                                                               "entries": baseline}), encoding="utf-8")

    def test_atomic_update_idempotency_and_original_rule_conditions(self):
        before = library._read_revisions(self.paths)
        preview = preview_update(self.paths, self.package)
        self.assertEqual(preview["counts"]["ready"], len(self.package["items"]))
        apply_update(self.paths, self.package)
        after = library._read_revisions(self.paths)
        for rid, history in before.items():
            self.assertEqual(after[rid][:len(history)], history, rid)
        for rid in ("PROJECT-DEFORMATION-LARGE", "PROJECT-DEFORMATION-MEDIUM",
                    "PROJECT-STRUCTURE-LARGE", "PROJECT-STRUCTURE-MEDIUM", "PROJECT-DEFORMATION-LOW-GAP"):
            self.assertEqual(after[rid][-1]["condition_text"], before[rid][-1]["condition_text"])
            self.assertEqual(after[rid][-1]["sources"], before[rid][-1]["sources"])
        payload = library._manual_file(self.paths).read_bytes()
        self.assertFalse(apply_update(self.paths, self.package)["applied"])
        self.assertEqual(library._manual_file(self.paths).read_bytes(), payload)

    def test_scoring_endpoints_follow_literal_inequalities(self):
        entries = {i["rule_id"]: i["entry"] for i in self.package["items"]}
        for number, expected in [(0, 85), (29.9, 85), (30, 55), (40, 55), (40.1, 20), (90, 20)]:
            result = calculate("interval_score", {**entries["APPENDIX-9-ANGLE"]["method_parameters"], "x": number})
            self.assertEqual((result["status"], result["value"]), ("ok", expected))
        for number in (10, 25, 40):
            result = calculate("interval_score", {**entries["APPENDIX-10-ANGLE"]["method_parameters"], "x": number})
            self.assertEqual(result["status"], "unresolved_rule")
            self.assertEqual(len(result["intermediates"]["matches"]), 2)
        for number, expected in [(0, 90), (50, 55), (90, 85)]:
            result = calculate("interval_score", {**entries["APPENDIX-10-ANGLE"]["method_parameters"], "x": number})
            self.assertEqual((result["status"], result["value"]), ("ok", expected))
        for rid in ("APPENDIX-9-ANGLE", "APPENDIX-10-ANGLE"):
            for number in (-1, 91):
                result = calculate("interval_score", {**entries[rid]["method_parameters"], "x": number})
                self.assertEqual(result["status"], "unresolved_rule")

    def test_only_concrete_source_problems_remain_and_placeholders_have_no_inputs(self):
        apply_update(self.paths, self.package)
        rows = {key: history[-1] for key, history in library._read_revisions(self.paths).items()}
        for row in rows.values():
            self.assertFalse(any(text.startswith("RV-") for text in row.get("review_issues", [])))
        for rid in ("PROJECT-STABLE-GAP", "PROJECT-FUSION-GAP"):
            self.assertEqual(rows[rid]["input_requirements"], [])
            self.assertEqual(rows[rid]["kind"], "incomplete")
        self.assertEqual(len(rows["GBT40112-T8-CONTEXT"]["review_issues"]), 2)


if __name__ == "__main__":
    unittest.main()
