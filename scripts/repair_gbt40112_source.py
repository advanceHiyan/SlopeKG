"""Move the recovered GB/T original in place; retain both identities and versions.

Default invocation only checks. Apply and rollback use an exact row-level receipt,
not a replacement database, and can resume after a process interruption.
"""
from contextlib import closing
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from slopekg.library.source_catalog import catalog_path, digest_file, key, safe_path
from slopekg.core.pipeline_lock import pipeline_run_guard

SPEC = {
    'old_id': 'src_adffc0018002465c8719ab13cfea8404',
    'old_sha': 'bddc7e43305f6384d4d193793e03b2d5cc3006649df7796d8f7f36c0030dc583',
    'new_id': 'src_d6ac143e5380474ebd268e3847e55eff',
    'new_sha': '29d5cffca9f7b4bd470c525a9bb10c91554df4185835d77781b0ff788c853579',
    'origin': 'outputs/20261028_滑坡现状评估逻辑/国标原件.pdf',
    'destination': 'data/rawPDF/02_规则来源/历史版本/GB_T_40112-2021_bddc7e43.pdf',
    'old_location': 'data/rawPDF/02_规则来源/2021地质灾害评估规范.pdf',
    'new_location': 'data/rawPDF/02_规则来源/地质灾害危险性评估规范-国标.pdf',
    'manifests': ['.private/migrations/20261124_sources/migration.json',
                  '.private/migrations/20261124_sources/layout-adjustment.json'],
}
RECEIPT = '.private/migrations/20261202_gbt40112_source_repair/receipt.json'
PROTECTED_FILES = (
    'data/standards/assessment_rules.review.json',
    'data/standards/GBT40112-2021/landslide_current.review.json',
    'output/demo/manual/assessment_rules.json',
    '.private/reviews/20261201_real_case_coverage/REAL-G209-202109-frozen.json',
    '.private/reviews/20261201_real_case_coverage/REAL-KJS-2019-2021-frozen.json',
    '.private/reviews/20261201_real_case_coverage/rules-frozen.json',
    'config/source-processing.json',
)
PROTECTED_DATABASES = (
    'output/demo/assessment-workspace/assessment.sqlite',
    '.private/reviews/20261201_real_case_coverage/workspace/assessment-workspace/assessment.sqlite',
)


def _connect(root, *, writable=False):
    path = catalog_path(root)
    return sqlite3.connect(path.resolve().as_uri() + ('?mode=rw' if writable else '?mode=ro'), uri=True)


def _state(db, spec):
    ids = (spec['old_id'], spec['new_id'])
    return {
        'versions': [list(r) for r in db.execute('SELECT document_id,sha256,relative_path FROM versions '
                                               'WHERE document_id IN (?,?) ORDER BY 1,2,3', ids)],
        'aliases': [list(r) for r in db.execute('SELECT alias,document_id,sha256 FROM aliases '
                                              'WHERE document_id IN (?,?) ORDER BY 1,2,3', ids)],
        'legacy_ids': [list(r) for r in db.execute('SELECT document_id,basic_id FROM legacy_ids '
                                                 'WHERE document_id IN (?,?) ORDER BY 1,2', ids)],
    }


def _protected(root):
    files = {p: digest_file(safe_path(root, p)) for p in PROTECTED_FILES if safe_path(root, p).is_file()}
    records = {}
    for name in PROTECTED_DATABASES:
        path = safe_path(root, name)
        if not path.is_file():
            continue
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
            tables = {r[0] for r in db.execute('SELECT name FROM sqlite_master WHERE type="table"')}
            records[name] = {table: {rid: hashlib.sha256(payload.encode('utf-8')).hexdigest()
                                    for rid, payload in db.execute(f'SELECT record_id,payload FROM {table}')}
                             for table in ('hybrid_case', 'hybrid_result', 'hybrid_review') if table in tables}
    return {'files': files, 'records': records}


def _verify_protected(root, expected):
    current = _protected(root)
    for name, digest in expected['files'].items():
        if current['files'].get(name) != digest:
            raise ValueError('冻结文件发生变化：' + name)
    for name, tables in expected['records'].items():
        for table, records in tables.items():
            for rid, digest in records.items():
                if current['records'].get(name, {}).get(table, {}).get(rid) != digest:
                    raise ValueError('旧评价记录发生变化：' + name + '/' + table + '/' + rid)


