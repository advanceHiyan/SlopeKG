"""Package upgrades use synthetic, isolated workspaces and never change raw files."""
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from slopekg.assessment import assessment_rule_library as library
from slopekg.assessment import assessment_rule_updates as updates
from slopekg.config import PATHS
from slopekg.standard_assessment.contract import VersionConflict


class RuleUpdateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="assessment-rule-update-")
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.paths = replace(PATHS, root=root, output_dir=root / "output")
        raw = root / "data/rawPDF"
        raw.mkdir(parents=True)
        self.old = raw / "old.txt"
        self.new = raw / "new.txt"
        self.old.write_text("旧版合成条款", encoding="utf-8")
        self.new.write_text("新版合成条款", encoding="utf-8")
        self.record = {"id": "QUAL-A", "revision": 1, "schema_version": library.SCHEMA_VERSION,
                       "title": "合成条款", "kind": "qualitative", "mode": "context", "branch": "macro",
                       "condition_text": "旧版合成条款", "output_text": "条件", "output_kind": "observation",
                       "allowed_outputs": [], "method_id": None, "method_parameters": {}, "context": {},
                       "sources": [self.source(self.old)], "actor": "fixture", "reason": "合成测试",
                       "adoption_status": "not_confirmed", "expert_approved": False}
        self.seed = root / library.SEED_FILE
        self.seed.parent.mkdir(parents=True)
        self.write_seed([self.record])
        self.package = {"schema_version": updates.PACKAGE_SCHEMA, "package_id": "synthetic-v1",
                        "reason": "测试更新包", "items": [self.item("QUAL-A")]}

    def source(self, path):
        return {"path": path.relative_to(self.paths.root).as_posix(),
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "pages": [], "clause": "合成第1条"}

    def item(self, rid, *, record=None, new=False):
        original = record or self.record
        entry = {k: deepcopy(v) for k, v in original.items() if k in library.EDITABLE}
        entry.update(condition_text="新版合成条款", sources=[self.source(self.new)])
        return {"rule_id": rid, "expected_revision": 0 if new else original["revision"],
                "expected_snapshot_hash": None if new else library._sha(original), "entry": entry}

    def write_seed(self, entries):
        self.seed.write_text(json.dumps({"entries": entries}, ensure_ascii=False), encoding="utf-8")

    def edit(self, rid="QUAL-A", revision=1, **entry):
        return library.save_entry(self.paths, {"id": rid, "expected_revision": revision,
                    "actor": "人工复核", "reason": "合成编辑", "entry": entry})

    def test_preview_does_not_initialize_workspace_or_source_catalog(self):
        report = updates.preview_update(self.paths, self.package)
        self.assertEqual(report["counts"]["ready"], 1)
        self.assertFalse(self.paths.output_dir.exists())
        self.assertFalse((self.paths.root / "data/source_catalog.sqlite3").exists())

    def test_apply_is_idempotent_and_keeps_seed_raw_and_revision_one(self):
        seed_bytes, old_bytes = self.seed.read_bytes(), self.old.read_bytes()
        first = updates.apply_update(self.paths, self.package)
        self.assertEqual(first["counts"]["applied"], 1)
        row = library.get_entry(self.paths, "QUAL-A")
        self.assertEqual(row["revision"], 2)
        self.assertEqual(row["condition_text"], "新版合成条款")
        self.assertFalse(row["expert_approved"])
        self.assertEqual(library.get_entry(self.paths, "QUAL-A", 1)["sources"][0]["path"], "data/rawPDF/old.txt")
        saved = library._manual_file(self.paths).read_bytes()
        second = updates.apply_update(self.paths, self.package)
        self.assertFalse(second["applied"])
        self.assertEqual(second["counts"]["already_applied"], 1)
        self.assertEqual(saved, library._manual_file(self.paths).read_bytes())
        self.assertEqual(seed_bytes, self.seed.read_bytes())
        self.assertEqual(old_bytes, self.old.read_bytes())

    def test_human_revision_is_skipped_while_independent_new_entry_is_applied(self):
        self.edit(title="人工已修改")
        self.package["items"].append(self.item("QUAL-NEW", new=True))
        report = updates.apply_update(self.paths, self.package)
        self.assertEqual(report["counts"]["conflict"], 1)
        self.assertEqual(report["counts"]["applied"], 1)
        self.assertIn("title", report["items"][0]["changed_fields"])
        self.assertEqual(library.get_entry(self.paths, "QUAL-A")["title"], "人工已修改")
        self.assertEqual(library.get_entry(self.paths, "QUAL-NEW")["revision"], 1)

    def test_same_revision_with_changed_baseline_is_a_conflict(self):
        changed = {**self.record, "condition_text": "基线被替换"}
        self.write_seed([changed])
        report = updates.apply_update(self.paths, self.package)
        self.assertEqual(report["counts"]["conflict"], 1)
        self.assertFalse(library._manual_file(self.paths).exists())

    def test_changed_source_blocks_before_any_revision_is_written(self):
        self.new.write_text("原件被更换", encoding="utf-8")
        report = updates.apply_update(self.paths, self.package)
        self.assertEqual(report["counts"]["blocked"], 1)
        self.assertFalse(library._manual_file(self.paths).exists())

    def test_source_changed_after_apply_is_reported_without_history_rewrite(self):
        updates.apply_update(self.paths, self.package)
        saved = library._manual_file(self.paths).read_bytes()
        self.new.write_text("原件被更换", encoding="utf-8")
        report = updates.apply_update(self.paths, self.package)
        self.assertEqual(report["counts"]["blocked"], 1)
        self.assertEqual(saved, library._manual_file(self.paths).read_bytes())

    def test_dependency_conflict_propagates_regardless_of_item_order(self):
        self.edit(title="人工已修改")
        child = self.item("QUAL-CHILD", new=True)
        child["depends_on"] = ["QUAL-A"]
        grandchild = self.item("QUAL-GRANDCHILD", new=True)
        grandchild["depends_on"] = ["QUAL-CHILD"]
        self.package["items"] = [grandchild, child, self.package["items"][0]]
        report = updates.apply_update(self.paths, self.package)
        self.assertEqual(report["counts"]["blocked"], 2)
        self.assertEqual(report["counts"]["conflict"], 1)
        self.assertFalse(report["applied"])

    def test_manual_edit_after_apply_removes_package_markers_and_is_not_overwritten(self):
        updates.apply_update(self.paths, self.package)
        self.edit(revision=2, title="应用后人工修订")
        saved = library._manual_file(self.paths).read_bytes()
        report = updates.apply_update(self.paths, self.package)
        self.assertEqual(report["counts"]["conflict"], 1)
        self.assertEqual(saved, library._manual_file(self.paths).read_bytes())
        self.assertNotIn("update_package_id", library.get_entry(self.paths, "QUAL-A"))

    def test_direct_manual_file_edit_cannot_impersonate_unchanged_applied_content(self):
        updates.apply_update(self.paths, self.package)
        file = library._manual_file(self.paths)
        saved = json.loads(file.read_text(encoding="utf-8"))
        saved["entries"]["QUAL-A"]["revisions"][-1]["title"] = "外部人工修改"
        file.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
        report = updates.preview_update(self.paths, self.package)
        self.assertEqual(report["counts"]["conflict"], 1)

    def test_batch_revalidation_failure_writes_no_partial_result(self):
        self.package["items"].append(self.item("QUAL-NEW", new=True))
        prepare = library._prepare_entry
        calls = []
        def changed_between_preview_and_save(paths, body, rows):
            calls.append(body["id"])
            if len(calls) == 4:  # both previews succeeded; second staged save fails
                raise ValueError("原件在提交前改变")
            return prepare(paths, body, rows)
        with patch.object(library, "_prepare_entry", side_effect=changed_between_preview_and_save):
            with self.assertRaisesRegex(ValueError, "提交前改变"):
                updates.apply_update(self.paths, self.package)
        self.assertFalse(library._manual_file(self.paths).exists())
        self.assertEqual(library.get_entry(self.paths, "QUAL-A")["revision"], 1)

    def test_batch_and_manual_save_share_the_same_write_guard(self):
        # OS lock is deliberately acquired on another file handle, as a CLI process would.
        with library._write_guard(self.paths):
            with self.assertRaises(VersionConflict):
                self.edit(title="冲突写入")
        self.assertFalse(library._manual_file(self.paths).exists())

    def test_low_update_waits_for_agent_policy_validator(self):
        item = self.package["items"][0]
        item.update(rule_id="PROJECT-DEFORMATION-LOW-GAP", expected_revision=0, expected_snapshot_hash=None)
        item["entry"]["allowed_outputs"] = ["低风险—蠕变变形"]
        with patch("slopekg.assessment.assessment_agent.SUPPORTED_CONDITION_POLICY_VERSION", "not-ready"):
            report = updates.apply_update(self.paths, self.package)
        self.assertEqual(report["counts"]["blocked"], 1)
        self.assertFalse(library._manual_file(self.paths).exists())

    def test_trial_update_waits_for_implemented_method(self):
        self.package["items"][0]["entry"].update(kind="deterministic", mode="trial", method_id="planar_project_20261127")
        with patch.object(library, "_method_available", return_value=False):
            report = updates.apply_update(self.paths, self.package)
        self.assertEqual(report["counts"]["blocked"], 1)
        self.assertFalse(library._manual_file(self.paths).exists())

    def test_malformed_package_never_writes_a_workspace(self):
        cases = []
        missing_hash = deepcopy(self.package)
        del missing_hash["items"][0]["entry"]["sources"][0]["sha256"]
        cases.append(missing_hash)
        cycle = deepcopy(self.package)
        cycle["items"][0]["depends_on"] = ["QUAL-A"]
        cases.append(cycle)
        unknown_dependency = deepcopy(self.package)
        unknown_dependency["items"][0]["depends_on"] = ["MISSING"]
        cases.append(unknown_dependency)
        no_reason = deepcopy(self.package)
        del no_reason["reason"]
        cases.append(no_reason)
        for package in cases:
            with self.subTest(package=package), self.assertRaises(ValueError):
                updates.apply_update(self.paths, package)
        self.assertFalse(self.paths.output_dir.exists())


if __name__ == "__main__":
    unittest.main()
