"""Rule lifecycle tests use isolated synthetic source files, never engineering data."""
from __future__ import annotations

from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from slopekg.config import PATHS
from slopekg.assessment.assessment_rule_library import (
    catalog,
    get_entry,
    save_entry,
    SCHEMA_VERSION,
)
from slopekg.library.source_catalog import register, relocate
from slopekg.standard_assessment.contract import VersionConflict


class AssessmentRuleLibraryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="assessment-rules-")
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.paths = replace(PATHS, root=root, output_dir=root / "output", rules_dir=root / "output/rules")
        self.source = root / "data/rawPDF/standard.txt"
        self.source.parent.mkdir(parents=True)
        self.source.write_text("明确观察与未知情况分别保留。", encoding="utf-8")
        self.seed = root / "data/standards/assessment_rules.review.json"
        self.seed.parent.mkdir(parents=True)
        self.record = {"id": "QUAL-A", "revision": 1, "schema_version": SCHEMA_VERSION,
                       "title": "合成条款", "kind": "qualitative", "mode": "context", "branch": "macro",
                       "hazard_types": ["滑坡"], "condition_text": "明确观察与未知情况分别保留。",
                       "output_text": "分项条件", "output_kind": "observation", "allowed_outputs": ["有迹象"],
                       "input_requirements": ["原文"], "method_id": None, "method_parameters": {}, "context": {},
                       "sources": [{"path": "data/rawPDF/standard.txt", "sha256": hashlib.sha256(self.source.read_bytes()).hexdigest(),
                                    "pages": [], "clause": "1", "quote": "明确观察与未知情况分别保留。",
                                    "source_check": "transcribed_not_expert_approved"}],
                       "limitations": [], "review_issues": [], "actor": "seed", "reason": "synthetic fixture",
                       "adoption_status": "not_confirmed", "expert_approved": False}
        self.write_seed([self.record])

    def write_seed(self, entries):
        self.seed.write_text(json.dumps({"entries": entries}, ensure_ascii=False), encoding="utf-8")

    def request(self, **entry):
        return {"id": "QUAL-A", "expected_revision": 1, "actor": "reviewer", "reason": "修订解释", "entry": entry}

    def test_catalog_is_read_only_and_source_identity_can_follow_move(self):
        self.assertFalse((self.paths.root / "data/source_catalog.sqlite3").exists())
        row = catalog(self.paths)["entries"][0]
        self.assertEqual(row["source_status"], "current")
        self.assertTrue(row["context_available"])
        self.assertFalse(self.paths.manual_dir.exists())
        self.assertFalse((self.paths.root / "data/source_catalog.sqlite3").exists())
        reference = register(self.paths.root, self.source)
        dest = self.source.with_name("relocated.txt")
        self.source.rename(dest)
        relocate(self.paths.root, reference, dest)
        got = get_entry(self.paths, "QUAL-A")
        self.assertEqual(got["sources"][0]["resolved_path"], "data/rawPDF/relocated.txt")
        self.assertEqual(got["sources"][0]["source_document_id"], reference["source_document_id"])

    def test_revision_history_and_optimistic_concurrency(self):
        revised = save_entry(self.paths, self.request(title="修订标题"))
        self.assertEqual(revised["revision"], 2)
        self.assertEqual(get_entry(self.paths, "QUAL-A", 1)["title"], "合成条款")
        self.assertEqual(len(revised["history"]), 2)
        with self.assertRaises(VersionConflict):
            save_entry(self.paths, self.request(title="过期编辑"))
        disabled = save_entry(self.paths, {**self.request(mode="disabled"), "expected_revision": 2})
        self.assertEqual(disabled["revision"], 3)
        self.assertFalse(disabled["context_available"])
        self.assertTrue(get_entry(self.paths, "QUAL-A", 1)["context_available"])

    def test_simultaneous_edit_preserves_exactly_one_new_revision(self):
        def edit(title):
            try:
                return save_entry(self.paths, self.request(title=title))["revision"]
            except VersionConflict:
                return "conflict"
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(edit, ["编辑甲", "编辑乙"]))
        self.assertEqual(results.count(2), 1)
        self.assertEqual(results.count("conflict"), 1)
        self.assertEqual(len(get_entry(self.paths, "QUAL-A")["history"]), 2)

    def test_extraction_or_seed_refresh_cannot_overwrite_saved_revision(self):
        save_entry(self.paths, self.request(condition_text="修改后的解释"))
        updated = deepcopy(self.record); updated["condition_text"] = "后来重新转录"
        self.write_seed([updated])
        self.paths.rules_dir.mkdir(parents=True)
        self.paths.rules_json.write_text('{"rules":[{"id":"QUAL-A","title":"重新提取"}]}', encoding="utf-8")
        self.assertEqual(get_entry(self.paths, "QUAL-A")["condition_text"], "修改后的解释")
        self.assertEqual(get_entry(self.paths, "QUAL-A", 1)["condition_text"], self.record["condition_text"])

    def test_source_bytes_change_disables_context_without_rewriting_history(self):
        old_hash = get_entry(self.paths, "QUAL-A")["snapshot_hash"]
        self.source.write_text("替换原件内容", encoding="utf-8")
        got = get_entry(self.paths, "QUAL-A")
        self.assertEqual(got["sources"][0]["status"], "stale")
        self.assertFalse(got["context_available"])
        self.assertEqual(got["snapshot_hash"], old_hash)

    def test_new_entry_server_freezes_source_hash_without_claiming_review(self):
        entry = {k: deepcopy(self.record[k]) for k in ("title", "kind", "mode", "branch", "condition_text", "output_text", "output_kind")}
        entry["sources"] = [{"path": "data/rawPDF/standard.txt", "clause": "1", "quote": "明确观察"}]
        got = save_entry(self.paths, {"expected_revision": 0, "actor": "reviewer", "reason": "补条文", "entry": entry})
        self.assertEqual(got["revision"], 1)
        self.assertEqual(got["sources"][0]["sha256"], hashlib.sha256(self.source.read_bytes()).hexdigest())
        self.assertEqual(got["sources"][0]["source_check"], "unchecked")
        self.assertFalse(got["expert_approved"])

    def test_readonly_source_and_adoption_fields_cannot_be_forged(self):
        for field in ("expert_approved", "source_checked", "adoption_status", "revision"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                save_entry(self.paths, self.request(**{field: True}))
        with self.assertRaises(ValueError):
            save_entry(self.paths, self.request(sources=[{"path": "data/rawPDF/standard.txt", "clause": "1", "source_check": "verified"}]))
        self.assertEqual(get_entry(self.paths, "QUAL-A")["revision"], 1)

    def test_source_replacement_is_explicit_and_keeps_original_version(self):
        second = self.source.with_name("new.txt"); second.write_text("新条文", encoding="utf-8")
        request = self.request(sources=[{"path": "data/rawPDF/new.txt", "clause": "2"}])
        with self.assertRaises(ValueError): save_entry(self.paths, request)
        request["source_change_reason"] = "收到新版，需重新核对"
        result = save_entry(self.paths, request)
        self.assertEqual(result["sources"][0]["source_check"], "unchecked")
        self.assertEqual(get_entry(self.paths, "QUAL-A", 1)["sources"][0]["path"], "data/rawPDF/standard.txt")

    def test_invalid_method_and_incomplete_rule_cannot_claim_execution(self):
        with self.assertRaises(ValueError):
            save_entry(self.paths, self.request(kind="deterministic", mode="trial", method_id="eval_python"))
        with self.assertRaises(ValueError):
            save_entry(self.paths, self.request(kind="incomplete", mode="context"))
        with self.assertRaises(ValueError):
            save_entry(self.paths, self.request(kind="qualitative", mode="trial", method_id="bishop_d30"))
        with patch("slopekg.assessment.assessment_rule_library._method_available", return_value=True):
            row = save_entry(self.paths, self.request(kind="deterministic", mode="trial", method_id="stability_gb"))
            self.assertTrue(row["executable"])
            self.assertFalse(row["expert_approved"])

    def test_path_escape_and_wrong_source_hash_are_rejected(self):
        for src in [{"path": "../secret.txt", "clause": "1"},
                    {"path": ".private/evaluation/sealed_holdout/private.pdf", "clause": "1"},
                    {"path": "data/rawPDF/standard.txt", "clause": "1", "sha256": "0" * 64}]:
            req = self.request(sources=[src]); req["source_change_reason"] = "测试拒绝"
            with self.subTest(src=src), self.assertRaises((ValueError, OSError)):
                save_entry(self.paths, req)

    def test_source_id_cannot_redirect_an_innocent_path_to_another_source(self):
        other = self.source.with_name("other.txt"); other.write_text("另一份原件", encoding="utf-8")
        reference = register(self.paths.root, other)
        request = self.request(sources=[{"path": "data/rawPDF/standard.txt", "clause": "1",
                                        "source_document_id": reference["source_document_id"]}])
        request["source_change_reason"] = "错误配对"
        with self.assertRaises(ValueError): save_entry(self.paths, request)

    def test_no_boolean_revision_and_no_nonfinite_parameters(self):
        with self.assertRaises(ValueError): save_entry(self.paths, {**self.request(title="x"), "expected_revision": True})
        with self.assertRaises(ValueError): save_entry(self.paths, self.request(method_parameters={"x": float("nan")}))
        with self.assertRaises(ValueError): get_entry(self.paths, "QUAL-A", True)

    def write_pptx(self, *, second_target="slides/slide3.xml", external=False, missing=False):
        source = self.source.with_name("synthetic.pptx")
        with ZipFile(source, "w") as archive:
            archive.writestr("ppt/presentation.xml", '''
                <p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"
                 xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
                 <p:sldIdLst><p:sldId id="256" r:id="rId9"/><p:sldId id="257" r:id="rId3"/></p:sldIdLst>
                </p:presentation>''')
            extra = ' TargetMode="External"' if external else ""
            second = "" if missing else ('<Relationship Id="rId3" '
                      'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" '
                      f'Target="{second_target}"{extra}/>')
            archive.writestr("ppt/_rels/presentation.xml.rels", '''
                <Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
                <Relationship Id="rId9" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide"
                Target="slides/slide9.xml"/>''' + second + "</Relationships>")
            for number in (3, 9, 100):  # A stray member is deliberately not a logical slide.
                archive.writestr(f"ppt/slides/slide{number}.xml",
                                 '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"/>')
        return source

    def test_ppt_source_uses_presentation_order_and_preserves_previous_source(self):
        source = self.write_pptx()
        reference = register(self.paths.root, source)
        request = self.request(sources=[{"path": "data/rawPDF/synthetic.pptx", "pages": [2],
                                        "source_document_id": reference["source_document_id"], "quote": "合成示例"}])
        request["source_change_reason"] = "接收演示文稿"
        revised = save_entry(self.paths, request)
        self.assertEqual(revised["sources"][0]["slide_count"], 2)
        self.assertEqual(revised["sources"][0]["source_kind"], "slides")
        self.assertEqual(revised["sources"][0]["sha256"], hashlib.sha256(source.read_bytes()).hexdigest())
        self.assertEqual(get_entry(self.paths, "QUAL-A", 1)["sources"][0]["path"], "data/rawPDF/standard.txt")
        from slopekg.assessment.assessment_rule_library import _pptx_slides
        self.assertEqual(_pptx_slides(source), ["ppt/slides/slide9.xml", "ppt/slides/slide3.xml"])

    def test_ppt_page_boundaries_do_not_count_unreferenced_members(self):
        self.write_pptx()
        for pages in ([], [3], [9], [True], [1, 1]):
            request = self.request(sources=[{"path": "data/rawPDF/synthetic.pptx", "pages": pages, "clause": "示例"}])
            request["source_change_reason"] = "测试拒绝"
            with self.subTest(pages=pages), self.assertRaises(ValueError):
                save_entry(self.paths, request)
        self.assertEqual(get_entry(self.paths, "QUAL-A")["revision"], 1)

    def test_ppt_broken_external_and_duplicate_relationships_are_rejected(self):
        for options in ({"missing": True}, {"external": True}, {"second_target": "slides/slide9.xml"},
                        {"second_target": "slides/missing.xml"}, {"second_target": "../../outside.xml"}):
            self.write_pptx(**options)
            request = self.request(sources=[{"path": "data/rawPDF/synthetic.pptx", "pages": [1]}])
            request["source_change_reason"] = "测试拒绝"
            with self.subTest(options=options), self.assertRaises(ValueError):
                save_entry(self.paths, request)

    def test_low_rule_rejects_method_and_label_substitution(self):
        record = deepcopy(self.record)
        record["id"] = "PROJECT-DEFORMATION-LOW-GAP"
        record.update(kind="incomplete", mode="disabled", allowed_outputs=[])
        self.write_seed([record])
        for change in ({"kind": "qualitative", "mode": "context", "allowed_outputs": ["低风险"]},
                       {"kind": "deterministic", "mode": "trial", "method_id": "stability_gb"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                save_entry(self.paths, {**self.request(**change), "id": record["id"]})


if __name__ == "__main__":
    unittest.main()
