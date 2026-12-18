"""Convert a dictionary-coded recognition result to the same typed input as a form.

No label matching or value guessing. Documentary notes and actual holes in the
table are separate from proposals and never become assessment inputs.
"""
import re
import unicodedata
from decimal import Decimal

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


_SINGLE_SCENARIO = {
    '天然':'natural', '自然':'natural', '正常':'normal', '降雨':'rainfall',
    '饱和':'saturated', '暴雨':'storm', '地震':'seismic',
}


def explicit_scenario(raw):
    """Only standalone terms are equivalent. Keep durations and combinations distinct."""
    term = re.sub(r'\s+', '', raw).lower()
    term = re.sub('(工况|状态|条件)$', '', term)
    return _SINGLE_SCENARIO.get(term, term if term in SCENARIOS - {'unknown','other'} else '')


LOCAL_KINDS = frozenset({
    'segment', 'section', 'body', 'plane', 'material', 'rock', 'facility', 'hazard_site',
    'event', 'monitoring_point', 'crack', 'collapse', 'uplift', 'seepage', 'part',
})


def part_key(raw):
    """Only an explicit whole-slope description denotes the root."""
    text = re.sub(r'\s+', '', unicodedata.normalize('NFKC', raw or '')).casefold()
    return '' if text in ('全坡','整坡','整处边坡','整体','整段边坡','整座边坡','整个边坡') else text


def check_part(part):
    label = re.sub(r'\s+', '', part)
    if re.fullmatch(r'(?:本|整个|全)?(?:项目(?:区|区域|范围|范围内)?|工程区|勘察区|研究区|调查区|测区|路线全线|沿线各工点)', label):
        raise ValueError('项目共用资料不属于单坡部位。只有明确适用于本坡的依据才能单独填表')
    if re.fullmatch(r'(?:本次|现场|本次现场)?(?:勘察|调查|勘查|踏勘|巡查|检查|检测|测量)(?:时|期间|之时)',label):
        raise ValueError('调查时间不能作局部对象，请在观测时间填写，部位只填原文位置')


def owner_chain(row, objects):
    """Return the explicit slope → local owner path, excluding project context."""
    key, doc = row.get('object'), row.get('document_id')
    path, seen = [], set()
    while isinstance(key, str) and key and key not in seen:
        obj = objects.get(key)
        if not obj or obj.get('id') != key or not doc or obj.get('document_id') != doc:
            raise ValueError('属性与各级对象必须属于同一份原件')
        if obj.get('validation_errors') or obj.get('validation_status') == 'quarantined':
            raise ValueError('上级对象尚未通过归属检查，先核对对象链')
        parent = obj.get('parent_object', '')
        if not path and row.get('parent_object','') != parent:
            raise ValueError('事实的 parent_object 与所属对象不符，不能跨部位或跨坡使用')
        kind, name = obj.get('type'), obj.get('name')
        if not isinstance(name,str) or not name.strip():
            raise ValueError('对象须有明确的名称或部位')
        if path and path[-1]['type'] == 'slope':
            if kind != 'project' or parent:
                raise ValueError('现实边坡只能独立存在或归属一个项目，不能嵌套边坡或挂在局部对象下')
            return path[::-1]
        if kind == 'slope':
            if not parent:
                return [obj, *reversed(path)]
        elif kind not in LOCAL_KINDS:
            raise ValueError('属性须直接归到实际边坡或局部对象，项目、控制点、表格和计算不能代替实体')
        else:
            check_part(name)
            if not part_key(name):
                raise ValueError('局部对象不能以整坡为名，请明确名称或部位')
        seen.add(key)
        path.append(obj)
        key = parent
    raise ValueError('对象链不完整或循环，请核对 parent_object，须归到唯一现实边坡')


