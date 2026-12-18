"""隔离的合成工程摘录。模型只取 cases()，下方计算基准供验收人员单独核对。"""
import unittest

from slopekg.assessment.analysis_math import compute


def cases():
    return {
        '青崖滑坡': (
            '5月暴雨后，青崖滑坡前缘陡峻临空，持续遭冲刷并向后扩展，有季节泉，坡体饱水。'
            '滑体平均坡度43°，新增多条纵裂缝，房屋错动、树木新倾斜。后缘擦痕新鲜，明显下错，'
            '陷落带及滑坡壁清楚，后缘裂缝与两侧剪裂贯通。滑带已形成、滑带土新鲜湿润，前缘剪出鼓胀、局部垮塌，'
            '多点监测证实滑体整体下移。暴雨实算Fs=0.96，防治安全等级Ⅱ，设计Ks=1.12。'
            '诱因为自然降雨，受威胁130人，潜在损失700万元。雨前最近有效现状风险为中。'
            '本次滑塌已侵入行车道并危及通行。邻坡正常工况Fs=1.31，仅供索引。'),
        '石岭沟': (
            '石岭沟沟口公路位于冲淤范围内，主支沟陡、物源丰富，区域降雨强度大。重力侵蚀严重，多层大型崩滑体发育，'
            '泥砂沿程补给长度占72%。堆积体挤压主河，河道弯曲且主流偏移。实测河沟纵坡15°，记录人明确按角度栏判读。'
            '处强抬升区、7级地震区及断层破碎带，植被覆盖率22%，近期一次沟床变幅1.5 m。'
            '两岸软岩，沿沟松散物储量12万m³/km²，沟岸坡度38°。产沙沟槽呈V形，松散物平均厚度12 m。'
            '流域面积3 km²，相对高差620 m。沟道弯曲宽窄不均、卡口陡坎多，支沟交角大，物源集中，'
            '泥流黏稠，阵流间隔长，多次形成堰塞。邻近石岭西沟未见堵塞。'),
        '柳湾边坡': (
            '柳湾坡主控水平位移测点甲，同一方向和基准，核定累计位移预警值20 mm、24小时平均速率预警值5 mm/d。'
            '采用试点指南双控，项目已确认相应行业标准适用，预警色与其阈值一致。'
            '6月1、2、3日每天8时累计读数依次为9.5、12.75、17 mm。请核6月3日8时。'
            '另一测点乙仅报累计20 mm，采用独立基准，核定累计预警值20 mm，速率资料和速率预警值均缺。'),
        '松坪边坡': (
            '本期调查确认松坪边坡处于变形阶段。坡肩局部有少量浅表不贯通细裂缝，位移轻微。后缘、前缘、侧缘和坡脚'
            '均未见明显错动、挤压鼓胀、剪出或联动。支挡、锚固、坡面防护和截排水均正常，轻微剥落不影响结构和排水。'
            '同点同方向同基准每隔30天累计位移0、0.5、0.9、1.2 mm，现场与趋势分析一致，确认缓慢蠕变，'
            '无突变、持续加速或范围扩大。已逐项排除坡体与设施中高风险情形，适用定量指标按规定时段复核均未触发，'
            '无疑似中高风险迹象。结合位移方向、扩展范围和诱因，预计对通行、路基路面、人员和周边建筑影响均小。'),
        '泉台古滑坡': (
            '泉台古滑坡本期同一调查单元附表十实测。坡高7 m，坡度8°，逆向坡，块状结构，距断层340 m，'
            '断裂密度和地表沟谷密度均为0条/单元。无坡脚河流侵蚀，岩土体干燥、地表无泉水出露。'
            '无变形，日降雨12 mm，坡内及附近无工程活动，防护工程正常合理运行。'
            '相邻东单元只测得坡度40°，其余项目未调查。'),
        '北岭计算断面': (
            '下列为独立算例，正常工况。断面甲为路堤地基给定圆弧，断面外宽1 m，两个相同条块，'
            '每条宽2 m，W=100 kN，竖向外力0，底角30°，c=0 kPa、φ=30°。'
            '断面乙为斜坡地基沿软弱层滑动，断面外宽1 m，两条各W+Q=100 kN，底角30°，滑面长2 m，'
            'c=5 kPa、φ=0°。初始推力0，取Fs=1正算，再反求末条推力为零的Fs。'
            '断面丙为Ⅱ级防治滑坡，设计Ks=1.20，初始推力0，两个块体每米宽各重100 kN/m，'
            '底角30°，滑面长2 m，c=5 kPa、φ=0°。'
            '另有两组降雨工况资料供来件解析法核算，圆弧有两个相同条块，平面有一个滑体。'
            '每块均为G=100、Gb=0、Pw=10，单位kN/m，水位面与底面同向均倾30°，滑面长2 m，c=20 kPa、φ=0°。'),
    }


# 仅验收侧使用。定性要求单列，防止把数值计算通过算成对自然语言的验收。
REVIEW = {
    '青崖滑坡': '国标表4强发育、表5滑动。暴雨未达要求，邻坡正常工况不适用。条文§5.1.4第1项直接判高。',
    '石岭沟': '国标表7定性强、表9严重，表8纵坡按记录中的角度栏，不能用西沟“无”填本沟。',
    '柳湾边坡': '甲在两项85%边界，适用§2.1.1。乙只有单项100%，可断言下限，不能判红。',
    '松坪边坡': '1127 §4及表4.4.1四组条件齐备，可判低风险蠕变。蓝色并非该条文的必需前提。',
    '泉台古滑坡': '附十本单元低危险性。东单元40°双档，不得合并补齐或据此判整坡风险。',
    '北岭计算断面': 'D30总力与3334单位宽度力分开。来件实算Ks与设计Ks含义不同。',
}


