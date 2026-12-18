"""Temporary-directory checks for SDK cache retention and recovery."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from slopekg.DSHscan import cache


class ManagedCacheStorage(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()

    def managed(self, relative):
        control = self.root/relative/'control'
        control.mkdir(parents=True)
        cache.begin(control)
        return control

    def image(self, control):
        image = control/'dsh-home/attachments/image.png'
        image.parent.mkdir(parents=True, exist_ok=True)
        image.write_bytes(b'temporary image' * 4096)
        return image

    def link(self, target, path):
        if os.name == 'nt':
            import _winapi
            _winapi.CreateJunction(str(target), str(path))
        else:
            path.symlink_to(target, target_is_directory=True)

    def test_ten_runs_release_images_without_growth_or_loss_of_resume_evidence(self):
        control = self.managed('agent-recognition/runs/agent-repeat')
        preserved = ['workspace/inputs/page.png', 'workspace/scratch/crop.png',
                     'workspace/outputs/facts.jsonl', 'workspace/resume-plan.json',
                     'control/reading-checkpoint.json', 'control/dsh-home/sessions/session.jsonl',
                     'control/exchanges/receipts.json', 'control/tool_calls.jsonl']
        for name in preserved:
            p = control.parent/name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(name.encode())
        sizes = []
        for _ in range(10):
            cache.begin(control)
            self.image(control)
            result = cache.cleanup(control, release=True)
            self.assertEqual(result['status'], 'complete')
            self.assertGreater(result['removed_bytes'], 0)
            sizes.append(sum(p.stat().st_size for p in control.parent.rglob('*') if p.is_file()))
            for name in preserved:
                self.assertEqual((control.parent/name).read_bytes(), name.encode())
        # Only a small timestamp variation in the cleanup receipt is permitted.
        self.assertLess(max(sizes) - min(sizes), 64)

    def test_abandoned_recognition_recovered_but_live_and_unmanaged_kept(self):
        control = self.managed('agent-recognition/runs/agent-dead')
        image = self.image(control)
        self.assertEqual(cache.recover(self.root)[0]['status'], 'active')
        legacy = self.root/'agent-recognition/runs/agent-legacy/control/temp/keep'
        legacy.parent.mkdir(parents=True)
        legacy.write_bytes(b'legacy')
        unrelated = self.image(self.managed('other/runs/agent-other'))
        with patch.object(cache, 'process_is_running', return_value=False):
            self.assertEqual(cache.recover(self.root), [])
        self.assertFalse(image.exists())
        self.assertEqual(legacy.read_bytes(), b'legacy')
        self.assertTrue(unrelated.exists())

    def test_failed_cleanup_retries_and_keeps_receipts(self):
        control = self.managed('agent-recognition/runs/agent-retry')
        image = self.image(control)
        receipt = control/'exchanges/receipts.json'
        receipt.parent.mkdir()
        receipt.write_text('[{"status":"complete"}]')
        with patch.object(cache, '_remove', side_effect=PermissionError('locked')):
            self.assertEqual(cache.cleanup(control, release=True)['status'], 'pending')
        self.assertTrue(image.exists())
        self.assertEqual(cache.recover(self.root), [])
        self.assertEqual(json.loads(receipt.read_text()), [{'status': 'complete'}])
        self.assertFalse(image.exists())

    def test_dangling_junction_removed_without_touching_original(self):
        control = self.managed('agent-recognition/runs/agent-junction')
        target = self.root/'temporary-target'
        target.mkdir()
        original = self.root/'original.pdf'
        original.write_bytes(b'original')
        home = control/'dsh-home'
        home.mkdir()
        self.link(target, home/'attachments')
        target.rmdir()
        result = cache.cleanup(control, release=True)
        self.assertEqual(result['status'], 'complete')
        self.assertEqual(result['removed_links'], 1)
        self.assertFalse(os.path.lexists(home/'attachments'))
        self.assertEqual(original.read_bytes(), b'original')

    def test_redirected_run_collection_never_cleaned(self):
        external = self.managed('external/agent-other')
        image = self.image(external)
        parent = self.root/'agent-recognition'
        parent.mkdir()
        self.link(external.parent.parent, parent/'runs')
        try:
            with patch.object(cache, 'process_is_running', return_value=False):
                self.assertEqual(cache.recover(self.root), [])
            self.assertTrue(image.exists())
        finally:
            (parent/'runs').rmdir() if os.name == 'nt' else (parent/'runs').unlink()
