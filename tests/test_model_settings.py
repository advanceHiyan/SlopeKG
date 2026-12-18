"""Task compatibility, credential scope, maximum budgets and honest OCR provenance."""
from dataclasses import asdict, replace
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

from slopekg.models.model_client import ModelProfile, ModelError
from slopekg.models.settings import TASKS, atomic, bindings, catalog, resolve, save
from slopekg.models.transport import open_generation
from slopekg.DSHscan.pipeline import validate_outputs, AgentPipeline
from tests.support import workspace_paths
from tests import test_agent_recognition


def fixture(root):
    root = Path(root)
    p = ModelProfile('Text', 'https://example.invalid/v1', 'text', 'https://example.invalid/v1',
        api_key_file='.secrets/text.txt',input_modalities=['text'],supports_tools=True)
    for name, profile in [('text',p),('vision',replace(p,name='Vision',input_modalities=['text','image'])),
                          ('ocr',replace(p,name='OCR',kind='ocr',supports_tools=False,input_modalities=['text','image']))]:
        atomic(root/f'config/models/{name}.json',asdict(profile))
    atomic(root/'config/model-settings.json',{k:'ocr' if k=='agent_ocr' else 'vision' if k in ('document','professional') else 'text' for k in TASKS})
    return p


class ModelSettingsTests(unittest.TestCase):
    def test_catalog_only_exposes_active_jobs_without_rewriting_saved_settings(self):
        with TemporaryDirectory() as td:
            fixture(td)
            path = Path(td) / 'config/model-settings.json'
            active = bindings(td)
            self.assertEqual(set(active), {'agent', 'agent_ocr', 'document', 'rules', 'professional'})
            atomic(path, {**active, 'retired_task': 'missing-model'})
            before = path.read_bytes()
            current = catalog(td)
            self.assertEqual(current['bindings'], active)
            self.assertEqual({row['id'] for row in current['tasks']}, set(active))
            self.assertEqual(path.read_bytes(), before)
            with self.assertRaisesRegex(ValueError, '未知任务'):
                resolve(td, 'retired_task')

    def test_task_save_rejects_ocr_in_llm_and_text_in_visual(self):
        with TemporaryDirectory() as td:
            p=fixture(td); original=bindings(td)
            for task,value in [('professional','text'),('agent','ocr'),('document','text'),('agent_ocr','text'),('rules','ocr')]:
                with self.assertRaises(ValueError): save(td,{'operation':'bindings','bindings':{**original,task:value}})
                self.assertEqual(bindings(td),original)
            self.assertEqual(resolve(td,'agent').model,'text')
            self.assertTrue(p.supports_tools)

    def test_save_key_never_returns_secret_or_key_path_and_endpoint_change_requires_key(self):
        with TemporaryDirectory() as td:
            fixture(td)
            result=save(td,{'operation':'model','id':'text','model':{'name':'Saved'},'api_key':'fake-fixture-secret'})
            serialized=json.dumps(result)
            self.assertNotIn('fake-fixture-secret',serialized)
            self.assertNotIn('api_key_file',serialized)
            self.assertEqual(resolve(td,'agent').name,'Saved')
            with self.assertRaisesRegex(ValueError,'重新填写'):
                save(td,{'operation':'model','id':'text','model':{'base_url':'https://new.invalid/v1'}})
            with self.assertRaisesRegex(ValueError,'仍用于'):
                save(td,{'operation':'model','id':'text','model':{'enabled':False}})
            with self.assertRaises(ValueError):save(td,{'operation':'model','id':'../escape','model':{}})
            frozen=resolve(td,'agent')
            save(td,{'operation':'model','id':'text','model':{'name':'Next'}})
            self.assertEqual(frozen.name,'Saved')

    def test_explicit_private_http_refuses_public_and_loopback_addresses(self):
        p=replace(fixture_profile(),base_url='http://vpn.invalid/v1',credential_endpoint='http://vpn.invalid/v1',allow_private_http=True)
        for ip,allowed in [('192.168.42.7',True),('8.8.8.8',False),('127.0.0.1',False)]:
            with patch('socket.getaddrinfo',return_value=[(2,1,6,'',(ip,80))]):
                if allowed:p.check_transport()
                else:
                    with self.assertRaises(ModelError):p.check_transport()

    def test_only_explicit_400_input_count_allows_budget_retry(self):
        p=replace(fixture_profile(),output_budget='server_remaining',context_window=8192,max_output_tokens=8192)
        request=urllib.request.Request(p.base_url+'/chat/completions',data=json.dumps({'max_tokens':8192}).encode())
        seen=[]
        def transport(req,timeout):
            seen.append(json.loads(req.data)['max_tokens'])
            if len(seen)==1:
                body=b'{"error":{"message":"This model maximum context length is 8192 tokens. Your messages resulted in 14 tokens."}}'
                raise urllib.error.HTTPError(req.full_url,400,'Bad Request',{},io.BytesIO(body))
            return io.BytesIO(b'{}')
        with open_generation(p,request,transport) as result:self.assertEqual(result.read(),b'{}')
        self.assertEqual(seen,[8192,8178])
        for code in [400,429,500]:
            with patch('urllib.request.urlopen',side_effect=urllib.error.HTTPError(request.full_url,code,'error',{},io.BytesIO(b'unknown'))) as mocked:
                with self.assertRaises(urllib.error.HTTPError):open_generation(p,request,mocked)
                self.assertEqual(mocked.call_count,1)

    def test_ocr_audit_does_not_claim_image_inspection_and_crop_cannot_cover_page(self):
        with TemporaryDirectory() as td:
            root=Path(td);manifest,_=test_agent_recognition.AgentContracts().fixture(root);manifest['reading_mode']='ocr'
            coverage={'pages':[{'document_id':'d','physical_page':2,'status':'complete','remaining':[],
                               'image_viewed':False,'reading_mode':'ocr'}]}
            atomic(root/'outputs/coverage.json',coverage)
            event={'tool':'read_page','status':'ok','reading_mode':'ocr','full_page':True,'args':{'path':'inputs/p2.png'}}
            checked=validate_outputs(root,manifest,[event])
            self.assertFalse(checked['errors']);self.assertEqual(checked['actual_image_pages'],0);self.assertEqual(checked['actual_ocr_pages'],1)
            self.assertTrue(validate_outputs(root,manifest,[{**event,'full_page':False}])['errors'])
            coverage['pages'][0]['image_viewed']=True;atomic(root/'outputs/coverage.json',coverage)
            self.assertTrue(validate_outputs(root,manifest,[event])['errors'])

    def test_text_prepare_freezes_ocr_contract_without_model_calls(self):
        import fitz
        with TemporaryDirectory() as td:
            root=Path(td);fixture(root);paths=workspace_paths(root)
            pdf=root/'fixture.pdf'
            with fitz.open() as doc:doc.new_page().insert_text((30,30),'TEST ONLY');doc.save(pdf)
            with patch('slopekg.DSHscan.pipeline.AgentGateway',side_effect=AssertionError('No inference in preparation')):
                result=AgentPipeline(paths,root/'config/models/text.json').run([pdf],prepare_only=True)
            manifest=json.loads((Path(result['run_directory'])/'workspace/manifest.json').read_text(encoding='utf-8'))
            self.assertEqual(result['processing_status'],'prepared');self.assertEqual(manifest['reading_mode'],'ocr')
            protocol=json.loads((Path(result['run_directory'])/'control/protocol.json').read_text(encoding='utf-8'))
            self.assertIn('纯文本模型',protocol['system_prompt']);self.assertIn('read_page',protocol['task_prompt'])


def fixture_profile():
    return ModelProfile('test','https://example.invalid','test','https://example.invalid',api_key_file='.secrets/test.txt',token_parameter='max_tokens')
