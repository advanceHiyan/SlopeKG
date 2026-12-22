"""Master identity is established by an explicit link or a scoped registry number."""
import json
import math
import re
import unicodedata


class IdentityConflict(ValueError):
    """A stale revision, duplicate business key, or unacknowledged conflict."""


FIELDS = ('namespace', 'external_id', 'route_code', 'side', 'start_station_m', 'end_station_m',
          'start_station_raw', 'end_station_raw', 'station_system')
LABELS = dict(zip(FIELDS, ('编号所属范围', '外部边坡编号', '路线', '左右侧', '起点桩号（米）', '终点桩号（米）', '起点原文', '终点原文', '里程体系')))
MATCHING_VERSION = 'slope-identity-explicit/3'


def normalized(value):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', str(value or ''))).upper()


def schema(db):
    db.executescript('''
      CREATE TABLE IF NOT EXISTS slope_identity_keys(
        namespace TEXT NOT NULL, external_id TEXT NOT NULL, slope_id TEXT NOT NULL REFERENCES slopes(id),
        PRIMARY KEY(namespace,external_id));
      CREATE TABLE IF NOT EXISTS slope_identity_events(
        id INTEGER PRIMARY KEY, slope_id TEXT NOT NULL REFERENCES slopes(id), at TEXT NOT NULL, payload TEXT NOT NULL);
    ''')


def validate_attributes(value):
    if not isinstance(value, dict) or any(k not in FIELDS for k in value):
        raise ValueError('身份字段无效，请仅提交编号范围、外部编号、路线、左右侧和起终点桩号')
    result = {}
    for key in FIELDS:
        val = value.get(key)
        if val is None or val == '':
            continue
        if key.endswith('_m'):
            if isinstance(val, bool):
                raise ValueError('桩号必须是非负米数')
            try:
                val = float(val)
            except (ValueError, TypeError):
                raise ValueError('桩号必须是非负米数') from None
            if not math.isfinite(val) or val < 0:
                raise ValueError('桩号必须是非负有限米数')
        else:
            if not isinstance(val, str) or len(val) > 200:
                raise ValueError('身份文字字段过长或类型无效')
            val = val.strip()
            if key == 'route_code':
                val = normalized(val)
            if key == 'side':
                val = {'左': '左侧', '右': '右侧'}.get(val, val)
                if val not in ('左侧', '右侧'):
                    raise ValueError('左右侧应为左侧、右侧或留空；双侧不能当成单处边坡身份')
        if val != '':
            result[key] = val
    if bool(result.get('namespace')) != bool(result.get('external_id')):
        raise ValueError('外部编号必须同时填写编号所属范围，不能假设全项目编号唯一')
    if ('start_station_m' in result) != ('end_station_m' in result):
        raise ValueError('请同时填写起点和终点桩号，或同时留空')
    if result.get('start_station_m', 0) > result.get('end_station_m', 0):
        raise ValueError('起点桩号不能大于终点桩号')
    for key in ('start_station_', 'end_station_'):
        if key+'raw' in result and key+'m' in result:
            raw = normalized(result[key+'raw'])
            station = re.fullmatch(r'K(\d+)\+(\d{1,3}(?:\.\d+)?)', raw)
            if station:
                meters = float(station[1] + station[2].partition('.')[0].zfill(3) +
                               ('.'+station[2].partition('.')[2] if '.' in station[2] else ''))
            elif re.fullmatch(r'\d+(?:\.\d+)?', raw):
                meters = float(raw)
            else:
                raise ValueError('桩号原文无法确定米数，请保留原文并移除推算位置')
            if meters != result[key+'m']:
                raise ValueError('桩号原文与米数不一致，请核对原件')
    return result


def _scope(attributes):
    return tuple(normalized(attributes.get(k)) if k in {'namespace', 'external_id'}
                 else attributes.get(k) for k in FIELDS)


