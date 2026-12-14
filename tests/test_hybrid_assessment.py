"""Real local PDF/SQLite lifecycle, with only the model response substituted."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import fitz

from slopekg.library import slope_library as library
from slopekg.assessment.hybrid_assessment import HybridAssessment, get_job
from slopekg.standard_assessment.contract import VersionConflict
from tests.support import workspace_paths


class HybridLifecycleTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.paths = workspace_paths(Path(temp.name))
        self.paths.raw_dir.mkdir(parents=True)
        source = self.paths.raw_dir / 'survey.pdf'
        with fitz.open() as doc:
            page = doc.new_page()
            page.insert_text((30, 40), 'height 10 m. rear tension crack without linkage.')
            doc.save(source)
        run = {'recognizer': 'agent', 'run_id': 'test', 'processing_status': 'completed', 'documents': [{
            'id': 'd1', 'path': str(source), 'source_sha256': library.file_hash(source),
            'objects': [{'id': 'o1', 'document_id': 'd1', 'name': '测试边坡', 'type': '边坡'}],
            'facts': [{'id': 'f1', 'document_id': 'd1', 'object': 'o1', 'field': 'height', 'value': 10,
                       'unit': 'm', 'role': 'observed', 'status': 'ok',
                       'evidence': {'physical_page': 1, 'quote': 'height 10 m', 'locator': 'body'}}]}]}
        library.ingest(self.paths, run)
        pending = library.catalog(self.paths)['unassigned'][0]
        self.slope = library.bind(self.paths, {'binding_id': pending['id'], 'revision': pending['revision'],
            'name': '测试边坡', 'actor': 'tester', 'reason': 'checked original identity', 'confirmed': True})['slope']
        self.rule = {'id': 'R1', 'revision': 1, 'title': '测试定性判据', 'kind': 'qualitative',
                     'mode': 'context', 'condition_text': '有原文', 'allowed_outputs': ['中变形可能']}
        self.addCleanup(patch.stopall)
        patch('slopekg.assessment.assessment_rule_library.get_entry', side_effect=lambda *a: deepcopy(self.rule)).start()
        self.api = HybridAssessment(self.paths, runner=lambda *a, **k: {
            'status': 'completed', 'assessment': {'decision': 'abstain', 'summary': '测试缺项',
                'support': [], 'counterevidence': [], 'missing': ['缺联动资料'], 'judgments': []}})
        selection = self.api.sources(self.slope['id'])
        self.body = {'slope_id': self.slope['id'], 'selection_version': selection['selection_version'],
            'evidence_ids': [e['evidence_id'] for e in selection['evidence'] if e['admissible']],
            'rule_refs': [{'id': 'R1', 'revision': 1}], 'actor': 'tester', 'reason': 'checked original and period',
            'evidence_reviewed': True, 'time': {'start': '2020-01-01', 'end': '2020-01-01'}, 'scenario': 'natural'}

    def create(self):
        return self.api.create(deepcopy(self.body))['case']

    def test_month_window_never_overwrites_observation_or_report_and_test_mark_persists(self):
        self.body.update(time={'precision': 'month', 'start': '2020-01', 'end': '2020-02'}, test_run=True)
        case = self.create()
        self.assertEqual(case['packet']['scope']['time']['end'], '2020-02')
        evidence = case['packet']['evidence'][0]['fact_scope']
        self.assertEqual(evidence['observation_time']['precision'], 'unknown')
        self.assertEqual(evidence['report_time']['precision'], 'unknown')
        self.assertTrue(self.api.history(self.slope['id'])[0]['test_run'])
        self.body.update(previous_case_id=case['case_id'], test_run=False, time={'precision': 'unknown'})
        revised = self.create()
        self.assertIsNone(revised['packet']['scope']['time']['start'])
        self.assertTrue(revised['test_run'])
        for period in ({'precision':'unknown','start':'2020-01-01'},
                       {'precision':'month','start':'2020-02','end':'2020-01'},
                       {'precision':'month','start':'2020-13','end':'2020-13'}):
            with self.assertRaises(ValueError):
                self.api.create({**self.body, 'time':period})
        with self.assertRaises(ValueError):
            self.api.create({**self.body, 'test_run':'false'})

    def test_month_overlap_includes_leap_day_but_not_next_month(self):
        from slopekg.assessment.evidence_contract import check_reference_scope, normalize_fact_scope
        self.body.update(time={'precision':'month','start':'2020-02','end':'2020-02'})
        annotation = {'fact_scope': normalize_fact_scope(
            {'observation_time': {'precision':'day','start':'2020-02-29'}}, object_id=self.slope['id']),'confirmed':True}
        self.body['evidence_annotations'] = {self.body['evidence_ids'][0]:annotation}
        packet = self.create()['packet']
        check_reference_scope(packet['evidence'][0], packet)
        annotation['fact_scope']['observation_time'].update(start='2020-03-01',end='2020-03-01')
        packet = self.create()['packet']
        with self.assertRaisesRegex(ValueError,'不相交'):
            check_reference_scope(packet['evidence'][0], packet)

    def test_unknown_scenario_saved_but_run_requires_review(self):
        self.body['scenario'] = 'unknown'
        case = self.create()
        self.assertEqual(case['packet']['scope']['scenario']['code'], 'unknown')
        with self.assertRaisesRegex(ValueError, '工况待核对'):
            self.api.evaluate({'case_id': case['case_id']})
        from slopekg.assessment.hybrid_assessment import start_job
        with self.assertRaisesRegex(ValueError, '工况待核对'):
            start_job(self.paths, {'case_id': case['case_id']})
        self.assertEqual(self.api.get(case['case_id'])['results'], [])

    def test_direct_library_case_result_and_history(self):
        case = self.create()
        self.assertEqual(case['slope_id'], self.slope['id'])
        self.assertEqual(len(case['packet']['evidence']), 1)
        result = self.api.evaluate({'case_id': case['case_id']})
        self.assertEqual(result['status'], 'completed')
        self.assertFalse(result['formal_assessment_enabled'])
        self.assertEqual(self.api.get(case['case_id'])['results'][0], result)
        self.assertEqual(self.api.history(self.slope['id'])[0]['case_id'], case['case_id'])

    def test_binding_change_blocks_new_run_but_keeps_old_history(self):
        case = self.create()
        self.api.evaluate({'case_id': case['case_id']})
        with library.database(self.paths) as db:
            db.execute('UPDATE bindings SET revision=revision+1')
        with self.assertRaises(VersionConflict):
            self.api.evaluate({'case_id': case['case_id']})
        self.assertEqual(len(self.api.get(case['case_id'])['results']), 1)
        with self.assertRaises(VersionConflict):
            self.create()

    def test_rule_change_keeps_frozen_original(self):
        case = self.create()
        self.rule['revision'] = 2
        self.rule['condition_text'] = '修订规则'
        with self.assertRaises(VersionConflict):
            self.api.evaluate({'case_id': case['case_id']})
        self.assertEqual(self.api.get(case['case_id'])['case']['packet']['rules'][0]['revision'], 1)

    def test_low_rule_automatically_freezes_five_prerequisites_and_tracks_changes(self):
        from slopekg.assessment.assessment_conditions import (
            LOW_RULE_ID,
            LOW_LABEL,
            SOURCE_SHA256,
            SCREENING_RULE_IDS,
        )
        low = {**self.rule, 'id': LOW_RULE_ID, 'revision': 2, 'allowed_outputs': [LOW_LABEL],
               'sources': [{'sha256': SOURCE_SHA256}]}
        current = {LOW_RULE_ID: low, **{rid: {**self.rule, 'id': rid, 'revision': 2,
                   'snapshot_hash': 'frozen-' + rid} for rid in SCREENING_RULE_IDS}}
        body = {**self.body, 'rule_refs': [{'id': LOW_RULE_ID, 'revision': 2}]}
        with patch('slopekg.assessment.assessment_rule_library.get_entry', side_effect=lambda _, rid: deepcopy(current[rid])):
            case = self.api.create(body)['case']
            frozen = case['packet']['rules']
            self.assertEqual([r['rule_id'] for r in frozen], [LOW_RULE_ID, *SCREENING_RULE_IDS])
            self.assertTrue(all(r['auto_included'] for r in frozen[1:]))
            self.assertEqual(frozen[0]['evaluation_policy']['policy_id'], 'project-creep-low/1')
            self.assertEqual(self.api.staleness(case), [])
            current[SCREENING_RULE_IDS[-1]]['revision'] = 3
            self.assertIn('规则或其原件已更新，请新建评价版本', self.api.staleness(case))
            self.assertEqual(frozen[-1]['revision'], 2)

    def test_low_rule_cannot_freeze_unavailable_prerequisite(self):
        from slopekg.assessment.assessment_conditions import (
            LOW_RULE_ID,
            LOW_LABEL,
            SOURCE_SHA256,
            SCREENING_RULE_IDS,
        )
        current = {LOW_RULE_ID: {**self.rule, 'id': LOW_RULE_ID, 'allowed_outputs': [LOW_LABEL],
                                'sources': [{'sha256': SOURCE_SHA256}]},
                   **{rid: {**self.rule, 'id': rid} for rid in SCREENING_RULE_IDS}}
        current[SCREENING_RULE_IDS[-1]]['source_status'] = 'unavailable'
        with patch('slopekg.assessment.assessment_rule_library.get_entry', side_effect=lambda _, rid: deepcopy(current[rid])):
            with self.assertRaisesRegex(ValueError, '前置中高风险规则不可用'):
                self.api.create({**self.body, 'rule_refs': [{'id': LOW_RULE_ID, 'revision': 1}]})

    def test_rejects_unreviewed_foreign_and_empty_evidence(self):
        for update in ({'evidence_reviewed': False}, {'evidence_ids': ['foreign']}, {'evidence_ids': []}):
            with self.subTest(update=update), self.assertRaises(ValueError):
                self.api.create({**self.body, **update})

    def test_unknown_time_and_reverse_time_are_rejected(self):
        for period in ({}, {'start': '2021-01-01', 'end': '2020-01-01'}):
            with self.assertRaises(ValueError):
                self.api.create({**self.body, 'time': period})

    def test_failed_model_is_not_abstention_and_retry_is_new_record(self):
        case = self.create()
        self.api.runner = lambda *a, **k: (_ for _ in ()).throw(RuntimeError('test transport failure'))
        one = self.api.evaluate({'case_id': case['case_id']})
        two = self.api.evaluate({'case_id': case['case_id']})
        self.assertEqual(one['status'], 'failed')
        self.assertIsNone(one['assessment'])
        self.assertNotEqual(one['result_id'], two['result_id'])
        self.assertEqual(len(self.api.get(case['case_id'])['results']), 2)

    def test_review_and_followup_do_not_overwrite_result(self):
        case = self.create()
        result = self.api.evaluate({'case_id': case['case_id']})
        review = self.api.review({'result_id': result['result_id'], 'decision': 'needs_evidence',
                                  'actor': 'tester', 'reason': '请补联动资料'})
        self.assertFalse(review['professional_acceptance'])
        reply = self.api.evaluate({'case_id': case['case_id'], 'result_id': result['result_id'], 'question': '为什么缺资料？'})
        self.assertEqual(reply['reply_to'], result['result_id'])
        self.assertEqual(self.api.get(case['case_id'])['results'][0], result)

    def test_calculation_requires_reviewed_parameter_sources(self):
        body = {**self.body, 'calculation_requests': [{'method_id': 'stability_gb', 'inputs': {'fs': 1},
                'evidence_ids': ['foreign'], 'parameter_basis': 'given'}]}
        with self.assertRaises(ValueError):
            self.api.create(body)

    def test_changed_archived_original_blocks_run(self):
        case = self.create()
        sha = case['packet']['evidence'][0]['source_hash']
        library.source_file(self.paths, sha).write_bytes(b'changed')
        with self.assertRaises(VersionConflict):
            self.api.evaluate({'case_id': case['case_id']})

    def test_job_path_traversal_rejected(self):
        with self.assertRaises(ValueError):
            get_job(self.paths, '../../elsewhere')

    def test_correction_keeps_old_case_and_clears_calculation_inputs(self):
        self.rule.update(kind='deterministic', mode='trial', method_id='stability_gb', executable=True,
                         method_parameters={'fst': 1.1})
        self.body['calculation_requests'] = [{'method_id': 'stability_gb', 'inputs': {'fs': 1.0},
            'evidence_ids': self.body['evidence_ids'], 'parameter_basis': 'synthetic test parameters'}]
        case = self.create()
        original = deepcopy(case)
        row = case['packet']['evidence'][0]
        revised = self.api.supplement({'case_id': case['case_id'], 'evidence_id': row['evidence_id'],
            'source_hash': row['source_hash'], 'page': 1, 'quote': 'rear tension crack without linkage.',
            'field_code': 'cracks.exists', 'raw_value': True, 'scope_note': 'same object and observation period',
            'actor': 'tester', 'reason': 'read the complete original sentence', 'source_reviewed': True})['case']
        self.assertEqual(self.api.get(case['case_id'])['case'], original)
        self.assertEqual(revised['previous_case_id'], case['case_id'])
        self.assertEqual(revised['packet']['calculation_requests'], [])
        self.assertNotEqual(revised['packet_hash'], case['packet_hash'])
        self.assertEqual(revised['packet']['evidence'][0]['supersedes_evidence_id'], row['evidence_id'])
        from slopekg.library import slope_attributes
        record = slope_attributes.view(self.paths, self.slope['id'])['records'][0]
        self.assertEqual(record['status'], 'adopted')
        self.assertEqual(revised['packet']['evidence'][0]['attribute_record_id'], record['record_id'])
        adopted_row = revised['packet']['evidence'][0]
        next_case = self.api.supplement({'case_id': revised['case_id'], 'evidence_id': adopted_row['evidence_id'],
            'source_hash': adopted_row['source_hash'], 'page': 1, 'quote': 'rear tension crack',
            'field_code': 'cracks.exists', 'raw_value': True, 'actor': 'tester',
            'reason': 'recheck the exact attribute revision', 'source_reviewed': True})['case']
        self.assertEqual(next_case['packet']['evidence'][0]['attribute_revision'], 2)
        self.assertEqual(next_case['packet']['evidence'][0]['attribute_record_id'], record['record_id'])
        self.assertEqual(self.api.get(revised['case_id'])['case'], revised)

    def test_supplement_cannot_invent_a_quote_or_use_a_foreign_source(self):
        case = self.create()
        body = {'case_id': case['case_id'], 'source_hash': case['packet']['evidence'][0]['source_hash'],
            'page': 1, 'quote': 'There is no crack.', 'field_code': 'cracks.exists', 'raw_value': False,
            'scope_note': 'same period', 'actor': 'tester', 'reason': 'test', 'source_reviewed': True}
        with self.assertRaisesRegex(ValueError, '原页文字'):
            self.api.supplement(body)
        with self.assertRaisesRegex(ValueError, '已核对归属'):
            self.api.supplement({**body, 'source_hash': '0' * 64})

    def test_rule_constants_cannot_be_overridden_and_question_keeps_exact_agent_packet(self):
        from slopekg.assessment.assessment_agent import packet_hash
        self.rule.update(kind='deterministic', mode='trial', method_id='stability_gb', executable=True,
                         method_parameters={'fst': 1.1})
        request = {'method_id': 'stability_gb', 'inputs': {'fs': 1, 'fst': 2},
                   'evidence_ids': self.body['evidence_ids'], 'parameter_basis': 'synthetic parameters'}
        with self.assertRaisesRegex(ValueError, '固定判据'):
            self.api.create({**self.body, 'calculation_requests': [request]})
        request['inputs'].pop('fst')
        case = self.api.create({**self.body, 'calculation_requests': [request]})['case']
        calls = []
        def runner(paths, packet, **kwargs):
            calls.append((deepcopy(packet), deepcopy(kwargs)))
            return {'status': 'completed', 'packet_hash': packet_hash(packet), 'calculations': [],
                    'assessment': {'decision': 'answer' if kwargs['question'] else 'abstain'}}
        self.api.runner = runner
        result = self.api.evaluate({'case_id': case['case_id']})
        self.api.evaluate({'case_id': case['case_id'], 'result_id': result['result_id'], 'question': 'explain'})
        self.assertEqual(calls[0][0], calls[1][0])
        self.assertEqual(calls[1][1]['previous_result'], result['agent'])
        self.assertEqual(result['calculations'][0]['inputs']['fst'], 1.1)

    def test_normal_calculation_cannot_support_rainfall_case(self):
        self.rule.update(kind='deterministic', mode='trial', method_id='stability_3334', executable=True)
        body = {**self.body, 'scenario': 'rainfall', 'calculation_requests': [{
            'method_id': 'stability_3334', 'inputs': {'scenario': 'normal', 'fs': 1.3, 'ks': 1.2},
            'evidence_ids': self.body['evidence_ids'], 'parameter_basis': 'synthetic counterexample'}]}
        with self.assertRaisesRegex(ValueError, '工况不一致'):
            self.api.create(body)

    def test_case_window_never_becomes_observation_date(self):
        from slopekg.assessment.evidence_contract import PROTOCOL_VERSION, normalize_fact_scope
        case = self.create()
        evidence = case['packet']['evidence'][0]
        self.assertEqual(case['packet']['protocol_version'], PROTOCOL_VERSION)
        self.assertNotIn('scope', evidence)
        self.assertEqual(evidence['fact_scope']['observation_time']['precision'], 'unknown')
        original = deepcopy(evidence['reported_scope'])
        scope = normalize_fact_scope({'subject': {'part_raw': '后缘'},
            'report_time': {'raw': '2021年4月报告', 'precision': 'month', 'start': '2021-04'}},
            object_id=self.slope['id'])
        annotated = self.api.create({**self.body, 'evidence_annotations': {
            evidence['evidence_id']: {'confirmed': True, 'fact_scope': scope}}})['case']['packet']['evidence'][0]
        self.assertIsNone(annotated['fact_scope']['observation_time']['start'])
        self.assertEqual(annotated['fact_scope']['report_time']['start'], '2021-04')
        self.assertEqual(annotated['reported_scope'], original)
        with self.assertRaisesRegex(ValueError, '逐条明确核对'):
            self.api.create({**self.body, 'evidence_annotations': {
                evidence['evidence_id']: {'confirmed': False, 'fact_scope': scope}}})

    def test_adopted_field_observation_enters_case_without_pdf(self):
        from slopekg.library import slope_attributes
        from slopekg.assessment.evidence_contract import normalize_fact_scope
        current = slope_attributes.view(self.paths, self.slope['id'])
        self.assertFalse(any(e.get('attribute_record_id') for e in self.api.sources(self.slope['id'])['evidence']))
        adopted = slope_attributes.save_adopted(self.paths, {
            'slope_id': self.slope['id'], 'version': current['version'], 'confirmed': True,
            'field_code': 'cracks.exists', 'raw_value': True, 'actor': 'recorder', 'reason': 'field observation',
            'source': {'kind': 'field_observation', 'observer': 'observer', 'observed_at': '2020-01-01',
                       'original_description': '后缘可见浅表裂缝'},
            'fact_scope': normalize_fact_scope({'subject': {'part_raw': '后缘'}}, object_id=self.slope['id'])})
        selection = self.api.sources(self.slope['id'])
        evidence = next(e for e in selection['evidence'] if e.get('attribute_record_id'))
        self.assertEqual(evidence['review_status'], 'archive_adopted')
        case = self.api.create({**self.body, 'selection_version': selection['selection_version'],
                               'evidence_ids': [evidence['evidence_id']]})['case']
        frozen = case['packet']['evidence'][0]
        self.assertEqual(frozen['source_kind'], 'field_observation')
        self.assertNotIn('page', frozen)
        self.assertEqual(frozen['fact_scope']['observation_time']['start'], '2020-01-01')
        self.assertEqual(self.api.staleness(case), [])
        with self.assertRaisesRegex(ValueError, '资料库修订'):
            wrong_scope = deepcopy(frozen['fact_scope']); wrong_scope['subject']['part_raw'] = '全坡'
            self.api.create({**self.body, 'selection_version': selection['selection_version'],
                'evidence_ids': [evidence['evidence_id']], 'evidence_annotations': {
                    evidence['evidence_id']: {'confirmed': True, 'fact_scope': wrong_scope}}})
        correction = {
            'slope_id': self.slope['id'], 'version': adopted['version'],
            'field_code': 'cracks.exists', 'raw_value': False, 'actor': 'recorder', 'reason': 'checked correction',
            'record_id': adopted['record']['record_id'],
            'record_revision': adopted['record']['revision'],
            'source': {'kind': 'field_observation', 'observer': 'observer', 'observed_at': '2020-01-01',
                       'original_description': '更正记录：后缘未见裂缝'}, 'fact_scope': deepcopy(frozen['fact_scope'])}
        with self.assertRaises(ValueError):
            slope_attributes.save_adopted(self.paths, correction)
        self.assertEqual(self.api.staleness(case), [])
        self.assertEqual(next(e for e in self.api.sources(self.slope['id'])['evidence']
                              if e.get('attribute_record_id'))['attribute_revision'], 1)
        slope_attributes.save_adopted(self.paths, {**correction, 'confirmed': True})
        self.assertTrue(self.api.staleness(case))
        self.assertEqual(self.api.get(case['case_id'])['case'], case)

    def test_overall_agreement_requires_item_review_and_keeps_result_frozen(self):
        case = self.create()
        self.api.runner = lambda *a, **k: {'status': 'completed', 'assessment': {
            'decision': 'propose', 'summary': '待核对候选', 'support': [], 'counterevidence': [],
            'judgments': [{'rule_id': 'R1', 'revision': 1, 'label': '中变形可能',
                           'basis_kind': 'interpretation', 'reason': 'synthetic explanation'}],
            'missing': [{'rule_id': 'R1', 'item': '运动方向依据', 'reason': '仅为合成测试'}]}}
        result = self.api.evaluate({'case_id': case['case_id']})
        targets = [i['item_id'] for i in result['review_items']]
        body = {'result_id': result['result_id'], 'decision': 'agree', 'actor': 'reviewer', 'reason': 'checked'}
        with self.assertRaisesRegex(ValueError, '逐项核对'):
            self.api.review(body)
        self.api.review({**body, 'decision': 'needs_evidence', 'items': [
            {'item_id': targets[0], 'decision': 'accept', 'reason': '只采用候选解释'}]})
        with self.assertRaisesRegex(ValueError, '逐项核对'):
            self.api.review(body)
        self.api.review({**body, 'items': [
            {'item_id': targets[1], 'decision': 'accept', 'reason': '同意本次资料的缺项范围'}]})
        self.assertEqual(self.api.get(case['case_id'])['results'][0], result)
        with self.assertRaisesRegex(ValueError, '逐项核对'):
            self.api.review({**body, 'items': [
                {'item_id': targets[0], 'decision': 'reject', 'reason': '更正意见'}]})

    def test_legacy_case_is_read_only_and_retains_original_packet(self):
        case = self.create()
        old = deepcopy(case)
        old.update(case_id='hybrid_legacy', packet_hash='legacy')
        old['packet'].pop('protocol_version')
        old['packet']['case_id'] = old['case_id']
        with self.api.store.transaction() as db:
            self.api.store.put('hybrid_case', old, db)
        loaded = self.api.get(old['case_id'])
        self.assertTrue(loaded['read_only'])
        self.assertEqual(loaded['case'], old)
        with self.assertRaisesRegex(VersionConflict, '旧评价只读'):
            self.api.evaluate({'case_id': old['case_id']})
        with self.assertRaisesRegex(VersionConflict, '旧评价只读'):
            self.api.supplement({'case_id': old['case_id']})


if __name__ == '__main__':
    unittest.main()
