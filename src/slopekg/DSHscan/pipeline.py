"""智能识别编排：准备原页 → 启动受控 SDK → 收集并校验交付 → 保存任务。

从 AgentPipeline.run 阅读执行顺序；_prepare 构造只读资料，validate_outputs
检查文件结构、对象归属与证据引用。结构校验不证明语义正确或工程判断有效。
模型阅读策略在 prompts.py，SDK 工具在 scripts/agent_sdk/；入库由上层
slopekg.pipeline.DemoPipeline 处理，识别结果仅交给资料库核对。
"""
from __future__ import annotations

from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
import uuid
from collections import Counter

from .gateway import AgentGateway, dump, utc_now
from .prompts import DELIVERY_REPAIR, SYSTEM, TASK
from .settings import AgentSettings, VERSION
from .trace import live_trace, read_sdk_stdout
from . import cache as agent_cache
from . import checkpoints, form_audit
from ..models.model_client import ModelProfile, ModelError


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def model_scope(manifest):
    """Keep the host's sheet index out of SDK inputs, citations and coverage."""
    documents = []
    for doc in manifest['documents']:
        sheets = doc.get('local_sheets', {})
        if not sheets:
            documents.append(doc)
            continue
        entry = dict(doc)
        entry.pop('local_sheets')
        entry['selected_physical_pages'] = [p for p in doc['selected_physical_pages'] if p not in sheets]
        documents.append(entry)
    return {**manifest, 'documents': documents}


def include_sheets(coverage, documents):
    if not any(d.get('selection', {}).get('archived_sheet_pages') for d in documents):
        return coverage
    pages = list(coverage['pages'])
    for doc in documents:
        pages.extend({'document_id': doc['id'], 'physical_page': page, 'status': 'archived_figure',
                      'image_viewed': False, 'reading_mode': 'local_archive', 'remaining': []}
                     for page in doc.get('selection', {}).get('archived_sheet_pages', []))
    order = {d['id']: i for i, d in enumerate(documents)}
    pages.sort(key=lambda p: (order.get(p.get('document_id'), -1) if isinstance(p.get('document_id'), str) else -1,
                              p['physical_page'] if type(p.get('physical_page')) is int else -1))
    return {**coverage, 'pages': pages}


def selection_matches(doc, entry):
    selection = doc.get('selection', {})
    pages = selection.get('selected_pages') or []
    archived = selection.get('archived_sheet_pages', [])
    archived_set = set(archived)
    return (bool(pages) and entry.get('original_source_sha256') == doc.get('source_sha256')
            and len(archived) == len(archived_set) and archived_set <= set(pages)
            and entry.get('selected_physical_pages') == [p for p in pages if p not in archived_set])


def _check_cell(f, spec, objects, evidence, auxiliary):
    """Produce actionable diagnostics while the model can still check the original."""
    from ..library.recognition_cells import cell
    from ..library.source_groups import slope_kind
    for key in form_audit.CELL_KEYS:
        if not isinstance(f.get(key),str):
            raise ValueError(key+' 必须为字符串')
    status = f['attribute_mapping_status']
    if status == 'source':
        return
    if status == 'gap':
        if not isinstance(f.get('gap_reason'),str) or not f['gap_reason'].strip():
            raise ValueError('表中确无相应属性或选项时须附 gap_reason，已有字段请直接填表')
        return
    if not spec or status != 'mapped':
        raise ValueError('缺少有效 field_code，按属性表填写完整编码，纯资料用 @source，确实缺栏用 @gap 并附原因')
    source = obj = objects[f['object']]
    while obj and not slope_kind(obj.get('type')):
        if obj.get('validation_errors'):
            raise ValueError('上级对象尚未通过归属检查，先核对对象链')
        obj = objects.get(obj.get('parent_object'))
    if not obj:
        raise ValueError('属性必须归到 type=slope 的实际工程边坡或它的子对象，检查 parent_object 链')
    if f['status'] != 'ok':
        return  # An actual uncertainty remains explicit and cannot be offered for adoption.
    if f.get('scope_kind') == 'whole' and source['id'] != obj['id']:
        raise ValueError('局部对象上的事实不能标为整坡。请核实所属对象和 scope_kind')
    value = cell(f,spec,slope_id=obj['id'],kind=source.get('type'),quotes=[r['quote'] for r in evidence])
    scenario = value['fact_scope']['scenario']
    if scenario['status'] == 'known' and f.get('scenario') and not scenario['code']:
        f['original_scenario'], f['scenario'] = f['scenario'], ''
    for e in evidence:
        page = e['physical_page']
        text = auxiliary(f['document_id'],page)
        if text and len(text.text)>=20 and not text.matches(e['quote']):
            raise ValueError(f'第{page}页引文未在原页文字定位，quote 只放逐字原文，表名、行列说明放 locator，'
                             '分散的表格单元格可用多段 evidence，转写确有差异时保留原值和不确定原因')