def check_owner(spec, kind, extent, part=''):
    """Validate the declared physical owner. No inference from item keys or quotes."""
    if not isinstance(part, str):
        raise ValueError('适用部位须为原文中的简短文字')
    check_part(part)
    if spec['code'].startswith(('start_coordinate.', 'end_coordinate.')) and kind != 'slope':
        raise ValueError('边坡起终点坐标须直接属于边坡，测量控制点、钻孔和局部对象坐标不能代替')
    if kind == 'slope':
        if extent == 'local' or part_key(part):
            raise ValueError('局部事实须挂到明确的局部对象并填 scope_kind=local，不能直接挂在边坡')
        if extent not in ('', 'unknown', 'whole') or (part.strip() and extent != 'whole'):
            raise ValueError('整坡事实须填 scope_kind=whole，范围不明时留空部位并填 unknown')
    elif kind not in LOCAL_KINDS:
        raise ValueError('字段须直接归到边坡或实际局部对象，表格、计算和项目概述只作依据')
    elif extent != 'local' or (part.strip() and not part_key(part)):
        raise ValueError('局部对象须填 scope_kind=local，不能标为整坡')
    if spec.get('identity') and kind != 'slope':
        raise ValueError('边坡身份字段只能挂在边坡对象')
    if spec['code'] == 'slide_direction_deg' and kind not in ('slope', 'body','segment'):
        raise ValueError('主滑方向须归属于实际滑坡、滑体或滑坡分段')
    expected = spec.get('subject_kind')
    if expected == 'hazard_site':
        # A site-level summary need not invent a separate disaster event.
        if kind == 'slope' or (kind == 'event' and spec['code'].startswith('disaster_history.')):
            return
    if expected and kind != expected:
        raise ValueError(f"{spec['code']} 必须直接挂在 {expected} 对象，不能通过明细编号推断归属")


# A dimension is the meaning of a measurement, not another facility.
# Only promote a field that actually names an axis. Arbitrary row titles,
# numbers, coordinates and units do not make contradictory readings distinct.
_DIMENSIONS = {
    '全长':'长度', '总长':'长度', '长':'长度', '高':'高度', '宽':'宽度', '厚':'厚度',
    '深':'深度', '埋置深度':'埋深', '埋设深度':'埋深',
    '顶部宽度':'顶宽', '顶部宽':'顶宽', '底部宽度':'底宽', '底部宽':'底宽',
    '顶宽度':'顶宽', '底宽度':'底宽', '内径':'内径', '外径':'外径', '直径':'直径',
    '间距':'间距', '净宽':'净宽', '净高':'净高', '半径':'半径',
}


def dimension(name):
    name = re.sub(r'\s+', '', unicodedata.normalize('NFKC', name or ''))
    return _DIMENSIONS.get(name, name if name in _DIMENSIONS.values() else '')


def check_scope(code, scope):
    check_part(scope.get('subject', {}).get('part_raw',''))
    scenario = scope['scenario']
    declared = scenario.get('code')
    if declared and declared not in SCENARIOS:
        raise ValueError('工况编码无效，不能推断未说明的工况')
    if scenario['status'] == 'not_applicable' and code in ('stability.factor','stability.requirement','stability.residual_thrust_kn_m'):
        raise ValueError('稳定计算或校核工况未说明时应留空，不能标为不适用')
    if scenario['status'] == 'known':
        single = explicit_scenario(scenario['raw'])
        if single and declared and declared != single:
            raise ValueError('工况编码与原文不符，请区分天然、正常、降雨、暴雨、饱和及地震工况')
        if single:
            scenario['code'] = single
        elif re.fullmatch(r'(现状|现在|现有|现况|校核|设计|治理前|治理后)(工况|状态|条件)?',
                          re.sub(r'\s+', '', scenario['raw'])):
            # A phase or a verification case is not a natural/rainstorm load.
            # Retain the literal heading and result, but do not supply a guessed code.
            scenario['code'] = ''
        elif declared and declared != 'other':
            # "24h 暴雨" refines a single load. "暴雨+地震" does not.
            terms = {v for k,v in _SINGLE_SCENARIO.items() if k in scenario['raw']}
            if len(terms) > 1 or (terms and declared not in terms) or re.search(r'[+＋]', scenario['raw']):
                raise ValueError('工况不能合并或替换。复合工况保留完整原词，scenario 用 other')
    if code == 'design_note':
        if scope.get('stage') != 'design' or scope.get('role') != 'design':
            raise ValueError('拟设计内容须标 stage=design、role=design，实况另行记录')
    elif 'design' in (scope.get('stage'), scope.get('role')):
        raise ValueError('设计或建议不能填写实况。现实坡的方案归 design_note，纯拟建坡或公共要求留在资料层')
    expected = {'stability.factor':'computed', 'stability.requirement':'requirement',
                'stability.conclusion':'judgement', 'stability.residual_thrust_kn_m':'computed'}.get(code)
    if expected and scope.get('role') != expected:
        raise ValueError('稳定计算、要求和原文判定须分栏，分别标记 computed、requirement、judgement')


