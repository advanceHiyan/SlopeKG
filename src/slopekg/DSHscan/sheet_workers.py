"""Run the existing page-local sheet checks in isolated, bounded processes.

PyMuPDF objects stay in their owning process. Explicit script launch avoids
reimporting the server or the caller's main module on Windows.
"""
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import threading


_LIMIT = max(1, min(3, (os.cpu_count() or 1) // 2))
_SLOTS = threading.BoundedSemaphore(_LIMIT)  # Shared across jobs in this service.
_MIN_PAGES = 24
log = logging.getLogger(__name__)


def _worker():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    import cv2
    import fitz
    from slopekg.recognition.sheet_archive import plan_sheets

    cv2.setNumThreads(1)
    source, expected, pages = json.load(sys.stdin)
    digest = hashlib.sha256()
    with open(source, 'rb') as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(block)
    if digest.hexdigest() != expected:
        raise ValueError('PDF changed during sheet checks')
    with fitz.open(source) as pdf:
        result = plan_sheets(pdf, pages)
    # Include negatives so a missing page can never masquerade as a decision.
    json.dump([[p, result.get(p)] for p in pages], sys.stdout)


def _batch(source, sha256, pages):
    with _SLOTS:
        proc = subprocess.run(
            [sys.executable, '-I', '-B', '-X', 'utf8', str(Path(__file__).resolve())],
            input=json.dumps([source, sha256, pages]).encode(), capture_output=True, check=True,
            timeout=max(120, len(pages) * 10), creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    rows = json.loads(proc.stdout)
    if not isinstance(rows, list) or len(rows) != len(pages):
        raise ValueError('Incomplete sheet check')
    sheets = {}
    for page, pair in zip(pages, rows):
        if not isinstance(pair, list) or len(pair) != 2 or pair[0] != page:
            raise ValueError('Mismatched sheet page')
        item = pair[1]
        if item is not None:
            if not isinstance(item, dict) or item.get('page') != page or item.get('kind') != 'drawing':
                raise ValueError('Invalid sheet decision')
            sheets[page] = item
    return sheets


def check_sheets(pdf, pages, sha256, progress):
    from ..recognition.sheet_archive import plan_sheets

    def serial_pages():
        for count, number in enumerate(pages, 1):
            progress(count)
            yield number

    # Short jobs would spend more time starting interpreters than checking pages.
    # Never reopen an unsaved, repaired, encrypted or memory-backed document.
    if (_LIMIT > 1 and len(pages) >= _MIN_PAGES and pdf.name and not pdf.is_dirty
            and not pdf.is_repaired and not pdf.needs_pass and not getattr(sys, 'frozen', False)):
        source = str(Path(pdf.name).resolve())
        progress(0)
        sheets, done = {}, 0
        # Interleave physical pages so contiguous drawing sections are shared.
        with ThreadPoolExecutor(max_workers=_LIMIT) as pool:
            batches = [pages[i::_LIMIT] for i in range(_LIMIT)]
            pending = {pool.submit(_batch, source, sha256, batch): len(batch) for batch in batches}
            for future in as_completed(pending):
                try:
                    sheets.update(future.result())
                except (OSError, subprocess.SubprocessError, ValueError) as exc:
                    log.warning('图纸并行检查不可用（%s），整份资料改为逐页检查', type(exc).__name__)
                    break
                done += pending[future]
                progress(done)
            else:
                return {p: sheets[p] for p in pages if p in sheets}

    with _SLOTS:
        return plan_sheets(pdf, serial_pages())


if __name__ == '__main__':
    _worker()
