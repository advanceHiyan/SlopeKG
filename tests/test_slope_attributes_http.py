"""Exercise real HTTP requests and service restarts against an isolated archive."""
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
import json
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, build_opener, ProxyHandler

from slopekg.library import slope_attributes as attributes, slope_library as library
from slopekg.DSHscan.gateway import dump
from slopekg.library.attribute_contract import contract
from slopekg.server import SlopeKGHandler
from tests.test_attribute_contract import dictionary
from tests import test_slope_library as lifecycle


class SlopeAttributeHTTPTests(unittest.TestCase):
    setUp = lifecycle.SlopeLibraryTests.setUp
    run_data = lifecycle.SlopeLibraryTests.run_data

    @contextmanager
    def service(self):
        class QuietHandler(SlopeKGHandler):
            def log_message(self, *args):
                pass
        with (patch('slopekg.server.PATHS', self.paths),
              patch('slopekg.server.attribute_dictionary_payload', lambda: {'compiled_contract': contract(self.paths)})):
            server = ThreadingHTTPServer(('127.0.0.1', 0), QuietHandler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            opener = build_opener(ProxyHandler({}))
            base = f'http://127.0.0.1:{server.server_port}'
            def request(path, body=None):
                data = json.dumps(body, ensure_ascii=False).encode('utf-8') if body is not None else None
                req = Request(base + path, data=data, headers={'Content-Type': 'application/json'})
                with opener.open(req, timeout=10) as response:
                    return json.load(response)
            try:
                yield request
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

    def review(self, request, saved):
        record = saved['record']
        return request('/api/slope-library/attributes', {
            'operation': 'review', 'slope_id': record['slope_id'], 'version': saved['version'],
            'record_id': record['record_id'], 'record_revision': record['revision'],
            'decision': 'adopt', 'confirmed': True, 'actor': 'HTTP 核对人', 'reason': '核对来源及实际部位'})

    def test_field_and_pdf_records_survive_real_http_service_restarts(self):
        dump(self.paths.attribute_dictionary_file, dictionary())
        with self.service() as request:
            self.assertTrue(request('/api/attribute-dictionary')['compiled_contract']['fields'])
            created = request('/api/slope-library/identity', {
                'operation': 'create', 'name': '无 PDF 现场测试边坡', 'attributes': {},
                'actor': '建档人', 'reason': '依据现场登记核对', 'confirmed': True})
            slope_id = created['slope_id']
            view = request('/api/slope-library/attributes?slope_id=' + slope_id)
            saved = request('/api/slope-library/attributes', {
                'operation': 'append', 'slope_id': slope_id, 'version': view['version'],
                'field_code': 'height', 'raw_value': '现场约十二米', 'unit': 'm',
                'source': {'kind': 'field_observation', 'observer': '观察人', 'observed_at': '2026-11-20',
                           'original_description': '坡顶现场约十二米'},
                'fact_scope': {'subject': {'part_raw': '坡顶'}},
                'actor': '录入人', 'reason': '按现场原始描述录入'})
            self.assertEqual(saved['record']['status'], 'pending')
            self.assertEqual(saved['adopted_records'], [])
            adopted = self.review(request, saved)
            first_record = adopted['record']['record_id']
            first_version = adopted['version']
            frozen = attributes.adopted_evidence(self.paths, slope_id)[0]

        # Reading starts in a newly constructed HTTP server, with no request or
        # handler state from the saving service. Only SQLite and source archives persist.
        run = self.run_data('native-survey-original.pdf')
        library.ingest(self.paths, run)
        with self.service() as request:
            restored = request('/api/slope-library/attributes?slope_id=' + slope_id)
            self.assertEqual(restored['version'], first_version)
            self.assertEqual(restored['adopted_records'][0]['record_id'], first_record)
            self.assertEqual(restored['records'][0]['source']['recorded_by'], '录入人')
            self.assertEqual(restored['records'][0]['source']['kind'], 'field_observation')
            self.assertNotIn('physical_page', restored['records'][0]['source'])
            catalog = request('/api/slope-library')
            pending = catalog['unassigned'][0]
            request('/api/slope-library', {'operation': 'bind', 'binding_id': pending['id'],
                'revision': pending['revision'], 'slope_id': slope_id, 'target_revision': 1,
                'actor': '归属核对人', 'reason': '核对同一处边坡原件', 'confirmed': True})
            view = request('/api/slope-library/attributes?slope_id=' + slope_id)
            candidate = view['candidates'][0]
            source = candidate['source']
            saved = request('/api/slope-library/attributes', {'operation': 'append',
                'slope_id': slope_id, 'version': view['version'], 'candidate_id': candidate['candidate_id'],
                'field_code': 'height', 'raw_value': candidate['raw_value'], 'unit': 'm',
                'source': source, 'fact_scope': {'subject': {'part_raw': '原报告断面 A'},
                'report_time': {'raw': '2025 年调查报告', 'start': '2025', 'precision': 'year'}},
                'actor': '原文录入人', 'reason': '核对连续原文及断面'})
            adopted = self.review(request, saved)
            self.assertEqual(adopted['summary']['adopted'], 2)
            final_version = adopted['version']
            with self.assertRaises(HTTPError) as caught:
                self.review(request, saved)
            self.assertEqual(caught.exception.code, 409)
            self.assertEqual(attributes.validate_frozen(self.paths, frozen), [])

        with self.service() as request:
            restored = request('/api/slope-library/attributes?slope_id=' + slope_id)
            self.assertEqual(restored['version'], final_version)
            self.assertEqual(len(restored['records']), 2)
            self.assertEqual({r['source']['kind'] for r in restored['adopted_records']},
                             {'document_excerpt', 'field_observation'})
            document_record = next(r for r in restored['adopted_records'] if r['source']['kind'] == 'document_excerpt')
            self.assertEqual(document_record['source']['physical_page'], 1)
            self.assertEqual(document_record['source']['quote'], 'height 10 m')
            self.assertEqual(document_record['fact_scope']['observation_time']['precision'], 'unknown')
            self.assertEqual(document_record['fact_scope']['report_time']['precision'], 'year')
            self.assertEqual(len(attributes.adopted_evidence(self.paths, slope_id)), 2)


if __name__ == '__main__':
    unittest.main()
