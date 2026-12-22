"""One read/commit interface for new slopes and additional source material.

The browser submits choices by id. Values, owners, original PDF locations and
conflicts are always recomputed server-side, inside the committing transaction.
"""
from collections import defaultdict
from copy import deepcopy
import json

from . import slope_library as lib, slope_identity as identity, slope_attributes as attrs
from . import recognition_cells, quantities, source_groups

_CONFLICT = attrs.AttributeConflict


def _receipt(db, body):
    sid = body.get('snapshot_id')
    run = body.get('run_id')
    if bool(sid) == bool(run) or (sid and body.get('document_id')):
        raise ValueError('请选择一次识别结果或一份资料')
    if sid:
        return [attrs._text(sid, '资料编号', 200)], []
    row = db.execute('SELECT payload FROM intakes WHERE route=? AND run_id=? ORDER BY id DESC LIMIT 1',
                     (body.get('route', 'agent'), attrs._text(run, '任务编号', 250))).fetchone()
    if not row:
        raise _CONFLICT('识别资料还未保存或已清理，请回到识别结果')
    data = json.loads(row[0])
    document = body.get('document_id')
    snapshots = [snap['id'] for snap in data['snapshots'] if not document or snap['document_id']==document]
    failures = [f"{e['document']}，{e['reason']}" for e in data.get('errors', [])
                if not document or e.get('document_id') == document]
    if document and not snapshots:
        raise ValueError('、'.join(failures) or '这份原件尚未保存或已清理，请在识别任务查看具体原因')
    return snapshots, failures


def _excerpt(binding, fact):
    version = binding['snapshot']
    return {'kind':'document_excerpt', 'binding_id':binding['id'], 'source_hash':binding['source_hash'],
            'snapshot_id':version['id'], 'source_record_id':version['record_id'], 'document':version['document'],
            'references':fact.get('evidence', [])}


def _cites(source):
    kind = source.get('kind')
    if kind != 'document_excerpt':
        return [{'document':{'manual':'人工填写','field_observation':'现场记录'}.get(kind,'引用登记'),
                 'quote':source.get('original_description') or source.get('basis','')}]
    sha = source['source_hash']
    result = []
    for ref in source['references']:
        if not isinstance(ref, dict):
            continue
        page = ref.get('physical_page',ref.get('page'))
        if type(page) is not int or page <= 0:
            continue
        result.append({'document':source['document'], 'page':page, 'quote':ref.get('quote',''),
                       'pdf_url':'/api/slope-library/source?source='+sha,
                       'image_url':f'/api/slope-library/page?source={sha}&page={page}'})
    return result


def _unique(refs):
    return list({lib.digest(r):r for r in refs}.values())


def _show(value,unit=''):
    if isinstance(value,list):
        return '、'.join(_show(x) for x in value)
    if isinstance(value,bool):
        return '是' if value else '否'
    text = str(value)
    if unit and unit not in ('1','坡比') and not text.strip().endswith(unit):
        return text + ' ' + unit
    return text


def _location(src):
    profile = {'name':src['label'],'attributes':src['attributes']}
    v = attrs.identity_values({'identity':profile})
    return ' – '.join(x for x in (v['start_station'],v['end_station']) if x)


