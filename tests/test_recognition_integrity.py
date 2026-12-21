"""Generalized regressions from source review; no private PDF, key or live model."""
import json
from http.server import ThreadingHTTPServer
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch
from urllib.request import Request, ProxyHandler, build_opener

from slopekg.jobs import PipelineJobManager
from slopekg.models.model_client import CompatibleVisionClient
from slopekg.pipeline import DemoPipeline
from slopekg.recognition.recognition import profile_catalog, recognition_documents
from slopekg.document_scan.document_service import document_job_options
from slopekg.core.storage import write_json
from tests.support import workspace_paths
from urllib.error import HTTPError
import fitz


class RecognitionServiceTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.paths=workspace_paths(Path(temp.name));root=self.paths.root
        (root/'config/models').mkdir(parents=True);(self.paths.raw_dir/'nested').mkdir(parents=True)
        with fitz.open() as doc:
            doc.new_page().insert_text((35, 60), 'Synthetic report for local preparation')
            doc.save(self.paths.raw_dir/'nested/source.pdf')
        write_json(root/'config/models/provider.json',{'name':'test provider','base_url':'https://example.invalid/v1',
            'credential_endpoint':'https://example.invalid/v1','model':'fixture','api_key_file':'.secrets/private-key.txt'})

    def test_http_options_are_local_by_default_and_never_accept_arbitrary_endpoints(self):
        body={'input_pdfs':['nested/source.pdf'],'model_profile':'provider'}
        self.assertTrue(document_job_options(self.paths,body)['prepare_only'])
        with self.assertRaises(ValueError):document_job_options(self.paths,{**body,'prepare_only':False})
        allowed=document_job_options(self.paths,{**body,'prepare_only':False,'allow_external':True})
        self.assertFalse(allowed['prepare_only'])
        for extra in [{'model_profile':'../provider'},{'input_pdfs':['../../outside.pdf']},
                      {'prepare_only':'false'},{'document_settings':{'retry_failed':True}},
                      {'parse_mode':'deep'},{'document_settings':{'max_calls':True}}]:
            with self.subTest(extra=extra),self.assertRaises(ValueError):document_job_options(self.paths,{**body,**extra})

    def test_nested_pdf_catalog_and_profile_listing_do_not_read_secrets(self):
        self.assertEqual(recognition_documents(self.paths)['documents'][0]['path'],'data/rawPDF/nested/source.pdf')
        with patch.object(CompatibleVisionClient,'_key',side_effect=AssertionError('no credentials in listing')):
            catalog=profile_catalog(self.paths)
        self.assertEqual(catalog['profiles'][0]['id'],'provider')
        self.assertNotIn('private-key',json.dumps(catalog))

    def test_local_prepare_uses_no_model_or_legacy_parser(self):
        options=document_job_options(self.paths,{'input_pdfs':['nested/source.pdf'],'model_profile':'provider'})
        with (patch.object(CompatibleVisionClient,'complete',side_effect=AssertionError('no API')),
              patch.object(DemoPipeline,'parse_documents',side_effect=AssertionError('no legacy parser'))):
            result=DemoPipeline(self.paths).run(**options)
        self.assertEqual(result['processing_status'],'prepared');self.assertEqual(result['summary']['calls'],0)

    def test_legacy_positional_arguments_remain_compatible(self):
        with patch('slopekg.basic_scan.legacy_pipeline.LegacyPipeline.run',return_value={'ok':True}) as legacy:
            result = DemoPipeline(self.paths).run(0,False,parse_mode='basic')
            self.assertTrue(result['ok'])
            self.assertEqual(result['route']['id'], 'basic')
        legacy.assert_called_once_with(0,False,parse_mode='basic')
        with self.assertRaises(ValueError):DemoPipeline(self.paths).run(0,recognizer='multimodal')

    def test_real_http_queue_runs_local_preparation_and_exposes_paginated_results(self):
        from slopekg.server import SlopeKGHandler
        class QuietHandler(SlopeKGHandler):
            def log_message(self,*args):pass
        manager=PipelineJobManager(DemoPipeline(self.paths))
        QuietHandler.pipeline=manager.pipeline
        opener=build_opener(ProxyHandler({}))
        with (patch('slopekg.server.PATHS',self.paths),patch('slopekg.server.JOB_MANAGER',manager),
              patch.object(CompatibleVisionClient,'_key',side_effect=AssertionError('local prepare cannot read a key')),
              patch.object(CompatibleVisionClient,'complete',side_effect=AssertionError('no remote calls'))):
            server=ThreadingHTTPServer(('127.0.0.1',0),QuietHandler)
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            base=f'http://127.0.0.1:{server.server_port}'
            def request(route,body=None):
                encoded=json.dumps(body).encode('utf-8') if body is not None else None
                req=Request(base+route,data=encoded,headers={'Content-Type':'application/json'})
                with opener.open(req,timeout=5) as response:return json.load(response)
            try:
                self.assertEqual(request('/api/recognition/profiles')['profiles'][0]['id'],'provider')
                self.assertEqual(request('/api/recognition/documents')['documents'][0]['path'],'data/rawPDF/nested/source.pdf')
                for path in ('/api/knowledge-recognition', '/api/recognition'):
                    with self.assertRaises(HTTPError) as rejected:
                        request(path)
                    self.assertEqual(rejected.exception.code, 404)
                for route in ('knowledge', 'visual', 'multimodal'):
                    with self.assertRaises(ValueError):
                        manager.start({'recognizer':route})
                    for path in ('/api/pipeline/jobs','/api/pipeline/run'):
                        for body in ({'recognizer':route}, {'recognizer':route,'resume_run':'old-run'}, {'route':route}):
                            with self.subTest(path=path,body=body), self.assertRaises(HTTPError) as rejected:
                                request(path,body)
                            self.assertEqual(rejected.exception.code, 400)
                self.assertIsNone(manager.latest_id)
                job=request('/api/pipeline/jobs',{'recognizer':'document','input_pdfs':['nested/source.pdf'],
                                                'model_profile':'provider'})
                deadline=time.monotonic()+5
                while job['status'] in {'queued','running'} and time.monotonic()<deadline:
                    time.sleep(.02);job=request('/api/pipeline/jobs/'+job['id'])
                self.assertEqual(job['status'],'prepared');self.assertEqual(job['result']['summary']['calls'],0)
                self.assertNotIn('documents',job['result'])
                result=request('/api/document-recognition?stage=facts&offset=0&limit=1')
                self.assertEqual(result['processing_status'],'prepared');self.assertEqual(result['count'],0)
                self.assertNotIn('private-key',json.dumps(result))
            finally:
                server.shutdown();server.server_close();thread.join(timeout=5)

    def test_job_manager_preserves_prepared_and_keeps_heavy_results_out_of_polling(self):
        pipeline=Mock();pipeline.run.return_value={'recognizer':'document','processing_status':'prepared',
            'summary':{'calls':0},'documents':[{'facts':['large']}], 'processing_message':'local only'}
        manager=PipelineJobManager(pipeline)
        with patch('slopekg.jobs.threading.Thread'):
            job,_=manager.start({})
        manager._run(job['id']);result=manager.get(job['id'])
        self.assertEqual(result['status'],'prepared');self.assertNotIn('documents',result['result'])


if __name__=='__main__':unittest.main()