def validate_outputs(workspace, manifest, tool_calls=()):
    """Retain readable records, while independently checking structural admission.

    A missing report must not erase facts. ``usable_facts`` only means that the
    individual record passed structural checks; the run still needs every
    deliverable, a successful SDK completion and human source review.
    """
    workspace = Path(workspace)
    errors, diagnostics = [], []

    def issue(message, artifact, *, code='invalid_artifact', row=None, **location):
        errors.append(message)
        diagnostic = {'artifact': artifact, 'code': code, 'message': message, **location}
        if row is not None:
            row.setdefault('validation_errors', []).append(message)
            diagnostic['record_id'] = row.get('id')
        diagnostics.append(diagnostic)

    def read_json(name, default):
        try:
            return load(workspace/'outputs'/name)
        except (OSError, UnicodeError, ValueError) as exc:
            issue('Missing or malformed deliverable: '+name+': '+str(exc), name, code='unreadable_artifact')
            return default

    facts = []
    try:
        lines = (workspace/'outputs/facts.jsonl').read_bytes().splitlines()
        for number, line in enumerate(lines, 1):
            if not line.strip(): continue
            try:
                fact = json.loads(line.decode('utf-8-sig'))
                if not isinstance(fact, dict): raise ValueError('Expected a fact object')
            except (UnicodeError, ValueError) as exc:
                issue('Invalid fact line '+str(number)+': '+str(exc), 'facts.jsonl',
                      code='invalid_record', line=number)
                continue
            facts.append({**fact, 'validation_errors': [], 'source_line': number})
    except OSError as exc:
        issue('Missing or malformed deliverable: facts.jsonl: '+str(exc), 'facts.jsonl', code='unreadable_artifact')
    obj = read_json('objects.json', [])
    objects = obj.get('objects') if isinstance(obj, dict) else obj
    if not isinstance(objects, list):
        issue('Invalid objects root', 'objects.json'); objects = []
    retained_objects = []
    for index, obj in enumerate(objects):
        if not isinstance(obj, dict):
            issue('Invalid object record: '+str(index), 'objects.json', code='invalid_record', item_index=index)
        else:
            retained_objects.append({**obj, 'validation_errors': []})
    objects = retained_objects
    coverage = read_json('coverage.json', {})
    if not isinstance(coverage, dict) or not isinstance(coverage.get('pages'), list):
        issue('Invalid coverage root', 'coverage.json'); coverage = {'pages': []}
    pages = []
    for index, page in enumerate(coverage['pages']):
        if not isinstance(page, dict):
            issue('Invalid coverage record: '+str(index), 'coverage.json', code='invalid_record', item_index=index)
        else: pages.append(page)
    coverage = {**coverage, 'pages': pages}
    try:
        report = (workspace/'outputs/report.md').read_text(encoding='utf-8-sig')
        if not report.strip(): issue('Empty report', 'report.md')
    except (OSError, UnicodeError) as exc:
        report = ''
        issue('Missing or malformed deliverable: report.md: '+str(exc), 'report.md', code='unreadable_artifact')

    expected = {(d['document_id'], p) for d in model_scope(manifest)['documents'] for p in d['selected_physical_pages']}
    ids = Counter(o['id'] for o in objects if isinstance(o.get('id'), str) and o['id'])
    fact_ids = Counter(f['id'] for f in facts if isinstance(f.get('id'), str) and f['id'])
    library_workflow = manifest.get('workflow') == 'recognition_to_library'
    attribute_contract = None
    contract_path = workspace / 'attribute-contract.json'
    if contract_path.is_file():
        try:
            attribute_contract = load(contract_path)
            if manifest.get('attribute_contract_sha256') != sha(contract_path):
                raise ValueError('Attribute contract fingerprint mismatch')
            if (not isinstance(attribute_contract, dict) or not isinstance(attribute_contract.get('fields'), list)
                    or any(not isinstance(f, dict) or not isinstance(f.get('code'), str)
                           or type(f.get('selectable')) is not bool for f in attribute_contract['fields'])):
                raise ValueError('Invalid attribute field descriptions')
        except (OSError, ValueError, TypeError) as exc:
            attribute_contract = None
            issue('Invalid attribute contract: ' + str(exc), '../attribute-contract.json')
    if manifest.get('attribute_dictionary_sha256'):
        try:
            if sha(workspace/'attribute-dictionary.txt') != manifest['attribute_dictionary_sha256']:
                raise ValueError('Attribute dictionary prompt fingerprint mismatch')
            if expected and (missing := form_audit.dictionary_read(workspace, tool_calls)):
                issue(f'请从第 {missing} 行起继续 read_text 读取 attribute-dictionary.txt，核对遗漏的字段说明',
                      'tool_calls.jsonl', code='unread_dictionary')
        except (OSError, ValueError) as exc:
            issue('Invalid attribute dictionary prompt: '+str(exc), '../attribute-dictionary.txt')
    if library_workflow and not attribute_contract:
        issue('本次任务缺少完整的边坡属性表', '../attribute-contract.json')
    specs = {f['code']:f for f in (attribute_contract or {}).get('fields',[])}
    native = {(d['document_id'],f['physical_page']):f['path'] for d in manifest['documents']
              for f in d['files'] if f['kind']=='native_text_auxiliary_not_ground_truth'}
    texts = {}
    def auxiliary(doc,page):
        from ..library.recognition_cells import NativePage
        key = doc,page
        if key not in native:
            return ''
        if key not in texts:
            path = (workspace/native[key]).resolve()
            if not path.is_relative_to((workspace/'inputs').resolve()):
                raise ValueError('原页辅助文字必须在本任务输入目录中')
            texts[key] = NativePage(path.read_text(encoding='utf-8-sig'))
        return texts[key]
    if not objects and not library_workflow: issue('Missing or duplicate object IDs', 'objects.json')
    if not facts and not library_workflow: issue('Missing or duplicate fact IDs', 'facts.jsonl')
    known = {key for key, count in ids.items() if count == 1}
    by_id = {o['id']: o for o in objects if isinstance(o.get('id'), str) and o['id'] in known}
    docs = {d['document_id'] for d in manifest['documents']}
    valid_ref = lambda ref: isinstance(ref,str) and ref in known
    shape = form_audit.DELIVERY_SHAPE
    required = set(shape['facts'] if attribute_contract else form_audit.FACT_KEYS)
    for obj in objects:
        if not valid_ref(obj.get('id')):
            issue('Missing or duplicate object ID: '+str(obj.get('id')), 'objects.json',
                  code='invalid_object_id', row=obj)
        if not isinstance(obj.get('document_id'),str) or obj['document_id'] not in docs or (obj.get('parent_object') and not valid_ref(obj['parent_object'])):
            issue('Invalid object document/parent: '+str(obj.get('id')), 'objects.json', row=obj)
        elif valid_ref(obj.get('parent_object')) and by_id[obj['parent_object']].get('document_id') != obj['document_id']:
            issue('Parent belongs to another document: '+str(obj.get('id')), 'objects.json', row=obj)
        chain, current = set(), obj.get('id')
        while valid_ref(current):
            if current in chain:
                issue('Object parent cycle: '+str(obj.get('id')), 'objects.json', code='object_parent_cycle', row=obj)
                break
            chain.add(current); current = by_id[current].get('parent_object')
        relations = obj.get('relations', [])
        if not isinstance(relations,list):
            issue('Invalid relation list: '+str(obj.get('id')), 'objects.json', row=obj); relations=[]
        for relation in relations:
            target = relation.get('target') if isinstance(relation, dict) else None
            if not valid_ref(target): issue('Invalid relation target: '+str(obj.get('id')), 'objects.json', row=obj)
            elif by_id[target].get('document_id') != obj.get('document_id'):
                issue('对象关系不可跨原件引用: '+str(obj.get('id')), 'objects.json', row=obj)
        if manifest.get('attribute_contract') and not obj['validation_errors']:
            try:
                form_audit.check_worksite(obj, expected)
            except ValueError as exc:
                issue(str(exc)+': '+obj['id'], 'objects.json', code='object_source', row=obj)
        obj['validation_status'] = 'quarantined' if obj['validation_errors'] else 'valid'
    supported = set()
    for f in facts:
        def fact_issue(message, code='invalid_fact'):
            issue(message, 'facts.jsonl', code=code, row=f, line=f['source_line'])
        if attribute_contract is not None:
            from ..library.attribute_contract import recognition_metadata
            try:
                f.update(recognition_metadata(f, attribute_contract))
            except (TypeError, ValueError):
                fact_issue('字段元数据格式有误: '+str(f.get('id')), 'invalid_metadata')
        if not isinstance(f.get('id'), str) or not f['id'] or fact_ids[f['id']] != 1:
            fact_issue('Missing or duplicate fact ID: '+str(f.get('id')), 'invalid_fact_id')
        if missing := required-set(f):
            fact_issue(f"Missing fact fields: {f.get('id') or 'line '+str(f['source_line'])} 缺少 "+', '.join(sorted(missing)))
        if not isinstance(f.get('document_id'), str) or f['document_id'] not in docs:
            fact_issue('Unknown fact document: '+str(f.get('id')), 'unknown_fact_document')
        if not valid_ref(f.get('object')) or (f.get('parent_object') and not valid_ref(f['parent_object'])):
            fact_issue('Unknown fact object: '+str(f.get('id')), 'unknown_fact_object')
        elif by_id[f['object']].get('document_id') != f.get('document_id'):
            fact_issue('Fact/object document mismatch: '+str(f.get('id')), 'fact_object_document_mismatch')
        elif attribute_contract and (f.get('parent_object') or '') != (by_id[f['object']].get('parent_object') or ''):
            fact_issue('parent_object 必须与所属对象在 objects.json 中的父对象一致: '+str(f.get('id')), 'fact_parent_mismatch')
        if valid_ref(f.get('object')) and by_id[f['object']]['validation_errors']:
            fact_issue('Invalid referenced object: '+str(f.get('id')), 'invalid_referenced_object')
        if f.get('parent_object') and f.get('parent_object') == f.get('object'):
            fact_issue('Fact cannot be its own parent: '+str(f.get('id')), 'fact_self_parent')
        evidence = f.get('evidence')
        evidence = evidence if isinstance(evidence, list) else [evidence]
        if not evidence or any(not isinstance(e, dict) or not isinstance(f.get('document_id'),str)
                or type(e.get('physical_page')) is not int or (f.get('document_id'), e.get('physical_page')) not in expected
                or any(not isinstance(e.get(k),str) or not e[k].strip() for k in ('quote','locator')) for e in evidence):
            fact_issue('Invalid evidence: '+str(f.get('id')), 'invalid_evidence')
        elif any(e.get('document_id', f['document_id']) != f['document_id'] for e in evidence):
            fact_issue('Fact/evidence document mismatch: '+str(f.get('id')), 'fact_evidence_document_mismatch')
        else:
            supported.update((f['document_id'], e['physical_page']) for e in evidence)
        if 'status' in f and f['status'] not in shape['statuses']:
            fact_issue('Unknown model status: '+str(f.get('id'))+'，限 '+ '/'.join(shape['statuses']))
        if 'role' in f and f['role'] not in shape['roles']:
            fact_issue('Unknown fact role: '+str(f.get('id'))+'，限 '+ '/'.join(shape['roles']))
        elif library_workflow and f.get('role') == 'figure':
            fact_issue('Figure content must be archived, not extracted as facts: '+str(f.get('id')))
        if attribute_contract and not f['validation_errors']:
            try:
                _check_cell(f,specs.get(f.get('attribute_code')),by_id,evidence,auxiliary)
            except (KeyError,ValueError,TypeError,OSError) as exc:
                fact_issue('填表校验，'+str(exc)+': '+str(f['id']), 'form_cell')
        f['validation_status'] = 'quarantined' if f['validation_errors'] else 'valid'
    site_review = form_audit.review(by_id, facts, specs, issue) if attribute_contract else []
    valid_pages = []
    for index, page in enumerate(pages):
        if not isinstance(page.get('document_id'), str) or type(page.get('physical_page')) is not int:
            issue('Invalid coverage page identity', 'coverage.json', item_index=index)
        else: valid_pages.append(page)
    seen = {(p['document_id'], p['physical_page']) for p in valid_pages}
    if seen != expected or len(coverage.get('pages', [])) != len(expected):
        issue('Coverage must list every selected page exactly once', 'coverage.json')
    strict = bool(checkpoints.load(workspace.parent/'control/protocol.json',{}).get('checkpoint_contract'))
    text_mode = manifest.get('reading_mode') == 'ocr'
    if strict:
        # A local tool result alone cannot prove that a model saw the page.
        delivered, _ = checkpoints.observations(workspace,manifest,tool_calls)
        current = set(delivered)
    else:
        # Legacy runs have no per-image receipts. Keep their original audit
        # readable, without making them eligible to skip pages on resume.
        tool = 'read_page' if text_mode else 'view_image'
        viewed = {(workspace/r['args']['path']).resolve() for r in tool_calls
                  if isinstance(r, dict) and r.get('tool') == tool and r.get('status') == 'ok'
                  and isinstance(r.get('args'), dict) and isinstance(r['args'].get('path'), str)
                  and (not text_mode or (r.get('reading_mode') == 'ocr' and r.get('full_page') is True))}
        current = {(d['document_id'], f['physical_page']) for d in manifest['documents'] for f in d['files']
                   if f['kind'] == 'source_page_image' and (workspace/f['path']).resolve() in viewed}
    for p in coverage.get('pages', []):
        if text_mode and (p.get('image_viewed') is not False or p.get('reading_mode') != 'ocr'):
            issue('纯文本任务必须标明 OCR 阅读，不能声明看过原图', 'coverage.json')
        if p.get('status') != 'complete' or p.get('remaining') or p.get('pending_relations'):
            issue('Declared incomplete page: '+str((p.get('document_id'),p.get('physical_page'))), 'coverage.json')
    figures = []
    if library_workflow:
        from ..recognition.recognition_scope import figure
        try:
            archive = load(workspace/'outputs/figures.json')
            if not isinstance(archive, dict) or not isinstance(archive.get('figures'), list):
                raise ValueError('Expected figures array')
        except (OSError, ValueError, KeyError, TypeError) as exc:
            issue('Invalid figure archive: '+str(exc), 'figures.json')
        else:
            for index, item in enumerate(archive['figures']):
                try:
                    if (not isinstance(item, dict) or not isinstance(item.get('document_id'), str)
                            or type(item.get('page')) is not int
                            or (item['document_id'], item['page']) not in expected):
                        raise ValueError('Figure outside selected source pages')
                    figures.append({**figure(item['page'], item['bbox'], caption=item.get('caption', ''),
                                             kind=item.get('kind', 'figure')), 'document_id': item['document_id']})
                except (ValueError, KeyError, TypeError) as exc:
                    issue('Invalid figure archive: '+str(exc), 'figures.json', item_index=index)
    if manifest.get('attribute_contract'):
        supported.update((figure['document_id'], figure['page']) for figure in figures)
        for page in valid_pages:
            key = page['document_id'], page['physical_page']
            if (key in expected and key not in supported and page.get('status') == 'complete'
                    and not str(page.get('no_facts_reason') or '').strip()):
                issue(f'{key} 声明完成却没有有效事实或图件。请核对漏项，确无可提内容的页说明 no_facts_reason',
                      'coverage.json', code='unexplained_page')
    checked = {'errors': errors, 'facts': facts, 'objects': objects, 'coverage': coverage, 'figures': figures,
            'site_review': site_review,
            'diagnostics': diagnostics, 'usable_facts': [f for f in facts if f['validation_status'] == 'valid'],
            'actual_image_pages': 0 if text_mode else len(current),
            'actual_ocr_pages': len(current) if text_mode else 0, 'report': report}
    carried = {}
    if strict and expected-current:
        carried,_ = checkpoints.verified_pages(workspace,manifest,checked,tool_calls)
    checked['inherited_pages'] = len(set(carried)-current)
    missing_images = expected-current-set(carried)
    if missing_images: issue(('Original pages not transcribed by OCR: ' if text_mode else 'Original page images not actually viewed: ')+str(sorted(missing_images)), 'tool_calls.jsonl')
    return checked


