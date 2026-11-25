"""Project DSH session events into the workbench's paged trace."""
from collections import OrderedDict
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
import copy
import json
import subprocess
import threading

_lock = threading.RLock()
_cache = OrderedDict()
_live = {}


def _state():
    return {'position': 0, 'inode': None, 'rows': OrderedDict(), 'raw': {},
            'calls': {}, 'active': None, 'malformed': 0}


def _text(content):
    return '\n'.join(b.get('text','') for b in content if isinstance(b,dict) and b.get('type')=='text')

def _apply(cache, e):
    kind=e.get('type');data=e.get('data',{});seq=e.get('seq')
    if kind=='step/start':cache['active']={'step':data.get('step'),'time':e.get('time')}
    elif kind=='step/end':cache['active']=None
    elif kind=='assistant/chunk':
        chunk=data.get('chunk',{})
        if chunk.get('type')=='text-delta':
            rowkey='assistant-'+str(data.get('step'))
            row=cache['rows'].setdefault(rowkey,{'id':rowkey,'kind':'assistant','seq':seq,'time':e.get('time'),'step':data.get('step'),'text':'','streaming':True})
            row['text']+=chunk.get('text','')
    elif kind in {'user/message','assistant/message'}:
        content=data.get('message',data).get('content',[])
        text=_text(content)
        if text:
            rowkey=('assistant-'+str(data.get('step'))) if kind=='assistant/message' else 'user-'+str(seq)
            cache['rows'][rowkey]={'id':rowkey,'kind':kind.split('/')[0],'seq':seq,'time':e.get('time'),'step':data.get('step'),'text':text,'streaming':False}
            cache['raw'][str(seq)]=e
    elif kind=='tool/call':
        call=data.get('callId');args=data.get('arguments',{})
        try:args=json.loads(args) if isinstance(args,str) else args
        except ValueError:args={}
        row={'id':'tool-'+str(seq),'kind':'tool','seq':seq,'time':e.get('time'),'step':data.get('step'),
             'tool':data.get('name'),'path':args.get('path','') if isinstance(args,dict) else '',
             'status':'running','detail_seq':seq}
        cache['rows'][row['id']]=row;cache['calls'][call]=row['id'];cache['raw'][str(seq)]={'call':e}
    elif kind=='tool/result':
        msg=data.get('message',{})
        call=msg.get('source',{}).get('callId');rowkey=cache['calls'].get(call)
        if rowkey:
            row=cache['rows'][rowkey]
            blocks=msg.get('content',[])
            row['status']='error' if any(b.get('isError') for b in blocks if isinstance(b,dict)) else 'complete'
            row['finished_at']=e.get('time')
            cache['raw'][str(row['seq'])]['result']=e


@contextmanager
def live_trace(root):
    key = Path(root).resolve()
    state = _state()
    with _lock:
        _live[key] = state
    try:
        yield state
    finally:
        with _lock:
            _live.pop(key, None)


def read_sdk_stdout(pipe, diagnostics, state):
    """Drain the child pipe even when the workbench is closed."""
    with pipe:
        for line in pipe:
            try:
                message = json.loads(line)
            except ValueError:
                message = None
            if isinstance(message, dict) and isinstance(message.get('slopekg_trace'), dict):
                with _lock:
                    _apply(state, message['slopekg_trace'])
            else:
                diagnostics.write(line.decode('utf-8', errors='replace'))
                diagnostics.flush()


def _session_log(root):
    sessions = root/'control/dsh-home/sessions'
    sessions = sessions.resolve()
    if not sessions.is_relative_to(root):
        return None
    candidates = [p for p in sessions.glob(f'*/{root.name}/session.jsonl*')
                  if p.name in {'session.jsonl', 'session.jsonl.zstd'}
                  and p.is_file() and p.resolve().is_relative_to(sessions)]
    return candidates[0] if len(candidates) == 1 else None


@lru_cache(maxsize=4)
def _read_session(project, path, modified_ns, size):
    # The file revision is part of the cache key.
    runtime = json.loads((project/'.private/agent-runtime/runtime.json').read_text(encoding='utf-8-sig'))
    result = subprocess.run(
        [runtime['node'], str(project/'scripts/agent_sdk/session_trace.mjs'),
         runtime['modules'], str(path), path.parent.name],
        capture_output=True, check=True, timeout=30,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
    )
    state = _state()
    state['position'] = size
    for line in result.stdout.splitlines():
        _apply(state, json.loads(line))
    return state


def _legacy_trace(path):
    stat = path.stat() if path.is_file() else None
    cache = _cache.get(path)
    if cache is None or (stat and (stat.st_size < cache['position'] or stat.st_ino != cache['inode'])):
        cache = _state()
        cache['inode'] = stat.st_ino if stat else None
        _cache[path] = cache
    _cache.move_to_end(path)
    while len(_cache) > 4:
        _cache.popitem(last=False)
    if stat:
        with path.open('rb') as stream:
            stream.seek(cache['position'])
            for line in stream:
                if not line.endswith(b'\n'):
                    break
                cache['position'] += len(line)
                try:
                    notification = json.loads(line)
                except ValueError:
                    cache['malformed'] += 1
                    continue
                _apply(cache, notification.get('params', {}).get('event', {}))
    return cache


def _snapshot(cache, offset, limit, event, source):
    if event is not None:
        value=cache['raw'].get(str(event))
        if value is None:raise ValueError('事件不存在或尚未完成')
        return {'event':copy.deepcopy(value)}
    rows=list(cache['rows'].values())
    start=max(0,len(rows)-limit) if offset<0 else offset
    return {'rows':copy.deepcopy(rows[start:start+limit]),'count':len(rows),'offset':start,'active':copy.deepcopy(cache['active']),
            'malformed_records':cache['malformed'],'source':source,'read_bytes':cache['position']}


def trace_snapshot(root, *, project=None, offset=0, limit=40, event=None):
    root = Path(root).resolve()
    legacy = root/'control/events.jsonl'
    with _lock:
        if root in _live:
            return _snapshot(_live[root], offset, limit, event, 'SDK 实时通知')
    session = _session_log(root) if project is not None else None
    if session is not None:
        try:
            stat = session.stat()
            state = _read_session(Path(project), session, stat.st_mtime_ns, stat.st_size)
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
            if not legacy.is_file():
                raise ValueError('DSH 会话日志暂时无法读取，请核对项目运行时和会话文件') from error
        else:
            return _snapshot(state, offset, limit, event, session.relative_to(root).as_posix())
    with _lock:
        return _snapshot(_legacy_trace(legacy), offset, limit, event, 'control/events.jsonl')
