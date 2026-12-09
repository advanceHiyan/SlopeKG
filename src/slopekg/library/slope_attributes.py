"""Versioned, source-bearing attributes shared by recognition and manual entry.

Recognition snapshots stay immutable. Collection, human adoption and use in a
frozen assessment are separate events; a manual edit never overwrites a fact.
"""
from copy import deepcopy
from datetime import date
import json
import re
import uuid
from urllib.parse import urlsplit

from . import attribute_contract, slope_library as lib, slope_identity
from ..core.storage import read_json


class AttributeConflict(ValueError):
    pass


def schema(db):
    db.executescript('''
      CREATE TABLE IF NOT EXISTS attribute_versions(
        record_id TEXT NOT NULL, revision INTEGER NOT NULL,
        slope_id TEXT NOT NULL REFERENCES slopes(id), created_at TEXT NOT NULL,
        payload TEXT NOT NULL, PRIMARY KEY(record_id,revision));
      CREATE TABLE IF NOT EXISTS attribute_reviews(
        id INTEGER PRIMARY KEY, record_id TEXT NOT NULL, record_revision INTEGER NOT NULL,
        review_revision INTEGER NOT NULL, created_at TEXT NOT NULL, payload TEXT NOT NULL,
        FOREIGN KEY(record_id,record_revision) REFERENCES attribute_versions(record_id,revision),
        UNIQUE(record_id,record_revision,review_revision));
      CREATE INDEX IF NOT EXISTS attribute_versions_slope ON attribute_versions(slope_id);
    ''')


def _text(value, label, limit=4000):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(label + '不能为空或超过允许长度')
    return value.strip()


def _actor(body):
    return _text(body.get('actor'), '录入或核对人', 100), _text(body.get('reason'), '记录依据')


def _scope(value, slope_id):
    from ..assessment.evidence_contract import normalize_fact_scope
    return normalize_fact_scope(value or {}, object_id=slope_id)


def _stored(db, slope_id):
    versions = [json.loads(r[0]) for r in db.execute(
        'SELECT payload FROM attribute_versions WHERE slope_id=? ORDER BY created_at,revision', (slope_id,))]
    reviews = [json.loads(r[0]) for r in db.execute('''
        SELECT r.payload FROM attribute_reviews r JOIN attribute_versions v
        ON r.record_id=v.record_id AND r.record_revision=v.revision
        WHERE v.slope_id=? ORDER BY r.id''', (slope_id,))]
    return versions, reviews


def _decorated(versions, reviews):
    result = []
    latest = {}
    for row in versions:
        latest[row['record_id']] = max(row['revision'], latest.get(row['record_id'], 0))
    for row in versions:
        events = [r for r in reviews if r['record_id'] == row['record_id']
                  and r['record_revision'] == row['revision']]
        event = events[-1] if events else None
        result.append({**deepcopy(row), 'reviews': events,
                       'collection_kind': row.get('collection_kind', 'attribute'),
                       'review_revision': event['review_revision'] if event else 0,
                       'status': ('adopted' if event['decision'] == 'adopt' else 'rejected') if event else 'pending',
                       'is_latest': latest[row['record_id']] == row['revision']})
    adopted_watermarks = {}
    for row in result:
        if any(e['decision'] == 'adopt' for e in row['reviews']):
            adopted_watermarks[row['record_id']] = max(row['revision'], adopted_watermarks.get(row['record_id'], 0))
    for row in result:
        # A pending revision does not replace accepted information. Once a new
        # revision has been adopted, rejecting it never resurrects an ancestor.
        row['is_effective'] = (row['revision'] == adopted_watermarks.get(row['record_id'])
                               and row['status'] == 'adopted')
    return result


def _source_rows(detail):
    return [{'binding_id': b['id'], 'source_hash': b['source_hash'], 'revision': b['revision'],
             'identity_ready': b['identity_ready'], 'label': b['label'],
             'snapshot_id': b['versions'][0]['id'], 'document': b['versions'][0]['document'],
             'pdf_url': b['versions'][0]['pdf_url']}
            for b in detail['sources'] if b['versions']]


