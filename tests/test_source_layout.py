"""Guard the runtime paths that change when flat modules become subpackages."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from slopekg.config import ROOT
from slopekg.core.provenance import source_revision


class SourceLayoutTests(unittest.TestCase):
    def test_nested_module_edit_changes_revision(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'feature').mkdir()
            module = root / 'feature' / 'worker.py'
            module.write_text('VALUE = 1\n', encoding='utf-8')
            before = source_revision(root)
            module.write_text('VALUE = 2\n', encoding='utf-8')
            self.assertNotEqual(before, source_revision(root))

    def test_module_location_is_part_of_revision(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'first').mkdir()
            (root / 'second').mkdir()
            module = root / 'first' / 'worker.py'
            module.write_text('VALUE = 1\n', encoding='utf-8')
            before = source_revision(root)
            module.rename(root / 'second' / 'worker.py')
            self.assertNotEqual(before, source_revision(root))

    def test_generated_non_python_files_do_not_change_revision(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'worker.py').write_text('VALUE = 1\n', encoding='utf-8')
            before = source_revision(root)
            cache = root / '__pycache__'
            cache.mkdir()
            (cache / 'worker.pyc').write_bytes(b'cached bytecode')
            self.assertEqual(before, source_revision(root))

    def test_sdk_tool_script_can_bootstrap_from_its_file_path(self):
        # Without --tool it validates only the CLI contract; no workspace or model is opened.
        result = subprocess.run(
            [sys.executable, str(ROOT / 'src/slopekg/assessment/assessment_agent.py')],
            capture_output=True, text=True, encoding='utf-8', timeout=30,
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(json.loads(result.stdout), {
            'ok': False, 'error': 'expected --tool WORKSPACE ACTION',
        })
