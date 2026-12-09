"""Compile the business dictionary for collection, never for risk inference.

Original wording survives every normalization attempt. Dictionary status describes
classification maturity; it is not a blanket instruction to discard observations.
"""
from copy import deepcopy
from pathlib import Path
import hashlib
import json
import math

from ..config import ATTRIBUTE_DICTIONARY_FILE


CONTRACT_VERSION = 'slope-attributes/1'


def _encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def compile_dictionary(dictionary):
    fields = []

    def visit(spec, section, prefix='', labels=(), repeat_path='', inherited_status=''):
        local = spec['code']
        code = local if not prefix or local.startswith(prefix + '.') else prefix + '.' + local
        label = spec.get('label_zh', local)
        labels = (*labels, label)
        dtype = spec.get('data_type', 'string')
        status = 'PROPOSED_EXTENSION' if inherited_status == 'PROPOSED_EXTENSION' else spec.get('status', inherited_status)
        children = spec.get('fields') or spec.get('item_fields')
        if children:
            repeat = code if dtype.startswith('array<') else repeat_path
            for child in children:
                visit(child, section, code, labels, repeat, status)
            return
        # Collection follows the nature of the data. A proposal or unsettled
        # classification remains collectable as literal source wording.
        kind = 'attachment' if 'file_ref' in dtype else 'external_reference' if 'uri' in dtype else 'attribute'
        fields.append({
            'code': code, 'label': label, 'label_path': ' / '.join(labels),
            'section': section['code'], 'section_label': section.get('label_zh', section['code']),
            'data_type': dtype, 'unit': spec.get('unit', ''),
            'enum': deepcopy(spec.get('enum', [])), 'repeat_path': repeat_path,
            'status': status or 'DEFINED', 'collection_kind': kind,
            'selectable': kind == 'attribute',
            'normalization_status': ('pending_definition' if status in {
                'DEFERRED_TAXONOMY', 'TODO_DEFINE_FORMAT', 'TODO_CONFIRM_ENUM', 'PROPOSED_EXTENSION'} else 'defined'),
            'note': spec.get('note', ''), 'condition': spec.get('condition', ''),
            'previous_code': spec.get('previous_code', ''),
        })

    for section in dictionary.get('sections', []):
        for spec in section.get('fields', []):
            visit(spec, section)
    if len({f['code'] for f in fields}) != len(fields):
        raise ValueError('属性字典含重复完整编码')
    return {'version': CONTRACT_VERSION, 'dictionary_version': dictionary.get('schema_version', ''),
            'fingerprint': hashlib.sha256(_encoded(dictionary).encode()).hexdigest(),
            'fields': fields,
            'policy': '保存原文候选；核对后采用；字段成熟度或分类待定不阻止原文采集，不据此批准分类；附件及外部引用另行登记'}


def contract(paths=None):
    path = Path(paths.attribute_dictionary_file) if paths else ATTRIBUTE_DICTIONARY_FILE
    # Isolated test workspaces may intentionally omit a local dictionary copy.
    if not path.is_file():
        path = ATTRIBUTE_DICTIONARY_FILE
    return compile_dictionary(json.loads(path.read_text(encoding='utf-8')))


def recognition_contract(paths=None):
    compiled = contract(paths)
    keys = ('code', 'label', 'label_path', 'data_type', 'unit', 'enum', 'repeat_path', 'collection_kind',
            'selectable', 'normalization_status', 'note', 'condition', 'previous_code')
    return {k: compiled[k] for k in ('version', 'dictionary_version', 'fingerprint')} | {
        'fields': [{k: field[k] for k in keys} for field in compiled['fields']],
        'policy': compiled['policy']}


