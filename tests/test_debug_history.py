"""Open synthetic checkpoint execution and durable evidence; no model requests."""
from dataclasses import replace
import hashlib
import base64
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock
import zipfile

import fitz

from slopekg.debug.debug_datasets import save_dataset, get_dataset, execution_pages, list_datasets
from slopekg.debug.debug_history import (
    save_snapshot,
    seal_record,
    record_dir,
    record_detail,
    append_review,
    compare_records,
    export_record,
    get_record,
    list_records,
    create_record,
)
from slopekg.debug.debug_tests import start_test
from slopekg.debug.recognition_debug import (
    debug_records,
    debug_call,
    debug_source,
    debug_catalog,
    debug_image,
)
from slopekg.core.storage import write_json, write_jsonl, read_json
from slopekg.server import SlopeKGHandler
from tests.support import workspace_paths


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.paths=workspace_paths(Path(self.temp.name));self.paths.raw_dir.mkdir(parents=True)
        self.pdf=self.paths.raw_dir/'anonymous.pdf';pdf=fitz.open();pdf.new_page();pdf.new_page();pdf.save(self.pdf);pdf.close()
        self.sha=hashlib.sha256(self.pdf.read_bytes()).hexdigest();self.folder=self.paths.output_dir/'document-recognition';self.key='a'*64
        self.doc={'id':'doc','path':str(self.pdf),'source_sha256':self.sha,'source_page_count':2,'status':'partial',
            'pages':[{'page':1,'status':'native_text'},{'page':2,'status':'native_text'}],
            'blocks':[{'id':'u1','page':1,'text':'Height 12m','bbox':[.1,.2,.4,.3]}],
            'groups':[{'id':'c1','source_block_ids':['u1']}],
            'facts':[{'id':'f1','field':'height','value':'12','unit':'m','status':'source_aligned','page':1,
                      'evidence':[{'page':1,'quote':'Height 12m','block_id':'u1'}]}], 'relations':[]}
        self.run={'recognizer':'document','processing_status':'partial','documents':[self.doc],
                  'receipts':[{'cache_key':self.key,'stage':'read'}]}
        self.save_run()
        write_json(self.folder/'inputs'/f'{self.key}.json',{'prompt':'FULL INPUT','system':'SYSTEM','document_id':'doc'})
        write_json(self.folder/'cache'/f'{self.key}.json',{'status':'completed','answer':{'raw':'full response'}})
        self.source={'route':'document','run_id':'live','document':'doc'}
        self.dataset=save_dataset(self.paths,{'name':'Anonymous checks','source':self.source,'open_development':True,'points':[
            {'id':'p1','label':'Height','pages':[1],'expected':{'value':'12'},'checks':[{'field':'value','op':'equals','value':'12'}]},
            {'id':'p2','label':'Other height','pages':[2],'expected':{'value':'99'},'checks':[{'field':'value','op':'equals','value':'99'}]}]})

    def save_run(self):write_json(self.folder/'run.json',self.run)

    def test_method_filter_is_applied_before_pagination_and_validated(self):
        for route in ('basic','document','agent','document'):
            create_record(self.paths,label='Same document',route=route,mode='snapshot',definition={})
        data=list_records(self.paths,route='document',limit=1,offset=1)
        self.assertEqual(data['count'],2)
        self.assertEqual([r['route'] for r in data['records']],['document'])
        self.assertEqual(list_records(self.paths,route='basic',q='Same')['count'],1)
        with self.assertRaises(ValueError):list_records(self.paths,route='unknown')

    def run_check(self,points=None,**kwargs):
        return start_test(self.paths,{'dataset_id':self.dataset['id'],'point_ids':points or ['p1'],
            'label':'Synthetic selected checks',**kwargs},background=False)

    def test_selected_checkpoints_are_saved_with_complete_independent_evidence(self):
        record=self.run_check();self.assertEqual(record['status'],'completed')
        detail=record_detail(self.paths,record['id']);self.assertEqual([r['point_id'] for r in detail['results']['rows']],['p1'])
        self.assertEqual(detail['results']['rows'][0]['rule_status'],'matched')
        self.assertFalse(detail['definition']['answer_is_model_input'])
        self.pdf.unlink();write_json(self.folder/'run.json',{'documents':[]})
        source=debug_source(self.paths,route='document',run_id='history-'+record['id'],document='doc')
        self.assertTrue(source.is_file())
        rows=debug_records(self.paths,route='document',run_id='history-'+record['id'],document='doc',stage='facts')
        self.assertEqual(rows['rows'][0]['value'],'12')
        call=debug_call(self.paths,route='document',run_id='history-'+record['id'],document='doc',key=self.key)
        self.assertEqual(call['input']['prompt'],'FULL INPUT')
        self.assertEqual(call['cache']['answer']['raw'],'full response')

    def test_hash_mismatch_rejects_corrupted_saved_input_and_pdf(self):
        record=self.run_check();folder=record_dir(self.paths,record['id'])/'prediction'
        write_json(folder/'inputs'/f'{self.key}.json',{'prompt':'tampered'})
        with self.assertRaises(OSError):debug_call(self.paths,route='document',run_id='history-'+record['id'],document='doc',key=self.key)
        (folder/'source.pdf').write_bytes(b'tampered PDF')
        with self.assertRaises(OSError):debug_source(self.paths,route='document',run_id='history-'+record['id'],document='doc')

    def test_basic_archive_checks_frozen_facts_before_display(self):
        write_jsonl(self.paths.parsed_dir / 'documents.jsonl', [{**self.doc, 'pages': 2}])
        write_jsonl(self.paths.extracted_dir / 'property_assertions.basic.jsonl',
                    [{'document_id': 'doc', **self.doc['facts'][0]}])
        record = self.run_check(source={**self.source, 'route': 'basic'})
        self.assertEqual(record['status'], 'completed')
        archived = dict(route='basic', run_id='history-' + record['id'], document='doc', stage='facts')
        self.assertEqual(debug_records(self.paths, **archived)['rows'][0]['value'], '12')
        facts = record_dir(self.paths, record['id']) / 'prediction/extracted/property_assertions.jsonl'
        write_jsonl(facts, [{'document_id': 'doc', 'value': '99'}])
        with self.assertRaises(OSError):
            debug_records(self.paths, **archived)

    def test_reviews_append_and_do_not_change_frozen_machine_results(self):
        record=self.run_check();folder=record_dir(self.paths,record['id']);before=(folder/'results.json').read_bytes()
        append_review(self.paths,record['id'],point_id='p1',verdict='pending',note='Check source')
        detail=append_review(self.paths,record['id'],point_id='p1',verdict='pass',note='Source checked',label='Renamed',tags=['geometry'])
        self.assertEqual([r['verdict'] for r in detail['reviews']],['pending','pass'])
        self.assertEqual(detail['record']['label'],'Renamed');self.assertEqual((folder/'results.json').read_bytes(),before)
        self.assertEqual(list_records(self.paths,q='geometry')['count'],1)
        with self.assertRaises(ValueError):append_review(self.paths,record['id'],point_id='another',verdict='pass',note='bad')

    def test_zip_contains_prediction_source_full_inputs_definition_and_reviews(self):
        record=self.run_check();append_review(self.paths,record['id'],note='Preserve note')
        bundle=zipfile.ZipFile(io.BytesIO(export_record(self.paths,record['id'])))
        for key in ['record.json','definition.json','results.json','reviews.json','manifest.json','prediction/source.pdf',
                    f'prediction/inputs/{self.key}.json',f'prediction/cache/{self.key}.json']:
            self.assertIn(key,bundle.namelist())
        self.assertNotIn('.pipeline.lock',bundle.namelist())

    def test_saved_request_images_survive_original_output_removal(self):
        image_bytes=base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aX1sAAAAASUVORK5CYII=')
        path=self.folder/'images/image.png';path.parent.mkdir();path.write_bytes(image_bytes)
        write_json(self.folder/'inputs'/f'{self.key}.json',{'document_id':'doc','prompt':'INPUT',
            'images':[{'path':str(path),'label':'page=1','sha256':hashlib.sha256(image_bytes).hexdigest()}]})
        record=self.run_check();path.unlink()
        saved=debug_image(self.paths,route='document',run_id='history-'+record['id'],document='doc',key=self.key,index=0)
        self.assertEqual(saved.read_bytes(),image_bytes)

    def test_comparison_uses_same_dataset_and_preserves_old_results(self):
        first=self.run_check();self.doc['facts'][0]['value']='9';self.save_run();second=self.run_check()
        comparison=compare_records(self.paths,first['id'],second['id'])
        self.assertTrue(comparison['same_dataset_version']);self.assertEqual(comparison['changed_points'],1)
        self.assertEqual(comparison['rows'][0]['before']['rule_status'],'matched')
        self.assertEqual(comparison['rows'][0]['after']['rule_status'],'unmatched')

    def test_snapshot_copy_rejects_source_replaced_after_initial_validation(self):
        import shutil
        original_copy=shutil.copy2
        replaced=False
        def copy_with_replacement(src,dst,*args,**kwargs):
            nonlocal replaced
            if Path(src)==self.pdf and not replaced:
                self.pdf.write_bytes(b'different source after validation')
                replaced=True
            return original_copy(src,dst,*args,**kwargs)
        with patch('slopekg.debug.debug_history.shutil.copy2',side_effect=copy_with_replacement):
            with self.assertRaises(ValueError):
                save_snapshot(self.paths,**self.source,label='Concurrent replacement')
        self.assertFalse(list_records(self.paths)['records'][0]['snapshot_ready'])

    def test_two_process_snapshots_do_not_claim_equal_test_datasets(self):
        first=save_snapshot(self.paths,**self.source,label='Before process')
        self.doc['facts'][0]['value']='99';self.save_run()
        second=save_snapshot(self.paths,**self.source,label='After process')
        result=compare_records(self.paths,first['id'],second['id'])
        self.assertFalse(result['same_dataset_version'])
        self.assertFalse(result['has_test_results'])

    def test_point_selection_hash_scope_and_paths_are_validated(self):
        for points in [['unknown'],['p1','p1'],[]]:
            with self.assertRaises(ValueError):start_test(self.paths,{'dataset_id':self.dataset['id'],'point_ids':points},background=False)
        with self.assertRaises(ValueError):record_dir(self.paths,'../secrets')
        other={**self.doc,'source_sha256':'b'*64}
        with self.assertRaises(ValueError):execution_pages(self.dataset,other,self.dataset['points'][0])
        mapped={**self.dataset,'source':{**self.dataset['source'],'original_sha256':'original','page_map':{'1':4,'2':10}}}
        self.assertEqual(execution_pages(mapped,self.doc,{'pages':[10]}),[2])

    def test_datasets_do_not_execute_code_and_versions_do_not_overwrite(self):
        with self.assertRaises(ValueError):save_dataset(self.paths,{'name':'Bad','source':self.source,'open_development':False,'points':[{}]})
        with self.assertRaises(ValueError):save_dataset(self.paths,{'name':'Bad','source':self.source,'open_development':True,
            'points':[{'id':'p','checks':[{'field':'value','op':'python','value':'print(1)'}]}]})
        second=save_dataset(self.paths,{'name':'Version 2','source':self.source,'open_development':True,'points':[{'id':'p3','pages':[1]}]})
        self.assertNotEqual(second['id'],self.dataset['id']);self.assertEqual(len(get_dataset(self.paths,self.dataset['id'])['points']),2)

    def test_restarted_server_can_read_records_and_interrupted_jobs_are_not_retried(self):
        record=self.run_check();other=replace(self.paths)
        self.assertEqual(record_detail(other,record['id'])['record']['status'],'completed')
        pending=create_record(other,label='Interrupted',route='document',mode='saved')
        folder=record_dir(other,pending['id']);meta=read_json(folder/'record.json');meta['owner_pid']=987654321;write_json(folder/'record.json',meta)
        self.assertEqual(get_record(other,pending['id'])['status'],'interrupted')

    def test_debug_test_api_rejects_model_execution_before_creating_a_record(self):
        handler = object.__new__(SlopeKGHandler)
        handler.path = '/api/recognition-debug/tests'
        handler.request_origin_allowed = Mock(return_value=True)
        handler.write_json = Mock()
        for options in ({'mode': 'recognize', 'allow_external': True, 'model_profile': 'fixture'},
                        {'scope': 'point_pages'}, {'settings': {'ocr_pages': 0}}):
            handler.read_json_body = Mock(return_value={'dataset_id': self.dataset['id'], 'point_ids': ['p1'], **options})
            with self.subTest(options=options), patch('slopekg.server.PATHS', self.paths):
                handler.do_POST()
                self.assertEqual(handler.write_json.call_args.kwargs['status'], 400)
                self.assertIn('只检查已保存', handler.write_json.call_args.args[0]['error'])
        self.assertEqual(list_records(self.paths)['count'], 0)

    def test_retired_records_allow_only_identified_evidence_reads(self):
        for route, directory in [('knowledge', 'knowledge-recognition'), ('visual', 'recognition')]:
            with self.subTest(route=route):
                root = self.paths.output_dir / directory
                run_id = 'archived-' + route
                write_json(root / 'run.json', {**self.run, 'recognizer': route, 'run_id': run_id})
                source = {'route': route, 'run_id': run_id, 'document': 'doc'}
                for invalid in ['live', 'open-g359', '', 'missing', 'archived-other']:
                    with self.assertRaises(ValueError):
                        debug_catalog(self.paths, route, invalid)
                cat = debug_catalog(self.paths, route, run_id)
                self.assertEqual([r['id'] for r in cat['runs']], [run_id])
                self.assertEqual(cat['documents'][0]['id'], 'doc')
                self.assertEqual(debug_source(self.paths, **source), self.pdf)
                self.assertEqual(debug_records(self.paths, **source, stage='facts')['rows'][0]['value'], '12')
                for stage in cat['stages']:
                    debug_records(self.paths, **source, stage=stage['id'])
                with self.assertRaises(ValueError):
                    self.run_check(source=source)
                with self.assertRaises(ValueError):
                    save_dataset(self.paths, {'open_development': True, 'source': source, 'name': 'test', 'points': [{}]})
                with self.assertRaises(ValueError):
                    save_snapshot(self.paths, **source, label='Copy')
        self.assertEqual(list_records(self.paths)['count'], 0)
        self.assertEqual([d['id'] for d in list_datasets(self.paths)['datasets']], [self.dataset['id']])
        with self.assertRaises(ValueError):
            get_dataset(self.paths, 'builtin-g359')
        with self.assertRaises(ValueError):
            debug_catalog(self.paths, 'multimodal', 'archived-visual')

    def test_retired_history_keeps_original_and_receipts_when_live_files_are_gone(self):
        rid = 'h_' + '1' * 24
        folder = record_dir(self.paths, rid)
        prediction = folder / 'prediction'
        write_json(folder / 'record.json', {'id': rid, 'label': 'Archived', 'route': 'knowledge',
                                             'status': 'completed', 'mode': 'recognize'})
        write_json(folder / 'definition.json', {'dataset': {'id': 'builtin-g359'}})
        source = prediction / 'source.pdf'
        prediction.mkdir()
        source.write_bytes(self.pdf.read_bytes())
        self.pdf.unlink()
        run = {**self.run, 'recognizer': 'knowledge', 'debug_archive_id': rid,
               'documents': [{**self.doc, 'path': '/former-project/prediction/source.pdf',
                              'source_document_id': 'src_unavailable'}]}
        write_json(prediction / 'run.json', run)
        write_json(prediction / 'inputs' / f'{self.key}.json', {'document_id': 'doc', 'prompt': 'Historical input'})
        seal_record(self.paths, rid, run=run)
        stored = dict(route='knowledge', run_id='history-' + rid, document='doc')
        self.assertEqual(debug_source(self.paths, **stored), source)
        self.assertEqual(debug_call(self.paths, **stored, key=self.key)['input']['prompt'], 'Historical input')
        self.assertEqual(record_detail(self.paths, rid)['definition']['dataset']['id'], 'builtin-g359')
        self.assertEqual(list_records(self.paths, route='knowledge')['count'], 1)
        self.assertIn('prediction/source.pdf', zipfile.ZipFile(io.BytesIO(export_record(self.paths, rid))).namelist())
        with self.assertRaises(ValueError):
            debug_source(self.paths, **{**stored, 'route': 'document'})
        with self.assertRaises(ValueError):
            self.run_check(source=stored)
        self.assertEqual(list_records(self.paths)['count'], 1)

    def test_history_review_cannot_be_reused_against_different_prediction_hash(self):
        dataset=get_dataset(self.paths,self.dataset['id']);p=dataset['points'][0]
        p.update(historical_review={'complete':True,'fact_ids':['f1']},historical_run_sha256=hashlib.sha256((self.folder/'run.json').read_bytes()).hexdigest())
        with patch('slopekg.debug.debug_tests.get_dataset',return_value=dataset):
            first=self.run_check();self.assertTrue(record_detail(self.paths,first['id'])['results']['rows'][0]['historical_review_bound'])
            clone=self.run_check(source={'route':'document','run_id':'history-'+first['id'],'document':'doc'})
            self.assertTrue(record_detail(self.paths,clone['id'])['results']['rows'][0]['historical_review_bound'])
            self.doc['facts'][0]['qualifier']='Changed';self.save_run();second=self.run_check()
            self.assertFalse(record_detail(self.paths,second['id'])['results']['rows'][0]['historical_review_bound'])

    def test_same_origin_and_snapshot_post_routes(self):
        handler=object.__new__(SlopeKGHandler);handler.path='/api/recognition-debug/history'
        handler.request_origin_allowed=Mock(return_value=False);handler.read_json_body=Mock();handler.write_json=Mock()
        handler.do_POST();handler.read_json_body.assert_not_called()
        handler.request_origin_allowed.return_value=True;handler.read_json_body.return_value={**self.source,'label':'HTTP snapshot'}
        with patch('slopekg.server.PATHS',self.paths):handler.do_POST()
        self.assertEqual(handler.write_json.call_args.kwargs['status'],201)

    def test_agent_saved_check_uses_original_page_and_both_evidence_shapes(self):
        root = self.paths.output_dir / 'agent-recognition'
        run_id = 'agent-fixture'
        folder = root / 'runs' / run_id
        write_json(folder / 'workspace/manifest.json', {'documents': [{'document_id': 'doc', 'files': []}]})
        doc = {'id':'doc', 'path':str(self.pdf), 'source_sha256':self.sha,
               'selection':{'source_pages':2, 'selected_pages':[2]},
               'facts':[{'id':'f1', 'value':'12', 'evidence':{'physical_page':2, 'quote':'Height 12m'}},
                        {'id':'f2', 'value':'99', 'evidence':[{'physical_page':2, 'quote':'Height 99m'}]}]}
        write_json(root / 'run.json', {'recognizer':'agent', 'run_id':run_id, 'run_directory':str(folder),
                                       'documents':[doc], 'processing_status':'completed'})
        source = {**self.source, 'route':'agent'}
        self.assertEqual(debug_catalog(self.paths, 'agent')['documents'][0]['pages'], 2)
        self.assertEqual(debug_records(self.paths, **source, stage='facts', page=1)['count'], 0)
        self.assertEqual(debug_records(self.paths, **source, stage='facts', page=2)['count'], 2)
        data = save_dataset(self.paths, {'name':'Agent', 'source':source, 'open_development':True,
                                         'points':self.dataset['points']})
        record = self.run_check(['p1', 'p2'], dataset_id=data['id'], source=source)
        self.assertEqual(record['status'], 'completed')
        self.assertEqual([r['rule_status'] for r in record_detail(self.paths,record['id'])['results']['rows']],
                         ['unmatched', 'matched'])
        self.assertFalse((record_dir(self.paths,record['id'])/'implementation').exists())


if __name__=='__main__':unittest.main()
