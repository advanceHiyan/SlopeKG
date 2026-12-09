"""Scope and review boundaries using open synthetic counterexamples.

These tests validate what the software can enforce, not semantic accuracy of a
model or an engineering risk label.
"""
from copy import deepcopy
import unittest

from slopekg.assessment.assessment_agent import validate_packet, validate_submission
from slopekg.assessment.evidence_contract import (
    PROTOCOL_VERSION,
    check_reference_scope,
    normalize_fact_scope,
    validate_fact_scope,
)
from tests.test_assessment_agent import packet as old_packet, answer as old_answer
from tests.test_assessment_agent import add_calculation
from tests.test_assessment_conditions import packet as low_packet, answer as low_answer, condition


def upgrade(packet):
    result = deepcopy(packet)
    result['protocol_version'] = PROTOCOL_VERSION
    result['scope'] = {'subject': {'canonical_object_id': 'synthetic'},
                       'time': {'start': '2020-01-01', 'end': '2021-12-31'},
                       'scenario': {'code': 'natural'}}
    for row in result['evidence']:
        row.pop('scope', None)
        row.update(source_kind='document_excerpt', fact_scope=normalize_fact_scope(object_id='synthetic'))
        row.setdefault('source_hash', '0' * 64)
        row.setdefault('page', 1)
    return result


def upgrade_answer(answer):
    result = deepcopy(answer)
    for judgment in result['judgments']:
        judgment.update(basis_kind='interpretation', support=deepcopy(result['support']),
                        counterevidence=deepcopy(result['counterevidence']))
    result['missing'] = [{'rule_id': result['rule_refs'][0]['rule_id'], 'item': item,
                          'reason': '本次选定证据不足以核对该项'} for item in result['missing']]
    for check in result.get('rule_checks', []):
        for row in check['conditions']:
            row['basis_kind'] = 'direct_source'
    return result


class FactScopeTests(unittest.TestCase):
    def test_report_month_does_not_supply_an_observation_day(self):
        scope = normalize_fact_scope({
            'observation_time': {'precision': 'unknown', 'raw': '目前'},
            'report_time': {'precision': 'month', 'raw': '2021年4月', 'start': '2021-04'}},
            object_id='slope')
        self.assertEqual(scope['report_time']['start'], '2021-04')
        self.assertIsNone(scope['observation_time']['start'])
        self.assertEqual(scope['observation_time']['raw'], '目前')
        for period in ({'precision': 'unknown', 'start': '2021-04-01'},
                       {'precision': 'month', 'start': '2021-04-01'},
                       {'precision': 'day', 'start': '2021-02-30'},
                       {'precision': 'range', 'start': '2021-04-02', 'end': '2021-04-01'}):
            with self.subTest(period=period), self.assertRaises(ValueError):
                normalize_fact_scope({'observation_time': period}, object_id='slope')

    def test_known_object_and_scenario_conflicts_cannot_be_relabelled(self):
        p = upgrade(old_packet())
        row = p['evidence'][0]
        with self.assertRaisesRegex(ValueError, '对象'):
            validate_fact_scope(row['fact_scope'], object_id='another-slope')
        row['fact_scope']['scenario'] = {'raw': '暴雨工况', 'status': 'known', 'code': 'rainfall'}
        with self.assertRaisesRegex(ValueError, '工况'):
            check_reference_scope(row, p)
        with self.assertRaisesRegex(ValueError, '未知工况'):
            normalize_fact_scope({'scenario': {'status': 'unknown', 'code': 'natural'}}, object_id='slope')

    def test_unknown_time_is_not_a_match_but_known_disjoint_time_is_rejected(self):
        p = upgrade(old_packet())
        row = p['evidence'][0]
        check_reference_scope(row, p)
        self.assertEqual(row['fact_scope']['observation_time']['precision'], 'unknown')
        row['fact_scope']['observation_time'] = {'precision': 'year', 'start': '2015', 'end': '2015', 'raw': '2015年'}
        with self.assertRaisesRegex(ValueError, '不相交'):
            check_reference_scope(row, p)
        row['fact_scope']['observation_time'] = {'precision': 'month', 'start': '2020-02', 'end': '2020-02', 'raw': '2020年2月'}
        check_reference_scope(row, p)
        self.assertEqual(row['fact_scope']['observation_time']['start'], '2020-02')

    def test_v2_does_not_accept_case_scope_as_evidence_scope(self):
        p = upgrade(old_packet())
        validate_packet(p)
        p['evidence'][0]['scope'] = deepcopy(p['scope'])
        with self.assertRaisesRegex(ValueError, '复制case.scope'):
            validate_packet(p)

    def test_field_record_does_not_require_or_impersonate_a_pdf(self):
        p = upgrade(old_packet())
        row = p['evidence'][0]
        row.pop('source_hash'); row.pop('page')
        row.update(source_kind='field_observation', observer='调查员', observed_at='2021-04-02',
                   recorded_by='录入员', original_description=row['quote'])
        row['fact_scope']['observation_time'] = {'raw': '2021-04-02', 'start': '2021-04-02',
                                                 'end': '2021-04-02', 'precision': 'day'}
        validate_packet(p)
        row['page'] = 1
        with self.assertRaisesRegex(ValueError, '伪装'):
            validate_packet(p)


