"""Cache cleanup must preserve evidence, running work and shared dependencies."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from slopekg.DSHscan import cache as agent_cache


class AgentCacheLifecycle(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.output = Path(self.temp.name)/'output'
        self.run = self.output/'agent-recognition/runs/agent-cache-test'
        self.control = self.run/'control'
        self.control.mkdir(parents=True)
        self.cache = self.control/'dsh-home/attachments/v1/image'
        self.cache.parent.mkdir(parents=True)
        self.cache.write_bytes(b'disposable image')
        self.protected = [self.run/'run.json', self.run/'workspace/inputs/page.png',
            self.run/'workspace/outputs/facts.jsonl', self.run/'workspace/scratch/crop.png',
            self.control/'dsh-home/sessions/session.jsonl', self.control/'tool_calls.jsonl',
            self.control/'source/frozen.py', self.control/'exchanges/0001.receipt.json']
        for p in self.protected:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b'evidence')
        agent_cache.begin(self.control)

    def test_finish_removes_cache_preserves_all_evidence_and_is_idempotent(self):
        value = agent_cache.cleanup(self.control, release=True)
        self.assertEqual(value['status'], 'complete')
        self.assertEqual(value['removed_bytes'], len(b'disposable image'))
        self.assertFalse(self.cache.exists())
        self.assertTrue(all(p.read_bytes() == b'evidence' for p in self.protected))
        self.assertEqual(agent_cache.cleanup(self.control), value)

    def test_active_parent_and_child_are_never_cleaned(self):
        self.assertEqual(agent_cache.cleanup(self.control)['status'], 'active')
        agent_cache.attach_process(self.control, os.getpid())
        self.assertEqual(agent_cache.cleanup(self.control, release=True)['status'], 'active')
        self.assertTrue(self.cache.exists())

    def test_startup_recovers_dead_worker_but_skips_live_and_legacy_runs(self):
        self.assertEqual(agent_cache.recover(self.output)[0]['status'], 'active')
        self.assertTrue(self.cache.exists())
        legacy = self.output/'agent-recognition/runs/agent-legacy/control/temp/keep'
        legacy.parent.mkdir(parents=True); legacy.write_bytes(b'legacy')
        with patch('slopekg.DSHscan.cache.process_is_running', return_value=False):
            self.assertEqual(agent_cache.recover(self.output), [])
        self.assertFalse(self.cache.exists())
        self.assertEqual(legacy.read_bytes(), b'legacy')

    def test_locked_cache_records_failure_and_retries_at_startup(self):
        with patch('slopekg.DSHscan.cache._remove', side_effect=PermissionError('file in use')):
            result = agent_cache.cleanup(self.control, release=True)
        self.assertEqual(result['status'], 'pending')
        self.assertTrue(result['errors'])
        self.assertEqual(agent_cache.recover(self.output), [])
        self.assertFalse(self.cache.exists())

    def test_interrupted_launch_is_not_mistaken_for_an_inactive_runner(self):
        agent_cache.before_launch(self.control)
        with patch('slopekg.DSHscan.cache.process_is_running', return_value=False):
            self.assertEqual(agent_cache.cleanup(self.control)['status'], 'active')
        self.assertTrue(self.cache.exists())
        # The owner can release a launch failure after ensuring the process ended.
        self.assertEqual(agent_cache.cleanup(self.control, release=True)['status'], 'complete')

    def test_link_inside_cache_does_not_delete_target(self):
        target = Path(self.temp.name)/'shared'
        target.mkdir(); (target/'keep').write_bytes(b'shared dependency')
        link = self.cache.parent/'linked'
        try:
            link.symlink_to(target, target_is_directory=True)
        except OSError:
            self.skipTest('Symbolic links unavailable for this account')
        value = agent_cache.cleanup(self.control, release=True)
        self.assertEqual(value['status'], 'complete')
        self.assertEqual(value['removed_links'], 1)
        self.assertEqual((target/'keep').read_bytes(), b'shared dependency')

    def test_redirected_parent_is_rejected_without_following_link(self):
        target = Path(self.temp.name)/'external'
        (target/'attachments').mkdir(parents=True)
        (target/'attachments/keep').write_bytes(b'external')
        # Use the separate user-home target's parent check by redirecting dsh-home.
        import shutil
        shutil.rmtree(self.control/'dsh-home')
        try:
            (self.control/'dsh-home').symlink_to(target, target_is_directory=True)
        except OSError:
            self.skipTest('Symbolic links unavailable for this account')
        result = agent_cache.cleanup(self.control, release=True)
        self.assertEqual(result['status'], 'pending')
        self.assertEqual((target/'attachments/keep').read_bytes(), b'external')


if __name__ == '__main__':
    unittest.main()
