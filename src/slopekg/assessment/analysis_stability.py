"""Reproduce original stability findings and compare like-for-like scenarios."""
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from itertools import combinations

from ..library import slope_attributes as attrs


def _scenario(row):
    s = row['fact_scope']['scenario']
    return s['raw'] or s['code']


def _group(row):
    """Keep separate documents, independent calculations and observation periods apart."""
    scope = row['fact_scope']
    position, when, stage, _ = attrs._position(row)
    source = row['source']
    return (row['slope_id'], source.get('source_hash'), source.get('snapshot_id'),
            position, when, stage, scope.get('mode'), scope.get('section'),
            attrs._unit_group(row), tuple(sorted(scope['report_time'].items())))


def _number(row):
    val = row['normalized_value']
    if not isinstance(val, dict) or set(val) != {'value', 'unit'} or val['unit'] != '1':
        return None
    try:
        value = Decimal(str(val['value']))
    except InvalidOperation:
        return None
    return value if value.is_finite() else None


def _receipt(title, rows, inputs, value, message, **details):
    return dict(method='stability', title=title, refs=[r['record_id'] for r in rows], inputs=inputs,
                result=dict(status='ok', value=value, message=message, intermediates=details))


def object_label(row, subjects):
    """A whole-slope archive binding does not make a local coefficient global."""
    scope = row['fact_scope']
    subject = scope.get('subject') or {}
    sid = row.get('subject_id') or subject.get('subject_id')
    named = subjects.get(sid) or (subject.get('part_raw') or '').strip()
    if named:
        return named
    definition = ' '.join(filter(None, (scope.get('parameter_kind'), row.get('field_label'),
                                        row.get('field_code'))))
    for term, name in (('危岩', '危岩体'), ('崩塌体', '崩塌体'), ('滑坡体', '滑坡体'),
                       ('滑体', '滑体'), ('块体', '块体'), ('挡墙', '挡墙')):
        if term in definition:
            return f'{name}（单体未注明）'
    if '崩塌稳定' in definition:
        return '崩塌防治（单体未注明）'
    if sid or scope.get('scope_kind') == 'local':
        return '局部对象（单体未注明）'
    return '整坡' if scope.get('scope_kind') == 'whole' else '对象未注明'


def _description(row, subjects):
    scope = row['fact_scope']
    obj = object_label(row, subjects)
    return ' · '.join(str(s) for s in (obj, scope.get('calculation_unit'), scope.get('mode')) if s)


def compare(data):
    """Original verdicts keep their own source. Never infer a failure mode or design requirement."""
    subjects = {s['id']: s['label'] for s in data['subjects']}
    factors, conclusions = defaultdict(list), defaultdict(list)
    requirements = []
    for row in data['rows']:
        code = row['field_code']
        if not code.startswith('stability.') or row['issues'] or not row['admissible']:
            continue
        if code == 'stability.requirement':
            requirements.append(row)
        if code in ('stability.factor', 'stability.conclusion'):
            key = (_group(row), _scenario(row), row['item_key'])
            (factors if code == 'stability.factor' else conclusions)[key].append(row)

    output = []
    for row in requirements:
        scope = row['fact_scope']
        label = _description(row, subjects)
        condition = _scenario(row)
        value = row['raw_value']
        what = scope.get('parameter_kind') or '要求值'
        output.append(_receipt(f'{label} · {condition or "原文未列工况"} · 要求值',
            [row], dict(requirement=value, mode=scope.get('mode'), scenario=condition),
            value, f'{what} {value}', method=scope.get('method'), symbol=scope.get('symbol')))

    pairs = defaultdict(list)
    for key, group in factors.items():
        for row in group:
            scope = row['fact_scope']
            method, symbol = scope.get('method'), scope.get('symbol')
            scenario = _scenario(row)
            label = _description(row, subjects)
            term = symbol or '稳定系数'
            verdict = None
            refs = [row]
            # A source can omit the method on the conclusion when it is the same unique table row.
            if len(group) == 1 and len(conclusions[key]) == 1:
                other = conclusions[key][0]
                other_method = other['fact_scope'].get('method')
                if not other_method or other_method == method:
                    refs.append(other)
                    verdict = other['raw_value']
                    del conclusions[key]
            value = row['raw_value']
            message = f'{term}={value}' + (f'，报告原判{verdict}' if verdict else '')
            output.append(_receipt(f'{label} · {scenario or "未列工况"} · 原算',
                refs, dict(factor=value, scenario=scenario, mode=scope.get('mode'), method=method, symbol=symbol),
                value, message, conclusion=verdict))
            if (scope['scenario']['status'] == 'known' and scenario and method and symbol
                    and row['source'].get('source_hash') and _number(row) is not None):
                pairs[_group(row), method, symbol, scope.get('parameter_kind')].append(row)

    for group in conclusions.values():
        for row in group:
            label, verdict = _description(row, subjects), row['raw_value']
            output.append(_receipt(f'{label} · 原判', [row],
                dict(scenario=_scenario(row), mode=row['fact_scope'].get('mode')), verdict, str(verdict)))

    for group in pairs.values():
        # Compare different named conditions. No inference that e.g. 暴雨 = 非正常工况Ⅰ.
        conditions = defaultdict(list)
        for row in group:
            sc = row['fact_scope']['scenario']
            conditions[sc['code'] if sc['code'] not in ('', 'other') else sc['raw']].append(row)
        unique = [rows[0] for rows in conditions.values() if len(rows) == 1]
        unique.sort(key=lambda r: (r['fact_scope']['scenario']['code'] == 'storm', _scenario(r)))
        for left, right in combinations(unique, 2):
            first, second = _number(left), _number(right)
            change = second - first
            title = f'{_description(left, subjects)} · {_scenario(right)} − {_scenario(left)}'
            output.append(_receipt(title, [left, right], dict(
                before=float(first), after=float(second), before_scenario=_scenario(left),
                after_scenario=_scenario(right), mode=left['fact_scope'].get('mode')),
                float(change), f'工况差值 {second} − {first} = {change}',
                symbol=left['fact_scope']['symbol'], method=left['fact_scope']['method']))
    return output