def _archived_figures(detail):
    return [{'binding_id': binding['id'], 'snapshot_id': version['id'], 'index': index,
             'page': asset['page'], 'caption': asset.get('caption', ''), 'document': version['document'],
             'label': binding['label'], 'image_url': asset['image_url'],
             'identity_ready': binding['identity_ready']}
            for binding in detail['sources'] for version in binding['versions']
            for index, asset in enumerate(version['figures'])]


def _candidates(detail, compiled):
    rows = []
    for binding in detail['sources']:
        if not binding['versions']:
            continue
        version = binding['versions'][0]
        for index, fact in enumerate(version['object']['facts']):
            raw = fact['raw']
            original_field = raw.get('field') or raw.get('property_code') or raw.get('property', '')
            mapping = attribute_contract.recognition_metadata(raw, compiled)
            field = next((f for f in compiled['fields'] if f['code'] == mapping['attribute_code']), None)
            references = [{'physical_page': e.get('physical_page', e.get('page')), 'quote': e.get('quote', '')}
                          for e in fact['evidence']]
            candidate_id = 'candidate_' + lib.digest([binding['id'], version['id'], index])
            rows.append({'candidate_id': candidate_id,
                         'field_code': field['code'] if field else None,
                         'attribute_mapping_status': mapping['attribute_mapping_status'],
                         'field_label': field['label_path'] if field else str(original_field),
                         'selectable': bool(field and field['selectable']),
                         'raw_field': original_field, 'raw_value': deepcopy(raw.get('value')),
                         'unit': raw.get('unit', ''), 'item_key': str(raw.get('item_key') or raw.get('object') or raw.get('subject') or ''),
                         'source': {'kind': 'document_excerpt', 'binding_id': binding['id'],
                                    'source_hash': binding['source_hash'], 'snapshot_id': version['id'],
                                    'references': references, **(references[0] if references else {})},
                         'reported_scope': {k: deepcopy(raw.get(k)) for k in
                                            ('scope', 'time', 'condition', 'role', 'object', 'parent_subject')},
                         'report_date_raw': deepcopy(version.get('document_date', '')),
                         'fact_scope': deepcopy(raw.get('fact_scope')),
                         'raw': deepcopy(raw), 'issues': list(fact['issues']),
                         'identity_ready': binding['identity_ready'],
                         'pdf_url': version['pdf_url'], 'route': version['route']})
    return rows


def _legacy(paths, detail):
    slope_id = detail['slope']['id']
    result = [{'origin': 'legacy_graph', **deepcopy(row), 'review_status': 'legacy_unverified'}
              for row in detail.get('legacy_fields', [])]
    manual = read_json(paths.slope_overrides_json, {}).get('records', {}).get(slope_id, {})
    for code, value in manual.get('fields', {}).items():
        result.append({'origin': 'legacy_manual', 'field': code, 'value': value,
                       'observed_at': manual.get('observed_at'), 'note': manual.get('note'),
                       'review_status': 'legacy_unverified'})
    # Historical adopted static values remain readable, without fabricating the
    # new evidence contract or silently reapproving old records.
    old = read_json(paths.manual_dir / 'dossier_recognition.json', {}).get(slope_id, {})
    for code, value in old.get('adopted', {}).items():
        result.append({'origin': 'legacy_recognition_adoption', 'field': code, 'value': value,
                       'review_status': 'legacy_unverified'})
    return result


def _version(detail, versions, reviews, compiled, legacy):
    return lib.digest({'identity': detail['identity']['revision'], 'sources': _source_rows(detail),
                       'versions': versions, 'reviews': reviews, 'legacy': legacy,
                       'dictionary': compiled['fingerprint']})


