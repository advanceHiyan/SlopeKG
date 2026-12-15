"""Assessment controls using the archive boundary and a temporary SQLite store."""
from copy import deepcopy
from tests.support import bind_fixture
import unittest
from unittest.mock import Mock

from slopekg.assessment import assessment_agent as agent
from slopekg.assessment.evidence_binding import check_condition
from slopekg.assessment.evidence_contract import normalize_fact_scope
from slopekg.standard_assessment.contract import VersionConflict
from tests import test_hybrid_assessment as fixtures


class AssessmentEvidenceChangeTests(unittest.TestCase):
    setUp = fixtures.HybridLifecycleTests.setUp

    def create(self, ids, **updates):
        current = self.api._selection(self.slope['id'])
        return self.api.create({**self.body, 'selection_version':current['selection_version'],
                                'evidence_ids':ids, **updates})

    def fact(self, code, value, *, role='observed', symbol='', unit='1', stage='current', scenario='natural'):
        self.sources.clear()
        scope = normalize_fact_scope({'subject':{'part_raw':'上部'}, 'scope_kind':'local', 'role':role, 'stage':stage, 'symbol':symbol,
            'observation_time':{'precision':'day','start':'2020-01-01'},
            'scenario':{'status':'known', 'code':scenario, 'raw':'原文工况'}}, object_id=self.slope['id'])
        self.sources.append(dict(evidence_id='v1', attribute_record_id='record1', attribute_revision=1,subject_id='upper',
            identity_ready=True, slope_id=self.slope['id'], source_kind='document_excerpt',
            source={'references':[]}, document='勘察', page=1, source_hash='b'*64,
            field_code=code, field=code, value=value, unit=unit, normalized_value={'value':str(value),'unit':unit},
            quote=f'{code} {symbol} {value}', fact_scope=scope, review_status='archive_adopted', admissible=True))
        return self.sources[0]

    def test_single_object_coefficient_never_auto_promoted_by_client(self):
        self.rule.update(kind='deterministic', mode='trial', method_id='stability_gb',
                         executable=True, source_status='current', method_parameters={'fst':1.1})
        req = {'method_id':'stability_gb', 'inputs':{'fs':1.2}, 'evidence_ids':['v1'], 'parameter_basis':'原文'}
        row = self.fact('stability.factor',1.2,role='computed',symbol='Fs')
        part = '分区甲 / 单体二'
        self.detail["subjects"][0].update(parent_id="zoneA", label="单体二", display_path=part)
        self.detail["subjects"].append({"id":"zoneA","label":"分区甲","kind":"segment"})
        row['fact_scope']['subject']['part_raw'] = part
        shown = self.api.sources(self.slope['id'])
        self.assertFalse(shown['suggestions']['evidence_ids'])
        self.assertFalse(shown['evidence'][0]['local_observation'])
        self.assertIsNone(shown['evidence'][0]['parameter'])
        group, = shown['parts']
        self.assertEqual(group['part_raw'],part)
        self.assertEqual(group['parameters']['v1']['name'],'fs')
        self.assertEqual(group['suggestions']['evidence_ids'],['v1'])
        self.body.pop('part_raw')
        self.body.pop('subject_id')
        with self.assertRaisesRegex(ValueError,'部位或对象'):
            self.create(['v1'],scope_use='local_observation',local_observation=True)
        for wrong in ('整坡', '分区甲', '单体二', '分区乙 / 单体二', ['分区甲 / 单体二']):
            with self.subTest(part=wrong), self.assertRaises(ValueError):
                self.create(['v1'],part_raw=wrong,calculation_requests=[req])
        case = self.create(['v1'],subject_id='upper',part_raw=part,calculation_requests=[req])['case']
        self.assertEqual(case['packet']['scope']['subject']['part_raw'],part)
        self.assertEqual(self.api.history(self.slope['id'])[0]['part_raw'],part)
        self.assertEqual(self.api.evaluate(dict(case_id=case['case_id'],calculate_only=True))['status'],'calculated')
        other = deepcopy(row)
        other.update(evidence_id='v2',attribute_record_id='record2',subject_id='lower')
        other['fact_scope']['subject']['part_raw'] = '分区乙 / 单体二'
        self.sources.append(other)
        self.assertEqual(self.api.staleness(case),[])
        other['fact_scope']['subject']['part_raw'] = part
        self.assertEqual(self.api.staleness(case),[])
        other["subject_id"] = "upper"
        self.assertTrue(self.api.staleness(case))

    def test_local_context_stays_traceable_but_cannot_satisfy_a_whole_slope_slot(self):
        self.rule.update(output_kind='deformation_possible',context={'archive_inputs':{'crack':'cracks.exists'}})
        row = self.fact('cracks.exists',True)
        whole = deepcopy(row)
        whole.update(evidence_id='v2',attribute_record_id='record2',subject_id=None)
        whole['fact_scope']['scope_kind']='whole'
        whole['fact_scope']['subject']['part_raw'] = '整坡'
        self.sources.append(whole)
        self.body.pop('part_raw')
        self.body.pop('subject_id')
        # The request cannot reclassify a local observation as a target fact.
        case = self.create(['v1','v2'],scope_use='target',scope={'subject':{'part_raw':'上部'}})['case']
        packet = case['packet']
        self.assertEqual(packet['scope']['subject']['part_raw'],'')
        self.assertEqual([r['scope_use'] for r in packet['evidence']],['local_observation','target'])
        self.assertEqual(packet['requirements'][0]['candidate_ids'],['v2'])
        self.assertEqual(self.api.staleness(case),[])
        with self.assertRaisesRegex(ValueError,'部位或对象'):
            self.create(['v1','v2'],part_raw='上部')
        row['fact_scope']['subject']['part_raw'] = '下部'
        self.assertTrue(self.api.staleness(case))

    def test_trial_requires_same_value_symbol_role_unit_and_condition(self):
        self.rule.update(kind='deterministic', mode='trial', method_id='stability_gb',
                         executable=True, method_parameters={'fst':1.1})
        req = {'method_id':'stability_gb', 'inputs':{'fs':1.2}, 'evidence_ids':['v1'], 'parameter_basis':'原文'}
        def trial(scenario='natural'):
            return self.create(['v1'], scenario=scenario, calculation_requests=[req])['case']
        for code, value, role, symbol, unit in [
            ('slope_height_m',1.2,'observed','','m'), ('stability.factor',1.1,'computed','Fs','1'),
            ('stability.factor',1.2,'computed','Ks','1'), ('stability.factor',1.2,'computed','Fs','m'),
            ('stability.requirement',1.2,'requirement','Fs','1'), ('stability.factor',1.2,'observed','Fs','1')]:
            self.fact(code,value,role=role,symbol=symbol,unit=unit)
            with self.subTest(code=code,value=value,role=role,symbol=symbol,unit=unit), self.assertRaises(ValueError):
                trial()
        for scenario in ('rainfall','unknown','custom'):
            self.fact('stability.factor',1.2,role='computed',symbol='Fs',scenario='rainfall')
            with self.assertRaises(ValueError):
                trial(scenario)
        row = self.fact('stability.factor',1.2,role='computed',symbol='Fs')
        for qualifier in ({'about':True},{'op':'>'},{'stat':'最大'},{'range':[1.2,1.3]}):
            row['normalized_value'] = dict(value='1.2',unit='1',**qualifier)
            with self.assertRaises(ValueError):
                trial()
        row['normalized_value'] = dict(value='1.2',unit='1')
        case = trial()
        self.assertEqual(case['packet']['calculation_requests'][0]['parameter_evidence'],{'fs':'v1'})
        result = self.api.evaluate({'case_id':case['case_id'], 'calculate_only':True})
        self.assertEqual(result['calculations'][0]['result']['status'], 'ok')
        before = deepcopy(case)
        row['value'] = 1.5
        self.assertTrue(self.api.staleness(case))
        with self.assertRaises(VersionConflict):
            self.api.review(dict(result_id=result['result_id'],decision='agree'))
        self.assertEqual(self.api.get(case['case_id'])['case'], before)

    def test_trial_does_not_mix_objects_and_keeps_fixed_parameters_bound(self):
        self.rule.update(kind='deterministic', mode='trial', method_id='stability_gb', executable=True)
        row = self.fact('stability.factor',1.2,role='computed',symbol='Fs')
        row['item_key'] = 'section A'
        requirement = deepcopy(row)
        requirement.update(evidence_id='v2',attribute_record_id='record2',field_code='stability.requirement',
                           quote='Fst = 1.3',value=1.3,normalized_value={'value':'1.3','unit':'1'})
        requirement['fact_scope'].update(role='requirement',symbol='Fst')
        self.sources.append(requirement)
        req = dict(method_id='stability_gb',inputs=dict(fs=1.2,fst=1.3),
                   evidence_ids=['v1','v2'],parameter_basis='同剖面')
        def trial():
            return self.create(['v1','v2'],calculation_requests=[req])['case']
        case = trial()
        self.assertEqual(case['packet']['calculation_requests'][0]['parameter_evidence'],{'fs':'v1','fst':'v2'})
        for key, value in (('stage','design'),('mode','另一种破坏')):
            requirement['fact_scope'][key] = value
            with self.assertRaises(ValueError):
                trial()
            requirement['fact_scope'] = deepcopy({**row['fact_scope'], 'role':'requirement', 'symbol':'Fst'})
        requirement.update(item_key='section B',subject_id='lower')
        with self.assertRaises(ValueError):
            trial()

    def test_additions_and_running_changes_are_scoped_and_persisted(self):
        self.rule.update(branch='macro', output_kind='deformation_possible',
                         context={'archive_inputs':{'crack':'cracks.exists','front':'uplifts.exists'}})
        row = self.fact('cracks.exists',True)
        case = self.create(['v1'])['case']
        self.sources.append(dict(row,evidence_id='v2',attribute_record_id='other',field_code='route_name'))
        self.assertEqual(self.api.staleness(case), [])
        other = deepcopy(row)
        other.update(evidence_id='v3',attribute_record_id='other_period')
        other['fact_scope']['observation_time'].update(start='2020-02-01',end='2020-02-01')
        self.sources.append(other)
        self.assertEqual(self.api.staleness(case), [])
        self.sources.append(dict(row,evidence_id='v4',attribute_record_id='related',field_code='uplifts.exists'))
        self.assertIn('新增相关档案值',''.join(self.api.staleness(case)))
        self.sources.pop()
        self.extra_rules.append({**self.rule,'id':'new','context_available':True,'branch':'unrelated'})
        self.assertEqual(self.api.staleness(case), [])
        self.extra_rules[-1].update(branch='macro')
        self.assertIn('新增相关条款',''.join(self.api.staleness(case)))
        self.extra_rules.clear()
        row['supporting_sources'] = [{'source':{'references':[{'physical_page':3,'quote':'同值补出处'}]}}]
        self.assertEqual(self.api.staleness(case), [])
        self.assertEqual(self.api.get(case['case_id'])["support_changes"], [{"field":"cracks.exists","count":1}])
        def concurrent_change(*a, **kw):
            row['value'] = False
            return {'status':'completed','assessment':{'decision':'abstain','judgments':[]}}
        self.api.runner = Mock(side_effect=concurrent_change)
        result = self.api.evaluate({'case_id':case['case_id']})
        self.assertEqual(result['review_status'],'stale')
        self.assertIn('出处',''.join(result['stale_reasons']))
        self.api.runner.assert_called_once()
        self.assertEqual(self.api.get(case['case_id'])['results'],[result])
        with self.assertRaises(VersionConflict):
            self.api.review(dict(result_id=result['result_id'],decision='agree'))

    def test_one_value_many_citations_and_no_empty_trials(self):
        self.sources[0]["source"]["references"] = [
            {"physical_page":1, "quote":self.sources[0]["quote"]},
            {"physical_page":3, "quote":"第三页同一项"}]
        self.sources.append(dict(self.sources[0],evidence_id='other',quote='另一页同一项',page=2))
        selection = self.api.sources(self.slope['id'])
        self.assertEqual(len(selection['evidence']),1)
        self.assertEqual([r['page'] for r in selection['evidence'][0]['references']], [1,3,2])
        case = self.create(['v1'])['case']
        with self.assertRaises(ValueError):
            self.api.evaluate({'case_id':case['case_id'],'calculate_only':True})

    def test_invalid_answer_shapes_and_irrelevant_support_cannot_pass(self):
        self.rule.update(output_kind='deformation_possible')
        case = self.create(['v1'])['case']
        ref = dict(evidence_id='v1',quote=self.sources[0]['quote'],reason='原文')
        rule = dict(rule_id='R1',revision=1)
        answer = dict(decision='propose',summary='合成',judgments=[],support=[ref],counterevidence=[],
                      rule_refs=[rule],calculation_refs=[],missing=[])
        def validate():
            agent.validate_submission(answer, case['packet'], {})
        with self.assertRaises(ValueError):
            validate()
        answer['judgments'] = [dict(**rule,label='中变形可能',basis_kind='direct_source',reason='说明',
                                   support=[ref],counterevidence=[])]
        with self.assertRaises(ValueError):
            validate()
        ref['quote']='1'
        with self.assertRaisesRegex(ValueError,'完整'):
            validate()
        with self.assertRaises(ValueError):
            agent.validate_submission(dict(answer,decision='answer',judgments=[],rule_refs=[],support=[]),
                                      case['packet'],{},question=True)

    def test_low_conditions_cannot_share_height_and_require_actual_time_series(self):
        from slopekg.assessment.assessment_conditions import CONDITIONS
        row = self.fact('slope_height_m',10,unit='m')
        scope = self.create(['v1'],time={'start':'2020-01-01','end':'2020-01-31'})['case']['packet']['scope']
        item = dict(status='met',support=[{'evidence_id':'v1'}],counterevidence=[])
        for condition in CONDITIONS:
            with self.subTest(condition=condition['id']), self.assertRaisesRegex(ValueError,'字段'):
                check_condition(dict(item,condition_id=condition['id']),{'v1':row},scope)
        row = self.fact('cracks.items.width_mm',10,unit='mm')
        item.update(condition_id='trend_multiple_periods')
        with self.assertRaises(ValueError):
            check_condition(item,{'v1':row},scope)
        item['support'].append({'evidence_id':'v2'})
        second = deepcopy(row)
        second.update(attribute_record_id='r2',evidence_id='v2')
        with self.assertRaises(ValueError):
            check_condition(item,{'v1':row,'v2':second},scope)
        second['fact_scope']['observation_time'].update(start='2020-01-12',end='2020-01-12')
        check_condition(item,{'v1':row,'v2':second},scope)
        with self.assertRaisesRegex(ValueError,'三个'):
            check_condition(dict(item,condition_id='trend_nonaccelerating'),{'v1':row,'v2':second},scope)
        second.update(item_key='另一条裂缝',subject_id='lower')
        with self.assertRaises(ValueError):
            check_condition(item,{'v1':row,'v2':second},scope)

    def test_height_alone_fails_even_when_all_low_risk_boxes_have_a_real_quote(self):
        from tests import test_assessment_conditions as examples
        row = self.fact('slope_height_m',10,unit='m')
        packet = self.create(['v1'])['case']['packet']
        packet['rules'] = examples.packet()['rules']
        answer = examples.answer(packet)
        ref = dict(evidence_id='v1',quote=row['quote'],reason='合成核对')
        answer['support'] = [ref]
        for item in [*answer['judgments'], *answer['rule_checks'][0]['conditions']]:
            item.update(support=[ref],counterevidence=[],basis_kind='interpretation')
        with self.assertRaisesRegex(ValueError,'字段'):
            agent.validate_submission(answer,packet,{})

    def test_unbound_generic_degree_table_only_runs_independently(self):
        from slopekg.assessment.hybrid_assessment_http import _trial
        self.fact("slope_gradient",30,unit="°")
        self.rule.update(kind='deterministic',mode='trial',method_id='interval_score',executable=True,
                         method_parameters=dict(unit='deg',bands=[dict(lower=0,upper=40,lower_inclusive=True,
                            upper_inclusive=False,score=1,label='单项')]))
        with self.assertRaisesRegex(ValueError,'仅可独立试算'):
            self.create(['v1'])
        result = _trial(self.paths,dict(method_id='interval_score',rule_id='R1',rule_revision=1,
                                       inputs={'x':30}))
        self.assertEqual(result['status'],'ok')

    def test_unresolved_interval_allows_item_notes_but_not_approval_or_duplicate_requests(self):
        self.original = "v1"
        self.fact("slope_gradient",10,unit="°")
        self.rule.update(kind="deterministic", mode="trial", executable=True)
        bands = [{'lower': 10, 'upper': 20, 'lower_inclusive': False, 'upper_inclusive': False,
                  'score': 3, 'label': '分项'}]
        self.rule.update(method_id='interval_score', method_parameters={'unit': 'deg', 'bands': bands},
                         context={'archive_inputs': {'x':'slope_gradient'}})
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


