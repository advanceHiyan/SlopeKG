"""SQLite transactions on small, temporary slope archives. No inference or services."""
from concurrent.futures import ThreadPoolExecutor
import unittest
from unittest.mock import patch

from slopekg.DSHscan.gateway import dump
from slopekg.library import slope_attributes as attrs, slope_library as lib
from tests import test_slope_attributes as fixture
from tests.test_attribute_contract import dictionary


class BatchTests(unittest.TestCase):
    setUp = fixture.SlopeAttributeTests.setUp
    run_data = fixture.SlopeAttributeTests.run_data
    confirm_first = fixture.SlopeAttributeTests.confirm_first
    field = fixture.SlopeAttributeTests.field
    reference = fixture.SlopeAttributeTests.reference

    def prepare(self, bind=True, **second):
        dump(self.paths.attribute_dictionary_file, dictionary())
        run = self.run_data('batch-attribute-survey.pdf')
        facts = run['documents'][0]['facts']
        facts[0].update(scope='坡脚', time='2021-09', condition='暴雨工况')
        facts.append({**facts[0], 'id': 'f2', 'scope': '坡顶', **second})
        lib.ingest(self.paths, run)
        if bind:
            self.slope = self.confirm_first()['id']
            return attrs.view(self.paths, self.slope)

    def body(self, view, items=None):
        if items is None:
            items = [{'candidate_id': c['candidate_id']} for c in view['candidates']]
        return {'slope_id': self.slope, 'version': view['version'], 'actor': '复核人',
                'reason': '对照原文及坡体部位', 'confirmed': True, 'items': items}

    @staticmethod
    def edit(row, value):
        return {'record_id': row['record_id'], 'record_revision': row['revision'], 'raw_value': value}

    def test_adoption_and_revision_share_one_pdf_check_per_transaction(self):
        body = self.body(self.prepare())
        body['items'][1]['raw_value'] = '原文约10米'
        with patch.object(lib, 'source_file', wraps=lib.source_file) as opened:
            first = attrs.batch_adopt(self.paths, body)
        self.assertEqual(opened.call_count, 1)
        self.assertEqual(first['adopted_count'], 2)
        self.assertEqual(first['summary']['adopted_attributes'], 2)
        self.assertEqual({r['fact_scope']['subject']['part_raw'] for r in first['records']}, {'坡脚', '坡顶'})
        for r in first['records']:
            self.assertEqual(r['fact_scope']['observation_time']['raw'], '')
            self.assertEqual(r['fact_scope']['scenario']['status'], 'unknown')
            self.assertEqual(r['candidate_reference']['reported_scope']['time'], '2021-09')
            self.assertEqual(r['candidate_reference']['raw_value'], 10)
            self.assertEqual(r['reviews'][0]['actor'], '复核人')
        edited = self.body(first, [self.edit(r, '更正后的记录') for r in first['records']])
        with patch.object(lib, 'source_file', wraps=lib.source_file) as opened:
            revised = attrs.batch_adopt(self.paths, edited)
        self.assertEqual(opened.call_count, 1)
        self.assertEqual(set(revised['adopted_ids']), set(first['adopted_ids']))
        for r in revised['records']:
            self.assertEqual(r['revision'], 2)
            self.assertEqual(len(r['history']), 1)
            self.assertEqual(r['history'][0]['revision'], 1)
            self.assertEqual(r['history'][0]['candidate_reference'], r['candidate_reference'])
            self.assertEqual(r['history'][0]['source'], r['source'])
            self.assertEqual(r['history'][0]['reviews'][0]['decision'], 'adopt')
        self.assertTrue(all(c['existing_record_id'] for c in revised['candidates']))
        with self.assertRaises(attrs.AttributeConflict):
            attrs.batch_adopt(self.paths, self.body(revised))
        with self.assertRaises(attrs.AttributeConflict):
            attrs.batch_adopt(self.paths, {**edited, 'version': revised['version']})

    def test_missing_confirmation_duplicate_foreign_or_tampered_sources_are_atomic(self):
        body = self.body(self.prepare())
        first = body['items'][0]
        for changes in ({'actor': ''}, {'reason': ''}, {'confirmed': 1}, {'version': 'stale'},
                        {'items': [first, first]}, {'items': [first, {'candidate_id': 'foreign'}]},
                        {'items': [{**first, 'source': {}}]}, {'items': [{**first, 'field_code': 'photo'}]}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                attrs.batch_adopt(self.paths, {**body, **changes})
        self.assertEqual(attrs.view(self.paths, self.slope)['records'], [])

    def test_invalid_second_excerpt_prevents_partial_adoption(self):
        view = self.prepare(evidence={'physical_page': 1, 'quote': 'invented text'})
        with self.assertRaisesRegex(ValueError, '第 2 项.*引句'):
            attrs.batch_adopt(self.paths, self.body(view))
        self.assertEqual(attrs.view(self.paths, self.slope)['version'], view['version'])

    def test_adopting_pdf_attributes_preserves_existing_attachment_on_same_file(self):
        dump(self.paths.attribute_dictionary_file, dictionary())
        run = self.run_data('batch-attribute-with-figure.pdf')
        run['documents'][0]['archived_figures'] = [
            {'page': 1, 'bbox': [0, 0, .5, .5], 'caption': '现场照片', 'kind': 'photo'}]
        lib.ingest(self.paths, run)
        self.slope = self.confirm_first()['id']
        option = attrs.view(self.paths, self.slope)['reference_options']['archived_figures'][0]
        ref = {k: option[k] for k in ('binding_id', 'snapshot_id', 'index')}
        saved = attrs.save_adopted(self.paths, self.reference(self.slope, 'photo', [ref]))
        with patch.object(lib, 'source_file', wraps=lib.source_file) as opened:
            result = attrs.batch_adopt(self.paths, self.body(saved))
        self.assertEqual(opened.call_count, 1)
        self.assertEqual(result['summary']['adopted_references'], 1)
        self.assertEqual(result['summary']['adopted_attributes'], 1)
        self.assertEqual(result['reference_options'], saved['reference_options'])

    def test_no_bulk_adoption_of_unreadable_scan_or_failed_identity(self):
        view = self.prepare()
        c = view['candidates'][0]
        contract = attrs.attribute_contract.contract(self.paths)
        self.assertIn('归属', attrs.candidate_blocker({**c, 'identity_ready': False}, contract))
        with attrs.PdfChecks(self.paths) as checks:
            checks.pages[c['source']['source_hash'], 1] = ''
            self.assertIn('原页', attrs.candidate_blocker(c, contract, checks=checks))

    def test_unknown_field_needs_explicit_classification_and_repeated_item_identity(self):
        body = self.body(self.prepare(field='原文的自由观察'))
        with self.assertRaisesRegex(ValueError, '字典字段'):
            attrs.batch_adopt(self.paths, body)
        body['items'][1]['field_code'] = 'items.kind'
        with self.assertRaisesRegex(ValueError, '重复项'):
            attrs.batch_adopt(self.paths, body)
        body['items'][1]['item_key'] = '坡顶第1处'
        result = attrs.batch_adopt(self.paths, body)
        self.assertEqual(result['adopted_count'], 2)

    def test_candidate_part_note_extends_original_scope_and_cannot_edit_an_existing_record(self):
        view = self.prepare(field='未分类描述', fact_scope={'subject': {'part_raw': '北段坡顶'}})
        item = {'candidate_id': view['candidates'][1]['candidate_id'], 'field_code': 'height'}
        for note in (' ', '部' * 301, 2):
            with self.subTest(note=note), self.assertRaises(ValueError):
                attrs.batch_adopt(self.paths, self.body(view, [{**item, 'part_note': note}]))
        result = attrs.batch_adopt(self.paths, self.body(view, [{**item, 'part_note': ' 第二级 '}]))
        row = result['records'][0]
        self.assertEqual(row['fact_scope']['subject']['part_raw'], '北段坡顶；第二级')
        self.assertEqual(row['candidate_reference']['fact_scope']['subject']['part_raw'], '北段坡顶')
        with self.assertRaises(ValueError):
            attrs.batch_adopt(self.paths, self.body(result, [{**self.edit(row, 12), 'part_note': '新部位'}]))
        self.assertEqual(attrs.view(self.paths, self.slope)['version'], result['version'])

    def shared_setup(self):
        source = dictionary()
        source['sections'][0]['fields'].extend({'code': code} for code in sorted(attrs.SHARED_FIELD_CODES))
        dump(self.paths.attribute_dictionary_file, source)
        run = self.run_data('East Road Province-A City-B County-C.pdf')
        lib.ingest(self.paths, run)
        self.slope = self.confirm_first()['id']
        bound = attrs.view(self.paths, self.slope)['sources'][0]
        return {'field_code': 'route_name', 'raw_value': 'East Road',
                'physical_page': 1, 'quote': 'East  Road Province-A City-B County-C',
                'binding_id': bound['binding_id'], 'snapshot_id': bound['snapshot_id']}

    def save_shared(self, items):
        with lib.database(self.paths) as db, attrs.PdfChecks(self.paths, db=db) as checks:
            db.execute('BEGIN IMMEDIATE')
            detail = lib.detail(self.paths, slope_id=self.slope, db=db, compact=True)
            return attrs.append_shared_in_transaction(db, self.paths, detail, items, '整理人', '逐页核对', checks)

    def test_shared_metadata_validates_every_value_against_one_original_page(self):
        row = self.shared_setup()
        values = {'route_name': 'EastRoad', 'administrative_division.province': 'Province-A',
                  'administrative_division.city': 'City-B', 'administrative_division.county_or_district': 'County-C'}
        rows = [{**row, 'field_code': code, 'raw_value': value} for code, value in values.items()]
        with patch.object(lib, 'source_file', wraps=lib.source_file) as opened:
            self.assertEqual(self.save_shared(rows), 4)
        self.assertEqual(opened.call_count, 1)
        adopted = attrs.adopted_evidence(self.paths, self.slope)
        self.assertEqual({r['field_code']: r['value'] for r in adopted}, values)
        for r in adopted:
            self.assertEqual(r['fact_scope']['subject']['part_raw'], '报告所列路段')
            self.assertEqual(r['source']['verification'], 'native_text_match')
            self.assertEqual(r['review']['method'], 'batch')
            self.assertEqual(r['review_status'], 'archive_adopted')
        with self.assertRaises(attrs.AttributeConflict):
            self.save_shared([row])

    def test_shared_metadata_rejects_forged_or_pending_values_before_writing(self):
        row = self.shared_setup()
        second = {**row, 'field_code': 'administrative_division.city', 'raw_value': 'City-B'}
        for changes in ({'field_code': 'height'}, {'field_code': 'route_name'}, {'raw_value': 'Different City'},
                        {'quote': 'Invented City-B'}, {'physical_page': 2}, {'physical_page': True},
                        {'snapshot_id': 'stale'}, {'binding_id': 'foreign'}, {'source_hash': 'user supplied'}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.save_shared([row, {**second, **changes}])
        self.assertFalse(attrs.view(self.paths, self.slope)['records'])
        pending = fixture.seed_legacy_pending(self.paths, self.field(self.slope, field_code='route_name', raw_value='West Road'))
        with self.assertRaises(attrs.AttributeConflict):
            self.save_shared([row])
        self.assertEqual(attrs.view(self.paths, self.slope)['version'], pending['version'])
        fixture.seed_legacy_review(self.paths, pending['record'], 'reject')
        self.assertEqual(self.save_shared([row]), 1)

    def test_conflict_does_not_replace_human_value_or_an_existing_version(self):
        view = self.prepare(scope='坡脚', value=99)
        with self.assertRaisesRegex(attrs.AttributeConflict, '冲突'):
            attrs.batch_adopt(self.paths, self.body(view))
        first, second = self.body(view)['items']
        result = attrs.batch_adopt(self.paths, self.body(view, [first]))
        with self.assertRaisesRegex(attrs.AttributeConflict, '冲突'):
            attrs.batch_adopt(self.paths, self.body(result, [second]))
        self.assertEqual(attrs.view(self.paths, self.slope)['version'], result['version'])

    def test_manual_record_preserves_observer_rejects_pending_overwrite_and_reference_edits(self):
        self.prepare()
        initial = attrs.save_adopted(self.paths, self.field(self.slope))
        item = self.edit(initial['record'], '人工核对后的原值')
        result = attrs.batch_adopt(self.paths, self.body(initial, [item]))
        self.assertEqual(result['records'][0]['source'], initial['record']['source'])
        self.assertEqual(result['records'][0]['recorded_by'], '复核人')
        pending = fixture.seed_legacy_pending(self.paths, self.field(self.slope,
            supersedes_record_id=item['record_id'], record_revision=2, raw_value='未核对修订'))
        with self.assertRaises(attrs.AttributeConflict):
            attrs.batch_adopt(self.paths, self.body(pending, [self.edit(result['records'][0], '再次修改')]))
        reference = attrs.save_adopted(self.paths, self.reference(self.slope))
        with self.assertRaisesRegex(ValueError, '附件和外链'):
            attrs.batch_adopt(self.paths, self.body(reference, [self.edit(reference['record'], '修改')]))

    def test_new_binding_and_both_tables_roll_back_together_on_write_failure(self):
        self.prepare(bind=False)
        unassigned = lib.catalog(self.paths)['unassigned'][0]
        with self.assertRaisesRegex(ValueError, '模拟故障'):
            with lib.database(self.paths) as db:
                db.execute('BEGIN IMMEDIATE')
                self.slope = lib.bind_in_transaction(db, self.paths, {'binding_id': unassigned['id'],
                    'revision': unassigned['revision'], 'actor': '核对人', 'reason': '核对原件',
                    'confirmed': True, 'name': '事务内确认归属'})
                detail = lib.detail(self.paths, slope_id=self.slope, db=db, compact=True)
                candidates = attrs._candidates(detail, attrs.attribute_contract.contract(self.paths))
                body = self.body({'version': '', 'candidates': candidates})
                receipt = attrs.batch_adopt_in_transaction(db, self.paths, body, detail, new_binding=True)
                self.assertEqual(receipt['adopted_count'], 2)
                self.assertEqual(db.execute('SELECT count(*) FROM attribute_reviews').fetchone()[0], 2)
                raise ValueError('模拟故障')
        with lib.database(self.paths) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM attribute_versions').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT count(*) FROM attribute_reviews').fetchone()[0], 0)
        self.assertFalse(lib.catalog(self.paths)['slopes'])

    def test_only_one_competing_submission_can_adopt_the_same_candidates(self):
        body = self.body(self.prepare())
        def submit():
            try:
                return attrs.batch_adopt(self.paths, body)['adopted_count']
            except attrs.AttributeConflict:
                return 0
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(lambda _: submit(), [0, 1])), [0, 2])
        self.assertEqual(len(attrs.view(self.paths, self.slope)['records']), 2)