class AnalysisScenarios(unittest.TestCase):
    def test_slide(self):
        self.assertEqual(cases().keys(), REVIEW.keys())
        self.assertEqual(compute('stability_gb', dict(fs=.96))['value'], '不稳定')
        r = compute('check_3334', dict(fs=.96, ks=1.12, grade='Ⅱ级', scenario='rain'))
        self.assertAlmostEqual(r['intermediates']['实算减要求'], -.16)
        hazard = compute('gb_hazard', dict(development='强', exposed=130, potential_loss_wan=700, trigger='自然'))
        self.assertEqual(hazard['value'], '大')
        self.assertEqual(compute('dynamic', dict(base='中', direct=[1]))['value'], '高')

    def test_debris(self):
        r = compute('debris', dict(choices=list('AAAAABBAAAAAAA'), blockage='严重', qualitative='强发育'))
        # 表8按原顺序逐项人工查表。覆盖率22%及一次变幅1.5 m均为第二档。
        self.assertEqual(r['intermediates']['各项得分'], [21, 16, 14, 12, 9, 7, 6, 6, 6, 6, 5, 5, 5, 4, 4])
        self.assertEqual((r['value'], r['message']), (126, '强发育'))

    def test_warning(self):
        samples = [dict(time=f'2026-06-{i:02}T08:00', value=v) for i, v in enumerate([9.5, 12.75, 17], 1)]
        r = compute('monitor', dict(samples=samples, unit='mm'))
        rate = r['intermediates']['末段']['rate']
        self.assertEqual(rate, 4.25)
        a = compute('warning', dict(amount=17, rate=rate, amount_limit=20, rate_limit=5, standard_applicable=True))
        self.assertEqual((a['value'], a['intermediates']['条文2.1.1']), ('橙', '高风险'))
        b = compute('warning', dict(amount=20, amount_limit=20))
        self.assertEqual((b['status'], b['value']), ('missing_input', '橙'))

    def test_creep(self):
        # 任选间隔相同的日期。评价条件中的调查和后果仍须独立判断。
        samples = [dict(time=day, value=v) for day, v in zip(
            ('2026-01-01', '2026-01-31', '2026-03-02', '2026-04-01'), (0, .5, .9, 1.2))]
        r = compute('monitor', dict(samples=samples, unit='mm'))
        self.assertAlmostEqual(r['value'], 1.2 / 90)
        self.assertIn('递减', r['intermediates']['速率趋势'])

    def test_annex(self):
        data = dict(slope_height_m=7, slope_gradient=8, slope_structure='逆向坡', geologic_structure='块状结构',
                    fault_distance_m=340, fault_density=0, valley_density=0, toe_erosion='无坡脚河流侵蚀',
                    groundwater='岩土体干燥、地表无泉水出露', surface_deformation_grade='无变形', daily_rainfall_mm=12,
                    human_activity='微弱', facility_function='有防护工程且正常、合理运行')
        r = compute('annex10', {'values': data})
        # 权重总和1，除坡脚侵蚀75分（权重0.04）外均为90分。
        self.assertAlmostEqual(r['value'], 90 * .96 + 75 * .04)
        east = compute('annex10', {'values': {'slope_gradient': 40}})
        self.assertIsNone(east['value'])
        self.assertEqual([o['score'] for o in east['intermediates']['分项'][0]['options']], [25, 55])

    def test_calculations(self):
        a = dict(w_kn=100, q_kn=0, b_m=2, alpha_deg=30, c_kpa=0, phi_deg=30)
        # 无黏聚力的同倾角条块，手算 tanφ/tanα = 1。
        r = compute('bishop_d30', dict(scenario='normal', width_m=1, slices=[a, a]))
        self.assertAlmostEqual(r['value'], 1)
        b = dict(alpha_deg=30, c_kpa=5, phi_deg=0, l_m=2)
        d30 = dict(scenario='normal', width_m=1, e0_kn=0, slices=[dict(b, wq_kn=100)] * 2)
        # 末条 E=2(50−10/Fs) kN。3334 单位宽度设计推力 2(1.2×50−10) kN/m。
        self.assertAlmostEqual(compute('imbalance_d30', dict(d30, fs=1))['value'], 80)
        self.assertAlmostEqual(compute('imbalance_d30', dict(d30, bracket=[.1, 1]))['value'], .2)
        road = dict(scenario='normal', grade='Ⅱ级', ks=1.2, t0_kn_m=0, slices=[dict(b, w_kn_m=100)] * 2)
        self.assertAlmostEqual(compute('thrust_3334', road)['value'], 100)
        wet = dict(g_kn_m=100, gb_kn_m=0, pw_kn_m=10, water_surface_angle_deg=30,
                   base_angle_deg=30, l_m=2, c_kpa=20, phi_deg=0)
        # 角差为零，R=20×2，T=100×sin30°+10。
        for method, inputs in [('circular_project_20261127', dict(slices=[wet, wet])), ('planar_project_20261127', wet)]:
            self.assertAlmostEqual(compute(method, dict(inputs, scenario='rain'))['value'], 40 / 60)
