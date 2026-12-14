"""Cross-document review. Only explicit decisions can change dossier attributes."""
from collections import Counter, defaultdict
from copy import deepcopy
import json
import re
import sqlite3
import unicodedata

from . import slope_attributes as attrs, slope_library as lib, attribute_journal as journal
from .slope_identity import IdentityConflict

# These aliases pair source excerpts for review only. They never create a dictionary mapping.
_ALIASES = {'分布位置':'位置', '稳定性系数FS':'稳定系数', '稳定性系数':'稳定系数',
            '稳定性评价':'稳定状态', '单个危岩体稳定性评价':'稳定状态', '地层岩性':'岩性'}


def _clean(value):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', str(value if value is not None else ''))).upper()


def _field(code, label):
    if code:
        return code
    label = re.sub(r'\((?:表[\d.\-]+|倾向∠倾角|(?:天然|饱和)(?:状态|工况))\)', '', _clean(label))
    return 'raw:' + _ALIASES.get(label, label)


def _object(label, kind):
    # Preserve local member identifiers. Never match a point or discontinuity to the slope.
    text = _clean(label)
    match = re.search(r'(?:危岩体|节理面?|控制点|岩层面)\(?([A-Z]+[0-9]+|[A-Z]{2,})(?![A-Z0-9])', text)
    if match:
        return re.sub(r'^.*?(危岩体|节理面?|控制点|岩层面)\(?$', r'\1', text[:match.start(1)]).replace('节理面','节理') + match[1]
    if kind in {'slope','hazard_slope','边坡','灾害点','hazard','hazard_body'} or re.search(r'(边坡|危岩体)$',text):
        return ''
    return text


def _scope(field, part, condition, time):
    text = _clean(str(field)+' '+str(part)+' '+str(condition))
    # Station labels and internal extraction IDs are not shared part identifiers.
    side = tuple(sorted(set(re.findall('上边坡|下边坡|坡顶|坡脚|坡腰|坡体中部|最大|最小|平均',text))))
    scenario = tuple(sorted(set(re.findall('治理前|治理后|天然|饱和|暴雨|地震|雨季|施工期|运营期',text))))
    if not side and part and not re.search(r'K\d+\+|^(整体|整体边坡|整坡|全坡|边坡|单个危岩体.*|危岩体\w+|节理.*|岩层面)$',_clean(part)):
        side = (_clean(part),)
    return side, scenario, _clean(time)


def _value(value, unit, condition):
    if isinstance(value, (dict,list,bool)):
        return (lib.encoded(value),_clean(unit),'')
    text = _clean(value).replace('º','°').replace('～','~')
    unit = {'DEGREE':'°','度':'°','米':'M'}.get(_clean(unit),_clean(unit))
    if unit and text.endswith(unit):
        text = text[:-len(unit)]
    approx = '约' in text or str(condition).strip() == '约'
    text = re.sub(r'^最大(?=约?\d)|^最小(?=约?\d)', '', text).removeprefix('约')
    text = re.sub(r'^倾向(\d+(?:\.\d+)?)°/倾角(\d+(?:\.\d+)?)$', r'\1°∠\2', text)
    if re.fullmatch(r'\d+(?:\.\d+)?[~–—-]\d+(?:\.\d+)?', text):
        text = re.sub('[~–—]', '-', text)
    return text,unit,approx


def _entry(row, labels, *, adopted=False):
    source = row['source']
    label, kind, document, ready = labels.get(source.get('binding_id'), ('','',source.get('kind'), True))
    original = (row.get('candidate_reference') or {}) if adopted else row
    raw = original.get('reported_scope') or {}
    scope = row.get('fact_scope') or {}
    field = original.get('raw_field') or row.get('field_label') or '未命名'
    part = (scope.get('subject') or {}).get('part_raw') or raw.get('scope') or ''
    condition = (scope.get('scenario') or {}).get('raw') or raw.get('condition') or ''
    # Recognition "time" can be a report date or a condition, not an observation.
    observation = scope.get('observation_time') or {}
    time = observation.get('raw') or source.get('observed_at') or ''
    period = (observation.get('start') or time,observation.get('end') or time)
    obj = _object(label, kind)
    code = row.get('field_code')
    refs = source.get('references') or [source]
    display = dict(field=field, value=row['raw_value'], unit=row.get('unit',''), part=part, condition=condition,
                   time=time, time_hint=raw.get('time') or '', object=label, document=source.get('document') or document, adopted=adopted,
                   source_hash=source.get('source_hash'), references=[
                       dict(page=e.get('physical_page'), quote=e.get('quote') or e.get('original_description','')) for e in refs])
    return dict(row=row, display=display, key=(obj,_field(code,field)), ready=ready and not row.get('issues'),
                scope=(_scope(field,part,condition,period), (scope.get('scenario') or {}).get('code') or ''),
                value=_value(row['raw_value'],row.get('unit'),condition))


