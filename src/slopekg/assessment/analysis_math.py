"""可由规则页、研判助手和档案共用的专业计算。按原表返回分项、分歧及结果。"""
import json
import math
import re
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal

from ..library import slope_attributes as attrs
from ..models.prompts import Analysis
from . import assessment_calculations as calc
from . import professional_rules as rules
from . import professional_tables as tables


def tools():
    formulas = Analysis.FORMULA_EXAMPLES
    descriptions = {m['id']: m['title'] + Analysis.FORMULA_GUIDE + formulas[m['id']]
                    for m in calc.methods() if m['id'] in formulas}
    for method in calc.MECHANICS:
        descriptions[method] += Analysis.MECHANICS
    for method in ('imbalance_d30', 'thrust_3334'):
        descriptions[method] += Analysis.SLICE_SELECTION
    descriptions['imbalance_d30'] += Analysis.IMBALANCE
    descriptions['thrust_3334'] += Analysis.THRUST
    descriptions.update(Analysis.OTHER_CALCULATIONS)
    for method, (title, items) in tables._TABLES.items():
        descriptions[method] = title + Analysis.TABLE_GUIDE + '、'.join(i.code for i in items)
    return descriptions


def _result(value, message, detail, status='ok', unit=None, missing=()):
    return dict(status=status, value=value, unit=unit, message=message, intermediates=detail, missing=list(missing))


def _number(x, nonnegative=True):
    try:
        n = Decimal(str(x))
    except ArithmeticError:
        raise ValueError(f'需要数值，收到 {x!r}') from None
    if not math.isfinite(float(n)) or (nonnegative and n < 0):
        raise ValueError(f'数值越界 {x}')
    return n


def _interval(raw, unit):
    v = raw if isinstance(raw, dict) else {'value': raw}
    actual = v.get('unit') or unit
    data = v.get('range', v.get('value'))
    if 'ratio' in v:
        if unit != '°' or actual not in ('V:H', '竖:横', '高:宽'):
            raise ValueError(Analysis.SLOPE_RATIO)
        a, b = map(_number, v['ratio'])
        data, actual = math.degrees(math.atan2(float(a), float(b))), '°'
    if isinstance(data, str) and re.fullmatch(r'\d+(?:\.\d+)?[～~–-]\d+(?:\.\d+)?', data):
        data = re.split('[～~–-]', data)
    low, high = (map(_number, data) if isinstance(data, list) else [_number(data)] * 2)
    if low > high:
        raise ValueError('区间下限大于上限')
    if unit == '°' and actual == '%':
        low, high = (Decimal(str(math.degrees(math.atan(float(n / 100))))) for n in (low, high))
    else:
        actual = {'度': '°', 'deg': '°', '米': 'm', 'mm/日': 'mm/d', 'mm/day': 'mm/d'}.get(actual, actual)
        if actual != unit:
            factor = {('cm', 'm'): '0.01', ('mm', 'm'): '0.001', ('km', 'm'): '1000'}.get((actual, unit))
            if not factor:
                raise ValueError(f'需要 {unit}，原值单位为 {actual}')
            low, high = low * Decimal(factor), high * Decimal(factor)
    if unit == '°' and high > 90:
        raise ValueError('坡度超出0～90°')
    op = v.get('op', '=')
    if op in ('>', '≥', '>='):
        high = Decimal(90) if unit == '°' else Decimal('Infinity')
    elif op in ('<', '≤', '<='):
        low = Decimal(0)
    elif op not in ('=', None, ''):
        raise ValueError(Analysis.COMPARATOR.format(op=op))
    return low, high, op


def _band_indexes(item, value):
    label = value.get('band', value.get('value')) if isinstance(value, dict) else value
    if isinstance(label, str) and (not item.unit or isinstance(value, dict) and 'band' in value):
        label = label.strip()
        if item.code == 'slope_structure':
            # Exact archive enum identifiers for the corresponding two options in the professional table.
            label = {'逆向坡': '反向坡', '顺向坡': '顺倾坡'}.get(label, label)
        for i, band in enumerate(item.bands):
            if band == label:
                return [i], ''
    if not item.unit:
        return [], '须与原表定性档位对应'
    low, high, op = _interval(value, item.unit)
    ids = []
    for i, band in enumerate(item.bands):
        if band.startswith('<'):
            hit = low < Decimal(band[1:])
        elif band.startswith('>'):
            hit = high > Decimal(band[1:])
        else:
            a, b = map(Decimal, band.split('～'))
            hit = (low < b if op == '>' else low <= b) and (high > a if op == '<' else high >= a)
        if hit:
            ids.append(i)
    gap = item.code == 'slope_height_m' and len(item.bands) == 5 and (
        any(low < b and high > a for a, b in ((5, 6), (20, 21), (50, 51)))
        or (high > 80 and (low < 81 or (low == 81 and op != '>'))))
    return ids, '原表分档有空档' if gap or not ids else '跨档或重叠边界' if len(ids) > 1 else ''


