"""Read-only preflight and isolated replay of archived smart-recognition drafts.

No command in this module changes a service path, upgrades a database in place
or re-applies a human decision. The output is an audit, never permission to switch.
"""
from __future__ import annotations

from collections import Counter
from contextlib import closing
import argparse
import json
from pathlib import Path
import re
import sqlite3
import sys
from tempfile import TemporaryDirectory

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from slopekg.config import DemoPaths
from slopekg.core.task_state import ACTIVE
from slopekg.library import slope_library as lib


PROTECTED = ('slopes', 'slope_identity_keys', 'slope_identity_events', 'history', 'confirmations',
             'attribute_records', 'attribute_changes', 'field_descriptions', 'slope_subjects')
AUXILIARY = ('assessment-workspace', 'assessment-pilot', 'assessment-debug')
BUSY = ACTIVE | {'preparing_inputs', 'starting', 'processing'}


def _json(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def _sha(path):
    return lib.file_hash(path)


def _quiet(output):
    if (output / '.pipeline.lock').exists() or any((output / 'maintenance/pending').glob('*.json')):
        raise ValueError('存在流水线锁或未完成清理，请先等待任务释放，不更改原工作区')
    for base in ('jobs', 'assessment-workspace/tasks'):
        for path in (output / base).rglob('*.json'):
            if _json(path).get('status') in BUSY:
                raise ValueError('存在执行中的识别或研判任务，暂停演练')


def _query(path, *, library=False):
    """Immutable mode never creates WAL/SHM files. Only inspect quiescent databases."""
    if not path.is_file():
        raise ValueError(f'找不到待核查数据库 {path.name}')
    if any(path.with_name(path.name + suffix).exists() for suffix in ('-wal', '-shm', '-journal')):
        raise ValueError(f'{path.name} 有活动数据库文件，请等待业务连接关闭后核查')
    before = _sha(path)
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro&immutable=1', uri=True)) as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('PRAGMA trusted_schema=OFF')
        if db.execute('PRAGMA quick_check').fetchall() != [('ok',)] or db.execute('PRAGMA foreign_key_check').fetchone():
            raise ValueError(f'{path.name} 完整性或外键校验不通过')
        counts = {}
        for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
            if not re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]*', name):
                raise ValueError('存在无法核查的表名')
            counts[name] = db.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0]
        result = {'sha256':before, 'schema':db.execute('PRAGMA user_version').fetchone()[0],
                  'counts':counts, 'quick_check':'ok', 'foreign_key_violations':0}
        if library:
            result['linked'] = db.execute('SELECT count(*) FROM bindings WHERE slope_id IS NOT NULL').fetchone()[0]
            result['sources'] = sorted(row[0] for row in db.execute('SELECT hash FROM sources'))
            result['drafts'] = []
            for sid, route, rid, sha, payload in db.execute(
                    'SELECT id,route,run_id,source_hash,payload FROM snapshots ORDER BY route,run_id,source_hash'):
                raw = [json.loads(row[0]) for row in db.execute('SELECT payload FROM records WHERE snapshot_id=?', (sid,))]
                facts = sorted(lib.digest(f['raw']) for r in raw for f in r['facts'])
                objects = sorted(lib.digest(r['object']) for r in raw)
                result['drafts'].append({'route':route,'run_id':rid,'source':sha, 'objects':len(raw),
                    'facts':len(facts), 'pages':json.loads(payload)['selected_pages'],
                    'content_hash':lib.digest([objects,facts])})
    if before != _sha(path):
        raise ValueError('数据库在核查期间发生变化，核查无效')
    return result


