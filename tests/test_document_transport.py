"""Offline document model transport, cache and failure handling."""
import json
from pathlib import Path
import tempfile
import urllib.error
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from slopekg.document_scan.document_settings import DocumentSettings, VERSION
from slopekg.models.model_client import CompatibleVisionClient, ImageInput, ModelError, ModelProfile, NoRedirect
from slopekg.models.prompts import Document
from slopekg.recognition.model_runtime import ModelRuntime
from slopekg.recognition.page_evidence import ContractError


class DocumentRuntimeTests(unittest.TestCase):
    def runtime(self, model, root, **options):
        return ModelRuntime(model, model, Path(root), DocumentSettings(**options),
                            version=VERSION, system=Document.SYSTEM, recover_invalid_answers=True)

    def test_invalid_answer_can_be_revalidated_without_sending_the_request_again(self):
        model = Mock()
        model.identity.return_value = {'name': 'offline'}
        model.complete.return_value = ({'ok': True}, {'usage': {}, 'finish_reason': 'stop'})

        def reject(_answer):
            raise ContractError('Synthetic invalid answer')

        with tempfile.TemporaryDirectory() as directory:
            args = ('document_extract', Document.EXTRACT, {}, [])
            with self.assertRaises(ModelError):
                self.runtime(model, directory).ask(*args, reject)
            cached = self.runtime(model, directory, allow_model_calls=False)
            self.assertEqual(cached.ask(*args, lambda answer: answer), {'ok': True})
            self.assertEqual((model.complete.call_count, cached.calls, cached.cache_hits), (1, 0, 1))
            self.assertTrue(cached.receipts[0]['revalidated_without_request'])

    def test_unknown_failures_do_not_leak_or_rebill_on_resume(self):
        model = Mock()
        model.identity.return_value = {'name': 'offline'}
        model.complete.side_effect = RuntimeError('private response body')
        with tempfile.TemporaryDirectory() as directory:
            for _ in range(2):
                with self.assertRaises(ModelError):
                    self.runtime(model, directory).ask('document_extract', Document.EXTRACT, {}, [], dict)
            self.assertEqual(model.complete.call_count, 1)
            for path in Path(directory).rglob('*.json'):
                self.assertNotIn('private response body', path.read_text(encoding='utf8'))

    def test_reader_preserves_last_request_for_review(self):
        reader, reviewer = Mock(), Mock()
        reader.identity.return_value = {'name': 'reader'}
        reviewer.identity.return_value = {'name': 'reviewer'}
        reader.complete.return_value = ({'step': 'read'}, {'usage': {}})
        reviewer.complete.return_value = ({'step': 'review'}, {'usage': {}})
        with tempfile.TemporaryDirectory() as directory:
            runtime = ModelRuntime(reader, reviewer, Path(directory), DocumentSettings(max_calls=2),
                                   version=VERSION, system=Document.SYSTEM, review_stages=('document_reconcile',))
            runtime.reserve_calls(1)
            self.assertEqual(runtime.ask('document_extract', Document.EXTRACT, {}, [], dict)['step'], 'read')
            with self.assertRaisesRegex(ModelError, 'budget'):
                runtime.ask('document_extract', Document.EXTRACT, {'page': 2}, [], dict)
            runtime.reserve_calls(0)
            self.assertEqual(runtime.ask('document_reconcile', Document.RECONCILE, {}, [], dict)['step'], 'review')
            self.assertEqual((reader.complete.call_count, reviewer.complete.call_count, runtime.calls), (1, 1, 2))