def _target(db, root, src, origin, specified):
    """The URL is a navigation hint. Only this source group's evidence can assign a slope."""
    linked = root.get('slope_id')
    proposals = identity.proposals(db, src)
    lookup = {p['slope_id']:p for p in proposals}
    if linked:
        if linked not in lookup:
            raise _CONFLICT('原关联档案已清理，请重新读取')
        problem = '' if root['identity_ready'] else '关联后位置有变化，'+'、'.join(root['identity_issues'])
        reason = ''
        if specified is not None:
            if not problem or not isinstance(specified,dict) or specified.get('slope_id') != linked:
                raise _CONFLICT('已归档的资料须从档案更正关联，请重新读取')
            reason, problem = attrs._text(specified.get('reason'),'确认位置的依据'), ''
        options = [{'id':linked,'name':lookup[linked]['name']}] if problem else []
        return linked, lookup[linked]['revision'], reason, problem, options, '已关联的原件'

    registered = next((p for p in proposals if p['registered']), None)
    options = []
    for p in ([registered] if registered else proposals):
        a = p['attributes']
        location = _location({'label':p['name'],'attributes':a})
        label = ' · '.join(dict.fromkeys(filter(None,[p['name'],a.get('namespace'),a.get('external_id'),
                         a.get('route_code'),location,a.get('side'),'、'.join(p['conflicts'])])))
        options.append({'id':p['slope_id'], 'name':label,'revision':p['revision'],
                        'origin':origin==p['slope_id']})
    problem = '、'.join([*src['conflicts'], *(registered['conflicts'] if registered else [])])
    target = registered['slope_id'] if registered and not problem else ''
    reason = ''
    if not registered and not problem:
        options.append({'id':'@new','name':'单独新建档案'})
    if specified is not None:
        if not isinstance(specified,dict) or specified.get('slope_id') not in {o['id'] for o in options}:
            raise _CONFLICT('可选档案已有变化，请重新对照')
        reason = attrs._text(specified.get('reason'), '确认位置的依据')
        target = specified['slope_id'] if specified['slope_id'] != '@new' else ''
        problem = ''
    if registered and not problem:
        options = []
    match = lookup.get(target)
    why = '已登记的外部编号及所属范围一致' if target and registered else ''
    return target, match['revision'] if match else 0, reason, problem, options, why


def _new_identity(src):
    data = src['attributes'].copy()
    # An unpaired clue is kept with the PDF, not invented as a registry key.
    for a,b in [('namespace','external_id'),('start_station_m','end_station_m')]:
        if not all(k in data for k in (a,b)):
            data.pop(a,None)
            data.pop(b,None)
    return identity.validate_attributes(data)


def _family_key(group):
    if group['problem']:
        return ('unresolved',group['id'])
    if group['slope_id']:
        return ('existing',group['slope_id'])
    key = identity.registry_key(group['identity'])
    return ('number',key) if key else ('separate',group['id'])


def _number_label(site):
    a = site['identity']
    if a.get('external_id'):
        return a['namespace']+' '+a['external_id']
    return '、'.join(v['value']+'（编号范围未单列）' for v in site['src']['alternatives']
                    if v.get('field')=='external_id')


def _join_sources(sites, joins):
    """A draft may explicitly join another document's draft before the first save."""
    pending = {site['id']:site for site in sites if not site['slope_id'] and not site['problem']}
    groups = defaultdict(list)
    for site in sites:
        gid = site['id']
        can_join = (gid in pending and not identity.registry_key(site['identity']))
        if can_join:
            for other_id, other in pending.items():
                if other_id in joins or site['snapshot_id'] == other['snapshot_id']:
                    continue
                site['targets'].append({'id':'@source:'+other_id, 'name':' · '.join(filter(None,
                    ['合建',other['document'],other['name'],_number_label(other)]))})
        if gid in joins:
            choice = joins[gid]
            if not can_join or choice['slope_id'] not in {o['id'] for o in site['targets']}:
                raise _CONFLICT('合建对象已变化，请选择另一份资料中的独立边坡')
            site['reason'] = attrs._text(choice.get('reason'), '同一边坡的依据')
            continue
        groups[_family_key(site)].append(site)
    for gid, choice in joins.items():
        destination = pending[choice['slope_id'].removeprefix('@source:')]
        groups[_family_key(destination)].append(pending[gid])
    return [items for family in groups.values() for items in _distinct_sites(family)]


def _distinct_sites(family):
    """Two distinct worksites of one PDF cannot silently share a dossier."""
    documents = defaultdict(list)
    for site in family:
        documents[site['snapshot_id']].append(site)
    shared = []
    for sites in documents.values():
        if len(sites) == 1:
            shared.extend(sites)
            continue
        target = sites[0]['slope_id']
        assigned = [s for s in sites if s['members'][s['id']]['slope_id']]
        if target and not assigned:
            assigned = [s for s in sites if s['reason']]
        for site in sites:
            if target and len(assigned) == 1 and site is assigned[0]:
                shared.append(site)
                continue
            site['problem'] = ('同一份资料中多个工点指向同一档案，请分别确认对应档案'
                               if target else '同一份资料中多个工点指向同一新档案，请撤销合建或核实编号')
            yield [site]
    if shared:
        yield shared


