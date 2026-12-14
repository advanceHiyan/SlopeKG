"""Migration, atomic edits and deletion checks on disposable, synthetic archives only."""
from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import patch

from slopekg.DSHscan.gateway import dump
from slopekg.library import attribute_journal as journal, deletion, slope_attributes as attrs, slope_library as lib
from slopekg.library.slope_library_http import field_notes
from slopekg.standard_assessment.store import AssessmentStore
from tests import test_attribute_batch as batch
from tests import test_slope_attributes as fixture
from tests.test_attribute_contract import dictionary


def _legacy_schema(db):
    # Exact pre-migration columns, including the composite review foreign key.
    db.executescript('''
        CREATE TABLE IF NOT EXISTS attribute_versions(
            record_id TEXT NOT NULL,revision INTEGER NOT NULL,slope_id TEXT NOT NULL REFERENCES slopes(id),
            created_at TEXT NOT NULL,payload TEXT NOT NULL,PRIMARY KEY(record_id,revision));
        CREATE TABLE IF NOT EXISTS attribute_reviews(
            id INTEGER PRIMARY KEY,record_id TEXT NOT NULL,record_revision INTEGER NOT NULL,
            review_revision INTEGER NOT NULL,created_at TEXT NOT NULL,payload TEXT NOT NULL,
            FOREIGN KEY(record_id,record_revision) REFERENCES attribute_versions(record_id,revision),
            UNIQUE(record_id,record_revision,review_revision));
        CREATE INDEX IF NOT EXISTS attribute_versions_slope ON attribute_versions(slope_id);
    ''')


