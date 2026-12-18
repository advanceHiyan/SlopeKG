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
from ..library.fact_scope import normalize_fact_scope
from ..library.source_groups import slope_kind


# Delivery tools and the final verifier use one set of required fields.
FACT_KEYS = ('id', 'document_id', 'object', 'parent_object', 'field', 'value', 'unit',
             'condition', 'role', 'evidence', 'status', 'uncertainty')
CELL_KEYS = ('field_code', 'item_key', 'scope', 'scope_kind', 'time', 'stage', 'scenario')
DELIVERY_SHAPE = {
    'facts': FACT_KEYS + CELL_KEYS,
    'optional_facts': ('mode', 'calculation_unit', 'related_subjects', 'parameter_kind'),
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
            'condition', 'scenario', 'time', 'role', 'method', 'mode', 'calculation_unit', 'symbol', 'topic',
            'parameter_kind', 'measure_kind', 'measurement', 'field', 'unit', 'value')
    values = [row.get(k, '') for k in keys]
    values.append(sorted(row.get('related_subjects', [])))
    axes = json.dumps(values, ensure_ascii=False, sort_keys=True)
    return axes, tuple(sorted((e['physical_page'], _text(e['quote']), _text(e['locator']))
                              for e in evidence(row)))


def check_calculation_scope(row, objects, quotes):
    """Validate the source IDs before any conversion to dossier subject IDs."""
    from ..library.recognition_cells import check_scope_quotes, owner_chain

    stability = row.get('field_code') in ('stability.factor', 'stability.conclusion', 'stability.requirement')
    if stability and row['status'] == 'ok' and row['scope_kind'] == 'whole':
        text = '\n'.join(_text(q) for q in quotes)
        if (re.search(r'(?:单个|单一|单体|单块)(?:危岩|岩块|块体|滑块|危石)', text)
                and not re.search(r'整坡|全坡|边坡整体|整体边坡|坡体整体|整段边坡', text)):
            raise ValueError('引文仅说明单体计算，不能填为整坡。请挂到原文所指局部对象，整坡结果另引依据')
    supplied = {k: row[k] for k in DELIVERY_SHAPE['optional_facts'] if k in row}
    if not supplied:
        return
    unit = supplied.get('calculation_unit', '')
    if not isinstance(unit, str):
        raise ValueError('calculation_unit 须为原文中的简短文字，无依据时省略')
    if '\n' in unit or '\r' in unit:
        raise ValueError('计算单元须为单行原文')
    scope = normalize_fact_scope(supplied, object_id=row['object'])
    labels = []
    if members := scope.get('related_subjects'):
        slope = owner_chain(row, objects)[0]['id']
        for key in members:
            obj = objects.get(key)
            if not obj or key == row['object'] or key not in row['related_subjects']:
                raise ValueError(f'组合成员 {key} 必须引用本件其他局部对象的原始 id')
            path = owner_chain({'object': key, 'document_id': row['document_id'],
                                'parent_object': obj.get('parent_object', '')}, objects)
            if len(path) < 2 or path[0]['id'] != slope:
                raise ValueError(f'组合成员 {key} 须与事实属于同一边坡，不能引用整坡或其他工点')
            labels.append(obj['name'])
    # Check the cited IDs and anchors. The meaning of the relation belongs
    # to the source review, not a keyword test on the wording of the excerpt.
    check_scope_quotes(scope, quotes, labels)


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


def delivery_counts(facts):
    """One disposition per original row. Validity and design totals are subtotals."""
    counts = dict.fromkeys(('filled','source_notes','field_gaps','already_filled',
                            'field_conflicts','quarantined_facts','design_notes'), 0)
    unresolved = Counter()
    for row in facts:
        if row.get('validation_status') == 'quarantined' or row.get('validation_errors'):
            counts['quarantined_facts'] += 1
        elif row.get('covered_by'):
            counts['already_filled'] += 1
        elif row.get('field_code') == fields.SOURCE_ONLY:
            counts['source_notes'] += 1
        elif row.get('field_code') == fields.FORM_GAP:
            counts['field_gaps'] += 1
        elif row.get('attribute_mapping_status') != 'mapped':
            unresolved['unmapped'] += 1
        elif row.get('status') == 'ok':
            counts['filled'] += 1
            counts['design_notes'] += row.get('field_code') == 'design_note'
        elif row.get('status') == 'conflict':
            counts['field_conflicts'] += 1
        else:
            unresolved[str(row.get('status') or 'unclear')] += 1
    return dict(counts, facts=len(facts), valid_facts=len(facts)-counts['quarantined_facts'],
                unresolved=dict(unresolved))


def review(objects, facts, specs, issue):
    """Report counts by actual worksite. Keep references and ambiguities separate."""
    roots = _worksites(objects)
    sites = {key: Counter() for key in dict.fromkeys(roots.values())}
    labels = _labels(specs)
    other, filled = [], {}
    review_facts = defaultdict(list)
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
        if row['field_code'].startswith('stability.'):
            sites[root][row['field_code']] += 1
        if row.get('related_subjects'):
            sites[root]['combinations'] += 1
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
            # Return the precise row to the original reader. Do not override
            # its status by looking for words in the uncertainty explanation.
            review_facts[root].append({k:row[k] for k in ('id','object','field_code','status')})
    return [{'document_id': objects[key]['document_id'], 'object': key,
             'name': objects[key].get('name', ''), **counts,
             **({'review_facts':review_facts[key]} if review_facts[key] else {})}
            for key, counts in sites.items()]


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