def _families(db, paths, body, inputs):
    ids, errors = _receipt(db, body)
    documents, sites, orphans, seen = [], [], [], set()
    notes = 0
    targets = body.get('targets', {})
    if not isinstance(targets,dict):
        raise ValueError('请选择待确认的边坡位置')
    joins = {gid:choice for gid,choice in targets.items() if isinstance(choice,dict)
             and isinstance(choice.get('slope_id'),str) and choice['slope_id'].startswith('@source:')}
    cache = {}
    for sid in ids:
        detail = lib.detail(paths,snapshot_id=sid,compact=True,db=db,inputs=inputs)
        snap = inputs.snapshot(db,sid,True)
        if not detail['document']['can_review']:
            raise ValueError('旧识别结果只供查阅，请从原 PDF 重新识别后核对入库')
        documents.append({'id':sid,'name':snap['name']})
        families = defaultdict(dict)
        objects = {}
        for b in detail['sources']:
            obj = b['snapshot']['object']
            objects[obj['key']] = obj['object']
            families[b['group_id']][b['id']] = b
        for group_id, members in families.items():
            root = members.get(group_id)
            obj = root and root['snapshot']['object']
            if not obj or obj.get('context_only') or not source_groups.slope_kind(obj.get('kind')):
                for b in members.values():
                    for fact in b['snapshot']['object']['facts']:
                        if fact['attribute_mapping_status']=='source':
                            notes += 1
                        else:
                            orphans.append(_gap(b,fact,'未明确所属边坡，保留原文，不向各处批量套用'))
                continue
            seen.add(group_id)
            src = identity.source_identity(db, root, cache)
            specified = None if group_id in joins else targets.get(group_id)
            target, revision, reason, problem, options, match = _target(db,root,src,body.get('slope_id'),specified)
            if any(r['slope_id'] != root['slope_id'] for r in members.values()):
                problem = '同处资料归属已发生变化，请核实当前档案位置'
            try:
                proposed = _new_identity(src)
            except ValueError as exc:
                proposed = {}
                if not target:
                    problem = str(exc)
            family = {'id':group_id,'name':src['label'],'identity':proposed,'slope_id':target,
                      'problem':problem,'targets':options,'match':match,'reason':reason,'target_revision':revision,
                      'snapshot_id':sid, 'document':snap['name'], 'members':members, 'src':src, 'objects':objects}
            sites.append(family)
    if set(targets)-seen:
        raise _CONFLICT('申请核对的位置已不在这次资料中')
    families = _join_sources(sites,joins)
    return families, {'documents':documents,'errors':errors,'gaps':orphans,'source_count':notes}


def _gap(b, fact, reason):
    raw = fact['raw']
    label = fact.get('field_label') or raw.get('field') or b['label']
    if raw.get('status') in ('conflict','unclear','partial','inferred') and raw.get('uncertainty'):
        reason += '。' + str(raw['uncertainty'])
    return {'label':str(label)+' · '+_show(raw.get('value',''),raw.get('unit','') or ''),
            'source':_cites(_excerpt(b,fact)), 'reason':reason}


