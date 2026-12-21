"""Measured values keep both their wording (on the record) and numeric meaning.

Only normalize the value attached to an already identified property. Never
extract the first number from a sentence or infer an object from its units.
"""
from datetime import date
from decimal import Decimal, InvalidOperation
import re
import unicodedata

from ..models.prompts import FormFeedback

# Decimal powers relative to the common unit of each dimension.
_UNITS = {
    'mm/d': ('daily_rainfall', 0),
    'm': ('length', 0), 'km': ('length', 3), 'cm': ('length', -2), 'mm': ('length', -3),
    '°': ('angle', 0), '%': ('percent', 0), 'm3': ('volume', 0), '万m3': ('volume', 4),
    '条/单元': ('area_count', 0), '组': ('set_count', 0),
    'kPa': ('pressure', 3), 'MPa': ('pressure', 6), 'Pa': ('pressure', 0),
    'kN/m': ('force_per_length', 0), 'kN/m3': ('weight_density', 0), '条/m': ('frequency', 0),
    '1': ('dimensionless', 0),
}
_ALIAS = {
    '米': 'm', '千米': 'km', '公里': 'km', '厘米': 'cm', '毫米': 'mm', '立方米': 'm3', '万立方米': '万m3',
    '度': '°', 'degree': '°', 'deg': '°', 'º': '°', '百分比': '%', 'percent': '%',
    '角度': '°', 'ratio': '坡比', '无量纲': '1', '千帕': 'kPa', '兆帕': 'MPa', '帕': 'Pa',
    '条/米': '条/m', '千牛/米': 'kN/m', '千牛/立方米': 'kN/m3',
    **{u.lower():u for u in _UNITS},
}
_DECIMAL = r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)'
_NUM = rf'{_DECIMAL}(?:[eE][+-]?[0-9]{{1,3}}(?![0-9]))?'
_POWER = re.compile(rf'(?<![\d.])(?:(?P<factor>{_DECIMAL})\s*[×xX*·]\s*)?10\s*\^\s*(?P<exp>[+-]?\d+)')
_UNIT = r'[a-zA-Z°%条米度毫米厘米千公里万单元组立方兆帕牛/³]+3?'
_TESTS = {'>':'>','<':'<','>=':'>=','<=':'<=','≥':'>=','≤':'<=',
          '大于':'>','小于':'<','大于等于':'>=','小于等于':'<=',
          '不小于':'>=','不低于':'>=','不大于':'<=','不超过':'<=','至少':'>=','至多':'<='}
_SUFFIX = {'以上':'>=', '以下':'<=', '左右':'约'}
_PATTERN = re.compile(
    rf'(?P<qual>(?:最大值?|最小值?|平均值?|一般|约为?|大约|≈)*)'
    rf"(?P<op>{'|'.join(sorted((_ for _ in _TESTS),key=len,reverse=True))})?"
    rf'(?P<a>{_NUM})(?P<u>{_UNIT})?(?:[-~～至–—](?P<b>{_NUM})(?P<v>{_UNIT})?)?'
    r'(?P<end>以上|以下|左右)?')
_RATIO = re.compile(rf'(约|≈)?({_DECIMAL})[:∶]({_DECIMAL})')


def numeric_text(value):
    # NFKC would erase the distinction between 10⁴ and 104. Unit exponents
    # (m³) are handled separately. Never guess an exponent in flattened OCR.
    text = re.sub(r'10\s*([⁺⁻]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+)', r'10^\1', str(value))
    text = unicodedata.normalize('NFKC', text.replace('º','°')).replace('−','-')
    return _POWER.sub(lambda m: (m['factor'] or '1') + 'e' + m['exp'], text)


def unit_name(value):
    if not isinstance(value, str):
        raise ValueError('单位必须是文字')
    text = unicodedata.normalize('NFKC', value.replace('º', '°')).strip()
    return _ALIAS.get(text.lower(), text)


def _convert(raw, unit, target):
    if unit not in _UNITS or target not in _UNITS or _UNITS[unit][0] != _UNITS[target][0]:
        raise ValueError(FormFeedback.ORIGINAL_UNIT)
    v = Decimal(raw).as_tuple()
    result = Decimal((v.sign, v.digits, v.exponent + _UNITS[unit][1] - _UNITS[target][1]))
    return result


def _check(x, bounds):
    for rule, op in (('minimum',lambda a,b:a<b),('maximum',lambda a,b:a>b),
                     ('exclusive_minimum',lambda a,b:a<=b),('exclusive_maximum',lambda a,b:a>=b)):
        if rule in bounds and op(x, Decimal(str(bounds[rule]))):
            raise ValueError('数值超出该字段的允许范围')
    if bounds.get('maximum_expression') == 'current_year' and x > date.today().year:
        raise ValueError('年份不能晚于今年')


