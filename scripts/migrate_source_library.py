"""Use the frozen November 2026 manifest only. Never classify new originals by filename."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from slopekg.library.source_catalog import (
    relocate,
    digest_file,
    safe_path,
    add_alias,
)
from slopekg.core.storage import write_json, read_json
from slopekg.core.pipeline_lock import pipeline_run_guard

REPORT = ROOT / '.private/migrations/20261124_sources'
PLAN = REPORT / 'migration.json'


def apply():
    manifest = read_json(PLAN)
    with pipeline_run_guard(ROOT / 'output/demo/.pipeline.lock'):
        # Fail before any move if a source changed or destination became occupied.
        for row in manifest['files']:
            src, dst = safe_path(ROOT, row['old_path']), safe_path(ROOT, row['new_path'])
            if src.exists() and dst.exists():
                raise ValueError('新旧两处都有文件，停止：' + row['old_path'])
            actual = src if src.exists() else dst
            expected = row['source_sha256'] if src.exists() else row.get('post_link_sha256', row['source_sha256'])
            if digest_file(actual) != expected:
                raise ValueError('文件内容与冻结清单不一致：' + row['old_path'])
        for row in manifest['files']:
            src, dst = safe_path(ROOT, row['old_path']), safe_path(ROOT, row['new_path'])
            dst.parent.mkdir(parents=True, exist_ok=True)
            if src.exists():
                src.rename(dst)
            relocate(ROOT, {**row, 'source_sha256': row.get('post_link_sha256', row['source_sha256'])}, dst)
        # Older imported monitoring/patrol catalogs predate the batch directory rename.
        # Only add their aliases after matching the recorded content hash.
        index = {r['old_path']: r for r in manifest['files']}
        monitoring = read_json(ROOT / 'output/demo/monitoring/catalog.json', {})
        patrol = read_json(ROOT / 'output/demo/inspection_history/catalog.json', {})
        refs = [(s['source_file'], s['sha256']) for s in monitoring.get('series', [])]
        if patrol.get('source_file'):
            refs.append((patrol['source_file'], patrol['source_sha256']))
        for alias, digest in refs:
            row = index.get(alias.replace('data/202610/', 'data/202610时序数据/'))
            if not row or digest != row['source_sha256']:
                raise ValueError('历史监测原件无法核对：' + alias)
            add_alias(ROOT, row, alias)
        write_json(ROOT / 'config/source-processing.json', {
            'schema_version': 1, 'automatic_basic_enabled': False,
            'note': '资料归档不自动识别；基读清单保留迁移前范围，新增资料须显式选择。',
            'basic_sources': manifest['basic_sources']})
    verify()


def verify():
    rows = read_json(PLAN)['files']
    failures = []
    for row in rows:
        old, new = safe_path(ROOT, row['old_path']), safe_path(ROOT, row['new_path'])
        if old.exists() or not new.is_file() or digest_file(new) != row.get('post_link_sha256', row['source_sha256']):
            failures.append(row['old_path'])
    result = {'files': len(rows), 'failures': failures, 'original_copies_created': 0}
    write_json(REPORT / 'verification.json', result)
    print(json.dumps(result, ensure_ascii=False))
    if failures:
        raise ValueError('迁移完整性核验失败')


def rollback():
    with pipeline_run_guard(ROOT / 'output/demo/.pipeline.lock'):
        for row in reversed(read_json(PLAN)['files']):
            old, new = safe_path(ROOT, row['old_path']), safe_path(ROOT, row['new_path'])
            if old.exists():
                raise ValueError('回退目标已存在：' + str(old))
            if digest_file(new) != row['source_sha256']:
                raise ValueError('迁移后文件有变更，不能自动回退')
            old.parent.mkdir(parents=True, exist_ok=True)
            new.rename(old)
            relocate(ROOT, row, old)
    print('Original files moved back; restore link edits separately from the link receipt.')


if __name__ == '__main__':
    args = argparse.ArgumentParser()
    args.add_argument('action', choices=['apply', 'verify', 'rollback'])
    globals()[args.parse_args().action]()