def _resolve_combination(db, slope_id, entry, raw, objects, members, resolutions):
    """Resolve a source-local group before comparing cells across documents."""
    from . import slope_subjects
    scope = entry['fact_scope']
    keys = scope.get('related_subjects')
    if not keys:
        return
    paths = []
    for key in keys:
        obj = objects.get(key)
        if not obj or key not in members or key == raw['object']:
            raise ValueError('组合成员必须是同一原件同一边坡下的其他局部对象')
        chain = recognition_cells.owner_chain(
            {'object':key, 'document_id':raw['document_id'], 'parent_object':obj.get('parent_object','')}, objects)
        if len(chain) < 2:
            raise ValueError('组合成员必须是局部对象')
        target = slope_subjects.preview(db,slope_id,chain,members,resolutions)
        paths.append(target['subject_path'])
    ids = sorted(p[-1]['id'] for p in paths)
    if len(set(ids)) != len(ids) or entry.get('subject_id') in ids:
        raise ValueError('组合成员不能归到同一对象或事实主体')
    scope['related_subjects'] = ids
    entry['related_paths'] = paths


def _read_family(db, families, specs, checks, group, resolutions, subjects, current):
    """Resolve owners before grouping values. Never identify a part by its label alone."""
    from . import slope_subjects
    links = {}
    stored = {s['id']:s for s in subjects}
    known = {b['id']:b for family in families for b in family['members'].values()}

    def offer_links(entry, source):
        for part in entry.get('subject_path', []):
            bid = part.get('binding_id')
            if not bid or known[bid].get('subject_id') or bid in links:
                continue
            if part['id'] in stored and bid not in resolutions:
                continue
            choices = []
            for s in subjects:
                if (s['kind'], s['parent_id']) != (part['kind'], part['parent_id']):
                    continue
                citations = _unique([c for row in current.values() if row.get('subject_id')==s['id']
                                     for c in _cites(row['source'])])
                choices.append({'id':s['id'], 'label':s['label'], 'display_path':s['display_path'], 'source':citations,
                                'revision':s['scope_revision']})
            if choices:
                parent = stored.get(part.get('parent_id'))
                name = known[bid]['label']
                links[bid] = {'id':bid,'name':name, 'choices':choices,
                              'display_path':parent['display_path']+' / '+name if parent else name,
                              'source':_cites(source),'parent':part.get('parent_id')}


    cells = defaultdict(list)
    display = group['identity_source']
    for family in families:
        names = set()
        members = {b['snapshot']['object']['key']:b for b in family['members'].values()}
        for binding in family['members'].values():
            version = binding['snapshot']
            obj = version['object']
            for index,fact in enumerate(obj['facts']):
                raw = fact['raw']
                status = fact['attribute_mapping_status']
                if status == 'source':
                    group['source_count'] += 1
                    continue
                try:
                    if status == 'gap':
                        raise ValueError(str(raw.get('gap_reason') or '属性表尚无合适字段，原文已保留'))
                    if fact['issues']:
                        raise ValueError('、'.join(map(str,fact['issues'])))
                    spec = specs.get(fact.get('attribute_code'))
                    if status!='mapped' or not spec or fact['admission']!='candidate':
                        raise ValueError('缺少有效的完整字段编码，不能填入档案')
                    if raw.get('status','ok') != 'ok':
                        raise ValueError('识别仍有疑点，未形成可采用值')
                    source = _excerpt(binding,fact)
                    source['references'] = checks.verify(source)
                    chain = recognition_cells.owner_chain(raw,family['objects'])
                    if chain[-1]['id'] != obj['key']:
                        raise ValueError('识别值不属于当前资料对象')
                    recognition_cells.check_owner(spec,obj['kind'],raw.get('scope_kind',''),raw.get('scope',''))
                    entry = recognition_cells.cell(raw, spec, slope_id=group['slope_id'] or family['id'],
                        quotes=[r['quote'] for r in source['references']],
                        report=version['document_date'], kind=obj.get('kind'))
                    if spec['identity']:
                        display.extend(_cites(source))
                        if spec['code']=='slope_name':
                            names.add(entry['normalized_value'])
                        continue
                    ref = {'candidate_id':lib.digest([version['record_id'],index]),
                           'binding_id':binding['id'], 'snapshot_id':version['id'], 'fact_index':index}
                    entry.update(source=source,candidate_reference=ref)
                    entry.update(slope_subjects.preview(db,group['slope_id'],chain,members,resolutions))
                    _resolve_combination(db,group['slope_id'],entry,raw,family['objects'],members,resolutions)
                    for path in entry.get('related_paths',[]):
                        offer_links({'subject_path':path},source)
                    offer_links(entry,source)
                    cells[attrs._record_key(entry)].append(entry)
                except (ValueError,TypeError,KeyError) as exc:
                    group['gaps'].append(_gap(binding, fact, str(exc)))
        if len(names)==1 and not group['slope_id']:
            family['name'] = next(iter(names))
    group['name'] = families[0]['name']
    group['subject_matches'] = list(links.values())
    group['identity_source'] = _unique(display)
    return cells


