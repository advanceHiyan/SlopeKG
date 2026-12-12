"""Append-only human ownership reviews of retained Agent candidates.

The original run and model output never change. A reviewed projection is a new
input to library intake, not a successful model completion or risk decision.
"""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import threading

from .gateway import utc_now
from ..core.storage import read_json

_LOCK = threading.RLock()


def _hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def _base(root):
    return {name: _hash(root / name) for name in (
        'run.json', 'workspace/manifest.json', 'workspace/outputs/facts.jsonl',
        'workspace/outputs/objects.json', 'workspace/outputs/coverage.json',
        'workspace/outputs/report.md', 'workspace/outputs/figures.json')}


def _events(root):
    rows = []
    for path in sorted((root / 'control/candidate-reviews').glob('*.json')):
        row = read_json(path)
        if (not isinstance(row, dict) or row.get('schema_version') != 1
                or row.get('revision') != len(rows) + 1):
            raise ValueError('候选核对版本不连续或损坏，请检查原记录')
        rows.append(row)
    return rows


def _facts(run, root):
    source = root / 'workspace/outputs/facts.jsonl'
    if source.is_file():
        rows = []
        for number, line in enumerate(source.read_bytes().splitlines(), 1):
            try:
                value = json.loads(line.decode('utf-8-sig'))
            except (ValueError, UnicodeError):
                continue  # validate_outputs retains the malformed-line diagnostic.
            if isinstance(value, dict):
                rows.append({**value, 'source_line': number})
        return rows
    return [copy.deepcopy(f) for d in run.get('documents', []) for f in d.get('facts', [])] + copy.deepcopy(run.get('unassigned_facts', []))


def _spans(fact):
    value = fact.get('evidence', [])
    return value if isinstance(value, list) else [value]


def _apply(facts, event):
    by_id = {}
    for fact in facts:
        if isinstance(fact.get('id'), str):
            by_id.setdefault(fact['id'], []).append(fact)
    changed = {}
    for change in event['changes']:
        matches = by_id.get(change['fact_id'], [])
        if len(matches) != 1:
            raise ValueError('候选不存在或编号重复，不能按此编号更正：' + change['fact_id'])
        fact = matches[0]
        stamp = {k: event[k] for k in ('revision', 'reviewer', 'reason', 'created_at')}
        if change['action'] == 'defer':
            changed[fact['id']] = [{**fact, 'review_disposition': 'deferred', 'ownership_review': stamp}]
        else:
            spans = _spans(fact)
            replacements = []
            for index, part in enumerate(change['parts']):
                selected = [copy.deepcopy(spans[i]) for i in part['evidence_indices']]
                docs = {s.get('document_id', fact['document_id']) for s in selected}
                if len(docs) != 1:
                    raise ValueError('每个拆分记录只能使用一份原件；各份原件引句须分别保留')
                doc = next(iter(docs))
                for span in selected:
                    span['document_id'] = doc
                replacement = {**fact, 'document_id': doc, 'object': part['object'],
                    'parent_object': part.get('parent_object', ''), 'evidence': selected,
                    'review_disposition': 'included', 'ownership_review': stamp}
                if len(change['parts']) > 1:
                    replacement.update(id=f"{fact['id']}~r{event['revision']}-{index + 1}",
                        derived_from_fact_id=fact['id'], source_relation='split_by_source',
                        field=part['field'], value=part['value'])
                replacements.append(replacement)
            changed[fact['id']] = replacements
    return [r for f in facts for r in (changed.get(f['id'], [f]) if isinstance(f.get('id'), str) else [f])]


def _completion(root, run):
    receipt_path = root / 'control/sdk-completion.json'
    if receipt_path.is_file():
        receipt = read_json(receipt_path, {})
        return bool(receipt.get('schema_version') == 1 and receipt.get('session_id') == run['run_id']
                    and receipt.get('status') == 'completed')
    # Older runs have no host receipt. Replay terminal notifications only; an
    # idle notification or the old run's "completed" label alone proves nothing.
    path = root / 'control/events.jsonl'
    if not path.is_file():
        return False
    turns, last_status = [], None
    with path.open(encoding='utf-8-sig') as stream:
        for line in stream:
            try:
                row = json.loads(line)
            except ValueError:
                return False
            params = row.get('params', {})
            if params.get('sessionId') != run['run_id']:
                continue
            if row.get('method') == 'session.status':
                last_status = params.get('status')
            event = params.get('event', {})
            if event.get('type') == 'turn/end':
                turns.append(event.get('data', {}).get('reason', {}).get('kind'))
    return bool(turns and all(t == 'completed' for t in turns) and last_status == 'idle')


