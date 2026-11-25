"""Source identity must survive moves without changing frozen evidence."""
from pathlib import Path
import shutil
import tempfile
import unittest

from slopekg.source_catalog import register, relocate, resolve


class SourceCatalogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'data/rawPDF/a.pdf'
        self.path.parent.mkdir(parents=True)
        self.path.write_bytes(b'original source')

    def test_move_preserves_id_and_old_absolute_and_relative_aliases(self):
        ref = register(self.root, self.path)
        old = str(self.path)
        new = self.path.parent / 'nested/a.pdf'
        new.parent.mkdir()
        self.path.rename(new)
        relocate(self.root, ref, new)
        for value in [ref, old, 'data/rawPDF/a.pdf', 'data\\rawPDF\\a.pdf']:
            self.assertEqual(resolve(self.root, value), new)
        self.assertEqual(register(self.root, new)['source_document_id'], ref['source_document_id'])
        self.assertFalse(self.path.exists())

    def test_concurrent_registration_cannot_create_two_identities(self):
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=4) as pool:
            refs = list(pool.map(lambda _: register(self.root, self.path), range(12)))
        self.assertEqual(len({r['source_document_id'] for r in refs}), 1)

    def test_queued_job_resolves_moved_source_and_rejects_changed_version(self):
        from unittest.mock import patch
        from tests.support import workspace_paths
        from slopekg.pipeline import DemoPipeline
        ref = register(self.root, self.path)
        token = ref['source_document_id'] + '@' + ref['source_sha256']
        old = str(self.path)
        new = self.path.parent / 'moved.pdf'
        self.path.rename(new)
        relocate(self.root, ref, new)
        pipeline = DemoPipeline(workspace_paths(self.root))
        with patch.object(pipeline, '_recognize', return_value={}) as recognize:
            pipeline.run(recognizer='agent', input_pdfs=[old], source_references=[token], prepare_only=True,
                         page_selections={old: [1]})
            self.assertEqual(recognize.call_args.kwargs['input_pdfs'], [str(new)])
            self.assertEqual(recognize.call_args.kwargs['page_selections'], {str(new): [1]})
            new.write_bytes(b'wrong version')
            with self.assertRaises(OSError):
                pipeline.run(recognizer='agent', input_pdfs=[old], source_references=[token], prepare_only=True)
            self.assertEqual(recognize.call_count, 1)

    def test_modified_file_does_not_silently_replace_old_version(self):
        ref = register(self.root, self.path)
        self.path.write_bytes(b'replacement')
        with self.assertRaises(OSError):
            resolve(self.root, ref)
        other = register(self.root, self.path)
        self.assertEqual(ref['source_document_id'], other['source_document_id'])
        self.assertNotEqual(ref['source_sha256'], other['source_sha256'])
        with self.assertRaises(ValueError):
            resolve(self.root, ref['source_document_id'])
        self.assertEqual(resolve(self.root, other), self.path)

    def test_identical_files_and_same_names_do_not_merge(self):
        ref = register(self.root, self.path)
        other = self.path.parent / 'second/a.pdf'
        other.parent.mkdir()
        other.write_bytes(self.path.read_bytes())
        self.assertNotEqual(ref['source_document_id'], register(self.root, other)['source_document_id'])

    def test_old_path_finds_current_version_after_an_explicit_edit_and_move(self):
        old = str(self.path)
        original = register(self.root, self.path)
        self.path.write_bytes(b'updated markdown links')
        updated = register(self.root, self.path)
        destination = self.path.parent / 'new.pdf'
        self.path.rename(destination)
        relocate(self.root, updated, destination)
        self.assertEqual(resolve(self.root, old), destination)
        with self.assertRaises(OSError):
            resolve(self.root, original)

    def test_project_move_with_old_absolute_reference(self):
        ref = register(self.root, self.path)
        moved = self.root / 'relocated-project'
        shutil.copytree(self.root / 'data', moved / 'data')
        self.assertEqual(resolve(moved, str(self.path)), moved / ref['relative_path'])

    def test_rejects_escape_and_sealed_input(self):
        for value in ['../outside.pdf', '.private/evaluation/sealed_holdout/a.pdf']:
            with self.assertRaises(ValueError):
                resolve(self.root, value, must_exist=False)

    def test_unknown_id_and_wrong_version_fail_closed(self):
        ref = register(self.root, self.path)
        with self.assertRaises(ValueError):
            resolve(self.root, ref['source_document_id'] + '@' + '0' * 64)
        with self.assertRaises(ValueError):
            resolve(self.root, 'src_missing')