def _source_key(source):
    if source.get('kind') != 'document_excerpt':
        return None
    return lib.digest([source['source_hash'],
                       [(r['physical_page'],identity.normalized(r['quote'])) for r in source['references']]])


def _row(group, key, old, incoming, spec):
    """Group equal typed choices even when units differ. Keep all independent citations."""
    example = old or incoming[0]
    scope = example['fact_scope']
    when = scope['observation_time']
    roles = {'observed':'调查','computed':'计算','requirement':'要求','design':'设计','judgement':'判断'}
    detail = [when.get('raw') or when.get('start'),roles.get(scope.get('role')),scope.get('calculation_unit'),
              scope['scenario'].get('key'),
              scope.get('mode'),scope.get('method'),
              scope.get('symbol'),scope.get('topic'),scope.get('parameter_kind'),scope.get('measure_kind')]
    rid = lib.digest([group['id'],key])
    row = {'id':rid, 'field_code':spec['code'], 'label':spec['label_path'],
           'description':spec.get('description',''),'subject_id':example.get('subject_id'), 'section':spec['section_label'],
           'part':' · '.join(dict.fromkeys(filter(None,[example['item_key'],scope['subject']['part_raw']]))),
           'scope':' · '.join(filter(None,detail)), 'scenario':scope['scenario']['raw'],
           'stage':scope.get('stage',''), 'scope_kind':scope.get('scope_kind','unknown'),
           'old':'', 'value':'', 'source':[], 'old_source':[], 'choices':[],
           'state':'kept', 'reason':''}
    if example.get('subject_path'):
        row['subject_label'] = ' / '.join(part['label'] for part in example['subject_path'])
    if incoming and incoming[0].get('related_paths'):
        row['scope'] = ' · '.join(filter(None,[row['scope'], '组合：'+'、'.join(
            path[-1]['label'] for path in incoming[0]['related_paths'])]))
    attached = set()
    if old:
        row['old'] = _show(old['raw_value'],old['unit'])
        for source in [old['source'],*old.get('supporting_sources',[])]:
            row['old_source'].extend(_cites(source))
            attached.add(_source_key(source))
    if not incoming:
        return row, {}
    choices = []
    for proposal in incoming:
        values = next((c for c in choices if quantities.equal(
            proposal['normalized_value'], c[0]['normalized_value'])),None)
        if values is None:
            values = []
            choices.append(values)
        if not any(_source_key(v['source'])==_source_key(proposal['source']) for v in values):
            values.append(proposal)
    writable = {}
    shown = []
    for values in choices:
        value = values[0]
        same = old and not old.get('issues') and quantities.equal(old['normalized_value'],value['normalized_value'])
        extra = [v for v in values if _source_key(v['source']) not in attached] if same else values
        if not extra:
            continue
        choice_id = lib.digest([rid, value['candidate_reference']['candidate_id']]) if len(choices)>1 else rid
        public = {'id':choice_id, 'value':_show(value['raw_value'],value['unit']), 'same':bool(same),
                  'source':_unique([r for item in extra for r in _cites(item['source'])])}
        if len(group['worksites'])>1:
            public['snapshot_ids'] = sorted({v['source']['snapshot_id'] for v in extra})
        shown.append(public)
        writable[choice_id] = {'key':key, 'old':old, 'values':extra, 'same':bool(same)}
    if not shown:
        row.update(state='attached', value=row['old'], source=row['old_source'], reason='当前值已含本资料依据')
    elif len(shown)>1:
        row.update(state='conflict',choices=shown,reason='本次资料同一项有多个取值，选择一个或暂不采用')
    else:
        row.update(shown[0])
        action = writable[row['id']]
        if not old:
            row['state'] = 'new'
        elif action['same']:
            row.update(state='same',reason='取值与限定一致，保留原值')
        else:
            row.update(state='conflict',reason='、'.join(old.get('issues',[])) or '同一项的数值、内容或限定不同')
    return row, writable