def _check_pdf(paths, source, detail):
    binding = next((b for b in detail['sources'] if b['id'] == source.get('binding_id')), None)
    if not binding or not binding['identity_ready'] or not binding['versions']:
        raise ValueError('PDF 来源尚未核对归属于本边坡，请先在资料库核对归属')
    if source.get('source_hash') != binding['source_hash']:
        raise ValueError('原件指纹与所选来源不一致')
    snapshot = binding['versions'][0]
    if source.get('snapshot_id') and source['snapshot_id'] != snapshot['id']:
        raise AttributeConflict('识别来源已有新版本，请刷新后重新核对')
    refs = source.get('references') or [{'physical_page': source.get('physical_page', source.get('page')),
                                         'quote': source.get('quote')}]
    if not isinstance(refs, list) or not 1 <= len(refs) <= 50:
        raise ValueError('请提供原文页码及引句')
    import fitz
    normalized = []
    with fitz.open(lib.source_file(paths, binding['source_hash'])) as pdf:
        for ref in refs:
            if not isinstance(ref, dict):
                raise ValueError('原文定位格式无效')
            page = ref.get('physical_page', ref.get('page'))
            quote = _text(ref.get('quote'), '原文引句', 20000)
            if type(page) is not int or not 1 <= page <= len(pdf):
                raise ValueError('物理页码超出原件范围')
            compact = lambda text: re.sub(r'\s+', '', text)
            text = compact(pdf[page - 1].get_text())
            if len(text) >= 20 and compact(quote) not in text:
                raise ValueError('引句未在该原页文字中找到，请核对原句；扫描表须核对原页')
            normalized.append({'physical_page': page, 'quote': quote,
                               'verification': 'native_text_match' if len(text) >= 20 else 'requires_page_review'})
    return {'kind': 'document_excerpt', 'source_hash': binding['source_hash'],
            'binding_id': binding['id'], 'binding_revision': binding['revision'],
            'snapshot_id': snapshot['id'], 'document': snapshot['document'],
            'references': normalized, **normalized[0]}


def _source(paths, source, detail, actor):
    if not isinstance(source, dict):
        raise ValueError('请填写真实的资料来源')
    if source.get('kind') == 'document_excerpt':
        return _check_pdf(paths, source, detail)
    if source.get('kind') != 'field_observation':
        raise ValueError('来源类型应为原文资料或人工现场记录')
    if any(source.get(k) for k in ('source_hash', 'binding_id', 'snapshot_id', 'physical_page', 'page', 'references')):
        raise ValueError('人工现场记录不能伪装成 PDF 页码或原件来源')
    observed = _text(source.get('observed_at'), '现场观察日期', 10)
    try:
        if date.fromisoformat(observed).isoformat() != observed:
            raise ValueError()
    except ValueError:
        raise ValueError('现场观察日期须为 YYYY-MM-DD') from None
    return {'kind': 'field_observation', 'observer': _text(source.get('observer'), '观察人', 100),
            'observed_at': observed,
            'original_description': _text(source.get('original_description'), '现场原始描述', 20000),
            'recorded_by': actor}


def _reference_value(paths, kind, raw_value, detail):
    """Validate identifiers only. Registration never uploads, fetches or interprets."""
    if not isinstance(raw_value, list) or not 1 <= len(raw_value) <= 100:
        raise ValueError('引用原值须为非空列表，每次至多登记 100 项')
    verified = []
    if kind == 'external_reference':
        for value in raw_value:
            if not isinstance(value, str) or len(value) > 4000 or any(ord(c) < 32 for c in value):
                raise ValueError('外链须为有效长度的 HTTP/HTTPS 地址，不可含控制字符')
            try:
                parsed = urlsplit(value)
                if (parsed.scheme not in {'http', 'https'} or not parsed.hostname
                        or parsed.username or parsed.password or any(c.isspace() for c in value)):
                    raise ValueError()
                parsed.port  # Reject malformed port syntax without contacting the host.
            except ValueError:
                raise ValueError('只允许登记不含账号密码的 HTTP/HTTPS 外链；登记不代表已接入或验证可用') from None
        return []
    if kind != 'attachment':
        raise ValueError('未知引用类型')
    for ref in raw_value:
        if not isinstance(ref, dict) or set(ref) != {'binding_id', 'snapshot_id', 'index'}:
            raise ValueError('附件须选择已有归档图件，不接受文件路径、上传内容或外部图片地址')
        binding = next((b for b in detail['sources'] if b['id'] == ref['binding_id']), None)
        if not binding or not binding['identity_ready']:
            raise ValueError('附件来源未核对归属于本边坡')
        version = next((v for v in binding['versions'] if v['id'] == ref['snapshot_id']), None)
        index = ref['index']
        if not version or type(index) is not int or not 0 <= index < len(version['figures']):
            raise ValueError('归档图件版本或编号无效')
        asset = version['figures'][index]
        from ..recognition.recognition_scope import normalized_box
        import fitz
        with fitz.open(lib.source_file(paths, binding['source_hash'])) as pdf:
            if (type(asset.get('page')) is not int or not 1 <= asset['page'] <= len(pdf)
                    or not normalized_box(asset.get('bbox'))):
                raise ValueError('归档图件原页或区域无效')
        verified.append({**deepcopy(ref), 'binding_revision': binding['revision'],
                         'source_hash': binding['source_hash'], 'physical_page': asset['page'],
                         'bbox': deepcopy(asset['bbox']), 'caption': asset.get('caption', ''),
                         'document': version['document']})
    return verified


