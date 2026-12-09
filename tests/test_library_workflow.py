"""Recognition, saved drafts, assignment and adoption must remain distinct."""
import json
import sqlite3
from contextlib import closing
from pathlib import Path
import unittest
from slopekg.library import slope_library as lib, slope_attributes as attrs, deletion
from slopekg.core.storage import write_json
from tests import test_deletion
from tests.test_attribute_contract import dictionary


class LibraryWorkflowTests(unittest.TestCase):
    setUp = test_deletion.DeletionTests.setUp
    run_data = test_deletion.DeletionTests.run_data
    remove = test_deletion.DeletionTests.remove

    def test_partial_draft_assignment_then_adoption_is_the_only_confirmed_attribute(self):
        write_json(self.paths.attribute_dictionary_file, dictionary())
        run=self.run_data();run['processing_status']='partial';run['errors']=['第二页读取失败']
        receipt=lib.ingest(self.paths,run,explicit=True);sid=receipt['snapshots'][0]['id']
        state=lib.catalog(self.paths)['snapshots'][0]
        self.assertEqual((state['stage'],state['recognition_status'],state['adopted_fields']),('draft','partial',0))
        detail=lib.detail(self.paths,snapshot_id=sid)
        binding=detail['sources'][0]
        slope=lib.bind(self.paths,{'binding_id':binding['id'],'revision':binding['revision'],
            'name':'Workflow test','actor':'reviewer','reason':'checked original','confirmed':True})['slope']['id']
        self.assertEqual(lib.receipt_for_run(self.paths,run['run_id'])['snapshots'][0]['stage'],'linked')
        view=attrs.view(self.paths,slope)
        self.assertFalse(view['adopted_records'])
        saved=attrs.append_record(self.paths,{'slope_id':slope,'version':view['version'],
            'candidate_id':view['candidates'][0]['candidate_id'],'field_code':'height',
            'actor':'reviewer','reason':'原页核对','fact_scope':{'subject':{'part_raw':'整坡'}}})
        self.assertEqual(lib.catalog(self.paths)['snapshots'][0]['adopted_fields'],0)
        row=saved['record']
        adopted=attrs.review_record(self.paths,{'slope_id':slope,'version':saved['version'],
            'record_id':row['record_id'],'record_revision':row['revision'],'review_revision':0,
            'decision':'adopt','actor':'reviewer','reason':'checked value and source','confirmed':True})
        self.assertEqual(adopted['record']['status'],'adopted')
        state=lib.catalog(self.paths)['snapshots'][0]
        self.assertEqual((state['stage'],state['adopted_fields']),('adopted',1))
        self.assertEqual(state['slope_groups'][0]['adopted_fields'],1)
        self.assertEqual(state['recognition_status'],'partial')
        task=deletion.ref('task',run['run_id'],'agent')
        self.assertFalse(deletion.preview(self.paths,task)['allowed'])
        self.assertFalse(deletion.preview(self.paths,deletion.ref('source',sid))['allowed'])
        self.remove(deletion.ref('attribute',row['record_id']))
        self.remove(deletion.ref('source',sid));self.remove(deletion.ref('slope',slope));self.remove(task)
        self.assertFalse(lib.catalog(self.paths)['snapshots'])

    def test_multiple_draft_versions_delete_together_without_shared_binding_or_pdf_orphan(self):
        run=self.run_data();a=lib.ingest(self.paths,run,explicit=True)['snapshots'][0]['id']
        run['documents'][0]['facts'][0]['value']=11
        b=lib.ingest(self.paths,run,explicit=True)['snapshots'][0]['id']
        self.assertNotEqual(a,b)
        plan=deletion.preview(self.paths,deletion.ref('task',run['run_id'],'agent'))
        self.assertEqual(set(plan['draft_snapshots']),{a,b})
        self.assertEqual(len(plan['effects']),2)
        self.remove(plan['target'])
        with lib.database(self.paths) as db:
            for table in ('snapshots','records','bindings','intakes','sources'):
                self.assertEqual(db.execute('SELECT count(*) FROM '+table).fetchone()[0],0,table)
            self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())
        self.assertFalse(Path(run['run_directory']).exists())
        self.assertFalse(list((self.paths.output_dir/'slope-library/sources').glob('*.pdf')))
        self.assertTrue(self.pdf.exists())

    def test_source_deletes_independently_and_preserves_its_origin_task(self):
        for route in ('agent','document','knowledge','visual'):
            with self.subTest(route=route):
                run=self.run_data('test-'+route,route=route);run['processing_status']='partial'
                sid=lib.ingest(self.paths,run,explicit=True)['snapshots'][0]['id']
                plan=deletion.public(deletion.preview(self.paths,deletion.ref('source',sid)))
                self.assertEqual(set(plan),{'target','label','blockers','revision','allowed','row_count','paths','effects','message'})
                self.assertTrue(plan['allowed'])
                self.remove(deletion.ref('source',sid))
                self.assertFalse(lib.catalog(self.paths)['snapshots'])
                task=deletion.ref('task',run['run_id'],route)
                self.assertTrue(any(item['target']==task for item in deletion.catalog(self.paths)['items']))
                self.remove(task)

    def test_assessment_using_a_draft_blocks_combined_deletion(self):
        run=self.run_data();sid=lib.ingest(self.paths,run)['snapshots'][0]['id']
        database=self.paths.output_dir/deletion.DBS[2];database.parent.mkdir(parents=True)
        with closing(sqlite3.connect(database)) as db,db:
            db.execute('CREATE TABLE assessment_case(record_id TEXT PRIMARY KEY,payload TEXT)')
            db.execute('INSERT INTO assessment_case VALUES(?,?)',('case-uses-draft',json.dumps({'snapshot_id':sid})))
        plan=deletion.preview(self.paths,deletion.ref('task',run['run_id'],'agent'))
        self.assertFalse(plan['allowed'])
        self.assertTrue(any(b.get('target',{}).get('id')=='case-uses-draft' for b in plan['blockers']))

    def test_snapshot_detail_does_not_show_a_different_run_version(self):
        run=self.run_data('first');a=lib.ingest(self.paths,run)['snapshots'][0]['id']
        run['run_id']='second';run['documents'][0]['facts'][0]['value']=99
        lib.ingest(self.paths,run)
        detail=lib.detail(self.paths,snapshot_id=a)
        self.assertEqual(detail['sources'][0]['versions'][0]['object']['facts'][0]['raw']['value'],10)
        self.assertEqual(len(detail['sources'][0]['versions']),1)

    def test_delete_slope_releases_its_sources_then_task_collects_everything(self):
        run=self.run_data();lib.ingest(self.paths,run,explicit=True)
        binding=lib.catalog(self.paths)['unassigned'][0]
        slope=lib.bind(self.paths,{'binding_id':binding['id'],'revision':binding['revision'],
            'name':'可清理的边坡','actor':'tester','reason':'checked','confirmed':True})['slope']['id']
        task=deletion.ref('task',run['run_id'],'agent')
        blocked=deletion.preview(self.paths,task)
        self.assertFalse(blocked['allowed'])
        self.assertTrue(blocked['blockers'])
        # Dependencies point toward the consumer; deleting it must not require
        # deleting its source task first.
        self.assertTrue(deletion.preview(self.paths,deletion.ref('slope',slope))['allowed'])
        self.remove(deletion.ref('slope',slope))
        catalog=lib.catalog(self.paths)
        self.assertFalse(catalog['slopes'])
        self.assertEqual(catalog['snapshots'][0]['stage'],'draft')
        self.assertFalse(catalog['snapshots'][0]['has_review_history'])
        self.assertTrue(deletion.preview(self.paths,task)['allowed'])
        self.remove(task)
        self.assertFalse(lib.catalog(self.paths)['snapshots'])
        with lib.database(self.paths) as db:self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())