def _levels(score):
    return [level for lo, hi, level in ((0, 30, '高'), (30, 70, '中等'), (70, 100, '低')) if lo <= score <= hi]


def _annex(method, inputs):
    _, items = tables._TABLES[method]
    values = inputs.get('values', inputs)
    if not isinstance(values, dict):
        raise ValueError(Analysis.TABLE_VALUES)
    contributions, shared, missing, ambiguous = [], {}, [], []
    subtotal = Decimal(0)
    for item in items:
        raw = values.get(item.code, values.get(item.title))
        if raw in (None, '', []):
            missing.append(item.title)
            continue
        try:
            ids, issue = _band_indexes(item, raw)
        except (TypeError, ValueError) as exc:
            ids, issue = [], str(exc)
        options = [dict(band=item.bands[i], score=item.scores[i]) for i in ids]
        if item.weight:
            for option in options:
                option['weighted'] = float(Decimal(item.weight) * option['score'])
        if issue:
            ambiguous.append(item.title)
        elif item.weight:
            subtotal += Decimal(item.weight) * options[0]['score']
        else:
            shared[item.title] = Decimal(options[0]['score'])
        contributions.append(dict(code=item.code, title=item.title, input=raw, options=options,
                                  weight=float(item.weight) if item.weight else None, issue=issue))
    detail = {'分项': contributions, '确定项小计': float(subtotal), '未定项': ambiguous}
    if len(shared) == 2:
        shared['两项均分'] = sum(shared.values()) / 2
        detail['共用权重试算'] = {}
        for key, score in shared.items():
            part = score * Decimal('0.02')
            scenario = {'加权贡献': float(part)}
            if not missing and not ambiguous:
                scenario.update(假设总分=float(subtotal + part), 假设档位=_levels(subtotal + part))
            detail['共用权重试算'][key] = scenario
    if missing or ambiguous:
        note = (f'已确定贡献小计 {subtotal.normalize():f} 分' if subtotal else
                '目前只有共用权重项得分' if shared else '已给资料未能唯一对应档位')
        if ambiguous:
            note += '，未定项 ' + '、'.join(ambiguous)
        if missing:
            note += f'，还缺 {len(missing)} 项'
        return _result(None, note, detail, 'missing_input' if missing else 'unresolved_rule', '分', missing)
    if method == 'annex9':
        return _result(None, '原表权重合计0.985，共用权重合成未定。列出单取各项及等分的影响。',
                       detail, 'unresolved_rule', '分')
    levels = _levels(subtotal)
    detail['表内危险性'] = levels
    return _result(float(subtotal), '表内危险性' + '或'.join(levels), detail,
                   'ok' if len(levels) == 1 else 'unresolved_rule', '分')


def compute(method, inputs):
    """统一返回可直接用于 JSON 的计算回执，来源和证据由调用方保留。"""
    try:
        if not isinstance(inputs, dict) or not isinstance(method, str):
            raise ValueError(Analysis.CALCULATION_ARGS)
        json.dumps(inputs, allow_nan=False)
        if method in tables._TABLES:
            result = _annex(method, inputs)
        elif method in _TOOLS:
            result = _TOOLS[method](inputs)
        else:
            result = rules.trial(method, inputs)
        json.dumps(result, allow_nan=False)
        return result
    except KeyError as exc:
        return _result(None, f'缺少 {exc.args[0]}', {}, 'missing_input', missing=exc.args)
    except (ValueError, TypeError, ArithmeticError) as exc:
        return _result(None, str(exc), {}, 'invalid_input')


def _segments(data, unit):
    """按相邻两次测量的有符号速率合并。只描述已测节点，首尾相等不代表全段不变。"""
    def seconds(i, j):
        return Decimal(str((data[j][0] - data[i][0]).total_seconds()))

    start = 0
    for i in range(1, len(data)):
        a, v = data[start]
        b, w = data[i]
        duration = seconds(start, i)
        if i + 1 < len(data) and (w - v) * seconds(i, i+1) == (data[i+1][1] - w) * duration:
            continue
        yield dict(start=a.isoformat(), end=b.isoformat(), start_value=float(v), end_value=float(w),
                   days=float(duration / 86400), change=float(w - v), unit=unit, intervals=i - start,
                   rate=float((w - v) * 86400 / duration), rate_unit=unit + '/d')
        start = i


