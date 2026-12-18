"""Release only reproducible per-run renders, never source PDFs or reading receipts."""
from contextlib import closing
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re
import sqlite3
from types import SimpleNamespace

from .gateway import dump
from ..core.storage import read_json
from ..library import slope_library as library


class PageImage:
    """Read-only binary artifact for the existing streaming HTTP handler."""
    suffix = '.png'

    def __init__(self, content):
        self.content = content

    def stat(self):
        return SimpleNamespace(st_size=len(self.content))

    def open(self, mode):
        if mode != 'rb':
            raise ValueError('原页预览只支持读取')
        return BytesIO(self.content)


def archived_pdf(paths, doc):
    """Never create or update the archive while opening an old task."""
    path = library.database_path(paths)
    if not path.is_file():
        raise ValueError('尚无归档原件')
    try:
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True)) as db:
            digest = doc['source_sha256']
            if not db.execute('SELECT 1 FROM sources WHERE hash=? AND managed=1',(digest,)).fetchone():
                raise ValueError('未找到受管理的归档副本')
            source = library.source_file(paths, digest, db=db)
            if source.resolve() != source.absolute() or source.stat().st_nlink != 1:
                raise ValueError('归档副本不是独立文件')
            return source
    except (KeyError, sqlite3.Error, OSError) as exc:
        raise ValueError('未找到可核实的归档原件') from exc


def page_bytes(page, edge):
    import fitz
    scale = edge/max(page.rect.width,page.rect.height)
    return page.get_pixmap(matrix=fitz.Matrix(scale,scale),alpha=False).tobytes('png')


def _verify_page(pdf, doc, item, edge):
    n = item['physical_page']
    if (type(edge) is not int or not 1000 <= edge <= 4500 or type(n) is not int
            or n not in doc['selection']['selected_pages'] or not 1 <= n <= len(pdf)
            or item['kind'] != 'source_page_image' or item['path'] != f"inputs/{doc['id']}/p{n}.png"):
        raise ValueError('渲染参数、归属或页码不匹配')
    content = page_bytes(pdf[n-1], edge)
    if sha256(content).hexdigest() != item['sha256']:
        raise ValueError('重绘页图与识别时的指纹不一致，请核对原件和渲染参数')
    return content


def _check_contract(root, run, protocol):
    edge = protocol.get('settings',{}).get('page_edge')
    if (protocol.get('page_cache') != 'archived-pdf-v1' or run.get('settings',{}).get('page_edge') != edge
            or library.file_hash(root/'workspace/manifest.json') != protocol.get('manifest_sha256')):
        raise ValueError('识别页图清单或渲染设置不一致')
    return edge


def verify_released(paths, root, run, protocol, doc, items):
    """Verify one document in a single pass, keeping only the final render for preview."""
    import fitz
    receipt = read_json(root/'control/released-pages.json',{})
    edge = _check_contract(root,run,protocol)
    if (not isinstance(receipt,dict) or receipt.get('run_id') != run['run_id']
            or receipt.get('manifest_sha256') != protocol['manifest_sha256']
            or receipt.get('page_edge') != edge or not isinstance(receipt.get('pages'),list)
            or not items or not {item['path'] for item in items}.issubset(receipt['pages'])):
        raise ValueError('该识别输入未登记为可重绘页图')
    try:
        with fitz.open(archived_pdf(paths,doc)) as pdf:
            for item in items:
                content = _verify_page(pdf,doc,item,edge)
        return content
    except (RuntimeError,KeyError,TypeError,IndexError) as exc:
        raise ValueError('无法从归档原件重绘识别页图') from exc


def restored_page(paths, root, run, name):
    """Recreate only a specifically released image, in memory, without changing evidence."""
    protocol = read_json(root/'control/protocol.json',{})
    manifest = read_json(root/'workspace/manifest.json',{})
    for entry in manifest.get('documents',[]):
        for item in entry['files']:
            if item['path'] != name:
                continue
            doc = next((d for d in run['documents'] if d['id']==entry['document_id']
                        and d['source_sha256']==entry['original_source_sha256']),None)
            if doc:
                return PageImage(verify_released(paths,root,run,protocol,doc,[item]))
    raise ValueError('页图未对应本次原件')


def release(paths, run):
    """After commit, check the archived render and the actual task file before retiring each PNG."""
    import fitz
    from ..library.deletion import guard
    rid = run['run_id']
    root = paths.output_dir.resolve()/'agent-recognition/runs'/rid
    if (not re.fullmatch(r'agent-[a-zA-Z0-9-]+',rid) or root.resolve()!=root
            or Path(run['run_directory']) != root or run.get('processing_status') != 'completed'
            or run.get('cache_cleanup',{}).get('status') != 'complete'):
        return
    control = root/'control'
    protocol = read_json(control/'protocol.json',{})
    receipt = control/'released-pages.json'
    if protocol.get('page_cache') != 'archived-pdf-v1' or control.resolve()!=control or receipt.exists():
        return
    edge = _check_contract(root,run,protocol)
    manifest = read_json(root/'workspace/manifest.json',{})
    docs = {doc['id']:doc for doc in run['documents']}
    pages = {}
    for entry in manifest['documents']:
        doc = docs[entry['document_id']]
        if (doc['id'] != 'pdf_'+doc['source_sha256'][:20] or
                doc['source_sha256'] != entry['original_source_sha256']):
            raise ValueError('归档原件与任务不一致')
        with fitz.open(archived_pdf(paths,doc)) as pdf:
            for item in entry['files']:
                if item['kind'] != 'source_page_image':
                    continue
                _verify_page(pdf,doc,item,edge)
                pages[item['path']] = item['sha256']
    if not pages:
        return
    with guard(paths):
        if not root.is_dir():
            return
        if receipt.exists() or receipt.with_suffix('.json.tmp').exists():
            return
        # Persist the recovery contract before unlinking. A failed unlink leaves
        # a normal, mandatory, hash-checked file; it never bypasses validation.
        for name, digest in pages.items():
            path = root/'workspace'/name
            if path.resolve()!=path or path.stat().st_nlink!=1 or library.file_hash(path)!=digest:
                raise ValueError('页图已改变，保留原文件')
        dump(receipt,dict(run_id=rid,manifest_sha256=protocol['manifest_sha256'],page_edge=edge,pages=list(pages)))
        for name in pages:
            (root/'workspace'/name).unlink()
