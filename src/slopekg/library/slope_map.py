"""Read only confirmed, adopted endpoint coordinates for the slope map."""
from collections import defaultdict
import re

from . import slope_attributes as attrs, slope_library as lib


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
    if unit.lower() not in ('', '度', '°', 'deg', 'degree', 'degrees', '十进制度'):
        return None
    # The dictionary allows projected X/Y too. Never infer a CRS, parse a
    # prefix of a range, or silently swap axes to make an invalid value fit.
    if isinstance(raw, str) and re.fullmatch(r'[+-]?[0-9]+(?:\.[0-9]+)?', raw.strip()):
        raw = float(raw)
    limit = 180 if part == 'x_or_longitude' else 90
    if type(raw) in (int, float) and -limit <= raw <= limit:
        return raw
    return None


def _origin(record):
    source = record['source']
    if source['kind'] == 'document_excerpt':
        # Quotes for the individual cells may differ on the same table page.
        pages = sorted({r['physical_page'] for r in source['references']})
        source = [source['source_hash'], source['binding_id'], source['binding_revision'],
                  source['snapshot_id'], pages]
    return lib.digest([source, record['item_key'], record['fact_scope']])


def _endpoint(kind, records):
    if not records:
        return None, 'missing'
    if any(not r['admissible'] for r in records):
        return None, 'conflict'
    groups = defaultdict(set)
    values = {}
    for record in records:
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


def _points(records):
    points, reasons = [], set()
    for kind in ('start', 'end'):
        point, reason = _endpoint(kind, [r for r in records if _FIELDS[r['field_code']][0] == kind])
        if point:
            points.append(point)
        reasons.add(reason)
    reason = '' if points else next(r for r in ('conflict', 'unsupported', 'incomplete', 'missing') if r in reasons)
    return points, reason


def catalog(paths):
    """Avoid opening dossiers or PDFs for slopes without coordinate attributes."""
    slopes = []
    with lib.database(paths) as db, attrs.PdfChecks(paths, db=db) as checks:
        db.execute('BEGIN')
        inputs = None
        rows = db.execute('''
            SELECT s.id, COALESCE(p.revision, 0) AS revision, EXISTS (
                SELECT 1 FROM attribute_versions v WHERE v.slope_id=s.id
                AND json_extract(v.payload, '$.field_code') IN (?,?,?,?,?,?)
            ) AS has_coordinates
            FROM slopes s LEFT JOIN slope_identity_profiles p ON p.slope_id=s.id
            WHERE s.identity_status='confirmed' ORDER BY s.id''', tuple(_FIELDS)).fetchall()
        for row in rows:
            points, reason = [], 'missing'
            if row['has_coordinates']:
                inputs = inputs or lib.DetailInputs(db, paths)
                detail = lib.detail(paths, slope_id=row['id'], db=db, inputs=inputs, compact=True)
                versions, reviews = attrs._stored(db, row['id'])
                coordinates = [v for v in versions if v['field_code'] in _FIELDS]
                view = attrs._view(paths, detail, coordinates, reviews, inputs.compiled, checks)
                points, reason = _points(view['adopted_records'])
            slopes.append({'id': row['id'], 'revision': row['revision'], 'points': points, 'reason': reason})
        # DetailInputs may seed legacy graph entries. Map reads must never persist them.
        db.rollback()
    return {'slopes': slopes}
