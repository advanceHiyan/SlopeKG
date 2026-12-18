"""Current, source-bearing attributes shared by recognition and manual entry.

Recognition snapshots stay immutable. Collection, human adoption and use in a
frozen assessment are separate events; a manual edit never overwrites a fact.
"""
from contextlib import ExitStack, nullcontext
from copy import deepcopy
from datetime import date
import re
import unicodedata
import uuid
from urllib.parse import urlsplit

from . import attribute_contract, attribute_journal, slope_library as lib
from . import recognition_cells, slope_subjects
from .fact_scope import normalize_fact_scope
from .recognition_cells import part_key
from .slope_identity import same_scope_since

_REPORT_REASON = '现场人员提交，等待是否采用的决定'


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
    scope = normalize_fact_scope(value or {}, object_id=slope_id)
    owner = scope['subject']
    if owner.get('part_raw') and not part_key(owner['part_raw']):
        scope['scope_kind'] = 'whole'
    return scope


def _stored(db, slope_id):
    rows = [attribute_journal.read(r) for r in db.execute(
        'SELECT * FROM attribute_records WHERE slope_id=? ORDER BY created_at,record_id', (slope_id,))]
    linked = [r for r in rows if r['entry_kind']=='dossier' and r['status']=='adopted'
              and r['fact_scope'].get('related_subjects')]
    if linked:
        groups = attribute_journal.combination_revisions(db,slope_id)
        for row in linked:
            row['combination_revisions'] = groups.get(row['record_id'],{})
    return rows


def _source_rows(detail):
    return [{'binding_id': b['id'], 'subject_id': b.get('subject_id'), 'source_hash': b['source_hash'], 'revision': b['revision'],
             'identity_ready': b['identity_ready'], 'label': b['label'],
             'source_record_id': b['snapshot']['record_id'],
             'snapshot_id': b['snapshot']['id'], 'document': b['snapshot']['document'],
             'pdf_url': b['snapshot']['pdf_url']}
            for b in detail['sources']]


def _archived_figures(detail):
    # A multi-object intake repeats the same catalog on every bound object.
    # Offer each source region once, preferring the verified slope binding.
    options = {}
    for b in sorted(detail['sources'], key=lambda b: (not b['identity_ready'], bool(b.get('subject_id')))):
        snap = b['snapshot']
        for index, asset in enumerate(snap['figures']):
            options.setdefault((snap['id'], index), {
                'binding_id': b['id'], 'snapshot_id': snap['id'], 'index': index,
                'page': asset['page'], 'caption': asset.get('caption', ''), 'kind': asset.get('kind'),
                'document': snap['document'], 'pdf_url': snap['pdf_url'], 'label': b['label'],
                'image_url': asset['image_url'], 'identity_ready': b['identity_ready']})
    return list(options.values())


def _version(detail, entries, compiled):
    return lib.digest([detail['identity']['revision'], detail.get('subjects', []), _source_rows(detail), entries,
                       compiled['structure_hash']])


def identity_values(detail):
    profile = detail['identity']
    a = profile['attributes']
    def station(m):
        if m is None:
            return ''
        km, rest = divmod(m, 1000)
        return f"K{int(km)}+{rest:010.6f}".rstrip('0').rstrip('.')
    return {'route_code': a.get('route_code',''), 'slope_name': profile['name'],
            'slope_code': a.get('external_id',''), 'side': a.get('side',''),
            'start_station': a.get('start_station_raw') or station(a.get('start_station_m')),
            'end_station': a.get('end_station_raw') or station(a.get('end_station_m'))}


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
                self.pages[sha, page] = recognition_cells.NativePage(pdf[page - 1].get_text())
            verification = self.pages[sha, page].verify(quote)
            locator = ref.get('locator','')
            normalized.append({'physical_page': page, 'quote': quote,
                               **({'locator': deepcopy(locator)} if locator else {}),
                               'verification': verification})
        return normalized


def _check_pdf(paths, source, detail, checks=None):
    binding = next((b for b in detail['sources'] if b['id'] == source.get('binding_id')), None)
    if not binding or not binding['identity_ready']:
        raise ValueError('PDF 来源尚未核对归属于本边坡，请先在资料库核对归属')
    if source.get('source_hash') != binding['source_hash']:
        raise ValueError('原件指纹与所选来源不一致')
    snapshot = binding['snapshot']
    if source.get('snapshot_id',snapshot['id']) != snapshot['id'] or source.get('source_record_id',snapshot['record_id'])!=snapshot['record_id']:
        raise AttributeConflict('引用与原始资料记录不一致，请重新选择原件')
    with nullcontext(checks) if checks is not None else PdfChecks(paths) as cache:
        normalized = cache.verify(source)
    return {'kind': 'document_excerpt', 'source_hash': binding['source_hash'],
            'binding_id': binding['id'], 'binding_revision': binding['revision'],
            'snapshot_id':snapshot['id'], 'source_record_id':snapshot['record_id'], 'document':snapshot['document'],
            'references': normalized, **normalized[0]}


