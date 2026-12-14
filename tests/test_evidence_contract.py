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
from slopekg.assessment.assessment_calculations import calculate
from slopekg.assessment.assessment_agent import packet_hash
from tests.test_assessment_conditions import packet as low_packet, answer as low_answer, condition


def archived(eid, code, quote, *, date='2020-06-01', role='observed', **values):
    scope = normalize_fact_scope({'scenario':{'status':'known','code':'natural','raw':'天然'},
                                  'stage':'current','role':role,'scope_kind':'whole',
                                  'observation_time':{'precision':'day','start':date}}, object_id='synthetic')
    return dict(evidence_id=eid, attribute_record_id='record-'+eid, field_code=code, field=code, quote=quote,
                source_kind='document_excerpt', fact_scope=scope, source_hash='0'*64, page=1, admissible=True,
                review_status='archive_adopted', **values)


def upgrade(packet):
    result = deepcopy(packet)
    result['protocol_version'] = PROTOCOL_VERSION
    result['scope'] = {'subject': {'canonical_object_id': 'synthetic'},
                       'time': {'start': '2020-01-01', 'end': '2021-12-31'},
                       'scenario': {'code': 'natural'}}
    result['rules'][0]['output_kind'] = 'deformation_possible'
    result['rules'][0]['context'] = {'archive_inputs': {'observed_crack': 'cracks.exists'}}
    result['evidence'] = [archived('unit-evidence','cracks.exists',packet['evidence'][0]['quote'],value=True)]
    return result


def reference(row):
    return dict(evidence_id=row['evidence_id'],quote=row['quote'],reason='核对完整原句')


def upgrade_answer(answer):
    result = deepcopy(answer)
    # A single quote contains both the observation and its limitation.
    result.update(support=[reference(old_packet()['evidence'][0])],counterevidence=[])
    for judgment in result['judgments']:
        judgment.update(basis_kind='interpretation',support=deepcopy(result['support']),counterevidence=[])
    result['missing'] = [{'rule_id': result['rule_refs'][0]['rule_id'], 'item': item,
                          'reason': '本次选定证据不足以核对该项'} for item in result['missing']]
    return result


def calculation_case():
    p, a = upgrade(old_packet()), upgrade_answer(old_answer())
    p['rules'][0].update(kind='deterministic',method_id='stability_gb',allowed_outputs=['不稳定'])
    row = archived('unit-evidence','stability.factor','计算 Fs=1.0',role='computed',value=1.0,
                   normalized_value={'value':'1','unit':'1'},unit='1')
    row['fact_scope']['symbol'] = 'Fs'
    p['evidence'] = [row]
    request = dict(request_id='c', rule_id='unit-rule', rule_revision=1, method_id='stability_gb',
                   inputs={'fs':1.0}, evidence_ids=[row['evidence_id']])
    p['calculation_requests'] = [dict(request,parameter_evidence={'fs':row['evidence_id']})]
    receipt = dict(request,result=calculate('stability_gb',request['inputs']))
    receipt['receipt_id'] = 'calculation_' + packet_hash(receipt)[:24]
    a.update(support=[reference(row)],calculation_refs=[receipt['receipt_id']])
    a['judgments'][0].update(label='不稳定',basis_kind='calculation',support=[reference(row)],
                             calculation_refs=[receipt['receipt_id']])
    return p, a, receipt


