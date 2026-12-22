"""原27条的对照索引、原表分档和档案取参的独立回归。"""
import json
import math
import unittest

from slopekg.assessment import professional_rules as rules
from slopekg.assessment import professional_tables as tables
from slopekg.assessment.analysis_math import archive_calcs, compute, summarize_series, tools
from slopekg.library.attribute_contract import contract


# 只用于核对旧编号覆盖。定性判读由分析流程执行，数值验算覆盖下列可计算部分。
INDEX = {
    'R01': ('slide', '表4'), 'R02': ('phase', '表5'), 'R03': ('collapse', '表6'),
    'R04': ('debris', '表7'), 'R05': ('debris', '表8'), 'R06': ('debris', '表9'),
    'R07': ('monitor', '红橙黄'), 'R08': ('movement', '大变形'), 'R09': ('facility', '大变形'),
    'R10': ('movement', '中变形'), 'R11': ('facility', '中等局部'), 'R12': ('creep', '表4.4.1'),
    'R13': ('stable', '非常稳定'), 'R14': ('synthesis', '综合'), 'R15': ('monitor', 'Δx/Δt'),
    'R16': ('external', '5.1.6'), 'R17': ('bishop_d30', '3.6.9'), 'R18': ('imbalance_d30', '3.6.10'),
    'R19': ('thrust_3334', '5.4.9'), 'R20': ('stability_gb', '表4'),
    'R21': ('stability_3334', '表5.1.5'), 'R22': ('annex9', '0.985'), 'R23': ('annex10', '1.000'),
    'R24': ('annex9', '坡度'), 'R25': ('annex10', '坡度'),
    'R26': ('circular_project_20261127', '第1页'), 'R27': ('planar_project_20261127', '第2页'),
}


def example(m):
    text = tools()[m]
    return json.JSONDecoder().raw_decode(text[text.index('{'):])[0]


def assigned_bands(method, ids):
    return {i.code: {'band': i.bands[int(k)]}
            for i, k in zip(tables._TABLES[method][1], ids, strict=True)}


