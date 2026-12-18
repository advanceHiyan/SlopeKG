"""Local model registry and task bindings. Never return credentials to the browser."""
from dataclasses import asdict
import json
from pathlib import Path
import re
import threading

from .model_client import ModelProfile

TASKS = {
    'agent': ('智能识别', 'deepseek-knowledge-max', 'tools'),
    'agent_ocr': ('智能识别 · 页面识字', 'roadsdata-paddleocr', 'ocr'),
    'document': ('整读', 'deepseek-knowledge', 'vision'),
    'professional': ('规则库 · 专业分析', 'deepseek-knowledge-max', 'vision_tools'),
    'rules': ('规则库 · 条文提取', 'deepseek', 'llm'),
}
LOCK = threading.RLock()


def model_path(root, name):
    if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', name):
        raise ValueError('模型编号只能包含字母、数字、下划线和短横线')
    directory = (Path(root)/'config/models').resolve()
    target = (directory/(name+'.json')).resolve()
    if not target.is_relative_to(directory):
        raise ValueError('模型路径越界')
    return target


def bindings(root):
    path = Path(root)/'config/model-settings.json'
    saved = json.loads(path.read_text(encoding='utf-8-sig')) if path.exists() else {}
    return {k: saved.get(k, row[1]) for k,row in TASKS.items()}


def compatible(profile, task):
    required = TASKS[task][2]
    if required == 'vision_tools':
        return profile.kind == 'llm' and 'image' in profile.input_modalities and profile.supports_tools
    return (profile.kind == 'ocr' if required == 'ocr' else
            profile.kind == 'llm' and (required != 'vision' or 'image' in profile.input_modalities)
            and (required != 'tools' or profile.supports_tools))


def resolve(root, task, selected=None):
    if task not in TASKS:
        raise ValueError('未知任务类型')
    profile = ModelProfile.load(model_path(root, selected or bindings(root)[task]))
    if not compatible(profile, task):
        raise ValueError(TASKS[task][0]+'不能使用这个模型；请检查语言 / 图像 / OCR / 工具能力')
    return profile


def catalog(root):
    models = []
    with LOCK:
        for path in sorted((Path(root)/'config/models').glob('*.json')):
            data = json.loads(path.read_text(encoding='utf-8-sig'))
            issue = ''
            try:
                profile = ModelProfile(**{**data, 'enabled': True})
                safe = profile.identity()
                eligible = [k for k in TASKS if compatible(profile, k)]
            except (TypeError, ValueError) as exc:
                safe = {k: data.get(k) for k in ('name','model','base_url','token_parameter','max_output_tokens')}
                eligible = []; issue = str(exc)
            key = (Path(root)/data.get('api_key_file','')).resolve()
            models.append({**safe, **{k:data.get(k,v) for k,v in {
                'kind':'llm','input_modalities':['text','image'],'supports_tools':safe.get('supports_tools',False),
                'context_window':1000000,'output_budget':'fixed','allow_private_http':False}.items()},
                'id':path.stem, 'enabled':data.get('enabled',True),
                'credential_configured':bool(data.get('api_key_env') or
                    (key.is_relative_to((Path(root)/'.secrets').resolve()) and key.is_file())),
                'tasks':eligible,'error':issue})
        assigned = bindings(root)
        return {'models':models,'bindings':assigned,'tasks':[
            {'id':k,'name':row[0],'requires':row[2],'model':assigned[k]} for k,row in TASKS.items()]}


def atomic(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix+'.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    tmp.replace(path)


def save(root, body):
    if not isinstance(body, dict): raise ValueError('无效设置')
    with LOCK:
        if body.get('operation') == 'bindings':
            new = body.get('bindings')
            if not isinstance(new, dict) or set(new) != set(TASKS):
                raise ValueError('请提交完整任务模型设置')
            for task, selected in new.items(): resolve(root, task, selected)
            atomic(Path(root)/'config/model-settings.json', new)
        elif body.get('operation') == 'model':
            name = body.get('id'); path = model_path(root, name)
            old = json.loads(path.read_text(encoding='utf-8-sig')) if path.exists() else {}
            data = body.get('model', {})
            allowed = {'name','base_url','model','enabled','kind','input_modalities','supports_tools',
                       'context_window','output_budget','allow_private_http','token_parameter','max_output_tokens',
                       'request_options','timeout_seconds','image_options','image_url_options'}
            if not isinstance(data,dict) or set(data)-allowed: raise ValueError('无效模型字段')
            merged = {**old, **data}
            key = body.get('api_key', '')
            if not isinstance(key, str) or (key and any(c.isspace() for c in key)): raise ValueError('密钥格式无效')
            if old and old['base_url'].rstrip('/') != merged.get('base_url','').rstrip('/') and not key:
                raise ValueError('更换发送地址时请重新填写该地址的 API Key')
            merged['credential_endpoint'] = merged.get('base_url','')
            if key:
                merged.update(api_key_file=f'.secrets/model-{name}.txt',api_key_env='',api_key_field='')
            if type(merged.get('enabled',True)) is not bool: raise ValueError('启用状态必须为布尔值')
            profile = ModelProfile(**{**merged,'enabled':True})
            for task, selected in bindings(root).items():
                if selected == name and (not merged.get('enabled',True) or not compatible(profile,task)):
                    raise ValueError('模型仍用于「'+TASKS[task][0]+'」，请先切换该任务的模型')
            if key:
                secret = (Path(root)/merged['api_key_file']).resolve()
                if not secret.is_relative_to((Path(root)/'.secrets').resolve()): raise ValueError('密钥路径越界')
                secret.parent.mkdir(parents=True,exist_ok=True)
                secret.write_text(key,encoding='utf-8')
            atomic(path, asdict(profile) | {'enabled':merged.get('enabled',True)})
        else:
            raise ValueError('未知设置操作')
    return catalog(root)


def route(handler, parsed, paths):
    if parsed.path != '/api/settings/models': return False
    try:
        if handler.command == 'GET': result = catalog(paths.root)
        elif handler.command == 'POST': result = save(paths.root,handler.read_json_body())
        else: raise ValueError('不支持的操作')
        handler.write_json(result)
    except (ValueError, TypeError, OSError) as exc:
        handler.write_json({'error':str(exc)}, status=400)
    return True