def _preview(db, paths, body, inputs, checks):
    families, result = _families(db, paths, body, inputs)
    groups, actions, revisions = [], {}, []
    resolutions = body.get('resolutions', {})
    if not isinstance(resolutions, dict) or any(
            not isinstance(v,dict) or set(v) != {'subject_id','reason'}
            or not isinstance(v['subject_id'],str) or not isinstance(v['reason'],str)
            or not v['reason'].strip() or len(v['reason'])>500 for v in resolutions.values()):
        raise ValueError('请指定同一局部对象和对应依据')
    used = set()
    for family in families:
        root = family[0]
        gid, target = root['id'], root['slope_id']
        data = root['identity']
        # Several sources may support one exact identity. Two different roots
        # in one document must not be collapsed by a target selection.
        if target and len({item['snapshot_id'] for item in family}) < len(family):
            raise _CONFLICT('同一份资料的两处工点指向同一档案，请分别选择对应边坡')
        group = {'id':gid, 'snapshot_id':root['snapshot_id'], 'name':root['name'],
                 'route_code':data.get('route_code',''), 'side':data.get('side',''),
                 'location':_location(root['src']), 'slope_id':target, 'slope_name':'',
                 'problem':root['problem'],'targets':root['targets'] if len(family)==1 else [],
                 'match':root['match'], 'identity_source':[],
                 'rows':[], 'gaps':[], 'source_count':0}
        groups.append(group)
        current = {}
        if target:
            profile = identity.profile(db,target)
            group['slope_name'] = profile['name']
            entries = attrs._stored(db,target)
            dossier = lib.detail(paths,slope_id=target,db=db,inputs=inputs,compact=True)
            revisions.append(lib.digest([profile['revision'],entries]))
            for r in entries:
                if r['status']=='adopted' and r['collection_kind']=='attribute' and not r['is_field_report']:
                    r['issues'] = attrs._record_issues(paths,r,dossier,checks)
                    current[attrs._record_key(r)] = r
        for item in family:
            revisions.append([item['id'],item['identity'],item['target_revision'],
                              {key:v['revision'] for key,v in item['members'].items()}])
            if not target and not item['reason'] and identity.compare(data,item['identity'])[1]:
                group['problem'] = '多份资料指向同一位置但编号或范围不一致，请分资料核实'
        subjects = dossier['subjects'] if target else []
        paths_by_id = {s['id']:s['display_path'] for s in subjects}
        incoming = _read_family(db,family,inputs.specs,checks,group,resolutions,subjects,current)
        group['worksites'] = [{'id':item['id'],'document':item['document'],'name':item['name'],
                               'number':_number_label(item),'snapshot_id':item['snapshot_id']}
                              for item in family]
        for link in group['subject_matches']:
            if link['id'] in resolutions:
                chosen=resolutions[link['id']]['subject_id']
                if chosen not in {v['id'] for v in link['choices']}:
                    raise _CONFLICT('局部对象已变化，请重新对照')
                used.add(link['id'])
        actions[gid] = {'family':family, 'options':{}, 'group':group}
        order = {k:i for i,k in enumerate(inputs.specs)}
        def position(k):
            record = current[k] if k in current else incoming[k][0]
            return order[record['field_code']], record['fact_scope']['subject']['part_raw'], record['item_key'], k
        for key in sorted(set(current) | set(incoming),key=position):
            old, values = current.get(key),incoming.get(key,[])
            spec = inputs.specs[(old or values[0])['field_code']]
            row, options = _row(group,key,old,values,spec)
            if row.get('subject_id') in paths_by_id:
                row['subject_label'] = paths_by_id[row['subject_id']]
            if spec['code']=='design_note':
                row['reason'] = '仅保留设计依据，不改变现状，不参与现状研判。'
            group['rows'].append(row)
            actions[gid]['options'].update(options)
        if not incoming and not target and group['identity_source'] and not group['problem']:
            # A document may establish a position but contain no other field.
            row_id = lib.digest([gid,'identity'])
            group['rows'].append({'id':row_id,'state':'new','section':'基本信息','label':'边坡位置',
                                  'value':group['name'],'source':group['identity_source'],
                                  'reason':'仅建立这处边坡身份，没有其他可填属性'})
            actions[gid]['options'][row_id] = {'identity_only':True}
        if not group['identity_source'] and incoming:
            group['sample_source'] = _cites(next(iter(incoming.values()))[0]['source'])
    if used != set(resolutions):
        raise _CONFLICT('局部对象与当前边坡或所属部位不符，请重新选择')
    result['groups'] = groups
    result['source_count'] += sum(g['source_count'] for g in groups)
    result['version'] = lib.digest([result, revisions, inputs.compiled['structure_hash'],body.get('targets',{}),resolutions])
    return result, actions


