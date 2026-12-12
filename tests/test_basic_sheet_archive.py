"""Basic parsing must retain scans, table rows and unresolved vector pages."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import fitz

from slopekg.basic_scan.parsers import PdfParser, classify_page
from slopekg.recognition.recognition_scope import figure


class BasicSheetArchiveTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.parser = PdfParser(root)
        self.source = root / "施工图.pdf"
        with fitz.open() as pdf:
            for number in range(1, 5):
                page = pdf.new_page(width=800, height=600)
                if number == 1:
                    with fitz.open() as scan:
                        form = scan.new_page()
                        form.insert_text((50, 50), "Station   Height   Rock")
                        page.insert_image(page.rect, stream=form.get_pixmap().tobytes("png"))
                if number == 2:
                    page.insert_text((30, 45), "K123+456  10 m  Rock")
                if number == 4:
                    page.insert_text((730, 25), "4")
                for line in range(22):
                    y = 60 + 20 * line
                    page.draw_line((20, y), (780, y))
            pdf.save(self.source)

    def test_only_planned_sheet_is_archived_and_all_pages_report_progress(self):
        sheet = figure(4, [0, 0, 1, 1], kind="drawing", caption="断面图")
        progress = []
        with patch("slopekg.basic_scan.parsers.plan_sheets", return_value={4: sheet}) as planner:
            result = self.parser.parse(self.source, page_callback=progress.append)
        planner.assert_called_once()
        self.assertEqual(planner.call_args.args[1], [1, 2, 3, 4])
        self.assertEqual(progress, [1, 2, 3, 4])
        self.assertEqual([p["archived_figures"] for p in result.pages], [[], [], [], [sheet]])
        self.assertEqual(result.pages[3]["page_type"], "drawing")
        self.assertEqual([(b["page"], b["text"]) for b in result.text_blocks], [(2, "K123+456 10 m Rock")])
        self.assertEqual([t["page"] for t in result.ocr_tasks], [1, 2, 3])
        self.assertTrue(all(t["region"] == "full_page" for t in result.ocr_tasks))

    def test_planner_receives_only_requested_physical_pages_and_not_generic_input(self):
        with patch("slopekg.basic_scan.parsers.plan_sheets", return_value={}) as planner:
            self.parser.parse(self.source, selected_pages=[4, 2])
            self.parser.parse(self.source, text_sample_pages=2)
            self.parser.parse(self.source, generic=True, selected_pages=[2])
        self.assertEqual([call.args[1] for call in planner.call_args_list], [[2, 4], [1, 2]])

    def test_no_geometry_backend_keeps_vector_and_scanned_rows_eligible_for_ocr(self):
        with patch.dict("sys.modules", {"cv2": None}):
            result = self.parser.parse(self.source)
        self.assertFalse(any(p["archived_figures"] for p in result.pages))
        self.assertEqual([t["page"] for t in result.ocr_tasks], [1, 2, 3, 4])

    def test_native_heading_does_not_disable_ocr_for_a_scanned_table(self):
        text = "调查表 一览表 序号"
        row = classify_page(kind="勘察报告", page_no=2, page_count=2, text=text, text_chars=len(text),
                            image_count=1, drawing_count=22, width=800, height=600)
        self.assertEqual(row["page_type"], "table")
        self.assertIn("table_extractor", row["processing_strategy"])
        self.assertTrue(row["needs_ocr"])
        self.assertEqual(row["ocr_region"], "full_page")

    def test_short_native_note_survives_and_failed_geometry_is_not_blank(self):
        args = dict(kind="资料", page_no=1, page_count=1, image_count=0, drawing_count=0, width=800, height=600)
        native = classify_page(**args, text="坡度30°", text_chars=5)
        self.assertEqual(native["page_type"], "native_text")
        failed = classify_page(**args, text="", text_chars=0, geometry_unavailable=True)
        self.assertTrue(failed["needs_ocr"])
        blank = classify_page(**args, text="", text_chars=0)
        self.assertEqual(blank["page_type"], "blank")
        self.assertFalse(blank["needs_ocr"])
