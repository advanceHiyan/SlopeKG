"""Targeted delivery tests. All fixtures are isolated and offline."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from slopekg.DSHscan import form_audit
from slopekg.DSHscan.gateway import dump
from slopekg.DSHscan.pipeline import sha, validate_outputs
from slopekg.config import ATTRIBUTE_DICTIONARY_FILE
from slopekg.library import attribute_contract as fields
from slopekg.library.recognition_cells import cell
from tests.support import write_form_contract


class SourceMeaningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        book = fields.compile_dictionary(json.loads(ATTRIBUTE_DICTIONARY_FILE.read_text('utf-8-sig')))
        cls.specs = {f['code']: f for f in book['fields']}

    def typed(self, field, value, quote, **metadata):
        spec = self.specs[field]
        row = dict(field_code=field, value=value, unit=spec.get('unit', ''), role='observed',
                   item_key='W1' if spec['repeat_path'] else '')
        row.update(metadata)
        return cell(row, spec, slope_id='site', quotes=[quote])

    def test_scientific_notation_preserves_scope_units_and_exponents(self):
        from slopekg.library import quantities as q
        spec=self.specs['body.volume_m3']
        for value in ('约7×10⁴', '约7 × 10^4', '约7e4', '约7E+04', '约7×10⁺⁴ m³'):
            with self.subTest(value=value):
                row=self.typed('body.volume_m3',value,'总体积约7×10⁴ m³')
                self.assertEqual(row['raw_value'],value)
                self.assertEqual(row['normalized_value'],dict(value='70000',unit='m3',about=True))
        self.assertEqual(q.number(spec,'10^4')['value'],'10000')
        self.assertEqual(q.number(spec,'10⁴')['value'],'10000')
        self.assertEqual(q.number(spec,'7×10⁻³～2E-2 m³')['range'],['0.007','0.02'])
        self.assertEqual(q.number(spec,'≤1.25e-3')['op'],'<=')
        self.assertEqual(q.number(spec,'2e-2 万m³')['value'],'200')
        for value in ('7×104','7×10','7×10^','1e9999','110^4','10^-','3e2 m','-2e3'):
            with self.subTest(value=value),self.assertRaises(ValueError):
                q.number(spec,value)
        for raw,quote in [('7','7×10⁴m³'),('4','7×10⁴m³'),('7e4','7×104m³'),
                          ('7e4','7×10³m³'),('7e4','约7×10⁴m³'),('7e4','7×10⁴m')]:
            with self.subTest(raw=raw,quote=quote),self.assertRaises(ValueError):
                self.typed('body.volume_m3',raw,quote)

    def test_direction_strike_and_force_are_different_from_aspect_dip_and_load(self):
        from slopekg.library.recognition_cells import check_owner
        for code,owner in [('slide_direction_deg','slope'),('cracks.items.strike_deg','crack')]:
            check_owner(self.specs[code],owner,'whole' if owner=='slope' else 'local')
            self.typed(code,250,'250°',unit='°')
            with self.assertRaises(ValueError):
                self.typed(code,361,'361°',unit='°')
            with self.assertRaises(ValueError):
                check_owner(self.specs[code],'plane','local')
        code='stability.residual_thrust_kn_m'
        self.typed(code,'-17.0','-17.0 kN/m',role='computed')
        for unit,role in [('kN','computed'),('kN/m³','computed'),('kN/m','requirement')]:
            with self.subTest(unit=unit,role=role),self.assertRaises(ValueError):
                self.typed(code,17,'17 '+unit,unit=unit,role=role)

    def test_design_summary_does_not_supply_real_properties(self):
        proposal = '拟建截水沟，上底1.15 m，下底0.6 m，高0.55 m'
        row = self.typed('design_note', proposal, proposal, stage='design', role='design')
        self.assertEqual(row['raw_value'], proposal)
        for field, raw, metadata in [
                ('slope_height_m', 8, {'role': 'design'}),
                ('slope_gradient', 40, {'stage': 'design', 'unit': '°'}),
                ('facility_dimensions', '0.55', {'unit': 'm'}),
                ('design_note', proposal, {'role':'observed','stage':'current'}),
                ('stability.factor', 1.25, {'role':'computed','stage':'design'})]:
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, '设计|design_note'):
                self.typed(field, raw, proposal, **metadata)

    def test_mixed_current_and_future_structure(self):
        text = '坡腰已有截水沟，两侧拟设急流槽'
        code = 'protection_engineering.protection_facilities.subtype'
        self.assertEqual(self.typed(code, '截水沟', text)['raw_value'],'截水沟')
        with self.assertRaisesRegex(ValueError, 'design_note'):
            self.typed(code, '急流槽', text)
        with self.assertRaisesRegex(ValueError, 'design_note'):
            self.typed('slope_height_m', 20, '原设计坡高20 m，实测坡高24 m')
        self.typed('slope_height_m', 24, '原设计坡高20 m，实测坡高24 m')

    def test_body_and_affected_lengths_do_not_establish_slope_length(self):
        for value,excerpt in [
                ('约60','崩塌体及危岩体位于山区，属于中低山地貌区，长度约60m，最大坡高约28m'),
                ('50','崩塌位于公路左侧，影响里程长度50m，开挖边坡高约30m'),
                (33,'危岩体长度33m，边坡长度75m')]:
            with self.subTest(excerpt=excerpt),self.assertRaisesRegex(ValueError,'坡长'):
                self.typed('slope_length_m',value,excerpt,stage='current',scope_kind='whole')
        self.typed('slope_length_m','约75','右侧危岩体边坡属于中低山地貌区，边坡长度约75m，高约30m')
        self.typed('slope_length_m',75,'危岩体长度33m，边坡长度75m')
        self.typed('body.length_m','约60','崩塌体及危岩体长度约60m')

    def test_installation_instruction_does_not_prove_existing_drainage(self):
        mixed='原边坡位于坡腰位置有截水沟，现在在两侧设置急流槽进行跌水。'
        field='protection_engineering.drainage_facility_types'
        for value,quote in [
                ('截水沟','在边坡坡顶设置梯形截水沟，边坡两侧设置急流槽进行跌水。截水沟采用片石。'),
                ('跌水与急流槽',mixed),('排水沟','坡脚增设排水沟')]:
            with self.subTest(quote=quote), self.assertRaisesRegex(ValueError,'design_note'):
                self.typed(field,[value],quote,stage='current',scope_kind='whole')
        self.typed(field,['截水沟'],mixed)
        self.typed(field,['截水沟'],'坡顶已设置梯形截水沟，现状排水顺畅。')
        self.typed(field,['边沟'],'现场实测坡脚设置边沟，局部淤积。')

    def test_failures_are_not_interchangeable(self):
        for quote in ('已发生崩落','危岩体垮塌','历史有崩塌和落石','发生滑坡','可能发生滑塌','未见滑塌'):
            with self.subTest(quote=quote),self.assertRaisesRegex(ValueError,'滑塌'):
                self.typed('collapses.exists', True, quote)
        self.typed('collapses.exists', True, '雨后后缘发生滑塌')
        self.typed('collapses.exists', False, '调查时未发生滑塌')
        self.typed('hazard_site.type', ['崩塌'], '灾点类型：崩塌')

    def test_water_body_requires_slope_relation(self):
        code = 'river_relation.is_river_adjacent'
        for quote in ('路基外侧','公路外侧为河流','道路另一侧有水库','项目沿线有河流'):
            with self.subTest(quote=quote),self.assertRaisesRegex(ValueError,'临河'):
                self.typed(code, True, quote)
        self.typed(code, True, '本坡坡脚紧邻汉江')
        self.typed(code, False, '本坡不临河')

    def test_axes_preserve_method_subject_and_combined_load(self):
        detail = dict(role='computed', method='简化法', mode='倾倒式', scope='北段', scope_kind='local',
                      scenario='other', condition='暴雨+地震', symbol='F', parameter_kind='抗倾倒')
        scope = self.typed('stability.factor','1.23','1.23',**detail)['fact_scope']
        self.assertEqual(scope['subject'],{'canonical_object_id':'site','part_raw':'北段'})
        for k in ('method','mode','scope_kind','symbol','parameter_kind'):
            self.assertEqual(scope[k],detail[k])
        self.assertEqual(scope['scenario']['raw'],'暴雨+地震')
        with self.assertRaisesRegex(ValueError, '复合工况'):
            self.typed('stability.factor','1.23','1.23',**{**detail,'scenario':'storm'})
        with self.assertRaisesRegex(ValueError, '要求值'):
            self.typed('stability.factor','1.23','设计要求值 1.23',**detail)

    def test_static_geometry_no_fake_scenario(self):
        base = {'unit':'°', 'scope_kind':'local','scope':'下部坡面'}
        row = self.typed('slope_gradient',40,'下部坡面40°',scenario='not_applicable',**base)
        self.assertEqual(row['fact_scope']['scenario'], {'raw':'','status':'not_applicable','code':''})
        original = self.typed('stability.factor','1.30','1.30',role='computed',
                              condition='现状工况',scenario='natural')
        self.assertEqual(original['fact_scope']['scenario'],{'raw':'现状工况','status':'known','code':''})
        self.assertEqual(original['raw_value'],'1.30')
        self.assertEqual(self.typed('stability.factor',1.3,'1.3',role='computed')['fact_scope']
                         ['scenario']['status'],'unknown')
        with self.assertRaisesRegex(ValueError,'工况'):
            self.typed('stability.factor',1.25,'1.25',role='computed',scenario='not_applicable')

    def test_qualifiers_and_repeated_same_number(self):
        value = self.typed('slope_height_m','最大约28','最大坡高约28 m')['normalized_value']
        self.assertEqual((value['value'],value['about'],value['stat']),('28',True,'最大'))
        for raw, quote in [('28','最大坡高约28 m'), ('约28','最大坡高约28 m'),
                           ('28','平均坡高28 m'), ('28','坡高≥28 m')]:
            with self.subTest(raw=raw,quote=quote),self.assertRaisesRegex(ValueError,'保留'):
                self.typed('slope_height_m',raw,quote)
        self.typed('slope_height_m','28','上部坡面约28 m，下部坡面28 m')
        self.typed('slope_height_m','不低于28','坡高≥28 m')

    def test_joint_set_is_not_density(self):
        self.typed('rock.joint_set_count',3,'有3组节理')
        with self.assertRaisesRegex(ValueError,'密度'):
            self.typed('rock.joint_set_count',3,'分布密度为3条/m')

    def test_distinct_topics_keep_their_own_subject(self):
        texts = ['岩体稳定','边沟堵塞','危岩发育','路基通过','边坡坡面破碎','节理贯通','地层松散']
        entries = [self.typed('conclusion', t, t, topic=t[:2], role='judgement') for t in texts]
        self.assertEqual(len({c['fact_scope']['topic'] for c in entries}),7)


class AgentReviewTests(unittest.TestCase):
    def setUp(self):
        td = TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.work = Path(td.name)
        self.manifest = {'workflow':'recognition_to_library','attribute_contract':{'version':'slope-form/2'},
            'documents':[{'document_id':'a','selected_physical_pages':[1],
                          'files':[{'path':'inputs/p1.png','kind':'source_page_image','physical_page':1}]}]}
        write_form_contract(self.work,self.manifest)
        self.outputs = self.work/'outputs'
        self.calls = [{'tool':'view_image','args':{'path':'inputs/p1.png'},'status':'ok'}]
        dump(self.outputs/'objects.json', {'objects':[dict(id='s',name='现场边坡',type='slope',document_id='a',
            source={'physical_page':1,'locator':'工点标题'})]})
        dump(self.outputs/'coverage.json', {'pages':[{'document_id':'a','physical_page':1,'status':'complete'}]})
        dump(self.outputs/'figures.json', {'figures':[]})
        (self.outputs/'report.md').write_text('report',encoding='utf8')
        self.row = dict(id='r',document_id='a',object='s',parent_object='',field='坡高',
                        field_code='slope_height_m',scope='',time='',item_key='',role='observed',
                        stage='',scope_kind='unknown',scenario='not_applicable',
                        condition='',value='约20',unit='m',status='ok',uncertainty='',
                        evidence={'physical_page':1,'quote':'坡高约20 m','locator':'工点页'})

    def test_read_summary_reconciles_all_documents_without_rewriting_a_saved_delivery(self):
        from slopekg.DSHscan.service import _summary, VERSION
        rows=[dict(status=status,attribute_mapping_status='mapped') for status in ('ok','conflict','unclear','partial')]
        run=dict(version=VERSION,summary={'facts':4,'pages':10},
                 documents=[{'facts':rows[:2]},{'facts':rows[2:]}])
        summary=_summary(run)
        self.assertEqual(run['summary'],{'facts':4,'pages':10})
        self.assertEqual(summary['unresolved'],{'unclear':1,'partial':1})
        self.assertEqual([summary[k] for k in ('filled','field_conflicts','pages')],[1,1,10])

    def test_uncertainty_is_scoped_to_its_own_value_and_counts_reconcile(self):
        rows=[dict(self.row,id=str(i),status=status,uncertainty='另一条记录的原文有疑点')
              for i,status in enumerate(('ok','conflict','partial','unclear','inferred'))]
        checked=self.verify(*rows)
        self.assertFalse(checked['errors'])
        site,=checked['site_review']
        self.assertEqual([row['id'] for row in site['review_facts']],['1','2','3','4'])
        self.assertEqual(site['filled'],1)
        counts=form_audit.delivery_counts(checked['facts']+[
            dict(field_code='@gap'),dict(field_code='@source'),dict(covered_by='r'),
            dict(validation_status='quarantined',field_code='@gap')])
        self.assertEqual(counts['unresolved'],{'partial':1,'unclear':1,'inferred':1})
        self.assertEqual(counts['field_conflicts'],1)
        self.assertEqual(sum(counts[k] for k in ('filled','source_notes','field_gaps','already_filled',
                        'field_conflicts','quarantined_facts'))+sum(counts['unresolved'].values()),counts['facts'])

    def verify(self,*rows):
        path = self.outputs/'facts.jsonl'
        path.write_text(''.join(json.dumps(r)+'\n' for r in rows),encoding='utf8')
        before = sha(path)
        result = validate_outputs(self.work,self.manifest,self.calls)
        self.assertEqual(before,sha(path))
        return result

    def test_wrong_keys_explain_what_to_fix_without_repeated_role_errors(self):
        incomplete = {k:v for k,v in self.row.items() if k not in ('role','status','condition')}
        checked = self.verify(incomplete)
        self.assertEqual(checked['facts'][0]['validation_errors'],
                         ['Missing fact fields: r 缺少 condition, role, status'])
        self.assertFalse(checked['usable_facts'])

    def calculation(self):
        def obj(key, label, kind='plane', parent='s'):
            return dict(id=key, name=label, type=kind, document_id='a', parent_object=parent,
                        source={'physical_page':1, 'locator':'对象表'})
        self.objects = [obj('s','边坡甲','slope',''), obj('w','危岩体','body'), obj('a1','L1'),
                        obj('a2','L2'), obj('s2','边坡乙','slope',''), obj('b2','L2',parent='s2')]
        dump(self.outputs/'objects.json', {'objects':self.objects})
        return dict(self.row, field='稳定系数', field_code='stability.factor', item_key='危岩体',
                    object='w', parent_object='s', scope_kind='local', scope='危岩体', role='computed',
                    stage='current', scenario='storm', condition='暴雨', mode='模式二', value='1.23', unit='1',
                    related_subjects=['a2','a1'], calculation_unit='北部剖面',
                    evidence=[dict(self.row['evidence'],quote=q) for q in
                              ('北部剖面', '模式二，L1 与 L2 组合', '暴雨 1.23')])

    def test_calculation_ownership_and_raw_ids_survive_delivery(self):
        row = self.calculation()
        checked = self.verify(row)
        self.assertFalse(checked['errors'], checked['errors'])
        self.assertEqual(checked['usable_facts'][0]['related_subjects'], ['a2','a1'])
        self.assertEqual(checked['site_review'][0]['stability.factor'], 1)
        self.assertEqual(checked['site_review'][0]['combinations'], 1)
        gap = dict(row, id='g', field_code='@gap', gap_reason='未列此项')
        self.assertEqual(self.verify(dict(gap,related_subjects=['a1','a2']),row)['facts'][0]['covered_by'],'r')
        for key, empty in (('calculation_unit',''), ('related_subjects',[])):
            self.assertNotIn('covered_by', self.verify({**gap,key:empty},row)['facts'][0])

    def test_reject_wrong_member_or_scope_before_preview(self):
        row = self.calculation()
        cases = [dict(related_subjects=m) for m in (
            'a1,a2', ['a1'], ['a1','a1'], ['w','a1'], ['s','a1'], ['a1','b2'],
            ['a1','missing'], ['a1',None], ['a1',{}], ['a1',' a2'])]
        cases.extend(dict(calculation_unit=u) for u in (False, None, ['北部剖面'], '南部剖面','北部剖面\n','一'*201))
        for changes in cases:
            with self.subTest(changes=changes):
                result = self.verify({**row,**changes})
                self.assertEqual(result['usable_facts'], [])
                self.assertEqual(result['diagnostics'][0]['code'],'form_cell')
                self.assertIn('r 原页 [1]',result['errors'][0])
        self.objects[3]['document_id']='other'
        with self.assertRaisesRegex(ValueError,'同一份原件'):
            form_audit.check_calculation_scope(row, {o['id']:o for o in self.objects},
                                               [r['quote'] for r in row['evidence']])

    def test_member_ids_need_shared_source_anchors_not_a_specific_wording(self):
        row = self.calculation()
        for quotes in (['L1','L2'], ['L1 与 L20 组合']):
            refs = [dict(self.row['evidence'],quote=q,locator='L1 和 L2 组合') for q in quotes]
            checked = self.verify(dict(row, evidence=refs + row['evidence'][::2]))
            self.assertFalse(checked['usable_facts'], quotes)
            self.assertIn('组合', checked['errors'][0])
        for quote in ('L1、L2', 'L1 与 L2 分别测量后按同一滑块计算', 'L1 与 L2 未形成组合，复查后按共同作用验算'):
            refs = [dict(self.row['evidence'],quote=quote,locator='计算表组合栏')]
            self.assertFalse(self.verify(dict(row,evidence=refs + row['evidence'][::2]))['errors'])
        for field in ('@source','@gap'):
            self.assertIn('组合',self.verify(dict(row,field_code=field,
                            related_subjects=['a1','b2']))['errors'][0])

    def test_single_body_result_cannot_be_promoted_to_whole_on_first_write(self):
        row = self.calculation()
        del row['related_subjects'], row['calculation_unit']
        for condition,scenario,value in [('天然','natural','1.24'), ('饱和','saturated','1.05')]:
            quote = '单个危岩体稳定性计算表 ' + condition + ' ' + value
            candidate = dict(row, condition=condition, scenario=scenario, value=value, mode='滑移式',
                             evidence=dict(self.row['evidence'],quote=quote))
            self.assertFalse(self.verify(candidate)['errors'])
            wrong = dict(candidate, object='s', parent_object='', scope_kind='whole',scope='')
            self.assertIn('单体', self.verify(wrong)['errors'][0])

    def test_both_reading_modes_describe_optional_axes(self):
        from slopekg.models.prompts import Agent
        for key in ('mode', 'calculation_unit', 'related_subjects'):
            self.assertNotIn(key, form_audit.DELIVERY_SHAPE['facts'])
            for mode in (False, True):
                task = Agent.task(form_audit.DELIVERY_SHAPE, text_only=mode)
                self.assertIn(key, task)
                self.assertIn('body.failure_mode', task)
                self.assertIn('slope_aspect_deg', task)
                self.assertIn('同一原件同一边坡', task)

    def test_free_report_never_rewrites_coverage_or_supplies_facts(self):
        report = '本段坡面产状 206°/78°，斜坡结构为切向坡，主要破坏模式为局部崩落及楔形体破坏。'
        (self.outputs/'report.md').write_text(report,encoding='utf8')
        result = self.verify(self.row)
        self.assertFalse(result['errors'])
        self.assertEqual(result['coverage']['pages'][0]['status'],'complete')
        self.assertEqual([r['field_code'] for r in result['usable_facts']],['slope_height_m'])

    def test_optional_axes_are_structural_not_guessed_from_prose(self):
        row = self.calculation()
        body = dict(row,field_code='body.failure_mode',value='前缘崩落',unit='',role='judgement',
                    evidence=dict(self.row['evidence'],quote='A-A剖面，模式二，L1 与 L2 组合，前缘崩落'))
        for key in ('mode','calculation_unit','related_subjects'):
            del body[key]
        result = self.verify(body)
        self.assertFalse(result['errors'])
        self.assertNotIn('mode',result['usable_facts'][0])
        self.assertFalse(self.verify(dict(body,mode='前部局部破坏'))['errors'])
        self.assertFalse(self.verify(dict(body,mode=['模式二']))['usable_facts'])

    def test_rejected_row_or_non_text_reason_cannot_cover_an_empty_page(self):
        dump(self.outputs/'coverage.json',{'pages':[dict(document_id='a',physical_page=1,
                                                        status='complete',no_facts_reason=True)]})
        invalid = dict(self.row, calculation_unit='没有引文的断面')
        self.assertIn('unexplained_page',[d['code'] for d in self.verify(invalid)['diagnostics']])
        self.assertNotIn('unexplained_page',[d['code'] for d in self.verify(self.row)['diagnostics']])

    def test_missing_axes_or_competing_keys_return_to_the_model(self):
        for missing in ('stage','scenario','scope_kind'):
            row = dict(self.row)
            del row[missing]
            checked = self.verify(row)
            self.assertFalse(checked['usable_facts'])
            self.assertIn(missing,checked['errors'][0])
        for key in form_audit.DELIVERY_SHAPE['forbidden_facts']:
            with self.subTest(key=key):
                self.assertFalse(self.verify({**self.row,key:'other'})['usable_facts'])
        row = {**self.row,'evidence':{**self.row['evidence'],'quote':'竣工时坡高约20 m'}}
        self.assertEqual(self.verify(row)['usable_facts'][0]['stage'],'')

    def test_only_the_declared_physical_object_receives_the_value(self):
        def obj(key,kind,parent):
            return dict(id=key,name=key,type=kind,parent_object=parent,document_id='a',
                        source={'physical_page':1,'locator':key})
        dump(self.outputs/'objects.json',{'objects':[obj('s','slope',''),obj('P1','section','s'),
                obj('t','table','P1'),obj('c','calculation','s')]})
        for owner, parent, extent in [('t','P1','local'),('c','s','whole'),('P1','s','unknown'),
                                      ('s','','local'),('P1','s','whole')]:
            checked = self.verify({**self.row,'object':owner,'parent_object':parent,'scope_kind':extent})
            self.assertFalse(checked['usable_facts'])
            self.assertIn('原页 [1]',checked['errors'][0])
        self.assertEqual(self.verify({**self.row,'object':'P1','parent_object':'s','scope_kind':'local'})['errors'],[])
        self.assertEqual(self.verify({**self.row,'scope_kind':'whole'})['errors'],[])

    def test_contract_must_be_read_completely(self):
        path = self.work/'attribute-dictionary.txt'
        path.write_text('a\nb\nc\n',encoding='utf8')
        self.manifest['attribute_dictionary_sha256'] = sha(path)
        self.calls.extend([{'tool':'read_text','status':'ok','args':{'path':path.name,'line_count':1}},
                          {'tool':'read_text','status':'error','args':{'path':path.name}}])
        self.assertEqual(self.verify(self.row)['diagnostics'][0]['code'],'unread_dictionary')
        self.calls.append({'tool':'read_text','status':'ok','args':{'path':'./'+path.name,'start_line':2}})
        self.assertEqual(self.verify(self.row)['errors'],[])

    def test_false_gap_is_counted_once_but_original_stays_intact(self):
        gap = {**self.row,'id':'gap','field_code':'@gap','gap_reason':'无对应栏'}
        result = self.verify(gap,self.row)
        self.assertEqual(result['errors'],[])
        self.assertEqual(result['site_review'][0]['already_filled'],1)
        self.assertEqual(result['site_review'][0]['filled'],1)
        self.assertEqual(result['facts'][0]['covered_by'],'r')
        self.assertEqual(result['facts'][0]['original_field_code'],'@gap')
        self.assertNotIn('covered_by',self.verify({**gap,'scope':'其他坡段'},self.row)['facts'][0])

    def test_repair_signal_for_background_value_not_unrelated_information(self):
        source = {**self.row, 'field_code':'@source'}
        self.assertEqual(self.verify(source)['diagnostics'][0]['code'],'form_cell')
        self.assertEqual(self.verify({**source,'field':'项目建设单位','value':'市政公司'})['errors'],[])
        self.assertEqual(self.verify()['diagnostics'][0]['code'],'unexplained_page')

    def test_source_page_and_real_worksite(self):
        row = dict(document_id='a',name='现场边坡',type='slope')
        form_audit.check_worksite({**row,'source':[{'physical_page':1,'locator':'汇总表'},
            {'physical_page':2,'locator':'剖面'}]}, {('a',1), ('a',2)})
        for src in ({'physical_pages':[1,2],'locator':'汇总表'}, {'physical_page':1,'document_id':'b','locator':'表'}):
            with self.assertRaisesRegex(ValueError,'原件|本件'):
                form_audit.check_worksite({**row,'source':src},{('a',1)})
        with self.assertRaisesRegex(ValueError,'拟建'):
            form_audit.check_worksite({**row,'name':'拟建左侧边坡',
                                       'source':{'physical_page':1,'locator':'标题'}},{('a',1)})

    def test_corrupt_parent_does_not_loop(self):
        dump(self.outputs/'objects.json',{'objects':[{
            'id':k,'type':'part','name':k,'parent_object':parent,'document_id':'a',
            'source':{'physical_page':1,'locator':k}} for k,parent in [('s','u'),('u','v'),('v','u')]]})
        result = self.verify({**self.row,'parent_object':'u'})
        self.assertTrue(any(d['code']=='object_parent_cycle' for d in result['diagnostics']))
