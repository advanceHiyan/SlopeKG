"""Cross-row checks for a completed smart-recognition draft.

No field assignment is inferred from a label. Deterministic conflicts go back
to the same model session, with the original row id and the pages to inspect.
"""
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import unicodedata

from ..library import attribute_contract as fields
from ..library.source_groups import slope_kind


# Delivery tools and the final verifier use one set of required fields.
FACT_KEYS = ('id', 'document_id', 'object', 'parent_object', 'field', 'value', 'unit',
             'condition', 'role', 'evidence', 'status', 'uncertainty')
CELL_KEYS = ('field_code', 'item_key', 'scope', 'scope_kind', 'time', 'stage', 'scenario')
DELIVERY_SHAPE = {
    'facts': FACT_KEYS + CELL_KEYS,
    'forbidden_facts': ('fact_id', 'entity_id', 'object_id', 'subject', 'parent_subject', 'attribute_code',
                        'attribute_mapping_status', 'classification_candidates'),
    'objects': ('id', 'document_id', 'name', 'type', 'source'),
    'roles': ('observed', 'design', 'computed', 'requirement', 'judgement', 'citation', 'method', 'figure', 'meta'),
    'statuses': ('ok', 'conflict', 'unclear', 'partial', 'inferred'),
}


def evidence(row):
    refs = row['evidence']
    return refs if isinstance(refs, list) else [refs]


def _text(value):
    return ''.join(unicodedata.normalize('NFKC', str(value)).split()).casefold()


def _origin(row):
    # Do not suppress a second parameter with the same numeric value. Even a
    # different table cell or an unproven subject stays independently visible.
    keys = ('document_id', 'object', 'item_key', 'scope', 'scope_kind', 'stage',
            'condition', 'scenario', 'time', 'role', 'method', 'mode', 'symbol', 'topic',
            'parameter_kind', 'measure_kind', 'measurement', 'field', 'unit', 'value')
    axes = json.dumps([row.get(k, '') for k in keys], ensure_ascii=False, sort_keys=True)
    return axes, tuple(sorted((e['physical_page'], _text(e['quote']), _text(e['locator']))
                              for e in evidence(row)))


def dictionary_read(workspace, calls):
    """Check actual dictionary read ranges, including multiple partial reads."""
    file = workspace / 'attribute-dictionary.txt'
    lines = (file.read_text(encoding='utf-8-sig').rstrip('\n') or ' ').split('\n')
    missing = set(range(1, len(lines)+1))
    for event in calls:
        if not isinstance(event, dict) or event.get('tool') != 'read_text' or event.get('status') != 'ok':
            continue
        args = event.get('args')
        if not isinstance(args, dict) or not isinstance(args.get('path'), str):
            continue
        try:
            if (workspace / Path(args['path'])).resolve() != file.resolve():
                continue
        except (OSError, ValueError, RuntimeError):
            continue
        start, count = args.get('start_line', 1), args.get('line_count', 200)
        if type(start) is int and start > 0 and type(count) is int and 1 <= count <= 400:
            missing.difference_update(range(start, start+count))
    return min(missing) if missing else None


def _worksites(objects):
    roots = {}
    for key, source in objects.items():
        obj, seen = source, set()
        while obj and obj['id'] not in seen and not obj['validation_errors']:
            seen.add(obj['id'])
            if slope_kind(obj.get('type')):
                roots[key] = obj['id']
                break
            obj = objects.get(obj.get('parent_object'))
    return roots


def _labels(specs):
    choices = defaultdict(set)
    for key, spec in specs.items():
        if spec['selectable']:
            for label in (key, spec.get('label_path'), spec.get('label')):
                if label:
                    choices[_text(label)].add(key)
    return {k: next(iter(codes)) for k, codes in choices.items() if len(codes) == 1}