def _monitor(x):
    unit = x['unit']
    if not isinstance(unit, str) or not unit:
        raise ValueError(Analysis.MEASUREMENT_UNIT)
    samples = x.get('samples')
    if samples is None:
        samples = [dict(time=x['start'], value=0), dict(time=x['end'], value=x['change'])]
    if not isinstance(samples, list) or any(not isinstance(s, dict) for s in samples):
        raise ValueError(Analysis.MEASUREMENT_SERIES)
    if len(samples) < 2:
        return _result(None, '计算变化量和平均速率至少需要两期。', {}, 'missing_input', missing=['samples'])
    for key in ('point', 'metric', 'direction', 'baseline', 'scenario', 'unit'):
        if len({s.get(key, x.get(key)) for s in samples} | ({x[key]} if key in x else set())) > 1:
            raise ValueError(Analysis.MEASUREMENT_GROUP.format(key=key))
    data = sorted((datetime.fromisoformat(s['time']), _number(s['value'], False)) for s in samples)
    parts, speeds = [], []
    for (a, v), (b, w) in zip(data, data[1:]):
        if a == b:
            raise ValueError('同一时刻有重复读数')
        days = Decimal(str((b - a).total_seconds())) / 86400
        rate = (w - v) / days
        speeds.append(abs(rate))
        parts.append(dict(start=a.isoformat(), end=b.isoformat(), days=float(days),
                          change=float(w - v), rate=float(rate)))
    days = Decimal(str((data[-1][0] - data[0][0]).total_seconds())) / 86400
    delta = data[-1][1] - data[0][1]
    signs = {1 if a < b else -1 if a > b else 0 for a, b in zip(speeds, speeds[1:])}
    trend = '仅一个区间，不能识别速率趋势' if not signs else (
        '相邻区间速率绝对值递增' if signs == {1} else '相邻区间速率绝对值递减' if signs == {-1}
        else '相邻区间速率绝对值相等' if signs == {0} else '相邻区间速率绝对值有变化')
    mean = float(delta / days)
    segments = list(_segments(data, unit))
    peak = max(segments, key=lambda p: (abs(p['rate']), p['days']))
    tail = segments[-1] if segments[-1]['rate'] == 0 else None
    detail = {'期次': len(data), '时长天': float(days), '区间变化量': float(delta), '速率趋势': trend,
              '有反向变化': any(p['change'] < 0 for p in parts) and any(p['change'] > 0 for p in parts),
              '速率绝对值最大连续段': peak, '末尾连续不变段': tail,
              '首段': parts[0], '末段': parts[-1], '速率绝对值最大区间': max(parts, key=lambda p: abs(p['rate']))}
    if len(segments) <= 30:
        detail['同速合并段'] = segments
    if len(parts) <= 30:
        detail['分段'] = parts
    note = f'{float(days):g} 天内变化 {float(delta):g} {unit}，平均 {mean:.6g} {unit}/d。{trend}。'
    if len(parts) > 1:
        def date(segment, key):
            return segment[key].removesuffix('T00:00:00')

        if peak['rate']:
            note += (f"速率绝对值最大连续段 {date(peak,'start')} 至 {date(peak,'end')}，"
                     f"{peak['start_value']:g} → {peak['end_value']:g} {unit}，"
                     f"变化 {peak['change']:+g} {unit}，{peak['rate']:.6g} {unit}/d。")
        if tail:
            note += (f"末尾 {date(tail,'start')} 至 {date(tail,'end')} 的观测值均为 "
                     f"{tail['end_value']:g} {unit}，跨 {tail['days']:g} 天。")
    return _result(mean, note, detail, unit=unit + '/d')


