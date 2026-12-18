"""Map reads from a temporary library, without a server, model or map provider."""
from copy import deepcopy
import sqlite3
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.parse import urlparse

from slopekg.library import slope_attributes as attrs, slope_identity, slope_library as lib, slope_map
from slopekg.library.slope_library_http import route
from tests import test_slope_library as lifecycle


_REVIEW = {'actor': '测试核对人', 'reason': '核对测试坐标来源', 'confirmed': True}
_FIELD = {'kind': 'field_observation', 'observer': '测试测量员', 'observed_at': '2026-10-01',
          'original_description': '起点 WGS84 110.1, 31.2，止点 GCJ02 110.2, 31.3'}


class MapTests(TestCase):
    setUp = lifecycle.SlopeLibraryTests.setUp
    run_data = lifecycle.SlopeLibraryTests.run_data
    confirm_first = lifecycle.SlopeLibraryTests.confirm_first

    def create(self):
        return slope_identity.create(self.paths, {**_REVIEW, 'name': '地图测试边坡', 'attributes': {}})['slope_id']

    def record(self, sid, code, value, **options):
        if not code.endswith('.crs'):
            options.setdefault('unit', '°')
        result = attrs.save_adopted(self.paths, {
            **_REVIEW, 'slope_id': sid, 'version': attrs.view(self.paths, sid)['version'],
            'field_code': code, 'raw_value': value, 'source': _FIELD,
            'fact_scope': {'subject': {'part_raw': '整坡'}}, **options})
        return result['record']

    def get(self):
        handler = Mock(command='GET')
        self.assertTrue(route(handler, urlparse('/api/slope-library/map'), self.paths))
        handler.write_json.assert_called_once()
        self.assertEqual(handler.write_json.call_args.kwargs, {})
        result = handler.write_json.call_args.args[0]
        self.assertEqual(set(result), {'slopes'})
        return result['slopes']

    def test_reference_is_scoped_read_only_and_never_supplies_an_endpoint(self):
        sid = self.create()
        note = '项目区地理坐标东经111°17′40″，北纬31°12′47″'
        self.record(sid, 'remarks', note, unit='', source={'kind':'manual','basis':'调查记录'})
        before = attrs.view(self.paths, sid)
        row, = self.get()
        self.assertFalse(row['points'])
        ref, = row['references']
        self.assertNotIn('page', ref)
        self.assertEqual(ref['quote'], note)
        self.assertAlmostEqual(ref['lng'], 111 + 17/60 + 40/3600)
        self.assertEqual(before, attrs.view(self.paths, sid))
        for key, value in [('x_or_longitude','110.1'),('y_or_latitude','31.2'),('crs','WGS84')]:
            self.record(sid,'start_coordinate.'+key,value)
        row, = self.get()
        self.assertNotIn('references',row)
        self.assertEqual(row['points'],[dict(kind='start',lng=110.1,lat=31.2,crs='WGS84')])

    def test_position_evidence_is_specific_and_complete(self):
        clue = '滑坡区位于南充市南部县G245 碑院镇双寨村鹰嘴崖'
        self.assertEqual(slope_map._reference(clue,'G245')['address'], '南充市南部县碑院镇双寨村')
        for bad in ('G347南德线K230+100',clue,'边坡控制点东经111°北纬33°',
                    '项目区东经111°30′21，北纬31°','项目区东经111°～112°，北纬31°',
                    '项目区东经111°67′北纬32°','项目区经度110，测站纬度31'):
            with self.subTest(bad=bad):
                self.assertIsNone(slope_map._reference(bad,'G347'))

    def test_get_only_and_missing_coordinates_do_not_open_dossiers(self):
        sid = self.create()
        with patch.object(lib, 'detail', side_effect=AssertionError):
            self.assertEqual(self.get(), [{'id': sid, 'revision': 1, 'points': [], 'reason': 'missing'}])
        handler = Mock(command='POST')
        self.assertTrue(route(handler, urlparse('/api/slope-library/map'), self.paths))
        self.assertEqual(handler.write_json.call_args.kwargs['status'], 405)
        handler.read_json_body.assert_not_called()

    def test_independent_endpoints_pending_revision_and_identity_change(self):
        sid = self.create()
        first = self.record(sid, 'start_coordinate.x_or_longitude', '110.1', unit='°')
        self.record(sid, 'start_coordinate.y_or_latitude', 31.2)
        self.record(sid, 'end_coordinate.crs', 'GCJ-02')
        self.assertEqual(self.get()[0]['reason'], 'incomplete')
        self.record(sid, 'start_coordinate.crs', 'EPSG:4326')
        start = {'kind': 'start', 'lng': 110.1, 'lat': 31.2, 'crs': 'WGS84'}
        self.assertEqual(self.get()[0]['points'], [start])
        self.record(sid, 'end_coordinate.x_or_longitude', 110.2)
        self.record(sid, 'end_coordinate.y_or_latitude', '31.3')
        # Incomplete coordinate drafts cannot supersede or coexist with an approved point.
        with lib.database(self.paths) as db, self.assertRaises(sqlite3.IntegrityError):
            db.execute("UPDATE attribute_records SET decision=NULL WHERE record_id=?", (first['record_id'],))
        end = {'kind': 'end', 'lng': 110.2, 'lat': 31.3, 'crs': 'GCJ02'}
        self.assertEqual(self.get(), [{'id': sid, 'revision': 1, 'points': [start, end], 'reason': ''}])
        slope_identity.update(self.paths, {**_REVIEW, 'slope_id': sid, 'revision': 1, 'attributes': {'side': '右侧'}})
        self.assertEqual(self.get(), [{'id': sid, 'revision': 2, 'points': [], 'reason': 'conflict'}])

    def test_manual_observation_survives_rename_but_not_location_change(self):
        sid = self.create()
        source = {'kind':'manual','basis':'人工核实边坡起点 WGS84 110.1, 31.2'}
        for code, value in [('x_or_longitude',110.1), ('y_or_latitude',31.2), ('crs','WGS84')]:
            self.record(sid, 'start_coordinate.' + code, value, source=source)
        point = {'kind':'start','lng':110.1,'lat':31.2,'crs':'WGS84'}
        self.assertEqual(self.get()[0]['points'], [point])
        slope_identity.update(self.paths, {**_REVIEW, 'slope_id': sid, 'revision': 1, 'name': '新档案名'})
        self.assertEqual(self.get()[0]['points'], [point])
        slope_identity.update(self.paths, {**_REVIEW, 'slope_id': sid, 'revision': 2, 'attributes':{'side':'左侧'}})
        self.assertEqual(self.get()[0]['reason'], 'conflict')

    def test_pdf_requires_current_adopted_snapshot(self):
        run = self.run_data('WGS84 110.1 31.2.pdf')
        lib.ingest(self.paths, run)
        sid = self.confirm_first()['id']
        source = {**attrs.view(self.paths, sid)['sources'][0], 'kind': 'document_excerpt'}
        for field, value in [('x_or_longitude', 110.1), ('y_or_latitude', 31.2), ('crs', 'WGS84')]:
            refs = [{'physical_page': 1, 'quote': str(value)}]
            self.record(sid, 'start_coordinate.' + field, value, source={**source, 'references': refs})
        self.assertEqual(self.get()[0]['points'], [{'kind': 'start', 'lng': 110.1, 'lat': 31.2, 'crs': 'WGS84'}])
        run['run_id'] = 'new-snapshot'
        lib.ingest(self.paths, run)
        self.assertEqual(self.get()[0]['points'], [{'kind': 'start', 'lng': 110.1, 'lat': 31.2, 'crs': 'WGS84'}])

    def test_approved_values_from_different_field_visits_stay_separate(self):
        sid = self.create()
        self.assertEqual(self.get()[0]['reason'], 'missing')
        self.record(sid, 'start_coordinate.x_or_longitude', 110.1)
        self.record(sid, 'start_coordinate.y_or_latitude', 31.2)
        crs = self.record(sid, 'start_coordinate.crs', 'WGS84', source={**_FIELD, 'observer': '另一位测量员'})
        self.assertEqual(self.get()[0]['reason'], 'incomplete')
        self.record(sid, 'start_coordinate.crs', 'WGS84', record_id=crs['record_id'],record_revision=crs['revision'])
        self.assertEqual(self.get()[0]['points'], [{'kind': 'start', 'lng': 110.1, 'lat': 31.2, 'crs': 'WGS84'}])

    def test_never_combine_sources_pages_scopes_or_items(self):
        source = {'kind': 'document_excerpt', 'source_hash': 'pdf', 'binding_id': 'a',
                  'binding_revision': 1, 'snapshot_id': 'snapshot', 'source_record_id': 'a', 'references': [{'physical_page': 2}]}
        records = [{'field_code': 'start_coordinate.' + field, 'raw_value': value, 'unit': '' if field == 'crs' else '°',
                    'admissible': True, 'item_key': 'one', 'source': source, 'fact_scope': {}}
                   for field, value in [('x_or_longitude', 110.1), ('y_or_latitude', 31.2), ('crs', 'WGS 84')]]
        objects = {key: {'kind': 'slope', 'label': label} for key, label in [('a', '甲处'), ('b','乙处')]}
        self.assertEqual(len(slope_map._points(records, objects=objects)[0]), 1)
        incomplete = [{**r, 'source': {**source, 'source_record_id': ''}} for r in records]
        self.assertEqual(slope_map._points(incomplete, objects=objects), ([], 'unsupported'))
        for different in [{'source_hash': 'b'}, {'binding_id': 'b'}, {'binding_revision': 2},
                          {'snapshot_id': 'b'}, {'source_record_id': 'b'}, {'references': [{'physical_page': 3}]}]:
            altered = {**records[-1], 'source': {**source, **different}}
            self.assertEqual(slope_map._points([*records[:2], altered], objects=objects), ([], 'incomplete'))
        for different in [{'item_key': 'two'}, {'fact_scope': {'note': 'another time'}}, {'source': _FIELD}]:
            self.assertEqual(slope_map._points([*records[:2], {**records[-1], **different}], objects=objects), ([], 'incomplete'))
        self.assertEqual(slope_map._points([*records, {**records[0], 'raw_value': 111}], objects=objects), ([], 'conflict'))

    def test_survey_control_points_and_non_endpoint_children_never_reach_map(self):
        source = {'kind': 'document_excerpt', 'source_hash': 'pdf', 'binding_id': 'b',
                  'binding_revision': 1, 'snapshot_id': 's', 'source_record_id': 'b', 'references': [{'physical_page': 2}]}
        rows = [{'field_code': 'start_coordinate.' + field, 'raw_value': value, 'unit': '',
                 'admissible': True, 'item_key': '', 'source': source, 'fact_scope': {}}
                for field, value in [('x_or_longitude', '110.1°'), ('y_or_latitude', '31.2度'), ('crs', 'WGS84')]]
        for kind, label in [('survey_point', 'A1'), ('control_point', '边坡起点'), ('slope', '测量控制点'),
                            ('end_point', '终点'), ('monitoring_point', '监测点A')]:
            with self.subTest(kind=kind):
                objects = {'b': {'kind': kind, 'label': label}}
                self.assertEqual(slope_map._points(rows, objects=objects), ([], 'unsupported'))
        objects = {'b': {'kind': 'start_point', 'label': '边坡起点'}}
        self.assertEqual(slope_map._points(rows, objects=objects)[0][0]['lng'], 110.1)
        for change in [{'fact_scope': {'subject': {'part_raw': '控制点 H1'}}},
                       {'source': {**_FIELD, 'original_description': '控制点经纬度'}},
                       {'candidate_reference': {'raw_field': '控制点经度'}}]:
            checked = [{**rows[0], **change}, *rows[1:]]
            self.assertEqual(slope_map._points(checked, objects=objects), ([], 'unsupported'))

    def test_incompatible_crs_invalid_or_projected_values_are_not_points(self):
        records = [{'field_code': 'end_coordinate.' + field, 'raw_value': value, 'unit': '' if field == 'crs' else '°',
                    'admissible': True, 'item_key': '', 'source': _FIELD, 'fact_scope': {}}
                   for field, value in [('x_or_longitude', 110), ('y_or_latitude', 31), ('crs', 'GCJ02')]]
        self.assertEqual(slope_map._points(records), ([{'kind':'end','lng':110,'lat':31,'crs':'GCJ02'}], ''))
        for index, value, unit in [(0, 110, ''), (0, '110°', 'm'), (0, 358000, 'm'), (0, 109, '米'), (0, True, '°'), (0, '约110.9', '°'),
                                   (1, 110, '°'), (1, float('nan'), '°'), (1, '31~32', '°'), (2, 'CGCS2000', ''),
                                   (2, 'WGS84 / UTM 49N', ''), (2, 'BD-09', ''), (2, '未知', '')]:
            with self.subTest(value=value, unit=unit):
                altered = deepcopy(records)
                altered[index].update(raw_value=value, unit=unit)
                self.assertEqual(slope_map._points(altered), ([], 'unsupported'))
        records[0]['raw_value'] = records[1]['raw_value'] = 0
        self.assertEqual(slope_map._points(records), ([], 'unsupported'))
