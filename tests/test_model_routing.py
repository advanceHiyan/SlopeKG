"""Exercise urllib's real proxy and redirect handlers without any network I/O."""
import io
import json
from pathlib import Path
import socket
import unittest
from unittest.mock import Mock, patch
import urllib.error
import urllib.request
from urllib.response import addinfourl

from slopekg.DSHscan.gateway import AgentGateway, DOCUMENT_TOOLS
from slopekg.models.model_client import CompatibleVisionClient, ModelError, ModelProfile
from slopekg.models.transport import open_generation, read_page


def profile(endpoint='https://provider.example/v1', model='fixture', **options):
    return ModelProfile('fixture', endpoint, model, endpoint, api_key_file='.secrets/unused', **options)


def addresses(*ips):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', (ip, 443)) for ip in ips]


def response(payload, code=200, headers=None):
    data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    reply = addinfourl(io.BytesIO(data), headers or {}, '', code)
    reply.reason = 'fixture'
    return reply


class ModelRoutingTests(unittest.TestCase):
    def setUp(self):
        self.proxies = {'https': 'http://local:fixture@proxy.example:8080'}
        self.enterContext(patch('urllib.request.getproxies', return_value=self.proxies))
        self.enterContext(patch('urllib.request.proxy_bypass', side_effect=lambda host:
                               urllib.request.proxy_bypass_environment(host, self.proxies)))
        self.dns = self.enterContext(patch('socket.getaddrinfo', return_value=addresses('8.8.8.8')))
        self.enterContext(patch('socket.create_connection', side_effect=AssertionError('no network')))
        self.https = self.enterContext(patch('http.client.HTTPSConnection'))
        self.http = self.enterContext(patch('http.client.HTTPConnection'))
        self.enterContext(patch.object(CompatibleVisionClient, '_key', return_value='fixture-key'))
        self.https.return_value.getresponse.side_effect = lambda: response({
            'choices': [{'finish_reason': 'stop', 'message': {'content': '{}'}}]})

    def complete(self, selected):
        return CompatibleVisionClient(selected, Path.cwd()).complete(system='test', prompt='test', images=[])

    def assert_proxy(self, host, count=1):
        self.assertEqual(self.https.call_count, count)
        self.assertEqual([c.args[0] for c in self.https.call_args_list], ['proxy.example:8080'] * count)
        connection = self.https.return_value
        self.assertEqual(connection.set_tunnel.call_count, count)
        for call in connection.set_tunnel.call_args_list:
            self.assertEqual(call.args[0], host)
            self.assertEqual(set(call.kwargs['headers']), {'Proxy-Authorization'})
        for call in connection.request.call_args_list:
            self.assertEqual(call.args[3]['Authorization'], 'Bearer fixture-key')
            self.assertNotIn('Proxy-Authorization', call.args[3])

    def test_public_model_uses_system_https_route(self):
        self.complete(profile())
        self.assert_proxy('provider.example')

    def test_token_estimate_and_generation_use_same_policy(self):
        self.https.return_value.getresponse.side_effect = [
            response({'data': {'total_tokens': 100}}),
            response({'choices': [{'finish_reason': 'stop', 'message': {'content': '{}'}}]})]
        _, receipt = self.complete(profile('https://api.moonshot.cn/v1', model='kimi-k3'))
        self.assertEqual(receipt['token_count_requests'], 1)
        self.assert_proxy('api.moonshot.cn', 2)

    def test_ocr_uses_its_own_public_profile(self):
        read_page(profile('https://ocr.example', kind='ocr'), Path.cwd(), b'png')
        self.assert_proxy('ocr.example')

    def test_agent_tools_can_only_be_restricted_to_document_tools(self):
        self.assertEqual(AgentGateway(profile(), Path.cwd(), Path.cwd()).allowed_tools, DOCUMENT_TOOLS)
        with self.assertRaises(ValueError):
            AgentGateway(profile(), Path.cwd(), Path.cwd(), allowed_tools={'read_page', 'other'})

    def test_agent_files_and_generation_share_transport(self):
        stream = b'data: {"choices":[{"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n'
        self.https.return_value.getresponse.side_effect = [response({}), response(stream)]
        gateway = AgentGateway(profile(), Path.cwd(), Path.cwd())
        gateway._key = 'fixture-key'
        gateway.files.call('POST', '/files', data=b'image')
        receipt = {'number': 1}
        with patch('slopekg.DSHscan.gateway.dump'):
            gateway.forward(Mock(), {'model': 'fixture'}, receipt)
        self.assertEqual(receipt['status'], 'complete')
        self.assert_proxy('provider.example', 2)

    def test_private_ocr_does_not_use_a_configured_http_proxy(self):
        self.proxies['http'] = 'http://proxy.example:8080'
        self.dns.return_value = addresses('10.2.0.1')
        self.http.return_value.getresponse.return_value = response({
            'choices': [{'finish_reason': 'stop', 'message': {'content': 'reading'}}]})
        selected = profile('http://company.internal', kind='ocr', allow_private_http=True)
        self.assertEqual(read_page(selected, Path.cwd(), b'png')['text'], 'reading')
        self.assertEqual(self.http.call_args.args[0], 'company.internal')
        self.assertNotIn('Proxy-Authorization', self.http.return_value.request.call_args.args[3])
        self.https.assert_not_called()

    def test_no_proxy_no_usable_dns_and_vpn_remain_direct(self):
        for host, ips, private in (
            ('company.example', ('10.1.2.3',), False),
            ('company.example', ('8.8.8.8', 'fd00::5'), False),
            ('company.example', (), False),
            ('company.example', ('8.8.8.8',), True),
            ('company.internal', ('8.8.8.8',), False),
            ('company.vpn', ('8.8.8.8',), False),
            ('localhost', ('8.8.8.8',), False),
            ('192.168.0.4', ('8.8.8.8',), False),
            ('[::1]', ('8.8.8.8',), False),
        ):
            with self.subTest(host=host, ips=ips):
                self.dns.return_value = addresses(*ips)
                self.complete(profile('https://' + host, allow_private_http=private))
                self.assertEqual(self.https.call_args.args[0], host)
        self.dns.side_effect = socket.gaierror('private DNS unavailable')
        self.complete(profile())
        self.dns.side_effect = None
        self.proxies['no'] = '.example'
        self.complete(profile())
        self.proxies.clear()
        self.dns.reset_mock()
        self.complete(profile())
        self.dns.assert_not_called()
        self.https.return_value.set_tunnel.assert_not_called()

    def test_private_http_validation_includes_token_estimate(self):
        selected = profile('http://api.moonshot.cn/v1', model='kimi-k3', allow_private_http=True)
        with self.assertRaises(ModelError):
            self.complete(selected)
        self.http.assert_not_called()
        self.https.assert_not_called()

    def test_private_http_rechecked_after_pre_generation_rejection(self):
        selected = profile('http://company.internal', allow_private_http=True, output_budget='server_remaining',
                           context_window=8192, max_output_tokens=8192, token_parameter='max_tokens')
        self.dns.side_effect = [addresses('192.168.0.5'), addresses('8.8.8.8')]
        request = urllib.request.Request(selected.base_url, data=b'{"max_tokens":8192}')
        message = b'Maximum context length is 8192 tokens. Your messages resulted in 14 tokens.'
        send = Mock(side_effect=[urllib.error.HTTPError(selected.base_url, 400, '', {}, io.BytesIO(message)), None])
        with self.assertRaises(ModelError):
            open_generation(selected, request, send)
        send.assert_called_once()

    def test_no_redirect_or_direct_replay_on_proxy_failure(self):
        self.https.return_value.getresponse.side_effect = [
            response({}, 302, {'location': 'https://other.example'}), ConnectionAbortedError()]
        with self.assertRaisesRegex(ModelError, 'redirect'):
            self.complete(profile())
        with self.assertRaisesRegex(ModelError, 'transport'):
            self.complete(profile())
        self.assert_proxy('provider.example', 2)