def check_evidence(spec, raw, unit, normalized, quotes, *, observation=False):
    """Check the same contradictions on declared sources regardless of who filled a value."""
    code = spec['code']
    text = '\n'.join(re.sub(r'\s+', '', quantities.numeric_text(q)) for q in quotes)
    _check_design(code, raw, text)
    if code=='slope_length_m':
        _check_length_owner(raw,text)
    # A field note can accompany a structured measurement without repeating its
    # digits. A PDF citation must contain the actual value and original units.
    if not observation:
        _check_evidence(code, raw, text)
        quantities.check_excerpt(spec, raw, quotes, unit)
        if spec['data_type'] == 'number':
            _check_qualifiers(raw, normalized, quotes)


def _numbers(text):
    return {Decimal(n) for n in re.findall(quantities._NUM,text)}


def _check_length_owner(raw, text):
    """A body or affected road length is not the measured length of a slope."""
    value = quantities.numeric_text(raw)
    stated = _numbers(value)
    body = r'崩塌体|危岩(?:体|块)?|滑坡体|崩落体|滑塌体|堆积体|块体|影响(?:路段|公路|里程|范围|路基|道路)?长|受灾(?:路段|里程)?长'
    slope = r'坡长|(?:边坡|斜坡|坡面|坡段)(?:的)?(?:总|全)?长'
    for number in stated:
        owners=[]
        for sentence in re.split('[。；;\n]',text):
            for measurement in re.finditer(quantities._NUM,sentence):
                if Decimal(measurement[0])!=number:
                    continue
                prefix=sentence[:measurement.start()]
                labels=list(re.finditer(body+'|'+slope,prefix))
                if labels and re.search(r'长度?[为约大近达≈:=]*$',prefix):
                    owners.append(bool(re.fullmatch(slope,labels[-1][0])))
        if owners and not any(owners):
            raise ValueError('所引为局部体长度或影响里程，不能填为坡长，请引用明确的边坡长度')


def _check_evidence(code, raw, text):
    """Reject incompatible source meanings, never relabel a source by keyword."""
    if code == 'protection_engineering.has_protection':
        # A route summary with exceptions cannot prove an individual site's
        # status. Extra headings and unrelated quotes do not change that.
        clauses = [x for x in re.split(r'[。；;\n]', text) if x]
        general = r'(?:各(?:处|段|工点|灾害点|隐患点|边坡)|沿线|全线|大部分|多数|部分路段).{0,40}(?:基本|普遍|大多|多数|部分|一般|仅在|只在)'
        work = r'防护|挡墙|护坡|护栏|路肩墙|锚杆|支挡|护面'
        specific = rf'(?:[本此该](?:工点|段|坡|处)|K\d+\+\d+).{{0,24}}(?:{work})'
        summary_only = any(re.search(general,x) for x in clauses) and not any(re.search(specific,x,re.I) for x in clauses)
        fragment = all(re.match(r'(?:只|仅)在',x) and not re.search(work,x) for x in clauses)
        if summary_only or fragment:
            raise ValueError('沿线概述或残句不能证明本坡有无防护，请引用具体工点的防护情况')
    if code.startswith(('start_coordinate.', 'end_coordinate.')):
        if re.search(r'控制点|水准点|导线点|测站|钻孔|监测点', text) and not re.search(r'边坡[起止终]点', text):
            raise ValueError('不能拿测点或钻孔作边坡端点，请另引明确的坡端点依据')
    if code.startswith('collapses.'):
        if not re.search(r'滑[塌坍]|slumping', text, re.I):
            raise ValueError('实际滑塌须引用明确的滑塌原文。崩塌、落石、垮塌与滑坡分别按原意记录，不能替代滑塌')
        if raw is True and re.search(r'(未发生|无|未见|暂无|有可能|可能发生|可能|易发生)(?:明显|实际)?滑[塌坍]', text):
            raise ValueError('否定或预测不能证明实际滑塌，请核查对应灾次与时间')
    if code.startswith('river_relation.'):
        if not re.search(r'[江河溪]|river|stream', text, re.I):
            raise ValueError('须有本坡与河流关系的直接依据，路基外侧或对岸的水库不能证明本坡临河')
        if re.search(r'路基外侧|公路外侧|道路外侧|路对面|道路另一侧|对岸|项目沿线', text) and not re.search(
                r'(本坡|坡脚|坡体|边坡).{0,12}[江河溪]', text):
            raise ValueError('道路另一侧的地物不能证明本坡临河，需引用本坡的关系依据')
    if code == 'rock.joint_set_count' and re.search(r'条[/／]m|每米|条[/／]米', text, re.I) and '组' not in text:
        raise ValueError('节理密度不等于组数，请保留密度单位并核实结构面')
    if code == 'stability.factor' and re.search(r'要求值|应不?[大小高低]于|设计要求|容许值', text):
        if not re.search(r'计算值|计算结果|实际值|实算|计算得', text):
            raise ValueError('现有引文仅支持要求值，请核实计算结果列和要求列，分开引用')


