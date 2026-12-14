"""Keep current attribute values, unresolved proposals and a compact change journal."""
import json
import uuid

from . import slope_library as lib


def _reference(row):
    # Keep exact references, not the extraction, normalisation or full evidence packet.
    ref = row.get('candidate_reference') or {}
    return {k: ref[k] for k in ('candidate_id', 'binding_id', 'snapshot_id', 'fact_index') if k in ref}


def _values(row):
    return {**{k: row.get(k) for k in ('raw_value', 'unit', 'item_key', 'fact_scope', 'source',
                                       'identity_revision', 'dictionary_fingerprint')},
            'supporting_sources': row.get('supporting_sources', []), 'candidate': _reference(row)}


def differences(before, after):
    left, right = _values(before), _values(after)
    return {k: {'before': left[k], 'after': v} for k, v in right.items()
            if lib.encoded(left[k]) != lib.encoded(v)}


def _log(db, before, after, operation, *, migrating=False):
    changes = differences(before, after)
    if not changes:
        if migrating:
            return
        raise ValueError('属性、部位和来源均未修改，无需重复保存')
    event = {'operation_id': operation, 'actor': after['recorded_by'], 'reason': after['reason'],
             'at': after['created_at'], 'field': after['field_label'], 'changes': changes,
             'part': after.get('fact_scope', {}).get('subject', {}).get('part_raw') or after.get('item_key'),
             'unit': after.get('unit'), 'scenario': after.get('fact_scope', {}).get('scenario', {}).get('raw')}
    db.execute('INSERT INTO attribute_changes(record_id,slope_id,revision,payload) VALUES(?,?,?,?)',
               (after['record_id'], after['slope_id'], after['revision'], lib.encoded(event)))


def operation_id():
    return uuid.uuid4().hex


def field_note(row, status):
    source = row['source']
    return {'observed_at': source['observed_at'], 'part': row['fact_scope']['subject']['part_raw'],
            'description': source['original_description'], 'status': status, 'created_at': row['created_at']}


def insert(db, record, operation=None, *, migrating=False):
    from .slope_attributes import _is_field_report

    rid, rev, sid = record['record_id'], record['revision'], record['slope_id']
    before = db.execute('SELECT payload FROM attribute_records WHERE record_id=? ORDER BY revision DESC LIMIT 1',
                        (rid,)).fetchone()
    if before:
        previous = json.loads(before[0])
        if (previous['slope_id'] != sid or previous['revision'] + 1 != rev
                or previous['field_code'] != record['field_code']):
            raise ValueError('属性记录不连续或归属不一致，已取消写入')
        _log(db, previous, record, operation or operation_id(), migrating=migrating)
        # Retain exact IDs for frozen recognition evidence, never old observation payloads.
        prior = set(previous.get('prior_candidate_ids', []))
        ref = _reference(previous)
        if ref.get('candidate_id'):
            prior.add(ref['candidate_id'])
        prior.update(s['candidate_id'] for s in previous.get('supporting_sources', []))
        prior.discard(_reference(record).get('candidate_id'))
        prior.difference_update(s['candidate_id'] for s in record.get('supporting_sources', []))
        if prior:
            record['prior_candidate_ids'] = sorted(prior)
        if _is_field_report(previous):
            event = db.execute('''SELECT payload FROM attribute_reviews WHERE record_id=? AND record_revision=?
                                  ORDER BY id DESC LIMIT 1''', (rid, previous['revision'])).fetchone()
            status = ('adopted' if json.loads(event[0])['decision'] == 'adopt' else 'rejected') if event else 'pending'
            record['original_report'] = field_note(previous, status)
        elif 'original_report' in previous:
            record['original_report'] = previous['original_report']
    elif rev != 1:
        raise ValueError('属性原记录缺失，已取消写入')
    # A proposal never displaces an adopted value. Both writes share the caller's transaction.
    db.execute("DELETE FROM attribute_records WHERE record_id=? AND slot='proposal'", (rid,))
    db.execute("""INSERT INTO attribute_records(record_id,revision,slope_id,created_at,payload,slot)
                  VALUES(?,?,?,?,?,'proposal')""",
               (rid, rev, sid, record['created_at'], lib.encoded(record)))


def promote(db, rid, rev):
    if db.execute('SELECT max(revision) FROM attribute_records WHERE record_id=?', (rid,)).fetchone()[0] != rev:
        raise ValueError('属性已变化，请重新核对')
    db.execute('DELETE FROM attribute_records WHERE record_id=? AND revision<>?', (rid, rev))
    db.execute("UPDATE attribute_records SET slot='current' WHERE record_id=? AND revision=?", (rid, rev))


