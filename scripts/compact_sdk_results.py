"""Preview or compact legacy SDK exports whose events already exist in JSONL."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile


ROOT = Path(__file__).resolve().parents[1]
FINISHED = {'completed', 'partial', 'failed', 'cancelled'}


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _read_json(value):
    def unique_fields(pairs):
        result = {}
        for key, item in pairs:
            if key in result:
                raise ValueError('JSON含重复字段，拒绝精简')
            result[key] = item
        return result
    return json.loads(value, object_pairs_hook=unique_fields)


def _stamp(path):
    value = path.stat()
    return value.st_size, value.st_mtime_ns, value.st_ino


def _checked_path(path, root):
    path = Path(os.path.abspath(path))
    if not path.is_relative_to(root) or not path.resolve().is_relative_to(root):
        raise ValueError('文件必须位于指定项目内')
    relative = path.relative_to(root)
    if relative.parts[:2] == ('.private', 'evaluation'):
        raise ValueError('不处理独立验收资料')
    for entry in (path, *path.parents):
        if entry == root:
            break
        info = entry.lstat()
        if entry.is_symlink() or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError('不处理链接路径')
    return path


def compact_result(path: Path, *, root: Path = ROOT, apply: bool = False) -> dict:
    """Retain every event in JSONL and replace only an equivalent, finished export."""
    root = root.resolve()
    path = _checked_path(path, root)
    if path.name != 'sdk_result.json' or path.parent.name != 'control':
        raise ValueError('仅处理 control/sdk_result.json')
    events_path = _checked_path(path.with_name('events.jsonl'), root)
    run_path = _checked_path(path.parent.parent / 'run.json', root)
    watched = {file: _stamp(file) for file in (path, events_path, run_path)}
    run = _read_json(run_path.read_text(encoding='utf-8'))
    if not isinstance(run, dict) or run.get('processing_status') not in FINISHED or not run.get('finished_at'):
        raise ValueError('任务尚未确认结束，拒绝精简')
    result = _read_json(path.read_text(encoding='utf-8'))
    if not isinstance(result, dict):
        raise ValueError('SDK结果不是对象，拒绝精简')
    if result.get('storage_format') == 'sdk-summary-v1' and 'events' not in result and 'notifications' not in result:
        return {'path': str(path), 'status': 'already_compact', 'saved_bytes': 0}
    if 'storage_format' in result or 'event_log' in result:
        raise ValueError('文件已含其他存储元数据，拒绝覆盖')
    notifications, events = result.get('notifications'), result.get('events')
    if not isinstance(notifications, list) or not isinstance(events, list):
        raise ValueError('缺少完整 events/notifications，拒绝丢弃未知内容')
    digest = hashlib.sha256()
    count = event_count = 0
    with events_path.open('rb') as stream:
        for line in stream:
            digest.update(line)
            if not line.strip():
                continue
            notification = _read_json(line)
            if not isinstance(notification, dict):
                raise ValueError('事件日志包含非通知对象')
            if count >= len(notifications) or _json(notification) != _json(notifications[count]):
                raise ValueError('events.jsonl 与 notifications 内容不同')
            if notification.get('method') == 'session.event':
                event = notification.get('params', {}).get('event')
                if event_count >= len(events) or _json(event) != _json(events[event_count]):
                    raise ValueError('events 与通知中的事件内容不同')
                event_count += 1
            count += 1
    if count != len(notifications) or event_count != len(events):
        raise ValueError('事件数量不一致，拒绝精简')
    compact = {key: value for key, value in result.items() if key not in {'events', 'notifications'}}
    compact.update(storage_format='sdk-summary-v1', event_log={
        'file': 'events.jsonl', 'sha256': digest.hexdigest(),
        'notifications': count, 'events': event_count,
    })
    encoded = (json.dumps(compact, ensure_ascii=False, indent=2, allow_nan=False) + '\n').encode('utf-8')
    saved = watched[path][0] - len(encoded)
    if saved <= 0:
        return {'path': str(path), 'status': 'no_saving', 'saved_bytes': 0}
    summary = {'path': str(path), 'status': 'compacted' if apply else 'preview',
               'saved_bytes': saved, 'events': event_count, 'notifications': count}
    if apply:
        handle = tempfile.NamedTemporaryFile(dir=path.parent, prefix='.sdk-result-', suffix='.tmp', delete=False)
        temporary = Path(handle.name)
        try:
            with handle:
                handle.write(encoded)
            if any(_stamp(file) != stamp for file, stamp in watched.items()):
                raise ValueError('核验期间任务文件发生变化，拒绝替换')
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('files', nargs='+', type=Path, help='Explicit control/sdk_result.json paths')
    parser.add_argument('--apply', action='store_true', help='Replace verified duplicate exports; default is preview')
    args = parser.parse_args()
    failed = False
    for file in args.files:
        try:
            outcome = compact_result(file, apply=args.apply)
        except (OSError, ValueError, TypeError) as exc:
            failed = True
            outcome = {'path': str(file), 'status': 'refused', 'error': str(exc)}
        print(json.dumps(outcome, ensure_ascii=False))
    return int(failed)


if __name__ == '__main__':
    raise SystemExit(main())