def same_scope_since(profile, revision):
    """An edit token still changes on rename. Only changes of scope invalidate evidence."""
    return (type(revision) is int and revision > 0
            and profile['scope_revision'] <= revision <= profile['revision'])


def profile(db, slope_id):
    slope = db.execute('SELECT * FROM slopes WHERE id=?', (slope_id,)).fetchone()
    if not slope:
        raise KeyError('边坡身份不存在')
    keys = [dict(r) for r in db.execute('SELECT namespace,external_id FROM slope_identity_keys WHERE slope_id=?', (slope_id,))]
    events = [json.loads(r[0]) for r in db.execute('SELECT payload FROM slope_identity_events WHERE slope_id=? ORDER BY id DESC', (slope_id,))]
    return {'slope_id': slope_id, 'name': slope['name'], 'revision': slope['revision'],
            'scope_revision': slope['scope_revision'],
            'attributes': {k:slope[k] for k in FIELDS if slope[k] is not None},
            'keys': keys, 'history': events}


def reviewer(body):
    actor, reason = body.get('actor'), body.get('reason')
    if not isinstance(actor, str) or not isinstance(reason, str) or not actor.strip() or not reason.strip():
        raise ValueError('请填写核对人和依据')
    if len(actor) > 100 or len(reason) > 4000 or body.get('confirmed') is not True:
        raise ValueError('请确认核对结果，并使用有效长度的核对人和依据')
    return actor.strip(), reason.strip()


def save_profile(db, slope_id, body):
    from .slope_library import encoded, now
    actor, reason = reviewer(body)
    old = profile(db, slope_id)
    if type(body.get('revision')) is not int or body['revision'] != old['revision']:
        raise IdentityConflict('边坡身份已更新，请刷新后再核对')
    attrs = validate_attributes(body.get('attributes', old['attributes']))
    name = body.get('name', old['name'])
    if not isinstance(name, str) or not name.strip() or len(name) > 250:
        raise ValueError('请填写有效边坡名称')
    if attrs.get('external_id'):
        key = (normalized(attrs['namespace']), normalized(attrs['external_id']))
        owner = db.execute('SELECT slope_id FROM slope_identity_keys WHERE namespace=? AND external_id=?', key).fetchone()
        if owner and owner['slope_id'] != slope_id:
            raise IdentityConflict('该所属范围内的边坡编号已登记给另一处边坡，请核对已有身份')
        # Keep previous keys as historical aliases; IDs are never silently reassigned.
        db.execute('INSERT OR IGNORE INTO slope_identity_keys VALUES(?,?,?)', (*key, slope_id))
    new_revision = old['revision'] + 1
    change_scope = not old['revision'] or _scope(old['attributes']) != _scope(attrs)
    left = {'name': old['name'], **old['attributes']} if old['revision'] else {}
    right = {'name': name.strip(), **attrs}
    changes = {k: {'before': left.get(k), 'after': right.get(k)}
               for k in ('name', *FIELDS) if left.get(k) != right.get(k)}
    if not changes:
        return old
    db.execute("""UPDATE slopes SET name=?,revision=?,scope_revision=?,namespace=?,external_id=?,
                  route_code=?,side=?,start_station_m=?,end_station_m=?,
                  start_station_raw=?,end_station_raw=?,station_system=? WHERE id=?""",
               (name.strip(), new_revision, new_revision if change_scope else old['scope_revision'],
                *(attrs.get(k) for k in FIELDS), slope_id))
    event = {'at': now(), 'actor': actor, 'reason': reason, 'changes': changes}
    db.execute('INSERT INTO slope_identity_events(slope_id,at,payload) VALUES(?,?,?)', (slope_id, event['at'], encoded(event)))
    return profile(db, slope_id)