def _check_design(code, raw, text):
    if code not in ('slope_gradient','slope_height_m','slope_length_m','road_grade',
                    'facility_function','facility_dimensions') and not code.startswith('protection_engineering.'):
        return
    if code.startswith('protection_engineering.') or code in ('facility_function','facility_dimensions'):
        _check_installation(raw,text)
    proposal = r'原设计|拟[新扩改]?建|拟设|拟采用|计划建设|拟开挖|建议[增新修设]|设计坡[高度率比]'
    if not re.search(proposal, text):
        return
    actual = r'既有|现有|已有|已建|已实施|实测|实际|调查时|现状|原有|已设|目前|竣工|已完工'
    # Split by evidence of *phase*, not just punctuation. A proposal may
    # include several comma-separated dimensions or precede a measured value.
    parts = re.split(rf'(?={proposal}|{actual})',text)
    for value in raw if isinstance(raw,list) else [raw]:
        marker = re.sub(r'\s+', '', quantities.numeric_text(value))
        nums = _numbers(marker)
        if nums:
            relevant = [part for part in parts if nums.issubset(_numbers(part))]
        else:
            terms = [t for t in re.split('[与及]',marker) if t]
            relevant = [part for part in parts if any(t in part for t in terms)]
        if not any(re.match(actual, part) for part in (relevant or parts)):
            raise ValueError('所引为原设计、拟建或建议。请单列 design_note，实况另引既有或建成证据')


def _check_installation(raw, text):
    """A construction instruction may describe several drains without proving any was built."""
    action = r'(?<!已)(?:设置|布设|增设|修建|新建)(?!有|了|于)'
    drain = r'截排?水沟|排水沟|急流槽|边沟|排水孔|渗沟|盲沟|暗沟|跌水|渗井|排水隧洞|排水设施'
    if not re.search(action+r'.{0,18}?(?:'+drain+r')',text):
        return
    clauses = re.split('[,。;、\n]',text)
    for item in raw if isinstance(raw,list) else [raw]:
        terms = re.split('[与及]',str(item).strip())
        relevant = [c for c in clauses if any(term and term in c for term in terms)]
        if not relevant:
            # Dimensions and category names may not be literal substrings.
            relevant = [c for c in clauses if re.search(drain,c)]
        if (any(re.search(action,c) for c in relevant)
                and not any(re.search(r'已建|已设|已完工|设置有|现场查见|实测|现有|既有|已有|堵塞|损坏|破损|淤积|运行|有(?:梯形|矩形)?(?:'+drain+r')',c)
                            for c in relevant)):
            raise ValueError('设置排水设施的说明未证实建成，请引用实况依据，方案单列 design_note')