def _source(paths, source, detail, actor, checks=None):
    if not isinstance(source, dict):
        raise ValueError('请填写真实的资料来源')
    if source.get('kind') == 'document_excerpt':
        return _check_pdf(paths, source, detail, checks)
    if source.get('kind') == 'manual':
        if set(source)-{'kind','basis','recorded_by'}:
            raise ValueError('人工填写须注明实际依据，不能沿用原件或现场标记')
        return {'kind':'manual', 'basis':_text(source.get('basis'),'人工填写依据'), 'recorded_by':actor}
    if source.get('kind') != 'field_observation':
        raise ValueError('来源类型应为原文资料或人工现场记录')
    if any(source.get(k) for k in ('source_hash', 'binding_id', 'snapshot_id', 'physical_page', 'page', 'references')):
        raise ValueError('人工现场记录不能伪装成 PDF 页码或原件来源')
    observed = _text(source.get('observed_at'), '现场观察日期', 10)
    try:
        if date.fromisoformat(observed).isoformat() != observed or date.fromisoformat(observed) > date.today():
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
        version = binding['snapshot']
        index = ref['index']
        if version['id'] != ref['snapshot_id'] or type(index) is not int or not 0 <= index < len(version['figures']):
            raise ValueError('归档图件来源或编号无效')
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
    if 'combination_revisions' in record:
        revisions = record['combination_revisions']
        current = {s['id']:s['scope_revision'] for s in detail['subjects']}
        if (sorted(revisions) != record['fact_scope']['related_subjects'] or
                any(current.get(k)!=v for k,v in revisions.items())):
            issues.append('组合成员不完整或范围已变化，请核对原文组合依据')
    if record.get('subject_ancestry'):
        current={s['id']:s['scope_revision'] for s in detail['subjects']}
        if any(current.get(key)!=rev for key,rev in record['subject_ancestry'].items()):
            issues.append('局部对象或父对象范围已发生变化，请核对证据')
    linked = {r['id']:r.get('subject_id') for r in detail['sources']}
    for ref in [record['source'], *record.get('supporting_sources', [])]:
        owner = linked.get(ref.get('binding_id'))
        if owner and owner not in record.get('subject_ancestry',{}):
            issues.append('原文依据与当前局部对象的归属不一致')
            break
    for ref in record.get('supporting_sources', []):
        try:
            if _check_pdf(paths, ref, detail, checks)['binding_revision'] != ref['binding_revision']:
                issues.append('补充依据的归属已变化，请核对')
        except (OSError, ValueError, KeyError) as exc:
            issues.append('补充依据不可用：'+str(exc))
    if not same_scope_since(detail['identity'], record.get('identity_revision')):
        issues.append('边坡身份已经修改，请核对属性的适用范围并保存')
    source = record['source']
    if source['kind'] == 'document_excerpt':
        try:
            checked = _check_pdf(paths, source, detail, checks)
            if checked['binding_revision'] != source['binding_revision']:
                issues.append('原件归属已有变更，请重新核对属性来源')
        except (OSError, ValueError, KeyError) as exc:
            issues.append(str(exc))
    elif source.get('verification') == 'uploaded_image':
        if checks is not None and checks.db is not None and not checks.db.execute(
                'SELECT 1 FROM slope_photo_bytes WHERE record_id=?', (record['record_id'],)).fetchone():
            issues.append('上传图片缺失')
    elif source['kind'] == 'reference_registration':
        try:
            verified = _reference_value(paths, record['collection_kind'], record['raw_value'], detail, checks)
            if verified != source.get('verified_assets', []):
                issues.append('归档图件归属或版本已变化，请重新核对引用登记')
        except (OSError, ValueError, KeyError) as exc:
            issues.append(str(exc))
    return issues


def _key_text(raw):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', raw or '')).casefold()


def _position(row):
    """Two reports can describe the same condition. Report date is provenance."""
    scope = row['fact_scope']
    when = scope['observation_time']
    part = scope['subject']['part_raw']
    whole = scope.get('scope_kind')=='whole' or (part and not part_key(part))
    where = row.get('subject_id') or ('@whole' if whole else part_key(part))
    scenario = scope['scenario']
    code = scenario.get('code')
    condition = (code if code and code == recognition_cells.explicit_scenario(scenario['raw'])
                 else _key_text(scenario['raw']))
    moment = (when['precision'], when['start'], when['end']) if when['start'] else _key_text(when['raw'])
    if condition == '现在工况':
        condition = '现状工况'
    return where, moment, scope.get('stage') or 'unknown', condition