def _missed_field(row, labels, specs):
    """Suggest only unambiguous typed cells; never guess a scope or fill a value."""
    code = labels.get(_text(row.get('field')))
    if not code or not row.get('object') or row.get('role') not in ('observed', 'computed', 'judgement'):
        return
    spec = specs[code]
    if spec.get('data_type') not in {'number', 'integer', 'enum', 'boolean', 'array<enum>'}:
        return
    try:
        fields.normalize_value(spec, row['value'], row.get('unit') or '')
    except (TypeError, KeyError, ValueError):
        return
    return code


def review(objects, facts, specs, issue):
    """Report counts by actual worksite. Keep references and ambiguities separate."""
    roots = _worksites(objects)
    sites = {key: Counter() for key in dict.fromkeys(roots.values())}
    labels = _labels(specs)
    other, filled = [], {}
    for row in facts:
        if row['validation_errors'] or row['status'] != 'ok':
            continue
        root = roots.get(row['object'])
        if not root:
            continue
        if row['attribute_mapping_status'] != 'mapped':
            other.append((root,row))
            continue
        filled[_origin(row)] = row['id']
        sites[root]['design' if row['field_code'] == 'design_note' else 'filled'] += 1
    for root, row in other:
        status = row['attribute_mapping_status']
        if status == 'gap' and (existing := filled.get(_origin(row))):
            # Same object, value, field, context and supporting text. Keep the
            # original immutable JSONL; expose just one filled item, no false gap.
            row.update(covered_by=existing, original_field_code=row['field_code'],
                       field_code=fields.SOURCE_ONLY, attribute_mapping_status='source')
            sites[root]['already_filled'] += 1
            continue
        if status in ('source', 'gap') and (candidate := _missed_field(row, labels, specs)):
            pages = sorted({e['physical_page'] for e in evidence(row)})
            issue(f"{row['id']} 原页 {pages} 的{row['field']}与可用栏 {candidate} 同名同型。"
                  "请核对对象、时期和用途后填表。若仅为背景、对侧或方案，应写清真实含义和适用范围。",
                  'facts.jsonl', code='form_cell', row=row, line=row['source_line'])
            row['validation_status'] = 'quarantined'
            continue
        sites[root][status] += 1
    for row in facts:
        root = roots.get(row.get('object')) if isinstance(row.get('object'), str) else None
        if root and row['validation_errors']:
            sites[root]['invalid'] += 1
        elif root and row.get('status') != 'ok':
            sites[root]['uncertain'] += 1
    return [{'document_id': objects[key]['document_id'], 'object': key,
             'name': objects[key].get('name', ''), **counts} for key, counts in sites.items()]


def object_pages(obj):
    """An object can be identified by a summary table and several section pages."""
    refs = obj.get('source')
    refs = refs if isinstance(refs, list) else [refs]
    for ref in refs:
        if not isinstance(ref, dict):
            yield None, None
            continue
        pages = ref.get('physical_pages', [])
        if not isinstance(pages, list):
            yield None, None
            continue
        if 'physical_page' in ref:
            pages = [ref['physical_page'], *pages]
        for page in pages or [None]:
            yield ref, page


def check_worksite(obj, expected):
    """Validate source ownership. A relation cannot import a second PDF's facts."""
    if any(not isinstance(obj.get(key), str) or not obj[key].strip() for key in ('name', 'type')):
        raise ValueError('对象须有明确类型和名称')
    doc = obj.get('document_id')
    origins = list(object_pages(obj))
    if not origins or any(not ref or ref.get('document_id', doc) != doc
            or type(page) is not int or (doc, page) not in expected
            or not isinstance(ref.get('locator'), str) or not ref['locator'].strip()
            for ref, page in origins):
        raise ValueError('对象须有本件所选物理页 source.physical_page 和 source.locator')
    if slope_kind(obj['type']) and re.match(r'^(?:纯)?拟(?:建|开挖|设)(?:左侧|右侧)?(?:边坡|路堑|坡)', _text(obj['name'])):
        raise ValueError('纯拟建坡用 proposed_slope，不建现实档案。有现状依据请准确标出实际工点')
