"""Local worker checks use generated pages and the unchanged sheet detector."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import fitz

from slopekg.DSHscan import sheet_workers
from slopekg.DSHscan.pipeline import AgentPipeline, dump, load
from slopekg.recognition.sheet_archive import plan_sheets
from tests.support import workspace_paths
from tests.test_agent_sheet_archive import plot


class SheetWorkersTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.paths = workspace_paths(Path(directory.name).resolve())
        self.paths.raw_dir.mkdir(parents=True)
        self.source = self.paths.raw_dir / '测试图纸.pdf'
        with fitz.open() as pdf:
            plot(pdf)
            plot(pdf).insert_text((160, 122), '4.5 m')
            plot(pdf)
            pdf.set_toc([[1, 'K200+010 drawing', 1]])
            pdf.save(self.source)
        self.sha = sha256(self.source.read_bytes()).hexdigest()
        self.pages = [3, 2, 1]

    def test_real_workers_preserve_original_order_bookmarks_and_mixed_pages(self):
        progress = []
        config = self.paths.root / 'profile.json'
        dump(config, dict(name='local check', base_url='https://api.deepseek.com',
                          credential_endpoint='https://api.deepseek.com', model='deepseek-flash',
                          api_key_file='unused', max_output_tokens=393216))
        with fitz.open(self.source) as pdf:
            expected = plan_sheets(pdf, self.pages)
        with patch.object(sheet_workers, '_LIMIT', 2), patch.object(sheet_workers, '_MIN_PAGES', 3), \
                patch('slopekg.DSHscan.pipeline.AgentGateway', side_effect=AssertionError('model called')), \
                patch('slopekg.recognition.sheet_archive.plan_sheets', side_effect=AssertionError('fell back')):
            run = AgentPipeline(self.paths, config, progress_callback=lambda _, stage, note: progress.append(note)).run(
                [self.source], page_selections={self.source: self.pages}, prepare_only=True)
        self.assertFalse(run['errors'])
        self.assertEqual(run['documents'][0]['archived_figures'], list(expected.values()))
        self.assertEqual(run['documents'][0]['selection']['archived_sheet_pages'], [3, 1])
        self.assertTrue(any('3/3 页' in message and '检查图纸' in message for message in progress))
        root = Path(run['run_directory']) / 'workspace'
        self.assertEqual(load(root/'manifest.json')['documents'][0]['selected_physical_pages'], [2])
        self.assertEqual([p.name for p in root.rglob('*.png')], ['p2.png'])
        self.assertEqual(sha256(self.source.read_bytes()).hexdigest(), self.sha)

    def test_worker_failure_or_incomplete_receipt_rechecks_entire_document(self):
        with fitz.open(self.source) as pdf, patch.object(sheet_workers, '_LIMIT', 2), \
                patch.object(sheet_workers, '_MIN_PAGES', 3):
            expected = plan_sheets(pdf, self.pages)
            for reply in (OSError('not available'), SimpleNamespace(stdout=b'[]'),
                          SimpleNamespace(stdout=b'[[999,null],[1,null]]')):
                with self.subTest(reply=reply), patch.object(sheet_workers.subprocess, 'run', side_effect=[reply, reply]), \
                        self.assertLogs(sheet_workers.log, 'WARNING'):
                    progress = []
                    actual = sheet_workers.check_sheets(pdf, self.pages, self.sha, progress.append)
                    self.assertEqual(actual, expected)
                    self.assertEqual(progress[-3:], [1, 2, 3])

    def test_small_and_modified_documents_never_reopen_source(self):
        with fitz.open(self.source) as pdf, patch.object(sheet_workers, '_batch') as worker:
            self.assertEqual(list(sheet_workers.check_sheets(pdf, self.pages, self.sha, lambda _: None)), [3, 1])
            pdf[0].insert_text((160, 122), 'updated layer')
            with patch.object(sheet_workers, '_LIMIT', 2), patch.object(sheet_workers, '_MIN_PAGES', 3):
                self.assertEqual(list(sheet_workers.check_sheets(pdf, self.pages, self.sha, lambda _: None)), [3])
            worker.assert_not_called()

    def test_shared_worker_budget_across_concurrent_jobs(self):
        rendezvous = threading.Barrier(2)
        lock = threading.Lock()
        active = peak = 0

        def simulate(*args, **options):
            nonlocal active, peak
            pages = json.loads(options['input'])[2]
            with lock:
                active += 1
                peak = max(active, peak)
            rendezvous.wait(timeout=10)
            with lock:
                active -= 1
            return SimpleNamespace(stdout=json.dumps([[page, None] for page in pages]).encode())

        with patch.object(sheet_workers, '_SLOTS', threading.BoundedSemaphore(2)), \
                patch.object(sheet_workers.subprocess, 'run', side_effect=simulate), \
                ThreadPoolExecutor(max_workers=6) as pool:
            futures = [pool.submit(sheet_workers._batch, 'sample', 'sha', [i]) for i in range(6)]
            self.assertEqual([job.result() for job in futures], [{}] * 6)
        self.assertEqual(peak, 2)
