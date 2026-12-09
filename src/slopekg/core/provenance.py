"""Identity of the implementation loaded by this process, not current HEAD."""
from datetime import datetime
import hashlib
import os
import platform
from pathlib import Path

# 无论本模块搬到哪一层，整个后端包都是同一个版本核验范围。
SOURCE_ROOT = Path(__file__).resolve().parents[1]

def source_revision(directory: Path) -> str:
    """递归覆盖子包；相同文件名位于不同目录时，也要区分其源码身份。"""
    digest = hashlib.sha256()
    for path in sorted(directory.rglob('*.py')):
        digest.update(path.relative_to(directory).as_posix().encode('utf8'))
        digest.update(path.read_bytes().replace(b'\r\n', b'\n'))
    return digest.hexdigest()

# Capture once: editing disk files cannot make an old server claim to have
# loaded new code. Restart the process to load a different implementation.
_LOADED = dict(code_revision=source_revision(SOURCE_ROOT),
               process_started_at=datetime.now().isoformat(timespec='seconds'),
               pid=os.getpid(), python=platform.python_version())

def runtime_identity() -> dict:
    return dict(_LOADED)

def version_status(producer: dict | None) -> str:
    revision = (producer or {}).get('code_revision')
    if not revision:
        return 'unversioned'
    return 'current' if revision == _LOADED['code_revision'] else 'different_implementation'
