"""Current, source-bearing attributes shared by recognition and manual entry.

Recognition snapshots stay immutable. Collection, human adoption and use in a
frozen assessment are separate events; a manual edit never overwrites a fact.
"""
from contextlib import ExitStack, nullcontext
from copy import deepcopy
from datetime import date
import json
import re
import uuid
from urllib.parse import urlsplit

from . import attribute_contract, attribute_journal, slope_library as lib
from ..core.storage import read_json


SHARED_FIELD_CODES = frozenset({'route_name', 'administrative_division.province',
                                'administrative_division.city', 'administrative_division.county_or_district'})
_REPORT_REASON = '从查边坡页面登记现场所见，待核对'


class AttributeConflict(ValueError):
    pass


schema = attribute_journal.schema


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
    entries = [json.loads(r[0]) for r in db.execute(
        'SELECT payload FROM attribute_records WHERE slope_id=? ORDER BY created_at,revision', (slope_id,))]
    reviews = [json.loads(r[0]) for r in db.execute('''
        SELECT r.payload FROM attribute_reviews r JOIN attribute_records v
        ON r.record_id=v.record_id AND r.record_revision=v.revision
        WHERE v.slope_id=? ORDER BY r.id''', (slope_id,))]
    return entries, reviews


def _is_field_report(row):
    source = row.get('source') or {}
    if row.get('field_code') != 'remarks' or source.get('kind') != 'field_observation':
        return False
    if 'entry_kind' in row:
        return row['entry_kind'] == 'field_report'
    # Older field submissions predate the explicit origin marker. Check the
    # complete fixed submission shape, not just the source type or field name.
    return (row.get('revision') == 1 and row.get('reason') == _REPORT_REASON
            and source.get('observer') == source.get('recorded_by') == row.get('recorded_by')
            and isinstance(row.get('raw_value'), str)
            and row['raw_value'].strip() == source.get('original_description'))


def _decorated(entries, reviews):
    result = []
    latest = {}
    by_revision = {}
    for event in reviews:
        by_revision.setdefault((event['record_id'], event['record_revision']), []).append(event)
    for row in entries:
        latest[row['record_id']] = max(row['revision'], latest.get(row['record_id'], 0))
    for row in entries:
        events = by_revision.get((row['record_id'], row['revision']), [])
        event = events[-1] if events else None
        result.append({**deepcopy(row), 'reviews': events, 'is_field_report': _is_field_report(row),
                       'collection_kind': row.get('collection_kind', 'attribute'),
                       'review_revision': event['review_revision'] if event else 0,
                       'status': ('adopted' if event['decision'] == 'adopt' else 'rejected') if event else 'pending',
                       'is_latest': latest[row['record_id']] == row['revision']})
    # Promotion atomically retires the previous value. A proposal cannot be effective.
    for row in result:
        row['is_effective'] = row['status'] == 'adopted'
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


def candidate_key(binding_id, snapshot_id, fact_index):
    return 'candidate_' + lib.digest([binding_id, snapshot_id, fact_index])