class ArchiveAssessmentIntegrationTests(unittest.TestCase):
    """Real archive writes and reads. Synthetic rule, no external documents or model."""

    def setUp(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from slopekg.library import slope_identity
        from slopekg.assessment.hybrid_assessment import HybridAssessment
        from tests.support import workspace_paths

        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.paths = workspace_paths(Path(temp.name))
        self.audit = dict(confirmed=True, actor='测试员', reason='合成测试')
        profile = slope_identity.create(self.paths, {**self.audit, 'name':'合成边坡', 'attributes':{'side':'右侧'}})
        self.slope_id = profile['slope_id']
        self.rule = dict(id='R1', revision=1, title='测试坡度', kind='deterministic', mode='trial',
                         method_id='interval_score', executable=True, condition_text='坡度测试',
                         context={'archive_inputs':{'x':'slope_gradient'}},
                         method_parameters={'unit':'deg','bands':[
                             {'lower':20,'upper':40,'lower_inclusive':False,'upper_inclusive':False,
                              'score':3,'label':'合成'}]})
        for key, value in [('catalog', {'entries':[self.rule]}), ('get_entry',self.rule)]:
            mock = patch('slopekg.assessment.assessment_rule_library.' + key, return_value=value)
            mock.start()
            self.addCleanup(mock.stop)
        self.api = HybridAssessment(self.paths, runner=Mock(side_effect=AssertionError('不调用模型')))

    def save(self, value, *, manual=False, **updates):
        from slopekg.library import slope_attributes as attrs
        source = dict(kind='manual',basis='测试填写依据') if manual else dict(
            kind='field_observation',observer='测试员',observed_at='2020-01-01',original_description=f'坡度 {value}°')
        return attrs.save_adopted(self.paths, dict(self.audit, slope_id=self.slope_id,
            version=attrs.view(self.paths,self.slope_id)['version'], field_code='slope_gradient',
            raw_value=value, unit='°', source=source, fact_scope=dict(
                scenario=dict(code='natural',raw='天然',status='known'),role='observed',stage='current',
                subject=dict(part_raw='整坡')), **updates))['record']

    def prepare(self):
        data = self.api.sources(self.slope_id)
        self.assertEqual(len(data['evidence']),1)
        row = data['evidence'][0]
        ids = [row['evidence_id']]
        body = dict(self.audit, slope_id=self.slope_id, selection_version=data['selection_version'],
                    evidence_reviewed=True, evidence_ids=ids, rule_refs=[{'id':'R1','revision':1}],
                    time={'start':'2020-01-01','end':'2020-01-01'}, scenario='natural',
                    calculation_requests=[dict(method_id='interval_score',inputs={'x':32},
                                               evidence_ids=ids,parameter_basis='坡度')])
        return row, body

    def test_field_observation_to_trial_and_edit_without_changing_frozen_receipt(self):
        from slopekg.library import slope_identity
        record = self.save(32)
        row, body = self.prepare()
        self.assertEqual(row['parameter'],dict(name='x',value=32,unit='°'))
        case = self.api.create(body)['case']
        receipt = self.api.evaluate({'case_id':case['case_id'],'calculate_only':True})
        self.assertEqual(receipt['calculations'][0]['inputs']['x'],32)
        self.assertEqual(self.api.staleness(case),[])
        slope_identity.update(self.paths, dict(self.audit, slope_id=self.slope_id, name='合成改名',revision=1))
        self.assertEqual(self.api.staleness(case),[])
        self.save(35,record_id=record['record_id'],record_revision=record['revision'])
        data = self.api.get(case['case_id'])
        self.assertTrue(data['stale_reasons'])
        self.assertEqual(data['evidence_changes'][0]['current_value'],35)
        self.assertEqual(data['results'],[receipt])
        self.assertEqual(data['case']['packet']['evidence'][0]['value'],32)

    def test_manual_basis_visible_but_never_an_observed_trial_parameter(self):
        self.save(32,manual=True)
        row, body = self.prepare()
        self.assertEqual(row['source_kind'],'manual')
        self.assertEqual(row['quote'],'测试填写依据')
        self.assertIsNone(row['parameter'])
        with self.assertRaisesRegex(ValueError,'人工填写'):
            self.api.create(body)
        body['calculation_requests'] = []
        case = self.api.create(body)['case']
        self.assertEqual(case['packet']['requirements'][0]['candidate_ids'],[])

    def test_assessment_guards_slope_then_releases_it_without_altering_archived_value(self):
        from slopekg.library import deletion, slope_attributes
        from slopekg.standard_assessment.store import AssessmentStore

        self.assertEqual(self.api.history(self.slope_id),[])
        self.assertFalse(self.api.store.path.exists())
        record = self.save(32)
        row, body = self.prepare()
        self.assertFalse(self.api.store.path.exists())
        cid = self.api.create(body)['case']['case_id']
        receipt = self.api.evaluate({'case_id':cid,'calculate_only':True})
        self.api.review({'case_id':cid,'result_id':receipt['result_id'],'decision':'needs_evidence',
                         'actor':'核对人','reason':'合成记录','items':[{
                            'item_id':receipt['review_items'][0]['item_id'],'decision':'accept',
                            'reason':'测试回执'}]})
        pilot = AssessmentStore(self.paths.output_dir/'assessment-pilot/assessment.sqlite')
        with pilot.transaction() as db:
            pilot.put('assessment_case',dict(case_id='independent'),db)
        pilot_hash = pilot.path.read_bytes()
        slope = deletion.ref('slope',self.slope_id)
        attribute = deletion.ref('attribute',record['record_id'])
        assessment = deletion.ref('assessment',cid,'assessment-workspace/assessment.sqlite|hybrid_case')
        for target in (slope,attribute):
            preview = deletion.preview(self.paths,target)
            self.assertFalse(preview['allowed'])
            self.assertIn(assessment,[item.get('target') for item in preview['blockers']])
        plan = deletion.preview(self.paths,assessment)
        self.assertTrue(plan['allowed'],plan['blockers'])
        self.assertCountEqual([r['table'] for r in plan['rows']],['hybrid_case','hybrid_result','hybrid_review'])
        result = deletion.execute(self.paths,{'target':assessment,'revision':plan['revision']})
        self.assertEqual(result['status'],'complete')
        self.assertEqual(self.api.history(self.slope_id),[])
        self.assertTrue(deletion.preview(self.paths,slope)['allowed'])
        self.assertTrue(deletion.preview(self.paths,attribute)['allowed'])
        value, = slope_attributes.adopted_evidence(self.paths,self.slope_id)
        self.assertEqual((value['evidence_id'],value['value']),(row['evidence_id'],32))
        self.assertEqual(pilot.path.read_bytes(),pilot_hash)

    def test_raw_pdf_only_becomes_one_input_after_adoption_and_requires_valid_link(self):
        import fitz
        from slopekg.library import slope_attributes as attrs, slope_library as lib

        self.paths.raw_dir.mkdir(parents=True)
        path = self.paths.raw_dir / 'synthetic.pdf'
        quotes = ['source survey slope angle 32 deg', 'source table slope angle 32 deg']
        with fitz.open() as pdf:
            for quote in quotes:
                pdf.new_page().insert_text((30, 40),quote)
            pdf.save(path)
        sha = lib.file_hash(path)
        fact = dict(id='f1',document_id='d1',object='o1',field='坡度',field_code='slope_gradient',
                    value=32,unit='°',role='observed',status='ok',evidence=dict(physical_page=1,quote=quotes[0]))
        run = dict(recognizer='document',run_id='synthetic',processing_status='completed',documents=[
            dict(id='d1',path=str(path),source_sha256=sha,facts=[fact],objects=[
                dict(id='o1',document_id='d1',name='合成边坡',type='slope')])])
        lib.ingest(self.paths,run)
        item = lib.catalog(self.paths)['unassigned'][0]
        detail = bind_fixture(self.paths,dict(self.audit,slope_id=self.slope_id,target_revision=1,
                                 binding_id=item['id'],revision=item['revision']))
        self.assertEqual(self.api.sources(self.slope_id)['evidence'],[])
        source = detail['sources'][0]
        attrs.save_adopted(self.paths, dict(self.audit,slope_id=self.slope_id,
            version=attrs.view(self.paths,self.slope_id)['version'],field_code='slope_gradient',raw_value=32,
            unit='°',source=dict(kind='document_excerpt',binding_id=source['id'],source_hash=sha,
                                references=[dict(physical_page=n,quote=q) for n,q in enumerate(quotes,1)]),
            fact_scope=dict(subject=dict(part_raw='坡脚'),stage='current',role='observed',
                            observation_time=dict(precision='day',start='2020-01-01'),
                            scenario=dict(status='known',code='natural',raw='天然'))))
        row, body = self.prepare()
        self.assertEqual([r['page'] for r in row['references']],[1,2])
        self.assertIsNone(row['parameter'])
        with self.assertRaisesRegex(ValueError, "局部观察"):
            self.api.create(body)
        body['part_raw'] = '坡脚'
        self.assertTrue(row['subject_id'])
        body['subject_id'] = row['subject_id']
        case = self.api.create(body)['case']
        self.assertEqual(self.api.staleness(case),[])
        bind_fixture(self.paths,dict(self.audit,binding_id=source['id'],revision=source['revision'],release=True))
        self.assertEqual(self.api.sources(self.slope_id)['evidence'],[])
        self.assertTrue(self.api.staleness(case))
        with self.assertRaises(VersionConflict):
            self.api.evaluate(dict(case_id=case['case_id'],calculate_only=True))
