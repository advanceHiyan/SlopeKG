"""Immutable reads of adopted dossier facts. Never open PDFs or initialize a database."""
from contextlib import closing, contextmanager
import sqlite3

from ..library import attribute_contract, attribute_journal, slope_library
from ..library.slope_identity import same_scope_since


@contextmanager
def _reader(paths):
    path = slope_library.database_path(paths)
    if not path.is_file():
        yield None
        return
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=5)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        yield db


def slopes(paths):
    with _reader(paths) as db:
        if db is None:
            return []
        return [dict(row) for row in db.execute(
            'SELECT id,name,route_code FROM slopes ORDER BY route_code,start_station_m,name,id')]


def _current(row, slope, subjects, bindings):
    """An adopted cell can outlive its original slope, subject or document binding."""
    if not same_scope_since(slope, row.get('identity_revision')):
        return False
    ancestry = row.get('subject_ancestry', {})
    if any(key not in subjects or subjects[key] != revision for key, revision in ancestry.items()):
        return False
    if row['subject_id'] and row['subject_id'] not in subjects:
        return False
    if row['fact_scope'].get('scope_kind') == 'local' and not row['subject_id']:
        return False
    for src in [row['source'], *row.get('supporting_sources', [])]:
        if src.get('kind') != 'document_excerpt':
            continue
        binding = bindings.get(src.get('binding_id'))
        if (not binding or binding['revision'] != src.get('binding_revision')
                or binding['source_hash'] != src.get('source_hash')
                or (binding['subject_id'] and binding['subject_id'] not in ancestry)
                or not (src.get('quote') or src.get('references'))):
            return False
    return True


def field_report(paths, slope_id):
    """Project adopted document excerpts and matching photos from one read-only snapshot."""
    from ..library.field_report import project

    with _reader(paths) as db:
        if db is None:
            raise KeyError(slope_id)
        detail = slope_library.detail(paths, slope_id=slope_id, db=db)
        if not detail['slope']:
            raise KeyError(slope_id)
        subjects = {r['id']: r['scope_revision'] for r in detail['subjects']}
        bindings = {s['id']: s for s in detail['sources']}
        verified = {(s['id'], s['snapshot_id'], s['source_hash']) for s in detail['sources']
                    if s['identity_ready']}
        definitions = {f['code']: f['definition_hash'] for f in attribute_contract.contract(paths, db=db)['fields']}
        evidence, figures = [], []
        for rec in db.execute("""SELECT a.* FROM attribute_records a
            JOIN attribute_fields f ON f.field_code=a.field_code
            WHERE a.slope_id=? AND a.entry_kind='dossier' AND a.status='adopted'
              AND json_extract(a.context,'$.collection_kind') IN ('attribute','attachment')
            ORDER BY f.ordinal,a.record_id""", (slope_id,)):
            row = attribute_journal.read(rec)
            if definitions.get(row['field_code']) != row.get('definition_hash'):
                continue
            if not _current(row, detail['slope'], subjects, bindings):
                continue
            if row['collection_kind'] == 'attachment':
                figures.extend(ref for ref in row['source'].get('verified_assets', [])
                               if (ref['binding_id'], ref['snapshot_id'], ref['source_hash']) in verified
                               and bindings[ref['binding_id']]['revision'] == ref['binding_revision'])
                continue
            sources = [src for src in [row['source'], *row.get('supporting_sources', [])]
                       if src['kind'] == 'document_excerpt' and
                       (src['binding_id'], src['snapshot_id'], src['source_hash']) in verified]
            if sources:
                evidence.append(dict(source=sources[0], supporting_sources=sources[1:],
                                     field=row['field_label'], field_code=row['field_code'],
                                     value=row['raw_value'], unit=row['unit'], item_key=row['item_key'],
                                     fact_scope=row['fact_scope'], admissible=True, identity_ready=True,
                                     review_status='archive_adopted'))
        return project(detail, {'evidence': evidence, 'figures': figures})
