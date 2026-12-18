"""Stable source identity/version and project-relative physical locations.

The SQLite catalog is project data, not a recognition cache. A move updates a
location; it never changes a document identity or rewrites frozen evidence.

本模块只登记身份、版本和路径，不复制 PDF。资料库归档副本由
slope_library._ingest_document 保存；项目唯一受管理副本尚未统一实现。
"""
from contextlib import closing
import hashlib
from pathlib import Path, PureWindowsPath
import re
import sqlite3
import uuid

from ..core.storage import verify_file_sha256


def catalog_path(root):
    return Path(root) / 'data/source_catalog.sqlite3'


def digest_file(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def safe_path(root, value):
    root = Path(root).resolve()
    value = str(value).replace('\\', '/')
    if PureWindowsPath(value).is_absolute() and not Path(value).is_absolute():
        raise ValueError('旧机器绝对路径需要登记映射')
    path = (root / value).resolve()
    lower = path.as_posix().lower()
    if (not path.is_relative_to(root) or '/.private/evaluation/' in lower
            or re.search(r'/(?:sealed_holdout|r0[123])(?:/|$)', lower)):
        raise ValueError('资料路径不在开放项目范围')
    return path


def key(value):
    return str(value).replace('\\', '/').casefold()


def _connect(root, create=False):
    path = catalog_path(root)
    if create:
        path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(path, timeout=30)
        db.executescript('''
          CREATE TABLE IF NOT EXISTS versions (
            document_id TEXT NOT NULL, sha256 TEXT NOT NULL,
            relative_path TEXT NOT NULL, PRIMARY KEY(document_id, sha256));
          CREATE TABLE IF NOT EXISTS aliases (
            alias TEXT NOT NULL, document_id TEXT NOT NULL, sha256 TEXT NOT NULL,
            PRIMARY KEY(alias, document_id, sha256));
          CREATE TABLE IF NOT EXISTS legacy_ids (
            document_id TEXT PRIMARY KEY, basic_id TEXT NOT NULL);
        ''')
    else:
        db = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=30)
    db.row_factory = sqlite3.Row
    return db