def _reference_source(paths, source, detail, actor, kind, raw_value):
    if not isinstance(source, dict) or source.get('kind') != 'reference_registration':
        raise ValueError('附件或外链须使用真实的人工引用登记来源，不能伪装成现场观察或 PDF 引文')
    if any(source.get(k) for k in ('observer', 'observed_at', 'original_description', 'quote', 'physical_page', 'page', 'source_hash')):
        raise ValueError('引用登记不能冒充现场观察或原文页码证据')
    registered = _text(source.get('registered_at'), '引用登记日期', 10)
    try:
        if date.fromisoformat(registered).isoformat() != registered:
            raise ValueError()
    except ValueError:
        raise ValueError('引用登记日期须为 YYYY-MM-DD') from None
    verified = _reference_value(paths, kind, raw_value, detail)
    return {'kind': 'reference_registration', 'registrant': _text(source.get('registrant'), '引用登记人', 100),
            'registered_at': registered, 'basis': _text(source.get('basis'), '引用登记依据'),
            'recorded_by': actor, 'verified_assets': verified,
            'verification': 'archived_asset_identity_checked' if kind == 'attachment' else 'url_syntax_only_not_fetched'}


def _record_issues(paths, record, detail):
    issues = []
    if record.get('identity_revision') != detail['identity']['revision']:
        issues.append('边坡身份已经修改，请核对后建立属性新版本')
    source = record['source']
    if source['kind'] == 'document_excerpt':
        try:
            checked = _check_pdf(paths, source, detail)
            if checked['binding_revision'] != source['binding_revision']:
                issues.append('原件归属已有变更，请重新核对属性版本')
        except (OSError, ValueError, KeyError) as exc:
            issues.append(str(exc))
    elif source['kind'] == 'reference_registration':
        try:
            verified = _reference_value(paths, record['collection_kind'], record['raw_value'], detail)
            if verified != source.get('verified_assets', []):
                issues.append('归档图件归属或版本已变化，请重新核对引用登记')
        except (OSError, ValueError, KeyError) as exc:
            issues.append(str(exc))
    return issues


