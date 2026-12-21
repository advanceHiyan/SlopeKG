"""The archive boundary must not suppress scanned forms or trigger picture readers."""
from unittest import TestCase
from slopekg.basic_scan.parsers import classify_page


class RecognitionScopeTests(TestCase):
    def test_basic_scanned_table_keeps_ocr_but_confirmed_sheet_does_not(self):
        args=dict(kind='施工图',page_no=1,page_count=1,width=800,height=600)
        scan=classify_page(**args,text='',text_chars=0,image_count=1,drawing_count=0)
        drawing=classify_page(**args,text='',text_chars=0,image_count=0,drawing_count=100,confirmed_sheet=True)
        self.assertEqual(scan['page_type'],'scanned');self.assertTrue(scan['needs_ocr'])
        self.assertEqual(drawing['page_type'],'drawing');self.assertFalse(drawing['needs_ocr'])
        self.assertIsNone(drawing['ocr_region'])
