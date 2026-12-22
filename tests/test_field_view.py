"""Field notes share the archive lifecycle. Photo leads never become bindings."""
from datetime import date, timedelta
import unittest
from urllib.parse import urlparse

from slopekg.assessment.professional_archive import field_report as archive_excerpts
from slopekg.library import field_report, slope_attributes, slope_identity
from slopekg.library.slope_library_http import route
from tests import test_slope_library as lifecycle


class FieldTests(unittest.TestCase):
    setUp = lifecycle.SlopeLibraryTests.setUp

    def test_thumbnail_uses_whole_embedded_image_only_for_unique_match(self):
        from unittest.mock import Mock
        import fitz
        page = Mock(rotation=0, rect=fitz.Rect(0, 0, 500, 400))
        clip = fitz.Rect(65, 80, 350, 260)
        full = fitz.Rect(100, 70, 390, 320)
        page.get_image_info.return_value = [{'bbox': tuple(full)}, {'bbox': tuple(page.rect)}]
        self.assertEqual(field_report.photo_rectangle(page, clip), full)
        page.get_image_info.return_value.append({'bbox': (70, 80, 200, 250)})
        self.assertEqual(field_report.photo_rectangle(page, clip), clip)

    def create(self):
        self.slope_id = slope_identity.create(self.paths, {
            'name': '现场验收虚拟边坡', 'attributes': {}, 'actor': '前端验收',
            'reason': '测试', 'confirmed': True})['slope_id']

    def notes(self, body=None, status=200):
        class Handler:
            command = 'GET' if body is None else 'POST'

            def read_json_body(self):
                return body

            def write_json(self, payload, status=200):
                self.result, self.status = payload, status
        handler = Handler()
        route(handler, urlparse('/api/slope-library/field-notes?slope_id=' + self.slope_id), self.paths)
        self.assertEqual(handler.status, status, handler.result)
        return handler.result

    def test_archive_and_refresh_never_self_approve_or_duplicate(self):
        self.create()
        initial = self.notes()
        self.assertEqual(initial['records'], [])
        body = dict(observer='前端验收', part='【验收】虚拟坡脚', observed_at='2026-12-12',
                    description='路上有落石（虚拟验收，无实际情况）', version=initial['version'],
                    status='adopted', decision='adopt')
        body['observed_at'] = min(body['observed_at'], date.today().isoformat())
        # A field code is meaningful on a structured report. An unknown one
        # must not silently turn into a free-text note.
        self.notes({**body, 'field_code':'height'}, 400)
        self.assertEqual(self.notes(), initial)
        saved = self.notes(body)
        self.assertEqual(saved, self.notes())
        self.assertEqual(saved['records'][0]['status'], 'pending')
        self.assertNotIn('observer', saved['records'][0])
        self.notes(body, 409)
        view = slope_attributes.view(self.paths, self.slope_id)
        self.assertEqual(len(view['records']), 1)
        record = view['records'][0]
        self.assertEqual(record['field_code'], 'remarks')
        self.assertEqual(record['fact_scope']['subject']['part_raw'], body['part'])
        self.assertEqual(record['source']['kind'], 'field_observation')
        self.assertEqual(view['summary']['adopted'], 0)
        self.assertEqual(archive_excerpts(self.paths, self.slope_id)['evidence'], [])

    def test_structured_measurement_cannot_be_self_approved(self):
        self.create()
        initial = self.notes()
        body = dict(observer='前端验收', part='坡面A', observed_at=date.today().isoformat(),
                    description='虚拟量测，坡高约 28m', version=initial['version'],
                    status='adopted', field_code='slope_height_m', raw_value='约28m', decision='adopt')
        saved = self.notes(body)
        self.assertEqual(saved, self.notes())
        self.assertEqual(saved['records'][0]['status'], 'pending')
        self.notes(body, 409)
        view = slope_attributes.view(self.paths, self.slope_id)
        row, = view['records']
        self.assertEqual(row['field_code'], 'slope_height_m')
        self.assertEqual(row['normalized_value'], {'value':'28','unit':'m','about':True})
        self.assertFalse(archive_excerpts(self.paths, self.slope_id)['evidence'])

    def test_invalid_date_blank_or_malformed_report_is_not_saved(self):
        self.create()
        initial = self.notes()
        body = dict(observer='验收', part='坡顶', description='验收', observed_at=date.today().isoformat(),
                    version=initial['version'])
        for bad in (dict(part=' '), dict(observer=' '), dict(description=''), dict(observed_at='?'),
                    dict(observed_at=(date.today()+timedelta(days=1)).isoformat())):
            self.notes({**body, **bad}, 400)
        self.assertEqual(initial, self.notes())

    def test_photo_requires_explicit_link_and_page_with_usable_evidence(self):
        attrs = {'start_station_m': 123456, 'end_station_m': 124012, 'route_code': 'G12', 'side': '左侧'}
        captions = ['图 1 G12 K123+456~124+012 左侧', '图 2 未注明位置',
                    'K123+456~K124+012 右侧', 'G34 K123+456~124+012', 'K123+455~124+012',
                    'K123+456~124+012 和 K124+012~125+000', 'K123+456~124+012']
        photos = [dict(caption=s, page=7 if i != 6 else 8, kind='photo') for i, s in enumerate(captions)]
        detail = dict(slope={'id':'s'}, identity=dict(attributes=attrs, revision=1),
                      sources=[dict(id='bound', identity_ready=True, snapshot=dict(id='snap', figures=photos))])
        source = dict(kind='document_excerpt', document='测试', snapshot_id='snap', source_hash='sha',
                      references=[dict(physical_page=7, quote='天然工况'),dict(physical_page=7, quote='1.05')])
        row = dict(admissible=True, identity_ready=True, review_status='archive_adopted',
                   source=source, field='稳定系数',field_code='stability.factor',value='1.05',unit='1',
                   item_key='W1',fact_scope={'subject':{'part_raw':'中部'},'scenario':{'raw':'天然'},
                                            'observation_time':{'raw':''},'role':'computed'})
        view = field_report.project(detail, dict(evidence=[row, {**row,'admissible':False,'page':8}]))
        self.assertEqual(view['photos'], [])
        linked = [dict(snapshot_id='snap',binding_id=b,index=i) for b,i in [('bound',1),('other',0),('bound',6)]]
        view = field_report.project(detail, dict(evidence=[row], figures=linked))
        self.assertEqual([photo['index'] for photo in view['photos']], [1])
        self.assertEqual(len(view['evidence']), 1)
        self.assertEqual(view['evidence'][0]['quote'],'天然工况 … 1.05')
        self.assertEqual(view['evidence'][0]['label'],'W1 · 中部 · 天然')
        self.assertEqual(view['evidence'][0]['value'],'1.05')
        detail['identity']['revision'] = 0
        with self.assertRaises(ValueError):
            field_report.project(detail, dict(evidence=[row]))