def register(root, path):
    """Register a source in place. Identical files at different paths stay distinct."""
    root = Path(root).resolve()
    path = safe_path(root, path)
    relative = path.relative_to(root).as_posix()
    digest = digest_file(path)
    with closing(_connect(root, create=True)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        rows = db.execute('SELECT DISTINCT document_id FROM aliases WHERE alias=?', (key(relative),)).fetchall()
        if len(rows) > 1:
            raise ValueError('资料路径对应多个编号，请先核对登记')
        document_id = rows[0][0] if rows else 'src_' + uuid.uuid4().hex
        db.execute('INSERT OR IGNORE INTO versions VALUES (?,?,?)', (document_id, digest, relative))
        for alias in (relative, str(path)):
            db.execute('INSERT OR IGNORE INTO aliases VALUES (?,?,?)', (key(alias), document_id, digest))
    return {'source_document_id': document_id, 'source_sha256': digest, 'relative_path': relative}


def version_history(root):
    """Exact catalog entries, not guessed uploads based on basename or mtime."""
    history = {}
    with closing(_connect(root)) as db:
        for row in db.execute('SELECT document_id,sha256,relative_path FROM versions ORDER BY rowid DESC'):
            history.setdefault(row['document_id'], []).append(
                dict(path=row['relative_path'], sha256=row['sha256']))
    return history


def relocate(root, reference, destination):
    """Record an already moved file, verifying bytes before changing the catalog."""
    destination = safe_path(root, destination)
    verify_file_sha256(destination, reference['source_sha256'])
    relative = destination.relative_to(Path(root).resolve()).as_posix()
    identity = (reference['source_document_id'], reference['source_sha256'])
    with closing(_connect(root, create=True)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        if not db.execute('SELECT 1 FROM versions WHERE document_id=? AND sha256=?', identity).fetchone():
            raise ValueError('迁移前必须先登记原件')
        occupied = db.execute('SELECT document_id FROM aliases WHERE alias=?', (key(relative),)).fetchall()
        if any(r[0] != identity[0] for r in occupied):
            raise ValueError('迁移目标已被其他资料占用')
        db.execute('UPDATE versions SET relative_path=? WHERE document_id=? AND sha256=?', (relative, *identity))
        for alias in (relative, str(destination)):
            db.execute('INSERT OR IGNORE INTO aliases VALUES (?,?,?)', (key(alias), *identity))


def resolve(root, value=None, *, document_id=None, sha256=None, must_exist=True):
    """Resolve identity+version, or an exact legacy alias. Never guess by basename."""
    root = Path(root).resolve()
    if isinstance(value, dict):
        document_id = value.get('source_document_id') or document_id
        sha256 = value.get('source_sha256') or sha256
        value = value.get('relative_path') or value.get('source_path') or value.get('path')
    if value and re.search(r'(?:^|/)(?:sealed_holdout|r0[123])(?:/|$)|/\.private/evaluation/', '/' + key(value)):
        raise ValueError('资料路径不在开放项目范围')
    if not document_id and isinstance(value, str) and value.startswith('src_'):
        document_id, _, version = value.partition('@')
        sha256 = sha256 or version or None
        value = None
    candidates = []
    registered_alias = False
    if catalog_path(root).is_file():
        with closing(_connect(root)) as db:
            if document_id:
                candidates = db.execute('SELECT * FROM versions WHERE document_id=?', (document_id,)).fetchall()
            elif value:
                aliases = {key(value)}
                try:
                    aliases.add(key(safe_path(root, value).relative_to(root)))
                except ValueError:
                    pass
                for alias in aliases:
                    registered_alias |= db.execute('SELECT 1 FROM aliases WHERE alias=?', (alias,)).fetchone() is not None
                    if sha256:
                        candidates.extend(db.execute('''SELECT DISTINCT v.* FROM versions v JOIN aliases a
                            ON v.document_id=a.document_id AND v.sha256=a.sha256
                            WHERE a.alias=? AND a.sha256=?''', (alias, sha256)).fetchall())
                    else:
                        candidates.extend(db.execute('SELECT DISTINCT v.* FROM versions v JOIN aliases a ON v.document_id=a.document_id WHERE a.alias=?', (alias,)).fetchall())
    candidates = {(r['document_id'], r['sha256']): dict(r) for r in candidates
                  if not sha256 or r['sha256'] == sha256}
    if len(candidates) > 1 and not document_id and not sha256:
        if len({identity[0] for identity in candidates}) > 1:
            raise ValueError('资料别名对应多个原件，必须指定资料编号及内容指纹')
        # A plain path is a request for current bytes. Evidence IDs always need
        # their version; never select a historical version by recency.
        current = {}
        for identity, record in candidates.items():
            physical = safe_path(root, record['relative_path'])
            if physical.is_file() and digest_file(physical) == record['sha256']:
                current[identity] = record
        candidates = current
    if len(candidates) > 1:
        raise ValueError('资料有多个版本，必须指定内容指纹')
    if candidates:
        record = next(iter(candidates.values()))
        path = safe_path(root, record['relative_path'])
        if must_exist:
            verify_file_sha256(path, sha256 or record['sha256'])
        return path
    if document_id:
        raise ValueError('未登记的资料编号或版本')
    if registered_alias and sha256:
        raise ValueError('资料别名未登记所请求的内容版本')
    if not value:
        raise ValueError('缺少资料定位信息')
    path = safe_path(root, value)
    if must_exist:
        if not path.is_file():
            raise FileNotFoundError('未找到原件：' + str(value))
        if sha256:
            verify_file_sha256(path, sha256)
    return path


def basic_files(raw_dir):
    """Preserve the explicit basic-processing set across a physical move."""
    import json
    raw_dir = Path(raw_dir).resolve()
    root = raw_dir.parent.parent
    policy = root / 'config/source-processing.json'
    if not policy.is_file():
        return sorted(p for p in raw_dir.iterdir() if p.is_file() and p.suffix.lower() == '.pdf')
    spec = json.loads(policy.read_text(encoding='utf-8'))
    files = [resolve(root, ref) for ref in spec['basic_sources']]
    if len({p.name.casefold() for p in files}) != len(files):
        raise ValueError('基读处理清单含同名资料；当前缓存不能区分，请先核对清单，禁止合并处理')
    return files


def basic_id(root, reference, initial_id):
    """Preserve old basic-parser IDs when the same original changes location."""
    with closing(_connect(root, create=True)) as db, db:
        db.execute('INSERT OR IGNORE INTO legacy_ids VALUES (?,?)',
                   (reference['source_document_id'], initial_id))
        return db.execute('SELECT basic_id FROM legacy_ids WHERE document_id=?',
                          (reference['source_document_id'],)).fetchone()[0]


def add_alias(root, reference, alias):
    """Explicit legacy import only; the caller must establish source provenance."""
    with closing(_connect(root, create=True)) as db, db:
        db.execute('INSERT OR IGNORE INTO aliases VALUES (?,?,?)',
                   (key(alias), reference['source_document_id'], reference['source_sha256']))


def automatic_basic_enabled(root):
    from ..core.storage import read_json
    return read_json(Path(root) / 'config/source-processing.json', {}).get('automatic_basic_enabled', True)
