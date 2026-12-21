"""Display coordinates, text evidence and unit matching for document reading."""
from pathlib import Path
import tempfile
import unittest

import fitz
from PIL import Image, ImageDraw

from slopekg.recognition.page_evidence import ContractError, PageDocument, bbox, image_line_cells, normalized_box
from slopekg.recognition.text_evidence import literal_supported, unit_supported


class SourceEvidenceTests(unittest.TestCase):
    def test_pdf_native_lines_and_ocr_use_display_rotation_without_changing_the_pdf(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / 'source.pdf'
            with fitz.open() as pdf:
                page = pdf.new_page(width=600, height=400)
                page.insert_text((30, 80), 'Native line with a complete ending.')
                page.set_rotation(90)
                pdf.save(path)
            source = path.read_bytes()
            doc = PageDocument(path, root / 'assets')
            try:
                info = doc.page_info(1)
                self.assertEqual((info['original_rotation'], info['width'], info['height']), (90, 400, 600))
                line, = doc.native_line_evidence(1)
                self.assertEqual(line['text'], 'Native line with a complete ending.')
                self.assertGreater(line['bbox'][0], .7)
                self.assertAlmostEqual(line['bbox'][1], .05)
                raw = doc.pdf[0].get_text('dict')['blocks'][0]['lines'][0]['bbox']
                frame = {**info, 'rotation': 90, 'rotation_matrix': list(doc.pdf[0].rotation_matrix)}
                ocr = normalized_box({'bbox': raw, 'task_id': 'ocr'}, frame)
                self.assertEqual(ocr, [round(v, 6) for v in line['bbox']])
                same = normalized_box({'bbox': list(fitz.Rect(raw) * doc.pdf[0].rotation_matrix),
                                       'task_id': 'ocr', 'bbox_coordinate_frame': 'display_pdf_points'}, frame)
                self.assertEqual(same, ocr)
                self.assertIsNone(normalized_box({'bbox': raw, 'task_id': 'ocr'}, {**frame, 'rotation_matrix': None}))
            finally:
                doc.close()
            self.assertEqual(path.read_bytes(), source)

    def test_invalid_or_unknown_ocr_coordinates_are_not_used(self):
        page = {'width': 1, 'height': 1}
        for box in ([0, 0, 2, 1], [-1, 0, 1, 1], [1, 0, 0, 1], [0, 0, float('nan'), 1]):
            with self.subTest(box=box):
                self.assertIsNone(normalized_box({'bbox': box}, page))
        self.assertIsNone(normalized_box({'bbox': [0, 0, 1, 1], 'bbox_coordinate_space': 'pixels'}, page))

    def test_source_crop_budget_and_cache_preserve_original_coordinates(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'sheet.pdf'
            with fitz.open() as pdf:
                page = pdf.new_page(width=600, height=400)
                page.insert_text((50, 80), 'sample')
                page.set_rotation(90)
                pdf.save(path)
            doc = PageDocument(path, Path(directory) / 'assets')
            try:
                whole = doc.render(1, edge=800)
                options = dict(region=[.1, .1, .3, .3], edge=2000, rotation=90, max_pixels=3000000)
                crop = doc.render(1, **options)
                self.assertGreater(max(crop.width, crop.height), max(whole.width, whole.height))
                self.assertLessEqual(crop.width * crop.height, 3010000)
                self.assertIn('bbox=[0.1, 0.1, 0.3, 0.3]', crop.label)
                self.assertEqual(doc.render(1, **options), crop)
                self.assertEqual(len(list(Path(directory).rglob('*.png'))), 2)
            finally:
                doc.close()

    def test_units_and_formula_powers_keep_their_meaning(self):
        self.assertTrue(literal_supported('平均高度0.8m，坡率1：1.5', '平均高度0.8 m，坡率1:1.5'))
        self.assertTrue(unit_supported('cm', ['总长度为23厘米']))
        self.assertTrue(unit_supported('m³', ['capacity 81 m3']))
        self.assertFalse(unit_supported('m', ['23毫米']))
        self.assertFalse(unit_supported('m²', ['81 m³']))
        self.assertFalse(unit_supported('cm', ['2 mm']))

    def test_raster_lines_are_dpi_independent_and_do_not_assume_column_count(self):
        with tempfile.TemporaryDirectory() as directory:
            results=[]
            for factor in (1,2,3):
                img=Image.new("L",(400*factor,300*factor),255);draw=ImageDraw.Draw(img)
                for y in (30,100,170):
                    for start in (20,240):
                        for x in range(start,start+100,12):
                            draw.rectangle([x*factor,y*factor,(x+7)*factor,(y+12)*factor],fill=0)
                path=Path(directory)/f"scale{factor}.png";img.save(path)
                cells=image_line_cells(path)
                self.assertEqual(len(cells),6)
                self.assertTrue(all(b[2]-b[0]<.4 for b in cells))
                results.append(cells)
            for cells in results[1:]:
                self.assertTrue(all(abs(a-b)<.01 for x,y in zip(results[0],cells) for a,b in zip(x,y)))

    def test_numeric_cells_keep_separators_and_cannot_manufacture_values(self):
        row='Panel A\t1.25\t\t0.75\t2.50'
        for value in ('1.25','0.75','2.50'):
            self.assertTrue(literal_supported(value,row))
        for value,source in [('12','1\t2'),('12','1 2'),('1.2','1 . 2'),('5','- 5'),
                             ('5','−\t5'),('1.25','11.25'),('0.75','0.751'),('25','1.25')]:
            with self.subTest(value=value,source=source):self.assertFalse(literal_supported(value,source))

    def test_numeric_and_unit_substrings_cannot_certify_a_different_value(self):
        for value, quote, unit in [("4.5","4.51 m",False),("5","15 m",False),("5","-5 m",False),
                                   ("m","25 m²",True),("m²","25 m³",True),("m","25 mm",True),("m","25 m/s",True)]:
            with self.subTest(value=value,quote=quote): self.assertFalse(literal_supported(value,quote,unit=unit))
        for value, quote, unit in [("4.51","4.51 m.",False),("3–5","约3–5 m",False),("m²","25 m²。",True),
                                   ("kN/m²","25 kN/m²。",True),("25","25 m²。",False),("m","4.51 m high",True)]:
            with self.subTest(value=value,quote=quote): self.assertTrue(literal_supported(value,quote,unit=unit))

    def test_boxes_finite_ordered_normalized_not_boolean_or_fixed_pdf_coordinates(self):
        for invalid in ([0,0,600,590], [0,0,float("nan"),1], [0,0,False,1], [0,0,0,1], [1,0,0,1]):
            with self.subTest(invalid=invalid), self.assertRaises(ContractError): bbox(invalid)
        self.assertEqual(bbox([.1,.2,.4,.9]), [.1,.2,.4,.9])