def _view(paths, detail, versions, reviews, compiled):
    decorated = _decorated(versions, reviews)
    latest = [r for r in decorated if r['is_latest']]
    adopted = [r for r in decorated if r['is_effective']]
    grouped = {}
    for row in decorated:
        row['issues'] = _record_issues(paths, row, detail)
        if row['is_effective'] and row['collection_kind'] == 'attribute':
            key = lib.digest([row['field_code'], row['item_key'], row['fact_scope']])
            grouped.setdefault(key, []).append(row)
    for group in grouped.values():
        if len({lib.encoded(r['raw_value']) for r in group}) > 1:
            for row in group:
                row['issues'].append('同一字段、部位及时段有不同已采用原值；请核对冲突，不能覆盖合成一个值')
    for row in decorated:
        row['admissible'] = row['is_effective'] and not row['issues']
        row['assessment_eligible'] = row['admissible'] and row['collection_kind'] == 'attribute'
    effective = {r['record_id']: deepcopy(r) for r in adopted}
    # Copy before attaching histories so no recursive record graphs are created.
    history = deepcopy(decorated)
    for row in latest:
        row['history'] = [r for r in history if r['record_id'] == row['record_id'] and not r['is_latest']]
        row['effective_revision'] = effective.get(row['record_id'], {}).get('revision')
        row['effective_record'] = effective.get(row['record_id'])
    legacy = _legacy(paths, detail)
    return {'slope_id': detail['slope']['id'], 'identity_revision': detail['identity']['revision'],
            'version': _version(detail, versions, reviews, compiled, legacy),
            'records_version': lib.digest([versions, reviews]),
            'records': latest, 'adopted_records': list(effective.values()),
            'candidates': _candidates(detail, compiled), 'legacy': legacy,
            'sources': _source_rows(detail), 'contract_version': compiled['version'],
            'reference_options': {'archived_figures': _archived_figures(detail)},
            'dictionary_fingerprint': compiled['fingerprint'],
            'summary': {'records': len(latest), 'pending': sum(r['status'] == 'pending' for r in latest),
                        'adopted': sum(r['admissible'] for r in effective.values()),
                        'adopted_attributes': sum(r['assessment_eligible'] for r in effective.values()),
                        'adopted_references': sum(r['admissible'] and r['collection_kind'] != 'attribute' for r in effective.values()),
                        'blocked': sum(not r['admissible'] for r in effective.values())}}


def view(paths, slope_id):
    detail = lib.detail(paths, slope_id=slope_id)
    with lib.database(paths) as db:
        versions, reviews = _stored(db, slope_id)
    return _view(paths, detail, versions, reviews, attribute_contract.contract(paths))


def _check_version(db, paths, body, current):
    versions, reviews = _stored(db, body['slope_id'])
    master = slope_identity.profile(db, body['slope_id'])
    bindings = [dict(r) for r in db.execute('SELECT id,revision FROM bindings WHERE slope_id=?', (body['slope_id'],))]
    source_versions = {}
    for binding in bindings:
        snapshot = db.execute('''SELECT s.id FROM snapshots s JOIN records r ON r.snapshot_id=s.id
            WHERE r.binding_id=? ORDER BY s.created_at DESC,r.rowid DESC LIMIT 1''', (binding['id'],)).fetchone()
        if snapshot:
            source_versions[binding['id']] = (binding['revision'], snapshot['id'])
    expected_sources = {s['binding_id']: (s['revision'], s['snapshot_id']) for s in current['sources']}
    if (body.get('version') != current['version']
            or lib.digest([versions, reviews]) != current['records_version']
            or master['revision'] != current['identity_revision']
            or source_versions != expected_sources
            or attribute_contract.contract(paths)['fingerprint'] != current['dictionary_fingerprint']):
        raise AttributeConflict('资料、身份或属性记录已变化，请刷新后再保存')


