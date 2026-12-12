"""Run-local Files bridge tests. No server, provider or SDK process is needed."""
from concurrent.futures import ThreadPoolExecutor
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import Mock, patch
import urllib.error

from slopekg.DSHscan.gateway import AgentGateway
from tests.test_agent_files import upload_body
from tests.test_agent_recognition import profile


def response(**data):
    return io.BytesIO(json.dumps(data).encode())


def receipt(file_id, expires=4600, **extra):
    return response(id=file_id, object='file', bytes=5, created_at=1000,
                    expires_at=expires, purpose='user_data', filename='page.png', **extra)


def request(bridge, method='POST', file_id='', data=b'image', name=b'p1.png', reply_error=None):
    body = upload_body().replace(b'\r\nimage\r\n', b'\r\n' + data + b'\r\n').replace(b'p1.png', name)
    handler = Mock(command=method, path='/files' + ('/' + file_id if file_id else ''),
                   rfile=io.BytesIO(body), headers={'Content-Length': str(len(body)),
                   'Content-Type': 'multipart/form-data; boundary=test'})
    handler.reply_json.side_effect = reply_error
    bridge.handle(handler)
    return handler


def result(handler):
    handler.reject.assert_not_called()
    handler.reply_json.assert_called_once()
    return handler.reply_json.call_args.args[1]


class AgentFileReuseTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.clock = patch('slopekg.DSHscan.files.time.time', return_value=1000)
        self.now = self.clock.start()
        self.addCleanup(self.clock.stop)

    def bridge(self, responses, name='job'):
        transport = Mock(side_effect=responses)
        gateway = AgentGateway(profile(), self.root, self.root/name, transport=transport)
        gateway._key = 'synthetic-key'
        return gateway.files

    def test_hash_is_local_to_one_gateway_and_ignores_multipart_filename(self):
        bridge = self.bridge([receipt('file-a', unexpected='synthetic-key'), receipt('file-b')])
        first = result(request(bridge))
        self.assertEqual(result(request(bridge, name=b'other.png')), first)
        self.assertEqual(result(request(bridge, data=b'other'))['id'], 'file-b')
        self.assertEqual(bridge.gateway.transport.call_count, 2)
        self.assertNotIn('sha256', first)
        self.assertEqual(bridge.stats()['cache_hits'], 1)
        other = self.bridge([receipt('file-c')], 'other')
        self.assertEqual(result(request(other))['id'], 'file-c')
        request(other, 'DELETE', 'file-a').reject.assert_called_once()
        self.assertEqual(other.gateway.transport.call_count, 1)
        audit = (self.root/'job/files.json').read_text(encoding='utf-8')
        self.assertNotIn('synthetic-key', audit)
        self.assertEqual(json.loads(audit)['stats'], bridge.stats())

    def test_provider_expiry_refresh_margin_invalidation_and_delete(self):
        bridge = self.bridge([receipt('file-a', 1600), receipt('file-b'), receipt('file-c'),
                              response(id='file-c', deleted=True), receipt('file-d')])
        self.assertEqual(result(request(bridge))['id'], 'file-a')
        self.now.return_value = 1299
        self.assertEqual(result(request(bridge))['id'], 'file-a')
        self.now.return_value = 1300
        self.assertEqual(result(request(bridge))['id'], 'file-b')
        bridge.invalidate('file-b')
        self.assertEqual(result(request(bridge))['id'], 'file-c')
        bridge.invalidate('file-b')  # stale rejection must not evict the new mapping
        self.assertEqual(result(request(bridge))['id'], 'file-c')
        result(request(bridge, 'DELETE', 'file-c'))
        self.assertEqual(result(request(bridge))['id'], 'file-d')
        self.assertEqual(bridge.stats()['reuploads'], 3)

    def test_live_receipt_shortens_cache_lifetime_and_invalid_get_drops_it(self):
        bridge = self.bridge([receipt('file-a'), receipt('file-a', 1300), receipt('file-b'),
                              receipt('file-other'), receipt('file-c')])
        result(request(bridge))
        result(request(bridge, 'GET', 'file-a'))
        self.assertEqual(result(request(bridge))['id'], 'file-b')
        request(bridge, 'GET', 'file-b').reject.assert_called_once()
        self.assertIsNone(bridge.inline_error())
        self.assertEqual(result(request(bridge))['id'], 'file-c')

    def test_delete_disables_reuse_before_upstream_confirmation(self):
        started, release = threading.Event(), threading.Event()

        def transport(req, timeout):
            if req.method == 'DELETE':
                started.set()
                self.assertTrue(release.wait(5))
                return response(id='file-a', deleted=True)
            return receipt('file-b' if started.is_set() else 'file-a')

        bridge = self.bridge(transport)
        result(request(bridge))
        with ThreadPoolExecutor(max_workers=1) as pool:
            delete = pool.submit(request, bridge, 'DELETE', 'file-a')
            try:
                self.assertTrue(started.wait(2))
                self.assertEqual(result(request(bridge))['id'], 'file-b')
            finally:
                release.set()
            result(delete.result(3))
        self.assertEqual(result(request(bridge))['id'], 'file-b')
        self.assertEqual(bridge.gateway.transport.call_count, 3)

    def test_invalid_response_is_owned_but_never_reused_or_listed(self):
        bridge = self.bridge([response(id='file-malformed'), receipt('file-stale', 1500), receipt('file-ok')])
        request(bridge).reject.assert_called_once()
        self.assertTrue(bridge.inline_error())
        self.assertIn('file-malformed', bridge.files)
        self.now.return_value = 1500
        request(bridge).reject.assert_called_once()
        self.assertIn('file-stale', bridge.files)
        self.assertEqual(result(request(bridge, 'GET'))['data'], [])
        self.assertEqual(result(request(bridge))['id'], 'file-ok')
        self.assertIsNone(bridge.inline_error())

    def test_duplicate_provider_id_never_rebinds_another_image(self):
        bridge = self.bridge([receipt('file-shared'), receipt('file-shared'), receipt('file-new')])
        result(request(bridge))
        original = bridge.files['file-shared']['sha256']
        request(bridge, data=b'other').reject.assert_called_once()
        self.assertEqual(bridge.files['file-shared']['sha256'], original)
        self.assertEqual(result(request(bridge, 'GET'))['data'], [])
        self.assertEqual(result(request(bridge))['id'], 'file-new')
        handler = Mock()
        audit = {'number': 1}
        bridge.gateway.forward(handler, {'messages': [{'content': [
            {'type': 'file', 'file_id': 'file-shared'}]}]}, audit)
        handler.reject.assert_called_once()
        self.assertEqual(audit['status'], 'local_rejection')
        self.assertFalse(audit.get('image_hashes'))
        self.assertEqual(bridge.gateway.transport.call_count, 3)

    def test_only_explicitly_rejected_file_is_invalidated(self):
        for detail, expected in [('invalid request parameter', 'file-a'),
                                 ('file-a was not found', 'file-new')]:
            with self.subTest(detail=detail):
                error = urllib.error.HTTPError('https://example.invalid', 400, 'bad request', {},
                    response(error={'message': detail}))
                bridge = self.bridge([receipt('file-a'), receipt('file-a-more'), error, receipt('file-new')])
                result(request(bridge))
                result(request(bridge, data=b'other'))
                audit = {'number': 1}
                bridge.gateway.forward(Mock(), {'messages': [{'content': [
                    {'type': 'file', 'file_id': k} for k in ('file-a', 'file-a-more')]}]}, audit)
                self.assertEqual(audit['status'], 'http_error')
                self.assertEqual(result(request(bridge))['id'], expected)
                self.assertEqual(result(request(bridge, data=b'other'))['id'], 'file-a-more')

    def test_query_delete_and_cleanup_errors_are_not_upload_failures(self):
        failed = urllib.error.HTTPError('https://example.invalid', 404, 'missing', {},
                                        io.BytesIO(b'{"error":{"message":"synthetic-key"}}'))
        bridge = self.bridge([receipt('file-a'), failed, receipt('file-b'), TimeoutError(),
                              receipt('file-c'), TimeoutError(), TimeoutError()])
        result(request(bridge))
        request(bridge, 'GET', 'file-a').reject.assert_called_once()
        self.assertIsNone(bridge.inline_error())
        self.assertEqual(result(request(bridge))['id'], 'file-b')
        request(bridge, 'DELETE', 'file-b').reject.assert_called_once()
        self.assertIsNone(bridge.inline_error())
        self.assertEqual(result(request(bridge))['id'], 'file-c')
        bridge.close()
        self.assertIsNone(bridge.inline_error())
        self.assertEqual(bridge.files['file-b']['cleanup'], 'expiry_pending')
        audit = json.loads((self.root/'job/files.json').read_text(encoding='utf-8'))
        self.assertEqual(set(audit['operation_errors']), {'GET', 'DELETE', 'cleanup'})
        self.assertNotIn('synthetic-key', json.dumps(audit))
        self.assertEqual(audit['stats']['stages']['cleanup']['count'], 2)

    def test_concurrent_duplicate_waits_for_one_upload_even_on_failure(self):
        for succeeds in (True, False):
            started, waiting, release = threading.Event(), threading.Event(), threading.Event()

            def transport(req, timeout):
                started.set()
                self.assertTrue(release.wait(5))
                if not succeeds:
                    raise TimeoutError()
                return receipt('file-a')

            bridge = self.bridge(transport)
            wait = bridge._idle.wait_for

            def observed_wait(*args, **kwargs):
                waiting.set()
                return wait(*args, **kwargs)

            with self.subTest(succeeds=succeeds), patch.object(bridge._idle, 'wait_for', observed_wait), \
                    ThreadPoolExecutor(max_workers=2) as pool:
                first = pool.submit(request, bridge)
                try:
                    self.assertTrue(started.wait(2))
                    second = pool.submit(request, bridge)
                    self.assertTrue(waiting.wait(2))
                finally:
                    release.set()
                for handler in (first.result(3), second.result(3)):
                    if succeeds:
                        self.assertEqual(result(handler)['id'], 'file-a')
                    else:
                        handler.reject.assert_called_once()
                self.assertEqual(bridge.gateway.transport.call_count, 1)
                self.assertEqual(bridge.stats()['stages']['wait']['count'], 1)
                self.assertEqual(bool(bridge.inline_error()), not succeeds)

    def test_cleanup_skips_expired_and_separates_unconfirmed_deletions(self):
        bridge = self.bridge([receipt('file-expired', 1500), receipt('file-live'), TimeoutError()])
        result(request(bridge))
        result(request(bridge, data=b'other'))
        self.now.return_value = 1500
        bridge.close()
        self.assertEqual([c.args[0].method for c in bridge.gateway.transport.call_args_list],
                         ['POST', 'POST', 'DELETE'])
        self.assertTrue(bridge.gateway.transport.call_args.args[0].full_url.endswith('/files/file-live'))
        self.assertEqual(bridge.files['file-expired']['cleanup'], 'expired')
        self.assertEqual(bridge.files['file-live']['cleanup'], 'expiry_pending')
        audit = json.loads((self.root/'job/files.json').read_text(encoding='utf-8'))
        self.assertEqual(audit['stats']['cleanup'], {'expired': 1, 'expiry_pending': 1})
        self.assertIsNone(bridge.inline_error())

    def test_cleanup_deadline_does_not_join_a_stalled_delete_or_accept_late_results(self):
        started, release = threading.Event(), threading.Event()
        workers = []

        def transport(req, timeout):
            if req.method == 'POST':
                return receipt('file-a')
            workers.append(threading.current_thread())
            started.set()
            release.wait(5)
            return response(id='file-a', deleted=True)

        bridge = self.bridge(transport)
        result(request(bridge))
        with patch('slopekg.DSHscan.files.CLEANUP_BUDGET_SECONDS', 0.2), ThreadPoolExecutor(1) as pool:
            close = pool.submit(bridge.close)
            try:
                self.assertTrue(started.wait(1))
                close.result(timeout=2)
                self.assertEqual(bridge.files['file-a']['cleanup'], 'expiry_pending')
                audit = (self.root/'job/files.json').read_bytes()
                self.assertEqual(json.loads(audit)['operation_errors']['cleanup'], 'TimeoutError')
            finally:
                release.set()
        workers[0].join(2)
        self.assertFalse(workers[0].is_alive())
        self.assertEqual(bridge.files['file-a']['cleanup'], 'expiry_pending')
        self.assertEqual((self.root/'job/files.json').read_bytes(), audit)

    def test_retry_timing_and_lost_local_reply(self):
        bridge = self.bridge([ConnectionResetError(), receipt('file-retried')])
        with patch('slopekg.DSHscan.files.time.sleep'):
            request(bridge, reply_error=ConnectionAbortedError())
        self.assertTrue(bridge.inline_error())
        self.assertEqual(result(request(bridge))['id'], 'file-retried')
        self.assertIsNone(bridge.inline_error())
        stats = bridge.stats()
        self.assertEqual((stats['reuploads'], stats['transport_retries'], stats['cache_hits']), (1, 1, 1))
        self.assertEqual(stats['stages']['post']['count'], 2)
        self.assertGreaterEqual(stats['stages']['resolve']['elapsed_ms'], 0)
        self.assertNotIn('file-retried', json.dumps(stats))