def low_case():
    p, a = upgrade(low_packet()),low_answer()
    for row in [*p['rules'], *a['rule_refs'], *a['rule_checks'], *a['judgments']]:
        row['revision'] = 3
    sign = archived('sign','deformation_signs','合成现场记录，存在裂缝。',value='裂缝')
    color = archived('warning','conclusion','合成预警核对记录。',role='judgement')
    color['fact_scope']['topic'] = '预警'
    inventory = archived('inventory','protection_engineering.has_protection','已设置设施。',value=True)
    structure = archived('structure','facility_function','设施功能正常。',value='正常')
    impact = archived('road','traffic_condition','道路影响调查记录。')
    series = [archived(f'w{i}','cracks.items.width_mm',f'裂缝 A 宽 {n} mm。',date=f'2020-06-0{i}',
                       item_key='A',value=n,unit='mm',normalized_value={'value':str(n),'unit':'mm'})
              for i,n in enumerate([1,3,4],1)]
    p['evidence'] = [sign,color,structure,inventory,impact,*series]
    a['support'] = [reference(sign)]
    a['judgments'][0].update(basis_kind='interpretation',support=[reference(sign)],counterevidence=[])
    for row in a['rule_checks'][0]['conditions']:
        key = row['condition_id']
        records = [sign]
        if key.startswith('trend_'):
            records = [sign,*series] if key == "trend_nonaccelerating" else series
        elif key in ('creep_confirmed','evidence_consistent'):
            records = [sign,*series]
        elif key == 'facilities_inventory':
            records = [inventory]
        elif key.startswith(('screen_structure_', 'facilities_')):
            records = [structure]
        elif key=='screen_deformation_color':
            records = [color]
        elif key=='consequences_minor':
            records = [impact]
        row.update(basis_kind='direct_source',support=[reference(r) for r in records])
    return validate_packet(p),a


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
        row['fact_scope']['observation_time']=normalize_fact_scope(object_id='synthetic')['observation_time']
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
    def test_local_observation_is_context_only_on_whole_slope(self):
        p, a = upgrade(old_packet()), upgrade_answer(old_answer())
        local = archived('local','cracks.exists','上部有裂缝。',value=True,scope_use='local_observation')
        local['fact_scope']['subject']['part_raw'] = '上部'
        local['fact_scope']['scope_kind'] = 'local'
        local['subject_id'] = 'upper'
        p['evidence'].append(local)
        validate_packet(p)
        a['support'].append(reference(local))
        self.assertEqual(validate_submission(a, p, {})['validation']['semantic_review'],'pending')
        a['support'] = [reference(local)]
        with self.assertRaisesRegex(ValueError,'局部观察'):
            validate_submission(a, p, {})
        a['support'] = [reference(p['evidence'][0])]
        a['judgments'][0].update(basis_kind='direct_source',support=[reference(local)])
        with self.assertRaisesRegex(ValueError,'局部观察'):
            validate_submission(a, p, {})
        local['scope_use'] = 'target'
        with self.assertRaisesRegex(ValueError,'局部观察'):
            validate_packet(p)
        with self.assertRaisesRegex(ValueError,'局部观察'):
            validate_submission(a, p, {})
        p['scope']['subject']['part_raw'] = '上部'
        p['scope']['subject']['subject_id'] = 'upper'
        p['evidence'] = [local]
        a['support'] = [reference(local)]
        validate_packet(p)
        self.assertEqual(validate_submission(a, p, {})['validation']['semantic_review'],'pending')

    def test_local_measurements_cannot_fill_low_risk_conditions(self):
        p, a = low_case()
        for row in p['evidence']:
            if row['field_code'] == 'cracks.items.width_mm':
                row['fact_scope']['subject']['part_raw'] = '分区甲 / 上部'
                row['fact_scope']['scope_kind'] = 'local'
                row['subject_id'] = 'upper'
                row['scope_use'] = 'local_observation'
        validate_packet(p)
        with self.assertRaisesRegex(ValueError,'局部观察'):
            validate_submission(a, p, {})

    def test_calculation_input_cannot_use_a_known_different_scenario(self):
        p, _, _ = calculation_case()
        validate_packet(p)
        p['evidence'][0]['fact_scope']['scenario'] = {'status': 'known', 'raw': '暴雨', 'code': 'rainfall'}
        with self.assertRaisesRegex(ValueError, '工况'):
            validate_packet(p)

    def test_calculated_judgment_binds_its_own_receipt(self):
        p, a, receipt = calculation_case()
        a['calculation_refs'] = [receipt['receipt_id']]
        a['judgments'][0].update(label='不稳定', basis_kind='calculation', calculation_refs=[])
        with self.assertRaisesRegex(ValueError, '本项计算回执'):
            validate_submission(a, p, {receipt['receipt_id']: receipt})
        a['judgments'][0]['calculation_refs'] = [receipt['receipt_id']]
        self.assertEqual(validate_submission(a, p, {receipt['receipt_id']: receipt})['judgments'][0]['label'], '不稳定')

    def test_receipt_with_recomputed_hash_but_forged_result_fails(self):
        p, a, receipt = calculation_case()
        receipt.pop('receipt_id')
        receipt['result']['value'] = '稳定'
        receipt['receipt_id'] = rid = 'calculation_' + packet_hash(receipt)[:24]
        a['calculation_refs'] = a['judgments'][0]['calculation_refs'] = [rid]
        with self.assertRaisesRegex(ValueError, '重算结果'):
            validate_submission(a, p, {rid:receipt})

    def test_each_judgment_needs_its_own_real_quote(self):
        p, a = upgrade(old_packet()), upgrade_answer(old_answer())
        accepted = validate_submission(a, p, {})
        self.assertEqual(accepted['validation']['semantic_review'], 'pending')
        a['judgments'][0]['support'] = []
        with self.assertRaisesRegex(ValueError, '自己的原文依据'):
            validate_submission(a, p, {})
        a['judgments'][0]['support'] = [{'evidence_id': 'unit-evidence', 'quote': '已确定整体滑移', 'reason': 'wrong'}]
        with self.assertRaisesRegex(ValueError, '完整档案引句'):
            validate_submission(a, p, {})

    def test_self_declared_direct_basis_is_not_semantic_approval(self):
        p, a = upgrade(old_packet()), upgrade_answer(old_answer())
        p['evidence'][0]['quote'] = '裂缝走向123°，未量测位移方向。'
        ref = {'evidence_id': 'unit-evidence', 'quote': p['evidence'][0]['quote'], 'reason': '待核对的解释'}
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
        for identifier in ('creep_confirmed', 'trend_nonaccelerating'):
            p, a = low_case()
            row = condition(a, identifier)
            row.update(basis_kind='missing_evidence', status='not_met',support=[],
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
        p, a = low_case()
        condition(a, 'trend_nonaccelerating').update(status='not_met', basis_kind='direct_source')
        a.update(decision='no_match', judgments=[])
        self.assertEqual(validate_submission(a, p, {})['rule_checks'][0]['outcome'], 'no_match')


if __name__ == '__main__':
    unittest.main()