def number(spec, raw, unit=''):
    """Return a typed quantity. Preserve decimals as text across JSON clients."""
    if type(raw) not in (str, int, float) or len(str(raw)) > 200:
        raise ValueError(FormFeedback.SINGLE_VALUE)
    raw = format(Decimal(str(raw)), 'f') if type(raw) is float else str(raw)
    word = numeric_text(raw).strip()
    if re.search(r'\d\s+\d', word):
        raise ValueError('相邻数字缺少单位或分隔符')
    word = re.sub(r'\s+', '', word)
    declared, expected = unit_name(unit), unit_name(spec.get('unit',''))
    bounds = spec.get('constraints') or {}
    choices = [unit_name(x) for x in spec.get('units',())]
    ratio = _RATIO.fullmatch(word)
    if ratio:
        about, left, right = ratio.groups()
        if '坡比' not in choices or declared not in ('', '坡比') or min(Decimal(left), Decimal(right)) <= 0:
            raise ValueError(FormFeedback.RATIO_VALUE)
        return {'ratio':[left,right],'unit':'坡比', **({'about':True} if about else {})}
    m = _PATTERN.fullmatch(word)
    if not m:
        raise ValueError(FormFeedback.NUMBER_ONLY)
    qual, op, lo, u, hi, v, tail = m.groups()
    stats = re.findall('最大|最小|平均|一般',qual)
    if len(stats) > 1 or (op and tail in _SUFFIX and tail!='左右') or (hi and (op or tail in ('以上','以下'))):
        raise ValueError(FormFeedback.MULTIPLE_QUALIFIERS)
    if spec.get('data_type') == 'integer':
        if any([qual,op,hi,tail]) or any(t and unit_name(t)!=expected for t in (u,declared)) or not re.fullmatch(r'[+-]?[0-9]+',lo):
            raise ValueError('该项须为整数')
        n=int(lo)
        _check(n,bounds)
        if spec.get('enum') and n not in spec['enum']:
            raise ValueError('该数值不在可选范围内')
        return n
    u,v = unit_name(u or ''),unit_name(v or '')
    if declared and any(x and x!=declared for x in (u,v)):
        raise ValueError('填写的单位与数值原文不一致')
    if v and u and u!=v:
        raise ValueError(FormFeedback.RANGE_UNIT)
    actual = declared or u or v or expected
    if choices and actual not in choices:
        raise ValueError(FormFeedback.ALLOWED_UNITS+ '、'.join(choices))
    if actual=='坡比':
        raise ValueError(FormFeedback.COMPLETE_RATIO)
    target = expected or actual
    if spec.get('code') == 'monitoring.measurement' and actual != '°':
        target = 'mm'
    if not target:
        # Axis values without an identified reference system are retained but
        # cannot be used as map points. Do not invent degrees or metres.
        target = actual = '1'
    a = _convert(lo,actual,target)
    b = _convert(hi,actual,target) if hi else None
    if b is not None and b<a and spec.get('code') not in ('slope_aspect_deg','plane.direction_deg','slide_direction_deg','cracks.items.strike_deg'):
        raise ValueError('区间上限小于下限')
    for x in (a,b):
        if x is not None:
            _check(x,bounds)
            _check(x,(spec.get('unit_constraints') or {}).get(target,{}))
    q = {'unit':target} if expected or declared or u or v else {}
    if stats:q['stat']=stats[0]
    if '约' in qual or '≈' in qual or tail=='左右':q['about']=True
    if op:q['op']=_TESTS[op]
    elif tail and tail!='左右':q['op']=_SUFFIX[tail]
    if b is None:q['value']=format(a,'f')
    else:q['range']=[format(a,'f'),format(b,'f')]
    return q


def equal(left,right):
    """Compare meaning after scope/field checks. Never compare decimal strings by order."""
    def canonical(x):
        if not isinstance(x,dict):
            if isinstance(x,list):return tuple(sorted(map(str,x)))
            return type(x),x
        result=dict(x)
        if 'value' in x:result['value']=Decimal(x['value'])
        for k in ('range','ratio'):
            if k in x:result[k]=tuple(Decimal(v)for v in x[k])
        return result
    try:
        return canonical(left)==canonical(right)
    except (InvalidOperation,ValueError,TypeError):
        return False


def check_excerpt(spec, raw, quotes, unit=''):
    """Check original numbers and explicit units before conversion, never digits in m³."""
    if spec['data_type'] not in ('number','integer'):
        return

    def tokens(value):
        value = numeric_text(value)
        # A hyphen separating the two ends of a range is not a minus sign.
        value = re.sub(r'(?<=\d)(\s*(?:[mck°度厘毫千米%]+)?\s*)-\s*(?=\d)', r'\1~', value)
        for m in re.finditer(rf'({_NUM})\s*({_UNIT})?', value):
            u = unit_name(m[2] or '')
            yield Decimal(m[1]), u if u in _UNITS else ''

    expected = unit_name(unit) or unit_name(spec.get('unit',''))
    cited = [pair for quote in quotes for pair in tokens(quote)]
    for number_value, written in tokens(raw):
        matches = [pair for pair in cited if pair[0] == number_value]
        if not matches:
            raise ValueError(FormFeedback.ORIGINAL_NUMBER)
        declared = written or expected
        match = next((pair for pair in matches if pair[1] == declared), None)
        if not match:
            match = next((pair for pair in matches if not pair[1] or not declared), None)
        if not match:
            raise ValueError(FormFeedback.QUOTED_UNIT)
        cited.remove(match)
