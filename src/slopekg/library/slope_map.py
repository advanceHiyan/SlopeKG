"""Read only confirmed, adopted endpoint coordinates for the slope map."""
from collections import defaultdict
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


_CONTROL = re.compile(r'控制点|水准点|导线点|监测点|测量基点|测站|钻孔|勘探孔|孔口坐标|'
                      r'(?:项目|工程|工区|测区|勘查区|勘察区)(?:区)?(?:中心|范围|坐标|经纬度)|'
                      r'(?:control|survey|monitoring)[ _-]?point|bore[ _-]?hole|project[ _-]?cent(?:er|re)', re.I)
_OWNER = re.compile(r'(?P<other>'+_CONTROL.pattern+r')|(?P<start>边坡起点)|(?P<end>边坡[止终]点)', re.I)


def _coordinate_basis(record, text):
    """An adjacent borehole cannot supply a missing axis in a mixed field note."""
    if not _CONTROL.search(text):
        return True
    kind, part = _FIELDS[record['field_code']]
    labels = list(_OWNER.finditer(text))
    for i, label in enumerate(labels):
        if label.lastgroup != kind:
            continue
        fragment = text[label.end():labels[i+1].start() if i+1<len(labels) else len(text)]
        if part == 'crs':
            codes = re.findall(r'WGS[ -]?84|EPSG\s*:\s*4326|GCJ[ -]?02', fragment, re.I)
            if any(_coordinate(part, code, '') == _coordinate(part, record['raw_value'], '') for code in codes):
                return True
        else:
            value = _coordinate(part, record['raw_value'], record['unit'].strip())
            if value is not None and any(float(x)==value for x in re.findall(r'[+-]?\d+(?:\.\d+)?',fragment)):
                return True
    return False


def _is_endpoint(record, objects):
    """A source binding can describe a child such as a survey monument."""
    source = record['source']
    subject = record['fact_scope'].get('subject') or {}
    candidate = record.get('candidate_reference') or {}
    scope = [subject.get('part_raw'), record.get('item_key'), candidate.get('raw_field')]
    if any(_CONTROL.search(str(value or '')) for value in scope):
        return False
    if source['kind'] in {'manual','field_observation'}:
        basis = source.get('basis') if source['kind']=='manual' else source.get('original_description')
        return bool(basis) and _coordinate_basis(record,basis)
    if source['kind'] != 'document_excerpt' or not source.get('source_record_id'):
        return False
    if not _coordinate_basis(record,'\n'.join(r.get('quote','') for r in source.get('references',[]))):
        return False
    obj = (objects or {}).get(source['binding_id'])
    if not obj or _CONTROL.search(obj['label']) or _CONTROL.search(str(obj['kind'])):
        return False
    if slope_kind(obj['kind']) and not obj.get('context_only'):
        return True
    kind = _FIELDS[record['field_code']][0]
    return obj['kind'] in ({'起点', '边坡起点', 'start_point', 'slope_start'} if kind == 'start'
                           else {'终点', '止点', '边坡终点', 'end_point', 'slope_end'})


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


def catalog(paths):
    """Avoid opening dossiers or PDFs for slopes without coordinate attributes."""
    slopes = []
    with lib.database(paths) as db, attrs.PdfChecks(paths, db=db) as checks:
        db.execute('BEGIN')
        inputs = None
        rows = db.execute('''
            SELECT s.id, s.revision, EXISTS (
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
    return {'slopes': slopes}
