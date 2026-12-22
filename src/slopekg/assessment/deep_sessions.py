"""One isolated directory per conversation. Only the parent writes session state."""
from datetime import datetime
import json
import logging
import multiprocessing
import threading
import time
from urllib.parse import quote
from uuid import UUID, uuid4

from . import deep_attachments as files, professional_archive
from .analysis_api import DirectAPI, ModelError, compact
from .analysis_sources import SourceBook
from .deep_analysis import Conversation, reports
from ..models.settings import resolve

_LOCK = threading.RLock()
_ACTIVE = {}


def busy():
    with _LOCK:
        return bool(_ACTIVE)


def now():
    return datetime.now().astimezone().isoformat(timespec='milliseconds')


def folder(paths, key):
    root = paths.output_dir / 'deep-analysis'
    if not isinstance(key, str) or len(key) != 32 or UUID(key).hex != key:
        raise ValueError('无效会话编号')
    path = root / key
    if path.resolve().parent != root.resolve() or path.resolve().name != key:
        raise ValueError('无效会话目录')
    return path


def _save(path, session):
    session['updated'] = now()
    temp = path / 'session.tmp'
    temp.write_text(compact(session), encoding='utf-8')
    temp.replace(path/'session.json')


def _read(path, sid):
    try:
        data = json.loads((path/'session.json').read_text(encoding='utf-8'))
    except FileNotFoundError:
        raise KeyError('会话不存在') from None
    if data['slope_id'] != sid or data['id'] != path.name:
        raise KeyError('会话不属于该边坡')
    if 'report_ids' not in data:
        rid = data.pop('report_id', '')
        date = data.pop('report_created', None)
        data['report_ids'] = [rid] if rid else []
        data['report_slots'] = {rid:dict(number=1, created=date)} if rid else {}
        for turn in data['turns']:
            turn['report_ids'] = data['report_ids'].copy()
    if data['turns'] and data['turns'][-1]['status'] == 'running' and path not in _ACTIVE:
        data['turns'][-1].update(status='failed', error='服务已中断，请重新提问。', current=None)
    return data


def _select(data, ids, available):
    if isinstance(ids, str):
        ids = [ids] if ids else []
    if not isinstance(ids, list) or not all(isinstance(k, str) and k for k in ids):
        raise ValueError('请选择本坡的参考报告。')
    slots = data['report_slots']
    for rid in ids:
        if rid not in available and rid not in data['report_ids']:
            raise KeyError('未找到本坡参考报告')
        if rid not in slots:
            slots[rid] = dict(number=len(slots)+1, created=available[rid]['created'])
    data['report_ids'] = list(dict.fromkeys(ids))


def create(paths, sid, report_ids=''):
    if not any(s['id'] == sid for s in professional_archive.slopes(paths)):
        raise KeyError('找不到边坡')
    session = dict(id=uuid4().hex, slope_id=sid, created=now(), title='',
                   report_ids=[], report_slots={}, turns=[], attachments=[])
    _select(session, report_ids, reports(paths, sid))
    path = folder(paths, session['id'])
    with _LOCK:
        path.mkdir(parents=True)
        _save(path, session)
    return session


def edit(paths, path, sid, action, body):
    with _LOCK:
        data = _read(path, sid)
        _idle(path)
        if action == 'rename':
            title = body.get('title')
            if not isinstance(title, str) or not title.strip():
                raise ValueError('会话名称不能为空。')
            data['title'] = title.strip()
        else:
            _select(data, body['report_ids'], reports(paths, sid))
        _save(path, data)
        return data


def history(paths, sid):
    items = []
    with _LOCK:
        for file in (paths.output_dir/'deep-analysis').glob('*/session.json'):
            try:
                data = _read(folder(paths, file.parent.name), sid)
            except KeyError:
                continue
            turns = data['turns']
            items.append(dict(id=data['id'], report_ids=data['report_ids'], updated=data['updated'],
                              title=data.get('title') or (turns[0]['question'] if turns else '新会话'),
                              count=len(turns), status=turns[-1]['status'] if turns else 'empty'))
    return sorted(items, key=lambda v: v['updated'], reverse=True)


def _idle(path):
    if path in _ACTIVE:
        raise ValueError('当前正在回答，请先停止或等待本轮结束。')


def upload(path, sid, name, raw):
    info = files.inspect(raw, name)
    with _LOCK:
        data = _read(path, sid)
        _idle(path)
        info['key'] = f"T{len(data['attachments'])+1}"
        info['added'] = now()
        data['attachments'].append(info)
        dest = path / info['key']
        dest.write_bytes(raw)
        try:
            _save(path, data)
        except OSError:
            dest.unlink(missing_ok=True)
            raise
        return data


def remove(path, sid):
    with _LOCK:
        data = _read(path, sid)
        _idle(path)
        for item in data['attachments']:
            (path/item['key']).unlink(missing_ok=True)
        (path/'session.tmp').unlink(missing_ok=True)
        (path/'session.json').unlink()
        path.rmdir()
    return dict(removed=True)


