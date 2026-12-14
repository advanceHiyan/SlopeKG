"""Ownership checks when Windows has recycled a worker PID."""
import unittest
from unittest.mock import patch

from slopekg.core import task_state


class TaskOwnershipTests(unittest.TestCase):
    def test_unreadable_pid_requires_proven_preboot_execution(self):
        boot = 1_800_000_000.0
        with patch.object(task_state, 'process_is_running', return_value=True), \
             patch.object(task_state, 'process_birth', return_value=None), \
             patch.object(task_state, '_windows_boot_time', return_value=boot):
            self.assertFalse(task_state.alive({'pid': 99, 'birth': boot - 2 * 86400}))
            for birth in (None, 0, False, 'invalid', float('nan'), boot - 86400,
                          boot - 3600, boot, boot + 20):
                with self.subTest(birth=birth):
                    self.assertTrue(task_state.alive({'pid': 99, 'birth': birth},
                                                     started_at='2020-01-01T00:00:00Z'))

    def test_unreadable_boot_and_process_remain_protected(self):
        with patch.object(task_state, 'process_is_running', return_value=True), \
             patch.object(task_state, 'process_birth', return_value=None), \
             patch.object(task_state, '_windows_boot_time', return_value=None):
            self.assertTrue(task_state.alive({'pid': 99, 'birth': 1_600_000_000.0}))

    def test_readable_identity_has_priority_over_estimated_boot(self):
        with patch.object(task_state, 'process_is_running', return_value=True), \
             patch.object(task_state, 'process_birth', return_value=1_700_000_000.0), \
             patch.object(task_state, '_windows_boot_time', return_value=1_800_000_000.0):
            self.assertTrue(task_state.alive({'pid': 99, 'birth': 1_700_000_000.0}))
            self.assertFalse(task_state.alive({'pid': 99, 'birth': 1_690_000_000.0}))