def _unit_group(row):
    scope = row['fact_scope']
    return _key_text(scope.get('calculation_unit')), tuple(scope.get('related_subjects',()))


def _record_key(row):
    scope = row['fact_scope']
    q = row.get('normalized_value')
    # A mean and a maximum are different cells. Approximation / inequality
    # change a value within that cell and must be visible on comparison.
    stat = q.get('stat', '') if isinstance(q,dict) else ''
    code = row['field_code']
    # Identical narrative statements can share citations. Independent statements
    # coexist; a table/row number must never manufacture a second scalar.
    statement = ''
    # A block can fail in several ways. With an explicit mode the axes below
    # identify it, so contradictory descriptions of that mode still compete.
    # Without one the description itself distinguishes the reported mechanisms.
    if (row.get('cardinality') == 'many' or code in ('conclusion','remarks','design_note',
            'deformation_signs','rockfall_evidence','protection_engineering.description','maintenance_history.maintenance_content')
            or (code == 'body.failure_mode' and not scope.get('mode'))):
        statement = _key_text(row['normalized_value'])
    position = _position(row)
    key = '' if row.get('subject_id') or code.startswith('stability.') else _key_text(row.get('item_key'))
    axes = [_key_text(scope.get(k)) for k in ('mode','method','symbol','topic','parameter_kind','measure_kind')]
    if code == 'facility_dimensions':
        # Both paths (form and manual input) must agree on synonyms.
        axis = recognition_cells.dimension(axes[4] or axes[5])
        if axis and (not axes[5] or recognition_cells.dimension(axes[5]) == axis):
            axes[4:6] = [axis, '']
    if code == 'material.layer_thickness_m' and row.get('subject_id'):
        # The subject identifies the material. A sublayer/position within
        # that material is an independent axis, even under the same subject.
        part = part_key(scope['subject']['part_raw'])
        if part:
            axes.append(part)
    # Keep keys of unqualified cells stable. Source-local IDs have already
    # been translated to physical owners by the time this key is computed.
    if any(_unit_group(row)):
        axes.append(_unit_group(row))
    # A narrative without a calculation context may have a source heading as
    # its only topic. Never split comparable calculations by a table row id.
    if (code == 'stability.conclusion' and not scope.get('topic') and not scope.get('method')
            and not any(_unit_group(row)) and not scope.get('mode') and not scope['scenario'].get('raw')
            and not scope.get('symbol') and not row.get('subject_id')
            and not scope['subject'].get('part_raw')):
        heading = _key_text(row.get('item_key'))
        if heading and not re.fullmatch(r'(?:[a-z]*|表|行|第)?[\d._-]+(?:项|行|表)?', heading):
            axes[3] = heading
    return lib.digest([code, key, position, scope.get('role') or 'unknown', *axes,
                       scope.get('measurement') or None, stat, statement])


def _check_cells(active, proposed, compiled):
    """Review the final set once, not the order in which the user selected it."""
    replacing = {r['record_id'] for r in proposed}
    if len(replacing) != len(proposed):
        raise AttributeConflict('一次不能给同一项采用多个值')
    final = [r for r in active if r['record_id'] not in replacing] + list(proposed)
    cells, parents = {}, {}
    for row in final:
        if row['collection_kind'] != 'attribute':
            continue
        key = _record_key(row)
        if key in cells:
            raise AttributeConflict(row['field_label']+'在同一对象、部位、时段和工况已有值，请修改原记录或明确不同范围')
        cells[key] = row
        parents.setdefault(row['field_code'], []).append(row)
    fields = {f['code']: f for f in compiled['fields']}
    for child in cells.values():
        for cond in fields[child['field_code']]['conditions']:
            for parent in parents.get(cond['field'], []):
                where, moment, stage, scenario = _position(parent)
                other, time, at_stage, situation = _position(child)
                if ((where and where not in (other,'@whole') and where not in child.get('subject_ancestry',{}))
                        or (moment,stage,scenario) != (time,at_stage,situation)
                        or any(p and p != c for p,c in zip(_unit_group(parent),_unit_group(child)))):
                    continue
                if parent['normalized_value'] not in cond['in']:
                    raise AttributeConflict('同一范围内，'+parent['field_label']+'与'+child['field_label']+'矛盾，请核实原值和适用范围')


