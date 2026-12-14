"""Review a document as a table and commit the selected dossiers atomically."""
from collections import defaultdict
import re

from . import attribute_journal, slope_attributes as attrs, slope_identity as identity, slope_library as lib


def _stations(info, label):
    result = dict(info)
    if not {'start_station_m', 'end_station_m'} & result.keys():
        # A shortened end metre is only unambiguous within the same kilometre.
        m = re.search(r'K(\d+)\+(\d{3})[-~～—至](\d{3})(?![\d+])', label, re.I)
        if m and m[2] < m[3]:
            k = int(m[1]) * 1000
            result.update(start_station_m=k+int(m[2]), end_station_m=k+int(m[3]))
    return result


def _plans(db, detail):
    """Shared parents and adjacent assets require a visible, explicit group decision."""
    sources = detail['sources']
    by_id = {s['id']: s for s in sources}
    obj = {s['id']: s['versions'][0]['object'] for s in sources}
    groups = defaultdict(list)
    cache = {}
    for case in detail['document']['slope_groups']:
        groups[case['group_id']].append(case)
    families = defaultdict(list)
    for s in sources:
        families[s['group_id'] or s['id']].append(s)
    for key, cases in groups.items():
        first = by_id[cases[0]['id']]
        observed = identity.source_identity(db, first, cache)
        fields = _stations(observed['attributes'], first['label'])
        units = [families[key]]
        extra = []
        # Some reports put the road, wall and slope under the same hazard as
        # separate roots. Never attach an entire contract by label similarity.
        parent = obj[first['id']].get('parent')
        if parent and all(k in fields for k in ('route_code','start_station_m','end_station_m')):
            siblings = [k for k in groups if obj[groups[k][0]['id']].get('parent') == parent]
            if len(siblings) == 1:
                for other, family in families.items():
                    if other in groups or any(s['slope_id'] != first['slope_id'] for s in family):
                        continue
                    root = by_id.get(other, family[0])
                    if parent not in (obj[root['id']].get('key'), obj[root['id']].get('parent')):
                        continue
                    related = identity.source_identity(db, root, cache)
                    if related['conflicts'] or identity.compare(fields, related['attributes'])[1]:
                        continue
                    if all(fields[k] == related['attributes'].get(k) for k in
                           ('route_code','start_station_m','end_station_m')):
                        units.append(family)
                        extra.extend(s['label'] for s in family)
        yield first, cases, units, extra, observed, fields


def _item(c, labels, compiled, checks, unbound):
    source = c['source']
    raw, field = c['raw_field'], c['field_code']
    reason = attrs.candidate_blocker(c, compiled, checks=checks, allow_unbound=unbound)
    classify = (not field and not c['issues'] and (unbound or c['identity_ready'])
                and c.get('attribute_mapping_status') != 'not_collectable' and bool(source['references']))
    if re.search(r'模拟|试算|假定', str(raw)):
        classify = False
    if classify:
        try:
            classify = all(e['verification'] == 'native_text_match' for e in checks.verify(source))
        except (KeyError, OSError, RuntimeError, ValueError):
            classify = False
    if classify:
        reason = '原文未归类'
    elif reason.startswith('未对应字典字段'):
        reason = '引文无法直接匹配，保留原文'
    return {'candidate_id':c['candidate_id'], 'field_code':field, 'label':c['field_label'],
            'can_classify':classify,
            'original':raw, 'value':c['raw_value'], 'unit':c['unit'], 'blocked':reason,
            'scope':c['reported_scope'].get('scope') or '', 'object':labels[source['binding_id']],
            'references':source['references'], 'source_hash':source['source_hash']}


def _record_item(r, label, specs):
    source = r['source']
    title = specs.get(r['field_code'], {}).get('label_path') or r['field_label']
    return {'record_id':r['record_id'], 'record_revision':r['revision'], 'field_code':r['field_code'],
            'label':title, 'original':(r.get('candidate_reference') or {}).get('raw_field',''),
            'value':r['raw_value'], 'unit':r['unit'], 'object':label, 'blocked':'',
            'scope':r['fact_scope']['subject']['part_raw'], 'source_hash':source.get('source_hash',''),
            'references':source.get('references') or [{'quote':source.get('original_description','')}]}


