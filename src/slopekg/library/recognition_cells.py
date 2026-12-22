"""Convert a dictionary-coded recognition result to the same typed input as a form.

No label matching or value guessing. Documentary notes and actual holes in the
table are separate from proposals and never become assessment inputs.
"""
import re
import unicodedata

from ..models.prompts import FormFeedback
from . import attribute_contract as fields, quantities
from .fact_scope import normalize_fact_scope, SCENARIOS, ROLES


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


LOCAL_KINDS = frozenset({
    'segment', 'section', 'body', 'plane', 'material', 'rock', 'facility', 'hazard_site',
    'event', 'monitoring_point', 'crack', 'collapse', 'uplift', 'seepage', 'part',
})


def owner_chain(row, objects):
    """Return the explicit slope → local owner path, excluding project context."""
    key, doc = row.get('object'), row.get('document_id')
    path, seen = [], set()
    while isinstance(key, str) and key and key not in seen:
        obj = objects.get(key)
        if not obj or obj.get('id') != key or not doc or obj.get('document_id') != doc:
            raise ValueError(FormFeedback.SAME_DOCUMENT)
        if obj.get('validation_errors') or obj.get('validation_status') == 'quarantined':
            raise ValueError(FormFeedback.PARENT_CHAIN)
        parent = obj.get('parent_object', '')
        if not path and row.get('parent_object','') != parent:
            raise ValueError(FormFeedback.PARENT_MISMATCH)
        kind, name = obj.get('type'), obj.get('name')
        if not isinstance(name,str) or not name.strip():
            raise ValueError(FormFeedback.OBJECT_NAME)
        if path and path[-1]['type'] == 'slope':
            if kind != 'project' or parent:
                raise ValueError(FormFeedback.SLOPE_PARENT)
            return path[::-1]
        if kind == 'slope':
            if not parent:
                return [obj, *reversed(path)]
        elif kind not in LOCAL_KINDS:
            raise ValueError(FormFeedback.DIRECT_OWNER)
        seen.add(key)
        path.append(obj)
        key = parent
    raise ValueError(FormFeedback.UNIQUE_SLOPE)


def check_owner(spec, kind, extent, part=''):
    """Validate the declared physical owner. No inference from item keys or quotes."""
    if not isinstance(part, str):
        raise ValueError(FormFeedback.SCOPE_TEXT)
    if spec['code'].startswith(('start_coordinate.', 'end_coordinate.')) and kind != 'slope':
        raise ValueError(FormFeedback.ENDPOINT_OWNER)
    if kind == 'slope':
        if extent == 'local':
            raise ValueError(FormFeedback.LOCAL_FACT)
        if extent not in ('', 'unknown', 'whole') or (part.strip() and extent != 'whole'):
            raise ValueError(FormFeedback.WHOLE_FACT)
    elif kind not in LOCAL_KINDS:
        raise ValueError(FormFeedback.FIELD_OWNER)
    elif extent != 'local':
        raise ValueError(FormFeedback.LOCAL_SCOPE)
    if spec.get('identity') and kind != 'slope':
        raise ValueError(FormFeedback.SLOPE_IDENTITY)
    if spec['code'] == 'slide_direction_deg' and kind not in ('slope', 'body','segment'):
        raise ValueError(FormFeedback.SLIDING_DIRECTION)
    expected = spec.get('subject_kind')
    if expected == 'hazard_site':
        # A site-level summary need not invent a separate disaster event.
        if kind == 'slope' or (kind == 'event' and spec['code'].startswith('disaster_history.')):
            return
    if expected and kind != expected:
        raise ValueError(FormFeedback.REQUIRED_OWNER.format(code=spec['code'], expected=expected))


def check_scope(code, scope):
    scenario = scope['scenario']
    declared = scenario.get('code')
    if declared and declared not in SCENARIOS:
        raise ValueError(FormFeedback.SCENARIO_CODE)
    if scenario['status'] == 'not_applicable' and code in ('stability.factor','stability.requirement','stability.residual_thrust_kn_m'):
        raise ValueError(FormFeedback.STABILITY_SCENARIO)
    if code == 'design_note':
        if scope.get('stage') != 'design' or scope.get('role') != 'design':
            raise ValueError(FormFeedback.DESIGN_STAGE)
    elif 'design' in (scope.get('stage'), scope.get('role')):
        raise ValueError(FormFeedback.DESIGN_NOTE)
    expected = {'stability.factor':'computed', 'stability.requirement':'requirement',
                'stability.conclusion':'judgement', 'stability.residual_thrust_kn_m':'computed'}.get(code)
    if expected and scope.get('role') != expected:
        raise ValueError(FormFeedback.STABILITY_ROLE)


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
    status = 'known' if condition else 'unknown'
    if scenario == 'not_applicable':
        scenario, status = '', 'not_applicable'
    role = _string(row,'role')
    if role == 'meta':
        role = 'unknown'
    if role and role not in ROLES:
        raise ValueError(FormFeedback.VALUE_ROLE)
    return normalize_fact_scope({
        'subject': {'part_raw': _string(row,'scope')},
        'observation_time': _date(_string(row,'time')), 'report_time': _date(report),
        'scenario': {'raw':condition, 'code':scenario, 'status':status,
                     'key': _string(row,'condition_key')},
        'role': role,
        **{key:row[key] for key in ('calculation_unit','related_subjects') if key in row},
        **{name: _string(row,name) for name in (
            'stage','scope_kind','topic','mode','method','parameter_kind','measure_kind','symbol')},
        **({'measurement': row['measurement']} if 'measurement' in row else {}),
    }, object_id=slope_id)


def cell(row, spec, *, slope_id, quotes, report='', kind=''):
    """Return the field, meaning and directly traceable raw value. Never author a missing fact."""
    if not spec['selectable'] or spec['code'] != row.get('field_code'):
        raise ValueError(FormFeedback.SELECTABLE_CODE)
    raw = row.get('value')
    unit, key = _string(row,'unit',100), _string(row,'item_key')
    if spec['repeat_path'] and not key:
        raise ValueError(FormFeedback.ITEM_ID)
    if not spec['repeat_path'] and key:
        raise ValueError(FormFeedback.ITEM_SCOPE)
    if not spec['identity'] and row.get('role') in ('figure','citation','method'):
        raise ValueError(FormFeedback.SOURCE_ONLY)
    scope = _scope(row,report,slope_id)
    code = spec['code']
    check_scope(code, scope)
    parsed = fields.normalize_value(spec,raw,unit)
    quantities.check_excerpt(spec,raw,quotes,unit)
    return {'field_code':code, 'raw_value':raw, 'unit':unit, 'item_key':key, 'fact_scope':scope, **parsed}
