import tempfile
import os
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from slopekg.core.storage import read_json, write_json, write_jsonl


class AtomicStorageRetryTests(unittest.TestCase):
    @unittest.skipUnless(os.name == 'nt', 'Windows sharing semantics')
    def test_real_windows_reader_releases_file_during_retry(self):
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                     ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        kernel.CreateFileW.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / 'state.json'
            write_json(target, {'status': 'old'})
            # Read sharing only: this is an actual handle that prevents rename.
            handle = kernel.CreateFileW(str(target), 0x80000000, 1, None, 3, 0x80, None)
            self.assertNotEqual(handle, ctypes.c_void_p(-1).value)
            timer = threading.Timer(0.15, kernel.CloseHandle, args=(handle,))
            timer.start()
            try:
                write_json(target, {'status': 'new'})
            finally:
                timer.join()
            self.assertEqual(read_json(target), {'status': 'new'})
            self.assertEqual(list(Path(folder).iterdir()), [target])

    def test_windows_temporary_lock_preserves_old_file_until_replace(self):
        for code in (5, 32, 33):
            with self.subTest(winerror=code), tempfile.TemporaryDirectory() as folder:
                target = Path(folder) / 'state.json'
                write_json(target, {'status': 'old'})
                replace = Path.replace
                calls = []

                def temporarily_locked(source, destination):
                    calls.append(source)
                    if len(calls) < 3:
                        self.assertEqual(read_json(target), {'status': 'old'})
                        error = PermissionError('busy')
                        error.winerror = code
                        raise error
                    return replace(source, destination)

                with patch.object(Path, 'replace', temporarily_locked), patch('slopekg.core.storage.time.sleep'):
                    write_json(target, {'status': 'new'})
                self.assertEqual(read_json(target), {'status': 'new'})
                self.assertEqual(len(set(calls)), 1)
                self.assertEqual(list(Path(folder).iterdir()), [target])

    def test_persistent_lock_is_bounded_and_leaves_old_data_and_no_temp(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / 'state.json'
            write_json(target, {'status': 'old'})
            error = PermissionError('busy')
            error.winerror = 5
            with patch.object(Path, 'replace', side_effect=error) as replace, patch('slopekg.core.storage.time.sleep') as sleep:
                with self.assertRaises(PermissionError):
                    write_json(target, {'status': 'new'})
            self.assertEqual(replace.call_count, 9)
            self.assertLessEqual(sum(c.args[0] for c in sleep.call_args_list), 1.2)
            self.assertEqual(read_json(target), {'status': 'old'})
            self.assertEqual(list(Path(folder).iterdir()), [target])

    def test_other_errors_are_not_retried(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / 'rows.jsonl'
            with patch.object(Path, 'replace', side_effect=OSError('disk full')) as replace, patch('slopekg.core.storage.time.sleep') as sleep:
                with self.assertRaises(OSError):
                    write_jsonl(target, [{'a': 1}])
            replace.assert_called_once()
            sleep.assert_not_called()
            self.assertEqual(list(Path(folder).iterdir()), [])
