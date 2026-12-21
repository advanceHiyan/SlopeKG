"""Shared recognition scope: document illustrations are attachments, scans are input."""
IMAGE_POLICY = 'archive_figures_recognize_scanned_tables_v1'


def normalized_box(box):
    return (isinstance(box, (list, tuple)) and len(box) == 4
            and all(type(v) in (int, float) for v in box)
            and 0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1)


def figure(page, box, *, caption='', kind='figure'):
    if type(page) is not int or page < 1 or not normalized_box(box):
        raise ValueError('Invalid archived figure page or region')
    return {'page': page, 'bbox': list(box), 'caption': str(caption), 'kind': kind,
            'status': 'archived_without_interpretation', 'slope_binding': 'unconfirmed'}
