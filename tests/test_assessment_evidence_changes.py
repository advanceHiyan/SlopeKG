"""Isolated lifecycle regressions. Real SQLite and PDF, no model or network."""
from copy import deepcopy
import unittest
from unittest.mock import Mock, patch

from slopekg.DSHscan.gateway import dump
from slopekg.assessment.hybrid_assessment import start_job
from slopekg.library import deletion, slope_attributes as attrs, slope_library as library
from slopekg.standard_assessment.contract import VersionConflict
from tests import test_hybrid_assessment as fixtures
from tests.test_attribute_contract import dictionary


class AssessmentEvidenceChangeTests(unittest.TestCase):
    def setUp(self):
        fixtures.HybridLifecycleTests.setUp(self)
        dump(self.paths.attribute_dictionary_file, dictionary())
        self.sid = self.slope['id']
        self.original = self.body['evidence_ids'][0]
        self.rule.update(kind='deterministic', mode='trial', method_id='stability_gb',
                         executable=True, method_parameters={'fst': 1.1})
        self.base = {'slope_id': self.sid, 'actor': '调查员', 'reason': '核对勘察资料',
                     'field_code': 'height', 'fact_scope': {'subject': {'part_raw': '上部'}},
                     'confirmed': True}

    def create(self, ids, **updates):
        selected = self.api._selection(self.sid)
        return self.api.create({**self.body, 'selection_version': selected['selection_version'],
                                'evidence_ids': ids, **updates})

    def adopt(self):
        current = attrs.view(self.paths, self.sid)
        self.candidate = current['candidates'][0]
        saved = attrs.save_adopted(self.paths, {**self.base, 'version': current['version'],
                                   'candidate_id': self.candidate['candidate_id']})
        self.record = saved['record']
        return attrs.adopted_evidence(self.paths, self.sid)[0]['evidence_id']

    def correct(self, value):
        saved = attrs.save_adopted(self.paths, {
            **self.base, 'version': attrs.view(self.paths, self.sid)['version'],
            'supersedes_record_id': self.record['record_id'], 'record_revision': self.record['revision'],
            'raw_value': value, 'unit': 'm', 'reason': '现场复测',
            'source': {'kind': 'field_observation', 'observer': '调查员', 'observed_at': '2020-01-01',
                       'original_description': f'现场坡高 {value} 米'}})
        self.record = saved['record']

    def test_raw_and_adopted_cases_keep_evidence_review_and_receipts_but_cannot_run(self):
        raw = self.create([self.original], scenario='rainfall')['case']
        selected = self.adopt()
        self.assertEqual(self.api.staleness(raw), [])
        req = {'method_id': 'stability_gb', 'inputs': {'fs': 1},
               'evidence_ids': [selected], 'parameter_basis': 'synthetic'}
        case = self.create([selected], scenario='normal', calculation_requests=[req])['case']
        case_id = case['case_id']
        answer = self.api.evaluate({'case_id': case_id})
        calc = self.api.evaluate({'case_id': case_id, 'calculate_only': True})
        review = {'result_id': calc['result_id'], 'actor': '核对员', 'reason': '核对回执',
                  'decision': 'agree', 'items': [{'item_id': calc['review_items'][0]['item_id'],
                                                'decision': 'accept', 'reason': '核对原始记录'}]}
        self.api.review(review)
        before = self.api.get(case_id)
        self.correct(11)
        for old, eid in [(raw, self.original), (case, selected)]:
            after = self.api.get(old['case_id'])
            self.assertTrue(after['stale_reasons'])
            change, = after['evidence_changes']
            self.assertEqual((change['evidence_id'], change['previous_value'], change['current_value'],
                              change['revision'], change['reason']), (eid, 10, 11, 2, '现场复测'))
        for k in ('case', 'results', 'reviews'):
            self.assertEqual(before[k], after[k])
        self.api.runner = Mock()
        for body in ({'case_id': raw['case_id'], 'calculate_only': True}, {'case_id': case_id},
                     {'case_id': case_id, 'question': '解释结果', 'result_id': answer['result_id']}):
            with self.assertRaises(VersionConflict):
                self.api.evaluate(body)
            with self.assertRaises(VersionConflict):
                start_job(self.paths, body)
        self.api.runner.assert_not_called()
        self.assertFalse((self.paths.output_dir / 'assessment-workspace/tasks').exists())
        with self.assertRaises(VersionConflict):
            self.api.review(review)
        self.assertTrue(all(row['stale_reasons'] for row in self.api.history(self.sid)))
        items = [row for row in deletion.catalog(self.paths)['items'] if row['target']['kind'] == 'assessment']
        self.assertEqual({row['scenario'] for row in items}, {'正常工况', '降雨工况'})
        self.assertTrue(all('需重新核对' in row['status'] and not row['result_summary'] for row in items))

    def test_original_requires_current_confirmation_and_is_not_silently_replaced(self):
        self.adopt()
        self.correct(11)
        current = self.api.sources(self.sid)
        raw, adopted = current['evidence']
        self.assertEqual(raw['archive_change']['current_value'], 11)
        self.assertNotIn('archive_change', adopted)
        for ids in ([], [adopted['evidence_id']], [self.original, self.original], True):
            with self.assertRaisesRegex(ValueError, '逐条核对'):
                self.create([self.original], acknowledged_archive_changes=ids)
        response = self.create([self.original], acknowledged_archive_changes=[self.original])
        self.assertFalse(response['stale_reasons'])
        case = response['case']
        frozen, = case['packet']['evidence']
        self.assertEqual(frozen['value'], 10)
        self.assertNotIn('archive_change', frozen)
        self.assertEqual(case['acknowledged_archive_changes'][self.original], raw['archive_change'])
        self.assertFalse(self.api.staleness(case))
        self.assertFalse(self.create([adopted['evidence_id']])['stale_reasons'])
        self.correct(12)
        self.assertTrue(self.api.staleness(case))
        with self.assertRaises(VersionConflict):
            self.api.create({**self.body, 'selection_version': current['selection_version'],
                             'acknowledged_archive_changes': [self.original]})
        self.assertEqual(self.api.get(case['case_id'])['case'], case)

    def test_unrelated_same_field_same_page_does_not_invalidate_or_repeat_checks(self):
        selected = self.adopt()
        case = self.create([self.original, selected])['case']
        for i in range(3):
            attrs.save_adopted(self.paths, {**self.base, 'version': attrs.view(self.paths, self.sid)['version'],
                'source': self.candidate['source'], 'raw_value': 11+i, 'unit': 'm',
                'fact_scope': {'subject': {'part_raw': f'部位{i}'}}})
        self.assertFalse(self.api.staleness(case))
        selection = self.api._selection(self.sid)
        body = {**self.body, 'selection_version': selection['selection_version'],
                'evidence_ids': [r['evidence_id'] for r in selection['evidence']]}
        self.assertEqual(len(body['evidence_ids']), 5)
        with patch.object(library, 'file_hash', wraps=library.file_hash) as hashes, \
                patch.object(attrs, 'adopted_evidence', wraps=attrs.adopted_evidence) as reads:
            created = self.api.create(body)
            self.assertEqual((hashes.call_count, reads.call_count), (1, 1))
            self.api.get(created['case']['case_id'])
            self.assertEqual((hashes.call_count, reads.call_count), (2, 2))
            deletion.catalog(self.paths)
            self.assertEqual((hashes.call_count, reads.call_count), (3, 3))
        sha = selection['evidence'][0]['source_hash']
        library.source_file(self.paths, sha).write_bytes(b'changed fixture')
        self.assertTrue(self.api.get(created['case']['case_id'])['stale_reasons'])

    def test_unresolved_interval_allows_item_notes_but_not_approval_or_duplicate_requests(self):
        bands = [{'lower': 10, 'upper': 20, 'lower_inclusive': False, 'upper_inclusive': False,
                  'score': 3, 'label': '分项'}]
        self.rule.update(method_id='interval_score', method_parameters={'unit': 'deg', 'bands': bands})
        req = {'method_id': 'interval_score', 'inputs': {'x': 10}, 'evidence_ids': [self.original],
               'parameter_basis': '测试未覆盖端点'}
        with self.assertRaisesRegex(ValueError, '坡度'):
            self.create([self.original], calculation_requests=[{**req, 'inputs': {'x': 91}}])
        with self.assertRaisesRegex(ValueError, '重复'):
            self.create([self.original], calculation_requests=[req, {**deepcopy(req), 'inputs': {'x': 10.0}}])
        case = self.create([self.original], calculation_requests=[req])['case']
        result = self.api.evaluate({'case_id': case['case_id'], 'calculate_only': True})
        self.assertEqual(result['calculations'][0]['result']['status'], 'unresolved_rule')
        body = {'result_id': result['result_id'], 'actor': '复核人', 'reason': '原表未覆盖',
                'items': [{'item_id': result['review_items'][0]['item_id'],
                           'decision': 'accept', 'reason': '回执与原表一致'}]}
        with self.assertRaisesRegex(ValueError, '不能整体同意'):
            self.api.review({**body, 'decision': 'agree'})
        self.api.review({**body, 'decision': 'needs_evidence'})
        reviews = self.api.get(case['case_id'])['reviews']
        self.assertEqual(len(reviews), 1)
        self.assertEqual(reviews[0]['items'], body['items'])
