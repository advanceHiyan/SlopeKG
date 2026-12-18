"""Anonymous regression cases for publication, cached sources and exports."""
import copy
import json
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

from slopekg.graph.exporter import export_standalone_html
from slopekg.pipeline import (
    DemoPipeline,
    graph_matches_documents,
    mark_cached_ocr_tasks,
    source_file_matches_record,
)
from slopekg.core.storage import write_json, write_jsonl
from slopekg.basic_scan.parsers import GEOMETRY_VERSION
from tests.support import workspace_paths, sample_graph
from scripts import run_pipeline


class ResultConsistencyTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.paths = workspace_paths(Path(directory.name))

    def payload(self, file):
        match = re.search(r'<script id="slopekg-data" type="application/json">([\s\S]*?)</script>', file.read_text(encoding="utf-8"))
        return json.loads(match.group(1))

    def test_removed_deep_export_is_rejected(self):
        write_json(self.paths.graph_json, sample_graph())
        with self.assertRaises(ValueError):
            export_standalone_html(self.paths.output_dir / "deep.html", paths=self.paths, graph_mode="deep")

    def test_basic_export_uses_basic_metadata_and_generated_values(self):
        graph = sample_graph()
        graph['nodes'][0]['props']['slope_height_m'] = 42
        write_json(self.paths.basic_graph_json, graph)
        write_json(self.paths.basic_state_json, {"parse_mode": "basic"})
        write_json(self.paths.state_json, {"parse_mode": "deep"})
        write_json(self.paths.output_dir / "evaluation.basic.json", {"mode": "basic"})
        write_json(self.paths.evaluation_json, {"mode": "deep"})
        file = self.paths.output_dir / "basic.html"
        export_standalone_html(file, paths=self.paths, graph_mode="basic")
        payload = self.payload(file)
        self.assertEqual(payload["state"]["parse_mode"], "basic")
        self.assertEqual(payload["evaluation"]["mode"], "basic")
        self.assertEqual(payload["graph"]["nodes"][0]["props"]["slope_height_m"], 42)
        self.assertTrue(payload["completeness"].get("reports"))

    def test_same_size_and_mtime_do_not_hide_changed_source_hash(self):
        graph = {"meta": {"pipeline": {"source_documents": [{
            "file_name": "sample.pdf", "size_bytes": 20, "mtime_ns": 10, "sha256": "old",
        }]}}}
        documents = [{"file_name": "sample.pdf", "source_size_bytes": 20, "source_mtime_ns": 10, "source_sha256": "new"}]
        self.assertFalse(graph_matches_documents(graph, documents))

    def test_unchanged_stat_with_wrong_hash_does_not_reuse_old_parse(self):
        file = self.paths.root / "sample.pdf"
        file.write_bytes(b"new source")
        record = {"source_size_bytes": file.stat().st_size, "source_mtime_ns": file.stat().st_mtime_ns,
                  "source_sha256": "old", "geometry_version": GEOMETRY_VERSION}
        self.assertFalse(source_file_matches_record(file, record))

    def test_valid_parse_cache_is_reused(self):
        self.paths.raw_dir.mkdir(parents=True)
        file = self.paths.raw_dir / "sample.pdf"
        file.write_bytes(b"same source")
        write_jsonl(self.paths.parsed_dir / "documents.jsonl", [{"id": "doc", "file_name": file.name,
            "source_size_bytes": file.stat().st_size, "source_mtime_ns": file.stat().st_mtime_ns,
            "geometry_version": GEOMETRY_VERSION}])
        write_jsonl(self.paths.parsed_dir / "pages.jsonl", [{"id": "page", "document_id": "doc"}])
        self.assertEqual(DemoPipeline(self.paths).load_parsed_documents()["changed_document_ids"], [])

    def test_legacy_geometry_is_not_mistaken_for_a_current_parse(self):
        file=self.paths.root/'anonymous.pdf';file.write_bytes(b'unchanged source')
        record={'source_size_bytes':file.stat().st_size,'source_mtime_ns':file.stat().st_mtime_ns}
        self.assertFalse(source_file_matches_record(file,record))
        record['geometry_version']=GEOMETRY_VERSION
        self.assertTrue(source_file_matches_record(file,record))


    def test_missing_ocr_cache_is_retried_but_successful_blank_page_is_not(self):
        rows = mark_cached_ocr_tasks([
            {"id": "lost", "status": "done", "items": 3},
            {"id": "blank", "status": "done", "items": 0},
        ], [])
        self.assertEqual(rows[0]["status"], "pending")
        self.assertEqual(rows[1]["status"], "done")


    def test_reuse_parsed_rejects_modified_raw_pdf(self):
        self.paths.raw_dir.mkdir(parents=True)
        file = self.paths.raw_dir / "sample.pdf"
        file.write_bytes(b"new source")
        write_jsonl(self.paths.parsed_dir / "documents.jsonl", [{"id": "doc", "file_name": file.name, "source_size_bytes": 1, "source_mtime_ns": 0}])
        write_jsonl(self.paths.parsed_dir / "pages.jsonl", [{"id": "page", "document_id": "doc"}])
        with self.assertRaises(ValueError):
            DemoPipeline(self.paths).load_parsed_documents()