def _warning(x):
    ratios, missing = {}, []
    for key in ('amount', 'rate'):
        limit = key + '_limit'
        if x.get(key) is None or x.get(limit) is None:
            missing.extend(k for k in (key, limit) if x.get(k) is None)
            continue
        if x.get(key + '_unit') and x.get(limit + '_unit', x[key + '_unit']) != x[key + '_unit']:
            raise ValueError(f'{key} 与核定预警值单位不同')
        denom = _number(x[limit])
        if not denom:
            raise ValueError(f'{limit} 需大于0')
        ratios[key] = abs(_number(x[key], False)) * 100 / denom
    levels = [('红', 100, None), ('橙', 85, 100), ('黄', 70, 85), ('蓝', 60, 75)]
    hits = [color for color, both, either in levels if
            (len(ratios) == 2 and min(ratios.values()) >= both) or
            (either and any(n >= either for n in ratios.values()))]
    existing = x.get('existing')
    if existing is not None:
        existing = str(existing).removesuffix('预警').removesuffix('色')
        if existing not in ('红', '橙', '黄', '蓝'):
            raise ValueError(Analysis.WARNING_LEVELS)
    computed = hits[0] if hits else None
    detail = {'占预警值百分比': {k: float(v) for k, v in ratios.items()}, '全部命中': hits,
              '复算最高色': computed, '既有预警': existing}
    if not missing and existing:
        detail['复算与原预警一致'] = computed == existing
    result = computed or existing
    message = ('既有' + existing + '色预警。' if existing else '')
    if computed:
        message += ('已知量至少达到' if missing else '双控复算达到') + computed + '色预警。'
    elif not missing:
        message += '双控未达到蓝色预警。'
    elif ratios or not existing:
        message += '两项比值不全，尚不能确定预警色。'
    colors = {computed, existing}
    if colors.intersection({'红', '橙', '黄'}):
        if x.get('standard_applicable') is True:
            detail['条文2.1.1'] = '高风险'
            message += '按已确认适用的国行团标，触发条文高风险判据。'
        else:
            message += '需核定是否属于§2.1.1适用的国、行、团标。'
    if '蓝' in colors and x.get('persistent') is True:
        message += '蓝色加持续变形符合导图蠕变线索，另核§4各项。'
    partial = bool(missing and (not existing or ratios))
    return _result(result or ('未达蓝色' if not missing else None), message, detail,
                   'missing_input' if partial else 'ok', missing=missing if partial else [])


def _period(t, measurement):
    """An interval field may contain two literal dates. Never scan the quotation for dates."""
    start, end = t.get('start'), t.get('end')
    if not start and not end:
        day = r'(\d{4})年(\d{1,2})月(\d{1,2})日|(\d{4})-(\d{1,2})-(\d{1,2})'
        interval = re.fullmatch(rf'\s*(?:{day})\s*(?:至|～|~|—|–|/)\s*(?:{day})\s*', t.get('raw') or '')
        if not interval:
            return None
        y, m, d, y2, m2, d2 = (int(n) for n in interval.groups() if n)
        try:
            start, end = date(y, m, d).isoformat(), date(y2, m2, d2).isoformat()
        except ValueError:
            return None
    baseline = measurement.get('start')
    if baseline and start == end:
        start = baseline
    if not start or not end or (baseline and baseline != start):
        return None
    try:
        first, last = date.fromisoformat(start), date.fromisoformat(end)
    except (ValueError, TypeError):
        return None
    return (first.isoformat(), last.isoformat()) if first < last else None


def _materials(x):
    c, phi = _number(x['c_kpa']), _number(x['phi_deg'])
    if phi >= 90:
        raise ValueError('摩擦角应小于90°')
    return _result({'c_kpa': float(c), 'phi_deg': float(phi)},
                   f'抗剪参数 c={c} kPa，φ={phi}°。按实际滑面与工况选择参数。', {'tanφ': math.tan(math.radians(float(phi)))})