def _paths(root, spec):
    # Resolve both endpoints before any move, including existing symlink parents.
    paths = {name: safe_path(root, spec[name]) for name in ('origin', 'destination', 'new_location')}
    if not paths['destination'].is_relative_to(safe_path(root, 'data/rawPDF')):
        raise ValueError('历史原件目标必须在 data/rawPDF 内')
    return paths


def _file_state(root, spec):
    paths = _paths(root, spec)
    if not paths['new_location'].is_file() or digest_file(paths['new_location']) != spec['new_sha']:
        raise ValueError('现行国标原件指纹不符')
    present = [name for name in ('origin', 'destination') if paths[name].exists()]
    if len(present) != 1:
        raise ValueError('历史原件必须且只能位于迁移前或迁移后位置')
    location = present[0]
    if not paths[location].is_file() or digest_file(paths[location]) != spec['old_sha']:
        raise ValueError('历史国标原件指纹不符')
    return location


def prepare(root, spec=SPEC):
    """Read-only preflight. The historical manifests establish each old alias."""
    root = Path(root).resolve()
    if _file_state(root, spec) != 'origin':
        raise ValueError('已移动的原件必须通过原迁移回执恢复，不能重新生成计划')
    historical = set()
    provenance = {}
    for name in spec['manifests']:
        path = safe_path(root, name)
        content = json.loads(path.read_text(encoding='utf-8'))
        rows = [r for r in content['files'] if r.get('source_document_id') == spec['old_id']
                and r.get('source_sha256') == spec['old_sha']]
        if len(rows) != 1:
            raise ValueError('迁移历史不能唯一证明旧版本：' + name)
        row = rows[0]
        historical.update(row[k] for k in ('relative_path', 'old_path', 'new_path') if row.get(k))
        historical.update(row.get('intermediate_paths', []))
        provenance[name] = digest_file(path)
    if spec['old_location'] not in historical:
        raise ValueError('旧登记位置未获迁移记录证明')
    aliases = set()
    for name in historical | {spec['origin'], spec['destination']}:
        path = safe_path(root, name)
        aliases.update((key(path.relative_to(root).as_posix()), key(str(path))))
    with closing(_connect(root)) as db:
        before = _state(db, spec)
        expected_versions = sorted([[spec['old_id'], spec['old_sha'], spec['old_location']],
                                    [spec['new_id'], spec['new_sha'], spec['new_location']]])
        if before['versions'] != expected_versions:
            raise ValueError('国标身份或版本登记与已核对状态不一致')
        for alias in aliases:
            for doc, sha in db.execute('SELECT document_id,sha256 FROM aliases WHERE alias=?', (alias,)):
                if [doc, sha] not in [[spec['old_id'], spec['old_sha']], [spec['new_id'], spec['new_sha']]]:
                    raise ValueError('待恢复别名被其他身份占用：' + alias)
                if alias in {key(spec['destination']), key(str(safe_path(root, spec['destination'])))} and doc != spec['old_id']:
                    raise ValueError('迁移目标已被其他资料占用')
    added = sorted([alias, spec['old_id'], spec['old_sha']] for alias in aliases
                   if [alias, spec['old_id'], spec['old_sha']] not in before['aliases'])
    after = json.loads(json.dumps(before))
    for row in after['versions']:
        if row[:2] == [spec['old_id'], spec['old_sha']]:
            row[2] = spec['destination']
    after['aliases'] = sorted(before['aliases'] + added)
    return {'schema_version': 1, 'spec': spec, 'before': before, 'after': after, 'added_aliases': added,
            'provenance': provenance, 'protected': _protected(root), 'status': 'prepared'}


def _verify_plan(root, plan, spec):
    if plan.get('schema_version') != 1 or plan.get('spec') != spec:
        raise ValueError('迁移回执不属于本次固定来源修复')
    _paths(root, spec)
    for name, digest in plan['provenance'].items():
        if digest_file(safe_path(root, name)) != digest:
            raise ValueError('迁移依据已变化：' + name)
    _verify_protected(root, plan['protected'])


def _guard_aliases(db, plan):
    allowed = {tuple(row) for row in plan['after']['aliases']}
    for alias in {row[0] for row in plan['added_aliases']}:
        rows = db.execute('SELECT alias,document_id,sha256 FROM aliases WHERE alias=?', (alias,))
        if any(tuple(row) not in allowed for row in rows):
            raise ValueError('待恢复别名已有其他身份或版本，拒绝覆盖：' + alias)


