"""智能识别和整读共用的本地模型目录、原件选择与外发确认。"""
from pathlib import Path
import json
import re

from ..core.storage import discover_pdf_files


def profile_path(paths, name):
    if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', name):
        raise ValueError('请选择已配置的模型')
    path = (paths.root / 'config/models' / (name + '.json')).resolve()
    if not path.is_relative_to((paths.root / 'config/models').resolve()) or not path.is_file():
        raise ValueError('模型配置不存在')
    if json.loads(path.read_text(encoding='utf-8-sig')).get('enabled', True) is False:
        raise ValueError('模型配置暂未启用')
    return path


def profile_catalog(paths):
    from ..models.settings import catalog
    data = catalog(paths.root)
    return {'profiles': [{**p, 'endpoint': p['base_url']} for p in data['models']
                         if p['enabled'] and not p['error']], 'defaults': data['bindings']}



def recognition_documents(paths):
    import fitz
    from ..library.source_catalog import register, version_history
    rows = []
    counts = {}
    for p in discover_pdf_files(paths.raw_dir, recursive=True):
        if not p.resolve().is_relative_to(paths.raw_dir.resolve()):
            continue
        ref = register(paths.root, p)
        sha = ref['source_sha256']
        if sha not in counts:
            try:
                with fitz.open(p) as pdf:
                    counts[sha] = len(pdf) if pdf.is_pdf else None
            except (OSError, RuntimeError, ValueError):
                counts[sha] = None
        rows.append({**ref, 'path': ref['relative_path'], 'pages': counts[sha],
                     'source_ref': ref['source_document_id'] + '@' + ref['source_sha256'],
                     'name': p.name, 'size_bytes': p.stat().st_size})
    if rows:
        history = version_history(paths.root)
        for row in rows:
            row['versions'] = history.get(row['source_document_id'], [])
    return {'documents': rows}


def model_job_options(paths, body):
    names=body.get('input_pdfs')
    if not isinstance(names,list) or not 1 <= len(names) <= 100 or any(not isinstance(v,str) for v in names):
        raise ValueError('请选择1～100份目录中的PDF')
    files=[]
    source_references=[]
    for name in names:
        from ..library.source_catalog import resolve
        if name.startswith('src_'):
            try:
                source = resolve(paths.root, name)
            except (OSError, ValueError) as exc:
                raise ValueError('所选资料版本已变化或不可用，请刷新资料列表后重新选择') from exc
        elif name.replace('\\', '/').startswith('data/'):
            source = resolve(paths.root, name, must_exist=False)
        else:
            source = resolve(paths.root, paths.raw_dir / name, must_exist=False)
        if (not source.is_relative_to(paths.raw_dir.resolve()) or source.suffix.lower()!='.pdf'
                or not source.is_file()):
            raise ValueError('只能处理原始资料目录中存在的PDF')
        files.append(str(source))
        if name.startswith('src_'):
            source_references.append(name)
        else:
            from ..library.source_catalog import register
            ref = register(paths.root, source)
            source_references.append(ref['source_document_id'] + '@' + ref['source_sha256'])
    if len(set(files)) != len(files):
        raise ValueError('不能重复选择同一份PDF')
    for name in ('prepare_only','allow_external'):
        if name in body and type(body[name]) is not bool:
            raise ValueError(name+'必须为布尔值')
    prepared=body.get('prepare_only',True)
    if not prepared and body.get('allow_external') is not True:
        raise ValueError('请确认允许将所选PDF发送到所选模型接口')
    if (body.get('parse_mode','basic')!='basic' or body.get('reuse_parsed')
            or any(key in body for key in ('use_llm','llm_model'))):
        raise ValueError('模型识别不能混用基读缓存或旧文字模型选项')
    profile=profile_path(paths,body.get('model_profile','deepseek'))
    reviewer=profile_path(paths,body['review_profile']) if body.get('review_profile') else None
    return {'input_pdfs':files,'source_references':source_references,'model_profile':str(profile),
            'review_profile':str(reviewer) if reviewer else None,'prepare_only':prepared}
