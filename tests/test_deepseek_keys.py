"""Offline tests with fake credentials. Never write to the project's real secret store."""
from dataclasses import replace
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from slopekg.models import deepseek_keys, llm, settings
from slopekg.models.model_client import CompatibleVisionClient, ModelError, ModelProfile
from tests.support import workspace_paths


class DeepSeekKeyTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.legacy = self.root / deepseek_keys.DEFAULT_FILE
        self.legacy.parent.mkdir()
        self.legacy.write_text('sk-unit-original', encoding='utf8')
        self.store = self.legacy.parent / 'deepseek-keys.json'
        self.add = {'operation': 'deepseek_add', 'name': '演示', 'api_key': 'sk-unit-second'}
        self.profile = ModelProfile.load(Path(__file__).resolve().parents[1] / 'config/models/deepseek.json')

    def save(self, **body):
        result = settings.save(self.root, body)
        for private in ('sk-unit-', '.secrets', 'api_key', 'dpapi'):
            self.assertNotIn(private, json.dumps(result))
        return result['deepseek_keys']

    def test_select_and_restore_without_changing_previous_requests_or_vpn(self):
        old = CompatibleVisionClient(self.profile, self.root)
        self.assertEqual(old._key(), 'sk-unit-original')
        keys = self.save(**self.add)
        self.assertEqual(keys['active'], 'original')
        uid = keys['items'][1]['id']
        self.save(operation='deepseek_rename', id=uid, name='会议')
        keys = self.save(operation='deepseek_switch', id=uid)
        self.assertEqual(keys['items'][1], {'id': uid, 'name': '会议'})
        self.assertEqual(old._key(), 'sk-unit-original')
        self.assertEqual(CompatibleVisionClient(self.profile, self.root)._key(), 'sk-unit-second')
        with patch.object(llm, 'ROOT', self.root):
            self.assertEqual(llm.read_deepseek_key(), 'sk-unit-second')
            self.assertNotIn('sk-unit-', json.dumps(llm.llm_status()))
        other = 'https://private.invalid/v1'
        invalid = replace(self.profile, base_url=other, credential_endpoint=other)
        with self.assertRaises(ModelError):
            CompatibleVisionClient(invalid, self.root)._key()
        vpn = replace(invalid, api_key_file='.secrets/vpn.txt')
        (self.root / vpn.api_key_file).write_text('mock-vpn', encoding='utf8')
        self.assertEqual(CompatibleVisionClient(vpn, self.root)._key(), 'mock-vpn')
        self.save(operation='deepseek_switch', id='original')
        self.assertEqual(CompatibleVisionClient(self.profile, self.root)._key(), 'sk-unit-original')
        self.assertEqual(self.legacy.read_text(), 'sk-unit-original')
        if os.name == 'nt':
            self.assertNotIn(b'sk-unit-', self.store.read_bytes())
        else:
            self.assertEqual(self.store.stat().st_mode & 0o077, 0)

    def test_no_override_via_duplicate_rename_switch_or_old_editor(self):
        uid = self.save(**self.add)['items'][1]['id']
        before = self.store.read_bytes()
        for body in (
            dict(self.add, name='重复值'), dict(self.add, api_key='sk-unit-third'),
            dict(self.add, name='sk-unit-secret'), dict(self.add, id=uid),
            dict(operation='deepseek_switch', id='unknown'),
            dict(operation='deepseek_switch', id=uid, api_key='sk-unit-third'),
            dict(operation='deepseek_rename', id=uid, name='新名', api_key='sk-unit-third'),
            dict(operation='model', id='deepseek', model={'base_url':self.profile.base_url},
                 api_key='sk-unit-third'),
        ):
            with self.assertRaises(ValueError) as exc:
                self.save(**body)
            self.assertNotIn('sk-unit-', str(exc.exception))
            self.assertEqual(self.store.read_bytes(), before)

    def test_delete_requires_current_name_and_inactive_key(self):
        uid = self.save(**self.add)['items'][1]['id']
        def remove(key, name):
            return self.save(operation='deepseek_delete', id=key, confirm_name=name)
        with self.assertRaises(ValueError):
            remove('original', '项目原 Key')
        with self.assertRaises(ValueError):
            remove(uid, '旧名称')
        self.assertEqual(len(remove(uid, '演示')['items']), 1)
        uid = self.save(**self.add)['items'][1]['id']
        self.save(operation='deepseek_switch', id=uid)
        self.assertEqual(remove('original', '项目原 Key')['active'], uid)
        self.assertFalse(self.legacy.exists())
        self.assertEqual(deepseek_keys.selected(self.root)[1], 'sk-unit-second')

    def test_empty_install_first_key_and_interrupted_write(self):
        self.legacy.unlink()
        self.assertEqual(deepseek_keys.public(self.root)['items'], [])
        keys = self.save(**self.add)
        self.assertEqual(keys['active'], keys['items'][0]['id'])
        with patch.object(Path, 'replace', side_effect=OSError), self.assertRaises(OSError):
            self.save(operation='deepseek_rename', id=keys['active'], name='失败')
        self.assertEqual(deepseek_keys.public(self.root), keys)
        self.assertEqual(list(self.store.parent.iterdir()), [self.store])
        self.store.write_text('{}', encoding='utf8')
        with self.assertRaises(ModelError):
            CompatibleVisionClient(self.profile, self.root)._key()

    def test_http_local_only_and_no_key_in_replies_or_logs(self):
        from slopekg import server
        def post(peer, origin, status):
            payload = json.dumps(self.add).encode()
            header = ('POST /api/settings/models HTTP/1.0\r\nHost: 127.0.0.1:8766\r\n'
                      'Content-Type: application/json\r\n' + origin +
                      f'Content-Length: {len(payload)}\r\n\r\n')
            request, wire = io.BytesIO(header.encode() + payload), io.BytesIO()
            sock = SimpleNamespace(makefile=lambda *_: request, sendall=wire.write)
            with patch.object(server, 'PATHS', workspace_paths(self.root)), \
                    patch('sys.stderr', new_callable=io.StringIO) as logs:
                server.SlopeKGHandler(sock, (peer, 10000), SimpleNamespace(server_port=8766))
            self.assertEqual(int(wire.getvalue().split()[1]), status)
            self.assertNotIn(b'sk-unit-', wire.getvalue())
            self.assertNotIn('sk-unit-', logs.getvalue())
        origin = 'Origin: http://127.0.0.1:8766\r\n'
        post('192.168.1.2', origin, 403)
        post('127.0.0.1', '', 403)
        post('127.0.0.1', 'Origin: https://other.invalid\r\n', 403)
        self.assertFalse(self.store.exists())
        post('127.0.0.1', origin, 200)
        post('127.0.0.1', origin, 400)