def source_identity(db, binding, cache=None):
    cache = cache if cache is not None else {}
    root = db.execute('SELECT * FROM bindings WHERE id=?', (binding['group_id'],)).fetchone()
    if root['id'] in cache:
        return cache[root['id']]
    row = db.execute('''SELECT r.payload,r.snapshot_id AS id,s.route FROM records r
                        JOIN snapshots s ON s.id=r.snapshot_id WHERE r.binding_id=?''', (root['id'],)).fetchone()
    obj = json.loads(row['payload']) if row else {}
    agent = row and row['route'] == 'agent'
    snapshot_key = ('snapshot', row['id']) if row else None
    if row and not agent and snapshot_key not in cache:
        objects = [json.loads(r['payload']) for r in db.execute(
            'SELECT payload FROM records WHERE snapshot_id=?', (row['id'],))]
        cache[snapshot_key] = (objects, {o['key']:o for o in objects})
    _, by_key = cache.get(snapshot_key, ([], {}))
    # Read identity from this slope/hazard, never from siblings or a whole contract range.
    local = [obj] if obj else []
    ancestors = []; cursor = obj; seen = set()
    while not agent and cursor and cursor.get('key') not in seen:
        seen.add(cursor.get('key'))
        parent = cursor.get('parent')
        cursor = by_key.get(parent)
        if cursor: ancestors.append(cursor)
    attrs = {}
    field_map = {'route_code':'route_code', 'slope_code':'external_id', 'side':'side',
                 'start_station':'start_station_m', 'end_station':'end_station_m'}
    basic_fields = {'start_station_m':'start_station_m', 'end_station_m':'end_station_m',
                    'route_code_cache':'route_code'}
    values, evidence, alternatives = {}, [], []
    def add(field, val, original, fact_id=''):
        values.setdefault(field, set()).add(str(val))
        evidence.append({'field':field, 'value':val, 'evidence':original, 'fact_id':fact_id})
    for item in local + ancestors:
        inherited = item in ancestors
        # Titles and prose are for review. Only structured source fields describe identity.
        for fact in item.get('facts', []):
            if fact.get('issues') or not fact.get('evidence'): continue
            raw = fact['raw']
            if agent and (fact.get('admission') != 'candidate' or raw.get('status') != 'ok'
                          or raw.get('validation_status') != 'valid'):
                continue
            code = raw.get('field_code')
            if fact.get('attribute_mapping_status') == 'conflict' or not isinstance(code, str):
                continue
            field = field_map.get(code)
            if field is None and row['route'] == 'basic' and code == raw.get('property_code'):
                field = basic_fields.get(code)
            if not field or (inherited and field != 'route_code'):
                continue
            val = raw.get('value')
            if type(val) not in (int, float, str) or not str(val).strip():
                continue
            val = str(val).strip()
            original = fact['evidence']
            if field == 'external_id':
                scope = raw.get('namespace')
                if not isinstance(scope, str) or not scope.strip():
                    alternatives.append({'field':field, 'label': '外部边坡编号（缺少编号所属范围）', 'value': val,
                                         'evidence': original, 'fact_id': raw.get('id', '')})
                    continue
                add('namespace', scope.strip(), original, raw.get('id'))
            if field in {'start_station_m', 'end_station_m'}:
                add(field[:-1]+'raw', val, original, raw.get('id'))
                if raw.get('station_system'):
                    add('station_system', raw['station_system'], original, raw.get('id'))
                station = re.fullmatch(r'K(\d+)\+(\d{1,3}(?:\.\d+)?)', normalized(val))
                if station:
                    val = int(station[1])*1000 + float(station[2])
                elif code in basic_fields and re.fullmatch(r'\d+(?:\.\d+)?', val):
                    val = float(val)
                else:
                    # Do not strip a chain break or turn one raw endpoint into a pair.
                    alternatives.append({'label': LABELS[field]+'原文', 'value': val, 'evidence': original})
                    continue
            if field == 'side':
                val = {'左':'左侧', '右':'右侧', '左侧':'左侧', '右侧':'右侧'}.get(val)
                if not val:
                    continue
            add(field, val, original, raw.get('id'))
    conflicts = []
    for field, choices in values.items():
        def equivalent(value):
            if field.endswith('_m'):
                try:
                    return str(float(value))
                except (ValueError, TypeError):
                    pass
            return normalized(value)
        if len({equivalent(c) for c in choices}) == 1:
            attrs[field] = next(iter(choices))
        else:
            conflicts.append(LABELS[field]+'在本来源中有不同表述：'+' / '.join(sorted(choices)))
    if bool(attrs.get('namespace')) != bool(attrs.get('external_id')):
        attrs.pop('namespace', None)
        attrs.pop('external_id', None)
    # Incomplete recognized identifiers remain hints, never registry keys.
    for key in ('start_station_m', 'end_station_m'):
        if key in attrs:
            try:
                attrs[key] = float(attrs[key])
                if not math.isfinite(attrs[key]) or attrs[key] < 0:
                    raise ValueError()
            except (ValueError, TypeError):
                attrs.pop(key, None)
    if any(k in values and k not in attrs for k in ('station_system','start_station_raw','end_station_raw')) or any(
            key in attrs and not re.fullmatch(r'(?:K\d+\+\d{1,3}(?:\.\d+)?|\d+(?:\.\d+)?)', normalized(attrs[key]))
            for key in ('start_station_raw','end_station_raw')):
        attrs.pop('start_station_m',None)
        attrs.pop('end_station_m',None)
    side_conflict = 'side' in values and 'side' not in attrs
    refs = {(ref['physical_page'], item['value'], ref.get('quote', ''))
            for item in evidence if side_conflict and item['field'] == 'side'
            for ref in item['evidence'] if type(ref.get('physical_page')) is int}
    result = {'label': root['label'], 'attributes': attrs, 'conflicts': conflicts, 'evidence': evidence,
              'side_conflict': side_conflict, 'side_evidence': sorted(refs),
              'alternatives':alternatives, 'binding_id': root['id'], 'group_id': root['group_id']}
    cache[root['id']] = result
    return result


