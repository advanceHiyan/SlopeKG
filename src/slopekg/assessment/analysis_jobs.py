"""One saved analysis per request. The archive and rule sources remain read only."""
import json
import logging
import os
import sqlite3
import threading
from contextlib import closing
from datetime import datetime
from uuid import uuid4

from . import professional_archive, professional_rules
from .analysis_api import DirectAPI, compact, ModelError
from .analysis_engine import Investigation, Cancelled, require_body
from .analysis_sources import SourceBook
from ..models.settings import resolve
from ..core.task_state import alive

_LOCK = threading.RLock()
_ACTIVE = {}
_RUNNING = ('queued', 'running')
_FIELDS = ('id', 'slope_id', 'slope_name', 'status', 'method', 'progress', 'created', 'updated',
           'error', 'model', 'parent_id', 'note_count', 'pid')


def busy():
    from . import deep_sessions
    with _LOCK:
        return bool(_ACTIVE) or deep_sessions.busy()


def _now():
    return datetime.now().astimezone().isoformat(timespec='milliseconds')


def _file(paths):
    return paths.output_dir / 'professional-analysis' / 'reports.sqlite3'


def _save(paths, job, *, new=False):
    job['updated'] = _now()
    job['note_count'] = len(job['notes'])
    summary = compact({k:job[k] for k in _FIELDS})
    path = _file(paths)
    if new:
        path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        if new:
            db.execute('CREATE TABLE IF NOT EXISTS analyses (id TEXT PRIMARY KEY, slope_id TEXT, summary TEXT, report TEXT)')
            db.execute('INSERT INTO analyses VALUES(?,?,?,?)',
                       (job['id'], job['slope_id'], summary, compact(job)))
        elif not db.execute('UPDATE analyses SET summary=?, report=? WHERE id=?',
                            (summary,compact(job),job['id'])).rowcount:
            raise KeyError('报告已删除')


def _state(job):
    if job['status'] in _RUNNING and job['id'] not in _ACTIVE:
        if job['pid'] != os.getpid() and alive(job, started_at=job['created']):
            return job
        job.update(status='failed', progress='任务中断', error='运行任务的服务已退出，可重新分析。')
    return job


def get(paths, key):
    with _LOCK:
        if _file(paths).is_file():
            with closing(sqlite3.connect(_file(paths))) as db:
                row = db.execute('SELECT report FROM analyses WHERE id=?',(key,)).fetchone()
                if row:
                    return _state(json.loads(row[0]))
    raise KeyError('未找到该分析记录')


def history(paths, slope_id):
    with _LOCK:
        if not _file(paths).is_file():
            return []
        with closing(sqlite3.connect(_file(paths))) as db:
            return [_state(json.loads(s)) for s, in db.execute(
                'SELECT summary FROM analyses WHERE slope_id=? ORDER BY rowid DESC', (slope_id,))]


def _execute(paths, job, profile, cancel):
    def progress(**changes):
        with _LOCK:
            if cancel.is_set():
                raise Cancelled
            job.update(changes)
            _save(paths,job)

    api = None
    try:
        progress(status='running', progress='正在核对边坡和关联资料')
        book = SourceBook(paths,job['slope_id'])
        data = book.context()
        if not any(data[k] for k in ('rows','pending','recognition','documents','monitoring','inspections')):
            raise ValueError('本坡还没有可分析的资料，请先关联工程资料或补充档案。')
        api = DirectAPI(paths.root, profile=profile, cancel=cancel)
        task = Investigation(paths, book, api, method=job['method'], progress=progress)
        result = task.run()
        require_body(result.get('summary'), result.get('findings') or [])
        job.update(**result, status='partial' if result.get('issues') else 'complete')
        if job['status'] == 'partial':
            job['progress'] = '已出分析结果，部分依据需核对'
    except Cancelled:
        cancel.set()
    except Exception as exc:
        if isinstance(exc, (ValueError,ModelError,KeyError)):
            reason = str(exc)
        else:
            reason = '分析中断，请检查服务日志并重新分析。'
            logging.exception('专业分析中断 %s', job['id'])
        job.update(status='partial' if job['receipts'] or job['findings'] or job['summary'] else 'failed',
                   progress='分析未完成', error=reason)
    finally:
        with _LOCK:
            if api:
                job.update(calls=api.calls)
            if cancel.is_set():
                job.update(status='cancelled', progress='已停止，保留已经完成的工作')
            try:
                _save(paths,job)
            finally:
                del _ACTIVE[job['id']]


def start(paths, body):
    sid, method = body.get('slope_id'), body.get('method') or ''
    parent = body.get('parent_id') or ''
    slope = next((s for s in professional_archive.slopes(paths) if s['id']==sid), None)
    if not slope:
        raise KeyError('该边坡不存在')
    if method and method not in {r['method'] for r in professional_rules.catalog()}:
        raise ValueError('未找到该分析方法')
    profile = resolve(paths.root,'professional')
    with _LOCK:
        if parent and get(paths,parent)['slope_id'] != sid:
            raise ValueError('请从同一边坡的报告发起重算。')
        for item in history(paths,sid):
            if item['status'] in _RUNNING and item['method']==method:
                return get(paths,item['id'])
        key = uuid4().hex
        job = dict(id=key,slope_id=sid,slope_name=slope['name'],pid=os.getpid(),method=method,
                   parent_id=parent,model=profile.model,created=_now(),status='queued',progress='已提交',
                   error='',summary='',findings=[],receipts=[],sources={},references={},notes=[],issues=[],calls=[])
        _save(paths,job,new=True)
        first = dict(job)
        cancel = _ACTIVE[key] = threading.Event()
        try:
            threading.Thread(name='professional-'+key, target=_execute,
                             args=(paths,job,profile,cancel),daemon=True).start()
        except Exception:
            del _ACTIVE[key]
            raise
        return first


def change(paths, action, body):
    with _LOCK:
        job = get(paths,body['id'])
        key = job['id']
        if action == 'cancel':
            if key in _ACTIVE:
                _ACTIVE[key].set()
                job['progress'] = '正在停止，等待本次请求结束'
                _save(paths,job)
            elif job['status'] in _RUNNING:
                raise ValueError('请从发起分析的服务停止该任务。')
        elif job['status'] in _RUNNING:
            raise ValueError('请在分析结束后操作。')
        elif action == 'remove':
            with closing(sqlite3.connect(_file(paths))) as db, db:
                db.execute('DELETE FROM analyses WHERE id=?',(key,))
                for child in history(paths,job['slope_id']):
                    if child['parent_id']==key:
                        db.execute("""UPDATE analyses SET summary=json_set(summary,'$.parent_id',''),
                            report=json_set(report,'$.parent_id','') WHERE id=?""", (child['id'],))
            return {'removed':True}
        elif action == 'note':
            text = body.get('text')
            if not isinstance(text,str) or not text.strip():
                raise ValueError('请写下人工复核意见。')
            job['notes'].append(dict(method=body.get('method') or '', text=text.strip(), created=_now()))
            _save(paths,job)
        else:
            raise ValueError('未知操作')
        return job