def _view(paths, detail, entries, compiled, checks=None):
    decorated = deepcopy(entries)
    adopted = [r for r in decorated if r['status']=='adopted' and r['entry_kind']=='dossier']
    current = {_record_key(r):r for r in adopted if r['collection_kind']=='attribute'}
    field_hashes = {f['code']:f['definition_hash'] for f in compiled['fields']}
    with nullcontext(checks) if checks is not None else PdfChecks(paths) as cache:
        for row in decorated:
            row['issues'] = _record_issues(paths, row, detail, cache)
            if field_hashes.get(row['field_code']) != row['definition_hash']:
                row['issues'].append('该字段的定义已变化，请核对当前值及其适用范围')
    for row in decorated:
        # Match proposals under exactly the same scope and value axes as the eventual write.
        if row['entry_kind']=='field_report' and row['status']=='pending':
            previous = current.get(_record_key(row))
            if previous:
                row['current_record_id'] = previous['record_id']
        row['position_key'] = lib.digest([row.get('subject_id') or _key_text(row['item_key']), _position(row), _unit_group(row)])
        row['admissible'] = row['entry_kind']=='dossier' and row['status']=='adopted' and not row['issues']
        row['assessment_eligible'] = (row['admissible'] and row['collection_kind']=='attribute'
                                      and row['field_code']!='design_note' and row['fact_scope'].get('stage')!='design')
    available = {r['subject_id'] for r in adopted if r['assessment_eligible'] and r.get('subject_id')
                 and not r['fact_scope'].get('related_subjects')}
    for row in adopted:
        missing = set(row['fact_scope'].get('related_subjects',[])) - available
        if missing:
            row['missing_related_subjects'] = sorted(missing)
            row['issues'].append('组合成员缺少可用的已采用资料，仅保留原文记录，不能核实组合')
            row['assessment_eligible'] = False
    return {'slope_id': detail['slope']['id'], 'identity_revision': detail['identity']['revision'],
            'version': _version(detail, entries, compiled),
            'records_version': lib.digest(entries),
            'subjects':detail.get('subjects',[]), 'records': decorated, 'adopted_records': adopted,
            'identity_values': identity_values(detail),
            'sources': _source_rows(detail), 'contract_version': compiled['version'],
            'reference_options': {'archived_figures': _archived_figures(detail)},
            'dictionary_fingerprint': compiled['fingerprint'],
            'summary': {'records': len(decorated), 'pending': sum(r['status'] == 'pending' for r in decorated),
                        'adopted': sum(r['admissible'] for r in adopted),
                        'adopted_attributes': sum(r['admissible'] and r['collection_kind']=='attribute' for r in adopted),
                        'adopted_references': sum(r['admissible'] and r['collection_kind'] != 'attribute' for r in adopted),
                        'blocked': sum(not r['admissible'] for r in adopted)}}


def view(paths, slope_id, *, detail=None, checks=None):
    if detail is None:
        detail = lib.detail(paths, slope_id=slope_id)
    with lib.database(paths) as db:
        entries = _stored(db, slope_id)
        return attribute_journal.attach(db, _view(paths, detail, entries, attribute_contract.contract(paths, db=db), checks))


def _write_state(db, paths, slope_id, version):
    slope_id = _text(slope_id, '边坡身份', 250)
    db.execute('BEGIN IMMEDIATE')
    inputs = lib.DetailInputs(db, paths)
    detail = lib.detail(paths, slope_id=slope_id, db=db, inputs=inputs)
    entries = _stored(db, slope_id)
    if version != _version(detail, entries, inputs.compiled):
        raise AttributeConflict('资料、身份或属性记录已变化，请刷新后再保存')
    return detail, inputs.compiled, entries


def _write_result(db, paths, detail, compiled, checks, row):
    detail['subjects']=slope_subjects.catalog(db,row['slope_id'])
    result = _view(paths, detail, _stored(db, row['slope_id']), compiled, checks)
    attribute_journal.attach(db, result)
    result['record'] = next(r for r in result['records'] if r['record_id'] == row['record_id'])
    return result