def confirmation_matches(previous, observed, master):
    """Additional hints do not invalidate a manual match when the master already agrees.

    Removed or changed hints still require review. No history or master is rewritten.
    """
    if not isinstance(previous, dict):
        return False
    def equal(key, left, right):
        if key.endswith('_m'):
            try:return float(left) == float(right)
            except (TypeError, ValueError):return False
        return normalized(left) == normalized(right)
    return (all(k in observed and equal(k, v, observed[k]) for k, v in previous.items()) and
            all(k in master and equal(k, v, master[k]) for k, v in observed.items() if k not in previous))


def compare(attrs, target):
    reasons, conflicts = [], []
    for field in ('namespace','route_code','side'):
        if attrs.get(field) and target.get(field):
            if normalized(attrs[field]) == normalized(target[field]):
                reasons.append(LABELS[field]+'一致')
            else:
                conflicts.append(LABELS[field]+'不同：'+str(attrs[field])+' / '+str(target[field]))
    if (attrs.get('namespace') and normalized(attrs['namespace']) == normalized(target.get('namespace'))
            and attrs.get('external_id') and target.get('external_id')
            and normalized(attrs['external_id']) != normalized(target['external_id'])):
        conflicts.append('同一编号所属范围内的外部边坡编号不同：'+str(attrs['external_id'])+' / '+str(target['external_id']))
    if normalized(attrs.get('station_system') or attrs.get('route_code')) != normalized(
            target.get('station_system') or target.get('route_code')) and (attrs.get('station_system') or target.get('station_system')):
        conflicts.append('里程体系不同或缺少可比基准')
    elif all(k in a for a in (attrs, target) for k in ('start_station_m','end_station_m')):
        a, b, c, d = (float(attrs['start_station_m']), float(attrs['end_station_m']),
                       float(target['start_station_m']), float(target['end_station_m']))
        if a == c and b == d:
            reasons.append('桩号范围一致')
        elif max(a, c) <= min(b, d):
            reasons.append('桩号范围部分重合，边界需核对')
        else:
            conflicts.append('桩号范围不重合')
    return reasons, conflicts


