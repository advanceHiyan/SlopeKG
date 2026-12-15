"""Project reviewed claims into one importable, document-local form.

Claims retain the reading and review history. Business values are checked by
the same cell contract as the form and acquire a master identity only there.
"""
from ..library import attribute_contract, recognition_cells
from ..models.model_client import content_hash
from ..visual_scan.visual_evidence import literal_supported
from .document_contract import normalized, _value_sources


def _object_id(*parts):
    return 'doc_' + content_hash(list(parts))[:24]


def _owner(row, groups):
    """The group is an index. A literal source anchor must also exist."""
    kind = row.get('subject_type')
    if kind not in {'slope', 'part', 'body', 'section', 'plane', 'facility', 'material', 'control_point'}:
        raise ValueError('请确认这是具体边坡或其所属对象，不能从组名推断')
    subject, parent = row['subject'].strip(), row['parent_subject'].strip()
    if not subject or (kind == 'slope' and parent) or (kind != 'slope' and not parent):
        raise ValueError('边坡和局部对象须分清，局部对象应保留所属边坡及其引文')
    name = parent or subject
    refs = row['parent_evidence'] if parent else row['evidence']
    if not any(literal_supported(name, ref['quote']) for ref in refs):
        raise ValueError('所属边坡缺少原文定位')
    if parent and not any(literal_supported(subject,r['quote']) for r in row['evidence']+refs):
        raise ValueError('局部对象缺少名称或编号的原文定位')
    options = {gid for gid in row['group_ids'] if gid in groups and groups[gid]['kind']=='object'
               and normalized(name) in {normalized(groups[gid]['name']),
                   *(normalized(a) for a in (groups[gid].get('aliases') or []) if isinstance(a,str))}}
    key = row.get('owner_group_id')
    if not key and len(options) == 1:
        key = next(iter(options))
    if key not in options:
        raise ValueError('未明确对应到本组中有原文依据的边坡，不能分给相邻对象')
    group = groups[key]
    anchors = [r for r in refs if r['block_id'] in group['source_block_ids'] and literal_supported(name,r['quote'])]
    if not anchors:
        raise ValueError('所属边坡引文不在本组的资料范围内')
    scope = {block for gid in row['group_ids'] for block in groups[gid]['source_block_ids']}
    if any(r['block_id'] not in scope for r in row['evidence']):
        raise ValueError('引文跨到未标明的资料组，不能自动归属')
    if any(r['block_id'] not in group['source_block_ids'] for r in _value_sources(row)):
        raise ValueError('取值原文不在所属边坡资料组内，须先核对跨组归属')
    root = _object_id(row['document_id'], key, normalized(name))
    objects = [{'id':root, 'name':name, 'type':'slope', 'document_id':row['document_id'],
                'source':{**anchors[0], 'physical_page':anchors[0]['page']}}]
    if parent:
        objects.append({'id':_object_id(root,kind,normalized(subject)), 'name':subject, 'type':kind,
                        'parent_object':root, 'document_id':row['document_id']})
    return objects


def _references(row):
    result, seen = [], set()
    for ref in [*_value_sources(row), *row['evidence'], *row.get('parent_evidence',[])]:
        key = (ref['block_id'],ref['quote'])
        if key in seen:
            continue
        seen.add(key)
        result.append({**ref, 'physical_page':ref['page'], 'document_id':row['document_id']})
    return result


def _validate(row, spec, owner):
    if row['kind'] != 'fact':
        raise ValueError('关系留作资料记录，不能当作属性值')
    if spec['identity'] and row.get('parent_object'):
        raise ValueError('子对象身份不能替代边坡身份')
    if row['subject_type']=='control_point':
        raise ValueError('测量控制点资料应保留原文，不能当作坡体属性')
    if not 1 <= len(row['evidence']) <= 50:
        raise ValueError('请核对该值的原页引文数量')
    quotes = [ref['quote'] for ref in row['evidence']]
    if any(len(q)>20000 for q in quotes):
        raise ValueError('原文引句过长，请按原页位置分别核对')
    for key, label in [('symbol','符号'),('mode','方法或模式'),('condition','工况'),('item_key','明细标识')]:
        if row.get(key) and not any(literal_supported(row[key],q) for q in quotes):
            raise ValueError(label+'须有原文依据')
    recognition_cells.cell(row, spec, slope_id=owner, quotes=quotes, kind=row['subject_type'])


def project(doc, compiled):
    """Only reviewed, validated rows reach the form as candidates, never adopted values."""
    groups = {g['id']:g for g in doc['groups']}
    fields = {f['code']:f for f in compiled['fields']}
    objects = {}
    for row in doc['facts']:
        row.update(attribute_contract.recognition_metadata(row, compiled))
        checked = row['reading_status'] = row['status']
        status = row['attribute_mapping_status']
        row['evidence'] = _references(row)
        row['object'] = _object_id(doc['id'],'unresolved',row['subject_key'])
        row['parent_object'] = ''
        row['status'] = 'rejected' if checked=='rejected' else 'pending'
        try:
            if status == 'source':
                if checked in ('source_aligned','model_supported') and not row['quality_issues']:
                    row['status'] = 'source'
                continue
            owner = _owner(row, groups)
            row['object'] = owner[-1]['id']
            row['parent_object'] = owner[-1].get('parent_object','')
            if row['parent_object']:
                # _owner verified both the child and its parent against this source.
                row.setdefault('scope_kind','local')
            if checked == 'rejected':
                continue
            if row['quality_issues'] or checked not in ('source_aligned','model_supported'):
                raise ValueError('原文、范围或归属仍有疑点，待核对')
            if 'cross_group_audit' not in doc:
                raise ValueError('尚未完成跨组归属检查')
            if status=='gap' and not row.get('gap_reason','').strip():
                raise ValueError('表内缺项须说明原文已有而表中没有的属性')
            if status not in ('mapped','gap'):
                raise ValueError('完整字段编码无效或有冲突，请核对属性表')
            objects.update((obj['id'],obj) for obj in owner)
            if status=='gap':
                row['status'] = 'gap'
                continue
            _validate(row, fields[row['attribute_code']], owner[0]['id'])
            row['status'] = 'ok'
        except ValueError as exc:
            row['quality_issues'] = list(dict.fromkeys([*row['quality_issues'], str(exc)]))
        finally:
            if row['object'] not in objects:
                objects[row['object']] = {'id':row['object'],'name':row['subject'] or '资料原文',
                    'type':'document' if status=='source' else 'unresolved', 'document_id':doc['id']}
    doc['objects'] = list(objects.values())
    doc['relations'] = [f for f in doc['facts'] if f['kind']=='relation']
    if any(f['status']=='pending' for f in doc['facts']) and doc['status']=='completed':
        doc['status']='partial'