def attach(db, result):
    journal = {}
    for rid, payload in db.execute('SELECT record_id,payload FROM attribute_changes WHERE slope_id=? ORDER BY id DESC',
                                   (result['slope_id'],)):
        journal.setdefault(rid, []).append(json.loads(payload))
    for row in result['records']:
        row['changes'] = journal.get(row['record_id'], [])
    return result


def schema(db):
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if 'attribute_records' in tables and 'attribute_versions' not in tables:
        return
    # No executescript here: sqlite3 would commit before the migration completed.
    with db:
        db.execute('BEGIN IMMEDIATE')
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if 'attribute_records' in tables:
            if 'attribute_versions' in tables:
                raise ValueError('检测到两套属性存储，需核对后再迁移')
            return
        old = 'attribute_versions' in tables
        if old:
            db.execute('ALTER TABLE attribute_reviews RENAME TO old_attribute_reviews')
        db.execute("""CREATE TABLE attribute_records(
            record_id TEXT NOT NULL, revision INTEGER NOT NULL, slope_id TEXT NOT NULL REFERENCES slopes(id),
            created_at TEXT NOT NULL, payload TEXT NOT NULL, slot TEXT NOT NULL CHECK(slot IN ('current','proposal')),
            PRIMARY KEY(record_id,slot), UNIQUE(record_id,revision))""")
        db.execute('CREATE INDEX attribute_records_slope ON attribute_records(slope_id)')
        db.execute("""CREATE TABLE attribute_reviews(
            id INTEGER PRIMARY KEY, record_id TEXT NOT NULL, record_revision INTEGER NOT NULL,
            review_revision INTEGER NOT NULL, created_at TEXT NOT NULL, payload TEXT NOT NULL,
            UNIQUE(record_id,record_revision,review_revision))""")
        db.execute("""CREATE TABLE attribute_changes(
            id INTEGER PRIMARY KEY, record_id TEXT NOT NULL, slope_id TEXT NOT NULL REFERENCES slopes(id),
            revision INTEGER NOT NULL, payload TEXT NOT NULL, UNIQUE(record_id,revision))""")
        db.execute('CREATE INDEX attribute_changes_slope ON attribute_changes(slope_id)')
        if not old:
            return
        if db.execute('PRAGMA foreign_key_check(old_attribute_reviews)').fetchone():
            raise ValueError('旧属性核对记录缺少对应属性，已取消迁移')
        db.execute('INSERT INTO attribute_reviews SELECT * FROM old_attribute_reviews')
        adopted, last_decision = set(), {}
        for rid, rev, seq, data in db.execute(
                'SELECT record_id,record_revision,review_revision,payload FROM attribute_reviews ORDER BY id'):
            event = json.loads(data)
            if (not isinstance(event, dict) or event.get('decision') not in ('adopt', 'reject')
                    or type(event.get('record_revision')) is not int or type(event.get('review_revision')) is not int
                    or (event.get('record_id'), event['record_revision'], event['review_revision']) != (rid, rev, seq)):
                raise ValueError('旧属性核对信息与记录不一致，已取消迁移')
            if event['decision'] == 'adopt':
                adopted.add((rid, rev))
            last_decision[rid, rev] = event['decision']
        expected = set()
        for rid, rev, sid, data in db.execute(
                'SELECT record_id,revision,slope_id,payload FROM attribute_versions ORDER BY record_id,revision'):
            row = json.loads(data)
            if (row['record_id'], row['revision'], row['slope_id']) != (rid, rev, sid):
                raise ValueError('旧属性编号与记录不一致，已取消迁移')
            row.pop('previous_revision', None)
            insert(db, row, migrating=True)
            if (rid, rev) in adopted:
                if last_decision[rid, rev] == 'adopt':
                    promote(db, rid, rev)
                else:
                    # A withdrawn adoption retired its predecessor. Keep it only
                    # as the proposal until a later observation replaces it.
                    db.execute("DELETE FROM attribute_records WHERE record_id=? AND slot='current'", (rid,))
            expected.add(rid)
        if expected != {r[0] for r in db.execute('SELECT record_id FROM attribute_records')}:
            raise ValueError('属性迁移数量不符，已回滚')
        db.execute('DROP TABLE old_attribute_reviews')
        db.execute('DROP TABLE attribute_versions')
