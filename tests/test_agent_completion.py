"""Recognition completion is an SDK outcome, not just valid files and HTTP receipts."""
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

from slopekg.DSHscan.gateway import AgentGateway, dump
from slopekg.DSHscan.pipeline import AgentPipeline, sha
from tests.support import workspace_paths
from tests import test_agent_recognition as fixtures


class CompletionContracts(unittest.TestCase):
    def run_fixture(self, receipt, *, code=0, stopped=False, incomplete=False, rejections=(), preflight=False,
                    output_edit=None, launch_error=None):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            paths = workspace_paths(root)
            dump(root/'profile.json', fixtures.profile().__dict__)
            (root/'node').touch(); (root/'modules').mkdir()
            dump(root/'.private/agent-runtime/runtime.json', {'node': str(root/'node'), 'modules': str(root/'modules')})

            def prepare(workspace, **kwargs):
                cache = workspace.parent/'control/dsh-home/attachments/v1/synthetic-image'
                cache.parent.mkdir(parents=True)
                cache.write_bytes(b'synthetic temporary image')
                manifest, _ = fixtures.AgentContracts().fixture(workspace)
                image = workspace/'inputs/p2.png'
                image.parent.mkdir(); image.write_bytes(b'synthetic page')
                doc = manifest['documents'][0]
                doc.update(original_filename='test.pdf', original_source_sha256=sha(image), original_page_count=2)
                doc['files'][0]['sha256'] = sha(image)
                manifest['workflow'] = 'recognition_to_library'
                dump(workspace/'outputs/figures.json', {'figures': []})
                dump(workspace/'manifest.json', manifest)
                if output_edit: output_edit(workspace)
                return manifest

            class Gateway:
                url = 'http://127.0.0.1:1'
                secret = 'test-local-token'
                receipts = [{'status': 'incomplete' if incomplete else 'complete'}]
                local_rejections = list(rejections)
                def __enter__(self): return self
                def __exit__(self, *_): pass
                def usage(self): return {'requests': 1, 'incomplete_requests': int(incomplete)}

            class Process:
                returncode = code
                stdout = io.BytesIO(b'{"status":"idle"}\n')
                def __init__(self, args, **kwargs):
                    if launch_error: raise launch_error
                    spec = json.loads(Path(args[2]).read_text(encoding='utf-8'))
                    control = Path(spec['control_dir'])
                    if receipt is not None:
                        value = dict(receipt)
                        value.setdefault('schema_version', 1)
                        value.setdefault('session_id', spec['session_id'])
                        dump(control/'sdk-completion.json', value)
                    if stopped: dump(control/'stop.request.json', {})
                    dump(control/'exchanges/receipts.json', [{**Gateway.receipts[0], 'number':1,
                        'finished_at':'2026-12-11T10:00:01Z','image_hashes':['page']}])
                    (control/'tool_calls.jsonl').write_text(json.dumps({'tool': 'view_image', 'status': 'ok',
                        'full_page':True,'image_sha256':'page','time':'2026-12-11T10:00:00Z',
                        'args': {'path': 'inputs/p2.png'}})+'\n', encoding='utf-8')
                def poll(self): return self.returncode
                def wait(self, **kwargs): return self.returncode

            with patch.object(AgentPipeline, '_prepare', side_effect=prepare), \
                 patch('slopekg.DSHscan.pipeline.AgentGateway', return_value=Gateway()), \
                 patch('slopekg.DSHscan.pipeline.subprocess.Popen', Process):
                result = AgentPipeline(paths, root/'profile.json').run(input_pack=root, preflight_only=preflight)
            saved = json.loads((Path(result['run_directory'])/'run.json').read_text(encoding='utf-8'))
            self.assertEqual(saved['processing_status'], result['processing_status'])
            self.assertTrue((Path(result['run_directory'])/'workspace/outputs/facts.jsonl').is_file())
            self.assertEqual(result['cache_cleanup']['status'], 'complete')
            self.assertFalse((Path(result['run_directory'])/'control/dsh-home/attachments').exists())
            return result

    def test_zero_exit_and_structurally_valid_candidates_do_not_override_turn_error(self):
        result = self.run_fixture({'status': 'failed', 'code': 'turn_error',
            'message': '识别会话异常结束，已有候选保留待继续核对。',
            'turns': [{'reason': {'kind': 'error', 'error': {'code': 'INVALID_REQUEST'}}}]})
        self.assertEqual(result['processing_status'], 'partial')
        self.assertEqual(result['documents'][0]['status'], 'partial')
        self.assertEqual(result['summary']['facts'], 1)
        self.assertEqual(result['documents'][0]['facts'][0]['status'], 'ok')
        self.assertNotEqual(result['processing_status'], 'completed')
        self.assertTrue(any('识别会话' in error for error in result['errors']))

    def test_missing_or_untrusted_completion_receipt_fails_closed(self):
        for receipt in [None, {}, {'status': 'running'}, {'status': 'completed', 'session_id': 'other'},
                        {'status': 'completed', 'schema_version': 99}]:
            with self.subTest(receipt=receipt):
                result = self.run_fixture(receipt)
                self.assertEqual(result['processing_status'], 'partial')
                self.assertEqual(result['summary']['facts'], 1)

    def test_normal_completion_remains_completed(self):
        result = self.run_fixture({'status': 'completed'})
        self.assertEqual(result['processing_status'], 'completed')
        self.assertEqual(result['errors'], [])
        self.assertEqual(result['summary']['facts'], 1)

    def test_last_complete_page_is_checkpointed_even_if_turn_stopped_before_check(self):
        def save_coverage(workspace):
            dump(workspace/'outputs/coverage.json',{'pages':[{'document_id':'d','physical_page':2,
                'status':'complete','image_viewed':True,'remaining':[]}]})
        result = self.run_fixture({'status':'failed'},code=1,output_edit=save_coverage)
        self.assertEqual(result['processing_status'],'partial')
        self.assertEqual(result['summary']['checkpoint_pages'],1)
        result = self.run_fixture({'status':'failed'},code=1,output_edit=save_coverage,incomplete=True)
        self.assertEqual(result['summary']['checkpoint_pages'],0)

    def test_local_budget_rejection_overrides_a_success_receipt_without_charging(self):
        result = self.run_fixture({'status': 'completed'}, rejections=[{'code': 'generation_call_limit', 'limit': 1}])
        self.assertEqual(result['processing_status'], 'partial')
        self.assertTrue(any('次数上限' in error for error in result['errors']))
        self.assertEqual(result['summary']['calls'], 1)
        self.assertEqual(result['usage']['requests'], 1)

    def test_cancelled_does_not_become_partial(self):
        result = self.run_fixture({'status': 'failed'}, code=1, stopped=True)
        self.assertEqual(result['processing_status'], 'cancelled')
        self.assertEqual(result['summary']['facts'], 1)
        self.assertEqual(result['documents'][0]['status'], 'cancelled')
        self.assertEqual(result['documents'][0]['facts'][0]['status'], 'ok')
        self.assertNotEqual(result['processing_status'], 'completed')

    def test_sdk_user_abort_is_cancelled_even_without_stop_file(self):
        result = self.run_fixture({'status': 'cancelled', 'code': 'cancelled'})
        self.assertEqual(result['processing_status'], 'cancelled')
        self.assertEqual(result['summary']['facts'], 1)

    def test_missing_report_still_publishes_retained_candidates_as_partial(self):
        result = self.run_fixture({'status': 'completed'},
            output_edit=lambda workspace: (workspace/'outputs/report.md').unlink())
        self.assertEqual(result['processing_status'], 'partial')
        self.assertEqual(result['summary']['facts'], 1)
        self.assertEqual(result['summary']['valid_facts'], 1)
        self.assertEqual(result['documents'][0]['facts'][0]['validation_status'], 'valid')
        self.assertTrue(any(d['artifact'] == 'report.md' for d in result['validation_diagnostics']))

    def test_timeout_preserves_candidates_and_never_becomes_completed(self):
        result = self.run_fixture(None, launch_error=TimeoutError('Synthetic wall-clock limit'))
        self.assertEqual(result['processing_status'], 'partial')
        self.assertEqual(result['summary']['facts'], 1)
        self.assertIn('Synthetic wall-clock limit', result['errors'])
        self.assertEqual(result['documents'][0]['facts'][0]['status'], 'ok')
        self.assertNotEqual(result['processing_status'], 'completed')

    def test_unknown_document_and_missing_model_status_remain_visible_but_quarantined(self):
        def edit(workspace):
            file = workspace/'outputs/facts.jsonl'
            fact = json.loads(file.read_text(encoding='utf-8'))
            fact['document_id'] = 'not-a-selected-document'
            del fact['status']
            file.write_text(json.dumps(fact), encoding='utf-8')
        result = self.run_fixture({'status': 'completed'}, output_edit=edit)
        self.assertEqual(result['processing_status'], 'partial')
        self.assertEqual(result['summary']['facts'], 1)
        self.assertEqual(result['summary']['quarantined_facts'], 1)
        self.assertEqual(result['documents'][0]['facts'], [])
        self.assertEqual(result['unassigned_facts'][0]['id'], 'f')
        self.assertNotIn('status', result['unassigned_facts'][0])

    def test_provider_truncation_still_rejects_completed_turn(self):
        result = self.run_fixture({'status': 'completed'}, incomplete=True)
        self.assertEqual(result['processing_status'], 'partial')
        self.assertTrue(any('incomplete' in error for error in result['errors']))

    def test_preflight_requires_no_turn_completion(self):
        result = self.run_fixture(None, preflight=True)
        self.assertEqual(result['processing_status'], 'ready')

    def test_gateway_budget_rejection_has_separate_nonbillable_receipt(self):
        with TemporaryDirectory() as folder:
            sent = []
            def transport(request, timeout):
                sent.append(request)
                stream = io.BytesIO(b'data: {"choices":[{"finish_reason":"tool_calls"}],"usage":{"total_tokens":12}}\n\ndata: [DONE]\n\n')
                stream.status = 200
                return stream
            audit = Path(folder)/'audit'
            with patch('slopekg.DSHscan.gateway.CompatibleVisionClient._key', return_value='synthetic-key'):
                with AgentGateway(fixtures.profile(), Path(folder), audit, max_calls=1, transport=transport) as gateway:
                    def request():
                        req = urllib.request.Request(gateway.url+'/chat/completions',
                            data=b'{"model":"deepseek-flash"}', headers={'Authorization': 'Bearer '+gateway.secret})
                        return urllib.request.urlopen(req, timeout=5).read()
                    request()
                    with self.assertRaises(urllib.error.HTTPError) as caught: request()
                    body = json.loads(caught.exception.read())
                    caught.exception.close()
                    self.assertEqual(body['error']['code'], 'generation_call_limit')
                    self.assertEqual(len(gateway.receipts), 1)
                    self.assertEqual(gateway.usage()['requests'], 1)
                    self.assertEqual(gateway.usage()['incomplete_requests'], 0)
                    self.assertEqual(gateway.usage()['total_tokens'], 12)
                    self.assertEqual(len(sent), 1)
                    self.assertEqual(gateway.local_rejections[0]['code'], 'generation_call_limit')
            evidence = json.loads((audit/'local-rejections.json').read_text(encoding='utf-8'))
            self.assertEqual(evidence[0]['sent_to_provider'], False)
            self.assertEqual(evidence[0]['limit'], 1)


if __name__ == '__main__': unittest.main()