def inspect(root):
    """Summarize references, protected data and source digests, without opening the application store."""
    root = Path(root).resolve(strict=True)
    output = root / 'output/demo'
    _quiet(output)
    previous = _query(output / lib.DATABASE, library=True)
    protected = {k:previous['counts'][k] for k in PROTECTED if previous['counts'].get(k)}
    if previous['linked']:
        protected['linked_bindings'] = previous['linked']
    auxiliary = {}
    for name in AUXILIARY:
        path = output / name / 'assessment.sqlite'
        if path.is_file():
            auxiliary[name] = _query(path)
            if name == 'assessment-workspace' and sum(auxiliary[name]['counts'].values()):
                protected[name] = sum(auxiliary[name]['counts'].values())
    for sha in previous['sources']:
        if not re.fullmatch('[0-9a-f]{64}', sha) or _sha(output / 'slope-library/sources' / (sha+'.pdf')) != sha:
            raise ValueError('归档 PDF 与登记的原件摘要不符，暂停演练')
    recognized = {s['run_id'] for s in previous['drafts'] if s['route']=='agent'}
    runs = {}
    for path in sorted((output / 'agent-recognition/runs').glob('*/run.json')):
        run = _json(path)
        if run.get('processing_status') in BUSY:
            raise ValueError('存在执行中的智能识别，请等待结束')
        rid = path.parent.name
        if run.get('run_id') != rid:
            raise ValueError('识别记录与所在任务目录编号不一致')
        runs[rid] = {'sha256':_sha(path), 'status':run.get('processing_status'),
                     'has_snapshot':rid in recognized}
    if recognized - runs.keys() or any(runs[rid]['status'] != 'completed' for rid in recognized):
        raise ValueError('已登记快照的识别原记录缺失或尚未完成')
    if any(s['route'] != 'agent' for s in previous['drafts']):
        protected['other_routes'] = sum(s['route'] != 'agent' for s in previous['drafts'])
    return {'database':previous, 'assessments':auxiliary, 'protected':protected, 'runs':runs,
            'independent_archives':sorted(set(previous['sources']) - {s['source'] for s in previous['drafts']})}


def rehearse(root, target):
    """Exercise a private output path and reopen the untouched source before returning."""
    root, target = Path(root).resolve(strict=True), Path(target).resolve()
    if target.is_relative_to(root) or root.is_relative_to(target):
        raise ValueError('演练位置须在原项目外，不能与原工作区重叠')
    if target.exists():
        raise ValueError('演练目标必须是全新目录，禁止覆盖已有文件')
    initial = inspect(root)
    if initial['protected']:
        raise ValueError('存在受保护的人工记录、关联或研判，请制定专项保留方案，禁止自动转写')
    target.mkdir(exist_ok=False)
    paths = DemoPaths(root=root, raw_dir=root/'data/rawPDF', output_dir=target)
    with lib.database(paths):
        pass
    for rid, item in initial['runs'].items():
        if not item['has_snapshot']:
            continue
        _quiet(root / 'output/demo')
        path = root / 'output/demo/agent-recognition/runs' / rid / 'run.json'
        if item['sha256'] != _sha(path):
            raise ValueError('原任务在演练期间变化，停止回放')
        run = _json(path)
        expected = Counter(s['source'] for s in initial['database']['drafts'] if s['run_id']==rid)
        if (run.get('recognizer')!='agent' or run.get('errors')
                or Counter(d.get('source_sha256') for d in run['documents'])!=expected):
            raise ValueError('识别原记录与已保存范围不一致，不能恢复未保存的资料')
        first = lib.ingest(paths, run, route='agent')
        again = lib.ingest(paths, run, route='agent')
        if first['status']!='stored' or first!=again:
            raise ValueError('回放结果不完整或二次回放不一致')
    rebuilt = _query(lib.database_path(paths), library=True)
    if (rebuilt['schema'] != 2 or rebuilt['drafts'] != initial['database']['drafts']
            or rebuilt['linked'] or any(rebuilt['counts'].get(k) for k in PROTECTED)):
        raise ValueError('新旧原始识别内容不一致，或演练意外产生业务值')
    for sha in rebuilt['sources']:
        if _sha(target/'slope-library/sources'/(sha+'.pdf')) != sha:
            raise ValueError('回放 PDF 与原件不一致')
    # Only this process used the private data path. Reopen the original using
    # the same read-only checks, including its independent files and task digests.
    restored = inspect(root)
    if restored != initial:
        raise ValueError('原工作区前后核查不一致，结果无效')
    return {'source':initial, 'rehearsal':rebuilt, 'rollback_verified':True,
            'source_unchanged':True, 'service_switched':False, 'authorized_for_cutover':False}


def main():
    parser = argparse.ArgumentParser(description='只读核对旧库，或在新建临时目录试放智能识别草稿。绝不切换服务。')
    parser.add_argument('--source-root', required=True, type=Path, help='被核查项目根目录')
    parser.add_argument('--rehearse', action='store_true', help='用临时库回放已入资料库的智能识别草稿后返回原路径')
    args = parser.parse_args()
    try:
        if args.rehearse:
            with TemporaryDirectory(prefix='slope-dossier-check-') as temp:
                report = rehearse(args.source_root, Path(temp)/'isolated')
        else:
            report = {'source':inspect(args.source_root), 'authorized_for_cutover':False}
        print(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2))
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
