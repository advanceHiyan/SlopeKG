"""Exercise the real HTTP adapter against a tiny isolated business database."""
from tests.support import bind_fixture
import json
from http.server import ThreadingHTTPServer
from threading import Thread
from urllib.request import Request, build_opener, ProxyHandler
from urllib.parse import urlencode
from urllib.error import HTTPError
import unittest
from unittest.mock import patch
from slopekg import server
from slopekg.library import slope_library as lib
from tests import test_deletion
from slopekg.library import deletion


class DeletionHttpTests(unittest.TestCase):
    setUp=test_deletion.DeletionTests.setUp
    run_data=test_deletion.DeletionTests.run_data

    def test_pending_cleanup_returns_named_recovery_on_read_and_write(self):
        run=self.run_data()
        target=deletion.ref('task',run['run_id'],'agent')
        plan=deletion.preview(self.paths,target)
        with patch.object(deletion,'_remove',side_effect=PermissionError('[WinError 5] Access denied: C:\\private\\file')):
            result=deletion.execute(self.paths,{'target':target,'revision':plan['revision']})
        class Handler(server.SlopeKGHandler):
            def log_message(self,*args):pass
        with patch.object(server,'PATHS',self.paths):
            http=ThreadingHTTPServer(('127.0.0.1',0),Handler)
            thread=Thread(target=http.serve_forever,daemon=True);thread.start()
            base='http://127.0.0.1:'+str(http.server_port)
            opener=build_opener(ProxyHandler({}))
            try:
                for endpoint,body in (('/api/slope-library',None),('/api/slope-library',b'{}'),('/api/slope-assessment/library-sources',None)):
                    req=Request(base+endpoint,data=body,headers={'Content-Type':'application/json'})
                    with self.assertRaises(HTTPError) as caught:opener.open(req)
                    self.assertEqual(caught.exception.code,409)
                    payload=json.load(caught.exception)
                    self.assertEqual(payload['error_type'],'cleanup_pending')
                    pending=payload['pending_cleanup'][0]
                    self.assertEqual(pending['id'],result['id'])
                    self.assertEqual(pending['label'],'sample.pdf')
                    self.assertIn('/web/pdf-ingestion.html?',pending['url'])
                    self.assertNotIn('C:\\private',pending['reason'])
                    self.assertIn('C:\\private',pending['error'])
            finally:http.shutdown();thread.join(5);http.server_close()
        self.assertEqual(deletion.execute(self.paths,{'operation_id':result['id']})['status'],'complete')
        self.assertIsInstance(lib.catalog(self.paths),dict)

    def test_original_page_preview_is_in_memory_and_confined(self):
        class Handler(server.SlopeKGHandler):
            def log_message(self,*args):pass
        before={str(p) for p in self.paths.root.rglob('*')}
        with patch.object(server,'PATHS',self.paths):
            http=ThreadingHTTPServer(('127.0.0.1',0),Handler)
            thread=Thread(target=http.serve_forever,daemon=True);thread.start()
            opener=build_opener(ProxyHandler({}))
            base='http://127.0.0.1:'+str(http.server_port)+'/api/recognition/documents/preview?'
            try:
                with opener.open(base+urlencode({'source':'data/rawPDF/sample.pdf','page':1})) as response:
                    self.assertEqual(response.headers['X-PDF-Pages'],'1')
                    self.assertTrue(response.read().startswith(b'\x89PNG'))
                for source,page in [('data/rawPDF/sample.pdf',0),('data/rawPDF/sample.pdf',2),('../outside.pdf',1)]:
                    with self.assertRaises(HTTPError) as caught:opener.open(base+urlencode({'source':source,'page':page}))
                    self.assertEqual(caught.exception.code,400)
            finally:http.shutdown();thread.join(5);http.server_close()
        self.assertEqual({str(p) for p in self.paths.root.rglob('*')},before)

    def test_preview_block_release_delete_and_missing_artifact_over_http(self):
        run=self.run_data();receipt=lib.ingest(self.paths,run,explicit=True)
        binding=lib.catalog(self.paths)['unassigned'][0]
        slope=bind_fixture(self.paths,{'binding_id':binding['id'],'revision':binding['revision'],
            'name':'关联保护样例','actor':'tester','reason':'original checked','confirmed':True})['slope']
        class Handler(server.SlopeKGHandler):
            def log_message(self,*args):pass
        with patch.object(server,'PATHS',self.paths):
            http=ThreadingHTTPServer(('127.0.0.1',0),Handler)
            thread=Thread(target=http.serve_forever,daemon=True);thread.start()
            base='http://127.0.0.1:'+str(http.server_port);opener=build_opener(ProxyHandler({}))
            def request(path,body=None):
                req=Request(base+path,data=json.dumps(body).encode() if body is not None else None,
                    headers={'Content-Type':'application/json','Origin':base})
                with opener.open(req,timeout=10) as response:return json.load(response)
            try:
                items=request('/api/deletions/catalog')['items'];self.assertTrue(items)
                target={'kind':'task','id':run['run_id'],'route':'agent'}
                plan=request('/api/deletions/preview',{'target':target});self.assertFalse(plan['allowed'])
                source={'kind':'source','id':receipt['snapshots'][0]['id']}
                preview=request('/api/deletions/preview',{'target':source})
                self.assertEqual(request('/api/deletions',{'target':source,'revision':preview['revision']})['status'],'complete')
                preview=request('/api/deletions/preview',{'target':target})
                self.assertEqual(request('/api/deletions',{'target':target,'revision':preview['revision']})['status'],'complete')
                self.assertEqual([x['target']['kind'] for x in request('/api/deletions/catalog')['items']],['slope'])
                self.assertFalse(request('/api/agent-recognition/runs')['runs'])
                self.assertTrue(self.pdf.exists())
            finally:http.shutdown();thread.join(5);http.server_close()


if __name__=='__main__':unittest.main()