if __name__=='__main__':unittest.main()


class SlopeGroupsTests(unittest.TestCase):
    setUp = test_deletion.DeletionTests.setUp
    run_data = test_deletion.DeletionTests.run_data

    def test_one_saved_source_tracks_each_slope_without_counting_rules_or_parts(self):
        run=self.run_data();doc=run['documents'][0];base=doc['facts'][0]
        doc['objects']=[{'id':'hazard','name':'K1+000-K1+100崩塌','type':'灾害点'},
            {'id':'one','name':'K1+000-K1+100边坡','type':'边坡','parent_object':'hazard'},
            {'id':'part','name':'危岩一','type':'危岩体','parent_object':'hazard'},
            {'id':'two','name':'K2+000-K2+100边坡','type':'边坡'},
            {'id':'rule','name':'崩塌稳定状态区间划分','type':'判别规则'}]
        doc['facts']=[dict(base,object='one')]
        sid=lib.ingest(self.paths,run)['snapshots'][0]['id']
        before=lib.detail(self.paths,snapshot_id=sid)
        self.assertEqual(before['document']['recognized_slopes'],2)
        first=before['document']['slope_groups'][0]
        self.assertEqual(len(first['member_ids']),3)
        binding=next(b for b in before['sources'] if b['id']==first['id'])
        lib.bind(self.paths,{'binding_id':binding['id'],'revision':binding['revision'],
            'name':'第一处','actor':'reviewer','reason':'test original','confirmed':True})
        after=lib.detail(self.paths,snapshot_id=sid)['document']
        self.assertEqual((after['recognized_slopes'],after['linked_slopes'],after['adopted_fields']),(2,1,0))
        self.assertIn('待建档 1 处',after['label'])
        receipt=lib.receipt_for_run(self.paths,run['run_id'])
        self.assertEqual(receipt['counts']['documents'],1)
        self.assertEqual(receipt['counts']['linked_slopes'],1)
