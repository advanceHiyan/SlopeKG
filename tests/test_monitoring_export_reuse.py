"""Repeated monitoring exports reuse content without overwriting prior reports."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from slopekg.server import SlopeKGHandler, save_monitoring_export


class MonitoringExportReuseTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)

    @staticmethod
    def export(destination, query, paths):
        destination.write_bytes(query['content'])
        return {'status': 'exported', 'bytes': destination.stat().st_size}

    def test_same_name_and_content_returns_existing_report(self):
        with patch('slopekg.server.export_monitoring_report', side_effect=self.export):
            first, _ = save_monitoring_export(self.folder, '报告.html', {'content': b'first'}, None)
            again, result = save_monitoring_export(self.folder, '报告.html', {'content': b'first'}, None)
        self.assertEqual(first, again)
        self.assertEqual(result['bytes'], 5)
        self.assertEqual(list(self.folder.iterdir()), [first])

    def test_changed_content_keeps_older_report_and_reuses_matching_revision(self):
        with patch('slopekg.server.export_monitoring_report', side_effect=self.export):
            first, _ = save_monitoring_export(self.folder, 'report.html', {'content': b'first'}, None)
            second, _ = save_monitoring_export(self.folder, 'report.html', {'content': b'second'}, None)
            repeated, _ = save_monitoring_export(self.folder, 'report.html', {'content': b'second'}, None)
        self.assertEqual(first.read_bytes(), b'first')
        self.assertEqual(second.name, 'report_1.html')
        self.assertEqual(repeated, second)
        self.assertEqual(len(list(self.folder.iterdir())), 2)

    def test_different_requested_name_is_preserved(self):
        with patch('slopekg.server.export_monitoring_report', side_effect=self.export):
            first, _ = save_monitoring_export(self.folder, 'a.html', {'content': b'same'}, None)
            second, _ = save_monitoring_export(self.folder, 'b.html', {'content': b'same'}, None)
        self.assertNotEqual(first, second)
        self.assertTrue(first.exists())
        self.assertTrue(second.exists())

    def test_concurrent_identical_exports_publish_one_file(self):
        with patch('slopekg.server.export_monitoring_report', side_effect=self.export), ThreadPoolExecutor(max_workers=4) as pool:
            paths = list(pool.map(lambda _: save_monitoring_export(self.folder, 'report.html', {'content': b'same'}, None)[0], range(8)))
        self.assertEqual(len(set(paths)), 1)
        self.assertEqual(len(list(self.folder.iterdir())), 1)

    def test_failed_generation_removes_only_new_reservation(self):
        previous = self.folder / 'report.html'
        previous.write_bytes(b'keep')
        with patch('slopekg.server.export_monitoring_report', side_effect=ValueError('failed')):
            with self.assertRaisesRegex(ValueError, 'failed'):
                save_monitoring_export(self.folder, 'report.html', {}, None)
        self.assertEqual(list(self.folder.iterdir()), [previous])
        self.assertEqual(previous.read_bytes(), b'keep')

    def test_http_response_points_to_reused_file(self):
        handler = object.__new__(SlopeKGHandler)
        handler.path = '/api/export/monitoring'
        handler.command = 'POST'
        handler.request_origin_allowed = Mock(return_value=True)
        handler.read_json_body = Mock(return_value={'file_name': 'report'})
        handler.write_json = Mock()

        def export(destination, query, paths):
            destination.write_bytes(b'report content')
            return {'status': 'exported'}

        with patch('slopekg.server.PATHS', SimpleNamespace(output_dir=self.folder)), patch('slopekg.server.export_monitoring_report', side_effect=export):
            handler.do_POST()
            handler.do_POST()
        for call in handler.write_json.call_args_list:
            self.assertEqual(call.args[0]['download_url'], '/output/demo/share/report.html')
        self.assertEqual([p.name for p in (self.folder / 'share').iterdir()], ['report.html'])


if __name__ == '__main__':
    unittest.main()
