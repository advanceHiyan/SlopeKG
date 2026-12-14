"""Synthetic PDF layout checks, independent of route names, chainages and filenames."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from unittest.mock import Mock

import fitz

from slopekg.library import slope_library as library
from slopekg.library.figure_catalog import build_catalog, photo_preview_box
from slopekg.recognition.recognition_scope import figure
from tests.support import workspace_paths


def place(page, rect, pixels=(120, 80)):
    pixmap = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, *pixels), False)
    pixmap.clear_with(96)
    page.insert_image(fitz.Rect(rect), pixmap=pixmap, keep_proportion=False)


class FigureCatalogTests(unittest.TestCase):
    def setUp(self):
        self.pdf = fitz.open()
        self.addCleanup(self.pdf.close)
        self.page = self.pdf.new_page(width=800, height=600)

    def test_drawing_does_not_scan_vector_sheet_for_embedded_fragments(self):
        page = Mock()
        page.get_image_info.side_effect = AssertionError('do not enumerate drawing fragments')
        sheet = figure(1, [.06, .04, .94, .96], kind='drawing', caption='断面图')
        self.assertEqual(build_catalog([page], [1], [sheet, dict(sheet)]), [sheet])

    def test_caption_and_original_frame_survive_unique_photo_alignment(self):
        place(self.page, (80, 60, 320, 240))
        place(self.page, (410, 60, 680, 240))
        photo = figure(1, [.12, .17, .43, .47], kind='photo', caption='图3 现场全貌')
        before = deepcopy(photo)
        saved, extra = build_catalog(self.pdf, [1], [photo])
        self.assertEqual(photo, before)
        self.assertEqual(saved['original_bbox'], before['bbox'])
        self.assertEqual(saved['caption'], before['caption'])
        self.assertEqual(saved['slope_binding'], 'unconfirmed')
        for actual, expected in zip(saved['bbox'], [.1, .1, .4, .4]):
            self.assertAlmostEqual(actual, expected)
        self.assertEqual(extra['kind'], 'embedded_visual_unclassified')
        self.assertAlmostEqual(extra['bbox'][0], 410 / 800)

    def test_same_caption_does_not_merge_different_panels(self):
        place(self.page, (80, 60, 320, 240))
        place(self.page, (320, 60, 560, 240))
        panels = [figure(1, box, kind='photo', caption='现场照片') for box in (
            [.09, .11, .39, .42], [.4, .11, .71, .42])]
        saved = build_catalog(self.pdf, [1], panels)
        self.assertEqual(len(saved), 2)
        self.assertEqual(saved[0]['bbox'][2], saved[1]['bbox'][0])
        group = figure(1, [.1, .1, .7, .4], kind='photo', caption='两张共题')
        self.assertEqual(build_catalog(self.pdf, [1], [group]), [group])
        self.assertEqual(photo_preview_box(self.page, [group], 0), group['bbox'])

    def test_single_raster_with_two_declared_panels_never_replaces_both(self):
        place(self.page, (80, 60, 560, 240))
        panels = [figure(1, box, kind='photo') for box in (
            [.1, .1, .4, .4], [.4, .1, .7, .4])]
        self.assertEqual(build_catalog(self.pdf, [1], panels), panels)
        self.assertEqual(photo_preview_box(self.page, panels, 1), panels[1]['bbox'])

    def test_scan_and_rules_are_not_promoted_to_photos(self):
        place(self.page, (0, 0, 800, 600))
        place(self.page, (80, 50, 680, 53))
        place(self.page, (80, 50, 250, 180), pixels=(1, 1))
        self.assertFalse(build_catalog(self.pdf, [1], []))
        inline = figure(1, [.1, .08, .7, .45], caption='表中照片', kind='photo')
        self.assertEqual(build_catalog(self.pdf, [1], [inline]), [inline])

    def test_scan_split_into_page_wide_bands_is_not_a_photo_album(self):
        for top in range(30, 570, 90):
            place(self.page, (40, top, 760, top + 90))
        self.assertFalse(build_catalog(self.pdf, [1], []))
        self.page.set_rotation(90)
        self.assertFalse(build_catalog(self.pdf, [1], []))

    def test_rotated_image_uses_display_coordinates_and_keeps_page_selection(self):
        place(self.page, (80, 60, 320, 240))
        self.page.set_rotation(90)
        self.pdf.new_page()
        [item] = build_catalog(self.pdf, [1], [figure(2, [0, 0, 1, 1])])
        self.assertEqual(item['page'], 1)
        for actual, expected in zip(item['bbox'], [.6, .1, .9, .4]):
            self.assertAlmostEqual(actual, expected)

    def test_saved_reference_index_survives_legacy_preview(self):
        with TemporaryDirectory() as root:
            paths = workspace_paths(Path(root))
            folder = library.folder(paths) / 'sources'
            folder.mkdir(parents=True)
            place(self.page, (80, 60, 320, 240))
            pdf = self.pdf.tobytes()
            import hashlib
            sha = hashlib.sha256(pdf).hexdigest()
            path = folder / (sha + '.pdf')
            path.write_bytes(pdf)
            items = [figure(1, [.1, .1, .4, .4], kind='embedded_visual_unclassified'),
                     figure(1, [.11, .15, .37, .35], kind='photo', caption='已保存图题')]
            raw = json.dumps({'figures': items})
            with library.database(paths) as db:
                db.execute("INSERT INTO sources VALUES (?, 'anonymous.pdf', ?, 1)", (sha, len(pdf)))
                db.execute("INSERT INTO snapshots VALUES ('old', 'agent', 'run', ?, 'then', ?)",
                           (sha, raw))
            for field in (False, True):
                png = library.figure_image(paths, 'old', 1, field_photo=field)
                image = fitz.Pixmap(png)
                self.assertLessEqual(abs(image.width - 540), 1)
                self.assertLessEqual(abs(image.height - 405), 1)
            with library.database(paths) as db:
                self.assertEqual(db.execute('SELECT payload FROM snapshots').fetchone()[0], raw)
            self.assertEqual(list(folder.iterdir()), [path])
