"""Files ownership, failure visibility and request-size guards at the HTTP boundary."""
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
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
                value = {'id':'file-api-test','object':'file','bytes':5,'created_at':1,
                         'expires_at':3601,'filename':'p1.png','purpose':'user_data'}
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
