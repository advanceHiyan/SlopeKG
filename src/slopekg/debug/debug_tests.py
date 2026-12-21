"""Check selected open checkpoints against saved evidence only.

No recognizer, OCR or provider runs here. The answers remain in the evaluator.
"""
from __future__ import annotations

import threading

from .debug_datasets import get_dataset, dataset_hash, execution_pages
from .debug_history import (
    create_record,
    update_record,
    get_record,
    record_dir,
    now,
    capture_snapshot,
    seal_record,
)
from ..core.storage import read_jsonl, write_json


def _evidence(fact):
    rows = fact.get('evidence') or []
    if isinstance(rows, dict):
        rows = [rows]
    for row in rows:
        if isinstance(row, dict):
            yield row.get('physical_page', row.get('page')), row.get('quote')


def evaluate_points(paths, dataset, points, run, folder):
    doc = run['documents'][0]
    facts = (read_jsonl(folder / 'extracted/property_assertions.jsonl') if run.get('debug_route') == 'basic'
             else [*doc.get('facts', []), *doc.get('relations', [])])
    by_id = {f.get('id'): f for f in facts}
    result = []
    for point in points:
        pages = execution_pages(dataset, doc, point)
        def in_scope(fact):
            evidence_pages = {page for page, _ in _evidence(fact)}
            if fact.get('page') is not None:
                evidence_pages.add(fact['page'])
            return not pages or bool(set(pages) & evidence_pages)
        def matches(fact, check):
            actual = str(fact.get(check['field'], ''))
            return actual == check['value'] if check['op'] == 'equals' else check['value'] in actual
        candidates = [f for f in facts if in_scope(f)]
        checks = point.get('checks', [])
        matched = [f for f in candidates if checks and all(matches(f, c) for c in checks)
            and (not point.get('require_evidence', True)
                 or any(quote and type(page) is int for page, quote in _evidence(f)))]
        status = ('matched' if matched else 'unmatched') if checks else 'needs_review'
        if not facts and (doc.get('status') in {'failed', 'prepared'} or run.get('processing_status') in {'failed', 'prepared'}):
            status = 'execution_unavailable'
        historical = point.get('historical_review')
        binding = bool(historical and point.get('historical_run_sha256') == run.get('debug_source_run_file_sha256')
                       and all(fid in by_id for fid in historical.get('fact_ids', [])))
        hint = point.get('expected', {}).get('value')
        hinted = [f for f in candidates if isinstance(hint, (str, int, float)) and str(hint) in str(f.get('value', ''))]
        ids = list(dict.fromkeys([*(f['id'] for f in matched),
            *(historical.get('fact_ids', []) if binding else []), *(f['id'] for f in hinted)]))
        result.append({'point_id': point['id'], 'label': point.get('label', point['id']),
            'original_pages': point.get('pages', []), 'input_pages': pages,
            'expected': point.get('expected', {}), 'checks': checks, 'rule_status': status,
            'matched_fact_ids': [f['id'] for f in matched], 'candidate_fact_ids': ids,
            'pipeline_admitted_fact_ids': [fid for fid in ids if by_id[fid].get('status') in {'source_aligned', 'verified_model'}],
            'historical_review_bound': binding,
            'historical_review': historical if binding else None,
            'historical_review_available': bool(historical),
            'expert_validated': False,
            'note': ('规则匹配只检查显式条件及有无引文，不代表语义、工程适用性或完整性正确。' if checks else
                     '无显式自动判定规则；保留原预期和候选，等待人工复核。')
                    + (' 历史结论仅对本份原预测有效。' if binding else
                       ' 预测版本不同，未套用旧复核结论。' if historical else '')})
    return {'schema_version': 1, 'rows': result, 'summary': {
        'selected': len(result), 'rule_matched': sum(r['rule_status'] == 'matched' for r in result),
        'rule_unmatched': sum(r['rule_status'] == 'unmatched' for r in result),
        'needs_review': sum(r['rule_status'] == 'needs_review' for r in result),
        'execution_unavailable': sum(r['rule_status'] == 'execution_unavailable' for r in result),
        'historical_complete': sum(r['historical_review_bound'] and bool(r['historical_review'].get('complete')) for r in result),
        'historical_incomplete': sum(r['historical_review_bound'] and not r['historical_review'].get('complete') for r in result)},
        'metric_note': '这是所选开放检查点的调试记录；自动规则、历史复核和本地人工判定分开，不是整文档准确率或独立验收成绩。'}


def start_test(paths, body, *, background=True):
    from .recognition_debug import STAGES, _document, debug_source

    if (body.get('mode', 'saved') != 'saved' or body.get('scope', 'whole_input') != 'whole_input'
            or any(key in body for key in ('model_profile', 'allow_external', 'settings'))):
        raise ValueError('数据集只检查已保存的识别结果。如需重新识别，请从识别任务新建。')
    dataset = get_dataset(paths, body.get('dataset_id'))
    if dataset['source']['route'] not in STAGES:
        raise ValueError('该数据集来自已退役路线，只能查阅历史记录')
    selected = body.get('point_ids')
    if (not isinstance(selected, list) or not selected or any(not isinstance(key, str) for key in selected)
            or len(selected) != len(set(selected))):
        raise ValueError('请选择至少一个不重复的测试点')
    known = {p['id']: p for p in dataset['points']}
    if set(selected) - known.keys():
        raise ValueError('所选测试点不属于该数据集版本')
    points = [known[key] for key in selected]
    source = body.get('source', dataset['source'])
    if not isinstance(source, dict):
        raise ValueError('请选择已保存识别记录')
    source = {k: source.get(k) for k in ['route', 'run_id', 'document']}
    route = source['route']
    if route not in STAGES:
        raise ValueError('请选择现行识别路线的已保存记录')
    _, _, doc = _document(paths, **source)
    debug_source(paths, **source)
    for point in points:
        execution_pages(dataset, doc, point)
    definition = {'dataset': dataset, 'dataset_hash': dataset_hash(dataset), 'points': points,
        'source': source, 'mode': 'saved', 'answer_is_model_input': False}
    meta = create_record(paths, label=body.get('label') or dataset['name'], route=route,
                         mode='saved', definition=definition)
    record_id = meta['id']

    def worker():
        try:
            update_record(paths, record_id, status='running', message='正在冻结资料与识别记录', progress=2)
            archive = record_dir(paths, record_id)
            frozen, destination = capture_snapshot(paths, record_id, **source)
            frozen['debug_route'] = route
            write_json(destination / 'run.json', frozen)
            update_record(paths, record_id, progress=95, message='识别已冻结，正在检查所选测试点')
            results = evaluate_points(paths, dataset, points, frozen, destination)
            write_json(archive / 'results.json', results)
            seal_record(paths, record_id, run=frozen, extra={'test_summary': results['summary']})
            update_record(paths, record_id, status='completed', progress=100, finished_at=now(),
                message='所选测试点检查完成；识别本身的未完成项另列',
                evaluation_status='completed')
        except Exception as exc:
            safe = str(exc) if isinstance(exc, (ValueError, OSError)) else type(exc).__name__
            update_record(paths, record_id, status='failed', error=safe, finished_at=now(),
                          message='测试未完成，失败记录及已有文件已保存')
    if background:
        try:
            threading.Thread(target=worker, daemon=True, name='debug-test-' + record_id).start()
        except RuntimeError as exc:
            update_record(paths, record_id, status='failed', error=type(exc).__name__, finished_at=now())
    else:
        worker()
    return get_record(paths, record_id)
