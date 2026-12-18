"""One current value, its adoption decision, and only the changes since creation."""
import json
import uuid

from . import slope_library as lib


def _reference(row):
    # Keep exact references, not the extraction, normalisation or full evidence packet.
    ref = row.get('candidate_reference') or {}
    return {k: ref[k] for k in ('candidate_id', 'binding_id', 'snapshot_id', 'fact_index') if k in ref}


def _values(row):
    return {**{k: row.get(k) for k in ('raw_value', 'unit', 'item_key', 'fact_scope', 'source',
                                       'identity_signature', 'report_id', 'subject_id', 'subject_scope_revision', 'definition_hash')},
            'supporting_sources': row.get('supporting_sources', []), 'candidate': _reference(row)}


def differences(before, after):
    left, right = _values(before), _values(after)
    return {k: {'before': left[k], 'after': v} for k, v in right.items()
            if lib.encoded(left[k]) != lib.encoded(v)}


def _log(db, before, after, operation, decision):
    changes = differences(before, after)
    if decision['decision']=='withdraw':
        changes['status']={'before':'adopted','after':'withdrawn'}
    if not changes:
        raise ValueError('属性、部位和来源均未修改，无需重复保存')
    event = {'operation_id': operation, 'actor': after['recorded_by'], 'reason': after['reason'],
             'at': after['created_at'], 'field': after['field_label'], 'changes': changes,
             'previous_decision': before['review'],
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


# Plain columns are directly searchable. Only composite evidence and scope use JSON.
_COLUMNS = ('record_id','slope_id','subject_id','field_code','revision','created_at','unit',
            'item_key','recorded_by','reason','entry_kind')
_STRUCTURED = ('raw_value','normalized_value','source','fact_scope')
_CONTEXT = ('collection_kind','field_label','normalization_status','identity_revision',
            'identity_signature','definition_hash','dictionary_version','dictionary_fingerprint',
            'candidate_reference','supporting_sources','report_id','subject_scope_revision','subject_ancestry')


def read(row):
    record = {**json.loads(row['context']), **{k: row[k] for k in _COLUMNS},
              **{k: json.loads(row[k]) for k in _STRUCTURED}}
    record['status'] = row['status']
    record['review'] = json.loads(row['decision']) if row['decision'] else None
    record['is_field_report'] = row['entry_kind'] == 'field_report'
    return record


def reference_rows(db):
    """Expose the same provenance to source counts and the deletion reference index."""
    return [{'record_id': r['record_id'], 'revision': r['revision'], 'slope_id': r['slope_id'],
             'payload': lib.encoded(read(r))} for r in db.execute('SELECT * FROM attribute_records')]


def save(db, record, decision, operation=None):
    """The caller has locked the dossier and checked its full set of values."""
    from .slope_attributes import _record_key

    rid, rev, sid = record['record_id'], record['revision'], record['slope_id']
    before = db.execute('SELECT * FROM attribute_records WHERE record_id=?', (rid,)).fetchone()
    if before:
        previous = read(before)
        if (previous['slope_id'] != sid or previous['revision'] + 1 != rev
                or previous['field_code'] != record['field_code'] or previous['status'] != 'adopted'):
            raise ValueError('属性记录不连续或归属不一致，已取消写入')
        _log(db, previous, record, operation or operation_id(), decision)
    elif rev != 1:
        raise ValueError('属性原记录缺失，已取消写入')
    cell = (_record_key(record) if record['collection_kind']=='attribute' and record['entry_kind']=='dossier'
            and decision and decision['decision']=='adopt' else None)
    fields = (*_COLUMNS, *_STRUCTURED, 'cell_key', 'decision', 'context')
    values = [*(record[k] for k in _COLUMNS), *(lib.encoded(record[k]) for k in _STRUCTURED),
              cell, lib.encoded(decision) if decision else None,
              lib.encoded({k: record[k] for k in _CONTEXT if k in record})]
    if before:
        assignments = ','.join(k+'=?' for k in fields[1:])
        db.execute('UPDATE attribute_records SET '+assignments+' WHERE record_id=?', (*values[1:], rid))
    else:
        db.execute('INSERT INTO attribute_records ('+','.join(fields)+') VALUES ('+
                   ','.join('?' for _ in fields)+')', values)
    members = record['fact_scope'].get('related_subjects', [])
    if members or (before and previous['fact_scope'].get('related_subjects')):
        _index_combination(db, record, members if cell else [])


def combination_revisions(db, slope_id):
    """Read a slope's complete index without migrating archives lacking combinations."""
    groups = {}
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='fact_subject_links'").fetchone():
        for rid, sid, rev in db.execute(
                'SELECT record_id,subject_id,scope_revision FROM fact_subject_links WHERE slope_id=?', (slope_id,)):
            groups.setdefault(rid,{})[sid] = rev
    return groups


def _index_combination(db, record, members):
    """Materialize same-slope links atomically. Opening an older archive needs no DDL."""
    db.execute('CREATE UNIQUE INDEX IF NOT EXISTS attribute_slope_record ON attribute_records(slope_id,record_id)')
    db.execute('''CREATE TABLE IF NOT EXISTS fact_subject_links(
        slope_id TEXT NOT NULL, record_id TEXT NOT NULL, subject_id TEXT NOT NULL,
        scope_revision INTEGER NOT NULL, PRIMARY KEY(record_id,subject_id),
        FOREIGN KEY(slope_id,record_id) REFERENCES attribute_records(slope_id,record_id) ON DELETE CASCADE,
        FOREIGN KEY(slope_id,subject_id) REFERENCES slope_subjects(slope_id,id))''')
    rid, slope = record['record_id'], record['slope_id']
    db.execute('DELETE FROM fact_subject_links WHERE record_id=?', (rid,))
    for sid in members:
        row = db.execute('SELECT scope_revision FROM slope_subjects WHERE slope_id=? AND id=?',
                         (slope,sid)).fetchone()
        if not row or sid == record.get('subject_id'):
            raise ValueError('组合成员必须是本坡的其他局部对象')
        db.execute('INSERT INTO fact_subject_links VALUES(?,?,?,?)', (slope,rid,sid,row[0]))


def decide_report(db, record, decision):
    result = db.execute("""UPDATE attribute_records SET decision=?
                         WHERE record_id=? AND revision=? AND status='pending' AND entry_kind='field_report'""",
                        (lib.encoded(decision), record['record_id'], record['revision']))
    if result.rowcount != 1:
        raise ValueError('上报已处理，请刷新查看')


def attach(db, result):
    journal = {}
    for rid, payload in db.execute('SELECT record_id,payload FROM attribute_changes WHERE slope_id=? ORDER BY id DESC',
                                   (result['slope_id'],)):
        journal.setdefault(rid, []).append(json.loads(payload))
    for row in result['records']:
        row['changes'] = journal.get(row['record_id'], [])
    return result


def schema(db, paths):
    """One business row per value. Decimal strings remain exact for comparison.

    The virtual numeric columns allow range filtering in SQL without coercing
    a range, a limit or a ratio to a measured scalar. The form and recognition
    use the same definitions as the foreign key here.
    """
    from .attribute_contract import contract
    db.executescript("""
      CREATE TABLE IF NOT EXISTS attribute_fields(
        field_code TEXT PRIMARY KEY, ordinal INTEGER NOT NULL, label TEXT NOT NULL,
        value_type TEXT NOT NULL, unit TEXT NOT NULL, is_identity INTEGER NOT NULL,
        description TEXT NOT NULL CHECK(length(trim(description))>0));
      CREATE TABLE IF NOT EXISTS field_descriptions(
        field_code TEXT NOT NULL REFERENCES attribute_fields, revision INTEGER NOT NULL,
        actor TEXT NOT NULL, at TEXT NOT NULL, before TEXT NOT NULL, after TEXT NOT NULL,
        PRIMARY KEY(field_code,revision));
      CREATE TABLE IF NOT EXISTS attribute_records(
        record_id TEXT PRIMARY KEY NOT NULL, slope_id TEXT NOT NULL REFERENCES slopes(id), subject_id TEXT,
        field_code TEXT NOT NULL REFERENCES attribute_fields, cell_key TEXT,
        revision INTEGER NOT NULL CHECK(revision>0), created_at TEXT NOT NULL,
        raw_value TEXT NOT NULL CHECK(json_valid(raw_value) AND json_type(raw_value)<>'null'),
        unit TEXT NOT NULL, normalized_value TEXT NOT NULL
          CHECK(json_valid(normalized_value) AND json_type(normalized_value)<>'null'),
        item_key TEXT NOT NULL, fact_scope TEXT NOT NULL CHECK(json_type(fact_scope)='object'),
        source TEXT NOT NULL CHECK(json_type(source)='object'),
        recorded_by TEXT NOT NULL, reason TEXT NOT NULL, entry_kind TEXT NOT NULL,
        decision TEXT CHECK(decision IS NULL OR (json_valid(decision) AND
              coalesce(json_extract(decision,'$.decision'),'') IN ('adopt','reject','withdraw'))),
        context TEXT NOT NULL CHECK(json_type(context)='object'),
        status TEXT GENERATED ALWAYS AS (
          CASE json_extract(decision,'$.decision')
          WHEN 'adopt' THEN 'adopted' WHEN 'reject' THEN 'rejected' WHEN 'withdraw' THEN 'withdrawn' ELSE 'pending' END),
        value_number REAL GENERATED ALWAYS AS (
          CASE WHEN json_type(normalized_value)='integer' THEN json_extract(normalized_value,'$')
               WHEN json_extract(normalized_value,'$.op') IS NULL THEN json_extract(normalized_value,'$.value') END),
        lower_bound REAL GENERATED ALWAYS AS (
          CASE WHEN json_extract(normalized_value,'$.op') IN ('>','>=') THEN json_extract(normalized_value,'$.value')
               ELSE json_extract(normalized_value,'$.range[0]') END),
        upper_bound REAL GENERATED ALWAYS AS (
          CASE WHEN json_extract(normalized_value,'$.op') IN ('<','<=') THEN json_extract(normalized_value,'$.value')
               ELSE json_extract(normalized_value,'$.range[1]') END),
        comparison TEXT GENERATED ALWAYS AS (json_extract(normalized_value,'$.op')),
        ratio TEXT GENERATED ALWAYS AS (json_extract(normalized_value,'$.ratio')),
        is_approximate INTEGER GENERATED ALWAYS AS (coalesce(json_extract(normalized_value,'$.about'),0)),
        statistic TEXT GENERATED ALWAYS AS (json_extract(normalized_value,'$.stat')),
        standard_unit TEXT GENERATED ALWAYS AS (json_extract(normalized_value,'$.unit')),
        CHECK(coalesce(json_extract(context,'$.collection_kind'),'') IN ('attribute','attachment','external_reference')),
        CHECK(json_extract(fact_scope,'$.subject.canonical_object_id') IS slope_id),
        CHECK(json_extract(fact_scope,'$.subject.subject_id') IS NULL OR
              json_extract(fact_scope,'$.subject.subject_id') IS subject_id),
        CHECK((entry_kind='field_report' AND status<>'withdrawn' AND
               json_extract(context,'$.collection_kind')='attribute' AND
               (status<>'adopted' OR (json_extract(decision,'$.target_record_id') IS NOT NULL
                              AND json_extract(decision,'$.target_revision') IS NOT NULL))) OR
              (entry_kind='dossier' AND status IN ('adopted','withdrawn'))),
        CHECK((cell_key IS NOT NULL)=(entry_kind='dossier' AND status='adopted'
              AND json_extract(context,'$.collection_kind')='attribute')),
        FOREIGN KEY(slope_id,subject_id) REFERENCES slope_subjects(slope_id,id),
        UNIQUE(slope_id,cell_key));
      CREATE INDEX IF NOT EXISTS attribute_records_subject ON attribute_records(slope_id,subject_id,field_code,status);
      CREATE INDEX IF NOT EXISTS attribute_records_slope ON attribute_records(slope_id,field_code,status);
      CREATE TABLE IF NOT EXISTS attribute_changes(
        id INTEGER PRIMARY KEY, record_id TEXT NOT NULL REFERENCES attribute_records,
        slope_id TEXT NOT NULL REFERENCES slopes, revision INTEGER NOT NULL,
        payload TEXT NOT NULL CHECK(json_valid(payload)), UNIQUE(record_id,revision));
      CREATE INDEX IF NOT EXISTS attribute_changes_slope ON attribute_changes(slope_id);
    """)
    # This is a read-only projection of the shipped definitions plus their edited
    # instructions. Never manufacture empty records or silently orphan a field.
    fields = contract(paths, db=db)['fields']
    expected = {f['code']: (i, f['label_path'], f['data_type'], f['unit'], int(f['identity']), f['description'])
                for i, f in enumerate(fields)}
    current = {r[0]: tuple(r[1:]) for r in db.execute('SELECT * FROM attribute_fields')}
    if current != expected:
        with db:
            db.executemany('DELETE FROM attribute_fields WHERE field_code=?',
                           [(c,) for c in current.keys() - expected.keys()])
            db.executemany("""INSERT INTO attribute_fields VALUES(?,?,?,?,?,?,?)
                    ON CONFLICT(field_code) DO UPDATE SET ordinal=excluded.ordinal, label=excluded.label,
                    value_type=excluded.value_type,unit=excluded.unit,is_identity=excluded.is_identity,
                    description=excluded.description""",
                    [(c, *v) for c, v in expected.items() if v != current.get(c)])
