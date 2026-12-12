"""Conservative, page-local fast path for framed vector engineering sheets.

Use PDF coordinates after rotation. A directory, filename, position, sparse text
or drawing count alone is never permission to skip a page. The preview is only
for layout checks and is not stored or sent to an OCR / language model.
"""
import logging
import re

from .recognition_scope import figure

POLICY = 'framed-vector-sheet-v1'
log = logging.getLogger(__name__)


def _bands(np, pixels):
    """Merge the adjacent pixels of each rule into a single coordinate."""
    coords = np.flatnonzero(pixels)
    return [int(line.mean()) for line in np.split(coords, np.flatnonzero(np.diff(coords) > 3) + 1)
            if line.size]


def _has_grid(cv, np, horizontal, vertical):
    # A table needs recurrent intersections. Merely counting parallel lines
    # would reject contour maps and section profiles with elevation ticks.
    kernel = np.ones((3, 3), np.uint8)
    cross = cv.dilate(horizontal, kernel) & cv.dilate(vertical, kernel)
    _, _, _, points = cv.connectedComponentsWithStats(cross)
    if len(points) < 13:
        return False
    # Work on a bounded projection, not a quadratic intersection matrix.
    counts = np.zeros(horizontal.shape, np.uint8)
    x, y = points[1:].astype(int).T
    counts[y, x] = 1
    rows = _bands(np, counts.any(axis=1))
    if len(rows) < 4:
        return False
    aligned = np.array([counts[max(0, r-3):r+4].any(axis=0) for r in rows], np.uint8)
    aligned = cv.dilate(aligned, np.ones((1, 5), np.uint8))
    cols = _bands(np, aligned.sum(axis=0) >= 4)
    return len(cols) >= 3 and (aligned[:, cols].sum(axis=1) >= 3).sum() >= 4


def _has_prose(cv, np, ink, rules):
    # Even outlines of printed characters (no text layer) can be a note.
    # Remove ruling lines, join nearby glyphs, look for aligned text rows.
    text = ink & ~cv.dilate(rules, np.ones((3, 3), np.uint8))
    joined = cv.dilate(text, np.ones((3, 11), np.uint8))
    h, w = joined.shape
    lines = []
    for x, y, width, height, area in cv.connectedComponentsWithStats(joined)[2][1:]:
        if width < .055*w or not .008*h <= height <= .035*h or width < 5*height or area < .45*width*height:
            continue
        if any(abs(x-u) < .025*w and 0 < abs(y-v) < .055*h and abs(height-size) < .009*h
               for u, v, size in lines):
            return True
        lines.append((x, y, height))
    return False


def _framed_plot(page, cv, np):
    import fitz
    if page.rect.width < 1.1 * page.rect.height or page.rect.height < 1:
        return False
    # Only a lone margin folio is compatible with a pure plot. Any words,
    # units, multiple numeric fields or unlocated text require normal reading.
    words = page.get_text('words')
    if words:
        if len(words) != 1 or not re.fullmatch(r'[0-9]{1,5}', words[0][4]):
            return False
        position = fitz.Rect(words[0][:4]) * page.rotation_matrix
        if position.y0 < .90*page.rect.height and position.y1 > .10*page.rect.height:
            return False

    # get_images misses inline / tiled scans. Inspect actual draw operations.
    paths, raster_area = 0, 0
    for kind, rect in page.get_bboxlog():
        if kind == 'fill-image':
            box = (fitz.Rect(rect) * page.rotation_matrix) & page.rect
            raster_area += box.get_area()
            if (box.width > 1 and box.height > 1) or raster_area > .01 * page.rect.get_area():
                return False
        elif kind in ('fill-path', 'stroke-path'):
            paths += 1
    if paths < 1000:
        return False

    scale = 1600 / page.rect.width
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), colorspace=fitz.csGRAY, alpha=False)
    gray = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width)
    h, w = gray.shape
    ink = (gray < 210).astype(np.uint8)
    rows = _bands(np, ink.sum(axis=1) > .70*w)
    cols = _bands(np, ink.sum(axis=0) > .70*h)
    if len(rows) < 3 or len(cols) < 2:
        return False
    top, bottom = rows[0], rows[-1]
    left, right = cols[0], cols[-1]
    if bottom-top < .80*h or right-left < .78*w:
        return False
    # Require a full-width segmented title strip *and* a drawing area.
    vertical = cv.morphologyEx(ink, cv.MORPH_OPEN, np.ones((max(10, h//40), 1), np.uint8))
    horizontal = cv.morphologyEx(ink, cv.MORPH_OPEN, np.ones((1, w//32), np.uint8))
    strip = rows[-2]
    if not .02*h <= bottom-strip <= .10*h:
        return False
    if len(_bands(np, vertical[strip:bottom, left:right].sum(axis=0) > .75*(bottom-strip))) < 5:
        return False
    body = np.s_[top+4:strip-4, left+4:right-4]
    if _has_grid(cv, np, horizontal[body], vertical[body]):
        return False
    if _has_prose(cv, np, (gray[body] < 155).astype(np.uint8), (horizontal | vertical)[body]):
        return False
    # Demand non-orthogonal detail in the body, not just a frame or a form.
    return _has_slopes(cv, np, ink[body])


def _has_slopes(cv, np, ink):
    lines = cv.HoughLinesP(ink, 1, np.pi/180, 35, minLineLength=45, maxLineGap=3)
    if lines is None:
        return False
    delta = np.abs(lines[:, 0, 2:] - lines[:, 0, :2])
    return int((delta.min(axis=1) > 5).sum()) >= 3


def _bookmarks(pdf):
    result = {}
    for _, title, number in pdf.get_toc():
        # PDF outline labels are navigation hints only. Never infer which
        # slope owns a sheet or borrow a neighbouring page's title.
        title = title.split('|:*|', 1)[0].strip()
        if number > 0 and re.search(r'图|[Kk]\s*\d+\s*\+', title) and not title.lower().endswith('.pdf'):
            result.setdefault(number, set()).add(title)
    return {p: titles.pop() for p, titles in result.items() if len(titles) == 1}


def plan_sheets(pdf, selected_pages):
    """Return an archive for positively identified pages only, keyed by physical page."""
    try:
        import cv2 as cv
        import numpy as np
    except (ImportError, OSError, RuntimeError):
        log.warning('图纸版面检测不可用，所有选页继续正常识别')
        return {}
    try:
        bookmarks = _bookmarks(pdf)
    except Exception:
        bookmarks = {}
    result = {}
    for number in selected_pages:
        try:
            if _framed_plot(pdf[number-1], cv, np):
                result[number] = dict(figure(number, [0, 0, 1, 1], kind='drawing'),
                                      archive_policy=POLICY, bookmark=bookmarks.get(number, ''))
        except Exception:
            log.warning('无法确认第 %s 页为纯图纸，保留正常识别', number, exc_info=True)
    return result
