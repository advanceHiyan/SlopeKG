"""Execution identities and interrupted-run reconciliation."""
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from .pipeline_lock import process_is_running
from .storage import read_json, write_json

ACTIVE = {'queued', 'preparing', 'running', 'stopping'}


def process_birth(pid):
    if os.name != 'nt':
        try:
            fields = Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()
            boot = next(int(x.split()[1]) for x in Path('/proc/stat').read_text().splitlines() if x.startswith('btime '))
            return boot + int(fields[19])/os.sysconf('SC_CLK_TCK')
        except (OSError, ValueError, StopIteration): return None
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.GetProcessTimes.argtypes = [wintypes.HANDLE, *([ctypes.POINTER(wintypes.FILETIME)]*4)]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle: return None
    values = [wintypes.FILETIME() for _ in range(4)]
    try:
        if kernel.GetProcessTimes(handle, *[ctypes.byref(v) for v in values]):
            return ((values[0].dwHighDateTime << 32) + values[0].dwLowDateTime)/10000000 - 11644473600
    finally: kernel.CloseHandle(handle)


def execution():
    return {'pid': os.getpid(), 'birth': process_birth(os.getpid())}


def _windows_boot_time():
    """Estimate the start of this kernel session, including sleep and fast startup."""
    if os.name != 'nt':
        return None
    import ctypes
    try:
        ticks = ctypes.WinDLL('kernel32', use_last_error=True).GetTickCount64
        ticks.restype = ctypes.c_ulonglong
        now = time.time()
        elapsed = ticks()
        return now - elapsed / 1000 if elapsed else None
    except (OSError, AttributeError):
        return None


def alive(owner, *, started_at=None):
    owner=owner or {}
    pid = owner.get('pid') or owner.get('owner_pid') or 0
    try:pid=int(pid)
    except (TypeError,ValueError):return False
    if not process_is_running(pid): return False
    birth = process_birth(pid)
    recorded = owner.get('birth')
    if recorded is not None:
        if type(recorded) not in (int, float) or not 0 < recorded < float('inf'):
            return True
        if birth is not None:
            return abs(birth - recorded) < 1
        # A protected process can reuse a PID after reboot. A full day's margin
        # tolerates clock corrections. Never infer ownership from a task date.
        boot = _windows_boot_time()
        if boot is not None and recorded < boot - 86400:
            return False
    if started_at and birth:
        try: return birth <= datetime.fromisoformat(started_at.replace('Z','+00:00')).timestamp()+1
        except ValueError: pass
    return True


def reconcile_run(paths, run):
    from ..library.deletion import guard, blocked_ids
    with guard(paths):
        if run.get('run_id') in blocked_ids(paths,'task'):raise ValueError('任务已删除或正在清理')
        return _reconcile_run(paths,run)


def _reconcile_run(paths, run):
    if run.get('processing_status') not in ACTIVE: return run
    root = Path(run.get('run_directory', ''))
    base = (paths.output_dir/'agent-recognition/runs').resolve()
    published=root.is_absolute() and root.resolve().is_relative_to((paths.root/'outputs').resolve()) and root.parent.name=='runs' and root.name==run.get('run_id')
    if not root.is_absolute() or not (root.resolve().is_relative_to(base) or published): return run
    cache = read_json(root/'control/cache-cleanup.json', {})
    owner = run.get('execution') or {'pid': cache.get('owner_pid')}
    if alive(owner, started_at=run.get('started_at')): return run
    if cache.get('sdk_pid') and alive({'pid': cache['sdk_pid'],'birth':cache.get('sdk_birth')}):
        # The orphaned SDK watches this file itself. Never claim it has exited
        # or allow deletion until its execution identity is actually gone.
        write_json(root/'control/stop.request.json',{'reason':'执行服务已退出','requested_at':datetime.now(timezone.utc).isoformat()})
    run = {**run, 'processing_status': 'interrupted', 'finished_at': datetime.now(timezone.utc).isoformat(),
           'errors': list(dict.fromkeys([*run.get('errors', []), '执行进程已退出，识别已中断；已有结果保留，未自动重试。']))}
    for doc in run.get('documents', []): doc['status'] = 'interrupted'
    write_json(root/'run.json', run)
    latest = paths.output_dir/'agent-recognition/run.json'
    if read_json(latest, {}).get('run_id') == run.get('run_id'): write_json(latest, run)
    history = paths.output_dir/'agent-recognition/history'/f"{run['run_id']}.json"
    if history.exists(): write_json(history, run)
    return run


def reconcile_all(paths):
    from ..library.deletion import guard
    with guard(paths):
        if any((paths.output_dir/'maintenance/pending').glob('*.json')):return
        _reconcile_all(paths)


def _reconcile_all(paths):
    """Reconcile legacy route indexes as well as independently addressable Agent runs."""
    from .pipeline_lock import read_pipeline_lock
    main=read_pipeline_lock(paths.output_dir/'.pipeline.lock')
    for route,folder,lock in [('agent','agent-recognition','.agent.lock'),('document','document-recognition','.document.lock'),
                              ('knowledge','knowledge-recognition','.knowledge.lock'),('visual','recognition','.visual.lock')]:
        base=paths.output_dir/folder
        for file in [base/'run.json',*(base/'history').glob('*.json'),*(base/'runs').glob('*/run.json')]:
            run=read_json(file,{})
            if run.get('processing_status') not in ACTIVE:continue
            if route=='agent':reconcile_run(paths,run);continue
            owner=run.get('execution') or read_pipeline_lock(base/lock) or main
            if owner and alive(owner,started_at=run.get('started_at')):continue
            run.update(processing_status='interrupted',finished_at=datetime.now(timezone.utc).isoformat(),
                errors=[*run.get('errors',[]),'执行进程已退出，任务已中断；已有结果保留，未自动重试。'])
            write_json(file,run)
    for file in (paths.output_dir/'assessment-workspace/tasks').glob('*.json'):
        job=read_json(file,{})
        if job.get('status') in ACTIVE and job.get('execution') and not alive(job['execution'],started_at=job.get('started_at')):
            job.update(status='interrupted',error='执行进程已退出，任务已中断；未自动重试。')
            write_json(file,job)
