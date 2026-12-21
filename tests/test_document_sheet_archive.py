"""Offline checks for sheet routing, reconstruction and review in Document."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import fitz

from slopekg.document_scan.document_pipeline import DocumentPipeline, DocumentSettings
from slopekg.recognition.recognition_scope import figure
from slopekg.recognition.page_evidence import PageDocument


class OfflineReader:
    def __init__(self):
        self.windows = []
        self.review_images = []

    def identity(self):
        return {'model': 'offline-sheet-test'}

    def complete(self, *, system, prompt, images):
        ctx = json.loads(prompt.split('\n输入：', 1)[1])
        if 'pages' in ctx:
            self.windows.append([p['page'] for p in ctx['pages']])
            rows = []
            for page in ctx['pages']:
                number = page['page']
                lines = page['native_sources']
                blocks = [{'id': 'b', 'kind': 'figure' if number == 3 else 'table',
                           'bbox': [.1, .1, .8, .5], 'text': lines[0]['text'],
                           'source_ids': [lines[0]['id']]}] if lines else []
                rows.append({'page': number, 'blocks': blocks, 'excluded_sources': [], 'unread_regions': []})
            answer = {'pages': rows}
        elif 'claims' in ctx:
            self.review_images.extend(i.label for i in images)
            answer = {'reviews': [], 'additions': []}
        elif 'claim_index' in ctx:
            answer = {'flags': []}
        elif 'groups' in ctx:
            answer = {'claims': []}
        else:
            answer = {'groups': [{'id': 'g', 'kind': 'shared', 'name': 'tables',
                                  'block_ids': [b['id'] for b in ctx['blocks']], 'context_block_ids': []}],
                      'links': []}
        return answer, {'finish_reason': 'stop', 'usage': {}, 'environment_variables_used': []}


class DocumentSheetTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'input.pdf'
        self.out = Path(tmp.name) / 'out'
        self.model = OfflineReader()
        with fitz.open() as pdf:
            for i in range(1, 8):
                page = pdf.new_page()
                if i != 6:
                    page.insert_text((70, 70), f'Page {i}')
                else:
                    page.draw_rect((50, 50, 100, 100))
            pdf.save(self.path)

    def process(self, selection, sheets, *, prepare=False, **options):
        planned = {n: figure(n, [0, 0, 1, 1], kind='drawing', caption=f'Drawing {n}') for n in sheets}
        settings = DocumentSettings(page_edge=900, **options)
        with patch('slopekg.recognition.sheet_archive.plan_sheets', return_value=planned) as plan:
            result = DocumentPipeline(self.model, self.out, settings=settings).run(
                [self.path], page_selections={self.path: selection}, prepare_only=prepare)
        self.assertEqual(plan.call_args.args[1], sorted(set(selection)))
        doc = result['documents'][0]
        self.assertEqual([p['page'] for p in doc['pages']], doc['selection']['selected_pages'])
        self.assertEqual(doc['coverage']['archived_sheet_pages'], sorted(sheets))
        self.assertEqual(result['summary']['archived_sheet_pages'], len(sheets))
        return result, doc

    def test_drawing_only_preserves_physical_pages_without_render_or_request(self):
        with patch.object(PageDocument, 'render', side_effect=AssertionError('unexpected rendering')):
            for prepare in (True, False):
                result, doc = self.process([7, 2, 2], [2, 7], prepare=prepare, allow_model_calls=False)
                self.assertEqual(result['processing_status'], 'prepared' if prepare else 'completed')
                self.assertEqual(result['summary']['pages'], 2)
                self.assertEqual(result['summary']['calls'], 0)
                self.assertFalse(doc['stages'] or doc['blocks'] or doc['facts'])
                self.assertTrue(all('image' not in p and p['archive_only'] for p in doc['pages']))
                self.assertEqual([f['page'] for f in doc['archived_figures']], [2, 7])
                report = (self.out / 'report.html').read_text(encoding='utf-8')
                self.assertIn('物理页 7 · Drawing 7', report)
                self.assertNotIn('<img ', report)

    def test_windows_stop_at_sheets_and_unselected_pages_and_replay_preserves_ids(self):
        selection = [1, 2, 3, 4, 5, 7]
        with patch.object(PageDocument, 'render', autospec=True, side_effect=PageDocument.render) as render:
            result, doc = self.process(selection, [2], window_pages=4)
        self.assertEqual([c.args[1] for c in render.call_args_list], [1, 3, 4, 5, 7])
        self.assertTrue(all(len(c.args) == 2 and 'region' not in c.kwargs for c in render.call_args_list))
        self.assertEqual(result['processing_status'], 'completed')
        self.assertEqual(self.model.windows, [[1], [3, 4, 5], [7]])
        self.assertEqual([i.split(';')[0] for i in self.model.review_images], ['page=1', 'page=4', 'page=5', 'page=7'])
        self.assertEqual([f['page'] for f in doc['archived_figures']], [2, 3])
        self.assertEqual(len(list(self.out.rglob('*.png'))), 5)
        replay, cached = self.process(selection, [2], window_pages=4, allow_model_calls=False)
        self.assertEqual(replay['summary']['cache_hits'], result['summary']['calls'])
        self.assertEqual(cached['blocks'], doc['blocks'])
        self.assertEqual(cached['archived_figures'], doc['archived_figures'])
        self.process([2], [2])
        self.assertEqual(json.loads((self.out / 'debug-trace.json').read_text(encoding='utf-8')), [])

    def test_failure_keeps_sheets_and_inline_figures_but_does_not_mark_unread_pages_complete(self):
        result, doc = self.process([3, 4, 5], [4], max_calls=1)
        self.assertEqual(result['processing_status'], 'partial')
        self.assertEqual([f['page'] for f in doc['archived_figures']], [3, 4])
        self.assertEqual([p['status'] for p in doc['pages']],
                         ['reconstructed', 'archived_without_interpretation', 'prepared'])
        self.assertTrue(doc['errors'])

    def test_no_text_page_is_sent_and_empty_response_stays_partial(self):
        with patch('slopekg.document_scan.document_pipeline.image_line_cells', return_value=[[.1, .1, .2, .2]]):
            result, doc = self.process([5, 6], [5])
        self.assertEqual(self.model.windows, [[6]])
        self.assertEqual(result['processing_status'], 'partial')
        self.assertTrue(doc['pages'][1]['unread_regions'])