def save_adopted(paths, body, *, photo=None):
    """A manual edit always names its own basis and cannot re-classify source material."""
    if body.get('confirmed') is not True or body.get('decision', 'adopt') != 'adopt':
        raise ValueError('请确认已核对原值、依据和适用范围，并同意采用')
    if any(k in body for k in ('candidate_id','candidate_reference','supporting_sources','normalized_value','subject_path')):
        raise ValueError('人工修改只能填写属性及本次依据，采用识别值请从该资料的核对表进入')
    if 'record_revision' in body and not body.get('record_id'):
        raise ValueError('修正属性请指定待修订的原记录')
    with lib.database(paths) as db, PdfChecks(paths, db=db) as checks:
        detail, compiled, rows = _write_state(db, paths, body.get('slope_id'), body.get('version'))
        latest = {r['record_id']: r for r in rows}
        if photo is not None:
            if body.get('record_id') or body.get('field_code')!='photos':
                raise ValueError('单坡上传仅可新增照片')
            if any(r['source'].get('image_sha256') == photo['ref']['image_sha256'] for r in rows):
                raise AttributeConflict('本坡已有相同图片，请查看本坡图件')
        record = _build_record(paths, body, detail, compiled, latest, checks, photo=photo)
        previous = latest.get(record['record_id'])
        if previous:
            if previous['source'].get('verification') == 'uploaded_image':
                raise ValueError('上传原图不能替换，请另行上传')
            if previous['is_field_report'] or previous['status'] != 'adopted':
                raise AttributeConflict('不能覆写原始上报或已撤回的档案值')
            # Keep the original author if we are only fixing a different property of a row.
            if ('recorded_by' in previous['source'] and
                    {**record['source'], 'recorded_by': previous['source']['recorded_by']} == previous['source']):
                record['source'] = previous['source']
            if all(record.get(k) == previous.get(k) for k in ('source','raw_value','unit','item_key','fact_scope','subject_id')):
                for k in ('supporting_sources','candidate_reference'):
                    if k in previous:
                        record[k] = previous[k]
        if record['collection_kind'] != 'attribute' and any(
                r['record_id'] != record['record_id'] and _record_key(r) == _record_key(record)
                and r['raw_value'] == record['raw_value'] for r in rows if r['status'] == 'adopted'):
            raise AttributeConflict('该引用已登记，请直接修订原记录')
        adopt_rows(db, compiled, rows, [record], method='save_adopted')
        if photo is not None:
            # Only original uploads need bytes. Store once in the same transaction.
            db.execute('''CREATE TABLE IF NOT EXISTS slope_photo_bytes(
                record_id TEXT PRIMARY KEY REFERENCES attribute_records(record_id) ON DELETE CASCADE,
                content BLOB NOT NULL)''')
            db.execute('INSERT INTO slope_photo_bytes VALUES (?,?)', (record['record_id'],photo['content']))
        return _write_result(db, paths, detail, compiled, checks, record)


def adopt_rows(db, compiled, rows, proposed, *, method, operation=None):
    for record in proposed:
        slope_subjects.persist(db,record)
    # The final binding is authoritative for both manual edits and recognition.
    # An excerpt about W1 can support a detail under W1, never W2 or the whole slope.
    for record in proposed:
        for source in [record['source'], *record.get('supporting_sources', [])]:
            if source.get('kind') != 'document_excerpt':
                continue
            linked = db.execute('SELECT subject_id FROM bindings WHERE id=? AND slope_id=?',
                                (source['binding_id'],record['slope_id'])).fetchone()
            if linked is None or (linked['subject_id'] and
                    linked['subject_id'] not in record.get('subject_ancestry',{})):
                raise AttributeConflict('资料原文对应其他局部对象，请核实归属和引用依据')
    _check_cells([r for r in rows if r['status']=='adopted' and r['entry_kind']=='dossier'], proposed, compiled)
    for record in proposed:
        approval = _decision(record, 'adopt', record['recorded_by'], record['reason'], method)
        attribute_journal.save(db, record, approval, operation)