def _bind(db, paths, actor, action, inputs, choices):
    group = action['group']
    target = group['slope_id']
    # A skipped document must not become a source of the dossier or its analysis.
    selected = {v['source']['binding_id'] for c in choices for v in c.get('values', [])}
    for item in action['family']:
        if selected and selected.isdisjoint(item['members']):
            continue
        root = item['members'][item['id']]
        if root['slope_id']:
            if target != root['slope_id'] or not (root['identity_ready'] or item['reason']):
                raise _CONFLICT('归属已变化，请重新对照')
            if root['identity_ready']:
                continue
        reason = item['reason'] or ('确认编号及所属范围' if target else '核对原件后新建档案')
        binding = {'binding_id':root['id'], 'revision':root['revision'],'actor':actor,
                   'reason':reason, 'confirmed':True, 'slope_id':target,
                   'target_revision':item['target_revision'] or (1 if target else 0),
                   'name':item['name'], 'identity':item['identity']}
        if item['reason']:
            binding.update(conflict_confirmed=True,conflict_reason=reason)
        expected = {key:v['revision'] for key,v in item['members'].items()}
        if root['slope_id']:
            binding.update(include_related=True,related_revisions=expected)
            expected = None
        target = lib.bind_in_transaction(db,paths,binding,members=expected,inputs=inputs)
    return target


def _record(paths, actor, change, detail, inputs, existing, checks):
    old = change['old']
    values = change['values']
    if change['same']:
        record = deepcopy(old)
        for key in ('review','status','is_field_report','issues'):
            record.pop(key,None)
        record.update(revision=old['revision']+1,recorded_by=actor,reason='资料值相同，补充原文依据',created_at=lib.now())
        record['subject_path'] = values[0].get('subject_path',[])
        extra = values
    else:
        first = values[0]
        scope = deepcopy(first['fact_scope'])
        scope['subject']['canonical_object_id'] = detail['slope']['id']
        body = {**first,'fact_scope':scope,'actor':actor,'reason':'采用新资料替换原值' if old else '采用资料填写属性'}
        if old:
            body.update(record_id=old['record_id'],record_revision=old['revision'])
        record = attrs._build_record(paths,body,detail,inputs.compiled,existing,checks)
        record['candidate_reference'] = first['candidate_reference']
        extra = values[1:]
    record['related_paths'] = [path for v in values for path in v.get('related_paths',())]
    record['supporting_paths'] = [v['subject_path'] for v in extra if v.get('subject_path')
                                  and v['subject_path'] != record.get('subject_path')]
    for v in extra:
        checked = attrs._check_pdf(paths,v['source'],detail,checks)
        record.setdefault('supporting_sources',[]).append({**checked, **v['candidate_reference']})
    if attrs._record_key(record) != change['key']:
        raise _CONFLICT('采用项的范围已有变化，请重新核实')
    return record


