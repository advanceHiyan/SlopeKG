"""Explicitly open development checkpoints; never imported into model prompts."""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from pathlib import Path

from ..core.storage import read_json, write_json

FIELDS = {'object', 'field', 'value', 'unit', 'unit_basis', 'scope', 'role', 'condition', 'time', 'qualifier', 'status'}


def dataset_hash(dataset):
    return hashlib.sha256(json.dumps(dataset, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()


def list_datasets(paths):
    rows = []
    for file in (paths.output_dir / 'debug-datasets').glob('ds_*.json'):
        if re.fullmatch(r'ds_[a-f0-9]{24}\.json', file.name):
            rows.append(read_json(file))
    return {'datasets': [{**d, 'dataset_hash': dataset_hash(d)} for d in rows],
        'note': '数据集与答案仅用于检查和复核，不参与识别提示词、对象发现或训练。'}


def get_dataset(paths, identifier):
    if not isinstance(identifier, str):
        raise ValueError('无效数据集ID')
    if re.fullmatch(r'ds_[a-f0-9]{24}', identifier):
        dataset = read_json(paths.output_dir / 'debug-datasets' / (identifier + '.json'))
    else:
        dataset = None
    if not dataset:
        raise ValueError('数据集不存在或不在开放开发范围')
    return dataset


def save_dataset(paths, body):
    from .recognition_debug import STAGES, _document, _source_page_count, debug_source
    if body.get('open_development') is not True:
        raise ValueError('只能登记已开放开发资料，不能导入隐藏或曾作为隐藏集的原件')
    name, points, source = body.get('name'), body.get('points'), body.get('source')
    if not isinstance(name, str) or not name.strip() or len(name) > 160 or not isinstance(source, dict):
        raise ValueError('请填写数据集名称并从当前记录选择资料')
    if not isinstance(points, list) or not 1 <= len(points) <= 1000:
        raise ValueError('请提供1～1000个测试点')
    common = {k: source.get(k) for k in ['route', 'run_id', 'document']}
    if common['route'] not in STAGES:
        raise ValueError('请选择现行识别路线的已保存记录')
    _, _, doc = _document(paths, **common)
    debug_source(paths, **common)
    validated, seen = [], set()
    count = _source_page_count(doc)
    for index, point in enumerate(points):
        if not isinstance(point, dict):
            raise ValueError('测试点必须是对象')
        point_id = point.get('id') or 'p_' + str(index + 1).zfill(4)
        if not isinstance(point_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', point_id) or point_id in seen:
            raise ValueError('测试点ID必须唯一，且只含字母、数字、下划线或短横线')
        seen.add(point_id)
        label = point.get('label', point_id)
        pages = point.get('pages', [])
        if (not isinstance(label, str) or len(label) > 300 or not isinstance(pages, list)
                or any(type(n) is not int or not 1 <= n <= count for n in pages)):
            raise ValueError('测试点名称或物理页码无效')
        checks = point.get('checks', [])
        if not isinstance(checks, list) or len(checks) > 32:
            raise ValueError('每点最多32条匹配条件')
        for check in checks:
            if (not isinstance(check, dict) or check.get('field') not in FIELDS
                    or check.get('op') not in {'equals', 'contains'} or not isinstance(check.get('value'), str)
                    or len(check['value']) > 4000 or check['value'] == ''):
                raise ValueError('条件仅支持事实字段的equals/contains及非空文本；不执行代码或正则')
        expected = point.get('expected', {})
        if not isinstance(expected, dict) or len(json.dumps(expected, ensure_ascii=False)) > 12000:
            raise ValueError('预期结果须为12000字以内的JSON对象')
        if type(point.get('require_evidence', True)) is not bool:
            raise ValueError('require_evidence必须是布尔值')
        description = point.get('description', '')
        if not isinstance(description, str) or len(description) > 8000:
            raise ValueError('测试点描述最多8000字')
        validated.append({'id': point_id, 'label': label, 'pages': sorted(set(pages)),
            'expected': expected, 'checks': checks, 'require_evidence': point.get('require_evidence', True),
            'description': description})
    dataset = {'id': 'ds_' + uuid.uuid4().hex[:24], 'name': name.strip(), 'built_in': False,
        'kind': 'open_development', 'source': {**common, 'source_sha256': doc['source_sha256'],
            'original_sha256': doc['source_sha256'], 'source_name': Path(doc['path']).name,
            'page_map': {}, 'input_pages': count}, 'points': validated,
        'note': '用户定义的开放开发检查点；自动匹配与本地人工判定分开记录。修改定义请另存新数据集版本。'}
    write_json(paths.output_dir / 'debug-datasets' / (dataset['id'] + '.json'), dataset)
    return {**dataset, 'dataset_hash': dataset_hash(dataset)}


def execution_pages(dataset, doc, point):
    source = dataset['source']
    if doc['source_sha256'] == source.get('original_sha256'):
        return point.get('pages', [])
    if doc['source_sha256'] != source['source_sha256']:
        raise ValueError('识别资料哈希与数据集不一致，不能混测不同原件')
    inverse = {v: int(k) for k, v in source.get('page_map', {}).items()}
    if inverse:
        if any(n not in inverse for n in point.get('pages', [])):
            raise ValueError('检查点页面不在本次输入PDF中')
        return sorted({inverse[n] for n in point.get('pages', [])})
    return point.get('pages', [])