def _candidates(detail, compiled, entries=()):
    rows = []
    fields = {f['code']: f for f in compiled['fields']}
    recorded = {r['candidate_reference']['candidate_id']: r['record_id'] for r in entries
                if (r.get('candidate_reference') or {}).get('candidate_id')}
    recorded.update({s['candidate_id']:r['record_id'] for r in entries for s in r.get('supporting_sources',[])})
    recorded.update({key:r['record_id'] for r in entries for key in r.get('prior_candidate_ids',[])})
    for binding in detail['sources']:
        if not binding['versions']:
            continue
        version = binding['versions'][0]
        for index, fact in enumerate(version['object']['facts']):
            raw = fact['raw']
            original_field = raw.get('field') or raw.get('property_code') or raw.get('property', '')
            # Reuse detail's read-time classification, including ambiguous label exclusions.
            field = fields.get(fact.get('attribute_code'))
            references = [{'physical_page': e.get('physical_page', e.get('page')), 'quote': e.get('quote', '')}
                          for e in fact['evidence']]
            candidate_id = candidate_key(binding['id'], version['id'], index)
            rows.append({'candidate_id': candidate_id,
                         'existing_record_id': recorded.get(candidate_id, ''),
                         'field_code': field['code'] if field else None,
                         'attribute_mapping_status': fact.get('attribute_mapping_status', 'unmapped'),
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


def _version(detail, entries, reviews, compiled, legacy):
    return lib.digest({'identity': detail['identity']['revision'], 'sources': _source_rows(detail),
                       'records': entries, 'reviews': reviews, 'legacy': legacy,
                       'dictionary': compiled['fingerprint']})


class PdfChecks(ExitStack):
    """Request-local verification. Close all PDF handles even on transaction rollback."""
    def __init__(self, paths, db=None):
        super().__init__()
        self.paths, self.db = paths, db
        self.documents, self.pages, self.errors = {}, {}, {}
        self.verified_sources = {}

    def source(self, sha):
        if not isinstance(sha, str) or not sha:
            raise ValueError('原件缺少内容指纹')
        if sha in self.errors:
            raise ValueError(self.errors[sha])
        if sha not in self.verified_sources:
            try:
                self.verified_sources[sha] = (lib.source_file(self.paths, sha, db=self.db)
                                              if self.db is not None else lib.source_file(self.paths, sha))
            except (KeyError, OSError, ValueError) as exc:
                self.errors[sha] = '原件不可用或指纹不一致，请核对归档文件'
                raise ValueError(self.errors[sha]) from exc
        return self.verified_sources[sha]

    def document(self, sha):
        import fitz
        path = self.source(sha)
        if sha not in self.documents:
            try:
                self.documents[sha] = self.enter_context(fitz.open(path))
            except (KeyError, OSError, RuntimeError, ValueError) as exc:
                self.errors[sha] = '原件不可用或指纹不一致，请核对归档文件'
                raise ValueError(self.errors[sha]) from exc
        return self.documents[sha]

    def verify(self, source):
        sha = source.get('source_hash')
        pdf = self.document(sha)
        refs = source.get('references') or [{'physical_page': source.get('physical_page', source.get('page')),
                                             'quote': source.get('quote')}]
        if not isinstance(refs, list) or not 1 <= len(refs) <= 50:
            raise ValueError('请提供原文页码及引句')
        normalized = []
        for ref in refs:
            if not isinstance(ref, dict):
                raise ValueError('原文定位格式无效')
            page = ref.get('physical_page', ref.get('page'))
            quote = _text(ref.get('quote'), '原文引句', 20000)
            if type(page) is not int or not 1 <= page <= len(pdf):
                raise ValueError('物理页码超出原件范围')
            if (sha, page) not in self.pages:
                self.pages[sha, page] = re.sub(r'\s+', '', pdf[page - 1].get_text())
            text = self.pages[sha, page]
            matched = re.sub(r'\s+', '', quote) in text
            if len(text) >= 20 and not matched:
                raise ValueError('引句未在该原页文字中找到，请核对原句；扫描表须核对原页')
            normalized.append({'physical_page': page, 'quote': quote,
                               'verification': 'native_text_match' if matched else 'requires_page_review'})
        return normalized


def _check_pdf(paths, source, detail, checks=None):
    binding = next((b for b in detail['sources'] if b['id'] == source.get('binding_id')), None)
    if not binding or not binding['identity_ready'] or not binding['versions']:
        raise ValueError('PDF 来源尚未核对归属于本边坡，请先在资料库核对归属')
    if source.get('source_hash') != binding['source_hash']:
        raise ValueError('原件指纹与所选来源不一致')
    snapshot = binding['versions'][0]
    if source.get('snapshot_id') and source['snapshot_id'] != snapshot['id']:
        raise AttributeConflict('识别来源已有新版本，请刷新后重新核对')
    with nullcontext(checks) if checks is not None else PdfChecks(paths) as cache:
        normalized = cache.verify(source)
    return {'kind': 'document_excerpt', 'source_hash': binding['source_hash'],
            'binding_id': binding['id'], 'binding_revision': binding['revision'],
            'snapshot_id': snapshot['id'], 'document': snapshot['document'],
            'references': normalized, **normalized[0]}


def _source(paths, source, detail, actor, checks=None):
    if not isinstance(source, dict):
        raise ValueError('请填写真实的资料来源')
    if source.get('kind') == 'document_excerpt':
        return _check_pdf(paths, source, detail, checks)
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


def _reference_value(paths, kind, raw_value, detail, checks=None):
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
        with nullcontext(checks) if checks is not None else PdfChecks(paths) as cache:
            pdf = cache.document(binding['source_hash'])
            if (type(asset.get('page')) is not int or not 1 <= asset['page'] <= len(pdf)
                    or not normalized_box(asset.get('bbox'))):
                raise ValueError('归档图件原页或区域无效')
        verified.append({**deepcopy(ref), 'binding_revision': binding['revision'],
                         'source_hash': binding['source_hash'], 'physical_page': asset['page'],
                         'bbox': deepcopy(asset['bbox']), 'caption': asset.get('caption', ''),
                         'document': version['document']})
    return verified


def _reference_source(paths, source, detail, actor, kind, raw_value, checks=None):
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
    verified = _reference_value(paths, kind, raw_value, detail, checks)
    return {'kind': 'reference_registration', 'registrant': _text(source.get('registrant'), '引用登记人', 100),
            'registered_at': registered, 'basis': _text(source.get('basis'), '引用登记依据'),
            'recorded_by': actor, 'verified_assets': verified,
            'verification': 'archived_asset_identity_checked' if kind == 'attachment' else 'url_syntax_only_not_fetched'}


def _record_issues(paths, record, detail, checks=None):
    issues = []
    for ref in record.get('supporting_sources', []):
        try:
            if _check_pdf(paths, ref, detail, checks)['binding_revision'] != ref['binding_revision']:
                issues.append('补充依据的归属已变化，请核对')
        except (OSError, ValueError, KeyError) as exc:
            issues.append('补充依据不可用：'+str(exc))
    if record.get('identity_revision') != detail['identity']['revision']:
        issues.append('边坡身份已经修改，请核对属性的适用范围并保存')
    source = record['source']
    if source['kind'] == 'document_excerpt':
        try:
            checked = _check_pdf(paths, source, detail, checks)
            if checked['binding_revision'] != source['binding_revision']:
                issues.append('原件归属已有变更，请重新核对属性来源')
        except (OSError, ValueError, KeyError) as exc:
            issues.append(str(exc))
    elif source['kind'] == 'reference_registration':
        try:
            verified = _reference_value(paths, record['collection_kind'], record['raw_value'], detail, checks)
            if verified != source.get('verified_assets', []):
                issues.append('归档图件归属或版本已变化，请重新核对引用登记')
        except (OSError, ValueError, KeyError) as exc:
            issues.append(str(exc))
    return issues


def _record_key(row):
    return lib.digest([row['field_code'], row['item_key'], row['fact_scope']])


def _view(paths, detail, entries, reviews, compiled, checks=None):
    decorated = _decorated(entries, reviews)
    latest = [r for r in decorated if r['is_latest']]
    adopted = [r for r in decorated if r['is_effective']]
    grouped = {}
    with nullcontext(checks) if checks is not None else PdfChecks(paths) as cache:
        for row in decorated:
            row['issues'] = _record_issues(paths, row, detail, cache)
            if row['is_effective'] and row['collection_kind'] == 'attribute':
                grouped.setdefault(_record_key(row), []).append(row)
    for group in grouped.values():
        if len({lib.encoded(r['raw_value']) for r in group}) > 1:
            for row in group:
                row['issues'].append('同一字段、部位及时段有不同已采用原值；请核对冲突，不能覆盖合成一个值')
    for row in decorated:
        row['admissible'] = row['is_effective'] and not row['issues']
        row['assessment_eligible'] = row['admissible'] and row['collection_kind'] == 'attribute'
    # Attach the journal once, to the editable row. The evidence projection
    # must not carry the journal or a second full copy of the same attribute.
    effective = {r['record_id']: r.copy() for r in adopted}
    for row in latest:
        current = effective.get(row['record_id'])
        row['effective_revision'] = current['revision'] if current else None
        if current and current['revision'] != row['revision']:
            row['effective_record'] = {key:current[key] for key in ('raw_value', 'unit')}
    legacy = _legacy(paths, detail)
    return {'slope_id': detail['slope']['id'], 'identity_revision': detail['identity']['revision'],
            'version': _version(detail, entries, reviews, compiled, legacy),
            'records_version': lib.digest([entries, reviews]),
            'records': latest, 'adopted_records': list(effective.values()),
            'candidates': _candidates(detail, compiled, entries), 'legacy': legacy,
            'sources': _source_rows(detail), 'contract_version': compiled['version'],
            'reference_options': {'archived_figures': _archived_figures(detail)},
            'dictionary_fingerprint': compiled['fingerprint'],
            'summary': {'records': len(latest), 'pending': sum(r['status'] == 'pending' for r in latest),
                        'adopted': sum(r['admissible'] for r in effective.values()),
                        'adopted_attributes': sum(r['assessment_eligible'] for r in effective.values()),
                        'adopted_references': sum(r['admissible'] and r['collection_kind'] != 'attribute' for r in effective.values()),
                        'blocked': sum(not r['admissible'] for r in effective.values())}}


def view(paths, slope_id, *, detail=None, checks=None):
    if detail is None:
        detail = lib.detail(paths, slope_id=slope_id)
    with lib.database(paths) as db:
        entries, reviews = _stored(db, slope_id)
        return attribute_journal.attach(db, _view(paths, detail, entries, reviews, attribute_contract.contract(paths), checks))


def _write_state(db, paths, slope_id, version):
    slope_id = _text(slope_id, '边坡身份', 250)
    db.execute('BEGIN IMMEDIATE')
    inputs = lib.DetailInputs(db, paths)
    detail = lib.detail(paths, slope_id=slope_id, db=db, inputs=inputs)
    entries, reviews = _stored(db, slope_id)
    if version != _version(detail, entries, reviews, inputs.compiled, _legacy(paths, detail)):
        raise AttributeConflict('资料、身份或属性记录已变化，请刷新后再保存')
    return detail, inputs.compiled, entries, _decorated(entries, reviews)


def _write_result(db, paths, detail, compiled, checks, row):
    result = _view(paths, detail, *_stored(db, row['slope_id']), compiled, checks)
    attribute_journal.attach(db, result)
    result['record'] = next(r for r in result['records'] if r['record_id'] == row['record_id'])
    return result


def save_adopted(paths, body):
    """Save a checked dossier entry and its adoption event together, without professional sign-off."""
    if body.get('confirmed') is not True or body.get('decision', 'adopt') != 'adopt':
        raise ValueError('请确认已核对原值、来源、部位和时间，并同意将本条记录用于档案')
    if body.get('record_id') and body.get('candidate_id'):
        raise AttributeConflict('修改档案时不能替换原始识别项，请单独核对新的资料')
    if 'record_revision' in body and not body.get('record_id'):
        raise ValueError('修正属性请指定待修订的原记录')
    with lib.database(paths) as db, PdfChecks(paths, db=db) as checks:
        detail, compiled, entries, decorated = _write_state(db, paths, body.get('slope_id'), body.get('version'))
        candidates = {c['candidate_id']: c for c in _candidates(detail, compiled, entries)}
        latest = {r['record_id']: r for r in decorated if r['is_latest']}
        record = _build_record(paths, body, detail, compiled, candidates, latest, checks)
        record['entry_kind'] = 'dossier'
        previous = latest.get(record['record_id'])
        _check_single_adoption(record, previous, decorated)
        if previous and previous['status'] != 'adopted' and not attribute_journal.differences(previous, record):
            _insert_review(db, previous, 'adopt', record['recorded_by'], record['reason'], method='save_adopted')
            return _write_result(db, paths, detail, compiled, checks, previous)
        _insert_record(db, record)
        _insert_review(db, record, 'adopt', record['recorded_by'], record['reason'], method='save_adopted')
        return _write_result(db, paths, detail, compiled, checks, record)


def _check_single_adoption(record, previous, decorated):
    if isinstance(record['raw_value'], str) and not record['raw_value'].strip():
        raise ValueError('属性原值不能为空')
    candidate = record['candidate_reference']
    if candidate:
        if candidate['existing_record_id'] and candidate['existing_record_id'] != record['record_id']:
            raise AttributeConflict('该候选已有属性记录，请在原记录上核对或修订')
        if candidate['attribute_mapping_status'] == 'not_collectable':
            raise ValueError('附件和外链请单独登记')
        if record['source'].get('binding_id') != candidate['source']['binding_id']:
            raise ValueError('来源与识别候选不一致，其他来源请单独录入')
    if previous:
        if previous['is_field_report'] and previous['status'] == 'pending':
            raise AttributeConflict('请先处理现场上报，不能用修订属性替代处理')
        if not candidate:
            record['candidate_reference'] = previous.get('candidate_reference')
        # An unchanged observation belongs to the original recorder, even when
        # the person correcting the extracted attribute is different.
        if ('recorded_by' in previous['source'] and
                {**record['source'], 'recorded_by': previous['source']['recorded_by']} == previous['source']):
            record['source'] = previous['source']
        if previous.get('supporting_sources') and all(
                lib.encoded(record.get(k)) == lib.encoded(previous.get(k))
                for k in ('source','raw_value','unit','item_key','fact_scope')):
            record['supporting_sources'] = previous['supporting_sources']
    active = [r for r in decorated if r['is_effective']]
    if record['collection_kind'] == 'attribute':
        _check_batch_conflicts(active, [record])
    elif any(r['record_id'] != record['record_id'] and _record_key(r) == _record_key(record)
             and r['raw_value'] == record['raw_value'] for r in active):
        raise AttributeConflict('该引用已登记，请直接修订原记录')


_insert_record = attribute_journal.insert


def _build_record(paths, body, detail, compiled, candidates, records, checks=None):
    """Shared single/batch validation, with no implicit writes or nested transactions."""
    slope_id = detail['slope']['id']
    actor, reason = _actor(body)
    spec = next((f for f in compiled['fields'] if f['code'] == body.get('field_code')), None)
    if not spec:
        raise ValueError('请选择当前属性字典中的有效字段')
    candidate = None
    if body.get('candidate_id'):
        candidate = candidates.get(body['candidate_id'])
        if not candidate:
            raise AttributeConflict('所选原始候选已有变更，请刷新')
        if candidate['issues'] or not candidate['identity_ready']:
            raise ValueError('所选候选存在归属或识别问题，请先核对；可另行按原页补录并记录依据')
    raw_value = deepcopy(body.get('raw_value', candidate['raw_value'] if candidate else None))
    normalization = attribute_contract.normalize_value(spec, raw_value)
    if spec['collection_kind'] == 'attribute':
        source = _source(paths, body.get('source') or (candidate['source'] if candidate else None), detail, actor, checks)
    else:
        if candidate:
            raise ValueError('附件和外链应登记真实引用，不将识别事实改装为引用来源')
        source = _reference_source(paths, body.get('source'), detail, actor, spec['collection_kind'], raw_value, checks)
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
    if body.get('record_id'):
        previous = records.get(body['record_id'])
        if not previous:
            raise KeyError('待修订属性记录不存在')
        if type(body.get('record_revision')) is not int or body['record_revision'] != previous['revision']:
            raise AttributeConflict('属性已被修改，请重新打开核对，不能覆盖后续修改')
        if previous['field_code'] != spec['code']:
            raise ValueError('修改时不能换成另一字段，请另建属性记录')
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
              'candidate_reference': deepcopy(candidate) if candidate else None}
    return record


def submit_report(paths, slope_id, body):
    """Field workers submit a fixed, unreviewed observation, never an arbitrary attribute."""
    observed = body.get('observed_at')
    try:
        if date.fromisoformat(observed) > date.today():
            raise ValueError()
    except (ValueError, TypeError):
        raise ValueError('请填写有效的观察日期，不能晚于今天') from None
    part = _text(body.get('part'), '观察位置', 200)
    actor, note = body.get('observer'), body.get('description')
    with lib.database(paths) as db, PdfChecks(paths, db=db) as checks:
        detail, compiled, _, _ = _write_state(db, paths, slope_id, body.get('version'))
        if detail['slope']['identity_status'] != 'confirmed':
            raise ValueError('这处边坡的位置还没有确认，请先在资料库核对')
        row = _build_record(paths, {
            'actor': actor, 'reason': _REPORT_REASON, 'field_code': 'remarks', 'raw_value': note,
            'source': {'kind': 'field_observation', 'observer': actor,
                       'observed_at': observed, 'original_description': note},
            'fact_scope': {'subject': {'part_raw': part}},
        }, detail, compiled, {}, {}, checks)
        row['entry_kind'] = 'field_report'
        row['item_key'] = row['record_id']  # Each submission is an independent observation.
        _insert_record(db, row)
        return _write_result(db, paths, detail, compiled, checks, row)


def handle_report(paths, body):
    actor, reason = _actor(body)
    if body.get('confirmed') is not True or body.get('decision') not in ('adopt', 'reject'):
        raise ValueError('请确认处理意见，选择收入档案或不采用这条现场上报')
    with lib.database(paths) as db, PdfChecks(paths, db=db) as checks:
        detail, compiled, _, records = _write_state(db, paths, body.get('slope_id'), body.get('version'))
        row = next((r for r in records if r['is_latest'] and r['record_id'] == body.get('record_id')), None)
        if (not row or type(body.get('record_revision')) is not int or row['revision'] != body['record_revision']
                or row['status'] != 'pending' or not row['is_field_report']):
            raise AttributeConflict('只能处理本处边坡最新且尚未处理的现场上报，请刷新核对')
        if body['decision'] == 'adopt':
            problems = _record_issues(paths, row, detail, checks)
            if problems:
                raise AttributeConflict('；'.join(problems))
            _check_batch_conflicts([r for r in records if r['is_effective']], [row])
        _insert_review(db, row, body['decision'], actor, reason, method='handle_report')
        return _write_result(db, paths, detail, compiled, checks, row)


def _insert_review(db, row, decision, actor, reason, *, method=None):
    if decision == 'adopt':
        attribute_journal.promote(db, row['record_id'], row['revision'])
    event = {'record_id': row['record_id'], 'record_revision': row['revision'],
             'review_revision': row.get('review_revision', 0) + 1, 'decision': decision,
             'actor': actor, 'reason': reason, 'at': lib.now()}
    if method:
        event['method'] = method
    if method in {'save_adopted', 'handle_report'}:
        event['professional_acceptance'] = False
    db.execute('INSERT INTO attribute_reviews(record_id,record_revision,review_revision,created_at,payload) VALUES(?,?,?,?,?)',
               (row['record_id'], row['revision'], event['review_revision'], event['at'], lib.encoded(event)))


def candidate_blocker(candidate, compiled, *, checks=None, allow_unbound=False, item=None):
    """Explain why a candidate cannot be bulk adopted. A write always supplies PDF checks."""
    item = item or {}
    if candidate.get('existing_record_id'):
        return '该候选已有属性记录，请在原记录上核对或修订'
    if candidate.get('issues'):
        return '识别或原文有疑点，请先逐项核对'
    if not allow_unbound and not candidate.get('identity_ready'):
        return '请先核对资料归属'
    code = item.get('field_code', candidate.get('field_code'))
    raw = str(candidate.get('raw_field') or '')
    if re.search(r'模拟|试算|假定', raw):
        return '模拟参数保留在原件中'
    if code in ('start_station','end_station') and ('起讫' in raw or str(candidate.get('raw_value')).count('+') > 1):
        return '原文为起止范围，不能当作单个桩号'
    spec = next((f for f in compiled['fields'] if f['code'] == code), None)
    if candidate.get('attribute_mapping_status') == 'not_collectable' or (spec and not spec['selectable']):
        return '附件和外链请单独登记'
    if not spec:
        return '未对应字典字段，保留原文或手动选择属性'
    if spec['repeat_path'] and not item.get('item_key', (candidate.get('raw') or {}).get('item_key')):
        return '请指定重复项对应的设施、部位或记录标识'
    source = candidate.get('source') or {}
    if source.get('kind') != 'document_excerpt' or not source.get('references'):
        return '缺少可核对的原文页码和引句'
    try:
        attribute_contract.normalize_value(spec, item.get('raw_value', candidate.get('raw_value')))
        if checks is not None and any(ref['verification'] != 'native_text_match' for ref in checks.verify(source)):
            return '原页文字不足以核验引句，请打开原页逐项核对'
    except (KeyError, OSError, RuntimeError, ValueError) as exc:
        return str(exc)
    return ''


def _batch_item(paths, item, detail, compiled, candidates, records, checks, actor, reason):
    if not isinstance(item, dict) or bool(item.get('candidate_id')) == bool(item.get('record_id')):
        raise ValueError('每项请指定一个识别候选或一条已采用记录')
    if set(item) - {'candidate_id', 'record_id', 'record_revision', 'raw_value', 'field_code', 'unit', 'item_key', 'part_note'}:
        raise ValueError('批量采用不能更换来源、审核人或事实范围')
    if isinstance(item.get('raw_value'), str) and not item['raw_value'].strip():
        raise ValueError('属性原值不能为空')
    body = {**item, 'actor': actor, 'reason': reason}
    previous = None
    if item.get('candidate_id'):
        c = candidates.get(_text(item['candidate_id'], '候选编号', 250))
        if not c:
            raise AttributeConflict('该候选不属于当前边坡的最新识别资料，请刷新后重试')
        if c['existing_record_id']:
            raise AttributeConflict('该候选已有属性记录，不能重复采用')
        blocker = candidate_blocker(c, compiled, checks=checks, item=item)
        if blocker:
            raise ValueError(blocker)
        body.setdefault('field_code', c['field_code'])
        body.setdefault('item_key', c['item_key'])
        # Legacy time and condition strings may describe report dates or scenarios.
        # Keep them verbatim in candidate_reference, never infer a measured date.
        part = c['reported_scope'].get('scope')
        body['fact_scope'] = c['fact_scope'] or {'subject': {'part_raw': part if isinstance(part, str) else ''}}
    else:
        if 'part_note' in item:
            raise ValueError('只能为识别候选补充部位，已有记录请单独修订')
        previous = records.get(_text(item['record_id'], '属性记录编号', 250))
        if (not previous or not previous['is_effective'] or type(item.get('record_revision')) is not int
                or item['record_revision'] != previous['revision']):
            raise AttributeConflict('仅可修订当前最新且已采用的属性，请核对有无后续修改或待核对内容')
        if previous['collection_kind'] != 'attribute':
            raise ValueError('附件和外链请单独修订')
        if 'raw_value' not in item:
            raise ValueError('请填写修订后的原值')
        problems = _record_issues(paths, previous, detail, checks)
        if problems:
            raise AttributeConflict('；'.join(problems))
        body.update(record_id=previous['record_id'], source=previous['source'],
                    fact_scope=previous['fact_scope'])
        for key in ('field_code', 'item_key', 'unit'):
            body.setdefault(key, previous[key])
        if all(lib.encoded(body[k]) == lib.encoded(previous[k]) for k in ('raw_value', 'item_key', 'unit')):
            raise ValueError('未修改属性值、单位或部位标识，无需重复采用')
    record = _build_record(paths, body, detail, compiled, candidates, records, checks)
    if 'part_note' in item:
        note = _text(item['part_note'], '补充部位', 300)
        subject = record['fact_scope']['subject']
        original = subject['part_raw'] or (part if isinstance(part, str) else '')
        subject['part_raw'] = f'{original}；{note}' if original else note
    if previous:
        record['candidate_reference'] = previous.get('candidate_reference')
        if previous['source']['kind'] == 'field_observation':
            record['source'] = previous['source']  # retain original observer and recorder
    return record


def _check_batch_conflicts(active, proposed):
    replacing = {r['record_id'] for r in proposed}
    grouped = {}
    for row in proposed:
        grouped.setdefault(_record_key(row), []).append(row)
    for row in active:
        if row['record_id'] not in replacing and row['collection_kind'] == 'attribute':
            key = _record_key(row)
            if key in grouped:
                grouped[key].append(row)
    for group in grouped.values():
        if len({lib.encoded([r['raw_value'], r['unit']]) for r in group}) > 1:
            raise AttributeConflict(f"“{group[0]['field_label']}”同一部位和时段存在不同取值或单位，请先核对冲突")
        if len({lib.digest(r['source']) for r in group}) < len(group):
            raise AttributeConflict(f"“{group[0]['field_label']}”已有相同来源和取值，不能重复采用")


def batch_adopt_in_transaction(db, paths, body, detail, *, new_binding=False, checks=None, operation=None):
    """Caller owns BEGIN IMMEDIATE, binding/version checks for new slopes, and commit."""
    if not db.in_transaction:
        raise RuntimeError('批量采用须在已有写入事务内执行')
    slope_id = _text(body.get('slope_id'), '边坡身份', 250)
    actor, reason = _actor(body)
    if body.get('confirmed') is not True:
        raise ValueError('请明确确认已逐项核对属性、来源、部位和时间')
    items = body.get('items')
    if not isinstance(items, list) or not items:
        raise ValueError('请至少选择一项要采用的属性')
    if (detail.get('slope') or {}).get('id') != slope_id:
        raise AttributeConflict('资料与当前边坡不一致')
    entries, reviews = _stored(db, slope_id)
    compiled = attribute_contract.contract(paths)
    if new_binding:
        if entries:
            raise AttributeConflict('此边坡已有属性，请重新核对当前档案')
    elif body.get('version') != _version(detail, entries, reviews, compiled, _legacy(paths, detail)):
        raise AttributeConflict('资料、身份或属性记录已变化，请刷新后再保存')
    candidates = {c['candidate_id']: c for c in _candidates(detail, compiled, entries)}
    decorated = _decorated(entries, reviews)
    records = {r['record_id']: r for r in decorated if r['is_latest']}
    proposed, seen = [], set()
    with nullcontext(checks) if checks is not None else PdfChecks(paths, db=db) as cache:
        for index, item in enumerate(items, 1):
            try:
                row = _batch_item(paths, item, detail, compiled, candidates, records, cache, actor, reason)
                key = (item.get('candidate_id') or item['record_id']).strip()
                if key in seen:
                    raise AttributeConflict('同一项不能重复提交')
                seen.add(key)
                proposed.append(row)
            except ValueError as exc:
                raise type(exc)(f'第 {index} 项：{exc}') from exc
    _check_batch_conflicts([r for r in decorated if r['is_effective']], proposed)
    operation = operation or attribute_journal.operation_id()
    for row in proposed:
        _insert_record(db, row, operation)
        _insert_review(db, row, 'adopt', actor, reason, method='batch')
    return {'slope_id': slope_id, 'adopted_count': len(proposed), 'adopted_ids': [r['record_id'] for r in proposed]}


def batch_adopt(paths, body):
    """Atomically confirm selected candidates or revise adopted values with their audit trail."""
    slope_id = _text(body.get('slope_id'), '边坡身份', 250)
    with lib.database(paths) as db, PdfChecks(paths, db=db) as checks:
        db.execute('BEGIN IMMEDIATE')
        detail = lib.detail(paths, slope_id=slope_id, db=db)
        receipt = batch_adopt_in_transaction(db, paths, body, detail, checks=checks)
        result = _view(paths, detail, *_stored(db, slope_id), attribute_contract.contract(paths), checks)
        return {**attribute_journal.attach(db, result), **receipt}


def append_shared_in_transaction(db, paths, detail, shared, actor, reason, checks):
    """Add explicitly selected report-wide facts. Caller checks version and commits the entire batch."""
    if not db.in_transaction:
        raise RuntimeError('公共信息须在已有写入事务内登记')
    if not isinstance(shared, list):
        raise ValueError('公共信息须逐条选择')
    if not shared:
        return 0
    slope_id = detail['slope']['id']
    compiled = attribute_contract.contract(paths)
    fields = {f['code']: f for f in compiled['fields'] if f['code'] in SHARED_FIELD_CODES}
    occupied = {r['field_code'] for r in _decorated(*_stored(db, slope_id))
                if r['is_effective'] or (r['is_latest'] and r['status'] == 'pending')}
    sources = {b['id']: b for b in detail['sources'] if b['slope_id'] == slope_id and b['versions']}
    proposed = []
    for item in shared:
        if not isinstance(item, dict) or set(item) != {
                'field_code', 'raw_value', 'physical_page', 'quote', 'binding_id', 'snapshot_id'}:
            raise ValueError('公共信息请提供属性原值、归属资料、识别版本、原页和引句')
        code = _text(item['field_code'], '公共属性字段')
        if code not in fields:
            raise ValueError('仅可共用报告中的路线名称和省、市、县区')
        if code in occupied:
            raise AttributeConflict(f"“{fields[code]['label']}”已采用、待核对或重复选择，请单独核对")
        occupied.add(code)
        binding = sources.get(_text(item['binding_id'], '原件归属'))
        if not binding or binding['versions'][0]['id'] != item['snapshot_id']:
            raise AttributeConflict('公共信息须来自本边坡当前关联的最新识别资料')
        value = _text(item['raw_value'], '公共属性原值')
        quote = _text(item['quote'], '原文引句', 20000)
        if re.sub(r'\s+', '', value) not in re.sub(r'\s+', '', quote):
            raise ValueError('公共属性原值须能在原文引句中逐字找到')
        source = {'kind': 'document_excerpt', 'binding_id': binding['id'], 'source_hash': binding['source_hash'],
                  'snapshot_id': item['snapshot_id'], 'physical_page': item['physical_page'], 'quote': quote}
        body = {'actor': actor, 'reason': reason, 'field_code': code, 'raw_value': value,
                'unit': fields[code]['unit'], 'source': source,
                'fact_scope': {'subject': {'part_raw': '报告所列路段'}, 'note': '报告原文中的公共信息'}}
        record = _build_record(paths, body, detail, compiled, {}, {}, checks)
        if record['source']['verification'] != 'native_text_match':
            raise ValueError('无法在原页文字中核验公共信息引句，请单独核对')
        proposed.append(record)
    operation = attribute_journal.operation_id()
    for row in proposed:
        _insert_record(db, row, operation)
        _insert_review(db, row, 'adopt', row['recorded_by'], row['reason'], method='batch')
    return len(proposed)


def adopted_evidence(paths, slope_id, *, detail=None, checks=None, records=None):
    """Optional records index shares this exact read with assessment source checks."""
    current = view(paths, slope_id, detail=detail, checks=checks)
    rows = []
    for record in current['adopted_records']:
        if records is not None:
            records[record['record_id']] = record
        if not record['assessment_eligible']:
            continue
        source = record['source']
        review = record['reviews'][-1]
        # Archive adoption does not establish that a human conducted a professional review.
        assisted = '辅助整理' in review['actor'] or review.get('method') in {'batch', 'save_adopted', 'handle_report'}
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
                   'reported_scope': deepcopy(record['fact_scope']),
                   'review_status': 'archive_adopted' if assisted else 'human_adopted',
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


def validate_frozen(paths, row, *, index=None):
    try:
        if index is None:
            index = {r['evidence_id']: r for r in adopted_evidence(paths, row['slope_id'])}
        actual = index.get(row.get('evidence_id'))
        if not actual:
            return ['属性记录已有修订、未采用或来源已失效，请核对后新建评价版本']
        keys = ('slope_id', 'attribute_record_id', 'attribute_revision', 'attribute_review_revision',
                'source_kind', 'source', 'fact_scope', 'field_code', 'value', 'unit', 'quote')
        if any(actual.get(k) != row.get(k) for k in keys):
            return ['属性记录或核对版本已经变化，请新建评价版本']
        return []
    except (KeyError, OSError, ValueError):
        return ['属性来源或边坡身份不可用，请核对后新建评价版本']