def _validate(paths, root, run, facts):
    from .pipeline import validate_outputs, sha, selection_matches
    manifest = read_json(root / 'workspace/manifest.json', {})
    calls = []
    audit = root / 'control/tool_calls.jsonl'
    errors = []
    if audit.is_file():
        for line in audit.read_text(encoding='utf-8-sig').splitlines():
            try:
                calls.append(json.loads(line))
            except ValueError:
                errors.append('原页读取记录损坏，不能确认完成覆盖检查')
    active = [{**f, 'status': f.get('model_status', f.get('status'))}
              for f in facts if f.get('review_disposition') != 'deferred']
    checked = validate_outputs(root / 'workspace', manifest, calls, facts_override=active)
    errors.extend(checked['errors'])
    for f in active:
        if any(not isinstance(span, dict) or any(not isinstance(span.get(k), str) or not span[k].strip()
                   for k in ('quote', 'locator')) for span in _spans(f)):
            errors.append('引句和定位必须为可核对的文字：' + str(f.get('id')))
    if run.get('summary', {}).get('archived_sheet_pages'):
        protocol = read_json(root / 'control/protocol.json', {})
        entries = {d['document_id']: d for d in manifest['documents']}
        if (protocol.get('manifest_sha256') != sha(root / 'workspace/manifest.json') or
                protocol.get('selection') != {d['id']: d['selection'] for d in run['documents']} or
                any(not selection_matches(d, entries.get(d['id'], {})) for d in run['documents'])):
            errors.append('原件选页或图纸归档范围已变化，请核对任务')
    local_only = (run.get('local_archive_only') and run.get('processing_status') == 'completed'
                  and run.get('summary', {}).get('archived_sheet_pages') and not active
                  and not checked['objects'] and not any(d['selected_physical_pages'] for d in manifest['documents']))
    if not local_only and not _completion(root, run):
        errors.append('原识别会话未正常结束或缺少终态凭据；人工更正不能将它改为识别完成')
    for doc in manifest.get('documents', []):
        for f in doc.get('files', []):
            path = (root / 'workspace' / f['path']).resolve()
            if not path.is_relative_to((root / 'workspace/inputs').resolve()) or not path.is_file() or sha(path) != f['sha256']:
                errors.append('原识别输入已变化：' + f['path'])
    from ..library.source_catalog import resolve
    for doc in run.get('documents', []):
        try:
            source = resolve(paths.root, doc)
            if sha(source) != doc.get('source_sha256'):
                raise ValueError('原件指纹已变化')
        except (OSError, ValueError, KeyError) as exc:
            errors.append('原件需恢复或重新核对：' + str(doc.get('name', doc.get('id'))) + ' · ' + str(exc))
    return {'valid': not errors, 'errors': list(dict.fromkeys(errors)),
            'included': len(active), 'deferred': len(facts) - len(active)}, checked


def project(paths, raw, *, validate=False):
    """Read the effective version, preserving original run status/errors."""
    from .service import run_root
    root = run_root(paths, raw)
    events = _events(root)
    run = copy.deepcopy(raw)
    legacy_hidden = (not any(d.get('facts') for d in raw.get('documents', []))
                     and raw.get('processing_status') in {'partial', 'failed', 'cancelled'}
                     and (root / 'workspace/outputs/facts.jsonl').is_file())
    if not events and not validate and not legacy_hidden:
        return run
    baseline = _base(root)
    facts = _facts(raw, root)
    for event in events:
        if event['base'] != baseline:
            raise ValueError('原识别产物发生变化，现有更正版本失效；请先核对原记录')
        facts = _apply(facts, event)
    validation, checked = _validate(paths, root, raw, facts)
    accepted = {f['id']: f for f in checked['facts'] if isinstance(f.get('id'), str)}
    for fact in facts:
        fact.update(model_status=fact.get('model_status', fact.get('status')), status='pending')
        if fact.get('review_disposition') == 'deferred':
            fact.update(validation_status='quarantined', validation_errors=['人工核对后暂不采用'])
        elif isinstance(fact.get('id'), str) and fact['id'] in accepted:
            fact.update({k: accepted[fact['id']][k] for k in ('validation_status', 'validation_errors')
                         if k in accepted[fact['id']]})
    for doc in run.get('documents', []):
        doc['facts'] = [f for f in facts if f.get('document_id') == doc['id']]
        doc['objects'] = [o for o in checked['objects'] if o.get('document_id') == doc['id']]
    known = {d['id'] for d in run.get('documents', [])}
    run['unassigned_facts'] = [f for f in facts if not isinstance(f.get('document_id'), str) or f['document_id'] not in known]
    run['candidate_review'] = {'revision': len(events), 'validation': validation,
        'history': [{k: e[k] for k in ('revision', 'reviewer', 'reason', 'created_at', 'changes')} for e in events],
        'original_status': raw.get('processing_status'), 'original_errors': raw.get('errors', [])}
    run['handoff_ready'] = validation['valid']
    from .pipeline import include_sheets
    run['coverage'] = include_sheets(checked['coverage'], run['documents'])
    run['validation_diagnostics'] = checked['diagnostics']
    run['summary'] = {**run.get('summary', {}), 'facts': len(facts), 'objects': len(checked['objects']),
        'actual_image_pages': checked.get('actual_image_pages', 0), 'deferred_facts': validation['deferred']}
    return run


