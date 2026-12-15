"""Receive existing deterministic assertions without re-reading or classifying the PDF.

The basic reader merges properties across documents. Its block identifiers, child
observations and disagreement records are the only way back to a local assertion.
"""
from collections import defaultdict
import json
import re

from ..core.storage import read_json, read_jsonl
from . import attribute_contract, quantities, recognition_cells


_SOURCE = {'document_id', 'eligible_as_slope_root', 'entity_resolution_status', 'source_alias', 'source_disaster_label', 'no',
           'coordinate_role', 'coordinate_crs', 'control_points', 'section_catalog_id',
           'supporting_evidence', 'material_nature_evidence', 'geometry_evidence',
           'slope_height_maximum_only', 'source_disagreements'}
_ALIASES = {'slope_structure_code':'slope_structure', 'slope_gradient_deg':'slope_gradient',
            'route_code_cache':'route_code'}
_BOUNDS = {'slope_height_min_m':('slope_height_m','最小'), 'slope_height_max_m':('slope_height_m','最大'),
           'slope_gradient_min_deg':('slope_gradient','最小'), 'slope_gradient_max_deg':('slope_gradient','最大')}
_NESTED = {
    'scoped_geometry': {'height_m':('slope_height_m','m',''), 'gradient_deg':('slope_gradient','°','')},
    'safety_factor_pairs': {'actual':('stability.factor','1','computed'),
                            'required':('stability.requirement','1','requirement')},
    'stability_scenarios': {'safety_factor':('stability.factor','1','computed'),
                            'required_factor':('stability.requirement','1','requirement'),
                            'status':('stability.conclusion','','judgement')},
    'structural_planes': {'dip_direction':('plane.direction_deg','°',''),
                          'dip_angle':('plane.dip_deg','°','')},
    'vegetation_condition': {'density':('vegetation_condition.density','',''),
                             'has_deformation_sign':('vegetation_condition.has_deformation_sign','','')},
    'river_relation': {'is_riverside':('river_relation.is_river_adjacent','',''),
                       'bank':('river_relation.bank_side','',''),
                       'channel_landform':('river_relation.river_reach_geometry','','')},
}


def _owners(row, slopes):
    source = row.get('source_object')
    if source is not None:
        if not isinstance(source,dict) or source.get('station')!=row.get('subject_key') or not row.get('document_id'):
            raise ValueError('基读来源对象与所属资料或里程不一致')
        return [source]
    return slopes.get(row.get('subject_key'), [])


def _paired(rows, slopes):
    """Only reunite min/max split by Basic for one and the same observation."""
    groups = defaultdict(lambda: defaultdict(list))
    for row in rows:
        prop = row.get('property_code')
        if (prop not in _BOUNDS or row.get('field_code') or not row.get('evidence')
                or type(row.get('value')) not in (int,float) or row.get('quality_issues')):
            continue
        matches = _owners(row, slopes)
        if len(matches)!=1 or any(d.get('field') in _BOUNDS for d in matches[0].get('source_disagreements',[])):
            continue
        code, bound = _BOUNDS[prop]
        context = {k:v for k,v in row.items() if k not in ('id','property_code','value','field')}
        groups[code,json.dumps(context,sort_keys=True)][bound].append(row)
    combined, consumed = {}, set()
    for (code,_), pair in groups.items():
        if len(pair['最小'])!=1 or len(pair['最大'])!=1:
            continue
        left, right = pair['最小'][0], pair['最大'][0]
        lo, hi = left['value'], right['value']
        combined[id(left)] = {**left, 'field_code':code, 'value':lo if lo==hi else f'{lo}～{hi}',
                              'assertion_ids':[left.get('id'),right.get('id')]}
        consumed.add(id(right))
    for row in rows:
        if id(row) not in consumed:
            yield combined.get(id(row), row)


_MEASURE = re.compile(r'(?<![\d.+～~\-])((?:约为?|大约|≈)?\d+(?:\.\d+)?(?:[～~至–—\-]\d+(?:\.\d+)?)?)(米|m|[°º度])(?![a-zA-Z0-9])')