def _worker(pipe, paths, session, profile):
    """No user code. A separate process lets stop interrupt even a blocked HTTPS read."""
    api = None
    try:
        api = DirectAPI(paths.root, profile=profile)
        sid = session['slope_id']
        selected = reports(paths, sid, session['report_ids'])
        analysis = Conversation(paths, SourceBook(paths, sid), api)
        analysis.prepare_case(session, folder(paths, session['id']), selected)
        pipe.send(analysis.run_turn(pipe.send))
    except Exception as exc:
        if isinstance(exc, (ModelError, ValueError, KeyError)):
            error = str(exc)
        else:
            logging.exception('深入分析中断')
            error = '读取资料或复算时中断，请检查服务日志。'
        pipe.send(dict(status='failed', error=error, calls=api.calls if api else []))
    finally:
        pipe.close()


def _watch(path, session, proc, reader):
    turn = session['turns'][-1]
    started = time.monotonic()
    last = {}
    try:
        while True:
            # On Windows a child stopped during spawn may never open its pipe handle.
            if not reader.poll(.2):
                if not proc.is_alive() and not reader.poll():
                    break
                continue
            message = reader.recv()
            if 'status' in message:
                last = message
                break
            with _LOCK:
                if event := message.pop('event', None):
                    turn['events'].append(event)
                turn.update(message)
                _save(path, session)
    except (EOFError, OSError):
        pass
    finally:
        reader.close()
        with _LOCK:
            if proc.is_alive() and not last:
                proc.terminate()
            proc.join(timeout=3)
            if proc.is_alive():
                proc.kill()
                proc.join()
            proc.close()
            if turn.pop('stopping', False):
                last = dict(status='cancelled')
            turn.update(last or dict(status='failed', error='执行进程已退出，请重新提问。'))
            turn.update(current=None, progress='', elapsed=round(time.monotonic()-started, 1))
            del _ACTIVE[path]
            _save(path, session)


def ask(paths, path, sid, question):
    if not isinstance(question, str) or not question.strip():
        raise ValueError('请先输入问题。')
    profile = resolve(paths.root, 'professional')
    with _LOCK:
        data = _read(path, sid)
        _idle(path)
        turn = dict(id=uuid4().hex, question=question.strip(), created=now(), model=profile.model,
                    report_ids=data['report_ids'].copy(),
                    attachments=[a['key'] for a in data['attachments']], status='running',
                    progress='正在读取最新档案与资料目录', events=[], receipts=[], calls=[])
        data['turns'].append(turn)
        ctx = multiprocessing.get_context('spawn')
        reader, writer = ctx.Pipe(duplex=False)
        proc = ctx.Process(target=_worker, args=(writer, paths, data, profile), daemon=True)
        _save(path, data)
        try:
            proc.start()
        finally:
            writer.close()
        _ACTIVE[path] = (proc, turn)
        threading.Thread(target=_watch, args=(path, data, proc, reader), daemon=True).start()
        return _read(path, sid)


def stop(path, sid, turn_id):
    with _LOCK:
        data = _read(path, sid)
        if path in _ACTIVE:
            proc, turn = _ACTIVE[path]
            if turn['id'] != turn_id:
                raise ValueError('该轮次已经结束，请刷新。')
            turn['stopping'] = True
            proc.terminate()
            data['turns'][-1]['progress'] = '正在停止'
        return data


def _send_file(handler, path, sid, query, preview):
    with _LOCK:
        data = _read(path, sid)
        item = next((a for a in data['attachments'] if a['key'] == query['key'][0]), None)
        if not item:
            raise KeyError('附件不存在')
        raw = files.page(path, item, int(query['page'][0])) if preview else files.read(path, item)
    handler.send_response(200)
    handler.send_header('Content-Type', 'image/jpeg' if preview else item['mime'])
    handler.send_header('Content-Length', str(len(raw)))
    handler.send_header('X-Content-Type-Options', 'nosniff')
    if not preview:
        handler.send_header('Content-Disposition', "inline; filename*=UTF-8''"+quote(item['label'], safe=''))
    handler.end_headers()
    handler.wfile.write(raw)


def route(handler, paths, action, query):
    if handler.command == 'GET':
        sid = query['slope_id'][0]
        if action == 'list':
            result = dict(items=history(paths, sid), reports=list(reports(paths, sid).values()))
        else:
            path = folder(paths, query['id'][0])
            if action in ('file', 'page'):
                _send_file(handler, path, sid, query, action == 'page')
                return True
            if action != 'get':
                raise KeyError(action)
            with _LOCK:
                result = _read(path, sid)
    elif handler.command == 'POST' and action == 'upload':
        size = int(handler.headers.get('Content-Length', 0))
        if not 0 < size <= files.LIMIT:
            raise ValueError('附件不能为空，单份不超过 40 MB。')
        raw = handler.rfile.read(size)
        if len(raw) != size:
            raise ValueError('文件传输未完成，请重新上传。')
        result = upload(folder(paths, query['id'][0]), query['slope_id'][0], query['name'][0], raw)
    elif handler.command == 'POST':
        body = handler.read_json_body()
        sid = body['slope_id']
        if action == 'create':
            result = create(paths, sid, body.get('report_ids', body.get('report_id') or ''))
        else:
            path = folder(paths, body['id'])
            if action in ('rename', 'reports'):
                result = edit(paths, path, sid, action, body)
            elif action == 'ask':
                result = ask(paths, path, sid, body['question'])
            elif action == 'stop':
                result = stop(path, sid, body['turn_id'])
            elif action == 'delete':
                result = remove(path, sid)
            else:
                raise KeyError(action)
    else:
        raise KeyError(action)
    if 'report_slots' in result:
        available = reports(paths, sid)
        result['missing_report_ids'] = [k for k in result['report_slots'] if k not in available]
    handler.write_json(result)
    return True