class ModelTransportTests(unittest.TestCase):
    def test_http_failure_has_a_receipt_and_never_retries_or_redirects(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); (root/".secrets").mkdir(); (root/".secrets/key.txt").write_text("offline-test-value")
            profile = ModelProfile("x","https://example.invalid/v1","m","https://example.invalid/v1",api_key_file=".secrets/key.txt")
            opener = Mock(); opener.open.side_effect = urllib.error.HTTPError("https://example.invalid",429,"limited",None,None)
            with patch("slopekg.models.model_client.urllib.request.build_opener",return_value=opener):
                with self.assertRaises(ModelError) as caught:
                    CompatibleVisionClient(profile,root).complete(system="",prompt="",images=[])
            self.assertEqual(caught.exception.receipt["http_status"],429)
            self.assertEqual(opener.open.call_count,1)
            with self.assertRaises(ModelError): NoRedirect().redirect_request(None,None,302,"",{},"https://elsewhere.invalid")

    def test_invalid_completed_json_retains_usage_for_billing_audit(self):
        profile = ModelProfile("x","https://example.invalid","m","https://example.invalid",api_key_file=".secrets/key.txt")
        client = CompatibleVisionClient(profile,Path.cwd(),lambda _: {"usage":{"total_tokens":42},
            "choices":[{"finish_reason":"stop","message":{"content":"broken json"}}]})
        with self.assertRaises(ModelError) as caught:
            client.complete(system="",prompt="",images=[])
        self.assertEqual(caught.exception.receipt["usage"]["total_tokens"],42)

    def test_provider_profiles_keep_their_distinct_thinking_and_token_controls(self):
        root = Path(__file__).resolve().parents[1]
        for provider in ("deepseek","deepseek-knowledge-max","qwen","kimi"):
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as directory:
                profile = ModelProfile.load(root / f"config/models/{provider}.json")
                captured = []
                def transport(payload):
                    captured.append(payload)
                    return {"model":profile.model,"choices":[{"finish_reason":"stop","message":{"content":"{}"}}]}
                image_path = Path(directory)/"image.png"; Image.new("RGB",(10,10)).save(image_path)
                client = CompatibleVisionClient(profile, Path(directory), transport,
                    token_counter=(lambda _:29) if provider=='kimi' else None)
                with patch.object(client,"_key",side_effect=AssertionError("Offline transport must not read keys")):
                    client.complete(system="rules",prompt="read",images=[ImageInput(image_path,"page=1",10,10)])
                payload = captured[0]
                self.assertEqual(payload[profile.token_parameter],
                    {'deepseek':393216,'deepseek-knowledge-max':393216,'qwen':131072,'kimi':1048576-29}[provider])
                self.assertEqual(payload.get("reasoning_effort"),"xhigh" if provider=="qwen" else "max")
                self.assertNotIn("api_key_file",json.dumps(payload))
                if provider in {"deepseek","deepseek-knowledge-max"}: self.assertEqual(payload["thinking"],{"type":"enabled"})
                if provider=="deepseek-knowledge-max": self.assertNotIn("temperature",payload)
                if provider=="qwen": self.assertTrue(payload["enable_thinking"])

    def test_incomplete_response_is_failure_and_profile_refuses_endpoint_mismatch(self):
        with self.assertRaises(ValueError):
            ModelProfile("x","https://example.invalid","m","https://different.invalid",api_key_file=".secrets/key.txt")
        profile = ModelProfile("x","https://example.invalid","m","https://example.invalid",api_key_file=".secrets/key.txt")
        client = CompatibleVisionClient(profile,Path.cwd(),lambda _: {"choices":[{"finish_reason":"length","message":{"content":"{}"}}]})
        with self.assertRaises(ModelError): client.complete(system="",prompt="",images=[])

    def test_key_source_never_falls_back_or_escapes_project(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            profile = ModelProfile("x","https://example.invalid","m","https://example.invalid",api_key_file=".secrets/missing.txt")
            with patch.dict("os.environ",{"DEEPSEEK_API_KEY":"other-account"}):
                with self.assertRaises(ModelError): CompatibleVisionClient(profile,root)._key()
            bad = ModelProfile("x","https://example.invalid","m","https://example.invalid",api_key_file="outside.txt")
            with self.assertRaises(ModelError): CompatibleVisionClient(bad,root)._key()