def _qualified(spec, raw, unit, refs, issues):
    """Restore an explicit 约 only for an already identified number and its own unit."""
    expected = quantities.number(spec, raw, unit)
    if 'about' in expected or 'stat' in expected:
        return raw
    variants = {}
    for ref in refs:
        for text, suffix in _MEASURE.findall(re.sub(r'\s+', '', ref['quote'])):
            if quantities.unit_name(suffix) != unit:
                continue
            try:
                typed = quantities.number(spec,text,unit)
            except ValueError:
                continue
            about = typed.pop('about', False)
            if quantities.equal(typed, expected):
                variants[about] = text
    if len(variants)>1:
        issues.append('引句中同一数值有不同限定，请核对是否为约数')
    return variants.get(True, raw)


def _resolve_references(rows, paths, docs, blocks):
    """Dereference identifiers only against their own Basic assertion and evidence."""
    graph = None
    for row in rows:
        refs = row.get('evidence',[])
        if isinstance(refs,str):
            refs = [refs]
        if not isinstance(refs,list) or not any(isinstance(r,str) for r in refs):
            continue
        resolved, unresolved = [], []
        for ref in refs:
            if not isinstance(ref,str):
                resolved.append(ref)
                continue
            if ref in blocks:
                resolved.append({'block_id':ref})
                continue
            if graph is None:
                graph = read_json(paths.basic_graph_json,{})
                evidence, assertions = defaultdict(list), defaultdict(list)
                for item in graph.get('evidence',[]):evidence[item.get('id')].append(item)
                for item in graph.get('property_assertions',[]):assertions[item.get('id')].append(item)
                manifest = graph.get('meta',{}).get('pipeline',{}).get('source_documents',[])
            entries = evidence.get(ref,[])
            if len(entries)!=1 or assertions.get(row.get('id')) != [row]:
                unresolved.append(ref)
                continue
            item, = entries
            doc = docs.get(item.get('document_id'))
            if (not doc or (item.get('supports') and row.get('property_code') not in item['supports'])
                    or (manifest and not any(m.get('file_name')==doc.get('file_name')
                                             and m.get('sha256')==doc.get('source_sha256') for m in manifest))):
                unresolved.append(ref)
                continue
            resolved.append({'document_id':doc['id'], 'page':item.get('page'), 'locator':ref,
                             'quote':item.get('text',''), 'block_ids':item.get('block_ids',[])})
        row['evidence'] = resolved
        if unresolved:
            row['unresolved_evidence_ids'] = unresolved
            row.setdefault('quality_issues',[]).append('证据编号未对应到本次原件的唯一引文')


def _evidence(row, blocks):
    refs = row.get('evidence') or []
    if isinstance(refs, dict):
        refs = [refs]
    for ref in refs:
        if not isinstance(ref, dict):
            continue
        for bid in ref.get('block_ids') or [ref.get('block_id')]:
            block = blocks.get(bid, {})
            doc = ref.get('document_id') or row.get('document_id') or block.get('document_id')
            page = ref.get('physical_page') or ref.get('page') or block.get('page')
            issue = ''
            if (any(v and v != doc for v in (row.get('document_id'), block.get('document_id')))
                    or block.get('page') and page != block['page']):
                issue = '基读原文块与断言的文档或页码不一致'
                block = {}
            quote = ref.get('quote') or block.get('text') or '\n'.join(
                ' '.join(str(c) if c is not None else '' for c in line) for line in block.get('rows', []))
            yield doc, {**ref, 'document_id':doc, 'physical_page':page, 'quote':quote,
                        'locator':ref.get('locator') or bid or ''}, issue


