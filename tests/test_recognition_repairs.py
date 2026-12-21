"""Offline PDF geometry and model transport regressions."""
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

import fitz
from slopekg.document_scan.document_settings import DocumentSettings, VERSION
from slopekg.models.model_client import ModelProfile, CompatibleVisionClient, ModelError
from slopekg.models.model_limits import DEEPSEEK_MAX_OUTPUT_TOKENS, KIMI_CONTEXT_TOKENS
from slopekg.models.prompts import Document
from slopekg.basic_scan.parsers import PdfParser, GEOMETRY_VERSION
from slopekg.recognition.model_runtime import ModelRuntime
from slopekg.recognition.page_evidence import normalized_box


class GeometryRepairTests(unittest.TestCase):
    def test_all_pdf_rotations_keep_native_boxes_in_display_frame(self):
        for rotation in [0, 90, 180, 270]:
            with self.subTest(rotation=rotation), tempfile.TemporaryDirectory() as temp:
                root = Path(temp); source = root/'anonymous.pdf'
                pdf = fitz.open(); page = pdf.new_page(width=430, height=650)
                page.insert_text((35, 560), 'Unit Q7 pressure 4.25 kPa. Inspection evidence applies to this unit only.', fontsize=7)
                page.set_rotation(rotation); pdf.save(source); pdf.close()
                parsed = PdfParser(root).parse(source)
                self.assertEqual(parsed.documents[0]['geometry_version'], GEOMETRY_VERSION)
                self.assertEqual(parsed.pages[0]['rotation'], rotation)
                self.assertTrue(parsed.text_blocks)
                for block in parsed.text_blocks:
                    box = normalized_box(block, parsed.pages[0])
                    self.assertIsNotNone(box)
                    self.assertTrue(0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1, box)


class MaximumOutputTests(unittest.TestCase):
    def profile(self, base='https://api.deepseek.com', model='deepseek-flash'):
        return ModelProfile('test',base,model,base,api_key_file='.secrets/unused.txt',
                            token_parameter='max_tokens',max_output_tokens=4096)

    def response(self):
        return {'model':'offline','id':'offline','choices':[{'finish_reason':'stop',
                 'message':{'content':'{"ok":true}'}}],'usage':{'total_tokens':4}}

    def test_deepseek_cannot_be_silently_lowered_by_a_call_site(self):
        profile=replace(self.profile(),max_output_tokens=16384)
        self.assertEqual(profile.max_output_tokens,DEEPSEEK_MAX_OUTPUT_TOKENS)
        payloads=[]
        client=CompatibleVisionClient(profile,Path.cwd(),transport=lambda p:payloads.append(p) or self.response())
        _,receipt=client.complete(system='JSON only',prompt='test',images=[])
        self.assertEqual(payloads[0]['max_tokens'],393216)
        self.assertEqual(receipt['requested_max_output_tokens'],393216)

    def test_qwen_uses_its_own_supported_maximum(self):
        self.assertEqual(self.profile('https://test.maas.aliyuncs.com/compatible-mode/v1',
                                      'qwen3.8-max-0902').max_output_tokens,131072)

    def test_kimi_uses_remaining_context_after_its_token_counter(self):
        profile=replace(self.profile('https://api.moonshot.cn/v1','kimi-k3'),token_parameter='max_completion_tokens')
        payloads=[];counts=[]
        client=CompatibleVisionClient(profile,Path.cwd(),transport=lambda p:payloads.append(p) or self.response(),
            token_counter=lambda p:counts.append(p) or 137)
        _,receipt=client.complete(system='JSON only',prompt='test',images=[])
        self.assertEqual(payloads[0]['max_completion_tokens'],KIMI_CONTEXT_TOKENS-137)
        self.assertEqual(counts[0]['messages'],payloads[0]['messages'])
        self.assertEqual(receipt['input_token_count'],137)

    def test_bad_kimi_token_count_never_sends_generation(self):
        for count in [None,-1,KIMI_CONTEXT_TOKENS,True]:
            sent=[]
            client=CompatibleVisionClient(self.profile('https://api.moonshot.cn/v1','kimi-k3'),Path.cwd(),
                transport=lambda p:sent.append(p),token_counter=lambda p:count)
            with self.assertRaises(ModelError) as result:
                client.complete(system='JSON',prompt='test',images=[])
            self.assertFalse(result.exception.receipt['generation_request_sent'])
            self.assertEqual(sent,[])

    def test_output_length_receipt_stops_further_generation_without_retry(self):
        class Truncated:
            calls=0
            def identity(self): return {'model':'offline-truncated'}
            def complete(self,**kwargs):
                self.calls+=1
                raise ModelError('length',receipt={'id':'known-response','finish_reason':'length',
                    'usage':{'total_tokens':17},'failure_kind':'output_truncated'})
        with tempfile.TemporaryDirectory() as temp:
            model=Truncated()
            runtime=ModelRuntime(model,model,Path(temp),DocumentSettings(),version=VERSION,system=Document.SYSTEM)
            for number in [1,2]:
                with self.assertRaises(ModelError):
                    runtime.ask('read','JSON',{'part':number},[],lambda a:a)
            self.assertEqual(model.calls,1)
            self.assertEqual(runtime.transient_retries,0)
            self.assertEqual(runtime.receipts[0]['finish_reason'],'length')