def review_state(paths, run_id):
    from .service import select_run
    raw = select_run(paths, run_id, effective=False)
    run = project(paths, raw, validate=True)
    return {'run_id': run_id, **run['candidate_review'], 'handoff_ready': run['handoff_ready'],
        'objects': [o for d in run.get('documents', []) for o in d.get('objects', [])],
        'documents': [{'id': d['id'], 'name': d.get('name', d['id'])} for d in run.get('documents', [])]}


def save_review(paths, body):
    from .service import select_run, run_root
    if not isinstance(body, dict):
        raise ValueError('更正请求必须为对象')
    for key in ('run_id', 'reviewer', 'reason'):
        if not isinstance(body.get(key), str) or not body[key].strip():
            raise ValueError('请填写任务、核对人和更正依据')
    changes = body.get('changes')
    if not isinstance(changes, list) or not changes:
        raise ValueError('至少选择一条需要更正或暂不采用的候选')
    with _LOCK:
        raw = select_run(paths, body['run_id'], effective=False)
        if raw.get('processing_status') in {'preparing', 'running', 'stopping'}:
            raise ValueError('请等待识别停止后再核对候选')
        root = run_root(paths, raw)
        events = _events(root)
        if type(body.get('expected_revision')) is not int or body['expected_revision'] != len(events):
            raise ValueError('候选版本已变化，请刷新后重试')
        baseline = _base(root)
        facts = _facts(raw, root)
        for previous in events:
            if previous['base'] != baseline:
                raise ValueError('原识别产物已变化，请先恢复或核对原记录')
            facts = _apply(facts, previous)
        seen = set()
        for change in changes:
            if (not isinstance(change, dict) or not isinstance(change.get('fact_id'), str)
                    or change['fact_id'] in seen or change.get('action') not in {'assign', 'defer'}):
                raise ValueError('候选编号重复或更正操作无效')
            seen.add(change['fact_id'])
            if change['action'] == 'defer':
                continue
            parts = change.get('parts')
            if not isinstance(parts, list) or not parts:
                raise ValueError('请指定原件引句和所属对象')
            matches = [f for f in facts if f.get('id') == change['fact_id']]
            if len(matches) != 1:
                raise ValueError('候选不存在或编号重复')
            evidence = _spans(matches[0])
            indices = []
            for part in parts:
                if (not isinstance(part, dict) or not isinstance(part.get('object'), str) or not part['object']
                        or not isinstance(part.get('parent_object', ''), str)
                        or not isinstance(part.get('evidence_indices'), list) or not part['evidence_indices']
                        or any(type(i) is not int or not 0 <= i < len(evidence) for i in part['evidence_indices'])):
                    raise ValueError('请为每条原件引句指定有效对象')
                if len(parts) > 1 and any(not isinstance(part.get(k), str) or not part[k].strip() for k in ('field', 'value')):
                    raise ValueError('拆分时请分别填写各份原件支持的指标和值')
                indices.extend(part['evidence_indices'])
            if sorted(indices) != list(range(len(evidence))):
                raise ValueError('必须完整保留所有原件引句，不能丢弃或复制证据')
        event = {'schema_version': 1, 'revision': len(events) + 1, 'base': baseline,
            'run_id': body['run_id'], 'reviewer': body['reviewer'].strip(), 'reason': body['reason'].strip(),
            'created_at': utc_now(), 'changes': copy.deepcopy(changes)}
        revised = _apply(facts, event)
        validation, _ = _validate(paths, root, raw, revised)
        event['validation_at_save'] = validation
        folder = root / 'control/candidate-reviews'
        folder.mkdir(parents=True, exist_ok=True)
        from ..core.pipeline_lock import pipeline_run_guard, PipelineAlreadyRunningError
        from .gateway import dump
        # Reuse the project's process lock and atomic JSON writer. Readers never
        # observe a half-written revision; concurrent writers must refresh.
        try:
            with pipeline_run_guard(folder / '.write.lock'):
                if len(_events(root)) != body['expected_revision'] or _base(root) != baseline:
                    raise ValueError('候选版本或原始资料已变化，请刷新后重试')
                dump(folder / f"{event['revision']:06d}.json", event)
        except PipelineAlreadyRunningError:
            raise ValueError('另一位用户正在保存核对记录，请刷新后重试') from None
    return review_state(paths, body['run_id'])