def _parts(row):
    """Only named subfields, never the first number in a quote."""
    prop = row.get('property_code')
    if row.get('field_code') or prop not in _NESTED and prop!='material_parameters':
        yield row
        return
    values = row.get('value')
    for n, item in enumerate(values if isinstance(values, list) else [values]):
        if not isinstance(item, dict):
            yield {**row, 'value':item}
            continue
        base = {**row, 'value':item}
        issues = [*row.get('quality_issues', []), *item.get('quality_issues', [])]
        doc = item.get('evidence_document_id')
        if doc:
            base.update(document_id=doc, evidence=[{'document_id':doc, 'physical_page':item.get('evidence_page'),
                        'quote':item.get('evidence_text',''), 'locator':item.get('table_evidence_id','')}])
        scope = ' · '.join(str(item[k]) for k in ('analysis_scope','scope','body_id','section') if item.get(k))
        scope = scope or item.get('scope') or row.get('scope','')
        mode = item.get('failure_mode') or item.get('mode') or ''
        condition = item.get('condition') or row.get('condition','')
        key = item.get('item_key') or row.get('item_key','')
        # Retain explicit structured owners at the point where the Basic
        # table row is split. Its scalar cells all belong to the same row.
        if prop in ('stability_scenarios','safety_factor_pairs','scoped_geometry'):
            if item.get('body_id'):
                base['_owner'] = ('body',str(item['body_id']),[item.get('section'),item['body_id']])
            elif item.get('section'):
                base['_owner'] = ('section',str(item['section']),[item.get('analysis_scope'),item['section']])
        if prop=='material_parameters':
            material = item.get('material')
            if not material or item.get('parameter') not in {'unit_weight','cohesion','friction_angle'}:
                yield base
                continue
            base['_owner'] = ('material',str(material),[row.get('id'),n])
            code = 'material.'+item['parameter']
            yield {**base, 'id':f"{row.get('id','')}.{n}", 'field_code':code, 'field':code,
                   'unit':item.get('unit',''), 'value':item.get('value'), 'item_key':key or material,
                   'scope':material, 'condition':condition, 'quality_issues':issues,
                   'row_index':item.get('row_index'), 'column_index':item.get('column_index')}
            continue
        if prop=='scoped_geometry':
            if item.get('scope') not in ('计算断面','设计单级','设计开挖'):
                issues.append('原件未明确该项属于边坡断面或设计坡段')
            if item.get('quote'):
                base['evidence'] = [{**ref, 'quote':item['quote']} for ref in row.get('evidence',[])]
        if prop in ('stability_scenarios','safety_factor_pairs'):
            key = key or ' · '.join(s for s in [scope, condition, mode] if s)
            if not scope or '待核验' in scope:
                issues.append('稳定性计算对象尚未明确')
        if prop == 'structural_planes':
            key = item.get('name','')
            scope = key
            base['_owner'] = ('plane',key,[row.get('id'),n])
            if key in ('坡面','岩体','贯通裂隙') or not key:
                issues.append('该产状不能直接视为已明确的层面或节理组')
        emitted = False
        for name, (code, unit, role) in _NESTED[prop].items():
            if item.get(name) in (None, ''):
                continue
            value = item[name]
            if prop=='scoped_geometry' and isinstance(value,list) and len(value)==2:
                value = value[0] if value[0]==value[1] else f'{value[0]}～{value[1]}'
                if item.get('scope') in ('设计单级','设计开挖'):
                    role = 'design'
            emitted = True
            yield {**base, 'id':f"{row.get('id','')}.{n}.{name}", 'field_code':code,
                   'field':name, 'value':value, 'unit':unit, 'role':role, 'item_key':key,
                   'scope':scope, 'condition':condition, 'mode':mode,
                   'time':item.get('time',row.get('time','')), 'quality_issues':issues}
        if not emitted:
            yield base


