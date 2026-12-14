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
    if not detail['identity']['revision']:
        raise ValueError('这处边坡还没有确认位置')
    rows = []
    for row in selection['evidence']:
        if (not row.get('admissible') or not row.get('identity_ready') or row.get('issues')
                or row.get('review_status') != 'archive_adopted'):
            continue
        scope = row['fact_scope']
        labels = (row['item_key'], scope['subject']['part_raw'], scope.get('mode'), scope.get('symbol'),
                  scope['scenario']['raw'], scope['observation_time']['raw'])
        label = ' · '.join(dict.fromkeys(filter(None, labels)))
        for source in [row['source'], *row.get('supporting_sources', [])]:
            if source['kind'] != 'document_excerpt':
                continue
            pages = {}
            for ref in source['references']:
                pages.setdefault(ref['physical_page'], []).append(ref['quote'])
            for page, quotes in pages.items():
                rows.append({'source_kind': source['kind'], 'document': source['document'],
                             'snapshot_id': source['snapshot_id'], 'source_hash': source['source_hash'],
                             'page': page, 'quote': ' … '.join(dict.fromkeys(quotes)),
                             'label': label, 'field': row['field'], 'field_code':row['field_code'],
                             'value': row['value'], 'unit': row['unit'], 'stage': scope.get('stage',''),
                             'role':scope.get('role',''), 'admissible': True, 'identity_ready': True,
                             'review_status': row['review_status']})
    pages = {(r['snapshot_id'], r['page']) for r in rows}
    photos, seen = [], set()
    for source in detail['sources']:
        if not source['identity_ready']:
            continue
        version = source['snapshot']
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