class AttributeJournalTests(unittest.TestCase):
    setUp = fixture.SlopeAttributeTests.setUp
    create = fixture.SlopeAttributeTests.create
    field = fixture.SlopeAttributeTests.field
    run_data = fixture.SlopeAttributeTests.run_data
    confirm_first = fixture.SlopeAttributeTests.confirm_first
    prepare = batch.BatchTests.prepare
    body = batch.BatchTests.body
    edit = staticmethod(batch.BatchTests.edit)

    def _legacy(self, decisions=('adopt', 'adopt', None)):
        self.assertTrue(self.paths.output_dir.resolve().is_relative_to(Path(self.temp.name).resolve()))
        with patch.object(attrs, 'schema', _legacy_schema):
            self.slope = self.create()
            detail = lib.detail(self.paths, slope_id=self.slope)
            previous = {}
            with lib.database(self.paths) as db:
                for revision, decision in enumerate(decisions, 1):
                    body = {'field_code': 'height', 'unit': 'm', 'raw_value': 9 + revision,
                            'actor': '记录人', 'reason': f'第 {revision} 次核对',
                            'source': {'kind': 'field_observation', 'observer': '测量人',
                                       'observed_at': '2026-11-20', 'original_description': '坡脚实测'},
                            'fact_scope': {'subject': {'part_raw': '坡脚'}}}
                    if previous:
                        body.update(record_id=self.rid, record_revision=revision - 1)
                    row = attrs._build_record(self.paths, body, detail, attrs.attribute_contract.contract(self.paths),
                                              {}, previous)
                    row['previous_revision'] = revision - 1 or None
                    self.rid = row['record_id']
                    previous[self.rid] = row
                    db.execute('INSERT INTO attribute_versions VALUES(?,?,?,?,?)',
                               (self.rid, revision, self.slope, row['created_at'], lib.encoded(row)))
                    if decision:
                        event = {'record_id': self.rid, 'record_revision': revision, 'review_revision': 1,
                                 'decision': decision, 'actor': '审核人', 'reason': '核对测量记录', 'at': lib.now()}
                        db.execute('INSERT INTO attribute_reviews VALUES(NULL,?,?,?,?,?)',
                                   (self.rid, revision, 1, event['at'], lib.encoded(event)))
        self.file = lib.folder(self.paths) / 'library.sqlite3'

    def _old_rows(self):
        # Open directly: using the library context manager here would retry migration.
        with closing(sqlite3.connect(self.file.as_uri() + '?mode=ro', uri=True)) as db:
            names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertFalse(names & {'attribute_records', 'attribute_changes', 'old_attribute_reviews'})
            return (db.execute('SELECT * FROM attribute_versions ORDER BY revision').fetchall(),
                    db.execute('SELECT * FROM attribute_reviews ORDER BY id').fetchall())

    def test_mid_migration_failure_restores_old_tables_rows_reviews_and_allows_retry(self):
        self._legacy()
        before = self._old_rows()
        original = journal.insert

        def interrupt(db, record, *args, **kwargs):
            original(db, record, *args, **kwargs)
            if record['revision'] == 2:
                raise RuntimeError('injected failure after writing a change')

        with patch.object(journal, 'insert', side_effect=interrupt), self.assertRaisesRegex(RuntimeError, 'injected'):
            attrs.view(self.paths, self.slope)
        self.assertEqual(self._old_rows(), before)
        migrated = attrs.view(self.paths, self.slope)
        self.assertEqual(migrated['summary']['pending'], 1)
        self.assertEqual(migrated['records'], attrs.view(self.paths, self.slope)['records'])
        with lib.database(self.paths) as db:
            self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='attribute_versions'").fetchone())
            self.assertEqual(db.execute('SELECT count(*) FROM attribute_changes').fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT count(*) FROM attribute_reviews').fetchone()[0], 2)

    def test_wrong_review_payload_cannot_promote_the_wrong_revision(self):
        self._legacy()
        with closing(sqlite3.connect(self.file)) as db, db:
            payload = json.loads(db.execute('SELECT payload FROM attribute_reviews WHERE record_revision=2').fetchone()[0])
            payload['record_revision'] = 1
            db.execute('UPDATE attribute_reviews SET payload=? WHERE record_revision=2', (lib.encoded(payload),))
        before = self._old_rows()
        with self.assertRaises(ValueError):
            attrs.view(self.paths, self.slope)
        self.assertEqual(self._old_rows(), before)

    def test_pending_revision_does_not_replace_the_last_checked_observation(self):
        self._legacy()
        with self.assertRaisesRegex(ValueError, '迁移'):
            deletion.preview(self.paths, deletion.ref('attribute', self.rid))
        data = attrs.view(self.paths, self.slope)
        latest, = data['records']
        self.assertEqual((latest['raw_value'], latest['status']), (12, 'pending'))
        self.assertEqual((latest['effective_revision'], latest['effective_record']['raw_value']), (2, 11))
        self.assertNotIn('history', latest)
        self.assertNotIn('previous_revision', latest)
        self.assertEqual([e['value'] for e in attrs.adopted_evidence(self.paths, self.slope)], [11])
        with lib.database(self.paths) as db:
            slots = dict(db.execute('SELECT slot,revision FROM attribute_records'))
            self.assertEqual(slots, {'current': 2, 'proposal': 3})
        edited = fixture.seed_legacy_review(self.paths, latest, 'adopt')['record']
        self.assertEqual(edited['raw_value'], 12)
        self.assertNotIn('effective_record', edited)
        with lib.database(self.paths) as db:
            self.assertEqual(dict(db.execute('SELECT slot,revision FROM attribute_records')), {'current': 3})

    def test_withdrawn_adoption_cannot_survive_as_a_hidden_full_copy_after_a_new_proposal(self):
        self._legacy(('adopt','adopt',None))
        with closing(sqlite3.connect(self.file)) as db, db:
            event = dict(record_id=self.rid, record_revision=2, review_revision=2, decision='reject',
                         actor='核对人', reason='撤回采用', at=lib.now())
            db.execute('INSERT INTO attribute_reviews VALUES(NULL,?,?,?,?,?)',
                       (self.rid,2,2,event['at'],lib.encoded(event)))
        data = attrs.view(self.paths, self.slope)
        self.assertEqual(data['adopted_records'], [])
        with lib.database(self.paths) as db:
            self.assertEqual(dict(db.execute('SELECT slot,revision FROM attribute_records')), {'proposal': 3})
            self.assertEqual(db.execute('SELECT count(*) FROM attribute_changes').fetchone()[0], 2)

    def _confirm_existing_value(self, sid, row):
        body = self.field(sid, raw_value=row['raw_value'], unit=row['unit'], item_key=row['item_key'],
                          source=row['source'], fact_scope=row['fact_scope'], record_id=row['record_id'],
                          record_revision=row['revision'], actor='复核人', reason='逐项核对原记录无误')
        updated = attrs.save_adopted(self.paths, body)['record']
        self.assertEqual(updated['status'], 'adopted')
        self.assertEqual(updated['record_id'], row['record_id'])
        self.assertEqual(updated['revision'], row['revision'])
        self.assertEqual(updated['review_revision'], row['review_revision'] + 1)
        self.assertEqual(updated['changes'], row['changes'])
        self.assertEqual(updated['source'], row['source'])
        self.assertEqual(updated['recorded_by'], row['recorded_by'])
        self.assertEqual(updated['reviews'][-1]['actor'], '复核人')
        self.assertEqual(updated['reviews'][-1]['reason'], '逐项核对原记录无误')
        self.assertEqual(updated['effective_revision'], row['revision'])
        self.assertEqual([e['value'] for e in attrs.adopted_evidence(self.paths, sid)], [row['raw_value']])
        with self.assertRaises(attrs.AttributeConflict):
            attrs.save_adopted(self.paths, body)
        return updated

    def test_confirm_pending_value_without_rewriting_it_or_claiming_a_change(self):
        self._legacy(('adopt', None))
        pending, = attrs.view(self.paths, self.slope)['records']
        self.assertEqual(pending['effective_revision'], 1)
        self._confirm_existing_value(self.slope, pending)
        with lib.database(self.paths) as db:
            self.assertEqual(dict(db.execute('SELECT slot,revision FROM attribute_records')), {'current': 2})
            self.assertEqual(db.execute('SELECT count(*) FROM attribute_changes').fetchone()[0], 1)

    def test_reconsider_rejected_proposal_of_same_value_without_a_new_revision(self):
        self._legacy(('adopt', 'reject'))
        rejected, = attrs.view(self.paths, self.slope)['records']
        self.assertEqual(rejected['status'], 'rejected')
        self.assertEqual(rejected['effective_revision'], 1)
        rechecked = self._confirm_existing_value(self.slope, rejected)
        self.assertEqual([r['decision'] for r in rechecked['reviews']], ['reject', 'adopt'])

    def test_same_value_reapproval_never_revalidates_prior_frozen_evidence(self):
        sid = self.create()
        accepted = attrs.save_adopted(self.paths, self.field(sid))['record']
        evidence, = attrs.adopted_evidence(self.paths, sid)
        rejected = fixture.seed_legacy_review(self.paths, accepted, 'reject')['record']
        self.assertEqual(attrs.adopted_evidence(self.paths, sid), [])
        rechecked = self._confirm_existing_value(sid, rejected)
        self.assertEqual([r['decision'] for r in rechecked['reviews']], ['adopt', 'reject', 'adopt'])
        self.assertTrue(attrs.validate_frozen(self.paths, evidence))
        self.assertEqual(rechecked['changes'], [])

    def test_bulk_edits_share_an_operation_and_store_only_changed_values(self):
        initial = attrs.batch_adopt(self.paths, self.body(self.prepare()))
        second = attrs.batch_adopt(self.paths, self.body(initial, [self.edit(r, 11) for r in initial['records']]))
        final = attrs.batch_adopt(self.paths, self.body(second, [self.edit(r, 12) for r in second['records']]))
        first_ids, next_ids = set(), set()
        for row in final['records']:
            newer, older = row['changes']
            first_ids.add(older['operation_id'])
            next_ids.add(newer['operation_id'])
            self.assertEqual(older['changes'], {'raw_value': {'before': 10, 'after': 11}})
            self.assertEqual(newer['changes'], {'raw_value': {'before': 11, 'after': 12}})
            self.assertEqual(newer['actor'], '复核人')
            for event in row['changes']:
                for key in ('candidate_reference', 'normalized_value', 'fact_scope', 'source',
                            'effective_record', 'history', 'reviews', 'payload'):
                    self.assertNotIn(f'"{key}"', lib.encoded(event))
        self.assertEqual((len(first_ids), len(next_ids)), (1, 1))
        self.assertTrue(first_ids.isdisjoint(next_ids))
        with lib.database(self.paths) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM attribute_records').fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT count(*) FROM attribute_changes').fetchone()[0], 4)
        self.assertEqual(attrs.view(self.paths, self.slope)['records'], final['records'])

    def test_second_item_failure_leaves_neither_new_values_nor_change_records(self):
        initial = attrs.batch_adopt(self.paths, self.body(self.prepare()))
        body = self.body(initial, [self.edit(r, 11) for r in initial['records']])
        review = attrs._insert_review
        calls = []

        def interrupt(db, row, *args, **kwargs):
            review(db, row, *args, **kwargs)
            calls.append(row['record_id'])
            if len(calls) == 2:
                raise RuntimeError('interrupted batch')

        with patch.object(attrs, '_insert_review', side_effect=interrupt), self.assertRaisesRegex(RuntimeError, 'batch'):
            attrs.batch_adopt(self.paths, body)
        restored = attrs.view(self.paths, self.slope)
        self.assertEqual(restored['version'], initial['version'])
        self.assertEqual(restored['records'], initial['records'])
        with lib.database(self.paths) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM attribute_changes').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT count(*) FROM attribute_reviews').fetchone()[0], 2)

    def test_noop_does_not_write_a_new_record_even_with_another_operator(self):
        sid = self.create()
        before = attrs.save_adopted(self.paths, self.field(sid))
        body = self.field(sid, record_id=before['record']['record_id'], record_revision=1,
                          actor='另一位核对人', reason='仅重新打开')
        with self.assertRaisesRegex(ValueError, '未修改'):
            attrs.save_adopted(self.paths, body)
        after = attrs.view(self.paths, sid)
        self.assertEqual(after['version'], before['version'])
        self.assertEqual(after['records'][0]['changes'], [])

    def test_only_journal_references_old_source_until_attribute_is_explicitly_deleted(self):
        view = self.prepare()
        source = view['candidates'][0]['source']
        row = attrs.save_adopted(self.paths, self.field(self.slope, source=source, raw_value=10))['record']
        rid = row['record_id']
        revised = attrs.save_adopted(self.paths, self.field(self.slope, raw_value=10, record_revision=1,
                                     record_id=rid, reason='改用现场实测'))['record']
        event, = revised['changes']
        self.assertNotIn('raw_value', event['changes'])
        self.assertEqual(event['changes']['source']['before']['snapshot_id'], source['snapshot_id'])
        self.assertEqual(event['changes']['source']['after']['kind'], 'field_observation')
        with lib.database(self.paths) as db:
            self.assertNotIn(source['snapshot_id'], db.execute('SELECT payload FROM attribute_records').fetchone()[0])
        original = deletion.ref('source', source['snapshot_id'])
        target = deletion.ref('attribute', rid)
        blocked = deletion.preview(self.paths, original)
        self.assertFalse(blocked['allowed'])
        self.assertIn(target, [r.get('target') for r in blocked['blockers']])
        plan = deletion.preview(self.paths, target)
        self.assertTrue(plan['allowed'])
        self.assertIn('1 条修改记录', ''.join(plan['effects']))
        removed = deletion.execute(self.paths, {'target': target, 'revision': plan['revision']})
        self.assertEqual(removed['status'], 'complete')
        self.assertTrue(deletion.preview(self.paths, original)['allowed'])
        self.assertTrue(lib.source_file(self.paths, source['source_hash']).is_file())
        with lib.database(self.paths) as db:
            for table in ('attribute_changes', 'attribute_reviews', 'attribute_records'):
                self.assertEqual(db.execute('SELECT count(*) FROM ' + table).fetchone()[0], 0)

    def test_frozen_assessment_protects_even_an_older_attribute_revision(self):
        sid = self.create()
        old = attrs.save_adopted(self.paths, self.field(sid))['record']
        evidence = attrs.adopted_evidence(self.paths, sid)
        attrs.save_adopted(self.paths, self.field(sid, raw_value='11 米', record_id=old['record_id'],
                                                record_revision=1))
        store = AssessmentStore(self.paths.output_dir / 'assessment-workspace/assessment.sqlite')
        with store.transaction() as db:
            store.put('hybrid_case', {'case_id': 'frozen', 'slope_id': sid, 'packet': {'evidence': evidence}}, db)
        for target in (deletion.ref('attribute', old['record_id']), deletion.ref('slope', sid)):
            plan = deletion.preview(self.paths, target)
            self.assertFalse(plan['allowed'])
            self.assertIn('frozen', [b.get('target', {}).get('id') for b in plan['blockers']])

    def test_edited_field_report_keeps_one_original_observation_for_the_submitter(self):
        sid = self.create()
        catalog = dictionary()
        catalog['sections'][0]['fields'].append({'code': 'remarks'})
        dump(self.paths.attribute_dictionary_file, catalog)
        pending = attrs.submit_report(self.paths, sid, {'version': attrs.view(self.paths, sid)['version'],
            'observer': '观察人', 'observed_at': '2026-11-20', 'part': '坡脚', 'description': '坡脚见渗水'})
        record = pending['record']
        attrs.handle_report(self.paths, {'slope_id': sid, 'version': pending['version'], 'confirmed': True,
            'decision': 'adopt', 'actor': '核对人', 'reason': '现场复核',
            'record_id': record['record_id'], 'record_revision': 1})
        original = deepcopy(field_notes(self.paths, sid)['records'])
        for revision in (1, 2):
            attrs.save_adopted(self.paths, self.field(sid, field_code='remarks', unit='',
                item_key=record['record_id'], record_id=record['record_id'], record_revision=revision,
                raw_value=f'补充说明 {revision}', source=record['source']))
        self.assertEqual(field_notes(self.paths, sid)['records'], original)
        self.assertEqual(original[0]['description'], '坡脚见渗水')
        self.assertEqual(original[0]['status'], 'adopted')