def _cell(row, specs, doc, subject, issues):
    prop = row.get('property_code') or ''
    code = row.get('field_code') or _ALIASES.get(prop, prop)
    raw = row.get('value')
    if prop in _SOURCE:
        code = '@source'
    elif prop in specs and prop != code:
        issues.append('基读属性编码与指定字段不一致')
    elif not row.get('field_code') and prop in _BOUNDS:
        code, bound = _BOUNDS[prop]
        raw = bound + str(raw)
    if code == 'route_code' and raw == 'ROUTE':
        issues.append('原任务没有明确路线编号')
        code, raw = '@gap', ''
    if row.get('review_status') in {'rejected','conflict','needs_review','unclear'}:
        issues.append('基读原记录需核对')
    if code not in specs and code not in ('@source','@gap'):
        issues.append('基读属性“'+str(code)+'”尚未对应到可填写的明确字段')
        code = '@gap'
    unit = row.get('unit')
    if unit is None:
        if code in ('stability.factor','stability.requirement'):
            unit = '1'
        else:
            unit = 'm' if code.endswith('_m') else '°' if (prop or code).endswith('_deg') else ''
    role = {'stability.factor':'computed','stability.requirement':'requirement',
            'stability.conclusion':'judgement'}.get(code, '')
    result = {**row, 'field':row.get('field') or prop or code, 'field_code':code,
              'value':raw, 'unit':unit, 'scope':row.get('scope',''), 'time':row.get('time',''),
              'role':row.get('role',role), 'item_key':row.get('item_key',''), 'status':row.get('status') or 'ok'}
    if code in specs:
        try:
            if code in {'slope_height_m','slope_length_m','slope_gradient','slope_aspect_deg'} and unit in ('m','°'):
                result['value'] = _qualified(specs[code], raw, unit, row['evidence'], issues)
            recognition_cells.cell(result, specs[code], slope_id=subject, quotes=[r['quote'] for r in row['evidence']],
                                   report=doc.get('document_date',''), kind='slope')
        except (TypeError, ValueError) as exc:
            issues.append(str(exc))
    if code == '@gap':
        result['gap_reason'] = row.get('gap_reason') or '、'.join(issues) or '原任务未明确可填字段'
    if issues:
        result['quality_issues'] = list(dict.fromkeys(issues))
        if result['status']=='ok':
            result['status'] = 'unclear'
    return result


def _local_rows(row, slope):
    """A merged first value is never the value for all its dissenting sources."""
    for dispute in slope.get('source_disagreements', []):
        if dispute.get('field') != row.get('property_code') or not dispute.get('alternatives'):
            continue
        for n, alt in enumerate(dispute['alternatives']):
            yield {**row, 'id':f"{row.get('id','')}.{n}", 'value':alt.get('value'),
                   'evidence':alt.get('sources',[]), 'status':'conflict',
                   'quality_issues':[*row.get('quality_issues',[]),'基读来源有分歧，请核对各自证据']}
        return
    yield from _parts(row)


