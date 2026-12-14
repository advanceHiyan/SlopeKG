"""Local PDF/field records exercise durable versions, adoption and scope checks."""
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


def seed_legacy_pending(paths, body):
    """Reproduce the stored shape of an older pending entry without exposing a draft API."""
    detail = lib.detail(paths, slope_id=body['slope_id'])
    current = attrs.view(paths, body['slope_id'])
    row = attrs._build_record(paths, body, detail, attrs.attribute_contract.contract(paths), {},
                              {r['record_id']: r for r in current['records']})
    with lib.database(paths) as db:
        attrs._insert_record(db, row)
    result = attrs.view(paths, row['slope_id'])
    return {**result, 'record': next(r for r in result['records'] if r['record_id'] == row['record_id'])}


def seed_legacy_review(paths, row, decision):
    with lib.database(paths) as db:
        attrs._insert_review(db, row, decision, '历史核对人', '历史审核记录')
    result = attrs.view(paths, row['slope_id'])
    return {**result, 'record': next(r for r in result['records'] if r['record_id'] == row['record_id'])}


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

    def test_pdf_candidate_keeps_original_and_can_only_be_adopted_with_valid_source(self):
        dump(self.paths.attribute_dictionary_file, dictionary())
        lib.ingest(self.paths, self.run_data('native-survey-original.pdf'))
        slope = self.confirm_first()['id']
        before = deepcopy(lib.detail(self.paths, slope_id=slope)['sources'])
        view = attrs.view(self.paths, slope)
        candidate = view['candidates'][0]
        self.assertEqual(candidate['field_code'], 'height')
        adopted = attrs.save_adopted(self.paths, {'slope_id': slope, 'version': view['version'], 'confirmed': True,
            'candidate_id': candidate['candidate_id'], 'field_code': candidate['field_code'],
            'actor': '录入人', 'reason': '按原页核对', 'fact_scope': {'subject': {'part_raw': '整坡'}}})
        self.assertEqual(adopted['record']['raw_value'], 10)
        self.assertEqual(lib.detail(self.paths, slope_id=slope)['sources'], before)
        ev = attrs.adopted_evidence(self.paths, slope)[0]
        self.assertEqual(ev['page'], 1)
        bad = {**self.field(slope), 'source': {**candidate['source'], 'references': [{'physical_page': 1, 'quote': 'invented'}]}}
        with self.assertRaisesRegex(ValueError, '引句'):
            attrs.save_adopted(self.paths, bad)

    def test_versions_never_overwrite_old_record_or_frozen_evidence(self):
        slope = self.create()
        adopted = attrs.save_adopted(self.paths, self.field(slope))
        old = deepcopy(attrs.adopted_evidence(self.paths, slope)[0])
        revised = seed_legacy_pending(self.paths, self.field(slope,
            raw_value='复核约 11 米', record_id=adopted['record']['record_id'], record_revision=1))
        self.assertEqual(revised['record']['revision'], 2)
        self.assertEqual(revised['record']['changes'][0]['changes']['raw_value']['before'], '约 10 米')
        self.assertEqual(revised['record']['status'], 'pending')
        self.assertEqual(revised['record']['effective_revision'], 1)
        self.assertEqual(attrs.validate_frozen(self.paths, old), [])
        self.assertEqual(attrs.adopted_evidence(self.paths, slope)[0]['value'], '约 10 米')
        self.assertEqual(old['value'], '约 10 米')
        seed_legacy_review(self.paths, revised['record'], 'adopt')
        self.assertEqual(attrs.adopted_evidence(self.paths, slope)[0]['value'], '复核约 11 米')
        self.assertTrue(attrs.validate_frozen(self.paths, old))

    def test_rejecting_adopted_revision_never_silently_restores_ancestor(self):
        slope = self.create()
        old = attrs.save_adopted(self.paths, self.field(slope))
        new = attrs.save_adopted(self.paths, self.field(slope, raw_value='11 米',
                            record_id=old['record']['record_id'], record_revision=1))
        rejected = seed_legacy_review(self.paths, new['record'], 'reject')
        self.assertEqual(attrs.adopted_evidence(self.paths, slope), [])
        self.assertEqual(rejected['record']['changes'][0]['changes']['raw_value']['before'], old['record']['raw_value'])
        restored = attrs.save_adopted(self.paths, self.field(slope, raw_value='约 10 米',
                            record_id=old['record']['record_id'], record_revision=2))
        self.assertEqual(restored['record']['revision'], 3)
        self.assertEqual(attrs.adopted_evidence(self.paths, slope)[0]['attribute_revision'], 3)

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
        old = seed_legacy_pending(self.paths, self.field(slope, raw_value='约 99 米'))
        seed_legacy_review(self.paths, old['record'], 'adopt')
        view = attrs.view(self.paths, slope)
        self.assertEqual(sum(bool(r['issues']) for r in view['records']), 2)
        self.assertEqual(len(attrs.adopted_evidence(self.paths, slope)), 2)

    def test_unknown_and_unmapped_facts_are_retained_without_forced_field_or_grade(self):
        dump(self.paths.attribute_dictionary_file, dictionary())
        run = self.run_data()
        run['documents'][0]['facts'][0].update(field='任意原文现象', value='目前不明')
        lib.ingest(self.paths, run)
        slope = self.confirm_first()['id']
        candidate = attrs.view(self.paths, slope)['candidates'][0]
        self.assertIsNone(candidate['field_code'])
        self.assertEqual(candidate['raw_value'], '目前不明')
        self.assertFalse(candidate['selectable'])

    def test_deferred_classification_still_collects_raw_repeated_items(self):
        slope = self.create()
        body = self.field(slope, field_code='items.kind', raw_value='自制排水护罩', item_key='坡脚第1处')
        result = attrs.save_adopted(self.paths, body)
        self.assertEqual(result['record']['normalization_status'], 'pending_definition')
        self.assertIsNone(result['record']['normalized_value'])
        with self.assertRaisesRegex(ValueError, '重复记录'):
            attrs.save_adopted(self.paths, self.field(slope, field_code='items.kind', raw_value='未知'))

    def test_proposed_field_can_save_and_adopt_original_without_approving_its_classification(self):
        slope = self.create()
        body = self.field(slope, field_code='proposal', raw_value='尚未核查，不确定是否存在')
        result = attrs.save_adopted(self.paths, body)
        self.assertEqual(result['record']['raw_value'], '尚未核查，不确定是否存在')
        self.assertEqual(result['record']['normalization_status'], 'pending_definition')
        self.assertIsNone(result['record']['normalized_value'])
        evidence = attrs.adopted_evidence(self.paths, slope)
        self.assertEqual(evidence[0]['value'], '尚未核查，不确定是否存在')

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

    def test_reference_revision_uses_the_same_adoption_and_no_automatic_fallback(self):
        slope = self.create()
        old = attrs.save_adopted(self.paths, self.reference(slope))
        revised = seed_legacy_pending(self.paths, self.reference(slope, raw_value=['https://example.test/new'],
            record_id=old['record']['record_id'], record_revision=1))
        self.assertEqual(revised['record']['effective_record']['raw_value'], ['https://example.test/monitoring'])
        adopted = seed_legacy_review(self.paths, revised['record'], 'adopt')
        rejected = seed_legacy_review(self.paths, adopted['record'], 'reject')
        self.assertEqual(rejected['adopted_records'], [])
        self.assertEqual(rejected['record']['changes'][0]['changes']['raw_value']['before'], ['https://example.test/monitoring'])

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

    def test_identity_change_and_reassignment_invalidate_adopted_attribute(self):
        dump(self.paths.attribute_dictionary_file, dictionary())
        lib.ingest(self.paths, self.run_data())
        slope = self.confirm_first()['id']
        view = attrs.view(self.paths, slope)
        candidate = view['candidates'][0]
        attrs.save_adopted(self.paths, {'slope_id': slope, 'version': view['version'], 'confirmed': True,
            'candidate_id': candidate['candidate_id'], 'field_code': 'height', 'actor': '录入人', 'reason': '按原页'})
        ev = attrs.adopted_evidence(self.paths, slope)[0]
        identity.update(self.paths, {'slope_id': slope, 'revision': 1, 'attributes': {}, 'name': '更正名称',
                                    'actor': '核对人', 'reason': '更正主档', 'confirmed': True})
        self.assertEqual(attrs.adopted_evidence(self.paths, slope), [])
        self.assertTrue(attrs.validate_frozen(self.paths, ev))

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

    def test_legacy_values_are_readable_without_automatic_approval_or_backfill(self):
        dump(self.paths.attribute_dictionary_file, dictionary())
        dump(self.paths.graph_json, {'nodes': [{'id': 'old', 'type': 'Slope', 'label': '既有边坡',
                                               'props': {'slope_height_raw': '历史约 20 米'}}]})
        dump(self.paths.slope_overrides_json, {'records': {'old': {'fields': {'groundwater': '历史渗水描述'}}}})
        view = attrs.view(self.paths, 'old')
        self.assertEqual(len(view['legacy']), 2)
        self.assertEqual(view['records'], [])
        self.assertEqual(attrs.adopted_evidence(self.paths, 'old'), [])
        saved = attrs.save_adopted(self.paths, self.field('old'))
        self.assertEqual(saved['record']['slope_id'], 'old')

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
        self.assertEqual((revised['revision'], revised['effective_revision']), (2, 2))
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
        with patch.object(attrs, '_insert_review', side_effect=RuntimeError('模拟写入失败')):
            with self.assertRaises(RuntimeError):
                attrs.save_adopted(self.paths, body)
        self.assertEqual(attrs.view(self.paths, slope)['version'], body['version'])
        first = attrs.save_adopted(self.paths, body)
        for changes in ({}, {'raw_value': 30}, {'unit': 'cm'}):
            with self.subTest(changes=changes), self.assertRaises(attrs.AttributeConflict):
                attrs.save_adopted(self.paths, {**body, 'version': first['version'], **changes})
        self.assertEqual(attrs.view(self.paths, slope)['version'], first['version'])
        later = self.field(slope, confirmed=True, raw_value=30)
        later['source']['observed_at'] = '2026-11-21'
        self.assertEqual(attrs.save_adopted(self.paths, later)['summary']['adopted_attributes'], 2)

    def test_one_step_pdf_candidate_cannot_be_reused_or_detached_from_the_original(self):
        dump(self.paths.attribute_dictionary_file, dictionary())
        lib.ingest(self.paths, self.run_data('native-one-step.pdf'))
        slope = self.confirm_first()['id']
        view = attrs.view(self.paths, slope)
        candidate = view['candidates'][0]
        body = {'slope_id': slope, 'version': view['version'], 'confirmed': True,
                'candidate_id': candidate['candidate_id'], 'field_code': 'height',
                'actor': '录入人', 'reason': '核对原件', 'fact_scope': {'subject': {'part_raw': '整坡'}}}
        with self.assertRaisesRegex(ValueError, '来源'):
            attrs.save_adopted(self.paths, {**self.field(slope), **body})
        with self.assertRaisesRegex(ValueError, '引句'):
            attrs.save_adopted(self.paths, {**body, 'source': {**candidate['source'],
                'references': [{'physical_page': 1, 'quote': 'invented'}]}})
        with patch.object(lib, 'source_file', wraps=lib.source_file) as opened:
            adopted = attrs.save_adopted(self.paths, body)
        self.assertEqual(opened.call_count, 1)
        body['version'] = adopted['version']
        with self.assertRaises(attrs.AttributeConflict):
            attrs.save_adopted(self.paths, {**body, 'item_key': '另一条'})
        del body['candidate_id']
        corrected = attrs.save_adopted(self.paths, {**body, 'raw_value': '约10米', 'unit': 'm',
            'record_id': adopted['record']['record_id'], 'record_revision': 1,
            'source': adopted['record']['source']})
        self.assertEqual(corrected['record']['candidate_reference'], candidate)
        self.assertEqual(corrected['record']['source'], adopted['record']['source'])
        self.assertEqual(corrected['record']['changes'][0]['changes']['raw_value']['before'], 10)

    def test_one_step_reference_does_not_promote_or_replace_pending_observations(self):
        catalog = dictionary()
        catalog['sections'][0]['fields'].append({'code': 'remarks'})
        dump(self.paths.attribute_dictionary_file, catalog)
        run = self.run_data('native-with-figure.pdf')
        run['documents'][0]['archived_figures'] = [{'page': 1, 'bbox': [0, 0, .5, .5], 'caption': '原图'}]
        lib.ingest(self.paths, run)
        slope = self.confirm_first()['id']
        pending = attrs.submit_report(self.paths, slope, {
            'version': attrs.view(self.paths, slope)['version'], 'observer': '观察人',
            'observed_at': '2020-01-01', 'part': '坡脚', 'description': '已登记'})
        option = pending['reference_options']['archived_figures'][0]
        ref = {k: option[k] for k in ('binding_id', 'snapshot_id', 'index')}
        with patch.object(lib, 'source_file', wraps=lib.source_file) as opened:
            saved = attrs.save_adopted(self.paths, self.reference(slope, 'photo', [ref], confirmed=True))
        self.assertEqual(opened.call_count, 1)
        self.assertEqual(saved['record']['source']['verified_assets'][0]['caption'], '原图')
        with self.assertRaises(attrs.AttributeConflict):
            attrs.save_adopted(self.paths, self.reference(slope, 'photo', [ref], confirmed=True))
        links = attrs.save_adopted(self.paths, self.reference(slope, confirmed=True))
        self.assertEqual(links['summary']['adopted_references'], 2)
        self.assertEqual(links['summary']['pending'], 1)
        self.assertEqual(attrs.adopted_evidence(self.paths, slope), [])
        reviewed = attrs.handle_report(self.paths, {
            'slope_id': slope, 'version': links['version'], 'confirmed': True, 'decision': 'adopt',
            'record_id': pending['record']['record_id'], 'record_revision': 1, 'actor': '记录人', 'reason': '核实上报'})
        self.assertEqual(reviewed['summary']['adopted_attributes'], 1)
        self.assertEqual(reviewed['summary']['pending'], 0)

    def test_only_genuine_reports_are_listed_or_handled_even_for_older_unmarked_rows(self):
        slope = self.create()
        other = self.create('其他边坡')
        catalog = dictionary()
        catalog['sections'][0]['fields'].append({'code': 'remarks'})
        dump(self.paths.attribute_dictionary_file, catalog)
        body = self.field(slope, field_code='remarks', unit='', actor='观察人')
        body['raw_value'] = body['source']['original_description']
        ordinary = seed_legacy_pending(self.paths, body)['record']
        body['reason'] = '从查边坡页面登记现场所见，待核对'
        report = seed_legacy_pending(self.paths, body)['record']
        self.assertFalse(ordinary['is_field_report'])
        self.assertTrue(report['is_field_report'])
        notes = field_notes(self.paths, slope)
        self.assertEqual(len(notes['records']), 1)
        action = {'slope_id': slope, 'version': notes['version'], 'actor': '处理人', 'reason': '核实上报',
                  'decision': 'adopt', 'confirmed': True, 'record_id': report['record_id'], 'record_revision': 1}
        with self.assertRaises(attrs.AttributeConflict):
            attrs.handle_report(self.paths, {**action, 'record_id': ordinary['record_id'], 'is_field_report': True})
        with self.assertRaises(attrs.AttributeConflict):
            attrs.handle_report(self.paths, {**action, 'slope_id': other, 'version': attrs.view(self.paths, other)['version']})
        correction = {**body, 'version': notes['version'], 'raw_value': '档案修正',
                      'record_id': report['record_id'], 'record_revision': 1}
        with self.assertRaises(attrs.AttributeConflict):
            attrs.save_adopted(self.paths, correction)
        result = attrs.handle_report(self.paths, action)
        self.assertEqual(result['record']['status'], 'adopted')
        self.assertEqual(result['summary']['pending'], 1)
        original = field_notes(self.paths, slope)['records']
        attrs.save_adopted(self.paths, {**correction, 'version': result['version']})
        self.assertEqual(field_notes(self.paths, slope)['records'], original)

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