def append_record(paths, body):
    slope_id = _text(body.get('slope_id'), '边坡身份', 250)
    actor, reason = _actor(body)
    current = view(paths, slope_id)
    if body.get('version') != current['version']:
        raise AttributeConflict('资料或属性已变化，请刷新后再保存')
    compiled = attribute_contract.contract(paths)
    spec = next((f for f in compiled['fields'] if f['code'] == body.get('field_code')), None)
    if not spec:
        raise ValueError('请选择当前属性字典中的有效字段')
    candidate = None
    if body.get('candidate_id'):
        candidate = next((c for c in current['candidates'] if c['candidate_id'] == body['candidate_id']), None)
        if not candidate:
            raise AttributeConflict('所选原始候选已有变更，请刷新')
        if candidate['issues'] or not candidate['identity_ready']:
            raise ValueError('所选候选存在归属或识别问题，请先核对；可另行按原页补录并记录依据')
    raw_value = deepcopy(body.get('raw_value', candidate['raw_value'] if candidate else None))
    normalization = attribute_contract.normalize_value(spec, raw_value)
    detail = lib.detail(paths, slope_id=slope_id)
    if spec['collection_kind'] == 'attribute':
        source = _source(paths, body.get('source') or (candidate['source'] if candidate else None), detail, actor)
    else:
        if candidate:
            raise ValueError('附件和外链应登记真实引用，不将识别事实改装为引用来源')
        source = _reference_source(paths, body.get('source'), detail, actor, spec['collection_kind'], raw_value)
        normalization = {'normalized_value': deepcopy(raw_value), 'normalization_status': 'reference_only'}
    supplied_scope = body.get('fact_scope', body.get('source_scope'))
    if supplied_scope is None and candidate:
        supplied_scope = candidate.get('fact_scope')
        if not supplied_scope:
            wording = lambda v: v if isinstance(v, str) else lib.encoded(v) if v is not None else ''
            reported = candidate['reported_scope']
            supplied_scope = {'subject': {'part_raw': wording(reported.get('scope'))},
                              'observation_time': {'raw': wording(reported.get('time'))},
                              'report_time': {'raw': wording(candidate.get('report_date_raw'))},
                              'scenario': {'raw': wording(reported.get('condition'))}}
    fact_scope = _scope(supplied_scope, slope_id)
    if source['kind'] == 'reference_registration' and fact_scope['observation_time']['precision'] != 'unknown':
        raise ValueError('引用登记时间不是现场观察时间；引用记录不提供工程观测结论')
    if source['kind'] == 'field_observation':
        observed = fact_scope['observation_time']
        if observed['precision'] == 'unknown':
            fact_scope['observation_time'] = {'raw': source['observed_at'], 'start': source['observed_at'],
                                              'end': source['observed_at'], 'precision': 'day'}
        elif observed['precision'] != 'day' or observed['start'] != source['observed_at'] or observed['end'] != source['observed_at']:
            raise ValueError('现场记录的观察日期与证据观察时段不一致')
        if not fact_scope['subject']['part_raw']:
            raise ValueError('现场记录须说明观察部位；整坡观察请明确填写整坡')
    item_key = body.get('item_key', '')
    if not isinstance(item_key, str):
        raise ValueError('重复项或部位标识须为文字')
    item_key = item_key.strip()
    if len(item_key) > 500:
        raise ValueError('重复项或部位标识过长')
    if spec['repeat_path'] and not item_key:
        raise ValueError('此属性属于重复记录，请填写具体设施、部位或记录标识')
    previous = None
    if body.get('supersedes_record_id'):
        previous = next((r for r in current['records'] if r['record_id'] == body['supersedes_record_id']), None)
        if not previous:
            raise KeyError('待修订属性记录不存在')
        if type(body.get('record_revision')) is not int or body['record_revision'] != previous['revision']:
            raise AttributeConflict('待修订记录已有新版本，请重新打开该版本核对，不能覆盖后续修改')
        if previous['field_code'] != spec['code']:
            raise ValueError('修订版本不能换成另一字段，请另建属性记录')
    unit = body.get('unit', candidate.get('unit', '') if candidate else '')
    if not isinstance(unit, str) or len(unit) > 100:
        raise ValueError('单位须为有效长度的原文文字')
    record = {'record_id': previous['record_id'] if previous else 'attribute_' + uuid.uuid4().hex,
              'revision': previous['revision'] + 1 if previous else 1, 'slope_id': slope_id,
              'identity_revision': detail['identity']['revision'], 'field_code': spec['code'],
              'collection_kind': spec['collection_kind'],
              'field_label': spec['label'], 'raw_value': raw_value, **normalization,
              'unit': unit,
              'item_key': item_key, 'source': source, 'fact_scope': fact_scope,
              'recorded_by': actor, 'reason': reason, 'created_at': lib.now(),
              'dictionary_version': compiled['dictionary_version'], 'dictionary_fingerprint': compiled['fingerprint'],
              'previous_revision': previous['revision'] if previous else None,
              'candidate_reference': deepcopy(candidate) if candidate else None}
    with lib.database(paths) as db:
        db.execute('BEGIN IMMEDIATE')
        _check_version(db, paths, body, current)
        db.execute('INSERT INTO attribute_versions VALUES(?,?,?,?,?)',
                   (record['record_id'], record['revision'], slope_id, record['created_at'], lib.encoded(record)))
    result = view(paths, slope_id)
    result['record'] = next(r for r in result['records'] if r['record_id'] == record['record_id'])
    return result