def _build_record(paths, body, detail, compiled, records, checks=None, *, photo=None):
    """A single typed write contract for a manual entry and an adopted form cell."""
    slope_id = detail['slope']['id']
    actor, reason = _actor(body)
    spec = next((f for f in compiled['fields'] if f['code'] == body.get('field_code')), None)
    if not spec:
        raise ValueError('请选择属性表内的有效字段')
    if spec['identity']:
        raise ValueError('请在边坡身份中维护该项，避免同一边坡出现两份身份')
    raw_value = deepcopy(body.get('raw_value'))
    unit = body.get('unit', '')
    if not isinstance(unit, str) or len(unit) > 100:
        raise ValueError('单位须为有效长度的原文文字')
    unit = unit.strip()
    if spec['collection_kind'] == 'attribute':
        normalization = attribute_contract.normalize_value(spec, raw_value, unit)
        source = _source(paths, body.get('source'), detail, actor, checks)
        if source['kind'] == 'document_excerpt':
            recognition_cells.check_evidence(spec,raw_value,unit,normalization['normalized_value'],
                                             [r['quote'] for r in source['references']])
        elif source['kind'] == 'field_observation':
            recognition_cells.check_evidence(spec,raw_value,unit,normalization['normalized_value'],
                                             [source['original_description']], observation=True)
    else:
        if unit:
            raise ValueError('附件与外链无需填写单位')
        if photo is not None and spec['collection_kind']=='attachment':
            raw_value = [photo['ref']]
            source = dict(kind='reference_registration', verification='uploaded_image',
                          registrant=actor, registered_at=date.today().isoformat(), recorded_by=actor,
                          basis=reason, **photo['ref'])
        else:
            source = _reference_source(paths, body.get('source'), detail, actor, spec['collection_kind'], raw_value, checks)
        normalization = {'normalized_value': deepcopy(raw_value), 'normalization_status': 'reference_only'}
    raw_scope = body.get('fact_scope')
    if spec['code']=='design_note' and isinstance(raw_scope or {},dict):
        raw_scope={**(raw_scope or {}),'stage':'design','role':'design'}
    fact_scope = _scope(raw_scope, slope_id)
    recognition_cells.check_scope(spec['code'], fact_scope)
    if fact_scope.get('related_subjects') or fact_scope.get('calculation_unit'):
        labels = []
        if not body.get('candidate_reference'):
            subjects = {s['id']:s['label'] for s in detail['subjects']}
            for sid in fact_scope.get('related_subjects',[]):
                if sid not in subjects:
                    raise ValueError('组合成员必须属于本坡')
                labels.append(subjects[sid])
        if source['kind'] not in ('document_excerpt','field_observation'):
            raise ValueError('计算单元和组合成员须有原文或现场记录')
        quotes = ([r['quote'] for r in source['references']] if source['kind']=='document_excerpt'
                  else [source['original_description']])
        recognition_cells.check_scope_quotes(fact_scope, quotes, labels)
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
    if spec['repeat_path'] and not item_key and not body.get('subject_id'):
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
    if item_key and not spec['repeat_path'] and not (previous and previous['item_key'] == item_key):
        raise ValueError('该字段无需重复项标识，请在证据范围中填写适用部位、阶段和时间')
    record = {'record_id': previous['record_id'] if previous else 'attribute_' + uuid.uuid4().hex,
              'revision': previous['revision'] + 1 if previous else 1, 'slope_id': slope_id,
              'identity_revision': detail['identity']['revision'], 'field_code': spec['code'],
              'collection_kind': spec['collection_kind'], 'entry_kind': 'dossier',
              'field_label': spec['label_path'], 'raw_value': raw_value, **normalization,
              'unit': unit,
              'item_key': item_key, 'source': source, 'fact_scope': fact_scope,
              'recorded_by': actor, 'reason': reason, 'created_at': lib.now(),
              'dictionary_version': compiled['dictionary_version'], 'dictionary_fingerprint': compiled['fingerprint'],
              'definition_hash': spec['definition_hash'], 'identity_signature': detail['identity']['scope_revision']}
    slope_subjects.prepare(body,record,spec,detail,previous)
    if record.get('subject_id') in fact_scope.get('related_subjects',[]):
        raise ValueError('组合成员不能包含事实主体自身')
    return record


def submit_report(paths, slope_id, body):
    """Validate a field proposal against the same schema; only a reviewer creates a current value."""
    observed = body.get('observed_at')
    try:
        if date.fromisoformat(observed) > date.today():
            raise ValueError()
    except (ValueError, TypeError):
        raise ValueError('请填写有效的观察日期，不能晚于今天') from None
    part = _text(body.get('part'), '观察位置', 200)
    actor, note = body.get('observer'), body.get('description')
    with lib.database(paths) as db, PdfChecks(paths, db=db) as checks:
        detail, compiled, _ = _write_state(db, paths, slope_id, body.get('version'))
        code=body.get('field_code','remarks')
        spec=next((f for f in compiled['fields'] if f['code']==code),None)
        if not spec or spec['identity'] or spec['collection_kind']!='attribute' or code=='design_note':
            raise ValueError('请选择可现场调查的档案属性')
        scope=deepcopy(body.get('fact_scope') or {})
        if not isinstance(scope,dict):
            raise ValueError('请确认上报的调查范围')
        scope['subject']={'part_raw':part}
        row = _build_record(paths, {
            'actor': actor, 'reason': _REPORT_REASON, 'field_code': code,
            'item_key':body.get('item_key',''), 'subject_id':body.get('subject_id'),
            'raw_value':body.get('raw_value',note if code=='remarks' else None),'unit':body.get('unit',''),
            'source': {'kind': 'field_observation', 'observer': actor,
                       'observed_at': observed, 'original_description': note},
            'fact_scope': scope,
        }, detail, compiled, {}, checks)
        row['entry_kind'] = 'field_report'
        slope_subjects.persist(db,row)
        attribute_journal.save(db, row, None)
        return _write_result(db, paths, detail, compiled, checks, row)


