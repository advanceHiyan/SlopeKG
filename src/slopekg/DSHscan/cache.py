"""Disposable SDK cache lifecycle; recognition evidence is never a cleanup target."""
from __future__ import annotations

import json
import os
from pathlib import Path
import stat

from .gateway import dump, utc_now
from ..core.pipeline_lock import process_is_running
from ..core.file_cleanup import unlink_owned_file


CACHE_PATHS = (
    'dsh-home/attachments', 'dsh-home/llm-deepseek', 'dsh-home/profiles',
    'dsh-home/.anonymous-user-id', 'user-home', 'temp',
)
RECEIPT = 'cache-cleanup.json'


def begin(control):
    # Written before any SDK files are generated, so a power loss is recoverable.
    from ..core.task_state import process_birth
    dump(control/RECEIPT, {'version': 1, 'owner_pid': os.getpid(), 'owner_birth':process_birth(os.getpid()), 'sdk_pid': None,
        'launching': False, 'released': False, 'status': 'active', 'removed_bytes': 0, 'removed_links': 0})


def before_launch(control):
    value = json.loads((control/RECEIPT).read_text(encoding='utf-8'))
    value['launching'] = True
    dump(control/RECEIPT, value)


def attach_process(control, pid):
    from ..core.task_state import process_birth
    value = json.loads((control/RECEIPT).read_text(encoding='utf-8'))
    value['sdk_pid'] = pid
    value['sdk_birth'] = process_birth(pid) if pid else None
    value['launching'] = False
    dump(control/RECEIPT, value)


def _link(info):
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0))


def _remove(path, receipt):
    """Unlink reparse points themselves; never walk into shared SDK modules."""
    info = path.lstat()
    if _link(info):
        if stat.S_ISDIR(info.st_mode):
            path.rmdir()  # Windows directory junction, not its target.
        else:
            path.unlink()
        receipt['removed_links'] += 1
    elif stat.S_ISDIR(info.st_mode):
        for child in path.iterdir():
            _remove(child, receipt)
        path.rmdir()
    else:
        unlink_owned_file(path)
        receipt['removed_bytes'] += info.st_size


def cleanup(control, *, release=False):
    """Release only after the runner is reaped. Startup retries abandoned work."""
    control = Path(control).absolute()
    if control.resolve() != control or control.name != 'control':
        raise ValueError('Invalid cache control directory')
    value = json.loads((control/RECEIPT).read_text(encoding='utf-8'))
    if value.get('version') != 1:
        raise ValueError('Unknown cache cleanup policy')
    if release:
        if value.get('owner_pid') != os.getpid():
            raise ValueError('Cannot release another worker cache')
        value['released'] = True
        value['launching'] = False
        value['status'] = 'pending'
        dump(control/RECEIPT, value)
    if value.get('status') == 'complete':
        return value
    # A reused PID conservatively postpones cleanup; it never proves inactivity.
    from ..core.task_state import alive
    def active(pid,birth):
        return process_is_running(pid or 0) and (birth is None or alive({'pid':pid,'birth':birth}))
    if (value.get('launching')
            or (not value.get('released') and active(value.get('owner_pid'),value.get('owner_birth')))
            or active(value.get('sdk_pid'),value.get('sdk_birth'))):
        return {**value, 'status': 'active'}
    value['status'] = 'pending'
    value['errors'] = []
    for relative in CACHE_PATHS:
        path = control/relative
        try:
            # A cache ancestor must not redirect deletion out of this run.
            if path.parent.resolve() != path.parent:
                raise ValueError('Cache parent is a link: '+relative)
            # exists() is false for a junction whose target has disappeared.
            # lstat still sees the owned link and lets _remove unlink it.
            try:
                path.lstat()
            except FileNotFoundError:
                continue
            else:
                _remove(path, value)
        except (OSError, ValueError) as exc:
            value['errors'].append({'path': relative, 'reason': str(exc)})
    value['status'] = 'pending' if value['errors'] else 'complete'
    value['updated_at'] = utc_now()
    dump(control/RECEIPT, value)
    return value


def recover(output_dir):
    """Only opt-in managed runs; never infer that legacy running tasks are dead."""
    results = []
    base = Path(output_dir).resolve()/'agent-recognition/runs'
    # Do not follow a redirected run collection into another project's jobs.
    if not base.is_dir() or base.resolve() != base:
        return results
    for marker in base.glob('agent-*/control/'+RECEIPT):
        try:
            if marker.resolve() != marker or not marker.resolve().is_relative_to(base):
                continue
            result = cleanup(marker.parent)
            if result['status'] != 'complete':
                results.append({'run_id': marker.parents[1].name, 'status': result['status']})
        except (OSError, ValueError, TypeError) as exc:
            results.append({'run_id': marker.parents[1].name, 'status': 'pending', 'error': str(exc)})
    return results
