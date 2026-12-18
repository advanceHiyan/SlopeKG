import shutil
import sys
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from slopekg.config import DemoPaths
from slopekg.core.storage import read_jsonl, write_json
from slopekg.library.manual import (
    merged_rule_library,
    save_manual_rule,
    manual_schema,
)


class ManualWorkflowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path.cwd() / ".tmp" / f"manual_test_{uuid.uuid4().hex}"
        self.root.mkdir(parents=True)

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def paths(self, root: Path) -> DemoPaths:
        return DemoPaths(root=root, output_dir=root / "output")

    def test_rule_schema_is_independent_and_cannot_mutate_the_next_response(self):
        schema = manual_schema()
        self.assertEqual(set(schema), {'rule_fields','rule_operators','rule_outputs','boundary'})
        schema['rule_fields'][0]['label'] = 'changed'
        schema['rule_operators'].clear()
        fresh = manual_schema()
        self.assertNotEqual(fresh['rule_fields'][0]['label'], 'changed')
        self.assertTrue(fresh['rule_operators'])

    def test_approved_manual_rule_is_kept_in_library(self) -> None:
        paths = self.paths(self.root)
        rule = save_manual_rule(
                {
                    "title": "高边坡重点复核",
                    "conditions": [{"field": "slope_height_m", "operator": "gte", "value": 40}],
                    "match": "all",
                    "priority": "P2",
                    "reason": "人工规则：坡高达到40m",
                    "approval_status": "approved",
                },
            paths,
        )
        library = merged_rule_library({"rules": [], "execution_enabled": False, "stats": {}}, paths)
        self.assertEqual(library["rules"], [rule])
        self.assertEqual(rule["approval_status"], "approved")
        self.assertEqual(rule["conditions"][0]["value"], "40")
        self.assertEqual(rule["output"]["screening_priority_code"], "P2")
        self.assertTrue({"execution_status", "execution_enabled", "risk_engine_candidate"}.isdisjoint(rule))
        self.assertEqual(read_jsonl(paths.manual_audit_jsonl)[0]["detail"], {"approval_status": "approved"})

    def test_reading_existing_manual_rules_does_not_reactivate_or_rewrite_them(self):
        paths = self.paths(self.root)
        saved = {"id": "manual_rule_1", "title": "人工复核", "approval_status": "approved"}
        old = dict(saved, execution_enabled=True, execution_status="executable", risk_engine_candidate=True)
        write_json(paths.manual_rules_json, {"rules": [old]})
        original = paths.manual_rules_json.read_bytes()
        library = merged_rule_library({"rules": [{"id": "source_rule"}]}, paths)
        self.assertEqual(library["rules"], [{"id": "source_rule"}, saved])
        self.assertEqual(library["stats"], {"rules": 2, "manual_rules": 1})
        self.assertEqual(paths.manual_rules_json.read_bytes(), original)

    def test_unsupported_manual_rule_is_stored_with_reasons(self) -> None:
        paths = self.paths(self.root)
        rule = save_manual_rule(
                {
                    "title": "复杂公式占位",
                    "conditions": [{"field": "custom_formula_result", "operator": "approximately", "value": "高"}],
                    "priority": "P1",
                    "approval_status": "approved",
                    "logic_note": "需要新的物理计算模块。",
                },
            paths,
        )
        library = merged_rule_library({"rules": [], "execution_enabled": False, "stats": {}}, paths)

        self.assertEqual(library["rules"], [rule])
        self.assertTrue(rule["unsupported_reasons"])
        self.assertEqual(rule["logic_note"], "需要新的物理计算模块。")


if __name__ == "__main__":
    unittest.main()