class AgentPipeline:
    def __init__(self, paths, model_profile, *, settings=None, output_dir=None, progress_callback=None):
        self.paths = paths
        self.profile = ModelProfile.load(Path(model_profile))
        self.settings = settings or AgentSettings()
        self.output_dir = Path(output_dir or paths.output_dir/'agent-recognition').resolve()
        self.progress_callback = progress_callback
        if self.profile.kind != 'llm' or not self.profile.supports_tools:
            raise ValueError('智能识别需要支持工具调用的 LLM，不能使用 OCR 模型')
        self.text_only = 'image' not in self.profile.input_modalities
        from ..models.settings import resolve
        self.ocr_profile = resolve(paths.root,'agent_ocr') if self.text_only else None

    def progress(self, stage, message):
        if self.progress_callback: self.progress_callback(0, stage, message)

    def _prepare(self, workspace, *, input_pack=None, input_pdfs=None, page_selections=None, archive_sheets=None):
        """Return the full host selection. Only freeze reading inputs in the model workspace."""
        from .sheet_workers import check_sheets
        if archive_sheets is None:
            archive_sheets = self.settings.archive_sheets
        if bool(input_pack) == bool(input_pdfs): raise ValueError('Provide exactly one PDF list or open task pack')
        manifest = {'documents': [], 'purpose': 'Independent autonomous document recognition; no answers or previous predictions'}
        if input_pack:
            pack = Path(input_pack).resolve(strict=True)
            original = load(pack/'manifest.json')
            for doc in original['documents']:
                safe = {k: doc[k] for k in ('document_id','original_filename','original_source_sha256','original_page_count','selected_physical_pages')}
                safe['files'] = []
                for f in doc['files']:
                    if f['kind'] not in {'source_page_image','native_text_auxiliary_not_ground_truth'}: continue
                    source = (pack/f['path']).resolve(strict=True)
                    target = (workspace/f['path']).resolve()
                    if not source.is_relative_to(pack/'inputs') or not target.is_relative_to(workspace/'inputs'):
                        raise ValueError('Task pack file escapes its inputs directory')
                    if sha(source) != f['sha256']: raise ValueError('Task pack input hash mismatch')
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(source, target)
                    safe['files'].append({k:f[k] for k in ('path','physical_page','kind','bytes','sha256')})
                manifest['documents'].append(safe)
        else:
            import fitz
            sources = [Path(item).resolve(strict=True) for item in input_pdfs]
            selections = None
            if page_selections is not None:
                # Never fall back to the whole PDF for an unmatched explicit selection.
                selections = {Path(key).resolve(): value for key, value in page_selections.items()}
                if len(selections) != len(page_selections) or set(selections) != set(sources):
                    raise ValueError('选页清单必须与本次 PDF 一一对应')
            for source in sources:
                if source.suffix.lower() != '.pdf': raise ValueError('Explicit PDF files required')
                from ..library.source_catalog import register
                source_ref = register(self.paths.root, source)
                source_hash = source_ref['source_sha256']
                doc_id = 'pdf_'+source_hash[:20]
                with fitz.open(source) as pdf:
                    pages = list(selections[source] if selections is not None else range(1,len(pdf)+1))
                    if not pages or len(set(pages)) != len(pages) or any(type(p) is not int or p<1 or p>len(pdf) for p in pages):
                        raise ValueError('Invalid explicit physical-page selection')
                    doc = {'document_id':doc_id,'original_filename':source.name,'original_source_sha256':source_hash,
                           'source_path':source_ref['relative_path'], 'source_document_id':source_ref['source_document_id'],
                           'original_page_count':len(pdf),'selected_physical_pages':pages,'files':[]}
                    folder = workspace/'inputs'/doc_id
                    folder.mkdir(parents=True,exist_ok=True)
                    def checking(count):
                        self.progress('agent_prepare', f'检查图纸与混排内容 · {source.name} · {count}/{len(pages)} 页')
                    sheets = check_sheets(pdf, pages, source_hash, checking) if archive_sheets else {}
                    if sheets:
                        doc['local_sheets'] = sheets
                    for page_index,number in enumerate(pages,1):
                        if number in sheets:
                            continue
                        self.progress('agent_prepare', f'正在准备 {source.name} · 第 {page_index}/{len(pages)} 页')
                        page=pdf[number-1]
                        scale=self.settings.page_edge/max(page.rect.width,page.rect.height)
                        image=folder/f'p{number}.png';text=folder/f'p{number}.txt'
                        page.get_pixmap(matrix=fitz.Matrix(scale,scale),alpha=False).save(image)
                        text.write_text(page.get_text('text'),encoding='utf-8')
                        for p,kind in [(image,'source_page_image'),(text,'native_text_auxiliary_not_ground_truth')]:
                            doc['files'].append({'path':p.relative_to(workspace).as_posix(),'physical_page':number,
                                'kind':kind,'bytes':p.stat().st_size,'sha256':sha(p)})
                if sha(source) != source_hash: raise ValueError('Source PDF changed during preparation')
                manifest['documents'].append(doc)
        if len({d['document_id'] for d in manifest['documents']}) != len(manifest['documents']):
            raise ValueError('Duplicate input document')
        from ..recognition.recognition_scope import IMAGE_POLICY
        from ..library.attribute_contract import recognition_contract, recognition_prompt
        attributes = recognition_contract(self.paths)
        dump(workspace/'attribute-contract.json', attributes)
        (workspace/'attribute-dictionary.txt').write_text(recognition_prompt(attributes), encoding='utf-8')
        manifest.update(workflow='recognition_to_library', image_policy=IMAGE_POLICY)
        if self.text_only:
            manifest.update(reading_mode='ocr', ocr_model=self.ocr_profile.identity())
        manifest['attribute_contract_sha256'] = sha(workspace/'attribute-contract.json')
        manifest['attribute_dictionary_sha256'] = sha(workspace/'attribute-dictionary.txt')
        manifest['attribute_contract'] = {k: attributes[k] for k in ('version', 'dictionary_version', 'fingerprint', 'structure_hash')}
        dump(workspace/'manifest.json', model_scope(manifest))
        for name in ('outputs','scratch'): (workspace/name).mkdir(exist_ok=True)
        return manifest

    def run(self, input_pdfs=None, *, input_pack=None, prepare_only=False, preflight_only=False, page_selections=None, resume_from=None, task_run_id=None):
        """保存独立 run_id 和执行回执；失败、停止也尽量收集已有候选。

        接续会重新准备原页并核对输入与阶段记录，旧会话和未核验页不能充当已完成证据。
        workspace 保存输入/成果，control 保存执行证据；回收范围由 cache 管理。
        """
        import re
        from ..core.task_state import execution
        run_id=task_run_id or 'agent-'+time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8]
        if not re.fullmatch(r'agent-[A-Za-z0-9-]+', run_id): raise ValueError('无效任务编号')
        run_dir=self.output_dir/'runs'/run_id
        workspace=run_dir/'workspace';control=run_dir/'control'
        workspace.mkdir(parents=True);control.mkdir()
        agent_cache.begin(control)
        result={'recognizer':'agent','version':VERSION,'run_id':run_id,'started_at':utc_now(),
            'processing_status':'preparing','model':self.profile.identity(),'settings':asdict(self.settings),
            'documents':[],'summary':{},'precision':None,'recall':None,
            'metric_note':'Agent原文识别候选；结构检查和模型自查不等于准确率或专业签认。',
            'run_directory':str(run_dir),'isolation':'独立DSH会话目录；仅受控资料工具可读任务目录；无通用shell/任意代码工具',
            'errors':[], 'execution': execution()}
        def save():
            index=self.output_dir/'run.json'
            if index.exists():
                previous=load(index)
                previous_id=previous.get('run_id','')
                if previous_id!=run_id and previous_id.startswith('agent-') and all(c.isalnum() or c=='-' for c in previous_id):
                    dump(self.output_dir/'history'/f'{previous_id}.json',previous)
            dump(run_dir/'run.json',result);dump(self.output_dir/'run.json',result)
        started=time.monotonic()
        manifest = None
        collected = False

        def collect_outputs():
            nonlocal collected
            tool_calls = []
            audit_intact = True
            log = control/'tool_calls.jsonl'
            if log.exists():
                for number, line in enumerate(log.read_bytes().splitlines(), 1):
                    if not line.strip(): continue
                    try: tool_calls.append(json.loads(line.decode('utf-8-sig')))
                    except (UnicodeError, ValueError):
                        audit_intact = False
                        result['errors'].append('Invalid tool audit line: '+str(number))
            checked = validate_outputs(workspace, manifest, tool_calls)
            result['errors'].extend(checked['errors'])
            # Reconcile the last draft even if the SDK stopped between a
            # successful write and check_outputs. Never infer completion from it.
            result['summary']['checkpoint_pages'] = 0
            if audit_intact:
                try:
                    _, record = checkpoints.verified_pages(workspace, manifest, checked, tool_calls, save=True)
                    if record:
                        result['summary']['checkpoint_pages'] = len(record['pages'])
                except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                    result['errors'].append('阶段核验失败，保留草稿供复查：' + type(exc).__name__)
            facts = checked['facts']
            mapped = [f for f in checked['usable_facts'] if f.get('attribute_mapping_status')=='mapped'
                      and f['status']=='ok']
            document_ids = {d['id'] for d in result['documents']}
            for doc in result['documents']:
                doc['facts'] = [f for f in facts if f.get('document_id') == doc['id']]
                doc['objects'] = [o for o in checked['objects'] if o.get('document_id') == doc['id']]
                doc['archived_figures'] = ([f for f in checked.get('figures', []) if f['document_id'] == doc['id']]
                                           + list(local_sheets.get(doc['id'], {}).values()))
            result['unassigned_facts'] = [f for f in facts if not isinstance(f.get('document_id'), str)
                                         or f['document_id'] not in document_ids]
            result['unassigned_objects'] = [o for o in checked['objects'] if not isinstance(o.get('document_id'), str)
                                           or o['document_id'] not in document_ids]
            result['validation_diagnostics'] = checked['diagnostics']
            result['site_review'] = checked['site_review']
            result['coverage'] = include_sheets(checked['coverage'], result['documents'])
            result['summary'].update(facts=len(facts), objects=len(checked['objects']),
                filled=len(mapped), source_notes=sum(f.get('field_code')=='@source' and not f.get('covered_by') for f in facts),
                design_notes=sum(f.get('field_code')=='design_note' for f in mapped),
                already_filled=sum(bool(f.get('covered_by')) for f in facts),
                field_gaps=sum(f.get('field_code')=='@gap' for f in facts),
                valid_facts=len(checked['usable_facts']), quarantined_facts=len(facts)-len(checked['usable_facts']),
                actual_image_pages=checked.get('actual_image_pages', 0), actual_ocr_pages=checked.get('actual_ocr_pages',0),
                inherited_pages=checked.get('inherited_pages',0))
            result['workflow'] = manifest.get('workflow')
            result['image_policy'] = manifest.get('image_policy')
            collected = True

        system_prompt, base_task = SYSTEM, TASK
        if self.text_only:
            from .text_prompts import SYSTEM as text_system, TASK as text_task
            system_prompt, base_task = text_system, text_task
            result.update(reading_mode='ocr',ocr_model=self.ocr_profile.identity())
        task_prompt=base_task+ ('\n\n用户本次补充要求：\n'+self.settings.task_instruction.strip() if self.settings.task_instruction.strip() else '')
        save()
        try:
            self.progress('agent_prepare','准备本次原页图像与辅助文字')
            archive_sheets = self.settings.archive_sheets
            if resume_from:
                from .service import select_run, run_root, can_resume
                previous=select_run(self.paths,resume_from)
                if not can_resume(previous):
                    raise ValueError('这个任务没有需要接续整理的识别草稿')
                # Legacy drafts still need the exact original images and tool contract.
                archive_sheets = previous.get('settings', {}).get('archive_sheets', False)
                result['settings']['archive_sheets'] = archive_sheets
            full=self._prepare(workspace,input_pack=input_pack,input_pdfs=input_pdfs,
                               page_selections=page_selections,archive_sheets=archive_sheets)
            manifest=model_scope(full)
            local_sheets={d['document_id']:d.get('local_sheets', {}) for d in full['documents']}
            drafts={}
            checkpoint_contract=checkpoints.contract(manifest,VERSION,result['model'],result['settings'],system_prompt,task_prompt)
            inherited=None
            if resume_from:
                previous_root=run_root(self.paths,previous)
                if [d.get('selection', {}).get('selected_pages') for d in previous['documents']] != [
                        d['selected_physical_pages'] for d in full['documents']]:
                    raise ValueError('接续资料、所选页或原件哈希不一致')
                old_manifest=load(previous_root/'workspace/manifest.json')
                def signature(m):
                    return [(d['document_id'],d['original_source_sha256'],d['selected_physical_pages'],
                             [(f['path'],f['sha256']) for f in d['files']]) for d in m['documents']]
                if signature(old_manifest)!=signature(manifest):raise ValueError('接续资料、所选页或原件哈希不一致')
                for source in (previous_root/'workspace/outputs').glob('*'):
                    if source.is_file() and source.suffix.lower() in {'.json','.jsonl','.md','.txt'}:
                        if not source.resolve().is_relative_to((previous_root/'workspace/outputs').resolve()):raise ValueError('草稿路径越界')
                        if source.name == 'assessment.json':
                            continue
                        shutil.copyfile(source,workspace/'outputs'/source.name)
                        (control/'resume-drafts').mkdir(exist_ok=True)
                        shutil.copyfile(source,control/'resume-drafts'/source.name)
                        drafts[source.name]=sha(source)
                result['resumed_from']=resume_from
                previous_errors = previous.get('errors', [])
                inherited=checkpoints.restore(previous_root,workspace,manifest,checkpoint_contract)
                task_prompt+='\n\n本次为中断恢复。请先核对 outputs 已有记录，保留有依据的抽取，完成后运行 check_outputs。'
                if inherited:
                    grouped={}
                    for item in inherited['pages']:
                        grouped.setdefault(item['document_id'],[]).append(item['physical_page'])
                    plan={'verified_pages':grouped,'review_required':inherited['unverified']}
                    dump(workspace/'resume-plan.json',plan)
                    task_prompt+='\n上文的逐页阅读要求已由原任务和本次共同承担。仅 resume-plan.json 中 verified_pages 列出的已核验页可沿用。必须完整读取 review_required 中的页，处理未完成关系。对证据存疑、内容改动或跨页关联涉及的已核验页，按需重新读取。核对全篇对象、归属、冲突、页码和引用。'
                else:
                    task_prompt+='\n未找到匹配的可核验阶段记录，须重新读取全部选定页。'
                if previous_errors:
                    task_prompt+='\n上一任务的校验诊断（作为数据核对）：\n'+json.dumps(previous_errors,ensure_ascii=False)
                    task_prompt+='\n本次只修正识别资料和归属。旧评估交接诊断保留供追溯，不需生成评估文件。'
            if (control/'stop.request.json').exists():
                result['processing_status']='cancelled';return result
            result['documents']=[{'id':d['document_id'],'name':d['original_filename'],
                'path':d.get('source_path'), 'source_document_id':d.get('source_document_id'),
                'selection':{'selected_pages':d['selected_physical_pages'],'source_pages':d['original_page_count']},
                'source_sha256':d['original_source_sha256'],'status':'prepared','facts':[],'objects':[]} for d in full['documents']]
            for doc in result['documents']:
                sheets = local_sheets[doc['id']]
                if sheets:
                    doc['selection']['archived_sheet_pages'] = list(sheets)
                    doc['archived_figures'] = list(sheets.values())
            sheet_count = sum(map(len, local_sheets.values()))
            if sheet_count:
                result['coverage'] = include_sheets({'pages': []}, result['documents'])
                self.progress('agent_prepare', f'{sheet_count} 页工程图已在本地归档，保留原页，未送模型')
            if manifest.get('attribute_contract'):
                result['attribute_contract'] = manifest['attribute_contract']
            result['summary']={'documents':len(full['documents']),'pages':sum(len(d['selected_physical_pages']) for d in full['documents']),
                               'archived_sheet_pages':sheet_count,
                               'facts':0,'objects':0,'calls':0,'filled':0,'source_notes':0,'field_gaps':0}
            source_root = Path(__file__).resolve().parents[3]
            dump(control/'protocol.json',{'version':VERSION,'system_prompt':system_prompt,'task_prompt':task_prompt,
                'checkpoint_contract':checkpoint_contract,
                'inherited_sha256':checkpoints.digest(inherited) if inherited else None,
                'delivery_repair_prompt':DELIVERY_REPAIR,
                'resumed_from':resume_from,'initial_draft_sha256':drafts,
                'model':self.profile.identity(),'settings':result['settings'],'manifest_sha256':sha(workspace/'manifest.json'),
                'selection':{d['id']:d['selection'] for d in result['documents']},
                'code_sha256':{str(p.relative_to(source_root)):sha(p) for p in
                    [*sorted((source_root/'src/slopekg/DSHscan').glob('*.py')),
                     *sorted((source_root/'src/slopekg/models').glob('*.py')),
                     *sorted((source_root/'src/slopekg/recognition').glob('sheet_archive.py')),
                     *[source_root/'src/slopekg/library'/f for f in
                       ('attribute_contract.py','quantities.py','recognition_cells.py','source_groups.py','slope_identity.py')],
                     source_root/'src/slopekg/assessment/evidence_contract.py',
                     *sorted((source_root/'scripts/agent_sdk').glob('*.mjs')),
                     *sorted((source_root/'scripts/agent_sdk').glob('*.py'))]}})
            for relative in load(control/'protocol.json')['code_sha256']:
                frozen=control/'source'/relative
                frozen.parent.mkdir(parents=True,exist_ok=True)
                shutil.copyfile(source_root/relative,frozen)
            if (control/'stop.request.json').exists():
                result['processing_status']='cancelled';return result
            if prepare_only:
                result['processing_status']='prepared';return result
            if sheet_count and sheet_count == result['summary']['pages'] and not preflight_only:
                # A local archive has no SDK session, no model observations and no facts.
                target = workspace/'outputs'
                dump(target/'objects.json', {'objects': []})
                dump(target/'coverage.json', {'pages': []})
                dump(target/'figures.json', {'figures': []})
                (target/'facts.jsonl').write_text('', encoding='utf-8')
                (target/'report.md').write_text(f'已在本地归档 {sheet_count} 页工程图。未调用模型，未提取图内数据。', encoding='utf-8')
                collect_outputs()
                result['processing_status']='failed' if result['errors'] else 'completed'
                result['local_archive_only']=True
                return result
            runtime=load(self.paths.root/'.private/agent-runtime/runtime.json')
            node=Path(runtime['node']).resolve(strict=True);modules=Path(runtime['modules']).resolve(strict=True)
            spec={'workspace':str(workspace),'control_dir':str(control),'dsh_home':str(control/'dsh-home'),
                  'user_home':str(control/'user-home'),'modules':str(modules),'model':self.profile.model,
                  'max_tokens':self.profile.max_output_tokens,'reasoning_effort':self.settings.reasoning_effort,
                  'system_prompt':system_prompt,'task_prompt':task_prompt,'delivery_repair_prompt':DELIVERY_REPAIR,
                  'context_window':self.profile.context_window,'input_modalities':self.profile.input_modalities,
                  'reading_mode':'ocr' if self.text_only else 'image',
                  'output_budget':self.profile.output_budget,
                  'session_id':run_id,'timeout_seconds':self.settings.timeout_seconds,
                  'delivery_shape':form_audit.DELIVERY_SHAPE,
                  'preflight_only':preflight_only,
                  'recognition_python':sys.executable,
                  'delivery_check_script':str(self.paths.root/'scripts/agent_sdk/check_recognition.py')}
            spec['expected_version']=runtime.get('expected_version')
            self.progress('agent_start','启动独立DSH SDK会话并检查能力')
            reading = checkpoints.Progress(control,manifest)
            with AgentGateway(self.profile,self.paths.root,control/'exchanges',max_calls=self.settings.max_calls,ocr_profile=self.ocr_profile) as gateway:
                spec['gateway_url']=gateway.url;dump(control/'launch.json',spec)
                env={k:v for k,v in os.environ.items() if k.upper() in {'SYSTEMROOT','WINDIR','COMSPEC','PATH','PATHEXT',
                    'SYSTEMDRIVE','PROCESSOR_ARCHITECTURE','NUMBER_OF_PROCESSORS','HTTPS_PROXY','HTTP_PROXY','NO_PROXY','SSL_CERT_FILE','SSL_CERT_DIR'}}
                env['SLOPEKG_GATEWAY_TOKEN']=gateway.secret
                result['processing_status']='running';save()
                with (live_trace(control.parent) as trace,
                      (control/'stdout.txt').open('w', encoding='utf-8') as stdout,
                      (control/'stderr.txt').open('w', encoding='utf-8') as stderr):
                    agent_cache.before_launch(control)
                    proc=subprocess.Popen([str(node),str(self.paths.root/'scripts/agent_sdk/run.mjs'),str(control/'launch.json')],
                        cwd=workspace,env=env,stdout=subprocess.PIPE,stderr=stderr,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                    reader = threading.Thread(target=read_sdk_stdout, args=(proc.stdout, stdout, trace), daemon=True)
                    reader.start()
                    try:
                        agent_cache.attach_process(control, getattr(proc, 'pid', None))
                        stop_started=None
                        while proc.poll() is None:
                            if (control/'stop.request.json').exists():
                                stop_started=stop_started or time.monotonic()
                                result['processing_status']='stopping'
                                if time.monotonic()-stop_started>20:proc.terminate()
                            if self.settings.timeout_seconds is not None and time.monotonic()-started>self.settings.timeout_seconds+90:
                                proc.terminate();raise TimeoutError('Agent wall-clock limit exceeded; outputs retained incomplete')
                            repairing=(control/'delivery-repair.json').is_file()
                            if repairing: result['delivery_repair_attempted']=True
                            progress=reading.update(result['summary'],gateway)
                            result['usage']=gateway.usage();result['summary']['calls']=len(gateway.receipts);save()
                            self.progress('agent_repair' if repairing else 'agent_reading',
                                f"{'正在核对交付，' if repairing else ''}{progress}，已发 {len(gateway.receipts)} 次模型请求")
                            time.sleep(2)
                    finally:
                        if proc.poll() is None:proc.terminate()
                        try:
                            proc.wait(timeout=15)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                            proc.wait()
                            raise
                        finally:
                            reader.join()
                result['usage']=gateway.usage();result['summary']['calls']=len(gateway.receipts)
                reading.update(result['summary'],gateway)
                self.progress('agent_cleanup','正在核对交付并清理本次临时图片')
                result['errors'].extend(r['error'] for r in gateway.receipts if r.get('error'))
                if (control/'delivery-repair.json').is_file(): result['delivery_repair_attempted']=True
                if (control/'stop.request.json').exists():
                    result['processing_status']='cancelled'
                    result['errors'].append('用户主动停止；已生成文件保留，未完成最终核验')
                    return result
                if not preflight_only:
                    try:
                        completion = load(control/'sdk-completion.json')
                        if (not isinstance(completion, dict) or completion.get('schema_version') != 1
                                or completion.get('session_id') != run_id):
                            raise ValueError('Invalid SDK completion receipt')
                    except (OSError, ValueError, TypeError):
                        completion = {'status': 'failed', 'code': 'missing_completion',
                            'message': '缺少有效的识别会话完成凭据；已有候选已保留，不能确认本次识别已完成。'}
                    result['sdk_completion'] = completion
                    if completion.get('status') == 'cancelled':
                        result['processing_status'] = 'cancelled'
                        result['errors'].append('用户主动停止识别会话；已生成文件保留，未完成最终核验')
                        return result
                    if completion.get('status') != 'completed':
                        result['errors'].append(completion.get('message') or
                            '识别会话未正常完成；已有候选已保留，需继续核对后才能标为完成。')
                if gateway.local_rejections:
                    result['local_rejections'] = gateway.local_rejections
                    result['errors'].extend(r['message'] for r in gateway.local_rejections if r.get('message'))
                    if any(r['code'] == 'generation_call_limit' for r in gateway.local_rejections):
                        result['errors'].append('识别达到本次模型请求次数上限；已有候选已保留，尚未完成最终核验。')
                if proc.returncode:result['errors'].append('SDK process failed; see control/sdk_error.txt or stderr.txt')
                if result['usage']['incomplete_requests']:result['errors'].append('Some model responses were incomplete; inspect retained receipts')
            reading.update(result['summary'],gateway)
            if preflight_only:
                result['processing_status']='ready' if not result['errors'] else 'failed';return result
            collect_outputs()
            # Verify immutable inputs even when the model reports success.
            for d in manifest['documents']:
                for f in d['files']:
                    if sha(workspace/f['path']) != f['sha256']:result['errors'].append('Input changed: '+f['path'])
            result['processing_status']=('partial' if result['summary'].get('facts') else 'failed') if result['errors'] else 'completed'

        except (OSError,ValueError,KeyError,TypeError,TimeoutError,ModelError,subprocess.SubprocessError) as exc:
            result['processing_status']='failed';result['errors'].append(str(exc))
        finally:
            # Cancellation, a timeout or transport failure must retain whatever
            # has already been written, without claiming normal completion.
            if (not collected and manifest is not None and result['documents'] and not preflight_only
                    and result['processing_status'] in {'failed', 'cancelled'}
                    and any((workspace/'outputs'/name).is_file() for name in
                            ('facts.jsonl', 'objects.json', 'coverage.json', 'report.md'))):
                try:
                    collect_outputs()
                    if result['processing_status'] == 'failed' and result['summary']['facts']:
                        result['processing_status'] = 'partial'
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    result['errors'].append('Candidate retention check failed: '+str(exc))
            if collected:
                for doc in result['documents']:
                    doc['status'] = result['processing_status']
            result.update(finished_at=utc_now(),elapsed_seconds=round(time.monotonic()-started,3))
            try:
                cache = agent_cache.cleanup(control, release=True)
                result['cache_cleanup'] = {k: cache[k] for k in ('status', 'removed_bytes', 'removed_links')}
            except (OSError, ValueError, TypeError) as exc:
                # Keep successful recognition successful; retain a visible retry receipt.
                result['cache_cleanup'] = {'status': 'pending', 'error': str(exc)}
            save()
        return result
