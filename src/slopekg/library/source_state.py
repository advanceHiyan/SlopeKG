"""User-facing source state: saving, assigning and adopting are distinct actions."""
from collections import defaultdict
from .reference_index import ReferenceIndex
from .source_groups import group_counts, slope_groups


TABLES = ('snapshots', 'records', 'bindings', 'slopes', 'history', 'attribute_records')


def from_database(db):
    from .attribute_journal import reference_rows
    return describe({name: reference_rows(db) if name == 'attribute_records' else
                     [dict(r) for r in db.execute('SELECT * FROM '+name)] for name in TABLES})


def describe(tables):
    index = ReferenceIndex()
    records = defaultdict(list)
    for row in tables.get('records', []): records[row['snapshot_id']].append(row)
    bindings = {r['id']:r for r in tables.get('bindings', [])}
    slopes = {r['id']:r['name'] for r in tables.get('slopes', [])}
    reviewed = {r['binding_id'] for r in tables.get('history', [])}
    adopted = defaultdict(set)
    adopted_bindings = defaultdict(set)
    by_binding = {r['binding_id']: r for rows in records.values() for r in rows}
    for row in tables.get('attribute_records', []):
        data = index.payload(row)
        if data.get('collection_kind', 'attribute') != 'attribute':
            continue
        if data['status'] != 'adopted':
            continue
        # A quote, a change-log entry or a PDF hash is not a source reference.
        for source in [data.get('source'), *data.get('supporting_sources', [])]:
            if not isinstance(source, dict) or source.get('kind') != 'document_excerpt':
                continue
            sid, bid = source.get('snapshot_id'), source.get('binding_id')
            record, owner = by_binding.get(bid), bindings.get(bid)
            if (not record or record['snapshot_id'] != sid or not owner or not owner.get('slope_id')
                    or owner['slope_id'] != row['slope_id']
                    or source.get('source_hash') != owner['source_hash']
                    or source.get('binding_revision') != owner['revision']
                    or source.get('source_record_id') != record['id']):
                continue
            adopted[sid].add((row['record_id'], row['revision']))
            adopted_bindings[(sid, bid)].add(row['record_id'])
    result = {}
    for snap in tables.get('snapshots', []):
        sid = snap['id']; data = index.payload(snap); rows = records[sid]
        owners = [bindings[r['binding_id']] for r in rows if r['binding_id'] in bindings]
        linked = {b['slope_id'] for b in owners if b.get('slope_id')}
        count = len(adopted[sid])
        stage = 'adopted' if count else 'linked' if linked else 'draft'
        cases = slope_groups([{**bindings[r['binding_id']], 'object':index.payload(r)}
                             for r in rows if r['binding_id'] in bindings])
        for case in cases:
            members = [bid for bid in case['member_ids']
                       if case['slope_id'] and bindings[bid]['slope_id'] == case['slope_id']]
            case['adopted_fields'] = len(set().union(*(adopted_bindings[(sid, bid)] for bid in members)))
        counts = group_counts(cases)
        linked_cases = counts['linked_slopes']
        dossiers = len({c['slope_id'] for c in cases if c['slope_id']})
        label = (f"{len(cases)} 个识别项 · 已关联 {dossiers} 处档案 · 待关联 {len(cases)-linked_cases} 项"
                 if cases else '已保存识别资料 · 尚未识别到明确边坡')
        result[sid] = {'stage':stage, 'label':label, 'slope_groups':cases,
            **counts,
            'source_document_id':data.get('source_document_id', ''), 'source_hash': snap['source_hash'],
            'name':data.get('name', sid), 'facts':sum(len(index.payload(r).get('facts', [])) for r in rows),
            'objects':len(rows), 'unlinked_objects':sum(not b.get('slope_id') for b in owners),
            'slopes':[{'id':s, 'name':slopes.get(s,s)} for s in sorted(linked)], 'adopted_fields':count,
            'has_review_history':any(b['id'] in reviewed for b in owners),
            'recognition_status':data.get('status',''), 'route':snap['route'], 'run_id':snap['run_id']}
    return result
