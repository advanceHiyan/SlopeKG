"""Synthetic lifecycle integration: no production records or model calls."""
from tests.support import bind_fixture
import json
from contextlib import closing
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import fitz
from slopekg.library import deletion as delete, slope_library as lib
from slopekg.core.storage import write_json, read_json
from slopekg.core.task_state import execution, reconcile_run
from slopekg.jobs import PipelineJobManager
from tests.support import workspace_paths, sample_graph
from tests.test_agent_library_intake import agent_fixture


class DeletionTests(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.paths=workspace_paths(Path(self.temp.name));self.paths.raw_dir.mkdir(parents=True)
        self.pdf=self.paths.raw_dir/'sample.pdf'
        pdf=fitz.open();pdf.new_page().insert_text((30,30),'Height 10 m');pdf.save(self.pdf);pdf.close()

    def run_data(self,rid='agent-test-1',facts=True,route='agent', *, owners=None,cells=None,original=None):
        root=self.paths.output_dir/delete.ROUTES[route]/'runs'/rid
        if route=='agent':
            if owners is None:
                owners=[dict(id='o1',name='测试边坡',type='slope')]
            if cells is None:
                cells=[('o1','slope_height_m',10,'m','Height 10 m')] if facts else []
            run=agent_fixture(self.paths,original or self.pdf,owners,cells,rid)
        else:
            run={'recognizer':route,'run_id':rid,'processing_status':'completed',
                 'run_directory':str(root),'documents':[{'id':'d1','path':str(self.pdf),'name':'sample.pdf','source_sha256':lib.file_hash(self.pdf),
                 'objects':[{'id':'o1','name':'测试边坡','type':'边坡'}],
                 'facts':[{'id':'f1','object':'o1','document_id':'d1','field':'坡高','value':10,'role':'observed','status':'ok',
                           'evidence':{'physical_page':1,'quote':'Height 10 m','locator':'body'}}] if facts else []}]}
        run['started_at']='2026-12-07T00:00:00Z'
        base=self.paths.output_dir/delete.ROUTES[route]
        write_json(base/'run.json',run);write_json(base/'history'/(rid+'.json'),run)
        if route=='agent':
            write_json(root/'run.json',run);write_json(root/'workspace/scratch/temporary.json',{'large':'discard'})
        return run

    def remove(self,target):
        plan=delete.preview(self.paths,target)
        self.assertTrue(plan['allowed'],plan['blockers'])
        result=delete.execute(self.paths,{'target':target,'revision':plan['revision']})
        self.assertEqual(result['status'],'complete',result)
        return result

    def test_unstored_task_removes_artifacts_and_job_but_preserves_original(self):
        run=self.run_data();target=delete.ref('task',run['run_id'],'agent')
        write_json(self.paths.output_dir/'jobs/recognition/job.json',{'id':'job','run_id':run['run_id'],'status':'completed'})
        self.remove(target)
        self.assertFalse(Path(run['run_directory']).exists());self.assertTrue(self.pdf.exists())
        self.assertFalse((self.paths.output_dir/'jobs/recognition/job.json').exists())
        self.assertFalse(delete.catalog(self.paths)['items'])
        self.assertFalse(list((self.paths.output_dir/'maintenance/pending').glob('*')))

    def test_stored_task_blocks_then_source_slope_task_delete_without_orphans(self):
        run=self.run_data();receipt=lib.ingest(self.paths,run)
        source=lib.catalog(self.paths)['unassigned'][0]
        slope=bind_fixture(self.paths,{'binding_id':source['id'],'revision':0,'name':'测试边坡',
            'actor':'tester','reason':'checked','confirmed':True})['slope']
        task=delete.ref('task',run['run_id'],'agent')
        self.assertFalse(delete.preview(self.paths,task)['allowed'])
        self.assertTrue(delete.preview(self.paths,delete.ref('slope',slope['id']))['allowed'])
        self.remove(delete.ref('source',receipt['snapshots'][0]['id']))
        archived=self.paths.output_dir/'slope-library/sources'/(run['documents'][0]['source_sha256']+'.pdf')
        self.assertTrue(archived.exists())
        self.remove(delete.ref('slope',slope['id']));self.remove(task)
        self.assertFalse(archived.exists());self.assertTrue(self.pdf.exists())
        with lib.database(self.paths) as db:
            self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())
            for name in ('slopes','sources','snapshots','records','bindings','history','intakes','slope_identity_events','slope_identity_keys'):
                self.assertEqual(db.execute('SELECT count(*) FROM '+name).fetchone()[0],0,name)

    def test_unadopted_object_with_no_facts_is_removed_with_task(self):
        run=self.run_data(facts=False);lib.ingest(self.paths,run)
        self.remove(delete.ref('task',run['run_id'],'agent'))
        self.assertFalse(lib.catalog(self.paths)['snapshots'])

    def test_explicitly_saved_unused_draft_is_removed_with_task(self):
        run=self.run_data(facts=False);lib.ingest(self.paths,run,explicit=True)
        self.remove(delete.ref('task',run['run_id'],'agent'))
        self.assertFalse(lib.catalog(self.paths)['snapshots'])

    def test_published_agent_root_is_deleted_without_touching_neighbor(self):
        run=self.run_data();old=Path(run['run_directory'])
        root=self.paths.root/'outputs/published/runs'/run['run_id'];root.mkdir(parents=True)
        run['run_directory']=str(root);write_json(root/'run.json',run)
        write_json(self.paths.output_dir/'agent-recognition/run.json',run)
        write_json(self.paths.output_dir/'agent-recognition/history'/f"{run['run_id']}.json",run)
        write_json(old/'run.json',run)
        other=root.parent/'notes.txt';other.write_text('keep')
        self.remove(delete.ref('task',run['run_id'],'agent'));self.assertFalse(root.exists());self.assertFalse(old.exists());self.assertTrue(other.exists())

    def test_all_model_routes_clean_owned_cache_and_preserve_shared_assets(self):
        for route in ('document','knowledge','visual'):
            with self.subTest(route=route):
                a=self.run_data(route+'-first',route=route);a['receipts']=[{'cache_key':'aaa'}]
                b=self.run_data(route+'-second',route=route);b['receipts']=[{'cache_key':'bbb'}]
                base=self.paths.output_dir/delete.ROUTES[route]
                write_json(base/'history'/(a['run_id']+'.json'),a)
                write_json(base/'run.json',b);write_json(base/'history'/(b['run_id']+'.json'),b)
                sha=a['documents'][0]['source_sha256'];asset=base/'assets'/sha[:20]/'page.png';asset.parent.mkdir(parents=True);asset.write_bytes(b'owned image')
                write_json(base/'cache/aaa.json',{});write_json(base/'cache/bbb.json',{})
                image=base/'images/owned.png';image.parent.mkdir(parents=True);image.write_bytes(b'owned')
                shared_image=base/'images/shared.png';shared_image.write_bytes(b'shared')
                write_json(base/'inputs/aaa.json',{'images':[{'path':str(image)},{'path':str(shared_image)}]})
                write_json(base/'inputs/bbb.json',{'images':[{'path':str(shared_image)}]})
                self.remove(delete.ref('task',a['run_id'],route));self.assertTrue(asset.exists());self.assertFalse((base/'cache/aaa.json').exists());self.assertTrue((base/'cache/bbb.json').exists())
                self.assertFalse(image.exists());self.assertTrue(shared_image.exists())
                self.remove(delete.ref('task',b['run_id'],route));self.assertFalse(asset.exists());self.assertFalse((base/'cache').exists())

    def test_shared_pdf_survives_until_last_task_is_deleted(self):
        a=self.run_data('agent-test-a');b=self.run_data('agent-test-b')
        sid=lib.ingest(self.paths,a)['snapshots'][0]['id']
        self.remove(delete.ref('source',sid));self.remove(delete.ref('task',a['run_id'],'agent'))
        archived=self.paths.output_dir/'slope-library/sources'/(a['documents'][0]['source_sha256']+'.pdf')
        self.assertTrue(archived.exists());self.remove(delete.ref('task',b['run_id'],'agent'));self.assertFalse(archived.exists())

    def test_pending_cleanup_is_retryable_and_blocks_writes(self):
        run=self.run_data();target=delete.ref('task',run['run_id'],'agent');plan=delete.preview(self.paths,target)
        with patch.object(delete,'_remove',side_effect=PermissionError('file busy')):
            result=delete.execute(self.paths,{'target':target,'revision':plan['revision']})
        self.assertEqual(result['status'],'pending')
        with self.assertRaises(ValueError):lib.catalog(self.paths)
        result=delete.execute(self.paths,{'operation_id':result['id']})
        self.assertEqual(result['status'],'complete');self.assertFalse(Path(run['run_directory']).exists())

    def test_preview_revision_rejects_changed_dependencies(self):
        run=self.run_data();target=delete.ref('task',run['run_id'],'agent');plan=delete.preview(self.paths,target)
        lib.ingest(self.paths,run)
        with self.assertRaisesRegex(ValueError,'关联已变化'):
            delete.execute(self.paths,{'target':target,'revision':plan['revision']})
        self.assertTrue(Path(run['run_directory']).exists())

    def test_graph_only_slope_is_never_a_deletion_target(self):
        write_json(self.paths.graph_json,sample_graph())
        self.assertFalse(lib.catalog(self.paths)['slopes'])
        with self.assertRaises(KeyError):
            delete.preview(self.paths, delete.ref('slope','s1'))
        self.assertEqual(read_json(self.paths.graph_json), sample_graph())

    def test_assessment_dependencies_and_evidence_garbage_collection(self):
        run=self.run_data();database=self.paths.output_dir/delete.DBS[2];database.parent.mkdir(parents=True)
        with closing(sqlite3.connect(database)) as db, db:
            for table in ('assessment_case','assessment_result','source_record','fact_assertion'):
                db.execute('CREATE TABLE '+table+'(record_id TEXT PRIMARY KEY,payload TEXT)')
            for table,rid,payload in [('source_record','src',{'path':run['run_directory']+'/original.pdf'}),
                ('fact_assertion','fact',{'source_record_refs':['src']}),('assessment_case','case',{'fact_ids':['fact'],'recognition_lineage':{'agent_run_id':run['run_id']}}),
                ('assessment_result','result',{'case_id':'case'})]:
                db.execute('INSERT INTO '+table+' VALUES(?,?)',(rid,json.dumps(payload)))
        self.assertFalse(delete.preview(self.paths,delete.ref('task',run['run_id'],'agent'))['allowed'])
        self.remove(delete.ref('assessment','case',delete.DBS[2]+'|assessment_case'))
        with closing(sqlite3.connect(database)) as db:
            for table in ('assessment_case','assessment_result','source_record','fact_assertion'):self.assertEqual(db.execute('SELECT count(*) FROM '+table).fetchone()[0],0)
        self.remove(delete.ref('task',run['run_id'],'agent'))

    def test_sdk_pid_access_denied_only_releases_verified_preboot_owner(self):
        run = self.run_data()
        task = delete.ref('task', run['run_id'], 'agent')
        cache = Path(run['run_directory']) / 'control/cache-cleanup.json'
        boot = 1_800_000_000.0
        with patch('slopekg.core.task_state.process_is_running', return_value=True), \
             patch('slopekg.core.task_state.process_birth', return_value=None), \
             patch('slopekg.core.task_state._windows_boot_time', return_value=boot):
            for birth in (None, boot + 3600, boot - 3600):
                write_json(cache, {'status': 'complete', 'sdk_pid': 99, 'sdk_birth': birth})
                self.assertFalse(delete.preview(self.paths, task)['allowed'])
            write_json(cache, {'sdk_pid': 99, 'sdk_birth': boot - 2 * 86400})
            self.remove(task)
        self.assertTrue(self.pdf.exists())
        self.assertFalse(cache.exists())

    def test_live_execution_blocks_and_dead_execution_recovers(self):
        run=self.run_data();run.update(processing_status='running',execution=execution())
        for file in (Path(run['run_directory'])/'run.json',self.paths.output_dir/'agent-recognition/run.json',self.paths.output_dir/'agent-recognition/history'/f"{run['run_id']}.json"):write_json(file,run)
        self.assertFalse(delete.preview(self.paths,delete.ref('task',run['run_id'],'agent'))['allowed'])
        run['execution']={'pid':99999999,'birth':0}
        sdk=execution()
        cache=Path(run['run_directory'])/'control/cache-cleanup.json'
        write_json(cache,{'sdk_pid':sdk['pid'],'sdk_birth':sdk['birth']})
        fixed=reconcile_run(self.paths,run);self.assertEqual(fixed['processing_status'],'interrupted')
        self.assertTrue((cache.parent/'stop.request.json').exists())
        self.assertFalse(delete.preview(self.paths,delete.ref('task',run['run_id'],'agent'))['allowed'])
        write_json(cache,{'sdk_pid':None})
        self.remove(delete.ref('task',run['run_id'],'agent'))

    def test_no_traversal_and_symlink_target_is_preserved(self):
        with self.assertRaises(ValueError):delete._safe(self.paths,self.paths.root/'other')
        with self.assertRaises(ValueError):delete._safe(self.paths,self.paths.output_dir/'../other')
        run=self.run_data();outside=self.paths.root/'precious';outside.mkdir();(outside/'keep').write_text('keep')
        link=Path(run['run_directory'])/'workspace/link'
        try:link.symlink_to(outside,target_is_directory=True)
        except OSError:self.skipTest('Symlink privilege unavailable')
        self.remove(delete.ref('task',run['run_id'],'agent'));self.assertTrue((outside/'keep').is_file())

    def test_reserved_job_id_is_stable_and_persistent(self):
        class Pipeline:
            paths=self.paths
        manager=PipelineJobManager(Pipeline())
        with patch('slopekg.jobs.threading.Thread'):
            job,_=manager.start({'recognizer':'agent'})
        self.assertEqual(job['run_id'],job['options']['task_run_id'])
        data=read_json(manager.state_dir/(job['id']+'.json'));data['execution']={'pid':99999999};write_json(manager.state_dir/(job['id']+'.json'),data)
        restarted=PipelineJobManager(Pipeline());self.assertEqual(restarted.get(job['id'])['status'],'interrupted')

    def test_basic_deletion_suppresses_automatic_recreation(self):
        from slopekg.jobs import PdfDirectoryWatcher
        from unittest.mock import Mock
        write_json(self.paths.basic_state_json,{'built_at':'basic-test','recognizer':'basic'})
        write_json(self.paths.graph_json,{'nodes':[],'edges':[]})
        self.remove(delete.ref('task','basic-test','basic'))
        manager=Mock();watcher=PdfDirectoryWatcher(manager,paths=self.paths)
        for _ in range(4):self.assertFalse(watcher.check_once())
        manager.start.assert_not_called()

    def test_patrol_dependency_blocks_slope_until_batch_is_deleted(self):
        with lib.database(self.paths) as db:
            db.execute("INSERT INTO slopes(id,name,created_at) VALUES('s1','巡查关联','today')")
        folder=self.paths.inspection_history_dir/'snapshots/batch'
        write_json(folder/'events.json',{'rows':[{'id':'event','slope_id':'s1'}]})
        meta={'batch_id':'batch','events_file':'snapshots/batch/events.json'}
        write_json(folder/'catalog.json',meta);write_json(self.paths.inspection_history_dir/'catalog.json',meta)
        plan=delete.preview(self.paths,delete.ref('slope','s1'));self.assertFalse(plan['allowed'])
        self.remove(delete.ref('inspection','batch'));self.assertFalse(folder.exists())
        self.remove(delete.ref('slope','s1'))

    def batch_fixture(self):
        write_json(self.paths.graph_json,sample_graph())
        with lib.database(self.paths) as db:
            db.execute("INSERT INTO slopes(id,name,created_at) VALUES('s1','第一处','today')")
            db.execute("INSERT INTO slopes(id,name,created_at) VALUES('s2','第二处','today')")
        write_json(self.paths.manual_dir/'slope_overrides.json',{'records':{'s1':{'x':1},'s2':{'x':2},'keep':{'x':3}}})
        return delete.ref('slope_batch',json.dumps(['s1','s2']))

    def test_batch_deletes_selected_slopes_in_one_scan_and_preserves_source(self):
        target=self.batch_fixture()
        with patch.object(delete,'_tables',wraps=delete._tables) as tables:
            plan=delete.preview(self.paths,target)
            self.assertEqual(tables.call_count,1)
        self.assertTrue(plan['allowed'],plan['blockers'])
        self.assertEqual(len(delete.public(plan)['selection']),2)
        self.assertEqual(delete.execute(self.paths,{'target':target,'revision':plan['revision']})['status'],'complete')
        self.assertEqual(delete.blocked_ids(self.paths,'slope'),{'s1','s2'})
        self.assertEqual(lib.catalog(self.paths)['slopes'],[])
        self.assertEqual(read_json(self.paths.graph_json), sample_graph())
        self.assertEqual(set(read_json(self.paths.manual_dir/'slope_overrides.json')['records']), {'s1','s2','keep'})
        self.assertTrue(self.pdf.exists())

    def test_batch_retry_cannot_target_independent_materialized_data(self):
        target=self.batch_fixture();self.remove(target)
        write_json(self.paths.graph_json,sample_graph())
        with self.assertRaises(KeyError):delete.preview(self.paths,target)
        self.assertEqual(read_json(self.paths.graph_json), sample_graph())
        self.assertEqual(lib.catalog(self.paths)['slopes'],[])

    def test_batch_blocks_all_when_one_slope_has_patrol_reference(self):
        target=self.batch_fixture()
        folder=self.paths.inspection_history_dir/'snapshots/batch'
        write_json(folder/'events.json',{'rows':[{'id':'event','slope_id':'s1'}]})
        write_json(folder/'catalog.json',{'batch_id':'batch','events_file':'snapshots/batch/events.json'})
        result=delete.execute(self.paths,{'target':target,'revision':'anything'})
        self.assertEqual(result['status'],'blocked')
        with lib.database(self.paths) as db:self.assertEqual(db.execute('select count(*) from slopes').fetchone()[0],2)

    def test_batch_retry_keeps_all_ids_blocked_until_complete(self):
        target=self.batch_fixture();plan=delete.preview(self.paths,target)
        with patch.object(delete,'write_json',side_effect=lambda p,v: (_ for _ in ()).throw(OSError('fixture failure')) if p.name=='deleted.json' else write_json(p,v)):
            result=delete.execute(self.paths,{'target':target,'revision':plan['revision']})
        self.assertEqual(result['status'],'pending')
        self.assertEqual(delete.blocked_ids(self.paths,'slope'),{'s1','s2'})
        self.assertEqual(delete.execute(self.paths,{'operation_id':result['id']})['status'],'complete')
        self.assertEqual(lib.catalog(self.paths)['slopes'],[])

    def test_batch_rejects_empty_or_stale_selection(self):
        target=self.batch_fixture();plan=delete.preview(self.paths,target)
        with lib.database(self.paths) as db:db.execute("UPDATE slopes SET name='changed' WHERE id='s2'")
        with self.assertRaisesRegex(ValueError,'数据或关联已变化'):
            delete.execute(self.paths,{'target':target,'revision':plan['revision']})
        with self.assertRaises(ValueError):delete.preview(self.paths,delete.ref('slope_batch','[]'))
        with self.assertRaises(KeyError):delete.preview(self.paths,delete.ref('slope_batch','["missing"]'))


if __name__=='__main__':unittest.main()