def inspect(root, plan, spec=SPEC):
    _verify_plan(root, plan, spec)
    with closing(_connect(root)) as db:
        _guard_aliases(db, plan)
        state = _state(db, spec)
    stage = next((stage for stage in ('before', 'after') if state == plan[stage]), None)
    if stage is None:
        raise ValueError('来源登记已有其他变更，拒绝覆盖；请核对迁移回执')
    return {'catalog': stage, 'file': _file_state(root, spec)}


def _save(path, plan):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temporary.replace(path)


def _move(source, destination):
    if destination.exists():
        raise ValueError('迁移目标已存在，禁止覆盖')
    destination.parent.mkdir(parents=True, exist_ok=True)
    source.rename(destination)


def _write_catalog(db, plan, forward):
    spec = plan['spec']
    if forward:
        db.executemany('INSERT INTO aliases(alias,document_id,sha256) VALUES (?,?,?)', plan['added_aliases'])
    else:
        db.executemany('DELETE FROM aliases WHERE alias=? AND document_id=? AND sha256=?', plan['added_aliases'])
    db.execute('UPDATE versions SET relative_path=? WHERE document_id=? AND sha256=?',
               (spec['destination'] if forward else spec['old_location'], spec['old_id'], spec['old_sha']))


def change(root, *, forward, spec=SPEC, receipt=RECEIPT):
    """Apply/rollback only the recorded rows; interrupted states are resumable."""
    root = Path(root).resolve()
    receipt_path = safe_path(root, receipt)
    with pipeline_run_guard(root / 'output/demo/.pipeline.lock'):
        if receipt_path.exists():
            plan = json.loads(receipt_path.read_text(encoding='utf-8'))
        elif forward:
            plan = prepare(root, spec)
            _save(receipt_path, plan)
        else:
            raise ValueError('缺少迁移回执，不能回滚')
        start = inspect(root, plan, spec)
        target = {'catalog': 'after' if forward else 'before', 'file': 'destination' if forward else 'origin'}
        paths = _paths(root, spec)
        db = _connect(root, writable=True)
        moved = False
        try:
            db.execute('BEGIN IMMEDIATE')
            _guard_aliases(db, plan)
            current = _state(db, spec)
            if current not in (plan['before'], plan['after']):
                raise ValueError('来源登记已有其他变更，拒绝覆盖')
            if _file_state(root, spec) != target['file']:
                source = 'origin' if forward else 'destination'
                _move(paths[source], paths[target['file']])
                moved = True
            if current != plan[target['catalog']]:
                _write_catalog(db, plan, forward)
            if _state(db, spec) != plan[target['catalog']] or _file_state(root, spec) != target['file']:
                raise ValueError('迁移后核验未通过')
            db.commit()
        except Exception:
            db.rollback()
            if moved:
                _move(paths[target['file']], paths[start['file']])
            raise
        finally:
            db.close()
        final = inspect(root, plan, spec)
        if start != final or plan['status'] != ('applied' if forward else 'rolled_back'):
            plan.update(status='applied' if forward else 'rolled_back',
                        verified_at=datetime.now(timezone.utc).isoformat(), verified=final)
            _save(receipt_path, plan)
        return {'changed': start != final, 'status': plan['status'], 'verified': final,
                'added_aliases': len(plan['added_aliases']), 'protected_files': len(plan['protected']['files']),
                'protected_records': sum(len(rows) for tables in plan['protected']['records'].values() for rows in tables.values()),
                'receipt': receipt}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--apply', action='store_true')
    group.add_argument('--rollback', action='store_true')
    args = parser.parse_args()
    if args.apply or args.rollback:
        result = change(ROOT, forward=args.apply)
    else:
        path = safe_path(ROOT, RECEIPT)
        plan = json.loads(path.read_text(encoding='utf-8')) if path.exists() else prepare(ROOT)
        result = {'read_only': True, **inspect(ROOT, plan), 'added_aliases': len(plan['added_aliases']),
                  'origin': str(safe_path(ROOT, SPEC['origin'])),
                  'destination': str(safe_path(ROOT, SPEC['destination']))}
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
