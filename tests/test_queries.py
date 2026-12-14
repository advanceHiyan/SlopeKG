from pathlib import Path
import tempfile
import unittest

from slopekg.graph.queries import current_graph, document_inventory
from slopekg.core.storage import write_json
from tests.support import workspace_paths, sample_graph


class QueryTests(unittest.TestCase):
    def test_generated_graph_never_reads_old_manual_or_recognition_overlays(self):
        with tempfile.TemporaryDirectory() as directory:
            paths = workspace_paths(Path(directory))
            write_json(paths.graph_json, sample_graph())
            write_json(paths.manual_dir / 'slope_overrides.json', {'records': {'s1': {'fields': {'slope_height_m': 12}}}})
            write_json(paths.manual_dir / 'dossier_recognition.json', {'s1': {'values': {'slope_height_m': 15}}})
            self.assertEqual(current_graph(paths), sample_graph())
            self.assertEqual(document_inventory(paths)["count"], 0)
