"""Files ownership, failure visibility and request-size guards at the HTTP boundary."""
import io
import json
import threading
import time
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
import urllib.error
import urllib.request

from slopekg.DSHscan.gateway import AgentGateway
from tests.test_agent_recognition import profile


def upload_body():
    fields = {'purpose':'user_data','expires_after[anchor]':'created_at','expires_after[seconds]':'3600'}
    body = ''.join(f'--test\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n' for k,v in fields.items())
    return (body + '--test\r\nContent-Disposition: form-data; name="file"; filename="p1.png"\r\n'
            'Content-Type: image/png\r\n\r\nimage\r\n--test--\r\n').encode()


class AgentFilesTests(unittest.TestCase):
    def test_public_gateway_uses_system_route_and_private_endpoints_stay_direct(self):
        from slopekg.models.model_client import NoRedirect
        proxy = {'https':'http://127.0.0.1:9999'}
        with TemporaryDirectory() as td, patch('urllib.request.getproxies',return_value=proxy), \
             patch('socket.getaddrinfo',return_value=[(2,1,6,'',('8.8.8.8',443))]) as dns:
            for endpoint, private, expected in [
                ('https://api.deepseek.com', False, proxy),
                ('https://test.example.com/v1', False, proxy),
                ('http://vpn.invalid/v1', True, {}),
                ('https://vpn.invalid/v1', True, {}),
                ('https://127.0.0.1/v1', False, {}),
                ('https://192.168.0.4/v1', False, {}),
                ('https://localhost/v1', False, {}),
            ]:
                with self.subTest(endpoint=endpoint):
                    selected=replace(profile(),base_url=endpoint,credential_endpoint=endpoint,
                                     allow_private_http=private)
                    gateway=AgentGateway(selected,Path(td),Path(td))
                    handlers=gateway.transport.__self__.handlers
                    self.assertTrue(any(isinstance(h,NoRedirect) for h in handlers))
                    self.assertEqual(next((h.proxies for h in handlers if isinstance(h,urllib.request.ProxyHandler)),{}),expected)
            for addresses in (['10.1.1.8'],['8.8.8.8','fd00::5'],[]):
                with self.subTest(addresses=addresses):
                    dns.return_value=[(2,1,6,'',(ip,443)) for ip in addresses]
                    endpoint='https://company.example.com/v1'
                    gateway=AgentGateway(replace(profile(),base_url=endpoint,credential_endpoint=endpoint),Path(td),Path(td))
                    self.assertFalse(any(isinstance(h,urllib.request.ProxyHandler) and h.proxies
                                         for h in gateway.transport.__self__.handlers))

    def test_private_files_validate_destination_before_every_request(self):
        from slopekg.models.model_client import ModelError
        endpoint='http://vpn.invalid/v1'
        selected=replace(profile(),base_url=endpoint,credential_endpoint=endpoint,allow_private_http=True)
        transport=Mock()
        with TemporaryDirectory() as td, patch('socket.getaddrinfo',return_value=[(2,1,6,'',('8.8.8.8',80))]):
            gateway=AgentGateway(selected,Path(td),Path(td),transport=transport)
            gateway._key='test'
            for method in ('POST','GET','DELETE'):
                with self.assertRaises(ModelError):
                    gateway.files.call(method,'/files')
            handler=self.upload_handler()
            gateway.files.handle(handler)
            handler.reject.assert_called_once()
            transport.assert_not_called()

    def test_rejected_cleanup_redirect_is_expiry_pending(self):
        from slopekg.models.model_client import ModelError
        transport=Mock(side_effect=[self.provider_file(),ModelError('Model endpoint redirect refused')])
        with TemporaryDirectory() as td:
            gateway=AgentGateway(profile(),Path(td),Path(td),transport=transport)
            gateway._key='test'
            gateway.files.handle(self.upload_handler())
            gateway.__exit__()
            self.assertIsNone(gateway._key)
            self.assertEqual(gateway.files.files['file-test']['cleanup'],'expiry_pending')

    @staticmethod
    def provider_file(file_id='file-test'):
        now = int(time.time())
        return io.BytesIO(json.dumps({'id':file_id,'object':'file','bytes':5,'created_at':now,
            'expires_at':now+3600,'purpose':'user_data','filename':'page.png'}).encode())

    @staticmethod
    def upload_handler():
        body = upload_body()
        return Mock(command='POST',path='/files',rfile=io.BytesIO(body),
            headers={'Content-Length':str(len(body)),'Content-Type':'multipart/form-data; boundary=test'})

    def test_transient_abort_retries_only_expiring_upload_with_same_bytes(self):
        transport = Mock(side_effect=[urllib.error.URLError(ConnectionAbortedError()), self.provider_file(),
            io.BytesIO(b'{"id":"file-test","deleted":true}')])
        with TemporaryDirectory() as td, patch('slopekg.DSHscan.gateway.CompatibleVisionClient._key',return_value='test'):
            with AgentGateway(profile(),Path(td),Path(td),transport=transport) as gateway:
                response = self.request(gateway,'/files','POST',upload_body(),'multipart/form-data; boundary=test')
                self.assertEqual(json.loads(response)['id'],'file-test')
                self.assertIsNone(gateway.files.last_error)
                self.assertEqual([c.args[0].data for c in transport.call_args_list],[upload_body()]*2)
                self.assertEqual(gateway.receipts,[])
            audit = json.loads((Path(td)/'files.json').read_text(encoding='utf-8'))
            self.assertEqual(audit['retries'][0]['reason'],'ConnectionAbortedError')
            self.assertEqual(audit['files'][0]['cleanup'],'deleted')
            self.assertGreaterEqual(audit['files'][0]['upload_elapsed_ms'],0)

    def test_failed_image_is_cleared_only_after_same_content_is_delivered(self):
        transport = Mock(side_effect=[ConnectionResetError(),ConnectionAbortedError(),
                                      self.provider_file('file-other'), self.provider_file()])
        with TemporaryDirectory() as td:
            gateway = AgentGateway(profile(),Path(td),Path(td),transport=transport)
            gateway._key='test'
            first = self.upload_handler()
            gateway.files.handle(first)
            self.assertEqual(transport.call_count,2)
            first.reject.assert_called_once()
            self.assertIn('ConnectionAbortedError',gateway.files.last_error)
            other = self.upload_handler()
            other.rfile=io.BytesIO(upload_body().replace(b'\r\nimage\r\n',b'\r\nother\r\n'))
            gateway.files.handle(other)
            self.assertIsNotNone(gateway.files.last_error)
            gateway.files.handle(self.upload_handler())
            self.assertIsNone(gateway.files.last_error)

    def test_late_reply_does_not_repeat_post_or_write_to_closed_socket(self):
        transport = Mock(side_effect=[self.provider_file(),io.BytesIO(b'{"id":"file-test","deleted":true}')])
        with TemporaryDirectory() as td:
            gateway = AgentGateway(profile(),Path(td),Path(td),transport=transport)
            gateway._key='test'
            handler = self.upload_handler()
            handler.reply_json.side_effect=ConnectionAbortedError()
            gateway.files.handle(handler)
            handler.reject.assert_not_called()
            self.assertIn('回执',gateway.files.last_error)
            gateway.files.close()
            self.assertEqual([c.args[0].method for c in transport.call_args_list],['POST','DELETE'])
            self.assertEqual(gateway.files.files['file-test']['cleanup'],'deleted')

    def test_unusable_response_or_broken_error_body_cannot_enable_inline_fallback(self):
        class BrokenBody(io.BytesIO):
            def read(self, *args):
                raise ConnectionResetError()

        incomplete = json.loads(self.provider_file().read())
        del incomplete['filename']
        for issue in (io.BytesIO(json.dumps(incomplete).encode()),
                      urllib.error.HTTPError('https://example.invalid',503,'busy',{},BrokenBody()),
                      TimeoutError()):
            with self.subTest(issue=type(issue).__name__), TemporaryDirectory() as td:
                transport = Mock(side_effect=[issue])
                gateway = AgentGateway(profile(),Path(td),Path(td),transport=transport)
                gateway._key='test'
                handler = self.upload_handler()
                gateway.files.handle(handler)
                handler.reject.assert_called_once()
                handler.reply_json.assert_not_called()
                self.assertTrue(gateway.files.inline_error())
                self.assertEqual(transport.call_count,1)
                if isinstance(issue,io.BytesIO):
                    self.assertIn('file-test',gateway.files.files)

    def test_in_flight_upload_blocks_inline_and_cleanup_waits_for_ownership(self):
        started, release = threading.Event(), threading.Event()
        def transport(req,timeout):
            if req.method == 'DELETE':
                return io.BytesIO(b'{"id":"file-test","deleted":true}')
            if req.full_url.endswith('/files'):
                started.set()
                release.wait(5)
                return self.provider_file()
            self.fail('Inline fallback must stay local')
        with TemporaryDirectory() as td, patch('slopekg.DSHscan.gateway.CompatibleVisionClient._key',return_value='test'):
            with AgentGateway(profile(),Path(td),Path(td),transport=transport) as gateway:
                worker = threading.Thread(target=gateway.files.handle,args=(self.upload_handler(),))
                worker.start()
                try:
                    self.assertTrue(started.wait(2))
                    payload={'model':'deepseek-flash','messages':[{'role':'user','content':[
                        {'type':'image_url','image_url':{'url':'data:image/png;base64,YQ=='}}]}]}
                    with self.assertRaises(urllib.error.HTTPError) as err:
                        self.request(gateway,'/chat/completions','POST',json.dumps(payload).encode())
                    self.assertEqual(err.exception.code,400)
                    closer = threading.Thread(target=gateway.files.close)
                    closer.start()
                    closer.join(0.1)
                    self.assertTrue(closer.is_alive())
                finally:
                    release.set()
                    worker.join(3)
                closer.join(3)
                self.assertEqual(gateway.files.files['file-test']['cleanup'],'deleted')

    def request(self, gateway, path, method='GET', data=None, content_type='application/json'):
        req = urllib.request.Request(gateway.url+path, data=data, method=method,
            headers={'Authorization':'Bearer '+gateway.secret,'Content-Type':content_type})
        with urllib.request.urlopen(req, timeout=5) as response:
            return response.read()

    def test_upload_reference_cleanup_and_other_job_isolation(self):
        calls = []
        def transport(req, timeout):
            calls.append((req.method, req.full_url))
            self.assertEqual(req.get_header('Authorization'), 'Bearer private-test-secret')
            if req.method == 'POST':
                now = int(time.time())
                value = {'id':'file-api-test','object':'file','bytes':5,'created_at':now,
                         'expires_at':now+3600,'filename':'p1.png','purpose':'user_data'}
            else:
                value = {'id':'file-api-test','object':'file','deleted':True}
            result=io.BytesIO(json.dumps(value).encode());result.status=200;return result
        with TemporaryDirectory() as td, patch('slopekg.DSHscan.gateway.CompatibleVisionClient._key',return_value='private-test-secret'):
            with AgentGateway(profile(),Path(td),Path(td),transport=transport) as gateway:
                value=json.loads(self.request(gateway,'/files','POST',upload_body(),'multipart/form-data; boundary=test'))
                self.assertEqual(value['id'],'file-api-test')
                self.assertEqual(len(json.loads(self.request(gateway,'/files'))['data']),1)
                with self.assertRaises(urllib.error.HTTPError) as error:
                    self.request(gateway,'/files/file-api-other','DELETE')
                self.assertEqual(error.exception.code,403)
            self.assertEqual(calls,[('POST','https://api.deepseek.com/files'),('DELETE','https://api.deepseek.com/files/file-api-test')])
            saved=json.loads((Path(td)/'files.json').read_text())
            self.assertEqual(saved['files'][0]['cleanup'],'deleted')
            self.assertNotIn('private-test-secret',json.dumps(saved))

    def test_expired_reference_is_rejected_before_generation_and_only_it_is_refreshed(self):
        transport=Mock(side_effect=[self.provider_file('file-old'),self.provider_file('file-live'),
            self.provider_file('file-new'),io.BytesIO(b'{"deleted":true,"id":"file-new"}'),
            io.BytesIO(b'{"deleted":true,"id":"file-live"}')])
        with TemporaryDirectory() as td, patch('slopekg.DSHscan.gateway.CompatibleVisionClient._key',return_value='test'):
            with AgentGateway(profile(),Path(td),Path(td),transport=transport) as gateway:
                def send(data):
                    return json.loads(self.request(gateway,'/files','POST',data,'multipart/form-data; boundary=test'))['id']
                other=upload_body().replace(b'\r\nimage\r\n',b'\r\nother\r\n')
                self.assertEqual(send(upload_body()),'file-old')
                self.assertEqual(send(other),'file-live')
                gateway.files.files['file-old']['expires_at']=int(time.time())-1
                payload={'model':gateway.profile.model,'messages':[{'content':[
                    {'type':'file','file_id':key} for key in ('file-old','file-live')]}]}
                with self.assertRaises(urllib.error.HTTPError) as exc:
                    self.request(gateway,'/chat/completions','POST',json.dumps(payload).encode())
                self.assertEqual(exc.exception.code,400)
                detail=json.loads(exc.exception.read())['error']['message']
                self.assertIn('file-old',detail)
                self.assertNotIn('file-live',detail)
                self.assertEqual(gateway.receipts,[])
                self.assertEqual(send(other),'file-live')
                self.assertEqual(send(upload_body()),'file-new')
                self.assertEqual(transport.call_count,3)

    def test_failed_upload_cannot_silently_fallback_and_error_is_retained(self):
        calls=[]
        def transport(req, timeout):
            calls.append(req.full_url)
            raise urllib.error.HTTPError(req.full_url,503,'unavailable',{},io.BytesIO(b'{"error":{"message":"storage unavailable"}}'))
        with TemporaryDirectory() as td, patch('slopekg.DSHscan.gateway.CompatibleVisionClient._key',return_value='private-test-secret'):
            with AgentGateway(profile(),Path(td),Path(td),transport=transport) as gateway:
                with self.assertRaises(urllib.error.HTTPError):
                    self.request(gateway,'/files','POST',upload_body(),'multipart/form-data; boundary=test')
                payload={'model':'deepseek-flash','messages':[{'role':'user','content':[
                    {'type':'image_url','image_url':{'url':'data:image/png;base64,YQ=='}}]}]}
                with self.assertRaises(urllib.error.HTTPError) as error:
                    self.request(gateway,'/chat/completions','POST',json.dumps(payload).encode())
                self.assertIn('storage unavailable',error.exception.read().decode())
                self.assertEqual(len(calls),1)
                self.assertEqual(gateway.receipts[0]['status'],'local_rejection')

    def test_upstream_error_preserves_diagnostic_and_redacts_key(self):
        def transport(req, timeout):
            raise urllib.error.HTTPError(req.full_url,413,'large',{},io.BytesIO(
                b'{"error":{"message":"too large private-test-secret"}}'))
        with TemporaryDirectory() as td, patch('slopekg.DSHscan.gateway.CompatibleVisionClient._key',return_value='private-test-secret'):
            with AgentGateway(profile(),Path(td),Path(td),transport=transport) as gateway:
                with self.assertRaises(urllib.error.HTTPError) as error:
                    self.request(gateway,'/chat/completions','POST',b'{"model":"deepseek-flash"}')
                diagnostic=error.exception.read().decode()
                self.assertIn('too large',diagnostic);self.assertNotIn('private-test-secret',diagnostic)
                self.assertEqual(gateway.receipts[0]['http_status'],413)
                self.assertGreater(gateway.receipts[0]['request_bytes'],0)

    def test_oversize_body_is_never_sent(self):
        with TemporaryDirectory() as td, patch('slopekg.DSHscan.gateway.CompatibleVisionClient._key',return_value='private-test-secret'):
            with AgentGateway(profile(),Path(td),Path(td),transport=lambda *a,**k:self.fail('must stay local')) as gateway:
                req=urllib.request.Request(gateway.url+'/chat/completions',method='POST',data=b'{}',
                    headers={'Authorization':'Bearer '+gateway.secret,'Content-Length':str(49*1024*1024)})
                with self.assertRaises(urllib.error.HTTPError) as error:
                    urllib.request.urlopen(req,timeout=5)
                self.assertEqual(error.exception.code,413)


if __name__ == '__main__': unittest.main()