def handle_report(paths, body):
    actor, reason = _actor(body)
    if body.get('confirmed') is not True or body.get('decision') not in ('adopt', 'reject'):
        raise ValueError('请确认处理意见，选择收入档案或不采用这条现场上报')
    with lib.database(paths) as db, PdfChecks(paths, db=db) as checks:
        detail, compiled, records = _write_state(db, paths, body.get('slope_id'), body.get('version'))
        row = next((r for r in records if r['record_id'] == body.get('record_id')), None)
        if (not row or type(body.get('record_revision')) is not int or row['revision'] != body['record_revision']
                or row['status'] != 'pending' or not row['is_field_report']):
            raise AttributeConflict('只能处理本处边坡最新且尚未处理的现场上报，请刷新核对')
        if body['decision'] == 'adopt':
            problems = _record_issues(paths, row, detail, checks)
            if problems:
                raise AttributeConflict('；'.join(problems))
        approval = _decision(row, body['decision'], actor, reason, 'handle_report')
        target=row
        if body['decision']=='adopt':
            target={k:deepcopy(v) for k,v in row.items() if k not in ('review','status','is_field_report')}
            target.update(record_id='attribute_'+uuid.uuid4().hex, entry_kind='dossier',
                          created_at=lib.now(), recorded_by=actor, reason=reason, report_id=row['record_id'])
            existing=next((r for r in records if r['entry_kind']=='dossier' and r['status']=='adopted'
                           and _record_key(r)==_record_key(target)), None)
            if existing:
                if (body.get('replace_record_id')!=existing['record_id'] or
                        type(body.get('replace_revision')) is not int or
                        body.get('replace_revision')!=existing['revision']):
                    raise AttributeConflict('此范围已有采用值，请先核实当前记录并明确替换')
                target.update(record_id=existing['record_id'],revision=existing['revision']+1)
            elif 'replace_record_id' in body or 'replace_revision' in body:
                raise AttributeConflict('待替换值已变化，请重新核对原上报和当前值')
            adopt_rows(db,compiled,records,[target],method='handle_report')
            approval.update(target_record_id=target['record_id'],target_revision=target['revision'])
        attribute_journal.decide_report(db, row, approval)
        result=_write_result(db, paths, detail, compiled, checks, target)
        result['report_record']=next(r for r in result['records'] if r['record_id']==row['record_id'])
        return result


def _decision(row, decision, actor, reason, method):
    return {'record_id': row['record_id'], 'record_revision': row['revision'],
            'decision': decision, 'actor': actor, 'reason': reason, 'at': lib.now(),
            'method': method, 'professional_acceptance': False}


def adopted_evidence(paths, slope_id, *, detail=None, checks=None, records=None):
    """One assessment input per current cell. Extra citations never multiply a measurement."""
    current = view(paths, slope_id, detail=detail, checks=checks)
    rows = []
    for record in current['adopted_records']:
        if records is not None:
            records[record['record_id']] = record
        if not record['assessment_eligible']:
            continue
        source = record['source']
        quote = source.get('quote') or source.get('original_description') or source.get('basis')
        row = {'evidence_id': f"attr_{record['record_id']}",
               'attribute_record_id': record['record_id'], 'attribute_revision': record['revision'],
               'slope_id': slope_id, 'subject_id':record.get('subject_id'),
               'subject_scope_revision':record.get('subject_scope_revision'),
               'subject_ancestry':deepcopy(record.get('subject_ancestry',{})), 'source_kind': source['kind'], 'source': deepcopy(source),
               'supporting_sources': deepcopy(record.get('supporting_sources', [])),
               'field': record['field_label'], 'field_code': record['field_code'],
               'value': deepcopy(record['raw_value']), 'unit': record['unit'],
               'normalized_value': deepcopy(record['normalized_value']), 'item_key': record['item_key'],
               'quote': quote, 'fact_scope': deepcopy(record['fact_scope']),
               'reported_scope': deepcopy(record['fact_scope']), 'review_status': 'archive_adopted',
               'review': deepcopy(record['review']), 'recorded_by': record['recorded_by'],
               'identity_ready': True, 'admissible': True, 'issues': []}
        if source['kind'] == 'document_excerpt':
            row.update(source_hash=source['source_hash'], binding_id=source['binding_id'],
                       revision=source['binding_revision'], snapshot_id=source['snapshot_id'],
                       page=source['physical_page'], document=source['document'],
                       pdf_url='/api/slope-library/source?source=' + source['source_hash'],
                       image_url=f"/api/slope-library/page?source={source['source_hash']}&page={source['physical_page']}")
        elif source['kind'] == 'field_observation':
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
            return ['属性记录已有修订、未采用或来源已失效，请核对后重新评价']
        keys = ('slope_id','subject_id','subject_scope_revision','subject_ancestry',
                'attribute_record_id', 'item_key', 'normalized_value',
                'source_kind', 'source', 'fact_scope', 'field_code', 'value', 'unit', 'quote')
        if any(actual.get(k) != row.get(k) for k in keys):
            return ['采用值、依据或适用范围已变化，请重新评价']
        return []
    except (KeyError, OSError, ValueError):
        return ['属性来源或边坡身份不可用，请核对后重新评价']


