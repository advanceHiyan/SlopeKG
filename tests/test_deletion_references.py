"""Exact reference matching and file ownership checks for deletion."""
import os
import stat
import unittest

from slopekg.library import deletion as d
from slopekg.library.reference_index import ReferenceIndex, reference_tokens
from slopekg.DSHscan import cache
from tests import test_deletion


class ReferenceDeletionTests(unittest.TestCase):
    setUp = test_deletion.DeletionTests.setUp

    def test_reference_tokens_preserve_exact_legacy_path_and_key_matching(self):
        value = {'dictionary-id': [{'url': '/a?ref=encoded%2Did#frag'}, r'C:\runs\task-id\source-id.pdf',
                                   'prefix-id-suffix', 'ordinary.pdf', {'words': 'id in prose'}]}
        found = reference_tokens(value)
        self.assertTrue({'dictionary-id', 'encoded-id', 'task-id', 'source-id', 'ordinary.pdf'} <= found)
        self.assertTrue({'id', 'prefix', 'ordinary'}.isdisjoint(found))
        graph = ReferenceIndex().graph([
            {'record_id': 'a', 'payload': '{"ref":"b"}'},
            {'record_id': 'b', 'payload': '{"ref":"a"}'},
        ])
        self.assertEqual(graph.reachable({'a'}), {'a', 'b'})

    @unittest.skipUnless(os.name == 'nt', 'Windows readonly semantics')
    def test_readonly_cleanup_in_deletion_and_sdk_cache(self):
        folder = self.paths.output_dir / 'owned'
        folder.mkdir(parents=True)
        first, second = folder / 'task-attachment', folder / 'cache-attachment'
        for file in (first, second):
            file.write_bytes(b'temporary')
            file.chmod(stat.S_IREAD)
        d._remove(self.paths, first)
        receipt = {'removed_links': 0, 'removed_bytes': 0}
        cache._remove(second, receipt)
        self.assertFalse(first.exists() or second.exists())
        self.assertEqual(receipt['removed_bytes'], 9)

    @unittest.skipUnless(os.name == 'nt', 'Windows readonly semantics')
    def test_shared_hardlink_attributes_are_never_changed(self):
        original = self.paths.raw_dir / 'protected.bin'
        original.write_bytes(b'original')
        folder = self.paths.output_dir / 'owned'
        folder.mkdir(parents=True)
        link = folder / 'linked'
        os.link(original, link)
        original.chmod(stat.S_IREAD)
        try:
            with self.assertRaises(PermissionError):
                d._remove(self.paths, link)
            self.assertTrue(original.stat().st_file_attributes & stat.FILE_ATTRIBUTE_READONLY)
            self.assertEqual(original.read_bytes(), b'original')
        finally:
            original.chmod(stat.S_IREAD | stat.S_IWRITE)


if __name__ == '__main__':
    unittest.main()
