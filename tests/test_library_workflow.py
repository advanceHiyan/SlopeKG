"""Recognition, saved drafts, assignment and adoption must remain distinct."""
import json
import sqlite3
from contextlib import closing
from pathlib import Path
import unittest
from slopekg.library import slope_library as lib, slope_attributes as attrs, deletion, slope_identity
from slopekg.core.storage import write_json
from tests import test_deletion


class LibraryWorkflowTests(unittest.TestCase):
    setUp = test_deletion.DeletionTests.setUp
    run_data = test_deletion.DeletionTests.run_data
    remove = test_deletion.DeletionTests.remove

    def test_partial_draft_assignment_then_adoption_is_the_only_confirmed_attribute(self):
        run=self.run_data();run['processing_status']='partial';run['errors']=['第二页读取失败']
        run['documents'][0]['facts'][0].update(field_code='slope_height_m', unit='m')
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
        self.assertEqual(lib.catalog(self.paths)['snapshots'][0]['adopted_fields'],0)
        adopted=attrs.save_adopted(self.paths,{'slope_id':slope,'version':view['version'],'confirmed':True,
            'source':{**view['sources'][0], 'kind':'document_excerpt', 'physical_page':1, 'quote':'Height 10 m'},
            'raw_value':10,'unit':'m','field_code':'slope_height_m',
            'actor':'reviewer','reason':'原页核对','fact_scope':{'subject':{'part_raw':'整坡'}}})
        row=adopted['record']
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
        self.assertEqual(detail['sources'][0]['snapshot']['object']['facts'][0]['raw']['value'],10)
        self.assertEqual(detail['sources'][0]['snapshot']['id'], detail['sources'][0]['snapshot_id'])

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

    def test_design_worksites_reach_review_with_parts_but_no_automatic_binding(self):
        run = self.run_data()
        doc = run['documents'][0]
        doc['objects'] = [
            {'id':'route', 'type':'route_segment', 'name':'G101 K1+000-K9+000'},
            {'id':'o1', 'type':'hazard_slope', 'name':'K2+010-K2+090右侧危岩体', 'parent_object':'route'},
            {'id':'o2', 'type':' Hazard-Slope ', 'name':'K3+040-K3+110左侧工点', 'parent_object':'route'},
            {'id':'sub', 'type':'slope_part', 'name':'上部土质边坡', 'parent_object':'o1'},
            {'id':'mass', 'type':'rock_mass', 'name':'危岩体块石', 'parent_object':'o1'},
            {'id':'joint', 'type':'structural_plane', 'name':'节理面', 'parent_object':'o1'},
            {'id':'point', 'type':'survey_point', 'name':'边坡测量控制点', 'parent_object':'o1'},
            {'id':'site', 'type':'hazard_site', 'name':'独立灾害点'},
            {'id':'other', 'type':'slope_part', 'name':'独立边坡部位'}]
        saved = lib.ingest(self.paths, run, explicit=True)['snapshots'][0]
        detail = lib.detail(self.paths, snapshot_id=saved['id'])
        cases = detail['document']['slope_groups']
        self.assertEqual([c['label'] for c in cases], [doc['objects'][i]['name'] for i in (1,2)])
        self.assertEqual([len(c['member_ids']) for c in cases], [5,1])
        self.assertEqual((saved['recognized_slopes'], saved['linked_slopes']), (2,0))
        self.assertEqual(lib.receipt_for_run(self.paths, run['run_id'])['counts']['recognized_slopes'], 2)
        proposals = [slope_identity.preview(self.paths, binding_id=c['id']) for c in cases]
        self.assertEqual([p['source']['attributes']['start_station_m'] for p in proposals], [2010,3040])
        self.assertTrue(all(p['source']['attributes']['route_code']=='G101' and not p['auto_linked'] for p in proposals))
        route = next(r for r in detail['sources'] if r['label']=='G101 K1+000-K9+000')
        info = slope_identity.preview(self.paths, binding_id=route['id'])['source']
        self.assertFalse(info['conflicts'])
        self.assertEqual(info['attributes'], {'route_code':'G101','start_station_m':1000,'end_station_m':9000})
        self.assertFalse(lib.catalog(self.paths)['slopes'])

    def test_saved_design_can_match_survey_without_creating_duplicate(self):
        run = self.run_data()
        obj = run['documents'][0]['objects'][0]
        obj.update(type='slope', name='G101 K5+010-K5+090右侧边坡')
        saved = lib.ingest(self.paths, run)['snapshots'][0]
        case = lib.detail(self.paths, snapshot_id=saved['id'])['document']['slope_groups'][0]
        identity = slope_identity.preview(self.paths, binding_id=case['id'])['source']['attributes']
        existing = lib.bind(self.paths, {'binding_id':case['id'], 'revision':0, 'name':obj['name'],
            'identity':identity, 'actor':'tester', 'reason':'verified synthetic source', 'confirmed':True})['slope']
        self.assertEqual(lib.ingest(self.paths, run)['snapshots'][0], saved)
        reopened = lib.receipt_for_run(self.paths, run['run_id'])['snapshots'][0]
        self.assertEqual((reopened['recognized_slopes'], reopened['linked_slopes']), (1,1))
        design = self.run_data(rid='second-source')
        doc = design['documents'][0]
        import fitz
        pdf = self.paths.raw_dir / 'design.pdf'
        with fitz.open() as original:
            original.new_page().insert_text((30,30),'Design: Height 10 m')
            original.save(pdf)
        doc.update(path=str(pdf), source_sha256=lib.file_hash(pdf))
        doc['objects'][0].update(type='hazard_slope', name='G101 K5+010-K5+090右侧危岩体')
        saved = lib.ingest(self.paths, design)['snapshots'][0]
        self.assertEqual((saved['recognized_slopes'], saved['linked_slopes']), (1,0))
        row, = lib.detail(self.paths, snapshot_id=saved['id'])['document']['slope_groups']
        self.assertFalse(row['slope_id'])
        match = slope_identity.preview(self.paths, binding_id=row['id'])
        self.assertEqual(match['candidates'][0]['position_status'], '位置一致')
        self.assertEqual(match['candidates'][0]['slope_id'], existing['id'])
        self.assertFalse(match['auto_linked'])
        self.assertEqual(len(lib.catalog(self.paths)['slopes']), 1)

    def test_hazard_parent_is_not_an_extra_slope_when_specific_slopes_exist(self):
        run = self.run_data()
        doc = run['documents'][0]
        doc['objects'] = [
            {'id':'parent','name':'危岩体治理点','type':'hazard_slope'},
            {'id':'o1','name':'第一段','type':'slope','parent_object':'parent'},
            {'id':'o2','name':'第二段','type':'边坡','parent_object':'parent'}]
        saved = lib.ingest(self.paths, run)['snapshots'][0]
        cases = lib.detail(self.paths, snapshot_id=saved['id'])['document']['slope_groups']
        self.assertEqual({c['label'] for c in cases}, {'第一段','第二段'})
        self.assertEqual(len({c['group_id'] for c in cases}), 2)
        self.assertTrue(all(c['member_ids']==[c['id']] for c in cases))

    def test_first_save_of_non_slope_facts_reports_no_worksites(self):
        run = self.run_data()
        run['documents'][0]['objects'] = [{'id':'o1', 'type':'survey_point', 'name':'边坡控制点'}]
        saved = lib.ingest(self.paths, run, explicit=True)['snapshots'][0]
        self.assertEqual((saved['facts'], saved['recognized_slopes'], saved['linked_slopes']), (1,0,0))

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
        # The shared hazard and its rock are not explicit children of this slope.
        self.assertEqual(first['member_ids'], [first['id']])
        binding=next(b for b in before['sources'] if b['id']==first['id'])
        lib.bind(self.paths,{'binding_id':binding['id'],'revision':binding['revision'],
            'name':'第一处','actor':'reviewer','reason':'test original','confirmed':True})
        after=lib.detail(self.paths,snapshot_id=sid)['document']
        self.assertEqual((after['recognized_slopes'],after['linked_slopes'],after['adopted_fields']),(2,1,0))
        self.assertIn('已关联 1 处档案 · 待关联 1 项',after['label'])
        receipt=lib.receipt_for_run(self.paths,run['run_id'])
        self.assertEqual(receipt['counts']['documents'],1)
        self.assertEqual(receipt['counts']['linked_slopes'],1)
