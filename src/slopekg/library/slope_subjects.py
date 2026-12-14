"""Physical owners survive edits. Source-local object names never identify another PDF."""
import json
import uuid

from . import slope_library as lib
from .slope_identity import normalized


def catalog(db, slope_id):
    subjects = {r['id']:dict(r) for r in db.execute(
        'SELECT * FROM slope_subjects WHERE slope_id=? ORDER BY rowid', (slope_id,))}
    for subject in subjects.values():
        labels, seen = [], set()
        sid = subject['id']
        while sid:
            parent = subjects.get(sid)
            if not parent or sid in seen:
                raise ValueError('局部对象的父级归属不完整或循环')
            if 'display_path' in parent:
                labels.append(parent['display_path'])
                break
            seen.add(sid)
            labels.append(parent['label'])
            sid = parent['parent_id']
        subject['display_path'] = ' / '.join(reversed(labels))
    return list(subjects.values())


def _kind(kind):
    return {'危岩':'body','危岩体':'body','危岩块体':'body','rock':'body','block':'body',
            '设施':'facility','防护设施':'facility','结构面':'plane','节理':'plane',
            '分段':'segment','坡段':'segment','剖面':'section','profile':'section',
            '材料':'material','岩层':'material','灾点':'hazard_site','灾次':'event',
            '裂缝':'crack','监测点':'monitoring_point'}.get(kind, kind or 'part')


def _chain(db, binding, obj, members):
    """Find the physical path, dropping calculation/table wrappers."""
    if binding['id']==binding['group_id']:
        return binding['label'], []
    if members is not None:
        # Review already holds the immutable objects. Avoid re-reading and
        # decoding the whole dossier from SQLite for each local fact.
        objects = {member['snapshot']['object']['key']:(member,member['snapshot']['object'])
                   for member in members.values()}
    else:
        objects = {}
        for row in db.execute("""SELECT b.id,b.group_id,b.subject_id,r.payload
                FROM bindings b JOIN records r ON r.binding_id=b.id WHERE b.group_id=?""",
                (binding['group_id'],)):
            data = json.loads(row['payload'])
            objects[data['key']] = (row,data)
    path,seen=[],set()
    key=obj['key']
    while key in objects and key not in seen:
        seen.add(key)
        row,data=objects[key]
        if row['id']==row['group_id']:
            return data['label'], list(reversed(path))
        if data['kind'] not in ('calculation','计算','稳定性计算','table','表格'):
            name=data['object'].get('name') or data['object'].get('label')
            if not name or not name.strip():
                raise ValueError('局部对象缺少资料中的名称或部位')
            # Two same-name siblings need distinct evidence even in a single PDF.
            identical=sum(1 for _,x in objects.values() if x['parent']==data['parent'] and
                          x['kind']==data['kind'] and normalized(x['label'])==normalized(name))
            path.append((row['id'],row['subject_id'],_kind(data['kind']),name,
                         row['id'] if identical>1 else None))
        key=data['parent']
    raise ValueError('局部对象归属不完整或循环')


def _select(db, slope_id, anchor, kind, label, parent, linked):
    params=(slope_id, parent, kind, anchor)
    if linked:
        item=db.execute('SELECT * FROM slope_subjects WHERE slope_id=? AND id=?',(slope_id,linked)).fetchone()
        if not item or (item['parent_id'],item['kind'])!=(parent,kind):
            raise ValueError('来源局部对象的所属档案、类别或父对象已变化')
    else:
        item=db.execute('''SELECT * FROM slope_subjects WHERE slope_id=? AND parent_id IS ?
                       AND kind=? AND anchor=?''',params).fetchone()
    if not linked and slope_id and anchor.startswith('source:'):
        # A prior explicit cross-document confirmation retains the original
        # object's anchor. Reuse that binding only while it is still current.
        matches=db.execute('''SELECT DISTINCT s.* FROM bindings b
                  JOIN history h ON h.binding_id=b.id
                  JOIN slope_subjects s ON s.slope_id=b.slope_id AND s.id=b.subject_id
                  WHERE b.slope_id=? AND s.parent_id IS ? AND s.kind=?
                    AND json_extract(h.payload,'$.subject_basis')=?
                    AND json_extract(h.payload,'$.to_subject')=b.subject_id LIMIT 2''',params).fetchall()
        if len(matches)>1:
            raise ValueError('此资料对象已有多个归属记录，请先核实对应依据')
        if matches:
            item=matches[0]
    if item:
        return dict(item)
    # Releasing and correcting a PDF's slope may leave its former subject
    # referenced by historical values. Never move or reuse that other ID.
    seed=[anchor,kind,parent]
    candidate='subject_'+lib.digest(seed)
    if db.execute('SELECT 1 FROM slope_subjects WHERE id=?',(candidate,)).fetchone():
        used={r[0] for r in db.execute('SELECT id FROM slope_subjects WHERE anchor=?',(anchor,))}
        candidate='subject_'+lib.digest([*seed,sorted(used)])
    return {'id':candidate, 'kind':kind, 'label':label,
            'parent_id':parent,'anchor':anchor,'scope_revision':1}


