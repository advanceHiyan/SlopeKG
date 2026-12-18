"""导图路线、专家原表与专业计算。fields 仅供索引，不能作为资料准入条件。"""
import json
from pathlib import Path

from . import assessment_calculations as formulas
from . import professional_tables as tables


def _read(name):
    return json.loads(Path(__file__).with_name(name).read_text(encoding='utf8'))


_MOVING = '变形宏观判断 · 变形中的边坡'
_POTENTIAL = '变形宏观判断 · 可能变形的边坡'
_ANALYTIC = '解析计算'
_ROUTES = {
    'movement': (_MOVING, ['facility', 'creep', 'monitor', 'stability', 'numerical'], []),
    'facility': (_MOVING, ['movement', 'creep', 'monitor'], []),
    'creep': (_MOVING, ['movement', 'facility', 'monitor'], []),
    'stable': ('变形宏观判断 · 非常稳定', ['stability', 'monitor', 'external'], []),
    'slide': (_POTENTIAL, ['phase', 'stability_gb', 'gb_hazard'], ['stability_gb']),
    'phase': (_POTENTIAL, ['slide', 'monitor'], []),
    'collapse': (_POTENTIAL, ['stability', 'gb_hazard'], ['intersection']),
    'debris': (_POTENTIAL, ['gb_hazard'], ['debris']),
    'gb14': (_POTENTIAL, ['gb_hazard'], ['gb14']),
    'gb_hazard': (_POTENTIAL, ['slide', 'collapse', 'debris', 'gb14'], ['gb_hazard']),
    'monitor': ('监测', ['movement', 'creep', 'external'], ['monitor', 'warning']),
    'external': ('外力影响 · 动态风险', ['monitor', 'synthesis'], ['dynamic']),
    'stability': (_ANALYTIC, ['stability_gb', 'stability_3334', 'numerical'], ['check_3334', 'materials']),
    'numerical': (_ANALYTIC, ['stability', 'external'], []),
    'annex9': ('补充评价表', ['annex10', 'synthesis'], ['annex9']),
    'annex10': ('补充评价表', ['slide', 'annex9', 'synthesis'], ['annex10']),
    'synthesis': ('综合复核', ['movement', 'facility', 'creep', 'gb_hazard', 'stability', 'monitor', 'external'], []),
}

_GEOMETRY = ['slope_gradient', 'slope_height_m', 'material.', 'plane.', 'groundwater', 'stability.', 'conclusion']


def catalog():
    rules = _read('professional_criteria.json')
    for rule in rules:
        if rule['method'] == 'gb14':
            rule['criteria'] = tables.gb14_criteria()
        for item in rule['criteria']:
            if 'scores' in item:
                item['logic'] += '\n分值 · ' + ' / '.join(map(str, item['scores']))
    rules.extend(tables.catalog())
    for rule in rules:
        route, related, tools = _ROUTES[rule['method']]
        rule.update(route=route, related=related.copy(), tools=tools.copy())
    descriptions = _read('professional_formulas.json')
    for m in formulas.methods():
        if m['id'] not in descriptions:
            continue
        detail = descriptions[m['id']]
        pages = m.get('pdf_pages')
        source = m['source'] + ('（PDF 物理第' + '～'.join(map(str, pages)) + '页）' if pages else '')
        rules.append(dict(method=m['id'], title=m['title'], source=source,
                          route=_ANALYTIC, related=['stability'], tools=[m['id']],
                          logic=detail['logic'], fields=detail.get('fields', _GEOMETRY.copy()), output=detail['output'],
                          criteria=[dict(title='计算依据', logic=detail['formula'])],
                          input_schema=m['input_schema']))
    return rules


def trial(method, inputs):
    if method == 'debris':
        items = next(r['criteria'] for r in _read('professional_criteria.json') if r['method'] == method)
        choices = inputs.get('choices') if isinstance(inputs, dict) else None
        blockage = inputs.get('blockage') if isinstance(inputs, dict) else None
        qualitative = inputs.get('qualitative') if isinstance(inputs, dict) else None
        if choices is None and qualitative and blockage is None:
            return dict(status='missing_input', value=None, unit='分', missing=['表8各项'],
                        intermediates={'表7定性': qualitative}, message='已记录表7定性判断，未给表8定量调查项。')
        if blockage is not None:
            levels = {'严重': 'A', '中等': 'B', '轻微': 'C', '无': 'D'}
            if blockage not in levels:
                raise ValueError('表9可判严重、中等、轻微。另有明确无堵塞依据才填无。')
            if choices is None:
                choices = [''] * 14
            if isinstance(choices, list) and len(choices) in (14, 15):
                if len(choices) == 15 and choices[-1] not in ('', levels[blockage]):
                    return dict(status='unresolved_rule', value=None, unit='分',
                                intermediates={'表9': blockage, '表8第15项': choices[-1]},
                                message='表9堵塞程度与第15项所选档位不一致，请并列核查。')
                choices = [*choices[:14], levels[blockage]]
        if choices is None or choices == []:
            choices = [''] * 15
        if not isinstance(choices, list) or len(choices) != 15 or any(
                v not in ('', 'A', 'B', 'C', 'D') for v in choices):
            raise ValueError('按表8的15项依次选择 A 至 D，缺项留空。')
        scores = [item['scores']['ABCD'.index(v)] if v else None
                  for item, v in zip((i for i in items if 'scores' in i), choices, strict=True)]
        total = sum(scores) if None not in scores else None
        verdict = ('缺项，不合计' if total is None else '原表86分空档' if total == 86 else
                   '强发育' if total >= 116 else '中等发育' if total >= 87 else '弱发育')
        missing = [item['title'] for score, item in zip(scores, (i for i in items if 'scores' in i)) if score is None]
        detail = {'各项得分': scores, '已选档位': choices, '已知项小计': sum(v for v in scores if v is not None)}
        if blockage is not None:
            detail['堵塞程度'] = blockage
        if qualitative:
            detail['表7定性'] = qualitative
            detail['表8定量'] = verdict
        return dict(status='missing_input' if total is None else 'ok', value=total, unit='分',
                    missing=missing, intermediates=detail, message=verdict)
    if not isinstance(method, str) or method not in _read('professional_formulas.json'):
        raise ValueError('请选择规则库中的可试算方法。')
    return formulas.calculate(method, inputs)
