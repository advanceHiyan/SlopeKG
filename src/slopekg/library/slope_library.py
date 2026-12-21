"""Durable slope dossiers and immutable recognition sources, independent of assessment.

Each source preserves the filled form, evidence and non-tabular observations.
Each binding identifies exactly one immutable observation in one recognition.

阅读顺序：ingest/_ingest_document 保存来源快照，catalog/detail 展示填表来源，
bind 核对实际边坡归属，source_file/page_image 打开归档 PDF 与原页。
身份主档见 slope_identity.py，属性修改及人工采用见 slope_attributes.py。
来源登记库 source_catalog 与这里的 PDF 归档仍是不同职责。
"""
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import json
import re
import shutil
import sqlite3
import uuid

from ..recognition.recognition_routes import RECOGNIZER_CHOICES, recognition_route
from .basic_documents import basic_documents
from .source_groups import group_counts, object_roots, slope_groups


DATABASE = 'slope-library/dossiers.sqlite3'


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def digest(value):
    return hashlib.sha256(encoded(value).encode('utf-8')).hexdigest()


def file_hash(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def folder(paths):
    return database_path(paths).parent


def database_path(paths):
    return paths.output_dir / DATABASE


@contextmanager
def database(paths):
    from .deletion import guard, check_writes
    with guard(paths):
        check_writes(paths)
        with _database(paths) as db:yield db


@contextmanager
def _database(paths):
    base = folder(paths)
    base.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(database_path(paths), timeout=30)
    db.row_factory = sqlite3.Row
    try:
        db.execute('PRAGMA foreign_keys=ON')
        # Never initialize over a v1 dossier, including when only opening a page.
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if tables and ('slope_subjects' not in tables or db.execute('PRAGMA user_version').fetchone()[0]!=2):
            raise ValueError('档案库结构与当前程序不匹配，请在独立工作区验证后切换，原库未作修改')
        db.executescript(('BEGIN;' if tables else 'BEGIN; PRAGMA user_version=2;')+'''
          CREATE TABLE IF NOT EXISTS slopes(id TEXT PRIMARY KEY NOT NULL, name TEXT NOT NULL,
            created_at TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 0,
            scope_revision INTEGER NOT NULL DEFAULT 0 CHECK(scope_revision BETWEEN 0 AND revision),
            namespace TEXT, external_id TEXT, route_code TEXT, side TEXT CHECK(side IN ('左侧','右侧')),
            start_station_m REAL, end_station_m REAL,
            start_station_raw TEXT CHECK(length(trim(start_station_raw))>0),
            end_station_raw TEXT CHECK(length(trim(end_station_raw))>0),
            station_system TEXT CHECK(length(trim(station_system))>0),
            CHECK((namespace IS NULL)=(external_id IS NULL)),
            CHECK((start_station_m IS NULL)=(end_station_m IS NULL)),
            CHECK(start_station_m>=0 AND end_station_m>=start_station_m));
          CREATE TABLE IF NOT EXISTS slope_subjects(
            id TEXT PRIMARY KEY NOT NULL CHECK(length(trim(id))>0), slope_id TEXT NOT NULL REFERENCES slopes(id),
            parent_id TEXT CHECK(parent_id<>id), kind TEXT NOT NULL CHECK(length(trim(kind))>0),
            label TEXT NOT NULL CHECK(length(trim(label))>0), anchor TEXT CHECK(length(trim(anchor))>0),
            revision INTEGER NOT NULL DEFAULT 1, scope_revision INTEGER NOT NULL DEFAULT 1,
            CHECK(scope_revision BETWEEN 1 AND revision), UNIQUE(slope_id,id),
            FOREIGN KEY(slope_id,parent_id) REFERENCES slope_subjects(slope_id,id) DEFERRABLE INITIALLY DEFERRED);
          CREATE INDEX IF NOT EXISTS subjects_parent ON slope_subjects(slope_id,parent_id);
          CREATE UNIQUE INDEX IF NOT EXISTS subjects_anchor
            ON slope_subjects(slope_id,coalesce(parent_id,''),kind,anchor) WHERE anchor IS NOT NULL;
          CREATE TABLE IF NOT EXISTS sources(hash TEXT PRIMARY KEY, name TEXT NOT NULL, size INTEGER NOT NULL,
            managed INTEGER NOT NULL CHECK(managed IN (0,1)));
          CREATE TABLE IF NOT EXISTS snapshots(id TEXT PRIMARY KEY, route TEXT NOT NULL, run_id TEXT NOT NULL,
            source_hash TEXT NOT NULL REFERENCES sources(hash), created_at TEXT NOT NULL, payload TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS bindings(id TEXT PRIMARY KEY NOT NULL, source_hash TEXT NOT NULL REFERENCES sources(hash),
            label TEXT NOT NULL, slope_id TEXT REFERENCES slopes(id), revision INTEGER NOT NULL DEFAULT 0,
            subject_id TEXT, group_id TEXT NOT NULL REFERENCES bindings(id) DEFERRABLE INITIALLY DEFERRED,
            CHECK(subject_id IS NULL OR slope_id IS NOT NULL),
            FOREIGN KEY(slope_id,subject_id) REFERENCES slope_subjects(slope_id,id));
          CREATE INDEX IF NOT EXISTS bindings_subject ON bindings(subject_id,slope_id);
          CREATE TABLE IF NOT EXISTS records(id TEXT PRIMARY KEY, snapshot_id TEXT NOT NULL REFERENCES snapshots(id),
            binding_id TEXT NOT NULL UNIQUE REFERENCES bindings(id), payload TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY, binding_id TEXT NOT NULL REFERENCES bindings(id),
            created_at TEXT NOT NULL, payload TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS intakes(id INTEGER PRIMARY KEY, route TEXT NOT NULL,
            run_id TEXT NOT NULL, intake_id TEXT NOT NULL UNIQUE, payload TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS confirmations(id TEXT PRIMARY KEY, request_hash TEXT NOT NULL,
            dependencies TEXT NOT NULL, payload TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS retired_operations(id TEXT PRIMARY KEY);
          CREATE TRIGGER IF NOT EXISTS retire_confirmation BEFORE DELETE ON confirmations BEGIN
            INSERT OR IGNORE INTO retired_operations VALUES(OLD.id);
          END;
          CREATE INDEX IF NOT EXISTS records_snapshot ON records(snapshot_id);
          CREATE INDEX IF NOT EXISTS bindings_group ON bindings(group_id);
          CREATE INDEX IF NOT EXISTS bindings_slope ON bindings(slope_id);
          CREATE INDEX IF NOT EXISTS history_binding ON history(binding_id);
          CREATE INDEX IF NOT EXISTS snapshots_run ON snapshots(route,run_id);
          CREATE INDEX IF NOT EXISTS intakes_run ON intakes(route,run_id);
          COMMIT;
        ''')
        from .slope_identity import schema
        schema(db)
        from .slope_attributes import schema as attribute_schema
        attribute_schema(db, paths)
        with db:
            yield db
    finally:
        db.close()


@contextmanager
def _savepoint(db, name):
    if not db.in_transaction:
        raise RuntimeError('请在同一笔数据库事务中保存资料和回执')
    db.execute('SAVEPOINT ' + name)
    try:
        yield
    except BaseException:
        db.execute('ROLLBACK TO ' + name)
        raise
    finally:
        db.execute('RELEASE ' + name)


def _confirmation_dependencies(db, request, result):
    """Store existing dossier keys only, never a second copy of the request."""
    from .reference_index import reference_tokens
    tokens = reference_tokens([request, result])
    rows = db.execute('''SELECT id FROM slopes UNION ALL SELECT id FROM bindings
        UNION ALL SELECT id FROM snapshots UNION ALL SELECT id FROM records
        UNION ALL SELECT record_id FROM attribute_records''')
    return sorted(tokens.intersection(r[0] for r in rows))


def confirm_once(db, operation_id, request, apply):
    """Run a confirmation and its receipt atomically under the caller's write lock."""
    from .slope_identity import IdentityConflict
    if not isinstance(operation_id, str) or not operation_id.strip() or len(operation_id) > 256:
        raise ValueError('缺少有效的本次保存编号，请刷新后再试')
    if not isinstance(request, dict):
        raise ValueError('无效保存请求')
    key, fingerprint = digest(operation_id), digest(request)
    with _savepoint(db, 'confirmation'):
        if db.execute('SELECT 1 FROM retired_operations WHERE id=?', (key,)).fetchone():
            raise IdentityConflict('这次保存关联的记录已删除，请刷新后重新查看')
        previous = db.execute('SELECT request_hash,payload FROM confirmations WHERE id=?', (key,)).fetchone()
        if previous:
            if previous['request_hash'] != fingerprint:
                raise IdentityConflict('同一保存编号对应的内容已变化，请重新打开确认页')
            return json.loads(previous['payload'])
        result = apply()
        if not isinstance(result, dict):
            raise TypeError('保存结果必须是对象')
        dependencies = _confirmation_dependencies(db, request, result)
        payload = encoded(result)
        db.execute('INSERT INTO confirmations VALUES(?,?,?,?)',
                   (key, fingerprint, encoded(dependencies), payload))
        return json.loads(payload)


def _evidence(fact):
    evidence = fact.get('evidence', [])
    if isinstance(evidence, dict):
        evidence = [evidence]
    if not isinstance(evidence, list):
        evidence = []
    if not evidence and fact.get('page'):
        evidence = [{'page': fact['page'], 'quote': fact.get('quote', ''), 'bbox': fact.get('bbox')}]
    return [e for e in evidence if isinstance(e, dict)]


def normalize_objects(doc, compiled=None):
    """Adapt the non-agent recognizers, which use different object vocabularies."""
    from .attribute_contract import contract, recognition_metadata
    compiled = compiled or contract()
    groups = {}
    for obj in doc.get('objects', []):
        label = str(obj.get('name') or obj.get('label') or obj.get('id') or '').strip()
        key = str(obj.get('id') or label)
        if obj.get('document_id', doc['id']) != doc['id']:
            raise ValueError('识别对象不属于当前资料，请核对资料编号')
        if key:
            if key in groups:
                raise ValueError('同一份资料内的对象编号重复，请核对来源对象')
            groups[key] = {'key': key, 'label': label, 'kind': obj.get('type', obj.get('kind', '')),
                           'parent': str(obj.get('parent_object') or ''), 'object': obj, 'facts': [], 'issues': []}
    for fact in doc.get('facts', []):
        key = str(fact.get('object') or fact.get('subject') or '未明确对象')
        group = groups.setdefault(key, {'key': key, 'label': str(fact.get('object') or fact.get('subject') or key),
            'kind': '', 'parent': str(fact.get('parent_subject') or fact.get('parent_object') or ''),
            'object': {}, 'facts': [], 'issues': []})
        issues = []
        issue_labels = {'repeat_identity_requires_review': '重复记录的关联关系待核对',
                        'possible_conflict': '同一指标存在不同值，需核对范围与来源',
                        'attribute_mapping_conflict': '字段分类存在分歧，需核对原文含义',
                        'self_parent': '对象不能属于自身', 'parent_cycle': '对象的上下级关系存在循环'}
        issues.extend(issue_labels.get(str(issue), str(issue)) for issue in fact.get('quality_issues', []) if issue)
        if fact.get('validation_status') == 'quarantined':
            issues.extend(fact.get('validation_errors') or ['候选结构未通过核验'])
        if fact.get('document_id', doc['id']) != doc['id']:
            issues.append('候选标记的来源文件与当前文件不同')
        evidence = _evidence(fact)
        if not evidence:
            issues.append('没有可定位的原页证据')
        for e in evidence:
            if (e.get('document_id', doc['id']) != doc['id']
                    or any(e.get(k) and e.get(k) != doc.get(k) for k in ('source_sha256','source_document_id'))):
                issues.append('原文证据指向另一份文件')
            if not str(e.get('quote', '')).strip():
                issues.append('缺少可核对的原文引句')
        if fact.get('status') in {'rejected','conflict','unclear','inferred'}:
            issues.append('识别记录已有冲突、疑点或推断标记')
        field = fact.get('field')
        attribute = recognition_metadata(fact, compiled)
        group['facts'].append({'raw': fact, 'field_label': field if isinstance(field, str) else '',
                               **attribute,
                               'evidence': evidence, 'issues': sorted(set(issues)),
                               'admission': _admission(attribute, issues)})
    return list(groups.values())


def _admission(fact, issues):
    return 'candidate' if not issues and fact['attribute_mapping_status'] == 'mapped' else 'withheld'


def _agent_objects(doc):
    """Consume the verified rows as delivered, without adapting old recognizer formats."""
    from ..DSHscan.form_audit import DELIVERY_SHAPE

    def rows(name):
        items = doc.get(name)
        if not isinstance(items, list):
            raise ValueError('智能识别缺少完整的对象表或事实表')
        required = set(DELIVERY_SHAPE[name])
        seen = set()
        for row in items:
            if (not isinstance(row, dict) or required - row.keys()
                    or row.get('validation_status') != 'valid' or row.get('validation_errors')
                    or row['document_id'] != doc['id'] or not isinstance(row['id'], str)
                    or not row['id'].strip() or row['id'] in seen):
                raise ValueError('智能识别有未通过核验的对象或事实，请回原任务检查')
            seen.add(row['id'])
            yield row

    if 'entities' in doc:
        raise ValueError('智能识别只接受已核验的 objects 对象表')
    groups = {o['id']: {'key': o['id'], 'label': o['name'], 'kind': o['type'],
                        'parent': o.get('parent_object', ''), 'object': o, 'facts': [], 'issues': []}
              for o in rows('objects')}
    for group in groups.values():
        parent = group['parent']
        if not isinstance(parent, str) or (parent and parent not in groups):
            raise ValueError('智能识别的父对象不属于本份原件')
    # Two reserved model output keys are present here as validator annotations.
    forbidden = set(DELIVERY_SHAPE['forbidden_facts']) - {'attribute_code', 'attribute_mapping_status'}
    for fact in rows('facts'):
        key = fact['object']
        if (fact.keys() & forbidden
                or not isinstance(key, str) or key not in groups
                or fact['parent_object'] != groups[key]['parent']):
            raise ValueError('智能识别事实必须使用本份原件已核验的 object 和 parent_object')
        evidence = fact['evidence'] if isinstance(fact['evidence'], list) else [fact['evidence']]
        if not evidence or any(not isinstance(e, dict) or e.get('document_id', doc['id']) != doc['id']
                               or type(e.get('physical_page')) is not int for e in evidence):
            raise ValueError('智能识别的事实缺少本份原件的物理页依据')
        status = fact.get('attribute_mapping_status')
        code = fact.get('attribute_code')
        if status not in ('mapped', 'source', 'gap') or (status == 'mapped' and code != fact['field_code']):
            raise ValueError('智能识别的属性编码未通过核验')
        issues = [] if fact['status'] == 'ok' else ['识别记录已有冲突、疑点或推断标记']
        groups[key]['facts'].append({'raw': fact, 'field_label': fact['field'],
            'attribute_mapping_status': status, 'attribute_code': code, 'evidence': evidence,
            'issues': issues, 'admission': _admission(fact, issues)})
    return list(groups.values())


def _contract_identity(run, doc):
    # Freeze what the model actually saw. A later field edit cannot supply
    # a missing historical definition or silently replace a known one.
    manifest = run.get('attribute_contract') or {}
    return {'dictionary_fingerprint':doc.get('dictionary_fingerprint') or run.get('dictionary_fingerprint')
            or manifest.get('fingerprint'),
            'structure_hash':doc.get('structure_hash') or run.get('structure_hash')
            or manifest.get('structure_hash')}


def _snapshot_key(run, doc, route, run_id):
    """Replaying the same recognized content after a rename has exactly one identity."""
    content = {key: doc[key] for key in (
        'id', 'source_document_id', 'source_sha256', 'status', 'document_date',
        'selection', 'selected_pages', 'coverage', 'objects', 'entities', 'facts',
        'archived_figures', 'errors') if key in doc}
    return digest({'route': route, 'run_id': run_id, 'document': content,
                   **({'agent_version': run['version']} if route == 'agent' else {}),
                   'status': run.get('processing_status'), 'errors': run.get('errors', []),
                   **_contract_identity(run, doc),
                   'image_policy': run.get('image_policy')})


def _source_path(paths, doc):
    from ..debug.recognition_debug import _safe_location, DENIED_HASHES
    sha = doc.get('source_sha256')
    if not re.fullmatch('[0-9a-f]{64}', str(sha)) or sha in DENIED_HASHES:
        raise ValueError('原 PDF 无有效识别指纹，暂不入库')
    source = _safe_location(doc, paths.root)
    if not source.is_relative_to(paths.raw_dir.resolve()) or source.suffix.lower() != '.pdf':
        raise ValueError('只接收业务资料目录中的 PDF')
    if file_hash(source) != sha:
        raise ValueError('原 PDF 与识别时的指纹不一致，保留识别记录，暂不入库')
    return source


@contextmanager
def _intake_transaction(paths):
    """Keep the write guard until newly created PDF copies commit or are discarded."""
    with database(paths) as db:
        db.execute('BEGIN IMMEDIATE')
        created = []
        try:
            yield db, created
            db.commit()
        except BaseException:
            db.rollback()
            for target in created:
                target.unlink(missing_ok=True)
            raise


def ingest(paths, run, *, route=None, run_id=None, explicit=False):
    """Save all valid source snapshots and the corresponding receipt together."""
    route = route or run.get('recognizer', 'basic')
    route = recognition_route(route).id
    if run.get('recognizer') and recognition_route(run['recognizer']).id != route:
        raise ValueError('任务和所选识别路线不一致')
    if run.get('prepare_only') or run.get('processing_status') in {'prepared', 'preparing', 'running', 'ready'}:
        return {'status': 'waiting', 'message': '等待识别结果保存', 'snapshots': []}
    if route == 'agent' or run.get('recognizer') == 'agent':
        from ..DSHscan.settings import VERSION
        if route != 'agent' or run.get('recognizer') != 'agent' or run.get('version') != VERSION:
            raise ValueError('仅可接收当前版本的智能识别交付，请使用原件重新识别')
        if (run.get('processing_status') != 'completed' or run.get('errors')
                or not isinstance(run.get('attribute_contract'), dict) or not run['attribute_contract']):
            raise ValueError('智能识别未完整交付或缺少属性表，请回原任务查看')
    if run.get('test_only'):
        raise ValueError('隔离测试任务不能写入正式边坡资料库')
    if route == 'basic' and run.get('debug_archive_id'):
        raise ValueError('调试快照没有完整的基读原件与对象关联，不能使用当前任务结果代替')
    run_id = run_id or run_key(run)
    errors = []
    docs = basic_documents(paths, errors=errors) if route == 'basic' else run.get('documents', [])
    if not docs:
        return {'status': 'waiting', 'message': '还没有可保存的识别内容，请先识别或继续原任务', 'snapshots': []}
    if any(not isinstance(d, dict) or not d.get('id') for d in docs):
        raise ValueError('识别结果中缺少资料编号')
    if len({doc['id'] for doc in docs}) != len(docs):
        raise ValueError('同一任务的资料编号重复，请核对原件和识别范围')
    keys = [_snapshot_key(run, doc, route, run_id) for doc in docs]
    intake_id = digest(['intake', route, run_id, sorted(keys)])
    with _intake_transaction(paths) as (db, created):
        row = db.execute('SELECT payload FROM intakes WHERE intake_id=?', (intake_id,)).fetchone()
        previous = json.loads(row[0]) if row else None
        if previous and previous.get('cleaned'):
            raise ValueError('这批资料中有已清理的来源，请打开剩余资料，或重新选择要保存的资料')
        saved = {s['id']: s for s in previous['snapshots']} if previous else {}
        receipts = []
        from .attribute_contract import contract
        fields = contract(paths, db=db)
        for doc, snapshot_id in zip(docs, keys):
            before = len(created)
            try:
                source = _source_path(paths, doc)
                if snapshot_id in saved:
                    source_file(paths, doc['source_sha256'], db=db)
                    receipt = saved[snapshot_id]
                else:
                    with _savepoint(db, 'document'):
                        receipt = _ingest_document(paths, run, doc, route, run_id, db=db,
                            source=source, snapshot_id=snapshot_id, compiled=fields, created=created)
                receipts.append(receipt)
            except (OSError, ValueError) as exc:
                for archive in created[before:]:
                    archive.unlink(missing_ok=True)
                del created[before:]
                # A late verification failure cannot discard a prior save, even
                # when another document succeeds for the first time on retry.
                if snapshot_id in saved:
                    receipts.append(saved[snapshot_id])
                errors.append({'document': doc.get('name') or doc['id'], 'document_id':doc['id'], 'reason': str(exc)})
        result = {'intake_id': intake_id, 'status': 'partial' if errors else 'stored',
                  'run_id': run_id, 'route': route, 'explicit': explicit,
                  'snapshots': receipts, 'errors': errors,
                  'message': (f'已保存 {len(receipts)} 份识别来源，{len(errors)} 份资料本次未通过校验或保存失败，请查看原因后重试'
                              if errors else f'已保存 {len(receipts)} 份识别资料。可打开整表查看位置与属性。'),
                  'url': '/web/slope-library.html'}
        if previous and previous['status'] == 'stored':
            return result if errors else previous
        db.execute('''INSERT INTO intakes(route,run_id,intake_id,payload) VALUES(?,?,?,?)
                      ON CONFLICT(intake_id) DO UPDATE SET payload=excluded.payload''',
                   (route, run_id, intake_id, encoded(result)))
        return result


def run_key(run):
    return run.get('run_id') or run.get('started_at') or run.get('updated_at') or run.get('built_at') or 'live'


def receipt_for_run(paths, run_id, route='agent'):
    if not database_path(paths).is_file():
        return None
    with database(paths) as db:
        row = db.execute('SELECT payload FROM intakes WHERE route=? AND run_id=? ORDER BY id DESC LIMIT 1',
                         (route, run_id)).fetchone()
        if not row: return None
        from .source_state import from_database
        states = from_database(db)
        result = json.loads(row[0])
        result['snapshots'] = [{**s, **states[s['id']]} for s in result.get('snapshots', []) if s['id'] in states]
        result['counts'] = {'documents':len(result['snapshots']),
                            'recognized_slopes':sum(s['recognized_slopes'] for s in result['snapshots']),
                            'linked_slopes':sum(s['linked_slopes'] for s in result['snapshots']),
                            'drafts': sum(s['stage']=='draft' for s in result['snapshots']),
                            'linked': sum(s['stage']!='draft' for s in result['snapshots']),
                            'adopted_fields': sum(s['adopted_fields'] for s in result['snapshots'])}
        return result


def _ingest_document(paths, run, doc, route, run_id, *, db, source, snapshot_id, compiled, created):
    sha = doc['source_sha256']
    if db.execute('SELECT 1 FROM snapshots WHERE id=?', (snapshot_id,)).fetchone():
        source_file(paths, sha, db=db)
        from .source_state import from_database
        state = from_database(db)[snapshot_id]
        return {'id': snapshot_id, 'document_id': doc['id'], 'objects': state['objects'],
                'facts': state['facts'], **group_counts(state['slope_groups']),
                'url': '/web/slope-library.html?snapshot='+snapshot_id}
    if route == 'agent':
        objects = _agent_objects(doc)
    else:
        objects = normalize_objects(doc, compiled)
        foreign_objects = {o.get('id'): o for d in run.get('documents', []) if d.get('id') != doc['id']
                           for o in d.get('objects', [])}
        for obj in objects:
            if not obj['object'] and obj['key'] in foreign_objects:
                foreign = foreign_objects[obj['key']]
                obj.update(label='归属冲突：'+str(foreign.get('name') or '另一份文件中的对象'), kind='unresolved')
                for fact in obj['facts']:
                    fact['issues'].append('候选引用的对象属于另一份文件')
        if not objects:
            objects = [{'key': '__document__', 'label': source.name+' · 文档附件', 'kind': 'document',
                        'parent': '', 'object': {}, 'facts': [], 'issues': ['尚无可归属的边坡对象']}]
    import fitz
    from .figure_catalog import build_catalog
    with fitz.open(source) as pdf:
        page_count = len(pdf)
        selected = doc.get('selection', {}).get('selected_pages', doc.get('selected_pages'))
        if selected is None:
            selected = range(1, page_count+1)
        if (not selected or any(type(p) is not int or not 1 <= p <= page_count for p in selected)
                or len(selected) != len(set(selected))):
            raise ValueError('选页不是原件内的有效物理页，请重新核对本次识别范围')
        selected = set(selected)
        assets = build_catalog(pdf, selected, doc.get('archived_figures', []))
    for obj in objects:
        for fact in obj['facts']:
            for evidence in fact['evidence']:
                page = evidence.get('physical_page', evidence.get('page'))
                if type(page) is not int or page not in selected or not 1 <= page <= page_count:
                    fact['issues'].append('证据页码不在本次识别范围内')
            fact_id = fact['raw'].get('id')
            effective_errors = [*run.get('errors', []), *doc.get('errors', [])]
            if fact_id and any(str(error).endswith(': '+str(fact_id)) for error in effective_errors):
                fact['issues'].append('原任务已记录这条候选的交付校验错误')
            if fact['raw'].get('role') == 'figure':
                fact['issues'].append('图内信息仅归档，不作为识别事实采用')
            fact['admission'] = _admission(fact, fact['issues'])
    roots = object_roots(objects)
    observations = []
    summary = {}
    for obj in objects:
        key = obj['key']
        binding = digest(['binding', snapshot_id, key])
        record_id = digest(['record', snapshot_id, key])
        group_id = digest(['binding', snapshot_id, roots[key]])
        observations.append({'id': binding, 'record_id': record_id, 'group_id': group_id,
                             'slope_id': None, 'label': obj['label'], 'object': obj})
        for index, fact in enumerate(obj['facts']):
            code = fact.get('attribute_code') or fact['raw'].get('field_code') or ''
            if not isinstance(code, str):
                code = ''
            pages = {ev.get('physical_page', ev.get('page')) for ev in fact['evidence']
                     if type(ev.get('physical_page', ev.get('page'))) is int}
            summary.setdefault(code, []).append({
                'binding_id': binding, 'record_id': record_id, 'fact_index': index,
                'physical_pages': sorted(pages), 'admission': fact['admission'],
                'attribute_mapping_status': fact['attribute_mapping_status']})
    payload = {'document_id': doc['id'], 'name': source.name, 'source_sha256': sha,
        **({'agent_version': run['version']} if route == 'agent' else {}),
        'source_document_id': doc.get('source_document_id', ''), 'source_summary': summary,
        **_contract_identity(run, doc),
        'route': route, 'run_id': run_id, 'status': doc.get('status', run.get('processing_status')),
        'recognized_at': run.get('started_at', run.get('built_at', '')),
        'document_date': doc.get('document_date', ''),
        'selection': doc.get('selection', {}), 'selected_pages': sorted(selected),
        'errors': [*run.get('errors', []), *doc.get('errors', [])], 'coverage': doc.get('coverage', {}),
        'figures': assets, 'image_policy': run.get('image_policy', 'historical_unspecified')}
    encoded_payload = encoded(payload)
    target = folder(paths) / 'sources' / (sha+'.pdf')
    target.parent.mkdir(parents=True, exist_ok=True)
    exists = target.exists()
    if exists:
        if file_hash(target) != sha:
            raise ValueError('已归档原件指纹损坏，请恢复后重试')
    else:
        temp = target.with_suffix('.'+uuid.uuid4().hex+'.tmp')
        try:
            shutil.copyfile(source, temp)
            if file_hash(temp) != sha:
                raise ValueError('复制期间原 PDF 发生变化，未入库')
            temp.replace(target)
            if not db.execute('SELECT 1 FROM sources WHERE hash=?', (sha,)).fetchone():
                created.append(target)
        finally:
            temp.unlink(missing_ok=True)
    # A pre-existing archive may belong to another workspace generation.
    # It is usable after verification, but it is never owned by this database.
    db.execute('INSERT OR IGNORE INTO sources VALUES(?,?,?,?)', (sha, source.name, target.stat().st_size, int(not exists)))
    db.execute('INSERT INTO snapshots VALUES(?,?,?,?,?,?)',
               (snapshot_id, route, run_id, sha, now(), encoded_payload))
    for item in observations:
        db.execute('INSERT INTO bindings(id,source_hash,label,group_id) VALUES(?,?,?,?)',
                   (item['id'], sha, item['label'], item['group_id']))
        db.execute('INSERT INTO records VALUES(?,?,?,?)',
                   (item['record_id'], snapshot_id, item['id'], encoded(item['object'])))
    # The first save needs the same counts as a reopened snapshot. A document
    # can contain facts without any worksite suitable for the batch editor.
    return {'id': snapshot_id, 'document_id': doc['id'], 'objects': len(objects),
            **group_counts(slope_groups(observations)),
            'facts': sum(len(o['facts']) for o in objects), 'url': '/web/slope-library.html?snapshot='+snapshot_id}


def ingest_saved(paths, body):
    from ..recognition.recognition_routes import normalize_recognizer
    from ..debug.recognition_debug import _store
    route, run_id = normalize_recognizer(body.get('route', '')), body.get('run', 'live')
    if route == 'agent':
        from ..DSHscan.service import select_run
        from ..DSHscan.delivery import verified_run
        run = select_run(paths, run_id if run_id != 'live' else '')
        run = verified_run(paths, run)
    else:
        from .deletion import _task_rows
        saved=next((t for t in _task_rows(paths) if t['target']['route']==route and t['target']['id']==run_id),None)
        if saved and not run_id.startswith('history-'):run=saved['run']
        else:run, _ = _store(paths, route, run_id)
    if not run:
        raise ValueError('没有已保存的识别结果')
    receipt = ingest(paths, run, route=route, explicit=True)
    if route == 'agent' and receipt.get('status') == 'stored':
        from ..DSHscan.page_cache import release
        try:
            release(paths,run)
        except (OSError,ValueError,KeyError,TypeError,RuntimeError) as exc:
            # Archival already committed. Cleanup is not an intake failure.
            receipt = {**receipt,'page_cache_warning':str(exc)}
    return receipt


def catalog(paths, *, snapshot='', run_id='', route=''):
    if run_id == 'live' and route:
        from ..debug.recognition_debug import _store
        current, _ = _store(paths, route, 'live')
        run_id = run_key(current)
    with database(paths) as db:
        rows = [dict(r) for r in db.execute('''SELECT s.id,s.name,s.created_at,count(DISTINCT b.source_hash) AS sources FROM slopes s LEFT JOIN bindings b ON b.slope_id=s.id
                  LEFT JOIN records r ON r.binding_id=b.id
                  GROUP BY s.id ORDER BY (count(r.id)>0) DESC,s.created_at DESC,s.name''')]
        pending_objects = [dict(r) for r in db.execute('SELECT * FROM bindings WHERE slope_id IS NULL ORDER BY label')]
        groups = {}
        for item in pending_objects:
            groups.setdefault(item['group_id'], []).append(item)
        pending = [{**next((r for r in members if r['id'] == group), members[0]),
                    'source_objects': len(members)} for group, members in groups.items()]
        from .slope_identity import profile
        for row in rows:
            row['identity'] = profile(db, row['id'])
        snapshots = [dict(r) for r in db.execute('SELECT id,route,run_id,source_hash,created_at FROM snapshots ORDER BY created_at DESC')]
        from .source_state import from_database
        states = from_database(db)
        snapshots = [{**r, **states[r['id']]} for r in snapshots]
        selected = {r['id'] for r in snapshots if (snapshot and r['id'] == snapshot) or
                    (run_id and r['run_id'] == run_id and (not route or r['route'] == route))}
        if snapshot or run_id:
            bindings = {r[0] for r in db.execute('SELECT DISTINCT binding_id FROM records WHERE snapshot_id IN ('+
                         ','.join('?' for _ in selected)+')', tuple(selected))} if selected else set()
            slope_ids = {r[0] for r in db.execute('SELECT slope_id FROM bindings WHERE id IN ('+
                          ','.join('?' for _ in bindings)+')', tuple(bindings))} if bindings else set()
            rows = [r for r in rows if r['id'] in slope_ids]
            pending = [r for r in pending if r['id'] in bindings or any(m['id'] in bindings for m in groups.get(r['group_id'], []))]
        receipts = [json.loads(r[0]) for r in db.execute('SELECT payload FROM intakes WHERE run_id=?'+
                    (' AND route=?' if route else '')+' ORDER BY id DESC LIMIT 10',
                    (run_id, route) if route else (run_id,))] if run_id else []
        shown_snapshots = [r for r in snapshots if r['id'] in selected] if snapshot or run_id else snapshots
        return {'slopes': rows, 'unassigned': pending, 'snapshots': shown_snapshots, 'receipts': receipts,
                'counts': {'slopes': len(rows), 'unassigned': len(pending), 'snapshots': len(shown_snapshots),
                           'drafts':sum(s['stage']=='draft' for s in shown_snapshots),
                           'linked':sum(s['stage']!='draft' for s in shown_snapshots)}}


def _display_attribute(fact, fields):
    """A dictionary edit may change labels, never the saved classification."""
    spec = fields.get(fact.get('attribute_code'))
    if spec:
        fact['field_label'] = spec['label_path']
        fact['section_label'] = spec['section_label']


def can_use_snapshot(snap):
    """An older smart delivery can be read, but cannot supply current evidence."""
    from ..DSHscan.settings import VERSION
    return snap['route'] != 'agent' or snap.get('agent_version') == VERSION


class DetailInputs:
    """Share immutable source data within one request. Always re-read bindings and revisions."""
    def __init__(self, db, paths):
        from .attribute_contract import contract
        self.compiled = contract(paths, db=db)
        self.specs = {f['code']: f for f in self.compiled['fields']}
        self.snapshots = {}

    def snapshot(self, db, sid, compact):
        key = (sid, compact)
        if key not in self.snapshots:
            row = db.execute('SELECT route,payload FROM snapshots WHERE id=?', (sid,)).fetchone()
            snap = json.loads(row['payload'])
            snap['route'] = row['route']
            if compact:
                snap['figures'] = []
            for index, asset in enumerate(snap['figures']):
                asset['image_url'] = '/api/slope-library/figure?snapshot='+sid+'&index='+str(index)
            self.snapshots[key] = snap
        return self.snapshots[key]


def detail(paths, *, slope_id='', binding_id='', snapshot_id='', db=None, compact=False, inputs=None):
    with (database(paths) if db is None else nullcontext(db)) as db:
        inputs = inputs or DetailInputs(db, paths)
        slope = db.execute('SELECT * FROM slopes WHERE id=?', (slope_id,)).fetchone() if slope_id else None
        document = None
        if snapshot_id:
            from .source_state import from_database
            state = from_database(db).get(snapshot_id)
            if not state: raise KeyError('找不到这份识别资料')
            stored = inputs.snapshot(db, snapshot_id, compact)
            document = {'id': snapshot_id, **state, 'source_summary': stored['source_summary'],
                        'can_review': stored['route'] in RECOGNIZER_CHOICES and can_use_snapshot(stored),
                        'document_id': stored['document_id'], 'selection': stored['selection'],
                        'selected_pages': stored['selected_pages'], 'coverage': stored['coverage']}
            if state.get('route') == 'agent':
                rid = state.get('run_id') or ''
                folder = paths.output_dir / 'agent-recognition'
                document['task_available'] = bool(re.fullmatch(r'agent-[A-Za-z0-9-]+', rid)
                    and ((folder / 'runs' / rid / 'run.json').is_file() or
                         (folder / 'history' / (rid + '.json')).is_file()))
            bindings = [dict(r) for r in db.execute('SELECT DISTINCT b.* FROM bindings b JOIN records r ON r.binding_id=b.id WHERE r.snapshot_id=? ORDER BY b.label', (snapshot_id,))]
        elif slope_id:
            bindings = [dict(r) for r in db.execute('SELECT * FROM bindings WHERE slope_id=?', (slope_id,))]
        else:
            selected = db.execute('SELECT * FROM bindings WHERE id=?', (binding_id,)).fetchone()
            bindings = [dict(r) for r in db.execute('SELECT * FROM bindings WHERE group_id=? AND slope_id IS ? ORDER BY (id=?) DESC,id',
                        (selected['group_id'], selected['slope_id'], selected['group_id']))] if selected else []
        if not slope and not bindings and not document:
            raise KeyError('找不到这份边坡档案或待归属资料')
        sources = []
        identity_cache = {}
        for binding in bindings:
            row = db.execute('''SELECT r.*,s.route,s.run_id,s.source_hash,s.created_at
                FROM records r JOIN snapshots s ON r.snapshot_id=s.id WHERE binding_id=?''',
                (binding['id'],)).fetchone()
            if not row or (snapshot_id and row['snapshot_id'] != snapshot_id) or row['source_hash'] != binding['source_hash']:
                raise ValueError('识别来源和档案归属不一致，请核对原件和记录')
            snap = inputs.snapshot(db, row['snapshot_id'], compact)
            obj = json.loads(row['payload'])
            for fact in obj['facts']:
                _display_attribute(fact, inputs.specs)
                for e in fact['evidence']:
                    page = e.get('physical_page', e.get('page'))
                    if type(page) is int and page > 0:
                        e['image_url'] = '/api/slope-library/page?source='+row['source_hash']+'&page='+str(page)
            version = {'id': row['snapshot_id'], 'record_id': row['id'], 'route': row['route'], 'run_id': row['run_id'],
                       'created_at': row['created_at'], 'document': snap['name'], 'object': obj,
                       'recognized_at': snap['recognized_at'], 'document_date': snap['document_date'],
                       'errors': snap['errors'], 'figures': snap['figures'],
                       'document_id': snap['document_id'], 'source_document_id': snap['source_document_id'],
                       'pdf_url': '/api/slope-library/source?source='+row['source_hash']}
            history = [json.loads(r[0]) for r in db.execute('SELECT payload FROM history WHERE binding_id=? ORDER BY id DESC', (binding['id'],))]
            from .slope_identity import profile, source_identity, compare, confirmation_matches, same_scope_since
            identity_issues = []
            identity_ready = False
            if not can_use_snapshot(snap):
                identity_issues.append('旧识别结果只供查阅，请从原 PDF 重新识别后核对入库')
            elif binding['slope_id']:
                master = profile(db, binding['slope_id'])
                observed = source_identity(db, binding, identity_cache)
                identity_issues = [*observed['conflicts'], *compare(observed['attributes'], master['attributes'])[1]]
                latest = history[0] if history else {}
                same_scope = same_scope_since(master, latest.get('target_revision'))
                if not same_scope:
                    identity_issues.append('路线、桩号、侧别或编号已变化，请核对原页后重新确认归属')
                same_source = confirmation_matches(latest.get('source_identity'), observed['attributes'], master['attributes'])
                if not same_source:
                    identity_issues.append('来源身份线索已变化或未留核对记录，请重新核对归属')
                fresh = same_scope and same_source
                acknowledged = bool(latest.get('conflict_reason')) and fresh
                identity_ready = bool(history) and fresh and (not identity_issues or acknowledged)
            sources.append({**binding, 'snapshot_id': version['id'], 'record_id': row['id'],
                            'snapshot': version, 'history': history,
                            'identity_ready': identity_ready, 'identity_issues': identity_issues})
        if document and not compact:
            from .figure_catalog import suggest_case_figures
            suggest_case_figures(db, document, sources, identity_cache)
        from .slope_identity import profile
        from .slope_subjects import catalog as subjects
        return {'subjects': subjects(db,slope_id) if slope else [],
                'slope': dict(slope) if slope else None, 'sources': sources, 'document':document,
                'identity': profile(db, slope_id) if slope else None}


def check_new_identity(db, source, body):
    """Use the same location and duplicate checks before review and under the write lock."""
    from .slope_identity import IdentityConflict, validate_attributes, compare, proposals

    label = str(body.get('name', '')).strip()
    if not label or len(label) > 250:
        raise ValueError('请填写实际边坡名称或编号')
    attrs = validate_attributes(body.get('identity', {}))
    conflicts = [*source['conflicts'], *compare(source['attributes'], attrs)[1]]
    if conflicts and not (body.get('conflict_confirmed') is True and str(body.get('conflict_reason', '')).strip()):
        raise IdentityConflict('新身份与来源存在冲突：'+'；'.join(conflicts)+'。请填写处理依据并明确确认')
    duplicate_source = {'label': label, 'attributes': attrs}
    duplicates = [r for r in proposals(db, duplicate_source) if r['rank'] >= 70 and not r['conflicts']]
    if duplicates and not (body.get('distinct_confirmed') is True and str(body.get('distinct_reason', '')).strip()):
        raise IdentityConflict('已有相似边坡，请优先关联；确为不同边坡时请填写区分依据并明确确认')
    return label, attrs, conflicts


def bind_in_transaction(db, paths, body, *, members=None, inputs=None):
    from .slope_identity import (
        IdentityConflict,
        reviewer,
        source_identity,
        proposals,
        profile,
        save_profile,
        MATCHING_VERSION,
    )
    actor, reason = reviewer(body)
    if not db.in_transaction:
        raise RuntimeError('核对归属需要事务')
    old = db.execute('SELECT * FROM bindings WHERE id=?', (body.get('binding_id'),)).fetchone()
    if not old:
        raise KeyError('找不到待核对来源')
    if type(body.get('revision')) is not int or old['revision'] != body['revision']:
        raise IdentityConflict('归属已被其他操作修改，请刷新后再核对')
    related = [old]
    if members is not None:
        if not isinstance(members, dict) or old['id'] not in members or any(type(rev) is not int for rev in members.values()):
            raise ValueError('请核对本次关联范围')
        related = [db.execute('SELECT * FROM bindings WHERE id=?', (key,)).fetchone() for key in members]
        if any(not r or r['slope_id'] or r['source_hash'] != old['source_hash']
               or r['group_id'] != old['group_id']
               or r['revision'] != members[r['id']] for r in related):
            raise IdentityConflict('同组来源归属已有变化，请重新核对')
    elif body.get('include_related') is True:
        related = db.execute('SELECT * FROM bindings WHERE group_id=? AND slope_id IS ?',
                              (old['group_id'], old['slope_id'])).fetchall()
        expected = body.get('related_revisions', {})
        if not isinstance(expected, dict) or any(expected.get(r['id']) != r['revision'] for r in related):
            raise IdentityConflict('同一来源边坡的子对象已变化，请刷新后核对完整范围')
    target = body.get('slope_id', '')
    source = source_identity(db, old)
    candidates = proposals(db, source, target_id=target)
    decision = {'matching_version': MATCHING_VERSION, 'source_identity': source['attributes']}
    if body.get('release') is True:
        target = None
        decision['action'] = 'release_source_identity'
    elif not target:
        label, attrs, conflicts = check_new_identity(db, source, body)
        target = 'slope-'+uuid.uuid4().hex
        db.execute('INSERT INTO slopes(id,name,created_at) VALUES(?,?,?)', (target, label, now()))
        save_profile(db, target, {**body, 'revision': 0, 'attributes': attrs, 'name': label})
        decision.update(action='create_and_confirm_identity', distinct_reason=body.get('distinct_reason', ''),
                        conflicts=conflicts, conflict_reason=body.get('conflict_reason', ''), target_revision=1)
    else:
        identity = profile(db, target)
        if type(body.get('target_revision')) is not int or body['target_revision'] != identity['revision']:
            raise IdentityConflict('目标边坡身份已变化，请重新查看身份后再确认归属')
        candidate = next(r for r in candidates if r['slope_id'] == target)
        conflicts = [*source['conflicts'], *candidate['conflicts']]
        if conflicts and not (body.get('conflict_confirmed') is True and str(body.get('conflict_reason', '')).strip()):
            raise IdentityConflict('身份存在冲突：'+'；'.join(conflicts)+'。请核对原页并填写处理依据后明确确认')
        decision.update(action='confirm_source_identity', matches=candidate['reasons'], conflicts=conflicts,
                        conflict_reason=body.get('conflict_reason', ''), target_revision=identity['revision'])
    operation = uuid.uuid4().hex
    if old['slope_id'] and old['slope_id']!=target:
        from .slope_attributes import detach
        detach(db,paths,old['slope_id'],{s['id'] for s in related},actor,reason,operation)
    for item in related:
        local_id = item['subject_id'] if target and target == item['slope_id'] else None
        db.execute('UPDATE bindings SET slope_id=?,subject_id=?,revision=revision+1 WHERE id=?',
                   (target, local_id, item['id']))
        history = {'at': now(), 'actor': actor, 'reason': reason, 'from_slope': item['slope_id'],
                   'operation_id':operation, 'from_subject': item['subject_id'], 'to_subject': local_id,
                   'to_slope': target, 'revision': item['revision']+1, **decision,
                   'related_objects': len(related)}
        db.execute('INSERT INTO history(binding_id,created_at,payload) VALUES(?,?,?)', (item['id'], now(), encoded(history)))
    return target


def source_file(paths, source_hash, db=None):
    if not re.fullmatch('[0-9a-f]{64}', source_hash):
        raise ValueError('无效原件编号')
    with (database(paths) if db is None else nullcontext(db)) as db:
        if not db.execute('SELECT hash FROM sources WHERE hash=?', (source_hash,)).fetchone():
            raise KeyError('原件尚未入库')
    target = folder(paths) / 'sources' / (source_hash+'.pdf')
    if file_hash(target) != source_hash:
        raise ValueError('归档原件指纹不一致')
    return target


def page_image(paths, source_hash, page, box=None):
    source = source_file(paths, source_hash)
    return render_pdf_page(source, page, box)[0]


def render_pdf_page(source, page, box=None, *, field_photo=False, photo_context=None):
    """Render one physical page in memory; never leave page copies on disk."""
    import fitz
    with fitz.open(source) as pdf:
        if not 1 <= page <= len(pdf):
            raise ValueError('原页页码超出范围')
        p = pdf[page-1]
        scale = 1800/max(p.rect.width, p.rect.height)
        clip = None
        if box is not None:
            from ..recognition.recognition_scope import normalized_box
            if not normalized_box(box):
                raise ValueError('无效图片区域')
            if photo_context is not None:
                from .figure_catalog import photo_preview_box
                box = photo_preview_box(p, *photo_context)
            clip = fitz.Rect(box[0]*p.rect.width, box[1]*p.rect.height,
                             box[2]*p.rect.width, box[3]*p.rect.height)
            if field_photo and photo_context is None:
                from .field_report import photo_rectangle
                clip = photo_rectangle(p, clip)
        return p.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=clip, alpha=False).tobytes('png'), len(pdf)


def figure_image(paths, snapshot_id, index, *, field_photo=False):
    with database(paths) as db:
        row = db.execute('SELECT payload,source_hash FROM snapshots WHERE id=?', (snapshot_id,)).fetchone()
        if not row:
            raise KeyError('图片来源尚未入库')
        assets = json.loads(row['payload'])['figures']
        if not 0 <= index < len(assets):
            raise ValueError('无效图片编号')
        asset = assets[index]
    if asset.get('kind') == 'photo':
        return render_pdf_page(source_file(paths, row['source_hash']), asset['page'],
                               asset['bbox'], field_photo=field_photo, photo_context=(assets, index))[0]
    return page_image(paths, row['source_hash'], asset['page'], asset['bbox'])