def archive_calcs(rows):
    """按调查对象和来源归组。多个候选值各自试算，避免覆盖或跨对象拼总分。"""
    output = []
    groups = defaultdict(lambda: defaultdict(list))
    materials = {'material.cohesion': 'c_kpa', 'material.friction_angle': 'phi_deg'}
    annex = {i.code for _, items in tables._TABLES.values() for i in items}

    def add(method, title, inputs, sources):
        result = compute(method, inputs)
        output.append(dict(method=method, title=title, inputs=inputs, refs=[r['record_id'] for r in sources],
                           result=result))

    for row in rows:
        field = row['field_code']
        if row.get('issues') or row.get('assessment_eligible') is False or row.get('admissible') is False:
            continue
        scope, src = row.get('fact_scope') or {}, row.get('source') or {}
        subject, time = scope.get('subject') or {}, scope.get('observation_time') or {}
        value = row.get('normalized_value')
        if value in (None, '', []):
            continue
        part = subject.get('part_raw') or row.get('item_key') or '整坡'
        if field == 'monitoring.measurement' and isinstance(value, dict):
            measurement = scope.get('measurement') or {}
            if measurement.get('type') not in ('累计', '增量') or set(value) != {'value', 'unit'}:
                continue
            period = _period(time, measurement)
            if period and value['unit']:
                add('monitor', f'{part} · 区间平均速率', dict(start=period[0], end=period[1],
                    change=value['value'], unit=value['unit']), [row])
        elif field in annex or field in materials or field == 'hazard_site.type':
            role = scope.get('role')
            scenario = scope.get('scenario') or {}
            source = src.get('source_hash') or src.get('document')
            axis = None
            if field in materials:
                if (not row.get('subject_id') or not source or not row.get('slope_id')
                        or role not in ('observed', 'computed') or scenario.get('status') != 'known'
                        or not scenario.get('raw')):
                    continue
                # A named sample/parameter set explicitly joins c and φ with distinct definitions.
                # Without it, never strip symbols or other words to make definitions look equal.
                axis = (scope.get('method'), scope.get('mode'), scope.get('topic'),
                        None if scope.get('topic') else scope.get('parameter_kind'),
                        scope.get('measure_kind'))
            elif role in ('observed', 'judgement'):
                role = 'investigation'
            condition = (scenario.get('status'), scenario.get('code'), scenario.get('key') or scenario.get('raw'))
            key = (row.get('slope_id'), row.get('subject_id'), subject.get('canonical_object_id'),
                   source, src.get('snapshot_id'), scope.get('stage'), role, scope.get('scope_kind'),
                   condition, json.dumps(time, sort_keys=True), attrs._unit_group(row), axis,
                   row.get('item_key'), part)
            groups[key][field].append(row)

    for key, group in groups.items():
        part = key[-1]
        if all(len(group.get(k, [])) == 1 for k in materials):
            params, refs = {}, []
            for field, name in materials.items():
                row = group[field][0]
                v = row['normalized_value']
                if not isinstance(v, dict) or 'value' not in v or v.get('op') not in (None, '='):
                    break
                if name == 'c_kpa' and v.get('unit') == 'MPa':
                    params[name] = float(_number(v['value'])) * 1000
                elif v.get('unit') == ('kPa' if name == 'c_kpa' else '°'):
                    params[name] = v['value']
                else:
                    break
                refs.append(row)
            if len(params) == 2:
                scope = refs[0]['fact_scope']
                labels = (part, key[-2], scope.get('calculation_unit'), scope['scenario']['raw'],
                          scope.get('topic') or scope.get('parameter_kind'), '抗剪参数')
                add('materials', ' · '.join(dict.fromkeys(filter(None, labels))), params, refs)
        slides = [r for r in group.get('hazard_site.type', []) if
                  r['normalized_value'] == '滑坡' or
                  isinstance(r['normalized_value'], list) and '滑坡' in r['normalized_value']]
        for method, (title, items) in tables._TABLES.items():
            if method == 'annex10' and not slides:
                continue
            pairs = [group[item.code] for item in items if item.code in group]
            sets = [[g[0] for g in pairs if len(g) == 1]]
            sets.extend([r] for g in pairs if len(g) > 1 for r in g)
            for targets in sets:
                if not targets:
                    continue
                values = {r['field_code']: r['normalized_value'] for r in targets}
                sources = targets + (slides if method == 'annex10' else [])
                add(method, f'{part} · {title}', {'values': values}, sources)
    return output


def _check_3334(x):
    scenario = x['scenario']
    if scenario in ('earthquake', '地震'):
        return _result(None, '地震属非正常工况Ⅱ，另按 JTG B02 核定。', {}, 'not_applicable')
    if scenario != 'normal' and scenario not in calc.RAIN_SCENARIOS:
        return _result(None, '须区分正常、暴雨或连续降雨及地震。天然或饱和标签不足以确认。', {}, 'not_applicable')
    normal = scenario == 'normal'
    ranges = calc._NORMAL_KS if normal else calc._RAIN_KS
    grade = x['grade']
    if grade not in ranges:
        raise ValueError(Analysis.SAFETY_GRADE)
    lo, hi = map(_number, ranges[grade])
    fs = _number(x['fs'])
    detail = {'要求区间': [float(lo), float(hi)], '工况': '正常' if normal else '非正常Ⅰ'}
    if x.get('ks') is None and lo != hi:
        if lo <= fs < hi:
            return _result(None, '实算值位于要求区间内，比较结论取决于设计取值。', detail,
                           'missing_input', missing=['ks'])
        verdict = '达到整个要求区间' if fs >= hi else '低于区间下限'
    else:
        ks = _number(x.get('ks') if x.get('ks') is not None else lo)
        detail['实算减要求'] = float(fs - ks)
        if not lo <= ks <= hi:
            return _result(None, '给定 Ks 超出该等级的表列范围。', detail, 'unresolved_rule')
        verdict = '达到要求' if fs >= ks else '未达要求'
    return _result(verdict, detail['工况'] + '，' + verdict, detail)


