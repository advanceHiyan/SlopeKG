"""Convert a dictionary-coded recognition result to the same typed input as a form.

No label matching or value guessing. Documentary notes and actual holes in the
table are separate from proposals and never become assessment inputs.
"""
import re
import unicodedata

from . import attribute_contract as fields, quantities
from ..assessment.evidence_contract import normalize_fact_scope, SCENARIOS, ROLES


class NativePage:
    """Match the printed excerpt while preserving boundaries between numeric cells."""
    def __init__(self, text):
        parts = self._parts(text)
        self.text = ''.join(parts)
        self.breaks = set()
        cursor = 0
        for part in parts:
            cursor += len(part)
            self.breaks.add(cursor)

    @staticmethod
    def _parts(value):
        return unicodedata.normalize('NFKC', value.replace('−', '-').replace('º', '°')
                                               .replace('\u200b', '').replace('\xad', '')).split()

    def matches(self, quote):
        needle = ''.join(self._parts(quote))
        if not needle:
            return False
        start = self.text.find(needle)
        while start >= 0:
            end = start + len(needle)
            prefix = self.text[max(0,start-2):start]
            suffix = self.text[end:end+2]
            inside_left = (start not in self.breaks and needle[0].isdigit()
                           and re.search(r'\d\.?$', prefix))
            inside_right = (end not in self.breaks and needle[-1].isdigit()
                            and re.match(r'\.?\d', suffix))
            if not (inside_left or inside_right):
                return True
            start = self.text.find(needle, start + 1)
        return False

    def verify(self, quote):
        if self.matches(quote):
            return 'native_text_match'
        if len(self.text) < 20:
            return 'requires_page_review'
        raise ValueError('引句未在该原页文字中找到，请核对原句和完整数值')


_SINGLE_SCENARIO = {
    '天然':'natural', '自然':'natural', '正常':'normal', '降雨':'rainfall',
    '饱和':'saturated', '暴雨':'storm', '地震':'seismic',
}


def explicit_scenario(raw):
    """Only standalone terms are equivalent. Keep durations and combinations distinct."""
    term = re.sub(r'\s+', '', raw).lower()
    term = re.sub('(工况|状态|条件)$', '', term)
    return _SINGLE_SCENARIO.get(term, term if term in SCENARIOS - {'unknown','other'} else '')


def check_scope(code, scope):
    scenario = scope['scenario']
    declared = scenario.get('code')
    if declared and declared not in SCENARIOS:
        raise ValueError('工况编码无效，不能推断未说明的工况')
    if scenario['status'] == 'known':
        single = explicit_scenario(scenario['raw'])
        if single and declared and declared != single:
            raise ValueError('工况编码与原文不符，请区分天然、正常、降雨、暴雨、饱和及地震工况')
        if single:
            scenario['code'] = single
    expected = {'stability.factor':'computed','stability.requirement':'requirement'}.get(code)
    if expected and scope.get('role') != expected:
        raise ValueError('稳定计算结果和要求值须分栏，分别标注 computed 和 requirement')


def _date(raw):
    if not raw:
        return {}
    try:
        value = fields._date_value(raw, 'date')
    except ValueError:
        return {'raw': raw}
    return {'raw':raw, 'start':value, 'end':value, 'precision':{4:'year',7:'month',10:'day'}[len(value)]}


def _string(row, name, limit=500):
    val = row.get(name, '')
    if not isinstance(val, str) or len(val.strip()) > limit:
        raise ValueError(name+' 应为原文中的简短文字')
    return val.strip()


def _scope(row, report, slope_id):
    condition, scenario = _string(row,'condition'), _string(row,'scenario')
    if scenario == 'unknown':
        scenario = ''
    role = _string(row,'role')
    if role == 'meta':
        role = 'unknown'
    if role and role not in ROLES:
        raise ValueError('取值用途无效，方法、引文、附图不能作为边坡实测值')
    return normalize_fact_scope({
        'subject': {'part_raw': _string(row,'scope')},
        'observation_time': _date(_string(row,'time')), 'report_time': _date(report),
        'scenario': {'raw':condition,'code':scenario, 'status':'known' if condition else 'unknown'},
        'stage': _string(row,'stage'), 'role': role, 'mode':_string(row,'mode'),
        'symbol':_string(row,'symbol'),
    }, object_id=slope_id)


def cell(row, spec, *, slope_id, quotes, report='', kind=''):
    """Return the field, meaning and directly traceable raw value. Never author a missing fact."""
    if not spec['selectable'] or spec['code'] != row.get('field_code'):
        raise ValueError('须在可填写的字段中选用完整编码')
    raw = row.get('value')
    unit, key = _string(row,'unit',100), _string(row,'item_key')
    if spec['repeat_path'] and not key:
        raise ValueError('明细须注明原文所属对象，同一对象使用相同标识')
    if not spec['repeat_path'] and key:
        raise ValueError('仅重复明细填写 item_key，位置用 scope 表达')
    if not spec['identity'] and row.get('role') in ('figure','citation','method'):
        raise ValueError('图件、文献和通用方法只作资料留存')
    scope = _scope(row,report,slope_id)
    code = spec['code']
    if code.startswith(('start_coordinate.', 'end_coordinate.')):
        if re.search('控制点|基准点|水准点|导线点|测站|control[_ -]?point|survey[_ -]?point',
                     str(kind)+scope['subject']['part_raw'],re.I):
            raise ValueError('测量控制点不能填到边坡起终点')
    check_scope(code, scope)
    parsed = fields.normalize_value(spec,raw,unit)
    quantities.check_excerpt(spec, raw, quotes, unit)
    return {'field_code':code, 'raw_value':raw, 'unit':unit, 'item_key':key, 'fact_scope':scope, **parsed}