def _compare(new, options):
    """Ambiguous assignments have no write target, even if one of their values happens to agree."""
    if not options:
        return 'new', [], '已有资料中未找到对应项'
    aligned = [x for x in options if x['scope'] == new['scope']]
    if not aligned:
        return 'review', options, '部位、工况或观测时间不同，不能直接替换'
    adopted = [x for x in aligned if x['display']['adopted']]
    if len(adopted)>1 or (not adopted and len(aligned)>1):
        return 'review', aligned, '已有多条可能对应的记录，请分别核对'
    old = (adopted or aligned)[0]
    other = [x for x in aligned if x is not old]
    aligned = [old,*other]
    if any(x['value']!=old['value'] for x in other):
        return 'review', aligned, '已有档案和其他来源表述不同，请核对各自依据'
    if not old['ready'] or not new['ready']:
        return 'review', aligned, '归属或原文仍有疑点'
    hints = {_clean(e['display']['time_hint']) for e in (old,new) if e['display']['time_hint']}
    if len(hints)>1:
        return 'review', aligned, '提取的时间线索不同，请核实是否属于同一时期'
    if old['value'][1] != new['value'][1]:
        return 'review', aligned, '单位不同或缺失，请核对'
    if old['value'][0] == new['value'][0]:
        if old['value'][2] != new['value'][2]:
            return 'review', aligned, '数值相同，但“约”等限定词不同'
        return 'same', aligned, '取值一致，请核对原文和适用范围'
    if any(value.startswith(other+'(') for value,other in ((old['value'][0],new['value'][0]),(new['value'][0],old['value'][0]))):
        return 'review', aligned, '一份原值含附加说明，请核对限定条件'
    return 'conflict', aligned, '取值或表述不同，请核对是否属于同一观测'


def _identity_value(target, entry):
    """Presentation only. Registered location fields have their own review process."""
    obj, code = entry['key']
    if obj:
        return None
    profile = target['identity']['attributes']
    if code == 'slope_name':
        return target['slope']['name']
    if code in ('start_station','end_station'):
        metres = profile.get(code+'_m')
        if metres is not None:
            km, rest = divmod(float(metres),1000)
            return f'K{int(km)}+{rest:010.6f}'.rstrip('0').rstrip('.')
    if code in ('route_code','side'):
        return profile.get(code)


def _assessments(paths, sid):
    """Look only at the selected dossier in the daily workspace. No creation of empty databases."""
    path = paths.output_dir/'assessment-workspace'/'assessment.sqlite'
    if not path.exists():
        return []
    from contextlib import closing
    results = []
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)) as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for name in ('hybrid_case','assessment_case'):
            if name not in tables:
                continue
            for key,payload in db.execute('SELECT record_id,payload FROM '+name):
                case = json.loads(payload)
                if sid not in (case.get('workspace_slope_id'),case.get('slope_id')):
                    continue
                refs = (case.get('packet') or {}).get('evidence') or []
                results.append(dict(id=key, kind=name, at=case.get('created_at',''), reason=case.get('reason',''),
                                    records=sorted({r['attribute_record_id'] for r in refs if r.get('attribute_record_id')})))
    return sorted(results,key=lambda r:(r['at'],r['id']), reverse=True)