def _populate(paths, db, row, detail, inputs, checks, snapshot):
    compiled = inputs.compiled
    slope_id = row['slope_id']
    versions, reviews = attrs._stored(db, slope_id) if slope_id else ([], [])
    if slope_id:
        row['version'] = attrs._version(detail, versions, reviews, compiled, attrs._legacy(paths, detail))
    labels = {b['id']:b['label'] for b in detail['sources']}
    members = {bid for unit in row['units'] for bid in unit}
    row['items'] = []
    for c in attrs._candidates(detail, compiled, versions):
        source = c['source']
        if source['binding_id'] not in members or (snapshot and source['snapshot_id'] != snapshot):
            continue
        if c['existing_record_id']:
            continue
        row['items'].append(_item(c, labels, compiled, checks, not slope_id))
    for r in attrs._decorated(versions, reviews):
        if r['collection_kind'] != 'attribute' or not r['is_latest'] or not r['is_effective']:
            continue
        source = r['source']
        if snapshot and (source.get('binding_id') not in members or source.get('snapshot_id') != snapshot):
            continue
        row['items'].append(_record_item(r, labels.get(source.get('binding_id'), '现场记录'), inputs.specs))


def _preview(paths, db, checks, snapshot, slope_id, inputs):
    if bool(snapshot) == bool(slope_id):
        raise ValueError('请选择一份识别资料或一处边坡')
    doc = lib.detail(paths, snapshot_id=snapshot, slope_id=slope_id, db=db, compact=True, inputs=inputs)
    rows = []
    if slope_id:
        slope = doc['slope']
        row = {'id':slope_id, 'name':slope['name'], 'slope_id':slope_id, 'identity':doc['identity']['attributes'],
               'units':[{s['id']:s['revision'] for s in doc['sources']}], 'parts':[], 'extra':[], 'issues':[],
               'source_labels':[], 'evidence':[]}
        _populate(paths, db, row, doc, inputs, checks, '')
        rows.append(row)
        name = slope['name']
    else:
        name = doc['document']['name']
        latest = {}
        for r in db.execute('''SELECT r.binding_id, r.snapshot_id FROM records r JOIN snapshots s
                            ON r.snapshot_id=s.id WHERE r.binding_id IN
                            (SELECT binding_id FROM records WHERE snapshot_id=?) ORDER BY s.created_at, r.rowid''', (snapshot,)):
            latest[r['binding_id']] = r['snapshot_id']
        for first, cases, units, extra, observed, fields in _plans(db, doc):
            members = [s for family in units for s in family]
            owner = first['slope_id'] or ''
            issues = []
            if len({s['slope_id'] for s in members}) > 1:
                issues.append('同组对象已分别关联，请返回识别资料确认归属')
            if any(latest.get(s['id']) != snapshot for s in members):
                issues.append('已有更新的识别资料，请从最新版本入库')
            if owner and any(not s['identity_ready'] for s in members):
                issues.append('已有归属发生变化，请先核对边坡位置')
            matches = []
            if not owner:
                issues.extend(observed['conflicts'])
                matches = identity.proposals(db, {**observed, 'label':first['label'], 'attributes':fields})
                if any(p['rank'] >= 60 and not p['conflicts'] for p in matches):
                    issues.append('已有相似档案，请先核对归属，避免重复建档')
            detail = (lib.detail(paths, slope_id=owner, db=db, compact=True, inputs=inputs) if owner else {'sources':members})
            profile = detail.get('identity') or {}
            row = {'id':first['id'], 'slope_id':owner, 'issues':issues,
                   'side_conflict': observed['side_conflict'],
                   'matches': [{k:m[k] for k in ('name','position_status','reasons','conflicts')} for m in matches],
                   'identity':profile.get('attributes',fields), 'name':profile.get('name',''),
                   'parts':[g['label'] for g in cases], 'extra':extra,
                   'source_labels':[s['label'] for s in members],
                   'evidence':[e for field in observed['evidence'] for e in field.get('evidence',[])],
                   'source_hash':first['source_hash'],
                   'units':[{s['id']:s['revision'] for s in family} for family in units]}
            _populate(paths, db, row, detail, inputs, checks, snapshot)
            rows.append(row)
    fields = [{'code':f['code'], 'label':f['label_path'], 'section':f['section_label'],
               'repeat':bool(f['repeat_path']), 'unit':f.get('unit',''),
               'shared':bool(snapshot and f['code'] in attrs.SHARED_FIELD_CODES)}
              for f in inputs.compiled['fields'] if f['selectable']]
    return {'name':name, 'rows':rows, 'snapshot_id':snapshot, 'slope_id':slope_id, 'fields':fields,
            'version':lib.digest([snapshot, slope_id, rows, inputs.compiled['fingerprint']])}


def preview(paths, *, snapshot='', slope_id=''):
    with lib.database(paths) as db, attrs.PdfChecks(paths, db=db) as checks:
        return _preview(paths, db, checks, snapshot, slope_id, lib.DetailInputs(db, paths))