def _commit(db, paths, body, inputs, checks):
    actor = attrs._text(body.get('actor'),'核对人',100)
    if body.get('confirmed') is not True:
        raise ValueError('请确认采用的值及其来源')
    plan = body.get('groups')
    if not isinstance(plan,list) or not plan:
        raise ValueError('请选择要采用的内容')
    result, actions = _preview(db,paths,body,inputs,checks)
    if result['version'] != body.get('version'):
        raise _CONFLICT('资料、档案或当前值已变化，请刷新后重新对照')
    slopes, seen = [], set()
    for selection in plan:
        if not isinstance(selection,dict) or set(selection) != {'id','accept'}:
            raise ValueError('只能从本次核对表选择要采用的项')
        gid, keys = selection['id'], selection['accept']
        action = actions.get(gid)
        if gid in seen or not action or action['group']['problem']:
            raise _CONFLICT('归属未确认或重复选择了同一处边坡')
        seen.add(gid)
        if not isinstance(keys,list) or not keys or any(k not in action['options'] for k in keys):
            raise _CONFLICT('采用项已变化或不属于本处边坡，请重新对照')
        choices = [action['options'][key] for key in keys]
        if len({c.get('key') for c in choices}) != len(keys):
            raise ValueError('同一项只能采用一个值')
        target = _bind(db,paths,actor,action,inputs,choices)
        detail = lib.detail(paths,slope_id=target,db=db,compact=True,inputs=inputs)
        records = attrs._stored(db,target)
        existing = {r['record_id']:r for r in records}
        selected = [c for c in choices if not c.get('identity_only')]
        proposed = [_record(paths,actor,c,detail,inputs,existing,checks) for c in selected]
        attrs.adopt_rows(db,inputs.compiled,records,proposed,method='form',operation=body['operation_id'])
        slopes.append({'id':target,'name':detail['identity']['name'],
                       'added':sum(not c['old'] for c in selected),
                       'supported':sum(c['same'] for c in selected),
                       'replaced':sum(c['old'] is not None and not c['same'] for c in selected),
                       'kept':sum(bool(row.get('old')) for row in action['group']['rows'])
                              -sum(c['old'] is not None and not c['same'] for c in selected)})
    return {'slopes':slopes, 'message':f'已保存 {len(slopes)} 处边坡，未选取的原值均保留'}


def handle(paths, body):
    if not isinstance(body,dict) or body.get('operation') not in ('preview','adopt'):
        raise ValueError('请选择查看填表结果或确认采用')
    allowed = {'operation','snapshot_id','run_id','route','slope_id','targets','resolutions','document_id'}
    preview = body['operation']=='preview'
    if not preview:
        allowed.update(('operation_id','actor','version','groups','confirmed'))
    if set(body)-allowed:
        raise ValueError('只能提交核对范围与采用选择')
    if preview and body.get('run_id') and not body.get('snapshot_id'):
        run = attrs._text(body['run_id'],'识别任务',250)
        route = body.get('route','agent')
        receipt = lib.receipt_for_run(paths,run,route) if run!='live' else None
        if not receipt or receipt.get('status')=='partial' and not receipt.get('cleaned'):
            receipt = lib.ingest_saved(paths,{'route':route,'run':run})
            if receipt.get('status')=='waiting':
                raise ValueError(receipt['message'])
            if not receipt.get('snapshots'):
                raise ValueError('、'.join(e['reason'] for e in receipt['errors']) or '没有有效资料')
        body = {**body,'run_id':receipt['run_id']}
    with lib.database(paths) as db, attrs.PdfChecks(paths,db=db) as checks:
        db.execute('BEGIN' if preview else 'BEGIN IMMEDIATE')
        inputs = lib.DetailInputs(db,paths)
        if preview:
            data,_ = _preview(db,paths,body,inputs,checks)
            if body.get('run_id'):
                data['run_id'] = body['run_id']
            return data
        return lib.confirm_once(db,body.get('operation_id'),body,lambda:_commit(db,paths,body,inputs,checks))