def _check_qualifiers(raw, parsed, quotes):
    """A single unambiguous number cannot shed an adjacent qualifier in transit."""
    if not isinstance(parsed, dict) or 'value' not in parsed:
        return
    number = re.search(quantities._NUM, quantities.numeric_text(raw))
    if not number:
        return
    target = Decimal(number[0])
    prefixes = []
    for quote in quotes:
        text = quantities.numeric_text(quote)
        for found in re.finditer(quantities._NUM, text):
            if Decimal(found[0]) == target:
                prefixes.append(re.sub(r'\s+', '', text[:found.start()][-25:]))
    if len(prefixes) != 1:
        return
    prefix = prefixes[0]
    if re.search(r'(约为?|≈)$', prefix) and not parsed.get('about'):
        raise ValueError('引文为近似值，请保留“约”')
    stat = re.search(r'(最大|最小|平均)(?:值|坡高|高度|坡度|坡长|长度|宽度|厚度)?(?:为|约为?|≈)?$', prefix)
    if stat and parsed.get('stat') != stat[1]:
        raise ValueError('请按引文保留统计限定“'+stat[1]+'”')
    for op in sorted(quantities._TESTS, key=len, reverse=True):
        if prefix.endswith(op):
            if parsed.get('op') != quantities._TESTS[op]:
                raise ValueError('请按引文保留上下限或比较符“'+op+'”')
            break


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
        raise ValueError('取值用途无效，方法、引文、附图不能作为边坡实测值')
    return normalize_fact_scope({
        'subject': {'part_raw': _string(row,'scope')},
        'observation_time': _date(_string(row,'time')), 'report_time': _date(report),
        'scenario': {'raw':condition,'code':scenario, 'status':status},
        'role': role,
        **{key:row[key] for key in ('calculation_unit','related_subjects') if key in row},
        **{name: _string(row,name) for name in (
            'stage','scope_kind','topic','mode','method','parameter_kind','measure_kind','symbol')},
        **({'measurement': row['measurement']} if 'measurement' in row else {}),
    }, object_id=slope_id)


def check_scope_quotes(scope, quotes, labels=()):
    """Check literal anchors. Co-occurrence alone does not infer a combination."""
    def normalized(text):
        return ' '.join(unicodedata.normalize('NFKC', text).casefold().split())

    def present(text, quote):
        name = normalized(text)
        if not name:
            return False
        left = r'(?<![a-z0-9])' if name[0].isascii() and name[0].isalnum() else ''
        right = r'(?![a-z0-9])' if name[-1].isascii() and name[-1].isalnum() else ''
        return bool(re.search(left + re.escape(name) + right, quote))

    unit = scope.get('calculation_unit')
    if not unit and not labels:
        return
    texts = [normalized(q) for q in quotes]
    if unit and not any(present(unit,q) for q in texts):
        raise ValueError('计算单元须在本条原文依据中明确出现')
    if labels:
        names = [normalized(label).split('(')[0].strip() for label in labels]
        if len(set(names)) != len(names) or not any(all(present(n,q) for n in names) for q in texts):
            raise ValueError('组合成员须在同一条原文依据中明确列出，不能从不同摘录拼接')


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
    if code == 'facility_dimensions':
        # Prefer the structured axis. When the original column itself is the
        # dimension use it too, even if other dimensions have the same value.
        axis = dimension(_string(row,'field'))
        if axis and not scope.get('parameter_kind') and not scope.get('measure_kind'):
            scope['parameter_kind'] = axis
    if code.startswith(('start_coordinate.', 'end_coordinate.')):
        if re.search('控制点|基准点|水准点|导线点|测站|control[_ -]?point|survey[_ -]?point',
                     str(kind)+scope['subject']['part_raw'],re.I):
            raise ValueError('测量控制点不能填到边坡起终点')
    check_scope(code, scope)
    check_scope_quotes(scope, quotes)
    parsed = fields.normalize_value(spec,raw,unit)
    check_evidence(spec,raw,unit,parsed['normalized_value'],quotes)
    return {'field_code':code, 'raw_value':raw, 'unit':unit, 'item_key':key, 'fact_scope':scope, **parsed}
