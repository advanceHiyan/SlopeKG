"""User-facing source state: saving, assigning and adopting are distinct actions."""
from collections import defaultdict
from .reference_index import ReferenceIndex
from .source_groups import slope_groups


TABLES = ('snapshots', 'records', 'bindings', 'slopes', 'history', 'attribute_versions', 'attribute_reviews')


def from_database(db):
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    return describe({name: [dict(r) for r in db.execute('SELECT * FROM '+name)] for name in TABLES if name in tables})


def describe(tables):
    index = ReferenceIndex()
    records = defaultdict(list)
    for row in tables.get('records', []): records[row['snapshot_id']].append(row)
    bindings = {r['id']:r for r in tables.get('bindings', [])}
    slopes = {r['id']:r['name'] for r in tables.get('slopes', [])}
    reviewed = {r['binding_id'] for r in tables.get('history', [])}
    reviews = {}; adopted_revisions = {}
    for row in sorted(tables.get('attribute_reviews', []), key=lambda r:r['id']):
        event = index.payload(row)
        reviews[(row['record_id'],row['record_revision'])] = event
        if event.get('decision') == 'adopt':
            adopted_revisions[row['record_id']] = max(row['record_revision'], adopted_revisions.get(row['record_id'], 0))
    adopted = defaultdict(set)
    adopted_bindings = defaultdict(set)
    identifiers = defaultdict(set)
    for sid, rows in records.items():
        identifiers[sid].add(sid)
        for row in rows: identifiers[row['binding_id']].add(sid)
    for row in tables.get('attribute_versions', []):
        if index.payload(row).get('collection_kind', 'attribute') != 'attribute': continue
        review = reviews.get((row['record_id'],row['revision']), {})
        if review.get('decision') != 'adopt' or row['revision'] != adopted_revisions.get(row['record_id']): continue
        tokens = index.tokens(index.payload(row))
        # Exact source versions take precedence over a binding shared by several runs.
        source_ids = tokens.intersection(records)
        for token in source_ids or tokens:
            for sid in identifiers.get(token, ()):
                adopted[sid].add((row['record_id'],row['revision']))
                for bid in tokens.intersection(bindings):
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
            # One dossier can have several source parts and a separate retaining wall.
            # Count the adopted attributes of this dossier within this source only.
            owner = case['slope_id']
            members = [b['id'] for b in owners if owner and b['slope_id'] == owner]
            case['adopted_fields'] = len(set().union(*(adopted_bindings[(sid, bid)] for bid in members)))
        linked_cases = sum(bool(c['slope_id']) for c in cases)
        dossiers = len({c['slope_id'] for c in cases if c['slope_id']})
        label = (f"{len(cases)} 个识别项 · 已关联 {dossiers} 处档案 · 待关联 {len(cases)-linked_cases} 项"
                 if cases else '已保存识别资料 · 尚未识别到明确边坡')
        result[sid] = {'stage':stage, 'label':label, 'slope_groups':cases,
            'recognized_slopes':len(cases), 'linked_slopes':linked_cases,
            'name':data.get('name', sid), 'facts':sum(len(index.payload(r).get('facts', [])) for r in rows),
            'objects':len(rows), 'unlinked_objects':sum(not b.get('slope_id') for b in owners),
            'slopes':[{'id':s, 'name':slopes.get(s,s)} for s in sorted(linked)], 'adopted_fields':count,
            'has_review_history':any(b['id'] in reviewed for b in owners),
            'recognition_status':data.get('status',''), 'route':snap['route'], 'run_id':snap['run_id']}
    return result