def _revise_source(db, row, actor, reason, operation, *, withdrawal=False):
    row.update(revision=row['revision']+1, recorded_by=actor, reason=reason, created_at=lib.now())
    decision=_decision(row, 'withdraw' if withdrawal else 'adopt', actor, reason, 'correct_binding')
    attribute_journal.save(db,row,decision,operation)


def detach(db, paths, slope_id, binding_ids, actor, reason, operation):
    """Remove evidence from this slope only. Never transfer an adopted value to a new owner."""
    detail=lib.detail(paths,slope_id=slope_id,db=db,compact=True)
    with PdfChecks(paths,db=db) as checks:
        for row in _stored(db,slope_id):
            if row['entry_kind']!='dossier' or row['status']!='adopted':
                continue
            source=row['source']
            support=row.get('supporting_sources',[])
            keep=[s for s in support if s.get('binding_id') not in binding_ids]
            archive_refs=source.get('verified_assets',[])
            if any(ref.get('binding_id') in binding_ids for ref in archive_refs):
                _revise_source(db,row,actor,reason,operation,withdrawal=True)
            elif source.get('binding_id') in binding_ids:
                replacement=None
                for item in keep:
                    try:
                        checked=_check_pdf(paths,item,detail,checks)
                    except (OSError,KeyError,ValueError):
                        continue
                    if item['binding_revision']==checked['binding_revision']:
                        replacement=item
                        break
                if replacement is None:
                    _revise_source(db,row,actor,reason,operation,withdrawal=True)
                    continue
                row['source']=checked
                row['candidate_reference']={k:replacement[k] for k in ('candidate_id','binding_id','snapshot_id','fact_index')
                                            if k in replacement}
                keep.remove(replacement)
                row['supporting_sources']=keep
                _revise_source(db,row,actor,reason,operation)
            elif len(keep)!=len(support):
                row['supporting_sources']=keep
                _revise_source(db,row,actor,reason,operation)


def amend(paths,body):
    """Correct an explicit target under the same optimistic lock used by manual edits."""
    actor,reason=_actor(body)
    if body.get('confirmed') is not True:
        raise ValueError('请先核对本次更正的目标、范围和影响')
    slope_id=body.get('slope_id')
    with lib.database(paths) as db, PdfChecks(paths,db=db) as checks:
        detail,compiled,rows=_write_state(db,paths,slope_id,body.get('version'))
        action=body['operation']
        if action=='withdraw':
            old=next((r for r in rows if r['record_id']==body.get('record_id')),None)
            if (not old or old['entry_kind']!='dossier' or old['status']!='adopted' or
                    type(body.get('record_revision'))!=int or old['revision']!=body['record_revision']):
                raise AttributeConflict('请重新核对需要撤回的现值及其修订号')
            _revise_source(db,old,actor,reason,attribute_journal.operation_id(),withdrawal=True)
        elif action=='release':
            root=next((s for s in detail['sources'] if s['id']==s['group_id']==body.get('binding_id')),None)
            if not root:
                raise AttributeConflict('来源工点的归属已变化，请刷新后重试')
            members={s['id']:s['revision'] for s in detail['sources'] if s['group_id']==root['id']}
            lib.bind_in_transaction(db,paths,{'binding_id':root['id'],'revision':root['revision'],
                'related_revisions':members,'include_related':True,'confirmed':True,'release':True,
                'actor':actor,'reason':reason})
        elif action=='update_subject':
            slope_subjects.revise(db,slope_id,body,actor,reason)
        else:
            raise ValueError('不支持的更正操作')
        state=lib.detail(paths,db=db,slope_id=slope_id,compact=True)
        return attribute_journal.attach(db,_view(paths,state,_stored(db,slope_id),compiled,checks))