def preview(db, slope_id, binding, obj, entry, spec, resolutions=None, *, members=None):
    """Non-writing subject resolution used by both review and commit."""
    from .slope_attributes import part_key
    scope=entry['fact_scope']
    owner=scope['subject']
    part=owner.get('part_raw','')
    root,path=_chain(db,binding,obj,members)
    # A report can contain many sites. No source-specific id or name crosses reports.
    origin=[binding['source_hash'],normalized(root)]
    pending=[]
    parent=None
    for bid,linked,kind,label,ambiguous in path:
        anchor='source:'+lib.digest([origin,normalized(label),ambiguous])
        resolution=(resolutions or {}).get(bid)
        reason=''
        if resolution is not None:
            if linked or not slope_id or not isinstance(resolution,dict):
                raise ValueError('只可对当前档案中尚未关联的资料对象核实归属')
            linked,reason=resolution.get('subject_id'),resolution.get('reason')
            if (not isinstance(linked,str) or not linked.strip() or not isinstance(reason,str)
                    or not reason.strip() or len(reason)>4000):
                raise ValueError('请指定已有对象及判断同一实物的原文依据')
        item=_select(db,slope_id,anchor,kind,label,parent,linked)
        pending.append({**item,'binding_id':bid,'source_anchor':anchor,'resolution_reason':reason.strip()})
        parent=item['id']
    requested=spec.get('subject_kind')
    label=entry.get('item_key') or part or root
    if not requested and not path and (part_key(part) or scope.get('scope_kind')=='local'):
        requested='part'
    if requested and (not path or path[-1][2]!=requested):
        if requested=='hazard_site' and path and path[-1][2]=='event' and spec['code'].startswith('disaster_history.'):
            pass
        else:
            if not label.strip():
                raise ValueError('需明确局部对象的名称或位置')
            anchor='detail:'+lib.digest([origin,requested,normalized(label)])
            item=_select(db,slope_id,anchor,requested,label,parent,None)
            pending.append(item)
    if not pending:
        return {'subject_id':None}
    scope['scope_kind']='local'
    return {'subject_id':pending[-1]['id'],'subject':pending[-1],'subject_path':pending,
            'subject_scope_revision':pending[-1]['scope_revision']}


def _manual_anchor(kind, label):
    return 'manual:'+lib.digest([kind,normalized(label)])


def prepare(body, record, spec, detail, previous):
    """Attach a validated draft from recognition or resolve a manual object."""
    scope=record['fact_scope']
    owner=scope['subject']
    subject_id=body.get('subject_id', (previous or {}).get('subject_id'))
    path=body.get('subject_path',[])
    if path:
        if not body.get('candidate_reference') or path[-1]['id']!=subject_id:
            raise ValueError('资料局部对象未经核对')
        record['subject_path']=path
        subject=path[-1]
    elif subject_id:
        subject=next((s for s in detail['subjects'] if s['id']==subject_id),None)
        if not subject:
            raise ValueError('局部对象不属于此处边坡')
    else:
        from .slope_attributes import part_key
        part=owner.get('part_raw','')
        kind=spec.get('subject_kind') or ('part' if part_key(part) or scope.get('scope_kind')=='local' else '')
        if not kind:
            if owner.get('subject_id'):
                raise ValueError('请明确选择本坡的局部对象')
            record['subject_id']=None
            return
        label=record['item_key'] or part
        if not label:
            raise ValueError('请填写局部对象或适用部位')
        # Editing an existing value carries its stable owner. A newly registered manual
        # item can be used again through its explicit ID or the same manual item key.
        anchor=_manual_anchor(kind,label)
        subject=next((s for s in detail['subjects'] if s['anchor']==anchor and s['kind']==kind
                      and not s['parent_id'] and normalized(s['label'])==normalized(label)),None)
        if not subject:
            subject={'id':'subject_'+uuid.uuid4().hex, 'kind':kind, 'label':label,
                     'anchor':anchor, 'parent_id':None, 'scope_revision':1}
            record['subject_path']=[subject]
    allowed={spec.get('subject_kind')}
    if spec['code'] in ('disaster_history.affected_length_m','disaster_history.severity'):
        allowed.add('event')
    if spec.get('subject_kind') and subject['kind'] not in allowed:
        raise ValueError('此字段不能挂到所选局部对象类型')
    if owner.get('subject_id') and owner['subject_id']!=subject['id']:
        raise ValueError('观察对象与实际归属不一致')
    scope['scope_kind']='local'
    record.update(subject_id=subject['id'],subject_scope_revision=subject['scope_revision'])


def ancestry(db, slope_id, subject_id):
    chain={}
    while subject_id:
        if subject_id in chain:
            raise ValueError('局部对象归属不能构成循环')
        row=db.execute('SELECT parent_id,scope_revision FROM slope_subjects WHERE slope_id=? AND id=?',
                       (slope_id,subject_id)).fetchone()
        if not row:
            raise ValueError('局部对象不存在或属于其他边坡')
        chain[subject_id]=row['scope_revision']
        subject_id=row['parent_id']
    return chain