def _dynamic(x):
    direct = x.get('direct', [])
    levels = ('低', '中', '高')
    if not isinstance(direct, list) or any(type(n) is not int or n not in (1, 2, 3) for n in direct):
        raise ValueError(Analysis.VERIFIED_CLAUSES)
    factors = x.get('factors', {})
    if not isinstance(factors, dict):
        raise ValueError(Analysis.FACTORS)
    highest = {}
    for name, values in factors.items():
        if isinstance(values, str):
            values = [values]
        if not isinstance(values, list) or any(v not in levels for v in values):
            raise ValueError(Analysis.FACTOR_LEVELS)
        if values:
            highest[name] = max(values, key=levels.index)
    # Keep comments or uncertain descriptions as evidence. They are not grades.
    raw_base, raw_judgement = x.get('base'), x.get('judgement')
    base = raw_base if raw_base in levels and x.get('base_valid') is not False else None
    judgement = raw_judgement if raw_judgement in levels else None
    detail = {'基础风险': base, '直接判高项': direct, '单因素各自最高档': highest,
              '组合与滞后响应': x.get('combined'), '综合判断': judgement}
    if raw_base and not base:
        detail['基础等级说明'] = raw_base
    if raw_judgement and not judgement:
        detail['分析意见'] = raw_judgement
    review = []
    if not base:
        review.append('补充现状安全风险评价')
    if x.get('persistent_damage'):
        review.append('持续性损伤，更新基础风险等级')
    if x.get('changed'):
        review.append('条件变化，按§6.1.2复评')
    if len(highest) > 1 and not x.get('combined'):
        review.append('核查共同作用和滞后响应')
    result = '高' if direct else judgement
    previous = x.get('previous', base)
    if previous in levels and result and levels.index(result) < levels.index(previous):
        checks = x.get('downgrade', {})
        if not isinstance(checks, dict):
            raise ValueError(Analysis.DOWNGRADE_CHECKS)
        for key, title in [('controlled', '外力减弱或受控'), ('trend', '变形无持续不利发展'), ('facilities', '防护和截排水符合拟调等级')]:
            if checks.get(key) is not True:
                review.append('降级前核实' + title)
                result = None
    detail['复评事项'] = review
    if result and not direct and not base:
        return _result(None, f'综合意见为{result}风险，缺有效基础等级。' + '，'.join(review),
                       detail, 'missing_input', missing=['base'])
    if result:
        actions = {'高': '及时报告，按预案警示、交通管控及必要应急处置，组织复核。',
                   '中': '加密巡查或监测，核查主控因素及趋势，处置排水、冲刷或工程扰动。',
                   '低': '常规巡查，保留基准资料。条件变化或新病害时复评。'}
        message = ('§5.1.4直接判定' if direct else '采用给定综合判断') + result + '风险。' + actions[result]
        return _result(result, message, detail)
    return _result(None, '；'.join(review) or '已按单因素分别取最高档，需结合基础风险、响应和可能后果综合判断。',
                   detail, 'missing_input', missing=['downgrade' if judgement else 'judgement'])


def summarize_series(rows):
    """同一设备原表逐列统计。分量、字段口径和未确认单位保持原样。"""
    if not rows:
        return _result(None, '监测序列为空', {}, 'missing_input', missing=['观测数据'])
    if len({s.get('series_id') for s in rows}) != 1:
        return _result(None, '请按监测序列分别计算。', {}, 'invalid_input')
    ordered = sorted(rows, key=lambda r: r['time'])
    channels, flags = defaultdict(list), defaultdict(int)
    for row in ordered:
        for flag in row.get('quality_flags', []):
            flags[flag] += 1
        for field, values in (row.get('fields') or {'数值': row.get('components', [])}).items():
            for i, v in enumerate(values):
                key = (field, i if len(values) > 1 else None)
                if isinstance(v, (int, float)) and math.isfinite(v):
                    channels[key].append(dict(time=row['time'], value=v))
    results = {}
    for (field, component), samples in channels.items():
        key = field if component is None else f'{field} 第{component+1}分量'
        highest = max(samples, key=lambda r: r['value'])
        lowest = min(samples, key=lambda r: r['value'])
        result = results[key] = {'有效期次': len(samples), '最小': lowest, '最大': highest,
                                 '首值': samples[0]['value'], '末值': samples[-1]['value']}
        if field == '单日雨量值':
            result['已记录日雨量合计'] = float(sum(Decimal(str(s['value'])) for s in samples))
            continue
        receipt = compute('monitor', dict(samples=samples, unit='原表单位'))
        if receipt['status'] == 'ok':
            d = receipt['intermediates']
            result.update({'变化量': d['区间变化量'], '全期日均变化': receipt['value'], '速率趋势': d['速率趋势'],
                           '速率绝对值最大连续段': d['速率绝对值最大连续段'], '末尾连续不变段': d['末尾连续不变段'],
                           '末段': d['末段'], '速率绝对值最大区间': d['速率绝对值最大区间']})
        else:
            result['速度未算'] = receipt['message']
    name = ordered[0].get('device_name', '')
    note = f'{name} {len(rows)} 期共 {len(channels)} 个分量，按原表量纲分别统计。'
    return _result(len(rows), note, {'开始': ordered[0]['time'], '结束': ordered[-1]['time'],
                                     '分量统计': results, '原表质量标记次数': dict(flags)},
                   'ok' if results else 'missing_input', '期')