class ProfessionalMethods(unittest.TestCase):
    def test_index(self):
        catalog = rules.catalog()
        lookup = {r['method']: r for r in catalog}
        self.assertEqual(len(lookup), len(catalog))
        self.assertEqual(set(INDEX), {f'R{i:02}' for i in range(1, 28)})
        for method, fragment in INDEX.values():
            self.assertIn(fragment, str(lookup[method]))
        self.assertEqual(set(lookup) - {m for m, _ in INDEX.values()},
                         {'numerical', 'stability', 'gb14', 'gb_hazard'})
        for row in catalog:
            self.assertTrue(all(row[key] for key in ('source', 'fields', 'logic', 'output', 'criteria', 'route')))
            self.assertLessEqual(set(row['related']), set(lookup))
        self.assertEqual(set(tools()), {k for r in catalog for k in r['tools']})
        fields = [f['code'] for f in contract()['fields']]
        for r in catalog:
            for code in r['fields']:
                self.assertTrue(any(f.startswith(code) for f in fields), (r['method'], code))

    def test_qualitative_material_for_analysis(self):
        # 只验收研判可见的原件条件与反证，不把目录命中算作模型已判对。
        cases = {
            'R01': ('平均坡度＞40°', '前缘', '后缘', 'Fs＞Fst'),
            'R02': ('蠕动', '滑动带', '两侧', '无新增扩大'),
            'R03': ('平行沟谷', '近期掉块', '欠稳定', '无新裂隙', '分歧'),
            'R04': ('物源', '沟口', '降雨强度', '定性'),
            'R05': ('86 原表空档', '保留单位矛盾'),
            'R06': ('交角', '卡口', '无堵塞依据'),
            'R08': ('下错', '方向与坡体运动一致', '变形可能', '复核'),
            'R09': ('显著开裂', '锚头', '抗滑桩', '截排水系统'),
            'R10': ('单独发育', '无多部位联动', '无整体滑移迹象'),
            'R11': ('中等局部变形', '功能尚好', '未达到结构破坏'),
            'R12': ('多期量测', '未设置相应防护', '自然排水', '疑似中、高风险迹象'),
            'R13': ('无独立阈值', '局部治理后稳定', '相反证据'),
            'R14': ('现状风险', '符合的最高等级', '调查与量测结果不一致'),
            'R16': ('共同作用', '滞后响应', '核定', '持续性损伤', '同步更新基础风险等级'),
        }
        lookup = {r['method']: r for r in rules.catalog()}
        for key, terms in cases.items():
            with self.subTest(key=key):
                row = lookup[INDEX[key][0]]
                self.assertFalse([t for t in terms if t not in str(row)])

    def test_all_examples(self):
        for method in tools():
            with self.subTest(method=method):
                r = compute(method, example(method))
                expected = {'annex9': 'missing_input', 'annex10': 'missing_input', 'gb_hazard': 'unresolved_rule'}
                self.assertEqual(r['status'], expected.get(method, 'ok'), r)
                json.dumps(r, allow_nan=False)
                self.assertNotIn('method_version', r)
                self.assertEqual(compute(method, {})['status'], 'missing_input')

    def test_intersection_against_three_independent_projection_equations(self):
        def line(first, second, face):
            return compute('intersection', dict(plane1=first, plane2=second, slope=face))['value']

        a, b, face = [182, 70], [70, 65], [200, 80]
        result = line(a, b, face)
        self.assertEqual(result, line(b, a, face))
        self.assertAlmostEqual(result['trend_deg'], 121.24748537585)
        self.assertAlmostEqual(result['plunge_deg'], 53.315703970169)
        self.assertAlmostEqual(result['apparent_dip_deg'], 47.88573273327)
        self.assertEqual(result['relation'], '交线进入坡体')
        for plane, key in [(a, 'plunge_deg'), (b, 'plunge_deg'), (face, 'apparent_dip_deg')]:
            expected = math.tan(math.radians(plane[1])) * math.cos(math.radians(plane[0] - result['trend_deg']))
            self.assertAlmostEqual(math.tan(math.radians(result[key])), expected)
        self.assertEqual(line(a, b, [121, 80])['relation'], '向坡外出露')
        self.assertEqual(line(a, b, [20, 80])['relation'], '指向坡内')
        self.assertEqual(line(a, b, a)['relation'], '沿坡面临界方向')
        self.assertIsNone(line(a, a, face))
        self.assertIsNone(line([0, 90], [180, 90], face))
        self.assertIsNone(line([0, 45], [180, 40], face)['trend_deg'])
        self.assertEqual(line([0, 90], [90, 90], face)['plunge_deg'], 90)
        self.assertEqual(compute('intersection', dict(plane1=a, plane2=b))['status'], 'ok')
        self.assertEqual(compute('intersection', dict(plane1=a, plane2=[100, 110]))['status'], 'invalid_input')

    def test_boundary_and_data_units(self):
        def options(method, key, value):
            r = compute(method, {'values': {key: value}})
            return [v['score'] for v in r['intermediates']['分项'][0]['options']]
        for v in (30, 40):
            self.assertEqual(options('annex9', 'slope_gradient', v), [55])
        for v, scores in [(10, [90, 65]), (25, [65, 25]), (40, [25, 55]), (45, [55]),
                          (50, [55]), (51, [85]), ('40～50', [25, 55])]:
            self.assertEqual(options('annex10', 'slope_gradient', v), scores)
        self.assertEqual(options('annex9', 'slope_gradient', {'range': [50, 85], 'unit': '°'}), [20])
        self.assertEqual(options('annex9', 'slope_gradient', {'value': 40, 'op': '>'}), [20])
        self.assertEqual(options('annex9', 'slope_gradient', {'ratio': [1, 1], 'unit': '坡比'}), [])
        self.assertEqual(options('annex9', 'slope_gradient', {'ratio': [1, 1], 'unit': 'V:H'}), [20])
        self.assertEqual(options('annex9', 'slope_gradient', {'value': 100, 'unit': '%'}), [20])
        self.assertEqual(options('annex9', 'free_face_height_m', {'value': 400, 'unit': 'cm'}), [65])
        self.assertEqual(options('annex9', 'slope_structure', '逆向坡'), [90])
        self.assertEqual(options('annex9', 'slope_structure', '斜向坡'), [])
        self.assertEqual(options('annex9', 'facility_function', '已设防护'), [])
        for height in (5.1, 20.9, 50.01, 80.1, 81):
            self.assertEqual(options('annex9', 'slope_height_m', height), [])

    def test_annex9_shared_weights_not_double_counted(self):
        r = compute('annex9', {'values': assigned_bands('annex9', '0' * 15)})
        self.assertIsNone(r['value'])
        self.assertEqual(r['status'], 'unresolved_rule')
        self.assertEqual(r['intermediates']['确定项小计'], 85.36)
        self.assertEqual([v['假设总分'] for v in r['intermediates']['共用权重试算'].values()],
                         [87.16, 86.86, 87.01])

    def test_annex10_total_exact_and_boundary(self):
        for data, total, levels in [('0' * 13, 89.4, ['低']), ('3243023122200', 30, ['高', '中等']),
                                    ('2420022000220', 70, ['中等', '低'])]:
            r = compute('annex10', {'values': assigned_bands('annex10', data)})
            self.assertEqual(r['value'], total)
            self.assertEqual(r['intermediates']['表内危险性'], levels)
        values = assigned_bands('annex10', '0' * 13)
        values['slope_gradient'] = 40
        self.assertIsNone(compute('annex10', {'values': values})['value'])

    def test_debris(self):
        self.assertEqual(compute('debris', dict(qualitative='强发育'))['intermediates']['表7定性'], '强发育')
        for choices, score, verdict in [('CCDCBABACACBAAA', 85, '弱发育'), ('CCDCBABACABAABA', 86, '原表86分空档'),
                                        ('CCDCBABACABAAAA', 87, '中等发育'), ('BAAACCAAABBAAAA', 115, '中等发育'),
                                        ('BAAACCAAAAABAAA', 116, '强发育')]:
            r = compute('debris', dict(choices=list(choices)))
            self.assertEqual((r['value'], r['message']), (score, verdict))
        for i, label in enumerate(('严重', '中等', '轻微', '无')):
            r = compute('debris', dict(choices=['A'] * 14, blockage=label, qualitative='弱发育'))
            self.assertEqual(r['value'], 130 - i)
            self.assertEqual(r['intermediates']['表7定性'], '弱发育')
        self.assertEqual(compute('debris', dict(choices=['A'] * 15, blockage='无'))['status'], 'unresolved_rule')
        self.assertEqual(compute('debris', {'blockage': '轻微'})['intermediates']['已知项小计'], 2)

    def test_gb14_rock_and_soil(self):
        self.assertEqual(compute('gb14', example('gb14'))['value'], '强发育')
        malformed = dict(example('gb14'), erosion='有流土掉块')
        self.assertEqual(compute('gb14', malformed)['status'], 'invalid_input')
        for height in (2, 4):
            data = dict(material='滨海堆积', groundwater=True, height_m=height,
                        erosion='有流土', deformation='上部有轻微变形')
            self.assertEqual(compute('gb14', data)['value'], '中等发育')
            self.assertIsNone(compute('gb14', dict(data, height_m=1))['value'])
        rock = dict(example('gb14'), height_m=3, dip_deg=5, erosion='无流土无掉块', deformation='无坡面变形')
        self.assertEqual(compute('gb14', rock)['value'], '弱发育')
        self.assertIsNone(compute('gb14', dict(rock, groundwater=False))['value'])
        self.assertEqual(compute('gb14', dict(rock, object_type='危岩体'))['status'], 'not_applicable')

    def test_gb15_to_17(self):
        for dev, levels in [('强', ['大', '大', '中等']), ('中等', ['大', '中等', '小']), ('弱', ['中等', '中等', '小'])]:
            for harm, level in zip(('大', '中等', '小'), levels):
                self.assertEqual(compute('gb_hazard', dict(development=dev, trigger='自然', harm=harm))['value'], level)
        for key, bounds in [('deaths', (3, 10)), ('exposed', (10, 100)), ('potential_loss_wan', (100, 500)), ('loss_wan', (100, 500))]:
            for n in bounds:
                r = compute('gb_hazard', dict(development='中等', trigger='人为', **{key: n}))
                self.assertEqual(r['value'], '中等')
        self.assertEqual(compute('gb_hazard', dict(development='弱', harm='大'))['status'], 'missing_input')
        self.assertIsNone(compute('gb_hazard', example('gb_hazard'))['value'])

    def test_3334_and_gb_differ(self):
        self.assertEqual(compute('stability_gb', {'fs': 1})['value'], '不稳定')
        self.assertEqual(compute('stability_3334', dict(fs=1, scenario='normal'))['value'], '欠稳定')
        for scenario in ('saturated', 'earthquake', 'natural'):
            self.assertEqual(compute('check_3334', dict(scenario=scenario))['status'], 'not_applicable')
        for fs, result in [(1.09, '低于区间下限'), (1.10, None), (1.15, '达到整个要求区间')]:
            self.assertEqual(compute('check_3334', dict(grade='Ⅱ级', fs=fs, scenario='rain'))['value'], result)
        self.assertEqual(compute('check_3334', dict(grade='Ⅱ级', fs=1.1, scenario='rain', ks=1.1))['value'], '达到要求')

    def test_ppt_requires_explicit_water_terms(self):
        method = 'planar_project_20261127'
        x = example(method)
        self.assertEqual(compute(method, dict(x, scenario='saturated'))['status'], 'ok')
        x.pop('water_surface_angle_deg')
        self.assertEqual(compute(method, x)['status'], 'missing_input')
        dry = compute(method, dict(x, pw_kn_m=0))
        self.assertEqual(dry['status'], 'ok')
        self.assertIn('未计入动水压力', dry['message'])

    def test_loaded_slice_fs_and_design_thrust_at_pile(self):
        # Parallel bases, sin(30°)=0.5, friction zero, transfer coefficient 1.
        rows = [dict(alpha_deg=30, phi_deg=0, c_kpa=c, l_m=1) for c in (55, 50)]
        imbalance = dict(scenario='storm', width_m=1, e0_kn=0, target_slice=1,
                         slices=[dict(row, wq_kn=100) for row in rows])
        design = dict(scenario='storm', grade='Ⅱ级', ks=1.1, t0_kn_m=0, target_slice=1,
                      slices=[dict(row, w_kn_m=100) for row in rows])
        for load in (0, 40):
            imbalance['slices'][0]['extra_kn'] = load
            design['slices'][0]['extra_kn_m'] = load
            fs = compute('imbalance_d30', dict(imbalance, bracket=[0.5, 1.5]))
            self.assertAlmostEqual(fs['value'], 105/(100+load/2))
            self.assertAlmostEqual(fs['intermediates']['target_remaining_kn'], 50+load/2-55/fs['value'])
            given = compute('imbalance_d30', dict(imbalance, fs=1))
            self.assertAlmostEqual(given['value'], load/2-5)
            self.assertAlmostEqual(given['intermediates']['terminal_kn'], load/2-5)
            r = compute('thrust_3334', design)
            self.assertAlmostEqual(r['value'], 0.55*load)
            self.assertAlmostEqual(r['intermediates']['terminal_kn_m'], 0.55*load+5)
            self.assertIn('条件试算', r['message'])
            self.assertIn('第 1 条块出口', r['message'])
        for index in (0, 1.5, 3):
            self.assertEqual(compute('thrust_3334', dict(design, target_slice=index))['status'], 'invalid_input')
        self.assertEqual(compute('check_3334', dict(scenario='storm', grade='Ⅱ级', fs=1.1, ks=1.1))['value'], '达到要求')

    def test_monitor_and_series(self):
        samples = [dict(time=f'2026-02-0{d}', value=v) for d, v in [(3, 2), (1, 0), (4, 5)]]
        r = compute('monitor', dict(samples=samples, unit='mm'))
        self.assertAlmostEqual(r['value'], 5 / 3)
        self.assertIn('递增', r['intermediates']['速率趋势'])
        samples[-1]['point'] = '另一点'
        self.assertEqual(compute('monitor', dict(samples=samples, unit='mm'))['status'], 'invalid_input')
        rows = [dict(time=s['time'], fields={'单日雨量值': [s['value']], '累计雨量值': [s['value']]}) for s in samples]
        stats = summarize_series(rows)['intermediates']['分量统计']
        self.assertEqual(stats['单日雨量值']['已记录日雨量合计'], 7)
        self.assertEqual(stats['累计雨量值']['变化量'], 5)
        rows = [dict(time=s['time'], fields={'非单日雨量备注': [s['value']], '单日雨量值': [1,2]})
                for s in samples]
        stats = summarize_series(rows)['intermediates']['分量统计']
        self.assertNotIn('已记录日雨量合计', stats['非单日雨量备注'])
        self.assertEqual(stats['单日雨量值 第2分量']['已记录日雨量合计'], 2*len(samples))

    def test_warning_thresholds(self):
        for a, b, level in [(59, 59, '未达蓝色'), (60, 60, '蓝'), (75, 0, '蓝'), (70, 70, '黄'),
                            (85, 0, '黄'), (85, 85, '橙'), (0, -100, '橙'), (100, 100, '红')]:
            r = compute('warning', dict(amount=a, rate=b, amount_limit=100, rate_limit=100))
            self.assertEqual(r['value'], level)
            self.assertNotIn('条文2.1.1', r['intermediates'])
        self.assertEqual(compute('warning', dict(amount=90, amount_limit=100))['status'], 'missing_input')
        for color in '红橙黄':
            r = compute('warning', dict(existing=color, standard_applicable=True))
            self.assertEqual(r['intermediates']['条文2.1.1'], '高风险')
        r = compute('warning', dict(existing='蓝色预警', persistent=True))
        self.assertIn('蠕变线索', r['message'])
        self.assertNotIn('低风险', r['message'])

    def test_merge_equal_signed_rates_and_terminal_plateau(self):
        def reading(values):
            return compute('monitor', dict(unit='mm', samples=[
                dict(time=f'2015-03-{day:02}', value=v) for day, v in values]))

        r = reading([(1, 2), (2, 6), (3, 10), (4, 9), (6, 9), (11, 9)])
        peak = r['intermediates']['速率绝对值最大连续段']
        self.assertEqual((peak['intervals'], peak['change'], peak['rate']), (2, 8, 4))
        tail = r['intermediates']['末尾连续不变段']
        self.assertEqual((tail['start_value'], tail['end_value'], tail['days'], tail['unit']), (9, 9, 7, 'mm'))
        r = reading([(1, 10), (2, 6), (4, -2), (5, 2)])
        self.assertEqual(r['intermediates']['速率绝对值最大连续段']['change'], -12)
        self.assertIsNone(r['intermediates']['末尾连续不变段'])
        self.assertEqual(len(r['intermediates']['同速合并段']), 2)

    def test_yanchi_figure_4_8(self):
        # G347 盐池段工程原件 183447.pdf 物理第10页图4-8 表格，原单位 cm。年份据第11页。
        dates = '01-02 01-10 01-17 01-23 01-31 02-08 02-26 03-02 03-11 03-18 03-25 ' \
                '04-10 04-13 04-15 04-16 04-21 04-23 04-24 04-27 04-28 04-30 05-03 05-04'
        readings = [21.5]*6 + [21.6, 21.8, 21.9, 22.3, 22.7] + [23.0]*4 + [23.1]*8
        samples = [dict(time='2015-' + day, value=v) for day, v in zip(dates.split(), readings, strict=True)]
        d = compute('monitor', dict(unit='cm', samples=samples))['intermediates']
        peak, tail = d['速率绝对值最大连续段'], d['末尾连续不变段']
        self.assertEqual((d['期次'], d['区间变化量']), (23, 1.6))
        self.assertEqual((peak['start'][:10], peak['end'][:10], peak['days'], peak['change']),
                         ('2015-03-11', '2015-03-25', 14, 0.8))
        self.assertAlmostEqual(peak['rate'] * 10, 8 / 14)
        self.assertEqual((tail['start'][:10], tail['end'][:10], tail['days'], tail['end_value']),
                         ('2015-04-21', '2015-05-04', 13, 23.1))
        self.assertAlmostEqual(compute('monitor', dict(unit='cm', samples=samples[5:]))['value'] * 10, 16 / 85)

    def test_dynamic_comment_does_not_mask_direct_evidence(self):
        case = {'base':'未给定（仅有历史记录）','direct':[1], 'factors':{'降雨':'中'}}
        r = compute('dynamic', case)
        self.assertEqual(r['value'],'高')
        self.assertEqual(r['intermediates']['基础等级说明'],case['base'])
        self.assertEqual(r['intermediates']['单因素各自最高档']['降雨'],'中')
        r = compute('dynamic',dict(case,direct=[],judgement='低'))
        self.assertIsNone(r['value'])
        self.assertIn('低',r['message'])

    def test_dynamic(self):
        for item in (1, 2, 3):
            self.assertEqual(compute('dynamic', {'direct': [item]})['value'], '高')
        data = dict(base='高', factors={'外部水体': ['低', '中'], '降雨': ['中', '高']}, changed=True)
        r = compute('dynamic', data)
        self.assertEqual(r['intermediates']['单因素各自最高档'], {'外部水体': '中', '降雨': '高'})
        self.assertIsNone(r['value'])
        self.assertIn('滞后', r['message'])
        self.assertIsNone(compute('dynamic', dict(data, judgement='中'))['value'])
        r = compute('dynamic', dict(base='高', judgement='中', downgrade=dict(controlled=True, trend=True, facilities=True)))
        self.assertEqual(r['value'], '中')

    def test_archive_calc(self):
        def archive(code, value, scenario='natural', part='全坡', **kwargs):
            return dict(record_id=code, field_code=code, normalized_value=value, fact_scope={
                'role':'computed','subject': {'part_raw': part}, 'scenario': {'code': scenario, 'raw':scenario,'status':'known'}},
                slope_id='s', subject_id='m', source=kwargs.get('source', {'source_hash':'doc'}))
        records = [archive('slope_gradient', {'unit': '°', 'range': [50, 85]}),
                   archive('slope_gradient', {'unit': '°', 'value': 72}, part='危岩体'),
                   archive('hazard_site.type', ['崩塌']), archive('material.cohesion', {'unit': 'kPa', 'value': 100}),
                   archive('material.friction_angle', {'unit': '°', 'value': 28}, scenario='saturated')]
        partials = archive_calcs(records)
        self.assertEqual([r['method'] for r in partials], ['annex9', 'annex9'])
        self.assertEqual([r['result']['intermediates']['确定项小计'] for r in partials], [3, 3])
        records.append(archive('material.friction_angle', {'unit': '°', 'value': 30}))
        records.append(archive('monitoring.measurement', {'value': '16', 'unit': 'mm'},
                               source={'quote': '缝宽累计变形量达1.6cm'}))
        records[-1]['fact_scope']['observation_time'] = {'raw': '2015年2月8日至2015年5月4日'}
        self.assertFalse(any(r['method']=='monitor' for r in archive_calcs(records)))
        records[-1]['fact_scope']['measurement'] = {'type':'累计', 'start':'2015-02-08'}
        results = {r['method']: r['result'] for r in archive_calcs(records)}
        self.assertAlmostEqual(results['monitor']['value'], 16 / 85)
        self.assertEqual(results['materials']['value'], dict(c_kpa=100, phi_deg=30))

    def test_measurements_use_reading_type_not_quoted_words(self):
        def reading(kind, value, quote, start='2024-03-01', end='2024-03-11', baseline=''):
            return dict(record_id=kind, field_code='monitoring.measurement',
                        normalized_value=dict(value=value, unit='mm'), source={'quote':quote},
                        fact_scope=dict(measurement=dict(type=kind,start=baseline),
                                        observation_time=dict(start=start,end=end)))
        quote = '期末绝对缝宽20 mm，累计变化量为2 mm。'
        for words in (quote, '缝宽共增加2 mm。', '2 mm'):
            with self.subTest(words=words):
                output = archive_calcs([reading('绝对',20,words),reading('增量',2,words)])
                self.assertEqual([r['refs'] for r in output],[['增量']])
                self.assertEqual(output[0]['result']['value'],.2)
        for row in [reading('',20,quote),reading('绝对',20,quote),reading('累计',2,quote,end=''),
                    reading('累计',2,quote,baseline='2024-03-02'),reading('增量',2,quote,end='2024-02-29')]:
            self.assertFalse(archive_calcs([row]))
        cumulative=reading('累计',2,quote,start='2024-03-11',baseline='2024-03-01')
        self.assertEqual(archive_calcs([cumulative])[0]['result']['value'],.2)

    def test_materials_require_a_single_matching_context(self):
        def material(name, section, v, weather='24h暴雨', **qualifiers):
            code,unit=('material.cohesion','kPa') if name=='c' else ('material.friction_angle','°')
            return dict(record_id=name+section, slope_id='s', subject_id='m', item_key='滑带土',
                        source=dict(source_hash='doc',snapshot_id='snap'), field_code=code,
                        normalized_value=dict(value=v,unit=unit),
                        fact_scope=dict(subject=dict(part_raw='滑带土'), calculation_unit=section,
                                        role='computed',stage='current',scope_kind='local',
                                        scenario=dict(raw=weather,code='storm',status='known'),**qualifiers))
        c1,p1=material('c','1-1',4), material('p','1-1',13.5)
        c2,p2=material('c','2-2',8), material('p','2-2',17)
        self.assertEqual([r['result']['value'] for r in archive_calcs([c1,p1,c2,p2])],
                         [dict(c_kpa=4,phi_deg=13.5),dict(c_kpa=8,phi_deg=17)])
        for p in (p2, material('p','1-1',17,'72h暴雨'), material('p','1-1',17,related_subjects=['a','b']),
                  material('p','1-1',17,method='A'),material('p','1-1',17,parameter_kind='残剪'),
                  dict(p1,issues=['changed']),dict(p1,admissible=False),dict(p1,assessment_eligible=False),
                  dict(p1,source=dict(source_hash='another')),dict(p1,subject_id='other'),dict(p1,subject_id=None)):
            with self.subTest(p=p):
                self.assertEqual(archive_calcs([c1,p]),[])
        self.assertFalse(archive_calcs([c1,c1,p1]))
        self.assertFalse(archive_calcs([dict(c1,subject_id=None),dict(p1,subject_id=None)]))
        c1['fact_scope']['parameter_kind']='c1'
        p1['fact_scope']['parameter_kind']='p1'
        self.assertFalse(archive_calcs([c1,p1]))
        c1['fact_scope']['topic']=p1['fact_scope']['topic']='T-1'
        result,=archive_calcs([c1,p1])
        self.assertIn('24h暴雨',result['title'])
        self.assertIn('1-1',result['title'])
        self.assertIn('T-1',result['title'])

    def test_landslide_annex_archive_end_to_end(self):
        values = dict(slope_height_m=7, slope_gradient=8, slope_structure='逆向坡', geologic_structure='块状结构',
                      fault_distance_m=340, fault_density=0, valley_density=0, toe_erosion='无坡脚河流侵蚀',
                      groundwater='岩土体干燥、地表无泉水出露', surface_deformation_grade='无变形', daily_rainfall_mm=12,
                      human_activity='微弱', facility_function='有防护工程且正常、合理运行')
        records = [dict(record_id=k, field_code=k, normalized_value=v,
                        fact_scope={'stage': 'current', 'role': 'observed' if isinstance(v, int) else 'judgement'})
                   for k, v in values.items()]
        records.append(dict(record_id='hazard', field_code='hazard_site.type', normalized_value=['滑坡'],
                            fact_scope={'stage': 'current', 'role': 'observed'}))
        annex = next(x for x in archive_calcs(records) if x['method'] == 'annex10')
        self.assertEqual(annex['result']['value'], 89.4)
        self.assertEqual(len(annex['refs']), 14)
        records[0]['fact_scope']['stage'] = 'historical'
        self.assertFalse(any(x['result']['value'] is not None for x in archive_calcs(records)))