class PerItemEvidenceTests(unittest.TestCase):
    def test_calculation_input_cannot_use_a_known_different_scenario(self):
        p = upgrade(old_packet())
        p['rules'][0].update(kind='deterministic', method_id='stability_gb')
        add_calculation(p)
        validate_packet(p)
        p['evidence'][0]['fact_scope']['scenario'] = {'status': 'known', 'raw': '暴雨', 'code': 'rainfall'}
        with self.assertRaisesRegex(ValueError, '工况'):
            validate_packet(p)

    def test_calculated_judgment_binds_its_own_receipt(self):
        p, a = upgrade(old_packet()), upgrade_answer(old_answer())
        p['rules'][0].update(kind='deterministic', method_id='stability_gb', allowed_outputs=['不稳定'])
        receipt = add_calculation(p)
        a['calculation_refs'] = [receipt['receipt_id']]
        a['judgments'][0].update(label='不稳定', basis_kind='calculation', calculation_refs=[])
        with self.assertRaisesRegex(ValueError, '本项计算回执'):
            validate_submission(a, p, {receipt['receipt_id']: receipt})
        a['judgments'][0]['calculation_refs'] = [receipt['receipt_id']]
        self.assertEqual(validate_submission(a, p, {receipt['receipt_id']: receipt})['judgments'][0]['label'], '不稳定')

    def test_each_judgment_needs_its_own_real_quote(self):
        p, a = upgrade(old_packet()), upgrade_answer(old_answer())
        accepted = validate_submission(a, p, {})
        self.assertEqual(accepted['validation']['semantic_review'], 'pending')
        a['judgments'][0]['support'] = []
        with self.assertRaisesRegex(ValueError, '自己的原文依据'):
            validate_submission(a, p, {})
        a['judgments'][0]['support'] = [{'evidence_id': 'unit-evidence', 'quote': '已确定整体滑移', 'reason': 'wrong'}]
        with self.assertRaisesRegex(ValueError, 'continuous'):
            validate_submission(a, p, {})

    def test_self_declared_direct_basis_is_not_semantic_approval(self):
        p, a = upgrade(old_packet()), upgrade_answer(old_answer())
        p['evidence'][0]['quote'] = '裂缝走向123°，未量测位移方向。'
        ref = {'evidence_id': 'unit-evidence', 'quote': '裂缝走向123°', 'reason': '待核对的解释'}
        a['support'] = [ref]; a['counterevidence'] = []
        a['judgments'][0].update(support=[ref], counterevidence=[], basis_kind='direct_source',
                                reason='模型把走向解释成运动方向，需人工拒绝', semantic_review='approved')
        a['validation'] = {'semantic_review': 'approved'}
        result = validate_submission(a, p, {})
        self.assertEqual(result['validation']['semantic_review'], 'pending')
        self.assertEqual(result['judgments'][0]['semantic_review'], 'pending')

    def test_missing_in_packet_is_a_scoped_gap_not_work_not_done(self):
        p, a = upgrade(old_packet()), upgrade_answer(old_answer())
        a.update(decision='abstain', judgments=[], missing=[{
            'rule_id': 'unit-rule', 'item': '对应范围的进一步核实成果',
            'reason': '本次只采用部分原文，不能判断整份报告或现场工作是否已有成果'}])
        self.assertEqual(validate_submission(a, p, {})['missing'], a['missing'])
        for wrong in (['尚未开展现场计算'], [{'rule_id': 'unknown', 'item': '成果', 'reason': '缺项'}]):
            a['missing'] = wrong
            with self.assertRaises(ValueError):
                validate_submission(a, p, {})

    def test_declared_missing_cannot_negate_creep_or_a_rate_condition(self):
        p = upgrade(low_packet())
        for identifier in ('creep_confirmed', 'trend_nonaccelerating'):
            a = upgrade_answer(low_answer())
            row = condition(a, identifier)
            row.update(basis_kind='missing_evidence', status='not_met',
                       reason='只有累计增长记载，未提供速率或蠕变核实依据')
            a.update(decision='no_match', judgments=[])
            with self.subTest(identifier=identifier), self.assertRaisesRegex(ValueError, '只能记录为 unknown'):
                validate_submission(a, p, {})
            row.update(status='unknown')
            a.update(decision='abstain', missing=[{'rule_id': p['rules'][0]['rule_id'],
                'condition_id': identifier, 'item': '对应条件的核实依据', 'reason': '累计变化不能代替速率或状态证据'}])
            result = validate_submission(a, p, {})
            self.assertEqual(result['rule_checks'][0]['outcome'], 'needs_review')
            self.assertEqual(condition(result, identifier)['semantic_review'], 'pending')

    def test_explicit_contrary_evidence_can_still_be_proposed_not_met(self):
        p = upgrade(low_packet())
        a = upgrade_answer(low_answer())
        condition(a, 'trend_nonaccelerating').update(status='not_met', basis_kind='direct_source')
        a.update(decision='no_match', judgments=[])
        self.assertEqual(validate_submission(a, p, {})['rule_checks'][0]['outcome'], 'no_match')


if __name__ == '__main__':
    unittest.main()
