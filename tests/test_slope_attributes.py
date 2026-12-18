"""Local PDF/field records exercise typed cells, adoption and scope checks."""
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
import unittest
from unittest.mock import patch
from urllib.parse import urlparse

from slopekg.library import (
    slope_attributes as attrs,
    slope_library as lib,
    slope_identity as identity,
)
from slopekg.DSHscan.gateway import dump
from slopekg.library.slope_library_http import field_notes, route
from tests.test_attribute_contract import dictionary
from tests import test_slope_library as lifecycle


class SlopeAttributeTests(unittest.TestCase):
    setUp = lifecycle.SlopeLibraryTests.setUp
    run_data = lifecycle.SlopeLibraryTests.run_data
    confirm_first = lifecycle.SlopeLibraryTests.confirm_first

    def create(self, name='现场登记边坡'):
        dump(self.paths.attribute_dictionary_file, dictionary())
        return identity.create(self.paths, {'name': name, 'attributes': {}, 'actor': '登记人',
                                           'reason': '核对现场位置', 'confirmed': True})['slope_id']

    def field(self, slope, **extra):
        return {'slope_id': slope, 'version': attrs.view(self.paths, slope)['version'],
                'field_code': 'height', 'raw_value': '约 10 米', 'unit': 'm',
                'source': {'kind': 'field_observation', 'observer': '观察人', 'observed_at': '2026-11-20',
                           'original_description': '坡脚测得坡高约 10 米'},
                'fact_scope': {'subject': {'part_raw': '坡脚'},
                               'scenario': {'status': 'unknown', 'raw': '工况未记录'}},
                'actor': '录入人', 'reason': '根据现场笔记登记', 'confirmed': True, **extra}

    def test_no_pdf_identity_and_field_observation_survive_refresh(self):
        slope = self.create()
        self.assertEqual(attrs.adopted_evidence(self.paths, slope), [])
        result = attrs.save_adopted(self.paths, self.field(slope))
        self.assertEqual(result['record']['status'], 'adopted')
        refreshed = attrs.view(self.paths, slope)
        self.assertEqual(refreshed['records'][0]['raw_value'], '约 10 米')
        evidence = attrs.adopted_evidence(self.paths, slope)[0]
        self.assertEqual(evidence['source_kind'], 'field_observation')
        self.assertNotIn('page', evidence)
        self.assertNotIn('source_hash', evidence)
        self.assertEqual(evidence['fact_scope']['observation_time']['start'], '2026-11-20')
        self.assertEqual(evidence['fact_scope']['report_time']['precision'], 'unknown')
        self.assertEqual(evidence['source']['recorded_by'], '录入人')
        self.assertEqual(attrs.validate_frozen(self.paths, evidence), [])
        self.assertEqual(lib.catalog(self.paths)['slopes'][0]['id'], slope)

    def test_refreshed_collection_cannot_upgrade_a_stale_record_edit(self):
        slope = self.create()
        first = attrs.save_adopted(self.paths, self.field(slope))
        rid = first['record']['record_id']
        attrs.save_adopted(self.paths, self.field(slope, record_id=rid, record_revision=1, raw_value='11 米'))
        # A browser may refresh the collection token while retaining its old
        # draft. The separately expected record revision must still be checked.
        with self.assertRaises(attrs.AttributeConflict):
            attrs.save_adopted(self.paths, self.field(slope, record_id=rid, record_revision=1, raw_value='12 米'))

    def test_multiple_locations_and_dates_remain_separate_and_conflicts_are_explicit(self):
        slope = self.create()
        attrs.save_adopted(self.paths, self.field(slope))
        other = self.field(slope, raw_value='约 15 米')
        other['fact_scope']['subject']['part_raw'] = '坡顶'
        attrs.save_adopted(self.paths, other)
        later = self.field(slope, raw_value='约 12 米')
        later['source']['observed_at'] = '2026-11-21'
        attrs.save_adopted(self.paths, later)
        self.assertEqual(len(attrs.adopted_evidence(self.paths, slope)), 3)
        with self.assertRaises(attrs.AttributeConflict):
            attrs.save_adopted(self.paths,self.field(slope,raw_value='约99米'))
        self.assertEqual(len(attrs.adopted_evidence(self.paths,slope)),3)

    def test_manual_value_cannot_classify_or_steal_a_recognition_row(self):
        slope = self.create()
        for forged in ({'candidate_id':'any'},{'supporting_sources':[]},{'candidate_reference':{}},
                       {'source':{'kind':'manual','basis':'记录','physical_page':1}},
                       {'normalized_value':{'value':'1000'}}):
            with self.subTest(forged=forged),self.assertRaises(ValueError):
                attrs.save_adopted(self.paths,self.field(slope,**forged))
        self.assertFalse(attrs.view(self.paths,slope)['records'])

    def test_name_only_change_keeps_scope_but_location_change_invalidates_evidence(self):
        slope = self.create()
        attrs.save_adopted(self.paths,self.field(slope))
        ev = attrs.adopted_evidence(self.paths,slope)[0]
        body = {'slope_id':slope,'actor':'核对人','reason':'核实身份','confirmed':True,'name':'更正名称'}
        identity.update(self.paths,{**body,'revision':1,'attributes':{}})
        self.assertFalse(attrs.validate_frozen(self.paths,ev))
        identity.update(self.paths,{**body,'revision':2,'attributes':{'route_code':'G12'}})
        self.assertTrue(attrs.validate_frozen(self.paths,ev))
        self.assertFalse(attrs.adopted_evidence(self.paths,slope))

    def test_unselected_changes_cannot_create_a_second_source_or_field(self):
        slope=self.create()
        row=attrs.save_adopted(self.paths,self.field(slope))['record']
        for body in ({'field_code':'observed','raw_value':True,'unit':''},{'item_key':'第二个坡高'}):
            with self.assertRaises(ValueError):
                attrs.save_adopted(self.paths,self.field(slope,record_id=row['record_id'],record_revision=1,**body))
        self.assertEqual(len(attrs.view(self.paths,slope)['records']),1)

    def reference(self, slope, code='external', raw_value=None, **extra):
        return {'slope_id': slope, 'version': attrs.view(self.paths, slope)['version'],
                'field_code': code, 'raw_value': raw_value or ['https://example.test/monitoring'],
                'source': {'kind': 'reference_registration', 'registrant': '资料登记人',
                           'registered_at': '2026-12-03', 'basis': '登记已有资料位置'},
                'actor': '实际录入人', 'reason': '资料索引登记', 'confirmed': True, **extra}

    def test_external_references_are_recorded_without_fetching_or_becoming_engineering_evidence(self):
        slope = self.create()
        attrs.save_adopted(self.paths, self.field(slope))
        with patch('urllib.request.urlopen', side_effect=AssertionError('registration must not fetch')):
            saved = attrs.save_adopted(self.paths, self.reference(slope))
            row = saved['record']
            self.assertEqual(row['collection_kind'], 'external_reference')
            self.assertEqual(row['source']['verification'], 'url_syntax_only_not_fetched')
            self.assertEqual(row['source']['recorded_by'], '实际录入人')
            self.assertEqual(row['fact_scope']['observation_time']['precision'], 'unknown')
            self.assertTrue(row['admissible'])
            self.assertFalse(row['assessment_eligible'])
            self.assertEqual(saved['summary']['adopted_attributes'], 1)
            self.assertEqual(saved['summary']['adopted_references'], 1)
            self.assertEqual(len(attrs.adopted_evidence(self.paths, slope)), 1)
            self.assertEqual(attrs.adopted_evidence(self.paths, slope)[0]['field_code'], 'height')

    def test_reference_registration_rejects_unsafe_addresses_or_fake_observations(self):
        slope = self.create()
        for value in ('javascript:alert(1)', 'file:///D:/secret', 'data:image/png,x',
                      'https://user:password@example.test/', 'https://example.test/\nsecret', 'https://example.test:wrong/'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                attrs.save_adopted(self.paths, self.reference(slope, raw_value=[value]))
        fake = self.reference(slope)
        fake['source']['observed_at'] = '2026-12-03'
        with self.assertRaisesRegex(ValueError, '冒充'):
            attrs.save_adopted(self.paths, fake)
        wrong_kind = self.reference(slope)
        wrong_kind['source'] = self.field(slope)['source']
        with self.assertRaisesRegex(ValueError, '人工引用登记'):
            attrs.save_adopted(self.paths, wrong_kind)

    def test_existing_archived_figure_reference_checks_ownership_and_never_copies_a_file(self):
        dump(self.paths.attribute_dictionary_file, dictionary())
        run = self.run_data('native-survey-with-figure.pdf')
        run['documents'][0]['archived_figures'] = [
            {'page': 1, 'bbox': [0, 0, .5, .5], 'caption': '原件已有图题', 'kind': 'photo'}]
        lib.ingest(self.paths, run)
        slope = self.confirm_first()['id']
        view = attrs.view(self.paths, slope)
        option = view['reference_options']['archived_figures'][0]
        ref = {k: option[k] for k in ('binding_id', 'snapshot_id', 'index')}
        archived = {p.name for p in (lib.folder(self.paths) / 'sources').iterdir()}
        saved = attrs.save_adopted(self.paths, self.reference(slope, 'photo', [ref]))
        self.assertEqual(saved['record']['collection_kind'], 'attachment')
        self.assertEqual(saved['record']['source']['verified_assets'][0]['caption'], '原件已有图题')
        self.assertEqual({p.name for p in (lib.folder(self.paths) / 'sources').iterdir()}, archived)
        self.assertEqual(attrs.adopted_evidence(self.paths, slope), [])
        other = self.create('另一处边坡')
        with self.assertRaisesRegex(ValueError, '归属于'):
            attrs.save_adopted(self.paths, self.reference(other, 'photo', [ref]))
        for invalid in ({**ref, 'index': 999}, {'path': 'D:/private/image.png'}, {**ref, 'snapshot_id': 'missing'}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                attrs.save_adopted(self.paths, self.reference(slope, 'photo', [invalid]))

        from slopekg.library import deletion
        target = {'kind':'attribute','id':saved['record']['record_id']}
        plan = deletion.preview(self.paths, target)
        self.assertTrue(deletion.public(plan)['unlink'])
        deletion.execute(self.paths,dict(target=target,revision=plan['revision']))
        self.assertEqual(attrs.view(self.paths,slope)['reference_options']['archived_figures'][0],option)
        self.assertEqual({p.name for p in (lib.folder(self.paths) / 'sources').iterdir()}, archived)

    def test_upload_belongs_to_one_slope_and_is_cleaned_with_its_owner(self):
        from io import BytesIO
        import json
        from unittest.mock import Mock
        from urllib.parse import quote
        from PIL import Image
        from slopekg.library import deletion
        def create(name):
            return identity.create(self.paths, dict(name=name,attributes={},actor='测试',reason='图片',confirmed=True))['slope_id']
        slope, other = create('样坡甲'),create('样坡乙')
        url = '/api/slope-library/photo'
        data = BytesIO()
        Image.new('RGB',(10,10)).save(data,format='PNG')
        def post(content):
            meta = dict(slope_id=slope,version=attrs.view(self.paths,slope)['version'],actor='登记',
                        name='坡面.png',confirmed=True,reason='现场')
            handler = Mock(command='POST',headers={'Content-Length':str(len(content)),
                           'X-Slope-Photo':quote(json.dumps(meta))},rfile=BytesIO(content))
            route(handler,urlparse(url),self.paths)
            return handler.write_json.call_args
        self.assertEqual(post(b'not a picture').kwargs['status'],400)
        saved = post(data.getvalue()).args[0]
        self.assertIn('record',saved)
        rid = saved['record']['record_id']
        self.assertEqual(post(data.getvalue()).kwargs['status'],409)
        self.assertFalse(attrs.adopted_evidence(self.paths,slope))
        def get(sid):
            handler = Mock(command='GET')
            route(handler,urlparse(url+'?record_id='+rid+'&slope_id='+sid),self.paths)
            return handler
        self.assertEqual(get(other).write_json.call_args.kwargs['status'],404)
        get(slope).wfile.write.assert_called_once_with(data.getvalue())
        for target in [dict(kind='attribute',id=rid),dict(kind='slope',id=slope)]:
            plan = deletion.preview(self.paths,target)
            self.assertTrue(plan['allowed'],plan['blockers'])
            self.assertIn('上传',''.join(plan['effects']))
            deletion.execute(self.paths,dict(target=target,revision=plan['revision']))
            with lib.database(self.paths) as db:
                self.assertFalse(db.execute('SELECT * FROM slope_photo_bytes').fetchall())
            if target['kind']=='attribute':
                self.assertIn('record',post(data.getvalue()).args[0])

    def test_source_type_and_observation_date_cannot_be_fabricated(self):
        slope = self.create()
        for patch in ({'observer': ''}, {'observed_at': '2026-11'}, {'physical_page': 1}, {'source_hash': 'a' * 64}):
            body = self.field(slope)
            body['source'].update(patch)
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                attrs.save_adopted(self.paths, body)
        body = self.field(slope)
        body['fact_scope']['observation_time'] = {'precision': 'day', 'start': '2026-11-19'}
        with self.assertRaisesRegex(ValueError, '不一致'):
            attrs.save_adopted(self.paths, body)

    def test_concurrent_saves_reject_stale_version(self):
        slope = self.create()
        body = self.field(slope)
        def save(_):
            try:
                attrs.save_adopted(self.paths, deepcopy(body))
                return 'saved'
            except attrs.AttributeConflict:
                return 'conflict'
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(save, range(2)))
        self.assertEqual(sorted(results), ['conflict', 'saved'])
        self.assertEqual(len(attrs.view(self.paths, slope)['records']), 1)

    def test_http_single_save_rejects_retired_operations_and_stale_versions(self):
        dump(self.paths.attribute_dictionary_file, dictionary())
        class Handler:
            command = 'POST'
            body = {}
            def read_json_body(self): return self.body
            def write_json(self, payload, status=200): self.result, self.status = payload, status
        h = Handler()
        h.body = {'operation': 'create', 'name': 'HTTP 现场边坡', 'attributes': {},
                  'actor': '录入人', 'reason': '原始记录', 'confirmed': True}
        route(h, urlparse('/api/slope-library/identity'), self.paths)
        self.assertEqual(h.status, 200)
        slope = h.result['slope_id']
        for retired in ('append', 'review'):
            h.body = self.field(slope, operation=retired)
            route(h, urlparse('/api/slope-library/attributes'), self.paths)
            self.assertEqual(h.status, 400)
        self.assertFalse(attrs.view(self.paths, slope)['records'])
        h.body = self.field(slope, operation='save_adopted')
        route(h, urlparse('/api/slope-library/attributes'), self.paths)
        self.assertEqual(h.result['record']['status'], 'adopted')
        route(h, urlparse('/api/slope-library/attributes'), self.paths)
        self.assertEqual(h.status, 409)
        h.command = 'GET'
        route(h, urlparse('/api/slope-library/attributes?slope_id=' + slope), self.paths)
        self.assertEqual(len(h.result['records']), 1)

    def test_one_step_http_adoption_and_correction_retain_source_and_are_not_signoff(self):
        class Handler:
            command = 'POST'
            def read_json_body(self): return self.body
            def write_json(self, payload, status=200): self.result, self.status = payload, status
        h = Handler()
        endpoint = urlparse('/api/slope-library/attributes')
        slope = self.create()
        h.body = self.field(slope, operation='save_adopted', confirmed=True, professional_acceptance=True)
        route(h, endpoint, self.paths)
        self.assertEqual(h.status, 200)
        first = h.result['record']
        self.assertEqual(first['status'], 'adopted')
        self.assertEqual(h.result['summary']['pending'], 0)
        evidence = attrs.adopted_evidence(self.paths, slope)[0]
        self.assertEqual(evidence['review_status'], 'archive_adopted')
        self.assertEqual(evidence['review']['method'], 'save_adopted')
        self.assertFalse(evidence['review']['professional_acceptance'])
        route(h, endpoint, self.paths)
        self.assertEqual(h.status, 409)
        h.body = self.field(slope, operation='save_adopted', confirmed=True, actor='修订人',
                            record_id=first['record_id'], record_revision=1, raw_value=10)
        route(h, endpoint, self.paths)
        self.assertEqual(h.status, 200)
        revised = h.result['record']
        self.assertEqual((revised['revision'], revised['review']['record_revision']), (2, 2))
        self.assertEqual(revised['changes'][0]['changes']['raw_value']['before'], first['raw_value'])
        self.assertEqual(revised['source'], first['source'])
        self.assertEqual(revised['recorded_by'], '修订人')
        self.assertTrue(attrs.validate_frozen(self.paths, evidence))
        route(h, endpoint, self.paths)
        self.assertEqual(h.status, 409)
        h.body['version'] = attrs.view(self.paths, slope)['version']
        route(h, endpoint, self.paths)
        self.assertEqual(h.status, 409)

    def test_one_step_validation_conflicts_and_review_failure_leave_no_partial_writes(self):
        slope = self.create()
        body = self.field(slope, confirmed=True)
        for changes in ({'confirmed': 1}, {'confirmed': False}, {'decision': 'reject'}, {'reason': ''},
                        {'actor': ' '}, {'raw_value': ' '}, {'record_revision': 1}, {'source': {}}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                attrs.save_adopted(self.paths, {**body, **changes})
        with patch.object(attrs.attribute_journal, 'save', side_effect=RuntimeError('模拟写入失败')):
            with self.assertRaises(RuntimeError):
                attrs.save_adopted(self.paths, body)
        self.assertEqual(attrs.view(self.paths, slope)['version'], body['version'])
        first = attrs.save_adopted(self.paths, body)
        for changes in ({}, {'raw_value': 30}, {'raw_value': '10', 'unit': 'cm'}):
            with self.subTest(changes=changes), self.assertRaises(attrs.AttributeConflict):
                attrs.save_adopted(self.paths, {**body, 'version': first['version'], **changes})
        self.assertEqual(attrs.view(self.paths, slope)['version'], first['version'])
        later = self.field(slope, confirmed=True, raw_value=30)
        later['source']['observed_at'] = '2026-11-21'
        self.assertEqual(attrs.save_adopted(self.paths, later)['summary']['adopted_attributes'], 2)

    def test_report_handling_is_atomic_and_cannot_claim_a_professional_decision(self):
        slope = self.create()
        catalog = dictionary()
        catalog['sections'][0]['fields'].append({'code': 'remarks'})
        dump(self.paths.attribute_dictionary_file, catalog)
        submission = {'part': '坡顶', 'observer': '记录者', 'description': '上报所见', 'observed_at': '2020-01-01'}
        for description in ('第一次上报', '另一次上报'):
            report = attrs.submit_report(self.paths, slope, {**submission, 'description': description,
                'version': attrs.view(self.paths, slope)['version']})
            action = {'slope_id': slope, 'version': report['version'], 'actor': '档案员', 'reason': '核实现场上报',
                      'decision': 'adopt', 'confirmed': True, 'record_id': report['record']['record_id'],
                      'record_revision': 1, 'professional_acceptance': True, 'raw_value': '篡改值'}
            def submit(_):
                try:
                    return attrs.handle_report(self.paths, action)['record']['raw_value']
                except attrs.AttributeConflict:
                    return 'conflict'
            with ThreadPoolExecutor(max_workers=2) as pool:
                self.assertCountEqual(pool.map(submit, range(2)), [description, 'conflict'])
        evidence = attrs.adopted_evidence(self.paths, slope)
        self.assertCountEqual([r['value'] for r in evidence], ['第一次上报', '另一次上报'])
        self.assertTrue(all(r['review_status'] == 'archive_adopted' and
                            not r['review']['professional_acceptance'] for r in evidence))


if __name__ == '__main__':
    unittest.main()