def recognition_prompt(compiled=None, paths=None):
    """Compact, lossless field descriptions for bounded reading-group prompts."""
    compiled = compiled or recognition_contract(paths)
    lines = ['属性采集字典 ' + compiled['version'],
             'field_code 字段使用下列完整编码或空字符串；field 保留原文称呼。不匹配仍保存自由事实，不强行归类。',
             '原值、单位、对象、部位、时期、工况、否定与重复记录关联分别保留。待分类/待格式仍采集原文，不造枚举、等级或频率。',
             '这是原文分类候选，不是待填问卷；不因列出某项就另造“是/有”，不因未提到就填“否/无”。编码存在不等于含义已核实。',
             '标记为不采集属性的项目按附件或外部引用分流，不从图片生成病害事实，不启动实时监测。']
    for field in compiled['fields']:
        parts = [field['code'], field['label_path'], field['data_type']]
        if not field['selectable']:
            parts.append('不采集属性:' + field['collection_kind'])
        if field['normalization_status'] != 'defined':
            parts.append('规范化待定，保留原文')
        for key, label in (('unit', '单位'), ('repeat_path', '重复组'), ('enum', '可选原文'), ('note', '说明'), ('condition', '条件')):
            if field.get(key):
                value = field[key]
                parts.append(label + ':' + ('、'.join(map(str, value)) if isinstance(value, list) else str(value)))
        lines.append(' | '.join(parts))
    return '\n'.join(lines)


def resolve_field(value, compiled=None):
    """Only an unambiguous exact code/label is a mapping; retain all other facts."""
    if not isinstance(value, str) or not value.strip():
        return None
    value = value.strip()
    rows = (compiled or contract())['fields']
    exact = [f for f in rows if f['code'] == value]
    if exact:
        return deepcopy(exact[0])
    matches = [f for f in rows if value in (f.get('label'), f.get('label_path'), f.get('previous_code'))]
    return deepcopy(matches[0]) if len(matches) == 1 else None


def recognition_metadata(row, compiled=None):
    """Code eligibility only, never semantic approval or source verification."""
    compiled = compiled or contract()
    candidates = row.get('classification_candidates')
    candidates = candidates if isinstance(candidates, list) else []
    issues = row.get('quality_issues')
    issues = issues if isinstance(issues, list) else []
    alternatives = {c.get('field_code') for c in candidates
                    if isinstance(c, dict) and isinstance(c.get('field_code'), str) and c['field_code']}
    if (len(alternatives) > 1 or row.get('attribute_mapping_review') == 'conflict'
            or 'attribute_mapping_conflict' in issues):
        return {'attribute_mapping_status': 'unmapped', 'attribute_code': None,
                'attribute_mapping_review': 'conflict', 'attribute_mapping_basis': 'conflicting_candidates'}
    supplied = row.get('field_code')
    if supplied:
        spec = next((f for f in compiled['fields'] if f['code'] == supplied), None)
    else:
        spec = resolve_field(row.get('field') or row.get('property_code') or row.get('property'), compiled)
    return {'attribute_mapping_status': ('unmapped' if not spec else 'mapped' if spec['selectable'] else 'not_collectable'),
            'attribute_code': spec['code'] if spec else None,
            'attribute_mapping_review': 'pending' if spec and spec['selectable'] else 'not_applicable',
            'attribute_mapping_basis': ('supplied_code' if supplied else 'exact_label') if spec else 'unresolved'}


def normalize_value(spec, raw_value):
    """Offer lossless typed values only. Never infer a category, unit, or rate."""
    try:
        encoded = _encoded(raw_value)
    except (TypeError, ValueError):
        raise ValueError('属性原值必须是有限数值或有效 JSON 值') from None
    if len(encoded) > 40000 or raw_value == '' or raw_value is None:
        raise ValueError('请保留有效长度的属性原文；未知请明确填写“未知”')
    if spec['normalization_status'] != 'defined':
        return {'normalized_value': None, 'normalization_status': 'pending_definition'}
    dtype = spec['data_type']
    valid = False
    if dtype == 'string':
        valid = isinstance(raw_value, str)
    elif dtype in ('number', 'integer'):
        valid = type(raw_value) in (int, float) and math.isfinite(raw_value)
        valid = valid and (dtype != 'integer' or int(raw_value) == raw_value)
    elif dtype == 'boolean':
        valid = type(raw_value) is bool
    elif dtype == 'enum':
        valid = raw_value in spec.get('enum', [])
    elif dtype in ('array<string>', 'array<enum>'):
        valid = isinstance(raw_value, list) and all(isinstance(v, str) for v in raw_value)
        valid = valid and (dtype != 'array<enum>' or all(v in spec.get('enum', []) for v in raw_value))
    # Dates are retained as raw wording: observed date and report date have their
    # own provenance-aware validators, rather than being guessed from any field.
    return {'normalized_value': deepcopy(raw_value) if valid else None,
            'normalization_status': 'exact' if valid else 'raw_only'}
