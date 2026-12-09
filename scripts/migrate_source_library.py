"""Reviewed, resumable move-only migration; no model calls or original copies."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from slopekg.library.source_catalog import (
    register,
    relocate,
    digest_file,
    safe_path,
    basic_id,
    add_alias,
)
from slopekg.basic_scan.parsers import doc_id_for
from slopekg.core.storage import write_json, read_json
from slopekg.core.pipeline_lock import pipeline_run_guard

REPORT = ROOT / '.private/migrations/20261124_sources'
PLAN = REPORT / 'migration.json'
RAW = ROOT / 'data/rawPDF'


def target_raw(file):
    rel = file.relative_to(RAW)
    name = file.name
    if name.startswith(('01_青岚', '02_青岚')):
        return RAW / '05_模拟资料/青岚QL-17' / name
    if '原PDF第' in name:
        return RAW / '04_原件节选' / ('G245_孔家山' if name.startswith('G245') else 'G209') / name
    if name.startswith('G') and file.suffix.lower() == '.pdf':
        route = name.split('-')[0]
        return RAW / '01_工程原件' / route / name
    if name == '系统提供属性表-边坡.docx':
        return RAW / '03_研究与基础资料/属性表' / name
    if name.startswith('滑坡变形的普适性'):
        return RAW / '03_研究与基础资料/学术论文' / name
    if name == '滑坡分类等.pdf':
        return RAW / '03_研究与基础资料/分类参考' / name
    if name.endswith('.md'):
        return RAW / '02_规则来源/互联网下载' / name
    base = RAW / '02_规则来源'
    if rel.parts[0].startswith('20261123'):
        base = base / '互联网下载'
    return base / name


def plan():
    if PLAN.exists():
        raise ValueError('已有冻结迁移清单，不重复生成')
    pairs = [(p, target_raw(p)) for p in RAW.rglob('*') if p.is_file()]
    for old, new in [('202610时序数据', '07_时序与监测资料/202610时序数据'),
                     ('202611新的PDF样例', '01_工程原件/202611新的PDF样例')]:
        base = ROOT / 'data' / old
        pairs.extend((p, RAW / new / p.relative_to(base)) for p in base.rglob('*') if p.is_file())
    needs = ROOT / 'data/2026-1110需求'
    for p in needs.rglob('*'):
        if not p.is_file() or p.name.startswith('~$'):
            continue
        if p.suffix.lower() in {'.docx', '.pdf', '.png'} or p.name == '公路边坡风险评估方法2-su.md':
            name = p.name
            if name == '调查表111.docx' or name in {'37d6adfdd96df263728e64eda169b597.png', 'f2cc0e51b30137642310fd3933fc5c14.png'}:
                dst = RAW / '03_研究与基础资料/调查表' / name
            elif name == 'IMG_4096.png':
                dst = RAW / '03_研究与基础资料' / name
            else:
                if p.parent.name == '1120' and name in {'公路边坡风险评估方法2-su.md', '《公路技术状况评定标准》JTG 5210-2018.pdf'}:
                    name = p.stem + '（1120来件）' + p.suffix
                dst = RAW / '02_规则来源' / name
            pairs.append((p, dst))
    targets = [str(dst).casefold() for _, dst in pairs]
    if len(set(targets)) != len(targets):
        raise ValueError('迁移目标重名')
    rows, basic = [], []
    for src, dst in pairs:
        safe_path(ROOT, src); safe_path(ROOT, dst)
        if dst.exists():
            raise ValueError('目标已存在：' + str(dst))
        ref = register(ROOT, src)
        if src.parent == RAW and src.suffix.lower() == '.pdf':
            basic.append({k: ref[k] for k in ('source_document_id', 'source_sha256')})
        if src.suffix.lower() == '.pdf':
            basic_id(ROOT, ref, doc_id_for(src))
        rows.append({**ref, 'old_path': src.relative_to(ROOT).as_posix(),
                     'new_path': dst.relative_to(ROOT).as_posix(), 'bytes': src.stat().st_size})
    write_json(PLAN, {'schema_version': 1, 'files': rows, 'basic_sources': basic})
    print(json.dumps({'files': len(rows), 'basic_sources': len(basic), 'plan': str(PLAN)}, ensure_ascii=False))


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
    args.add_argument('action', choices=['plan', 'apply', 'verify', 'rollback'])
    globals()[args.parse_args().action]()
