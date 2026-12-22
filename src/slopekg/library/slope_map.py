"""Map projection only. Approximate locations never become endpoint observations."""
from collections import defaultdict
import json
from decimal import Decimal
import re

from . import slope_attributes as attrs, slope_library as lib
from .quantities import number
from .source_groups import slope_kind


_PARTS = ('x_or_longitude', 'y_or_latitude', 'crs')
_FIELDS = {f'{kind}_coordinate.{part}': (kind, part)
           for kind in ('start', 'end') for part in _PARTS}


def _coordinate(part, raw, unit):
    if part == 'crs':
        code = str(raw).strip().upper()
        if not unit and re.fullmatch(r'WGS[ -]?84|EPSG\s*:\s*4326', code):
            return 'WGS84'
        if not unit and re.fullmatch(r'GCJ[ -]?02', code):
            return 'GCJ02'
        return None
    try:
        value = number({'units': ['°']}, raw, unit)
    except ValueError:
        return None
    if set(value) != {'value', 'unit'} or value['unit'] != '°':
        return None
    coordinate = Decimal(value['value'])
    limit = 180 if part == 'x_or_longitude' else 90
    return float(coordinate) if coordinate.is_finite() and -limit <= coordinate <= limit else None


def _is_endpoint(record, objects):
    # Endpoints are typed dossier fields. Never reinterpret a caption, note or quote.
    source = record['source']
    if record.get('subject_id') or record['fact_scope'].get('scope_kind') == 'local':
        return False
    if source['kind'] in {'manual','field_observation'}:
        return bool(source.get('basis') if source['kind']=='manual' else source.get('original_description'))
    if source['kind'] != 'document_excerpt' or not source.get('source_record_id'):
        return False
    obj = (objects or {}).get(source['binding_id'])
    if not obj or obj.get('context_only'):
        return False
    kind = _FIELDS[record['field_code']][0]
    endpoint = {'start': {'start_point','slope_start'}, 'end': {'end_point','slope_end'}}
    return bool(slope_kind(obj['kind'])) or obj['kind'] in endpoint[kind]


def _origin(record):
    source = record['source']
    if source['kind'] == 'document_excerpt':
        # Quotes for the individual cells may differ on the same table page.
        pages = sorted({r['physical_page'] for r in source['references']})
        source = [source['source_hash'], source['binding_id'], source['binding_revision'],
                  source['snapshot_id'], source['source_record_id'], pages]
    return lib.digest([source,record.get('subject_id'),record['item_key'],record['fact_scope']])


def _endpoint(kind, records, objects):
    if not records:
        return None, 'missing'
    if any(not r['admissible'] for r in records):
        return None, 'conflict'
    groups = defaultdict(set)
    values = {}
    for record in records:
        if not _is_endpoint(record, objects):
            return None, 'unsupported'
        part = _FIELDS[record['field_code']][1]
        value = _coordinate(part, record['raw_value'], record['unit'].strip())
        if value is None:
            return None, 'unsupported'
        if part in values and values[part] != value:
            return None, 'conflict'
        values[part] = value
        groups[_origin(record)].add(part)
    # Require one complete observation, even if all partial groups agree.
    if not any(len(parts) == len(_PARTS) for parts in groups.values()):
        return None, 'incomplete'
    lng, lat, crs = (values[key] for key in _PARTS)
    if lng == lat == 0:
        return None, 'unsupported'
    return {'kind': kind, 'lng': lng, 'lat': lat, 'crs': crs}, ''


def _points(records, *, objects=None):
    points, reasons = [], set()
    for kind in ('start', 'end'):
        point, reason = _endpoint(kind, [r for r in records if _FIELDS[r['field_code']][0] == kind], objects)
        if point:
            points.append(point)
        reasons.add(reason)
    reason = '' if points else next(r for r in ('conflict', 'unsupported', 'incomplete', 'missing') if r in reasons)
    return points, reason


def _references(db, slope):
    """Only an explicitly filed district may supply an area marker, never an endpoint."""
    from .slope_identity import same_scope_since
    parts = ('province', 'city', 'county_or_district')
    values = {}
    for row in db.execute("""SELECT field_code,raw_value,source,context FROM attribute_records
            WHERE slope_id=? AND subject_id IS NULL AND entry_kind='dossier' AND status='adopted'
            AND field_code IN (?,?,?)""", (slope['id'], *('administrative_division.' + k for k in parts))):
        context = json.loads(row['context'])
        if not same_scope_since(slope, context.get('identity_revision')):
            continue
        part = row['field_code'].split('.')[1]
        value = json.loads(row['raw_value'])
        if not isinstance(value, str) or not value.strip():
            continue
        if part in values and value != values[part]:
            return []
        values[part] = value
        if part == 'county_or_district':
            source = json.loads(row['source'])
    if 'county_or_district' not in values:
        return []
    address = ''.join(values.get(part, '') for part in parts)
    ref = dict(kind='reference', address=address, basis='仅定位到区县 · '+address,
               quote=source.get('basis') or source.get('original_description') or address)
    if source['kind']=='document_excerpt' and source.get('references'):
        citation = source['references'][0]
        ref.update(source=source['source_hash'], page=citation['physical_page'], quote=citation['quote'])
    return [ref]


def catalog(paths):
    """Avoid opening dossiers or PDFs for slopes without coordinate attributes."""
    slopes = []
    with lib.database(paths) as db, attrs.PdfChecks(paths, db=db) as checks:
        db.execute('BEGIN')
        inputs = None
        rows = db.execute('''
            SELECT s.*, EXISTS (
                SELECT 1 FROM attribute_records v WHERE v.slope_id=s.id
                AND v.status='adopted' AND v.entry_kind='dossier' AND v.field_code IN (?,?,?,?,?,?)
            ) AS has_coordinates
            FROM slopes s ORDER BY s.id''', tuple(_FIELDS)).fetchall()
        for row in rows:
            points, reason = [], 'missing'
            if row['has_coordinates']:
                inputs = inputs or lib.DetailInputs(db, paths)
                detail = lib.detail(paths, slope_id=row['id'], db=db, inputs=inputs, compact=True)
                records = attrs._stored(db, row['id'])
                coordinates = [v for v in records if v['entry_kind']=='dossier' and v['status']=='adopted' and v['field_code'] in _FIELDS]
                view = attrs._view(paths, detail, coordinates, inputs.compiled, checks)
                objects = {s['id']: s['snapshot']['object'] for s in detail['sources']}
                points, reason = _points(view['adopted_records'], objects=objects)
            slopes.append({'id': row['id'], 'revision': row['revision'], 'points': points, 'reason': reason})
            if not points and (refs := _references(db, row)):
                slopes[-1]['references'] = refs
    return {'slopes': slopes}
