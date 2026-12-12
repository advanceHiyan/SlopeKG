"""Worker-facing excerpts and photo leads. This projection cannot change source bindings."""
import re

from .slope_identity import normalized


def photo_rectangle(page, clip):
    """Expand a clipped thumbnail to a single matching embedded photo, never a scan."""
    import fitz
    if page.rotation or clip.is_empty:
        return clip
    matches = []
    for image in page.get_image_info():
        box = fitz.Rect(image['bbox']) & page.rect
        if box.is_empty or box.get_area() >= 0.8 * page.rect.get_area():
            continue
        overlap = (box & clip).get_area()
        # Require a substantial overlap in both directions. Adjacent panels or
        # tiled images are ambiguous; retain the archived region in that case.
        if overlap >= .3 * max(box.get_area(), clip.get_area()):
            matches.append(box)
    return matches[0] if len(matches) == 1 else clip


def same_range(caption, attributes):
    """Only offer a caption with one explicit, exact range and no conflicting side/road."""
    text = normalized(caption)
    points = re.findall(r'K?(\d+)\+(\d+(?:\.\d+)?)', text)
    if len(points) != 2 or any(float(m) >= 1000 for _, m in points):
        return False
    if [int(k)*1000+float(m) for k, m in points] != [
            attributes.get('start_station_m'), attributes.get('end_station_m')]:
        return False
    roads = set(re.findall(r'[GSXYCZ]\d{2,5}', text))
    sides = {s+'侧' for s in '左右' if s in text}
    return (not roads or roads == {normalized(attributes.get('route_code'))}) and (
        not sides or sides == {attributes.get('side')})


def project(detail, selection):
    if detail['slope']['identity_status'] != 'confirmed':
        raise ValueError('这处边坡还没有确认位置')
    keys = ('label', 'document', 'field', 'quote', 'page', 'source_hash', 'snapshot_id',
            'source_kind', 'admissible', 'identity_ready', 'review_status')
    rows = []
    for row in selection['evidence']:
        if (row.get('source_kind') != 'document_excerpt' or not row.get('admissible')
                or not row.get('identity_ready') or row.get('issues')):
            continue
        entry = {key: row.get(key) for key in keys}
        scope = row.get('reported_scope') or {}
        entry['reported_scope'] = {key: scope.get(key) for key in ('scope', 'condition', 'time')
                                   if isinstance(scope.get(key), str)}
        rows.append(entry)
    pages = {(r['snapshot_id'], r['page']) for r in rows}
    photos, seen = [], set()
    for source in detail['sources']:
        if not source['identity_ready'] or not source['versions']:
            continue
        version = source['versions'][0]
        if version['id'] in seen:
            continue
        seen.add(version['id'])
        for index, figure in enumerate(version.get('figures', [])):
            if (figure.get('kind') == 'photo' and (version['id'], figure.get('page')) in pages
                    and same_range(figure.get('caption'), detail['identity']['attributes'])):
                photos.append({'caption': figure['caption'], 'index': index,
                               'snapshot_id': version['id'], 'page': figure['page']})
    return {'slope_id': detail['slope']['id'], 'identity_revision': detail['identity']['revision'],
            'has_sources': bool(detail['sources']), 'evidence': rows, 'photos': photos}
