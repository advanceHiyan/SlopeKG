"""Shared, cyclic and encoded evidence references; realistic lookup scale."""
import json
import os
from pathlib import Path
import sqlite3
import stat
import time
import unittest
from contextlib import closing

from slopekg.library import deletion as d
from slopekg.library.reference_index import ReferenceIndex, reference_tokens
from slopekg.DSHscan import cache
from tests import test_deletion


class ReferenceDeletionTests(unittest.TestCase):
    setUp = test_deletion.DeletionTests.setUp

    def database(self, rows):
        file = self.paths.output_dir / d.DBS[3]
        file.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(file)) as db, db:
            for table in ('assessment_case', 'assessment_result', 'source_record', 'fact_assertion', 'evidence_context'):
                db.execute('CREATE TABLE ' + table + '(record_id TEXT PRIMARY KEY, payload TEXT)')
            for table, rid, value in rows:
                db.execute('INSERT INTO ' + table + ' VALUES (?, ?)', (rid, json.dumps(value)))
        return file

    def target(self, rid='remove'):
        return d.ref('assessment', rid, d.DBS[3] + '|assessment_case')

    def test_hybrid_preview_distinguishes_results_questions_reviews_from_archive(self):
        file = self.paths.output_dir / d.DBS[1]
        file.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(file)) as db, db:
            for table in ('hybrid_case', 'hybrid_result', 'hybrid_review'):
                db.execute('CREATE TABLE ' + table + '(record_id TEXT PRIMARY KEY, payload TEXT)')
            for table, rid, value in [
                ('hybrid_case', 'case-a', {'case_id':'case-a','reason':'核对现场变化'}),
                ('hybrid_case', 'case-b', {'case_id':'case-b'}),
                ('hybrid_result','result-a', {'case_id':'case-a'}),
                ('hybrid_result','question-a', {'case_id':'case-a','question':'依据是什么'}),
                ('hybrid_review','review-a', {'result_id':'result-a'}),
                ('hybrid_result','result-b', {'case_id':'case-b'}),
            ]:
                db.execute('INSERT INTO ' + table + ' VALUES (?,?)', (rid, json.dumps(value)))
        preview = d.preview(self.paths, d.ref('assessment','case-a',d.DBS[1] + '|hybrid_case'))
        report = ''.join(preview['effects'])
        self.assertIn('核对现场变化', report)
        self.assertIn('1 条结果、1 条追问和 1 条复核记录', report)
        self.assertIn('原始文件均保留', report)
        self.assertEqual(len(preview['rows']), 4)

    def test_shared_chain_cycle_and_encoded_references_survive(self):
        file = self.database([
            ('assessment_case', 'remove', {'facts': ['owned', 'shared']}),
            ('assessment_case', 'keep', {'url': '/evidence?id=sh%61red'}),
            ('assessment_result', 'result', {'case_id': 'remove'}),
            ('fact_assertion', 'owned', {'source': 'private'}),
            ('source_record', 'private', {'back': 'owned'}),
            ('fact_assertion', 'shared', {'source': 'common'}),
            ('source_record', 'common', {'file': 'shared.pdf'}),
            ('source_record', 'unrelated', {'text': 'no owner'}),
        ])
        plan = d.preview(self.paths, self.target())
        removed = {r['where']['record_id'] for r in plan['rows']}
        self.assertEqual(removed, {'remove', 'result', 'owned', 'private'})
        self.assertEqual(d.execute(self.paths, {'target': self.target(), 'revision': plan['revision']})['status'], 'complete')
        with closing(sqlite3.connect(file)) as db:
            self.assertEqual({r[0] for r in db.execute('SELECT record_id FROM source_record')}, {'common', 'unrelated'})

    def test_new_reference_after_preview_invalidates_confirmation(self):
        file = self.database([
            ('assessment_case', 'remove', {'facts': ['owned']}),
            ('fact_assertion', 'owned', {'source': 'private'}),
            ('source_record', 'private', {'text': 'original'}),
        ])
        before = d.preview(self.paths, self.target())
        with closing(sqlite3.connect(file)) as db, db:
            db.execute('INSERT INTO assessment_case VALUES (?,?)', ('keep', json.dumps({'facts': ['owned']})))
        with self.assertRaisesRegex(ValueError, '关联已变化'):
            d.execute(self.paths, {'target': self.target(), 'revision': before['revision']})
        after = d.preview(self.paths, self.target())
        self.assertEqual({r['where']['record_id'] for r in after['rows']}, {'remove'})

    def test_transitive_incoming_reference_blocks_deleting_another_case(self):
        self.database([
            ('assessment_case', 'remove', {}),
            ('source_record', 'source', {'case_id': 'remove'}),
            ('evidence_context', 'context', {'source': 'source'}),
            ('fact_assertion', 'fact', {'context': 'context'}),
            ('assessment_case', 'keep', {'facts': ['fact']}),
        ])
        plan = d.preview(self.paths, self.target())
        self.assertFalse(plan['allowed'])
        self.assertIn(self.target('keep'), [b['target'] for b in plan['blockers']])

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

    def test_large_shared_evidence_preview_has_bounded_latency(self):
        rows = []
        for i in range(800):
            rows.extend([
                ('source_record', f'source-{i}', {'file': f'/original/{i}.pdf', 'text': '原文说明' * 120}),
                ('fact_assertion', f'fact-{i}', {'source': f'source-{i}', 'value': i}),
            ])
        for i in range(24):
            rows.append(('assessment_case', f'case-{i}', {'facts': [f'fact-{j}' for j in range(i, 800, 24)], 'notes': ['保留完整原文' * 200] * 12}))
        self.database(rows)
        start = time.perf_counter()
        plan = d.preview(self.paths, self.target('case-0'))
        self.assertLess(time.perf_counter() - start, 5, 'Deletion preview regressed to repeated payload/evidence scans')
        self.assertTrue(plan['allowed'])
        self.assertEqual(len(plan['rows']), 1 + 2 * len(range(0, 800, 24)))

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
