"""Source identity must survive moves without changing frozen evidence."""
from pathlib import Path
import shutil
import tempfile
import unittest

from slopekg.library.source_catalog import add_alias, register, relocate, resolve


class SourceCatalogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'data/rawPDF/a.pdf'
        self.path.parent.mkdir(parents=True)
        self.path.write_bytes(b'original source')

    def test_picker_counts_real_pages_and_keeps_separate_hash_histories(self):
        import fitz
        from tests.support import workspace_paths
        from slopekg.recognition.recognition import recognition_documents
        paths = workspace_paths(self.root)
        def write(n):
            with fitz.open() as pdf:
                for _ in range(n):
                    pdf.new_page()
                pdf.save(self.path)
        write(1)
        register(self.root,self.path)
        other = self.path.parent / 'survey/a.pdf'
        other.parent.mkdir()
        shutil.copyfile(self.path,other)
        write(2)
        shutil.copyfile(self.path,self.path.with_name('a_1.pdf'))
        rows = recognition_documents(paths)['documents']
        self.assertEqual(len({r['source_ref'] for r in rows}),3)
        self.assertEqual(sorted(r['pages'] for r in rows),[1,2,2])
        self.assertEqual(len({r['source_sha256'] for r in rows}),2)
        self.assertEqual(sorted(len(r['versions']) for r in rows),[1,1,2])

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
            self.assertEqual([Path(p) for p in recognize.call_args.kwargs['input_pdfs']], [new])
            self.assertEqual({Path(p): pages for p, pages in recognize.call_args.kwargs['page_selections'].items()},
                             {new: [1]})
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

    def test_shared_alias_requires_version_and_keeps_both_identities(self):
        old = register(self.root, self.path)
        second = self.path.with_name('new.pdf')
        second.write_bytes(b'new source')
        new = register(self.root, second)
        alias = 'data/rawPDF/shared.pdf'
        add_alias(self.root, old, alias)
        add_alias(self.root, new, alias)
        self.assertEqual(resolve(self.root, alias, sha256=old['source_sha256']), self.path)
        self.assertEqual(resolve(self.root, alias, sha256=new['source_sha256']), second)
        with self.assertRaises(ValueError):
            resolve(self.root, alias)
        self.path.unlink()
        with self.assertRaises(ValueError):
            resolve(self.root, alias)
        with self.assertRaises(OSError):
            resolve(self.root, alias, sha256=old['source_sha256'])
        with self.assertRaises(ValueError):
            resolve(self.root, alias, sha256='0' * 64)
        self.assertEqual(resolve(self.root, new), second)

    def test_versioned_alias_does_not_expand_to_other_versions_of_same_identity(self):
        old = register(self.root, self.path)
        alias = 'data/rawPDF/historical.pdf'
        add_alias(self.root, old, alias)
        self.path.write_bytes(b'new source')
        new = register(self.root, self.path)
        with self.assertRaises(ValueError):
            resolve(self.root, alias, sha256=new['source_sha256'], must_exist=False)
        self.assertEqual(resolve(self.root, alias), self.path)

    def test_registered_alias_wrong_version_cannot_fall_back_to_physical_file(self):
        registered = register(self.root, self.path)
        self.path.write_bytes(b'unregistered replacement')
        from slopekg.library.source_catalog import digest_file
        with self.assertRaises(ValueError):
            resolve(self.root, self.path, sha256=digest_file(self.path))
        with self.assertRaises(OSError):
            resolve(self.root, registered)