def _plan(paths, db, checks, body):
    sid, bid = body.get('slope_id'), body.get('binding_id')
    creating = body.get('create') is True
    if (not isinstance(sid,str) or bool(sid)==creating or not isinstance(bid,str) or not bid or body.get('release')
            or type(body.get('include_related',False)) is not bool):
        raise ValueError('请指定待关联资料，并选择新建或已有档案')
    inputs = lib.DetailInputs(db,paths)
    group = lib.detail(paths,db=db,inputs=inputs,binding_id=bid,compact=True)
    members = [s for s in group['sources'] if s['id']==bid or body.get('include_related')]
    primary = next((s for s in members if s['id']==bid),None)
    if (not primary or primary['slope_id'] or any(not s['versions'] or s['source_hash']!=primary['source_hash'] for s in members)
            or (body.get('include_related') and not primary['group_id'])):
        raise IdentityConflict('归属已变化，请重新打开资料')
    snapshot = body.get('snapshot_id')
    if not snapshot or any(s['versions'][0]['id']!=snapshot for s in members):
        raise IdentityConflict('识别资料已有更新，或关联范围跨越不同资料，请打开最新资料核对')
    if (primary['revision'] != body.get('revision')
            or (body.get('include_related') and body.get('related_revisions')!={s['id']:s['revision'] for s in members})):
        raise IdentityConflict('位置或关联范围已变化，请重新核对')
    if creating:
        from .slope_identity import source_identity
        name, location, conflicts = lib.check_new_identity(db,source_identity(db,primary),body)
        labels = {s['id']:(s['label'],s['versions'][0]['object'].get('kind'),s['versions'][0]['document'],True)
                  for s in members}
        rows = []
        for c in attrs._candidates({'sources':members},inputs.compiled,[]):
            blocker = attrs.candidate_blocker(c,inputs.compiled,checks=checks,allow_unbound=True)
            rows.append(dict(id=c['candidate_id'],after=_entry(c,labels)['display'],field_label=c['field_label'],
                             blocker=blocker,choices=['keep'] if blocker else ['keep','add'],default='keep'))
        result = dict(create=True,name=name,identity=location,conflicts=conflicts,members=len(members),rows=rows)
        result['version'] = lib.digest([bid,snapshot,inputs.compiled['fingerprint'],
                                        [(s['id'],s['revision']) for s in members],result])
        return result
    target = lib.detail(paths,db=db,inputs=inputs,slope_id=sid,compact=True)
    if target['identity']['revision'] != body.get('target_revision'):
        raise IdentityConflict('目标档案已变化，请重新核对')
    entries,reviews = attrs._stored(db,sid)
    view = attrs._view(paths,target,entries,reviews,inputs.compiled,checks)
    labels = {s['id']:(s['label'],s['versions'][0]['object'].get('kind'),s['versions'][0]['document'],s['identity_ready'])
              for s in target['sources']+members if s['versions']}
    for s in members:
        # Proposed association for comparison only; actual writes recheck the complete binding.
        labels[s['id']] = (*labels[s['id']][:3],True)
    previous = [_entry(r,labels,adopted=True) for r in view['adopted_records'] if r['collection_kind']=='attribute']
    previous += [_entry(c,labels) for c in view['candidates'] if not c['existing_record_id']]
    incoming = [_entry(c,labels) for c in attrs._candidates({'sources':members},inputs.compiled,entries)]
    index = defaultdict(list)
    for entry in previous:
        index[entry['key']].append(entry)
    counts = Counter((e['key'],e['scope']) for e in incoming)
    rows, seen = [], set()
    for entry in incoming:
        c = entry['row']
        status, matches, why = _compare(entry,index[entry['key']])
        if counts[entry['key'],entry['scope']] > 1 or c['issues']:
            status, why = 'review','新资料有多个候选或原文疑点，请逐项核对'
        seen.update(id(x) for x in matches)
        blocker = attrs.candidate_blocker(c,inputs.compiled,checks=checks,allow_unbound=True)
        before = [x['display'] for x in matches]
        registered = None if matches else _identity_value(target,entry)
        if registered:
            before.append(dict(identity=True, field=entry['display']['field'], object=target['slope']['name'],
                               value=registered, unit='', references=[], adopted=False))
            status = 'same' if status=='new' and _clean(registered)==_clean(c['raw_value']) else 'review'
            why = '与档案登记一致' if status=='same' else '请核对名称或位置差异'
            blocker = '沿用原登记，名称和位置请在边坡信息中单独修改'
        old = next((x['row'] for x in matches if x['display']['adopted']), None)
        choices = ['keep']
        default = 'keep'
        if not blocker:
            if old and old['is_latest'] and old['admissible'] and status in ('same','conflict'):
                choices.append('support' if status=='same' else 'replace')
                if status=='same':
                    default = 'support'
            elif not old and status in ('new','same','conflict'):
                choices.append('add')
                if status=='new':
                    default = 'add'
            if status in ('conflict','review') and matches:
                choices.append('separate')
        rows.append(dict(id=c['candidate_id'], status=status, before=before,
                         after=entry['display'], record_id=old['record_id'] if old else '', reason=why,
                         blocker=blocker, choices=choices, default=default))
    for old in previous:
        if id(old) not in seen:
            rows.append(dict(status='old',before=[old['display']],after=None,reason='本次未提取到对应项，保留原记录'))
    result = dict(name=target['slope']['name'],members=len(members),rows=rows, assessments=_assessments(paths,sid))
    result['version'] = lib.digest([sid,bid,snapshot,view['version'],[(s['id'],s['revision']) for s in members],result])
    return result