def _band(value, bounds, levels):
    lo, hi = bounds
    return levels[0] if value > hi else levels[2] if value < lo else levels[1]


def _gb14(x):
    names = list(tables.GB14)
    material = x['material']
    groundwater = x['groundwater']
    if not isinstance(groundwater, bool):
        raise ValueError(Analysis.GROUNDWATER)
    name = next((k for k in names if material == k or material in k.split('、')), None)
    if not name:
        raise ValueError(Analysis.MATERIAL)
    if x.get('object_type', '不稳定斜坡') != '不稳定斜坡':
        return _result(None, '表14用于不稳定斜坡，须先核实灾种。', {}, 'not_applicable')
    height, dip = tables.GB14[name][0 if groundwater else 1]
    levels = ('强', '中等', '弱')
    criteria = {'height_m': ('坡高', height)}
    if dip:
        criteria['dip_deg'] = ('岩层或结构面倾角', dip)
    alignment, missing = {}, []
    for field, (title, bounds) in criteria.items():
        if x.get(field) is None:
            missing.append(field)
            continue
        n = _number(x[field])
        if field == 'dip_deg' and n > 90:
            raise ValueError('岩层或结构面倾角须在0～90°')
        alignment[title] = [_band(n, bounds, levels)]
    if dip:
        if x.get('orientation') is None:
            missing.append('orientation')
        else:
            directions = {'相同': list(levels) if (name == names[2] and groundwater) else ['强', '中等'],
                          '斜交': ['中等', '弱'], '相反': ['弱']}
            if x['orientation'] not in directions:
                raise ValueError(Analysis.ORIENTATION)
            alignment['方向关系'] = directions[x['orientation']]
    for field, title, options in [('erosion', '流土掉块', tables.GB14_EROSION),
                                   ('deformation', '坡面变形', tables.GB14_DEFORMATION)]:
        if x.get(field) is None:
            missing.append(field)
            continue
        raw = x[field]
        if raw not in options:
            raise ValueError(Analysis.TABLE_OPTIONS.format(title=title) + '、'.join(options))
        alignment[title] = [levels[options.index(raw)]]
    consistent = [k for k in levels if all(k in opts for opts in alignment.values())]
    detail = {'材料组': name, '逐列对应': alignment, '中等发育区间': dict(criteria.values())}
    if missing:
        return _result(None, '已核对已知列，仍缺' + '、'.join(missing), detail, 'missing_input', missing=missing)
    if len(consistent) != 1:
        return _result(None, '各列对应不同档位，须结合原始调查判断发育程度。', detail, 'unresolved_rule')
    value = consistent[0] + '发育'
    return _result(value, '表14各列共同对应' + value, detail)


def _gb_hazard(x):
    development = str(x.get('development') or '').removesuffix('发育')
    if development == '中':
        development = '中等'
    if development and development not in tables.GB17['大']:
        raise ValueError(Analysis.DEVELOPMENT_LEVEL)
    trigger = x.get('trigger')
    harms = {}
    labels = {'deaths': '灾情·死亡人数', 'loss_wan': '灾情·直接经济损失',
              'exposed': '险情·受威胁人数', 'potential_loss_wan': '险情·潜在经济损失'}
    for key, cuts in tables.GB15.items():
        if x.get(key) is not None:
            n = _number(x[key])
            if key in ('deaths', 'exposed') and n != int(n):
                raise ValueError('人数须为整数')
            harms[labels[key]] = _band(n, cuts, ('大', '中等', '小'))
    if x.get('harm'):
        grade = str(x['harm']).removesuffix('危害')
        if grade not in tables.GB17:
            raise ValueError(Analysis.HAZARD_LEVEL)
        harms['给定危害'] = grade
    missing = [k for k, value in [('development', development), ('trigger', trigger), ('harm', harms)] if not value]
    matrix = {k: tables.GB17[h][development] for k, h in harms.items()} if development else {}
    detail = {'表15危害程度': harms, '诱发因素': trigger, '表17对应危险性': matrix}
    if missing:
        return _result(None, '保留已有分项，仍缺' + '、'.join(missing), detail, 'missing_input', missing=missing)
    if len(set(matrix.values())) > 1:
        return _result(None, '不同危害指标对应不同危险性，分列灾情、险情及查表结果。', detail, 'unresolved_rule')
    verdict = next(iter(matrix.values()))
    text = '危害指标分档有差异，' if len(set(harms.values())) > 1 else ''
    return _result(verdict, text + '表17地质灾害危险性' + verdict, detail)