def basic_documents(paths, *, errors=None):
    manifest = read_jsonl(paths.parsed_dir/'documents.jsonl')
    docs = {d['id']:dict(d, facts=[], objects=[], archived_figures=[]) for d in manifest}
    aliases = {d['source_document_id']:d['id'] for d in manifest if d.get('source_document_id')}
    if len(docs)!=len(manifest):
        raise ValueError('基读资料编号重复，请核对本次原件清单')
    if not docs:
        return []
    assertions = paths.extracted_dir/'property_assertions.basic.jsonl'
    if not assertions.is_file():
        raise ValueError('缺少本次基读的属性断言，请先核实识别结果')
    for page in read_jsonl(paths.parsed_dir/'pages.jsonl'):
        doc = docs.get(page['document_id'])
        if doc is None:
            raise ValueError('基读页面不属于本次原件清单')
        selected = doc.setdefault('selected_pages', [])
        if page.get('text_sampled') is False or page.get('page_type')=='not_parsed':
            continue
        selected.append(page['page'])
        doc['archived_figures'].extend(page.get('archived_figures', []))
    for doc in docs.values():
        scope = doc.get('parse_scope', '')
        if scope.startswith('pages:'):
            expected = {int(p) for p in scope[6:].split(',')}
        elif scope.startswith('sample:') or scope=='full':
            expected = set(range(1,(int(scope[7:]) if scope!='full' else doc['pages'])+1))
        else:
            continue
        if set(doc.get('selected_pages',[])) != expected:
            raise ValueError('基读原件清单与实际解析的页码不一致，请核对本次选页')
    blocks = {b['id']:b for name in ('text_blocks','tables','ocr_results')
              for b in read_jsonl(paths.parsed_dir/(name+'.jsonl'))}
    rows = read_jsonl(assertions)
    _resolve_references(rows,paths,docs,blocks)
    slopes = defaultdict(list)
    if any('source_object' not in row for row in rows):
        for slope in read_jsonl(paths.extracted_dir/'slopes.jsonl'):
            slopes[slope.get('station')].append(slope)
    specs = {s['code']:s for s in attribute_contract.contract(paths)['fields']}
    objects = defaultdict(dict)
    for assertion in _paired(rows, slopes):
        station = assertion.get('subject_key')
        matches = _owners(assertion, slopes)
        if 'source_object' in assertion:
            origin = docs.get(assertion['document_id'])
            if not origin or any(assertion.get(k) and assertion[k]!=origin.get(k)
                                 for k in ('source_document_id','source_sha256')):
                raise ValueError('基读断言与当前原件清单不匹配，无法借用其他原件')
        slope = matches[0] if len(matches)==1 else {}
        for row in _local_rows(assertion, slope):
            owner = row.pop('_owner',None)
            local = defaultdict(list)
            issues = list(row.get('quality_issues', []))
            if not slope or slope.get('eligible_as_slope_root') is False:
                issues.append('边坡归属不唯一或尚未明确')
            for did, ref, issue in _evidence(row, blocks):
                if did is None:
                    did = aliases.get(ref.get('source_document_id') or row.get('source_document_id'))
                    ref['document_id'] = did
                if row.get('document_id') and did!=row['document_id']:
                    issues.append('原文证据指向另一份资料')
                    continue
                if did in docs:
                    local[did].append(ref)
                    if (row.get('source_document_id') and row['source_document_id'] != docs[did].get('source_document_id')
                            or row.get('source_sha256') and row['source_sha256'] != docs[did].get('source_sha256')):
                        issues.append('断言引用的原件标识或指纹与当前资料不一致')
                else:
                    issues.append('原文证据无法定位到本次资料')
                if issue:
                    issues.append(issue)
            if not local:
                did = row.get('document_id') or aliases.get(row.get('source_document_id')) or slope.get('document_id')
                if did is None and len(docs)==1:
                    did = next(iter(docs))
                if did not in docs:
                    reason = f"基读断言 {row.get('id','')}（{row.get('property_code','')}）未能确定原件，已保留在基读原始结果"
                    if errors is None:
                        raise ValueError(reason)
                    errors.append({'document':str(station or '归属未明'), 'reason':reason})
                    continue
                local[did] = []
                issues.append('基读缺少原文证据，不能采用')
            if len(local)>1:
                issues.append('基读合并值涉及多份原件，无法确认各自取值')
                row = {**row, 'field_code':'@gap', 'value':'', 'gap_reason':issues[-1]}
            for did, refs in local.items():
                doc = docs[did]
                oid = str(station or '未明确对象')
                if slope.get('route_code') and slope['route_code']!='ROUTE':
                    oid = slope['route_code']+' '+oid
                objects[did][oid] = {'id':oid, 'name':slope.get('name') or oid,
                    'type':'slope' if slope and slope.get('eligible_as_slope_root') is not False else 'unresolved',
                    'document_id':did}
                fact = _cell({**row, 'document_id':did, 'object':oid, 'evidence':refs}, specs, doc, oid, issues.copy())
                if owner and fact['status']=='ok' and not fact.get('quality_issues'):
                    kind, label, ref = owner
                    key = 'basic:' + json.dumps([oid,kind,ref],ensure_ascii=False)
                    objects[did][key] = dict(id=key,name=label,type=kind,document_id=did,parent_object=oid)
                    fact.update(object=key,parent_object=oid,scope_kind='local')
                doc['facts'].append(fact)
    for did, doc in docs.items():
        doc['objects'] = list(objects[did].values())
    return list(docs.values())