def registry_key(attrs):
    key = (normalized(attrs.get('namespace')), normalized(attrs.get('external_id')))
    return key if all(key) else None


def proposals(db, source):
    """Offer all dossiers for manual review. Only registry keys identify a dossier."""
    attrs = source['attributes']
    key = registry_key(attrs)
    registered = db.execute(
        'SELECT slope_id FROM slope_identity_keys WHERE namespace=? AND external_id=?', key
    ).fetchone() if key else None
    rows = []
    for slope in db.execute('SELECT * FROM slopes ORDER BY name, id'):
        target = {k:slope[k] for k in FIELDS if slope[k] is not None}
        reasons, conflicts = compare(attrs, target)
        same_key = bool(registered and registered['slope_id'] == slope['id'])
        if same_key:
            reasons.append('已登记的外部编号及所属范围一致')
        rows.append({'slope_id':slope['id'], 'name':slope['name'], 'revision':slope['revision'],
                     'attributes':target, 'registered':same_key, 'reasons':reasons,
                     'conflicts':conflicts, 'requires_review':True})
    return rows


def preview(paths, *, binding_id='', slope_id='', namespace='', external_id=''):
    from . import slope_library as lib
    with lib.database(paths) as db:
        if namespace or external_id:
            if not namespace or not external_id:
                raise ValueError('请同时提供编号所属范围和外部编号')
            row = db.execute('SELECT slope_id FROM slope_identity_keys WHERE namespace=? AND external_id=?',
                             (normalized(namespace), normalized(external_id))).fetchone()
            if not row:
                raise KeyError('该业务编号尚未登记')
            return profile(db, row['slope_id'])
        if not binding_id:
            return profile(db, slope_id)
        binding = db.execute('SELECT * FROM bindings WHERE id=?', (binding_id,)).fetchone()
        if not binding:
            raise KeyError('待核对来源不存在')
        source = source_identity(db, binding)
        source['side_evidence'] = [dict(page=p, side=s, quote=q) for p,s,q in source['side_evidence']]
        candidates = proposals(db, source)
        related = [dict(r) for r in db.execute('SELECT id,revision,slope_id FROM bindings WHERE group_id=? AND slope_id IS ?',
                                               (binding['group_id'], binding['slope_id']))]
        return {'source': source, 'binding': dict(binding), 'candidates': candidates,
                'related': related, 'auto_linked': False,
                'matching_version': MATCHING_VERSION,
                'policy': '只有编号和所属范围同时明确才对应已登记档案，其余由核对人选择。'}


def update(paths, body):
    from . import slope_library as lib
    with lib.database(paths) as db:
        db.execute('BEGIN IMMEDIATE')
        return save_profile(db, body.get('slope_id'), body)


def create(paths, body):
    """Create a reviewed master without inventing a PDF source or binding."""
    import uuid
    from . import slope_library as lib
    actor, reason = reviewer(body)
    attrs = validate_attributes(body.get('attributes', {}))
    name = body.get('name')
    if not isinstance(name, str) or not name.strip() or len(name) > 250:
        raise ValueError('请填写有效边坡名称')
    with lib.database(paths) as db:
        db.execute('BEGIN IMMEDIATE')
        slope_id = 'slope-' + uuid.uuid4().hex
        db.execute('INSERT INTO slopes(id,name,created_at) VALUES(?,?,?)', (slope_id, name.strip(), lib.now()))
        result = save_profile(db, slope_id, {**body, 'revision': 0, 'attributes': attrs,
                                           'actor': actor, 'reason': reason})
    return result