def _direction(pair):
    if not isinstance(pair, list) or len(pair) != 2:
        raise ValueError(Analysis.FACE_ANGLES)
    az, dip = (_number(v) for v in pair)
    if az > 360 or dip > 90:
        raise ValueError('倾向须在0～360°，倾角须在0～90°')
    return math.radians(az), math.radians(dip)


def _intersection(x):
    # 东、北、上。倾向自正北顺时针量，平面法向取朝上，交线取向下的一端。
    def normal(pair):
        az, dip = _direction(pair)
        return math.sin(az) * math.sin(dip), math.cos(az) * math.sin(dip), math.cos(dip)

    a, b, c = normal(x['plane1'])
    u, v, w = normal(x['plane2'])
    east, north, up = b * w - c * v, c * u - a * w, a * v - b * u
    length = math.hypot(east, north, up)
    if length < 1e-12:
        return _result(None, '两面平行或重合，无唯一交线方向。', {}, 'not_applicable')
    if up > 0:
        east, north, up = -east, -north, -up
    horizontal = math.hypot(east, north)
    if horizontal < length * 1e-12:
        return _result(dict(trend_deg=None, plunge_deg=90), '交线竖直，水平投影为零，倾伏向无定义。',
                       {}, 'ok', '°')
    trend = math.degrees(math.atan2(east, north)) % 360
    if abs(trend - 360) < 1e-10:
        trend = 0
    plunge = math.degrees(math.atan2(-up, horizontal))
    flat = abs(up) < length * 1e-12
    if flat:
        plunge, trend = 0, trend % 180
    directions = [trend, trend + 180] if flat else [trend]
    value = dict(trend_deg=None if flat else trend, plunge_deg=plunge)
    detail = {'交线水平投影方位': directions}
    note = (f'交线水平，两个方向为 {trend:.2f}° 和 {trend+180:.2f}°。' if flat else
            f'交线倾伏向 {trend:.2f}°，倾伏角 {plunge:.2f}°。')
    if x.get('slope') is not None:
        az, dip = _direction(x['slope'])
        comparisons = []
        for direction in directions:
            cosine = math.cos(math.radians(direction) - az)
            projected = math.sin(dip) * cosine
            # 沿交线水平方位的有向视倾角，负值表示该方向沿坡面上升。
            apparent = (0 if abs(projected) < 1e-12 else
                        math.degrees(math.atan2(projected, math.cos(dip))))
            if math.isclose(dip, math.pi / 2, abs_tol=1e-12, rel_tol=0) and abs(cosine) < 1e-12:
                apparent, relation = None, '沿直立坡面，视倾角无唯一值'
            elif abs(apparent - plunge) < 1e-9:
                relation = '沿坡面临界方向'
            elif apparent < plunge:
                relation = '指向坡内' if apparent < 0 else '交线进入坡体'
            else:
                relation = '向坡外出露' if not flat else '水平向坡外出露'
            comparisons.append(dict(direction_deg=direction, apparent_dip_deg=apparent, relation=relation))
            note += (f'沿 {direction:.2f}° 坡面视倾角 {apparent:.2f}°，{relation}。' if apparent is not None else
                     f'沿 {direction:.2f}°，{relation}。')
        if not flat:
            value.update(apparent_dip_deg=comparisons[0]['apparent_dip_deg'], relation=comparisons[0]['relation'])
        detail['与坡面比较'] = comparisons
    detail['几何含义'] = '比较向下交线与同方位坡面，视倾角为负表示该方向坡面上升。是否滑动另看切割范围、贯通性、抗剪强度及水作用。'
    return _result(value, note, detail, unit='°')


_TOOLS = {
    'intersection': _intersection,
    'monitor': _monitor, 'warning': _warning, 'materials': _materials, 'check_3334': _check_3334,
    'dynamic': _dynamic, 'gb14': _gb14, 'gb_hazard': _gb_hazard,
}