def review_record(paths, body):
    actor, reason = _actor(body)
    if body.get('confirmed') is not True or body.get('decision') not in ('adopt', 'reject'):
        raise ValueError('请明确核对采用或不采用，并确认已核对来源、字段、部位和时间')
    current = view(paths, _text(body.get('slope_id'), '边坡身份', 250))
    row = next((r for r in current['records'] if r['record_id'] == body.get('record_id')), None)
    if not row or type(body.get('record_revision')) is not int or row['revision'] != body['record_revision']:
        raise AttributeConflict('属性版本已变化，请重新核对')
    if body['decision'] == 'adopt':
        problems = _record_issues(paths, row, lib.detail(paths, slope_id=body['slope_id']))
        if problems:
            raise ValueError('；'.join(problems))
    event = {'record_id': row['record_id'], 'record_revision': row['revision'],
             'review_revision': row['review_revision'] + 1, 'decision': body['decision'],
             'actor': actor, 'reason': reason, 'at': lib.now()}
    with lib.database(paths) as db:
        db.execute('BEGIN IMMEDIATE')
        _check_version(db, paths, body, current)
        db.execute('INSERT INTO attribute_reviews(record_id,record_revision,review_revision,created_at,payload) VALUES(?,?,?,?,?)',
                   (row['record_id'], row['revision'], event['review_revision'], event['at'], lib.encoded(event)))
    result = view(paths, body['slope_id'])
    result['record'] = next(r for r in result['records'] if r['record_id'] == row['record_id'])
    return result


def adopted_evidence(paths, slope_id):
    current = view(paths, slope_id)
    rows = []
    for record in current['adopted_records']:
        if not record['assessment_eligible']:
            continue
        source = record['source']
        refs = source['references'] if source['kind'] == 'document_excerpt' else [
            {'quote': source['original_description']}]
        for index, ref in enumerate(refs):
            row = {'evidence_id': f"attr_{record['record_id']}_{record['revision']}_{index}",
                   'attribute_record_id': record['record_id'], 'attribute_revision': record['revision'],
                   'attribute_review_revision': record['review_revision'],
                   'slope_id': slope_id, 'source_kind': source['kind'], 'source': deepcopy(source),
                   'field': record['field_label'], 'field_code': record['field_code'],
                   'value': deepcopy(record['raw_value']), 'unit': record['unit'],
                   'quote': ref['quote'], 'fact_scope': deepcopy(record['fact_scope']),
                   'reported_scope': deepcopy(record['fact_scope']), 'review_status': 'human_adopted',
                   'review': deepcopy(record['reviews'][-1]), 'recorded_by': record['recorded_by'],
                   'identity_ready': True, 'admissible': True, 'issues': []}
            if source['kind'] == 'document_excerpt':
                row.update(source_hash=source['source_hash'], binding_id=source['binding_id'],
                           revision=source['binding_revision'], snapshot_id=source['snapshot_id'],
                           page=ref['physical_page'], document=source['document'],
                           pdf_url='/api/slope-library/source?source=' + source['source_hash'],
                           image_url=f"/api/slope-library/page?source={source['source_hash']}&page={ref['physical_page']}")
            else:
                row.update(observer=source['observer'], observed_at=source['observed_at'],
                           original_description=source['original_description'])
            rows.append(row)
    return rows


def validate_frozen(paths, row):
    try:
        current = adopted_evidence(paths, row['slope_id'])
        actual = next((r for r in current if r['evidence_id'] == row.get('evidence_id')), None)
        if not actual:
            return ['属性记录已有修订、未采用或来源已失效，请核对后新建评价版本']
        keys = ('attribute_record_id', 'attribute_revision', 'attribute_review_revision',
                'source_kind', 'source', 'fact_scope', 'field_code', 'value', 'unit', 'quote')
        if any(actual.get(k) != row.get(k) for k in keys):
            return ['属性记录或核对版本已经变化，请新建评价版本']
        return []
    except (KeyError, OSError, ValueError):
        return ['属性来源或边坡身份不可用，请核对后新建评价版本']
