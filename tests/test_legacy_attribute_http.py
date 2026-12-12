"""Old write URLs cannot silently bypass versioned attribute adoption."""
from http import HTTPStatus
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlparse

from slopekg.server import SlopeKGHandler


class LegacyAttributeHttpTests(unittest.TestCase):
    def handler(self, method, path, body=None):
        handler = object.__new__(SlopeKGHandler)
        handler.command, handler.path = method, path
        handler.read_json_body = Mock(return_value=body or {})
        handler.write_json = Mock()
        handler.request_origin_allowed = Mock(return_value=True)
        return handler

    def assert_archive_guidance(self, handler, action):
        args, kw = handler.write_json.call_args
        self.assertEqual(kw['status'], HTTPStatus.GONE)
        self.assertEqual(args[0]['url'], '/web/slope-library.html?slope_id=s1#attributes')
        self.assertIn('资料库', args[0]['error'])
        self.assertIn(action, args[0]['error'])

    def test_old_manual_save_preserves_old_records_and_points_to_library(self):
        handler = self.handler('POST', '/api/manual/slopes/s1', {'fields': {'slope_height_m': 12}})
        with patch('slopekg.server.find_slope', return_value={'id': 's1'}), patch('slopekg.server.save_slope_override') as old:
            handler._post_manual(urlparse(handler.path))
        old.assert_not_called()
        self.assert_archive_guidance(handler, '确认保存')

    def test_old_delete_does_not_erase_history(self):
        handler = self.handler('DELETE', '/api/manual/slopes/s1')
        with patch('slopekg.server.delete_slope_override') as old:
            handler.do_DELETE()
        old.assert_not_called()
        self.assert_archive_guidance(handler, '未删除')

    def test_old_six_field_adoption_cannot_bypass_shared_service(self):
        handler = self.handler('POST', '/api/dossier-recognition', {'operation': 'adopt', 'slope_id': 's1'})
        with patch('slopekg.library.dossier_recognition.adopt') as old:
            handler._dossier_recognition(urlparse(handler.path))
        old.assert_not_called()
        self.assert_archive_guidance(handler, '整表')
