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
        with patch('slopekg.server.PATHS', self.paths):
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

    def test_field_and_pdf_records_survive_real_http_service_restarts(self):
        dump(self.paths.attribute_dictionary_file, dictionary())
        with self.service() as request:
            self.assertTrue(request('/api/attribute-dictionary')['compiled_contract']['fields'])
            created = request('/api/slope-library/identity', {
                'operation': 'create', 'name': '无 PDF 现场测试边坡', 'attributes': {},
                'actor': '建档人', 'reason': '依据现场登记核对', 'confirmed': True})
            slope_id = created['slope_id']
            view = request('/api/slope-library/attributes?slope_id=' + slope_id)
            entry = {
                'operation': 'save_adopted', 'confirmed': True, 'slope_id': slope_id, 'version': view['version'],
                'field_code': 'height', 'raw_value': '约12', 'unit': 'm',
                'source': {'kind': 'field_observation', 'observer': '观察人', 'observed_at': '2026-11-20',
                           'original_description': '坡顶现场约十二米'},
                'fact_scope': {'subject': {'part_raw': '坡顶'}},
                'actor': '录入人', 'reason': '按现场原始描述录入'}
            for retired in ('append', 'review'):
                with self.subTest(retired=retired), self.assertRaises(HTTPError) as caught:
                    request('/api/slope-library/attributes', {**entry, 'operation': retired})
                self.assertEqual(caught.exception.code, 400)
            adopted = request('/api/slope-library/attributes', entry)
            self.assertEqual(adopted['record']['status'], 'adopted')
            self.assertEqual(adopted['summary']['pending'], 0)
            first_record = adopted['record']['record_id']
            first_version = adopted['version']
            frozen = attributes.adopted_evidence(self.paths, slope_id)[0]

        # Reading starts in a newly constructed HTTP server, with no request or
        # handler state from the saving service. Only SQLite and source archives persist.
        run = self.run_data('native-survey-original.pdf')
        doc = run['documents'][0]
        root = doc['objects'][0]
        root['type'] = 'slope'
        doc['objects'].append(dict(id='section-a',name='原报告断面 A',type='section',document_id=doc['id'],
                                   parent_object=root['id']))
        doc['facts'][0].update(field_code='height',object='section-a',parent_object=root['id'],
                               scope='原报告断面 A',scope_kind='local')
        doc['document_date']='2025'
        snapshot = library.ingest(self.paths, run)['snapshots'][0]['id']
        with self.service() as request:
            restored = request('/api/slope-library/attributes?slope_id=' + slope_id)
            self.assertEqual(restored['version'], first_version)
            self.assertEqual(restored['adopted_records'][0]['record_id'], first_record)
            self.assertEqual(restored['records'][0]['source']['recorded_by'], '录入人')
            self.assertEqual(restored['records'][0]['source']['kind'], 'field_observation')
            self.assertNotIn('physical_page', restored['records'][0]['source'])
            endpoint = '/api/slope-library/form'
            scope = {'snapshot_id':snapshot,'slope_id':slope_id}
            preview = request(endpoint, {'operation':'preview',**scope})
            group = preview['groups'][0]
            self.assertFalse(group['slope_id'])
            self.assertTrue(any(t['id']==slope_id and t['origin'] for t in group['targets']))
            scope['targets'] = {group['id']:{'slope_id':slope_id,'reason':'同一处原件'}}
            matched = request(endpoint,{'operation':'preview',**scope})
            group = matched['groups'][0]
            self.assertEqual(group['gaps'],[])
            row, = [r for r in group['rows'] if r['state']=='new']
            entry = {**scope,'operation':'adopt','confirmed':True,'actor':'原文核对人',
                     'groups':[{'id':group['id'],'accept':[row['id']]}],
                     'version':matched['version'],'operation_id':'original'}
            receipt = request(endpoint,entry)
            self.assertEqual(receipt['slopes'][0]['added'],1)
            self.assertEqual(request(endpoint,entry),receipt)
            adopted = request('/api/slope-library/attributes?slope_id='+slope_id)
            self.assertEqual(adopted['summary']['adopted'],2)
            final_version = adopted['version']
            with self.assertRaises(HTTPError) as caught:
                request(endpoint,{**entry,'operation_id':'different'})
            self.assertEqual(caught.exception.code,409)
            self.assertEqual(attributes.validate_frozen(self.paths, frozen), [])

        with self.service() as request:
            restored = request('/api/slope-library/attributes?slope_id=' + slope_id)
            self.assertEqual(restored['version'], final_version)
            self.assertEqual(len(restored['records']), 2)
            self.assertEqual({r['source']['kind'] for r in restored['adopted_records']},
                             {'document_excerpt', 'field_observation'})
            document_record = next(r for r in restored['adopted_records'] if r['source']['kind'] == 'document_excerpt')
            self.assertEqual(document_record['source']['physical_page'], 1)
            section, = [s for s in restored['subjects'] if s['id']==document_record['subject_id']]
            self.assertEqual((section['kind'],section['label']), ('section','原报告断面 A'))
            self.assertEqual(document_record['source']['quote'], 'height 10 m')
            self.assertEqual(document_record['fact_scope']['observation_time']['precision'], 'unknown')
            self.assertEqual(document_record['fact_scope']['report_time']['precision'], 'year')
            self.assertEqual(len(attributes.adopted_evidence(self.paths, slope_id)), 2)

    def test_settings_only_edits_description_as_audited_and_seen_by_next_recognition(self):
        from slopekg.library.attribute_contract import recognition_prompt
        dump(self.paths.attribute_dictionary_file, dictionary())
        endpoint='/api/settings/attribute-descriptions'
        with self.service() as request:
            before=request('/api/attribute-dictionary')['compiled_contract']
            body={'field_code':'height','description':'填写自然坡高，保留取值限定','revision':0,'actor':'测试员'}
            edited=request(endpoint,body)['compiled_contract']
            self.assertEqual(edited['structure_hash'],before['structure_hash'])
            self.assertNotEqual(edited['fingerprint'],before['fingerprint'])
            for patch,code in [({'revision':0},409),({'unit':'m'},400),({'description':' '},400)]:
                with self.assertRaises(HTTPError) as err:
                    request(endpoint,{**body,**patch})
                self.assertEqual(err.exception.code,code)
        with self.service() as request:
            state=request('/api/attribute-dictionary')['compiled_contract']
            self.assertEqual(state['description_changes'][0]['before'],'坡高')
            self.assertEqual(state['fields'][0]['description'],body['description'])
            prompt=recognition_prompt(paths=self.paths)
            self.assertIn(body['description'],prompt)
            self.assertNotIn(body['actor'],prompt)

    def test_only_real_pending_field_submissions_can_be_handled_once(self):
        catalog = dictionary()
        catalog['sections'][0]['fields'].append({'code': 'remarks'})
        dump(self.paths.attribute_dictionary_file, catalog)
        with self.service() as request:
            actor = {'actor': '档案员', 'confirmed': True, 'reason': '已核实现场所见'}
            sid = request('/api/slope-library/identity', {
                **actor, 'name': '测试上报', 'operation': 'create', 'attributes': {}})['slope_id']
            path = '/api/slope-library/attributes'
            notes = '/api/slope-library/field-notes?slope_id=' + sid
            for decision in ('adopt', 'reject'):
                initial = request(notes)
                saved = request(notes, {'version': initial['version'], 'observer': '记录人', 'part': '坡脚',
                    'description': '独立上报', 'observed_at': '2020-03-04', 'operation': 'save_adopted',
                    'confirmed': True, 'decision': 'adopt', 'status': 'adopted', 'field_code': 'height', 'raw_value': 6, 'unit':'m'})
                current = request(path + '?slope_id=' + sid)
                row = next(r for r in current['records'] if r['status'] == 'pending')
                self.assertTrue(row['is_field_report'])
                self.assertEqual(row['field_code'], 'height')
                self.assertEqual(row['raw_value'],6)
                self.assertFalse(row['admissible'])
                self.assertFalse(row['assessment_eligible'])
                action = {**actor, 'operation': 'handle_report', 'slope_id': sid, 'version': saved['version'],
                          'decision': decision, 'record_id': row['record_id'], 'record_revision': row['revision']}
                for bad, status in (({'version': initial['version']}, 409), ({'confirmed': False}, 400),
                                    ({'decision': 'other'}, 400), ({'record_revision': 2}, 409)):
                    with self.assertRaises(HTTPError) as caught:
                        request(path, {**action, **bad})
                    self.assertEqual(caught.exception.code, status)
                result = request(path, action)
                self.assertEqual(result['record']['status'], 'adopted' if decision == 'adopt' else 'rejected')
                self.assertFalse(result['record']['review']['professional_acceptance'])
                with self.assertRaises(HTTPError) as caught:
                    request(path, {**action, 'version': result['version']})
                self.assertEqual(caught.exception.code, 409)
            self.assertCountEqual([r['status'] for r in request(notes)['records']], ['adopted', 'rejected'])
            evidence = attributes.adopted_evidence(self.paths, sid)
            self.assertEqual(len(evidence), 1)
            self.assertEqual(evidence[0]['review_status'], 'archive_adopted')
            self.assertEqual(evidence[0]['review']['method'], 'handle_report')


if __name__ == '__main__':
    unittest.main()