def _write_row(paths, db, checks, source, submitted, review, inputs, snapshot, operation):
    if source['issues']:
        raise ValueError('；'.join(source['issues']))
    owner = source['slope_id']
    new = not owner
    if new:
        if (source['extra'] or len(source['parts']) > 1) and submitted.get('confirm_parts') is not True:
            raise ValueError('请核对同一工点下的部位及附属对象')
        fields = identity.validate_attributes(submitted.get('identity'))
        if not fields.get('route_code') or not {'start_station_m','end_station_m'} <= fields.keys():
            raise ValueError('请填全路线和起止桩号，或返回识别资料单独处理归属')
        if any(k not in fields for k in source['identity']):
            raise ValueError('原件已有的位置信息不能直接清空，请返回识别资料确认归属')
        if (identity.compare(source['identity'], fields)[1] or any(
                k in source['identity'] and source['identity'][k] != fields[k]
                for k in ('start_station_m', 'end_station_m'))):
            raise identity.IdentityConflict('与来源位置不一致，请回识别资料单独确认归属并记录原因')
        name = submitted.get('name')
        if not isinstance(name, str) or not name.strip():
            raise ValueError('请填写边坡名称')
        for index, unit in enumerate(source['units']):
            key = next(iter(unit)) if index else source['id']
            owner = lib.bind_in_transaction(db, paths, {**review, 'binding_id':key,
                'revision':unit[key], 'name':name, 'identity':fields, 'slope_id':owner, 'target_revision':1},
                members=unit, inputs=inputs)
    items = submitted.get('items', [])
    shared = submitted.get('shared', [])
    if not isinstance(shared, list) or shared and not snapshot:
        raise ValueError('请从原报告选择路段公共信息')
    if not isinstance(items, list) or (not items and not new and not shared):
        raise ValueError('请选择准备入库或修改的属性')
    count = 0
    if items or shared:
        detail = lib.detail(paths, slope_id=owner, db=db, compact=True, inputs=inputs)
    if items:
        allowed = {r.get('candidate_id') or r.get('record_id'):r for r in source['items']}
        for item in items:
            key = (item.get('candidate_id') or item.get('record_id')) if isinstance(item, dict) else None
            row = allowed.get(key) if isinstance(key, str) else None
            if not row or (row['blocked'] and not row.get('can_classify')):
                raise ValueError('本次选择包含其他边坡、未匹配或不可采用的属性')
            keys = {'candidate_id','record_id','record_revision','raw_value','unit'}
            if row.get('can_classify'):
                spec = inputs.specs.get(item.get('field_code')) if isinstance(item.get('field_code'), str) else None
                if not spec or not spec['selectable']:
                    raise ValueError('请为选中的原文指定档案属性')
                keys.update(('field_code','item_key','part_note'))
            if set(item) - keys:
                raise ValueError('请在档案中单独编辑此属性')
        result = attrs.batch_adopt_in_transaction(db, paths,
            {**review, 'slope_id':owner, 'version':source.get('version'), 'items':items},
            detail, new_binding=new, checks=checks, operation=operation)
        count = result['adopted_count']
    if shared:
        entries = []
        for item in shared:
            if not isinstance(item, dict) or set(item) != {'field_code','raw_value','physical_page','quote'}:
                raise ValueError('路段公共信息需指定字段、原值、页码和原文')
            entries.append({**item, 'binding_id':source['id'], 'snapshot_id':snapshot})
        count += attrs.append_shared_in_transaction(db, paths, detail, entries, review['actor'], review['reason'], checks)
    return {'id':source['id'], 'slope_id':owner, 'new':new, 'adopted_count':count}


def commit(paths, body):
    if not isinstance(body, dict) or not isinstance(body.get('rows'), list) or not body['rows']:
        raise ValueError('请选择要保存的边坡')
    actor, reason = identity.reviewer(body)
    operation = attribute_journal.operation_id()
    review = dict(actor=actor, reason=reason, confirmed=True)
    with lib.database(paths) as db, attrs.PdfChecks(paths, db=db) as checks:
        db.execute('BEGIN IMMEDIATE')
        inputs = lib.DetailInputs(db, paths)
        current = _preview(paths, db, checks, body.get('snapshot_id',''), body.get('slope_id',''), inputs)
        if current['version'] != body.get('version'):
            raise attrs.AttributeConflict('资料或已采用记录已变化，请刷新后再核对。本次没有写入。')
        known = {r['id']:r for r in current['rows']}
        result = []
        for item in body['rows']:
            row = known.pop(item.get('id'), None) if isinstance(item, dict) else None
            if not row:
                raise ValueError('包含重复或不属于本次资料的边坡')
            try:
                result.append(_write_row(paths, db, checks, row, item, review, inputs, current['snapshot_id'], operation))
            except (ValueError, KeyError) as exc:
                label = row['name'] or row['parts'][0]
                raise type(exc)(f'{label}，{exc}。本次整批未写入。') from exc
    return {'rows':result, 'created':sum(r['new'] for r in result),
            'adopted_count':sum(r['adopted_count'] for r in result)}
