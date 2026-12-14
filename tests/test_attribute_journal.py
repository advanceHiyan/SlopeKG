"""Atomic edits and deletion checks on disposable, synthetic archives only."""
from copy import deepcopy
import json
import unittest

from slopekg.DSHscan.gateway import dump
from slopekg.library import attribute_journal as journal, deletion, slope_attributes as attrs, slope_library as lib
from slopekg.library.slope_library_http import field_notes
from slopekg.standard_assessment.store import HybridAssessmentStore
from tests import test_slope_attributes as fixture
from tests.test_attribute_contract import dictionary
class AttributeJournalTests(unittest.TestCase):
    setUp = fixture.SlopeAttributeTests.setUp
    create = fixture.SlopeAttributeTests.create
    field = fixture.SlopeAttributeTests.field
    def test_value_has_one_current_row_and_only_actual_changes_are_logged(self):
        sid=self.create()
        initial=attrs.save_adopted(self.paths,self.field(sid))['record']
        for n in range(1,4):
            updated=attrs.save_adopted(self.paths,self.field(sid,record_id=initial['record_id'],
                record_revision=n,raw_value=str(n+10),source={'kind':'manual','basis':'复查表格 '+str(n)}))
        self.assertEqual(updated['record']['revision'],4)
        self.assertEqual(len(updated['record']['changes']),3)
        self.assertEqual(updated['record']['changes'][0]['changes']['raw_value'],{'before':'12','after':'13'})
        with lib.database(self.paths) as db:
            row,=db.execute('SELECT revision,raw_value,field_code,value_number FROM attribute_records').fetchall()
            self.assertEqual((row[0],row[2]),(4,'height'))
            self.assertEqual((json.loads(row[1]),row[3]),('13',13))
            self.assertNotIn('payload', [r[1] for r in db.execute('PRAGMA table_info(attribute_records)')])
            self.assertFalse(db.execute("SELECT name FROM sqlite_master WHERE name='attribute_reviews'").fetchone())
            self.assertEqual(db.execute('SELECT count(*) FROM attribute_changes').fetchone()[0],3)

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
        dump(self.paths.attribute_dictionary_file, dictionary())
        lib.ingest(self.paths, fixture.SlopeAttributeTests.run_data(self))
        self.slope = fixture.SlopeAttributeTests.confirm_first(self)['id']
        view = attrs.view(self.paths, self.slope)
        source = {**view['sources'][0], 'kind':'document_excerpt','quote':'height 10 m','physical_page':1}
        row = attrs.save_adopted(self.paths, self.field(self.slope, source=source, raw_value=10))['record']
        rid = row['record_id']
        revised = attrs.save_adopted(self.paths, self.field(self.slope, raw_value=10, record_revision=1,
                                     record_id=rid, reason='改用现场实测'))['record']
        event, = revised['changes']
        self.assertNotIn('raw_value', event['changes'])
        self.assertEqual(event['changes']['source']['before']['snapshot_id'], source['snapshot_id'])
        self.assertEqual(event['changes']['source']['after']['kind'], 'field_observation')
        with lib.database(self.paths) as db:
            self.assertNotIn(source['snapshot_id'], str(tuple(db.execute('SELECT * FROM attribute_records').fetchone())))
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
            for table in ('attribute_changes', 'attribute_records'):
                self.assertEqual(db.execute('SELECT count(*) FROM ' + table).fetchone()[0], 0)

    def test_frozen_assessment_protects_even_an_older_attribute_revision(self):
        sid = self.create()
        old = attrs.save_adopted(self.paths, self.field(sid))['record']
        evidence = attrs.adopted_evidence(self.paths, sid)
        attrs.save_adopted(self.paths, self.field(sid, raw_value='11 米', record_id=old['record_id'],
                                                record_revision=1))
        store = HybridAssessmentStore(self.paths.output_dir / 'assessment-workspace/assessment.sqlite')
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
        adopted = attrs.handle_report(self.paths, {'slope_id': sid, 'version': pending['version'], 'confirmed': True,
            'decision': 'adopt', 'actor': '核对人', 'reason': '现场复核',
            'record_id': record['record_id'], 'record_revision': 1})
        self.assertNotEqual(adopted['record']['record_id'], record['record_id'])
        self.assertEqual(adopted['report_record']['review']['target_record_id'],adopted['record']['record_id'])
        self.assertEqual(len(adopted['adopted_records']),1)
        original = deepcopy(field_notes(self.paths, sid)['records'])
        for revision in (1, 2):
            attrs.save_adopted(self.paths, self.field(sid, field_code='remarks', unit='',
                record_id=adopted['record']['record_id'], record_revision=revision,
                raw_value=f'补充说明 {revision}', source=record['source']))
        self.assertEqual(field_notes(self.paths, sid)['records'], original)
        self.assertEqual(original[0]['description'], '坡脚见渗水')
        self.assertEqual(original[0]['status'], 'adopted')
