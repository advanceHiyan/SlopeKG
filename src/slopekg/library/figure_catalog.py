"""Reconcile declared figure regions with PDF image placements, without reading pixels."""
from collections import defaultdict

import fitz

from ..recognition.recognition_scope import figure, normalized_box


_EMBEDDED = 'embedded_visual_unclassified'
_SHEET_SPAN = .75


def _sheet(rect):
    # An engineering drawing often has a border and a title block inside the margins.
    return min(rect.width, rect.height) >= _SHEET_SPAN


def _scan_bands(regions):
    """Exclude edge-to-edge scan tiles only if their combined footprint spans a page."""
    groups = [(rect, [i]) for i, rect in enumerate(regions)]
    for axis in (0, 1):
        bands = defaultdict(list)
        across = 1 - axis
        for rect, members in groups:
            edges = (round(rect[across], 3), round(rect[across + 2], 3))
            bands[edges].append((rect, members))
        groups = []
        for band in bands.values():
            span = None
            for rect, members in sorted(band, key=lambda pair: pair[0][axis]):
                if span is None or abs(rect[axis] - span[axis + 2]) > .001:
                    span = fitz.Rect(rect)
                    groups.append((span, list(members)))
                else:
                    span.include_rect(rect)
                    groups[-1][1].extend(members)
    return {i for span, members in groups if _sheet(span) for i in members}


def _placements(page):
    """Coordinates in PDF image metadata are unrotated, the user sees the rotated page."""
    bounds = page.rect
    rotation = page.rotation_matrix
    seen = set()
    for image in page.get_image_info():
        rect = (fitz.Rect(image['bbox']) * rotation) & bounds
        if rect.is_empty:
            continue
        box = (rect.x0 / bounds.width, rect.y0 / bounds.height,
               rect.x1 / bounds.width, rect.y1 / bounds.height)
        region = fitz.Rect(box)
        # Exclude scan backgrounds, single-pixel rules and narrow strips. A tiled
        # photo with a declared box remains available through that box.
        if (_sheet(region) or min(region.width, region.height) < .02
                or min(image.get('width', 2), image.get('height', 2)) <= 1 or box in seen):
            continue
        seen.add(box)
        yield region


def _reconcile(page, entries):
    """Find one-to-one matches. An ambiguous panel keeps its original frame and title."""
    declared = {i: fitz.Rect(item['bbox']) for i, item in entries
                if item.get('kind') != _EMBEDDED and normalized_box(item.get('bbox'))}
    if any(_sheet(rect) for rect in declared.values()):
        return {}, []

    regions = list(_placements(page))
    bands = _scan_bands(regions)
    regions = [r for j, r in enumerate(regions) if j not in bands]
    hits = defaultdict(list)
    owners = defaultdict(list)
    for i, rect in declared.items():
        for j, region in enumerate(regions):
            overlap = (rect & region).get_area()
            # A contained component also counts as competition. Do not mistake
            # part of a montage for the entire captioned image, or vice versa.
            if overlap >= .3 * min(rect.get_area(), region.get_area()):
                hits[i].append(j)
                owners[j].append(i)

    aligned = {}
    for i, item in entries:
        if (item.get('kind') != 'photo' or item.get('slope_binding', 'unconfirmed') != 'unconfirmed'
                or len(hits[i]) != 1):
            continue
        j = hits[i][0]
        rect, region = declared[i], regions[j]
        if (len(owners[j]) == 1
                and (rect & region).get_area() >= .3 * max(rect.get_area(), region.get_area())):
            aligned[i] = list(region)
    return aligned, [list(r) for j, r in enumerate(regions) if not owners[j]]


def build_catalog(pdf, selected, archived_figures):
    """Create a new catalog only. Preserve recognition inputs and all distinct captions."""
    pages = {n for n in selected if type(n) is int and 1 <= n <= len(pdf)}
    assets, by_page = [], defaultdict(list)
    for item in archived_figures:
        number = item.get('page')
        if type(number) is not int or number not in pages:
            continue
        if item.get('kind') == _EMBEDDED and item.get('slope_binding', 'unconfirmed') == 'unconfirmed':
            continue
        if any(other == item for _, other in by_page[number]):
            continue
        by_page[number].append((len(assets), item))
        assets.append(dict(item))
    for number in sorted(pages):
        aligned, unmatched = _reconcile(pdf[number - 1], by_page[number])
        for index, box in aligned.items():
            asset = assets[index]
            if box != asset['bbox']:
                asset.update(original_bbox=asset['bbox'], bbox=box)
        for box in unmatched:
            assets.append(figure(number, box, kind=_EMBEDDED))
    return assets


def photo_preview_box(page, assets, index):
    """Refine a legacy preview on demand. Never reorder or edit a saved snapshot."""
    asset = assets[index]
    if (asset.get('kind') != 'photo' or 'original_bbox' in asset
            or asset.get('slope_binding', 'unconfirmed') != 'unconfirmed'):
        return asset['bbox']
    entries = [(i, item) for i, item in enumerate(assets) if item.get('page') == asset['page']]
    aligned, _ = _reconcile(page, entries)
    return aligned.get(index, asset['bbox'])
