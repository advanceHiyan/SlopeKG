"""Read-only inventory of protected references and original hashes before a fresh start."""
from __future__ import annotations

from collections import Counter
from contextlib import closing
import argparse
import json
from pathlib import Path
import re
import sqlite3
import sys

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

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


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    print(json.dumps(inspect(parser.parse_args().root),ensure_ascii=False,indent=2))
