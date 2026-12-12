"""Map reads from a temporary library, without a server, model or map provider."""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.parse import urlparse

from slopekg.library import slope_attributes as attrs, slope_identity, slope_library as lib, slope_map
from slopekg.library.slope_library_http import route
from tests import test_slope_library as lifecycle
from tests.test_slope_attributes import seed_legacy_pending


_REVIEW = {'actor': '测试核对人', 'reason': '核对测试坐标来源', 'confirmed': True}
_FIELD = {'kind': 'field_observation', 'observer': '测试测量员', 'observed_at': '2026-10-01',
          'original_description': '起点 WGS84 110.1, 31.2，止点 GCJ02 110.2, 31.3'}


class MapTests(TestCase):
    setUp = lifecycle.SlopeLibraryTests.setUp
    run_data = lifecycle.SlopeLibraryTests.run_data
    confirm_first = lifecycle.SlopeLibraryTests.confirm_first

    def create(self):
        return slope_identity.create(self.paths, {**_REVIEW, 'name': '地图测试边坡', 'attributes': {}})['slope_id']

    def record(self, sid, code, value, *, adopt=True, **options):
        save = attrs.save_adopted if adopt else seed_legacy_pending
        result = save(self.paths, {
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

    def test_get_only_and_missing_coordinates_do_not_open_dossiers(self):
        sid = self.create()
        with lib.database(self.paths) as db:
            db.execute("INSERT INTO slopes VALUES ('p', '待核对', 'pending', '')")
            db.execute("INSERT INTO slopes VALUES ('l', '旧档案', 'legacy', '')")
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
        self.record(sid, first['field_code'], 111, adopt=False,
                    supersedes_record_id=first['record_id'], record_revision=first['revision'])
        end = {'kind': 'end', 'lng': 110.2, 'lat': 31.3, 'crs': 'GCJ02'}
        self.assertEqual(self.get(), [{'id': sid, 'revision': 1, 'points': [start, end], 'reason': ''}])
        slope_identity.update(self.paths, {**_REVIEW, 'slope_id': sid, 'revision': 1, 'attributes': {'side': '右侧'}})
        self.assertEqual(self.get(), [{'id': sid, 'revision': 2, 'points': [], 'reason': 'conflict'}])

    def test_pdf_requires_current_adopted_snapshot(self):
        run = self.run_data('WGS84 110.1 31.2.pdf')
        lib.ingest(self.paths, run)
        sid = self.confirm_first()['id']
        source = attrs.view(self.paths, sid)['candidates'][0]['source']
        for field, value in [('x_or_longitude', 110.1), ('y_or_latitude', 31.2), ('crs', 'WGS84')]:
            refs = [{'physical_page': 1, 'quote': str(value)}]
            self.record(sid, 'start_coordinate.' + field, value, source={**source, 'references': refs})
        self.assertEqual(self.get()[0]['points'], [{'kind': 'start', 'lng': 110.1, 'lat': 31.2, 'crs': 'WGS84'}])
        run['run_id'] = 'new-snapshot'
        lib.ingest(self.paths, run)
        self.assertEqual(self.get()[0]['reason'], 'conflict')

    def test_approved_values_from_different_field_visits_stay_separate(self):
        sid = self.create()
        self.record(sid, 'start_coordinate.crs', 'WGS84', adopt=False)
        self.assertEqual(self.get()[0]['reason'], 'missing')
        self.record(sid, 'start_coordinate.x_or_longitude', 110.1)
        self.record(sid, 'start_coordinate.y_or_latitude', 31.2)
        self.record(sid, 'start_coordinate.crs', 'WGS84', source={**_FIELD, 'observer': '另一位测量员'})
        self.assertEqual(self.get()[0]['reason'], 'incomplete')
        self.record(sid, 'start_coordinate.crs', 'WGS84')
        self.assertEqual(self.get()[0]['points'], [{'kind': 'start', 'lng': 110.1, 'lat': 31.2, 'crs': 'WGS84'}])
        self.record(sid, 'start_coordinate.x_or_longitude', 111.2, item_key='另一位置')
        self.assertEqual(self.get()[0]['reason'], 'conflict')

    def test_never_combine_sources_pages_scopes_or_items(self):
        source = {'kind': 'document_excerpt', 'source_hash': 'pdf', 'binding_id': 'a',
                  'binding_revision': 1, 'snapshot_id': 'snapshot', 'references': [{'physical_page': 2}]}
        records = [{'field_code': 'start_coordinate.' + field, 'raw_value': value, 'unit': '',
                    'admissible': True, 'item_key': 'one', 'source': source, 'fact_scope': {}}
                   for field, value in [('x_or_longitude', 110.1), ('y_or_latitude', 31.2), ('crs', 'WGS 84')]]
        for different in [{'source_hash': 'b'}, {'binding_id': 'b'}, {'binding_revision': 2},
                          {'snapshot_id': 'b'}, {'references': [{'physical_page': 3}]}]:
            altered = {**records[-1], 'source': {**source, **different}}
            self.assertEqual(slope_map._points([*records[:2], altered]), ([], 'incomplete'))
        for different in [{'item_key': 'two'}, {'fact_scope': {'note': 'another time'}}, {'source': _FIELD}]:
            self.assertEqual(slope_map._points([*records[:2], {**records[-1], **different}]), ([], 'incomplete'))
        self.assertEqual(slope_map._points([*records, {**records[0], 'raw_value': 111}]), ([], 'conflict'))

    def test_incompatible_crs_invalid_or_projected_values_are_not_points(self):
        records = [{'field_code': 'end_coordinate.' + field, 'raw_value': value, 'unit': '',
                    'admissible': True, 'item_key': '', 'source': _FIELD, 'fact_scope': {}}
                   for field, value in [('x_or_longitude', 110), ('y_or_latitude', 31), ('crs', 'GCJ02')]]
        for index, value, unit in [(0, 358000, 'm'), (0, 109, '米'), (0, True, ''), (0, '约110.9', ''),
                                   (1, 110, ''), (1, float('nan'), ''), (1, '31~32', ''), (2, 'CGCS2000', ''),
                                   (2, 'WGS84 / UTM 49N', ''), (2, 'BD-09', ''), (2, '未知', '')]:
            with self.subTest(value=value, unit=unit):
                altered = deepcopy(records)
                altered[index].update(raw_value=value, unit=unit)
                self.assertEqual(slope_map._points(altered), ([], 'unsupported'))
        records[0]['raw_value'] = records[1]['raw_value'] = 0
        self.assertEqual(slope_map._points(records), ([], 'unsupported'))