def persist(db,record):
    """Called in the same write transaction as the value and its sources."""
    slope=record['slope_id']
    primary=record.pop('subject_path',[])
    paths=[primary,*record.pop('supporting_paths',[])]
    for path in paths:
        if path and path[-1]['id']!=record.get('subject_id'):
            raise ValueError('补充依据与采用值必须指向同一局部对象')
    for item in (i for path in paths for i in path):
        current=db.execute('SELECT * FROM slope_subjects WHERE id=?',(item['id'],)).fetchone()
        if current:
            if (current['slope_id']!=slope or any(current[k]!=item[k]
                    for k in ('kind','scope_revision','parent_id','anchor'))):
                raise ValueError('局部对象归属已变化，请重新核对')
        else:
            db.execute('''INSERT INTO slope_subjects(id,slope_id,parent_id,kind,label,anchor)
                        VALUES(?,?,?,?,?,?)''',
                       (item['id'],slope,item['parent_id'],item['kind'],item['label'],item['anchor']))
        if item.get('binding_id'):
            bid=item['binding_id']
            bound=db.execute('SELECT * FROM bindings WHERE id=?',(bid,)).fetchone()
            if not bound or bound['slope_id']!=slope or bound['subject_id'] not in (None,item['id']):
                raise ValueError('资料与局部对象不在同一归属范围')
            if not bound['subject_id']:
                db.execute('UPDATE bindings SET subject_id=? WHERE id=?',(item['id'],bid))
                hist=db.execute('SELECT id,payload FROM history WHERE binding_id=? ORDER BY id DESC LIMIT 1',(bid,)).fetchone()
                if not hist:
                    raise ValueError('局部对象缺少来源归属核对记录')
                payload=json.loads(hist['payload'])
                payload.update(from_subject=None,to_subject=item['id'],subject_basis=item.get('source_anchor'),
                               subject_reason=item.get('resolution_reason') or '依据当前资料中的实体归属和部位',
                               subject_record=record['record_id'])
                payload.update(action='confirm_subject',at=lib.now(),actor=record['recorded_by'])
                db.execute('INSERT INTO history(binding_id,created_at,payload) VALUES(?,?,?)',
                           (bid,payload['at'],lib.encoded(payload)))
    sid=record.get('subject_id')
    if sid:
        chain=ancestry(db,slope,sid)
        if chain[sid]!=record.get('subject_scope_revision'):
            raise ValueError('局部对象的适用范围已变化，请重新核对')
        record['subject_ancestry']=chain


def revise(db, slope_id, body, actor, reason):
    """Renaming keeps scope. Moving an object changes its own and every child's applicable evidence."""
    item=db.execute('SELECT * FROM slope_subjects WHERE slope_id=? AND id=?',
                    (slope_id,body.get('subject_id'))).fetchone()
    if not item or type(body.get('subject_revision'))!=int or item['revision']!=body['subject_revision']:
        raise ValueError('局部对象已变化，请重新核对')
    label=body.get('label',item['label'])
    if not isinstance(label,str) or not label.strip() or len(label)>500:
        raise ValueError('请填写有效的局部名称')
    parent=body.get('parent_id',item['parent_id']) or None
    if item['id'] in ancestry(db,slope_id,parent):
        raise ValueError('所选父对象会导致局部归属循环')
    if parent!=item['parent_id'] and db.execute(
            'SELECT 1 FROM bindings WHERE slope_id=? AND subject_id=?',(slope_id,item['id'])).fetchone():
        raise ValueError('该对象已有资料归属，请先从相应资料工点解除错误关联，再核对父对象')
    changes={k:{'before':item[k],'after':v} for k,v in [('label',label.strip()),('parent_id',parent)]
             if item[k]!=v}
    if not changes:
        raise ValueError('局部对象名称和归属均未修改')
    next_rev=item['revision']+1
    scope=next_rev if 'parent_id' in changes else item['scope_revision']
    anchor=item['anchor']
    if (anchor or '').startswith('manual:'):
        # A manual shorthand belongs to the current name within one parent.
        # A PDF anchor, in contrast, reflects the immutable source wording.
        anchor=_manual_anchor(item['kind'],label)
        if db.execute('''SELECT 1 FROM slope_subjects WHERE slope_id=? AND parent_id IS ?
                      AND kind=? AND anchor=? AND id<>?''',
                      (slope_id,parent,item['kind'],anchor,item['id'])).fetchone():
            raise ValueError('同级已有同名手工对象，请使用可区分的名称')
    db.execute('UPDATE slope_subjects SET label=?,parent_id=?,anchor=?,revision=?,scope_revision=? WHERE id=?',
               (label.strip(),parent,anchor,next_rev,scope,item['id']))
    event={'subject_id':item['id'],'subject_label':label.strip(),'at':lib.now(),
           'actor':actor,'reason':reason,'changes':changes}
    db.execute('INSERT INTO slope_identity_events(slope_id,at,payload) VALUES(?,?,?)',
               (slope_id,event['at'],lib.encoded(event)))