def preview(paths, body):
    with lib.database(paths) as db, attrs.PdfChecks(paths,db=db) as checks:
        db.execute('BEGIN')
        return _plan(paths,db,checks,body)


def commit(paths, body):
    from .slope_identity import reviewer
    actor,reason = reviewer(body)
    decisions = body.get('decisions')
    if body.get('merge_confirmed') is not True or not isinstance(decisions,dict):
        raise ValueError('请核对并确认本次保存清单')
    with lib.database(paths) as db, attrs.PdfChecks(paths,db=db) as checks:
        db.execute('BEGIN IMMEDIATE')
        plan = _plan(paths,db,checks,body)
        if plan['version'] != body.get('version'):
            raise attrs.AttributeConflict('资料、档案或评估记录已变化，请重新对照')
        rows = {r['id']:r for r in plan['rows'] if r['after']}
        if decisions.keys() != rows.keys():
            raise ValueError('清单与本次核对范围不一致')
        creating = plan.get('create',False)
        if creating and not any(isinstance(d,dict) and d.get('action')=='add' for d in decisions.values()):
            if body.get('identity_only') is not True:
                raise ValueError('未选中属性，请明确确认只建档并关联原文')
        elif body.get('identity_only'):
            raise ValueError('选择了属性，请重新核对保存范围')
        sid = lib.bind_in_transaction(db,paths,body)
        detail = lib.detail(paths,db=db,slope_id=sid,compact=True)
        compiled = attrs.attribute_contract.contract(paths)
        entries,reviews = attrs._stored(db,sid)
        active = [r for r in attrs._decorated(entries,reviews) if r['is_effective']]
        records = {r['record_id']:r for r in entries}
        candidates = {c['candidate_id']:c for c in attrs._candidates(detail,compiled,entries)}
        proposed, modified, actions = [], set(), {}
        operation = journal.operation_id()
        for key,item in rows.items():
            choice = decisions[key]
            action = choice.get('action') if isinstance(choice,dict) else None
            if action not in item['choices']:
                raise ValueError('无效处理方式，请重新核对')
            if set(choice) - ({'action','raw_value','unit'} if creating and action=='add' else {'action','part'}):
                raise ValueError('提交的属性修改超出本次核对范围')
            actions[key] = action
            if action=='keep':
                continue
            if key not in candidates:
                raise attrs.AttributeConflict('资料范围已变化，请重新核对')
            arg = {'candidate_id':key}
            if creating:
                for field in ('raw_value','unit'):
                    if field in choice:
                        if not isinstance(choice[field],str):
                            raise ValueError('请核对属性值和单位')
                        arg[field] = choice[field].strip()
            if action=='separate':
                arg['part_note'] = attrs._text(choice.get('part'),'分别保留时的独立部位或观测标识',300)
            new = attrs._batch_item(paths,arg,detail,compiled,candidates,records,checks,actor,reason)
            if action in ('support','replace'):
                rid = item['record_id']
                if rid in modified:
                    raise attrs.AttributeConflict('同一属性有多条新记录，请分别核对')
                modified.add(rid)
                old = records[rid]
                if old['field_code']!=new['field_code'] or attrs._record_issues(paths,old,detail,checks):
                    raise attrs.AttributeConflict('已有属性来源或归属存在问题，请单独核对')
                if action=='support':
                    ref = {**new['source'],'candidate_id':key}
                    new = deepcopy(old)
                    new.setdefault('supporting_sources',[]).append(ref)
                else:
                    new.update(record_id=rid, item_key=old['item_key'],fact_scope=old['fact_scope'])
                new.update(revision=old['revision']+1,recorded_by=actor,reason=reason,created_at=lib.now())
            proposed.append(new)
        attrs._check_batch_conflicts(active,proposed)
        for row in proposed:
            journal.insert(db,row,operation)
            attrs._insert_review(db,row,'adopt',actor,reason,method='batch')
        event = db.execute('SELECT id,payload FROM history WHERE binding_id=? ORDER BY id DESC LIMIT 1',
                           (body['binding_id'],)).fetchone()
        history = json.loads(event['payload'])
        history['merge'] = dict(operation_id=operation,snapshot_id=body['snapshot_id'], decisions=actions)
        db.execute('UPDATE history SET payload=? WHERE id=?',(lib.encoded(history),event['id']))
        return dict(slope=detail['slope'],created=creating,members=plan['members'],counts=dict(Counter(actions.values())))
