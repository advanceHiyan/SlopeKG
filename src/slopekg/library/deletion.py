"""Explicit dependency previews and resumable, physical deletion of business data.

Only server-discovered paths and row identities enter a deletion operation.
No full data backup or recycle bin is created.
"""
from contextlib import contextmanager, closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import threading
import uuid
from urllib.parse import urlencode

from ..core.storage import read_json, write_json, write_jsonl
from ..core.task_state import ACTIVE, alive
from ..core.file_cleanup import unlink_owned_file
from .reference_index import ReferenceIndex, reference_tokens
from .record_presentation import RESULT_TABLES, assessment_items, assessment_label, assessment_context, independent_summary, slope_names, filename

LOCK = threading.RLock()
LOCAL = threading.local()
ROUTES = {'agent':'agent-recognition', 'document':'document-recognition',
          'knowledge':'knowledge-recognition', 'visual':'recognition', 'basic':''}
DBS = ('slope-library/library.sqlite3', 'assessment-workspace/assessment.sqlite',
       'assessment-pilot/assessment.sqlite', 'assessment-debug/assessment.sqlite')


def canonical(value): return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
def digest(value): return hashlib.sha256(canonical(value).encode()).hexdigest()
def now(): return datetime.now(timezone.utc).isoformat()
def ref(kind, id, route=''): return {'kind':kind, 'id':str(id), 'route':route}
def key(target): return canonical(ref(target['kind'], target['id'], target.get('route','')))


def slope_targets(target):
    """Expand a bounded, explicit selection; never interpret an empty set as all."""
    if target.get('kind') != 'slope_batch':return [target]
    try: ids=json.loads(target['id'])
    except (ValueError, TypeError, KeyError):raise ValueError('无效边坡选择')
    if not isinstance(ids,list) or not 1 <= len(ids) <= 5000 or any(not isinstance(i,str) or not i for i in ids):
        raise ValueError('请选择 1 至 5000 处边坡')
    return [ref('slope',i) for i in sorted(set(ids))]


@contextmanager
def guard(paths):
    """Serialize application writers and deletion across processes, without stale locks."""
    if not LOCK.acquire(timeout=5):
        raise ValueError('其他操作正在写入或清理资料，请稍后重试')
    try:
        depth = getattr(LOCAL, 'depth', 0)
        if depth:
            LOCAL.depth = depth + 1
            try: yield
            finally: LOCAL.depth = depth
            return
        folder=paths.output_dir/'maintenance'; folder.mkdir(parents=True, exist_ok=True)
        with (folder/'.write.lock').open('a+b') as file:
            if file.tell()==0: file.write(b'0'); file.flush()
            file.seek(0)
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            LOCAL.depth = 1
            try: yield
            finally:
                LOCAL.depth = 0
                file.seek(0)
                if os.name=='nt': msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
                else: fcntl.flock(file.fileno(), fcntl.LOCK_UN)

    finally:
        LOCK.release()


def blocked_ids(paths, kind):
    folder=paths.output_dir/'maintenance'
    values=read_json(folder/'deleted.json', {})
    result={x['id'] for x in values.values() if x['kind']==kind}
    for file in (folder/'pending').glob('*.json'):
        item=read_json(file,{})
        target=item.get('target',{})
        for selected in slope_targets(target):
            if selected.get('kind')==kind: result.add(selected['id'])
    return result


def cleanup_reason(error):
    if 'WinError 32' in error or 'WinError 33' in error:
        return '文件正被其他程序占用，请关闭占用程序后重试。'
    if 'WinError 5' in error or 'PermissionError' in error or '[Errno 13]' in error:
        return '任务文件无法删除，请重试；仍失败时请检查文件权限或占用。'
    if len(error) < 100 and not any(c in error for c in ('\\', 'Traceback', '[Errno', '[WinError')):
        return error or '上次清理未完成，请重试。'
    return '清理文件或记录时出错，请重试。'


def pending_operations(paths):
    result=[]
    for file in sorted((paths.output_dir/'maintenance/pending').glob('*.json')):
        item=read_json(file,{})
        target=item.get('target',{})
        error=item.get('error','')
        result.append({'id':file.stem, 'target':target, 'status':item.get('status','pending'),
                       'label':item.get('plan',{}).get('label') or target.get('id','待清理记录'),
                       'url':target_url(target), 'error':error, 'reason':cleanup_reason(error)})
    return result


class CleanupPending(ValueError):
    def __init__(self, operations):
        self.operations=operations
        super().__init__('上次删除尚未完成，暂时无法读取或修改相关资料。请先重试清理。')


def error_response(error):
    result={'error':str(error)}
    if isinstance(error,CleanupPending):
        result.update(error_type='cleanup_pending',pending_cleanup=error.operations)
    return result


def check_writes(paths):
    pending=pending_operations(paths)
    if pending: raise CleanupPending(pending)


def _safe(paths, path, owned_roots=()):
    path=Path(path).absolute()
    base=paths.output_dir.resolve()
    roots=[base]
    for owned in owned_roots:
        root=Path(owned).absolute()
        if (root.is_relative_to((paths.root/'outputs').resolve()) and root.parent.name=='runs'
                and root.name.startswith('agent-')):roots.append(root)
    if path==base or not any(path.is_relative_to(root) for root in roots): raise ValueError('删除路径不在业务输出范围内')
    # Do not follow any ancestor junction. The target itself can be a junction.
    if path.parent.resolve()!=path.parent: raise ValueError('删除路径的上级目录是链接')
    return path


def _remove(paths, path, owned_roots=()):
    path=_safe(paths,path,owned_roots)
    try: info=path.lstat()
    except FileNotFoundError: return
    link=stat.S_ISLNK(info.st_mode) or bool(getattr(info,'st_file_attributes',0)&getattr(stat,'FILE_ATTRIBUTE_REPARSE_POINT',0))
    if link:
        if stat.S_ISDIR(info.st_mode): path.rmdir()
        else: path.unlink()
    elif stat.S_ISDIR(info.st_mode):
        for child in path.iterdir(): _remove(paths,child,owned_roots)
        path.rmdir()
    else: unlink_owned_file(path)


def _tables(paths, include=None):
    result={}
    for relative in DBS:
        file=paths.output_dir/relative
        if not file.is_file(): continue
        with closing(sqlite3.connect(file.resolve().as_uri()+'?mode=ro',uri=True)) as db:
            db.row_factory=sqlite3.Row
            if relative == DBS[0] and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='attribute_versions'").fetchone():
                raise ValueError('请先打开边坡资料库完成属性迁移，再管理记录')
            result[relative]={}
            for row in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
                name=row[0]
                if include is not None and name not in include:continue
                result[relative][name]=[dict(r) for r in db.execute('SELECT * FROM "'+name+'"')]
    return result


def _payload(row):
    try: return json.loads(row.get('payload','{}'))
    except ValueError: return {}


def _references(value, ids):
    return bool(ids) and not reference_tokens(value).isdisjoint(ids)


def _task_rows(paths):
    found={}
    route_labels={'basic':'基读','agent':'智能识别','document':'整读','knowledge':'知联','visual':'视读'}
    for route, name in ROUTES.items():
        base=paths.output_dir/name
        files=([base/'pipeline_state.basic.json'] if route=='basic' else
               [base/'run.json', *sorted((base/'history').glob('*.json')),
                *sorted((base/'runs').glob('*/run.json'))])
        for file in files:
            run=read_json(file,{})
            if not run: continue
            rid=str(run.get('run_id') or run.get('started_at') or run.get('updated_at') or run.get('built_at') or digest(run))
            item=found.setdefault((route,rid), {'target':ref('task',rid,route),'label':'、'.join(d.get('name') or filename(d.get('path','')) for d in run.get('documents',[])) or route_labels[route]+'任务', 'run':run,'files':[],'roots':[]})
            if not any(run.get(k) for k in ('run_id','started_at','updated_at','built_at')):item.setdefault('aliases',[]).append('live')
            item['files'].append(str(file))
            if route=='agent' and run.get('run_directory'):
                root=Path(run['run_directory'])
                if root.is_absolute() and root.name==rid and root.parent.name=='runs' and str(root) not in item['roots']:item['roots'].append(str(root))
                if file.parent.name==rid and file.parent.parent.name=='runs' and str(file.parent) not in item['roots']:item['roots'].append(str(file.parent))
    for file in (paths.output_dir/'debug-history').glob('*/record.json'):
        meta=read_json(file,{})
        route=meta.get('route')
        if route not in ROUTES: continue
        run=read_json(file.parent/'prediction/run.json',{})
        rid='history-'+str(meta['id'])
        original=str(run.get('run_id') or run.get('started_at') or run.get('updated_at') or '')
        if (route,original) in found:
            item=found[(route,original)];item['roots'].append(str(file.parent));item.setdefault('aliases',[]).extend([rid,str(meta['id'])])
        else:
            found[(route,rid)]={'target':ref('task',rid,route),'label':meta.get('label') or route_labels[route]+'历史任务','run':run,
                'files':[str(file)],'roots':[str(file.parent)],'meta':meta,'aliases':[str(meta['id']),original or 'live']}
    # A job may fail before the route creates its first run file.
    for file in (paths.output_dir/'jobs/recognition').glob('*.json'):
        job=read_json(file,{})
        route=job.get('options',{}).get('recognizer','basic')
        rid=job.get('run_id') or 'job-'+job.get('id','')
        if route not in ROUTES or (route,rid) in found:continue
        found[(route,rid)]={'target':ref('task',rid,route),'label':'、'.join(filename(p) for p in job.get('options',{}).get('input_pdfs',[])) or route_labels[route]+'任务',
            'run':{'processing_status':job.get('status'),'execution':job.get('execution'), 'started_at':job.get('created_at')},'files':[str(file)],'roots':[]}
    return list(found.values())


def _independent(paths):
    result=[]
    for kind,folder in (('monitoring',paths.monitoring_dir),('inspection',paths.inspection_history_dir)):
        for file in (folder/'snapshots').glob('*/catalog.json'):
            data=read_json(file,{})
            if kind=='inspection':
                events=_safe(paths,folder/data['events_file'])
                data={**data,'event_references':[{k:r.get(k) for k in ('id','slope_id')} for r in read_json(events,{}).get('rows',[])]}
            result.append({'target':ref(kind,file.parent.name),'label':('监测批次 ' if kind=='monitoring' else '巡查批次 ')+file.parent.name,
                'status':'独立资料','data':data,'file':str(file)})
    for sid,data in read_json(paths.manual_dir/'dossier_recognition.json',{}).items():
        result.append({'target':ref('adopted',sid),'label':'人工采用与资料关联 · '+sid,'status':'人工记录','data':data})
    for file in (paths.output_dir/'hybrid-assessment/agent-runs').glob('*/result.json'):
        data=read_json(file,{})
        packet=read_json(file.parent/'workspace/packet.json',{})
        result.append({'target':ref('assessment_run',file.parent.name),'label':'研判执行记录 · '+file.parent.name,
            'status':'附属执行记录','data':{**data,'packet':packet},'file':str(file)})
    return result


def target_url(target, slope_id=''):
    """Keep management links on the page that owns the business record."""
    kind, route = target['kind'], target.get('route', '')
    page = {'task': {'agent': 'pdf-ingestion', 'document': 'document-recognition',
                     'knowledge': 'knowledge-recognition', 'basic': 'basic-recognition',
                     'visual': 'visual-recognition'}.get(route, 'pdf-ingestion'),
            'monitoring': 'monitoring', 'inspection': 'inspection-history',
            'assessment': 'slope-assessment', 'assessment_run': 'slope-assessment'}.get(kind, 'slope-library')
    query = {'record_kind': kind, 'record_id': target['id']}
    if route: query['record_route'] = route
    if kind == 'task' and route == 'agent' and not target['id'].startswith('job-'): query['run'] = target['id']
    if kind == 'source': query['snapshot'] = target['id']
    if kind in {'slope', 'adopted'}: query['slope_id'] = target['id']
    if slope_id: query['slope_id'] = slope_id
    if kind == 'assessment':
        database, _, table = route.partition('|')
        if database == 'assessment-workspace/assessment.sqlite':
            query['hybrid_case' if table == 'hybrid_case' else 'case_id'] = target['id']
        elif database in {'assessment-debug/assessment.sqlite', 'assessment-pilot/assessment.sqlite'}:
            return '/web/assessment-debug.html?' + urlencode({'case':target['id'],
                'workspace':'debug' if 'assessment-debug/' in database else 'main'})
    return '/web/' + page + '.html?' + urlencode(query)


def catalog(paths):
    from .source_state import TABLES, describe
    from ..assessment.evidence_freshness import EvidenceChecks
    dbs=_tables(paths, set(TABLES)|{'assessment_case','hybrid_case','slope_dossier'}|RESULT_TABLES); lib=dbs.get(DBS[0],{})
    states=describe(lib)
    items=[{'target':x['target'],'label':x['label'],'status':x.get('meta',{}).get('status') or x['run'].get('processing_status','saved'),
            'created_at':x['run'].get('started_at') or x['run'].get('built_at') or x.get('meta',{}).get('created_at',''),
            'source_names':[d.get('name') or filename(d.get('path','')) for d in x['run'].get('documents',[])],
            'errors':x['run'].get('errors',[])} for x in _task_rows(paths)]
    for item in items:
        sources=[s for s in states.values() if s['route']==item['target']['route'] and s['run_id']==item['target']['id']]
        item['saved_sources']=len(sources)
        item['drafts']=sum(s['stage']=='draft' for s in sources)
        item['linked_sources']=sum(s['stage']!='draft' for s in sources)
    items += [{'target':ref('source',r['id']),'label':states[r['id']]['name'],'status':states[r['id']]['label']} for r in lib.get('snapshots',[])]
    items += [{'target':ref('slope',r['id']),'label':r['name'],'status':'边坡'} for r in lib.get('slopes',[])]
    with EvidenceChecks(paths) as checks:
        items += assessment_items(dbs, checks=checks)
    for row in lib.get('attribute_records',[]):
        if any(i['target']==ref('attribute',row['record_id']) for i in items):continue
        items.append({'target':ref('attribute',row['record_id']),'label':_payload(row).get('field_label') or _payload(row).get('label') or row['record_id'],'status':'属性记录', 'slope_id':row.get('slope_id','')})
    names={}
    for tables in dbs.values():names.update(slope_names(tables))
    for record in _independent(paths):
        item=independent_summary(record,names)
        if record['target']['kind']=='assessment_run':
            parent=next((x for x in items if x['target']['kind']=='assessment' and x['target']['id']==record['data'].get('case_id')),None)
            if parent:item['parent_url']=target_url(parent['target'],parent.get('slope_id',''))
        items.append(item)
    for tables in dbs.values():
        for row in tables.get('slope_dossier',[]):
            if not any(i['target']==ref('slope',row['id']) for i in items):
                items.append({'target':ref('slope',row['id']),'label':row['label'],'status':'边坡档案'})
    pending=pending_operations(paths)
    for item in items: item['url'] = target_url(item['target'], item.get('slope_id',''))
    return {'items':items,'pending':pending}


def _row_identity(row):
    if 'record_id' in row and 'revision' in row: return {'record_id':row['record_id'],'revision':row['revision']}
    if 'namespace' in row:return {k:row[k] for k in ('namespace','external_id')}
    for column in ('id','record_id','link_id','slope_id','hash'):
        if column in row:return {column:row[column]}
    raise ValueError('删除对象缺少稳定行标识')


def preview(paths, target):
    target=ref(target.get('kind'),target.get('id'),target.get('route',''))
    if target['kind'] not in {'task','source','slope','slope_batch','attribute','assessment','adopted','monitoring','inspection','assessment_run'}: raise ValueError('无效删除类型')
    selected=slope_targets(target); selected_ids={t['id'] for t in selected}
    dbs=_tables(paths); lib=dbs.get(DBS[0],{}); tasks=_task_rows(paths)
    names={}
    for tables in dbs.values():names.update(slope_names(tables))
    independent_records=[{**r,**independent_summary(r,names)} for r in _independent(paths)]
    independent_by_target={key(r['target']):r for r in independent_records}
    attribute_refs = lib.get('attribute_records', []) + lib.get('attribute_changes', [])
    index=ReferenceIndex(); payload=index.payload; references=index.references
    evidence_tables=('source_record','evidence_context','fact_assertion','identity_binding')
    graphs={}
    def evidence_graph(database):
        if database not in graphs:
            graphs[database]=index.graph(r for name in evidence_tables for r in dbs[database].get(name,[]))
        return graphs[database]
    plan={'target':target,'label':target['id'],'blockers':[],'rows':[],'files':[],'rewrites':[], 'draft_snapshots':[], 'owned_roots':[], 'effects':[]}
    assessment_records={key(ref('assessment',r['record_id'],db+'|'+table)):payload(r)
                      for db,ts in dbs.items() for table in ('assessment_case','hybrid_case') for r in ts.get(table,[])}
    def block(label, related=None):
        item={'label':label}
        if related:
            slope_id = next((r.get('slope_id','') for r in lib.get('attribute_records',[])
                             if related['kind']=='attribute' and r['record_id']==related['id']), '')
            item.update(target=related,url=target_url(related,slope_id))
            if related['kind']=='assessment':
                case=assessment_records.get(key(related),{})
                item['label']=assessment_label(case,names)
                item['context']=assessment_context(case)
                item['created_at']=case.get('created_at','')
                item['reasons']=['使用了相关原件' if '原件' in label else '使用了相关识别结果或资料']
            elif key(related) in independent_by_target:
                record=independent_by_target[key(related)]
                item.update(label=record['label'],context=record.get('period',''),created_at=record.get('created_at',''),
                            reasons=['这条记录仍在使用相关资料'])
            existing=next((b for b in plan['blockers'] if b.get('target')==related),None)
            if existing:
                existing['reasons']=list(dict.fromkeys([*existing.get('reasons',[]),*item.get('reasons',[])]))
                return
        if item not in plan['blockers']:plan['blockers'].append(item)
    def remove(database,table,row):
        item={'database':database,'table':table,'where':_row_identity(row)}
        if item not in plan['rows']:plan['rows'].append(item)
    def library_row(table,row):remove(DBS[0],table,row)
    def dependent_assessments(ids, except_target=None):
        for database,tables in dbs.items():
            refs=evidence_graph(database).dependents(ids)
            for table in ('assessment_case','hybrid_case'):
                for row in tables.get(table,[]):
                    related=ref('assessment',row['record_id'],database+'|'+table)
                    if related!=except_target and references(payload(row),refs):block('先删除引用它的评估：'+assessment_label(payload(row),slope_names(lib)),related)
    from ..core.pipeline_lock import read_pipeline_lock
    owner=read_pipeline_lock(paths.output_dir/'.pipeline.lock')
    if owner and alive(owner,started_at=owner.get('started_at')):block('识别任务正在写入资料，请停止或等待任务结束后删除')
    for file in (paths.output_dir/'jobs').rglob('*.json'):
        job=read_json(file,{})
        if job.get('status') in ACTIVE and alive(job.get('execution',{}),started_at=job.get('created_at')):
            block('有后台任务正在执行，请等待结束后删除')
    for file in (paths.output_dir/'assessment-workspace/tasks').glob('*.json'):
        job=read_json(file,{})
        if job.get('status') in ACTIVE and (not job.get('execution') or alive(job['execution'],started_at=job.get('started_at'))):
            block('有研判任务正在执行，请等待结束后删除')
    for item in independent_records:
        if item['target'] not in selected and target['kind'] in {'task','source','slope','slope_batch','attribute'} and references(item['data'],selected_ids):
            block('先删除关联记录：'+item['label'],item['target'])
    snapshots=[]
    if target['kind']=='task':
        matches=[x for x in tasks if x['target']==target]
        if not matches:raise KeyError('任务不存在')
        task=matches[0]; run=task['run']; plan['label']=task['label']
        for root in task['roots']:
            cache=read_json(Path(root)/'control/cache-cleanup.json',{})
            if cache.get('sdk_pid') and alive({'pid':cache['sdk_pid'],'birth':cache.get('sdk_birth')}):
                block('识别子进程仍在运行，退出后才能删除')
        owner=run.get('execution') or {'pid':task.get('meta',{}).get('owner_pid')}
        if (run.get('processing_status') in ACTIVE or task.get('meta',{}).get('status') in ACTIVE) and alive(owner,started_at=run.get('started_at')): block('任务尚未停止；请先停止并确认执行进程退出')
        task_ids={target['id'],*task.get('aliases',[])}
        snapshots=[r for r in lib.get('snapshots',[]) if r['route']==target['route'] and r['run_id'] in task_ids]
        for snap in snapshots:
            records=[r for r in lib.get('records',[]) if r['snapshot_id']==snap['id']]
            bindings={r['binding_id'] for r in records}
            human=any(r['binding_id'] in bindings for r in lib.get('history',[])) or any(r['id'] in bindings and r.get('slope_id') for r in lib.get('bindings',[]))
            name=payload(snap).get('name',snap['id'])
            if human:block('这份资料已关联边坡或有人工作业记录，请先处理：'+name,ref('source',snap['id']))
            else:
                plan['draft_snapshots'].append(snap['id'])
                plan['effects'].append('一并删除识别草稿：'+name)
            ids={snap['id'], *bindings, *(r['id'] for r in records)}
            dependent_assessments(ids)
            for row in attribute_refs:
                if references(payload(row),ids):block('有属性记录使用这份资料，请先处理',ref('attribute',row['record_id']))
            for item in independent_records:
                if references(item['data'],ids):block('有其他记录使用这份资料：'+item['label'],item['target'])
        dependent_assessments(task_ids)
        for row in attribute_refs:
            if references(payload(row),task_ids):block('先处理引用任务的属性',ref('attribute',row['record_id']))
        plan['files'] += task['roots']
        plan['owned_roots'] = [root for root in task['roots'] if Path(root).name==target['id'] and Path(root).parent.name=='runs']
        # Shared latest indexes are replaced with a surviving run, never left dangling.
        for file in task['files']:
            p=Path(file)
            if p.name=='run.json' and p.parent.name==ROUTES.get(target['route']):
                alternatives=[x for x in tasks if x['target']['route']==target['route'] and x['target']!=target and not x['target']['id'].startswith('history-')]
                replacement=max(alternatives,key=lambda x:x['run'].get('started_at',''))['run'] if alternatives else {}
                plan['rewrites'].append({'path':file,'value':replacement})
            elif not any(p.is_relative_to(Path(root)) for root in task['roots']):plan['files'].append(file)
        # Remove persisted job indexes and aliases of this exact run.
        for file in (paths.output_dir/'jobs').rglob('*.json'):
            job=read_json(file,{})
            if job.get('run_id') in task_ids:plan['files'].append(str(file))
        # Legacy routes share caches; remove only keys owned by this run and no survivor.
        if not task['roots'] and target['route']!='basic':
            base=paths.output_dir/ROUTES[target['route']]
            survivors=[x['run'] for x in tasks if x['target']!=target and x['target']['route']==target['route']]
            keys={r.get('cache_key') for r in run.get('receipts',[]) if r.get('cache_key')}
            shared={r.get('cache_key') for s in survivors for r in s.get('receipts',[])}
            for cache_key in keys-shared:
                if not str(cache_key).isalnum():continue
                for directory in ('cache','inputs','exchanges'):
                    p=base/directory/(cache_key+'.json')
                    if p.exists():plan['files'].append(str(p))
    elif target['kind']=='source':
        snapshots=[r for r in lib.get('snapshots',[]) if r['id']==target['id']]
        if not snapshots:raise KeyError('识别资料不存在')
        plan['label']=payload(snapshots[0]).get('name',target['id'])
        ids={target['id']}|{r['binding_id'] for r in lib.get('records',[]) if r['snapshot_id']==target['id']}
        slope_ids={r['slope_id'] for r in lib.get('bindings',[]) if r['id'] in ids and r.get('slope_id')}
        for row in lib.get('slopes',[]):
            if row['id'] in slope_ids:plan['effects'].append('解除这份资料与边坡“'+row['name']+'”的关联；边坡主档保留')
        plan['effects'].append('删除这份资料中保存的识别内容；来源任务保留')
        dependent_assessments(ids)
        for row in attribute_refs:
            if references(payload(row),ids):block('先处理引用该资料的属性',ref('attribute',row['record_id']))
    elif target['kind'] in {'slope','slope_batch'}:
        slopes=[r for r in lib.get('slopes',[]) if r['id'] in selected_ids]
        for tables in dbs.values():
            slopes += [{'id':r['id'],'name':r['label']} for r in tables.get('slope_dossier',[]) if r['id'] in selected_ids]
        # An explicit retry can finish materialized-file cleanup of a recorded
        # deletion, but may never turn an arbitrary missing ID into a target.
        deleted=read_json(paths.output_dir/'maintenance/deleted.json',{})
        existing={r['id'] for r in slopes}
        for t in selected:
            if t['id'] not in existing and key(t) in deleted:
                slopes.append({'id':t['id'],'name':'已删除边坡'})
        if {r['id'] for r in slopes} != selected_ids:raise KeyError('部分边坡已不存在，请刷新列表后重新选择')
        plan['label']=slopes[0]['name'] if target['kind']=='slope' else f'所选 {len(selected_ids)} 处边坡'
        if target['kind']=='slope_batch':plan['selection']=[{'id':r['id'],'name':r['name']} for r in {r['id']:r for r in slopes}.values()]
        ids=selected_ids
        bindings={r['id'] for r in lib.get('bindings',[]) if r.get('slope_id') in ids}
        dependent_assessments(ids|bindings)
        attributes={r['record_id'] for r in lib.get('attribute_records',[]) if r['slope_id'] in ids}
        dependent_assessments(attributes)
        for row in attribute_refs:
            if row['slope_id'] not in ids and references(payload(row),bindings):
                block('其他边坡的属性使用了这份关联资料，请先处理',ref('attribute',row['record_id']))
        for item in independent_records:
            if item['target'] not in [ref('adopted',i) for i in ids] and references(item['data'],bindings):
                block('其他记录使用了边坡的关联资料：'+item['label'],item['target'])
        plan['effects'].append(f'删除边坡档案、{len(attributes)} 条属性及其核对历史')
        if bindings:plan['effects'].append('解除所属资料的边坡关联，保留识别草稿和来源任务；随后可连同草稿删除任务')
        for database,tables in dbs.items():
            for row in tables.get('slope_source_event',[]):
                if row.get('slope_id') in ids:
                    source_db='assessment-debug/assessment.sqlite' if row.get('workspace')=='debug' else 'assessment-pilot/assessment.sqlite'
                    if any(c['record_id']==row.get('case_id') for c in dbs.get(source_db,{}).get('assessment_case',[])):
                        block('先删除档案关联评估',ref('assessment',row['case_id'],source_db+'|assessment_case'))
                    remove(database,'slope_source_event',row)
            for row in tables.get('slope_dossier',[]):
                if row['id'] in ids:remove(database,'slope_dossier',row)
        for table in ('attribute_changes','attribute_reviews','attribute_records','slope_identity_events','slope_identity_keys','slope_identity_profiles','slopes'):
            for row in lib.get(table,[]):
                if row.get('slope_id') in ids or table=='slopes' and row['id'] in ids or table=='attribute_reviews' and row['record_id'] in attributes:library_row(table,row)
        for row in lib.get('bindings',[]):
            if row['id'] in bindings:
                for h in lib.get('history',[]):
                    if h['binding_id']==row['id']:library_row('history',h)
                # Source records still need their binding. Release ownership before
                # deleting the slope, so the remaining task can collect its drafts.
                plan.setdefault('binding_releases',[]).append({'id':row['id'],'revision':row['revision']+1})
        for name in ('slope_overrides.json','dossier_recognition.json'):
            file=paths.manual_dir/name; value=read_json(file,{})
            data=value.get('records',value)
            if any(i in data for i in ids):
                for i in ids:data.pop(i,None)
                plan['rewrites'].append({'path':str(file),'value':value})
    elif target['kind']=='attribute':
        if not any(r['record_id']==target['id'] for r in lib.get('attribute_records',[])):
            raise KeyError('属性记录不存在')
        dependent_assessments({target['id']})
        for table in ('attribute_changes','attribute_reviews','attribute_records'):
            for row in lib.get(table,[]):
                if row['record_id']==target['id']:library_row(table,row)
        count = sum(r['record_id'] == target['id'] for r in lib.get('attribute_changes', []))
        if count:
            plan['effects'].append(f'同时删除这项属性的 {count} 条修改记录')
    elif target['kind']=='assessment':
        database,sep,table=target['route'].partition('|')
        if database not in DBS[1:] or table not in {'assessment_case','hybrid_case'}:raise ValueError('无效评估来源')
        tables=dbs.get(database,{})
        cases=[r for r in tables.get(table,[]) if r['record_id']==target['id']]
        if not cases:
            if key(target) not in read_json(paths.output_dir/'maintenance/deleted.json',{}):raise KeyError('评估不存在')
            cases=[{'record_id':target['id'],'payload':'{}'}]
        plan['label']=assessment_label(payload(cases[0]),slope_names(lib))
        if payload(cases[0]).get('test_run'):
            plan['label']='测试评估 · '+plan['label']
        dependent_assessments({target['id']},target)
        ids={target['id']}
        # Expand owned result/review/derivation rows, then collect unshared evidence.
        owned={'assessment_result','case_resolution','derivation_run','review_decision','hybrid_result','hybrid_review'}
        owned_rows=[(name,row) for name in sorted(owned) for row in tables.get(name,[])]
        ids=index.graph(row for _,row in owned_rows).dependents(ids)
        for name,row in owned_rows:
            if row['record_id'] in ids:remove(database,name,row)
        remove(database,table,cases[0])
        if table == 'hybrid_case':
            case = payload(cases[0])
            results = [payload(row) for name, row in owned_rows
                       if name == 'hybrid_result' and row['record_id'] in ids]
            questions = sum(bool(result.get('question')) for result in results)
            reviews = sum(name == 'hybrid_review' and row['record_id'] in ids for name, row in owned_rows)
            if case.get('reason'):
                plan['effects'].append('本次核对说明：' + case['reason'])
            plan['effects'].extend([
                f'本次评价及其关联记录共含 {len(results) - questions} 条结果、{questions} 条追问和 {reviews} 条复核记录。',
                '边坡档案、已采用属性、识别资料和原始文件均保留。',
            ])
        # Keep evidence reachable from any surviving record, including shared chains.
        graph=evidence_graph(database)
        owned_refs=set(); survivor_refs=set()
        for name,rows in tables.items():
            for row in rows:
                if row.get('record_id') in ids:owned_refs.update(index.tokens(payload(row)))
                elif name not in evidence_tables:survivor_refs.update(index.tokens(payload(row)))
        collectible=graph.dependents(graph.reachable(owned_refs))-graph.reachable(survivor_refs)
        for name in evidence_tables:
            for row in tables.get(name,[]):
                if row['record_id'] in collectible:remove(database,name,row)
        # Older deletion versions missed reverse-only automatic bindings. A
        # retry may collect these only when their evidence and all users are gone.
        scheduled={(r['database'],r['table'],r['where'].get('record_id')) for r in plan['rows']}
        used=set()
        for dbname,ts in dbs.items():
            for name,rows in ts.items():
                for row in rows:
                    if (dbname,name,row.get('record_id')) not in scheduled:
                        used.update(index.tokens(payload(row))-{row.get('record_id')})
        contexts={r['record_id'] for r in tables.get('evidence_context',[])
                  if (database,'evidence_context',r['record_id']) not in scheduled}
        for row in tables.get('identity_binding',[]):
            data=payload(row);basis=set(data.get('basis_refs',[]))
            if (row['record_id'].startswith(('agentbinding_','debugbinding_')) and
                    data.get('mapping_status') in {'agent_proposed','source_evidence_candidate'} and
                    basis and basis.isdisjoint(contexts) and row['record_id'] not in used):
                remove(database,'identity_binding',row)
        for dbname,other in dbs.items():
            for row in other.get('slope_source_event',[]):
                if row.get('case_id')==target['id']:remove(dbname,'slope_source_event',row)
        for file in (paths.output_dir/'assessment-workspace/tasks').glob('*.json'):
            value=read_json(file,{})
            if references(value,{target['id']}):
                if value.get('status') in ACTIVE:block('评估仍在执行，请等待结束')
                else:plan['files'].append(str(file))
    else:
        matches=[x for x in independent_records if x['target']==target]
        if not matches:raise KeyError('记录不存在')
        item=matches[0];plan['label']=item['label'];dependent_assessments({target['id']})
        if target['kind']=='assessment_run':
            data=item['data']
            for database,tables in dbs.items():
                for table in ('assessment_case','hybrid_case'):
                    for row in tables.get(table,[]):
                        if row['record_id']==data.get('case_id'):block('先删除所属评估；执行文件将一并清理',ref('assessment',row['record_id'],database+'|'+table))
            if data.get('status') in ACTIVE and (not data.get('execution') or alive(data['execution'])):block('研判进程仍在运行')
            if data.get('sdk_execution') and alive(data['sdk_execution']):block('研判子进程仍在运行')
            plan['files'].append(str(Path(item['file']).parent))
        elif target['kind'] in {'inspection','monitoring'}:
            ids={r.get('id') for r in item['data'].get('event_references',[]) + item['data'].get('series',[])}-{None}
            dependent_assessments(ids)
        if target['kind']=='adopted':
            file=paths.manual_dir/'dossier_recognition.json';value=read_json(file,{})
            value.pop(target['id'],None);plan['rewrites'].append({'path':str(file),'value':value})
        elif target['kind'] in {'inspection','monitoring'}:
            root=Path(item['file']).parent;plan['files'].append(str(root))
            latest=root.parent.parent/'catalog.json'
            if read_json(latest,{}).get('batch_id')==target['id']:
                alternatives=[x for x in independent_records if x['target']['kind']==target['kind'] and x['target']!=target]
                if alternatives:plan['rewrites'].append({'path':str(latest),'value':read_json(Path(alternatives[-1]['file']),{})})
                else:plan['files'].append(str(latest))
    # Snapshot children are removed only after independent consumers were checked.
    if target['kind']=='task':snapshots=[s for s in snapshots if s['id'] in plan['draft_snapshots']]
    removed_snapshots={s['id'] for s in snapshots}
    for snap in snapshots:
        sid=snap['id']; records=[r for r in lib.get('records',[]) if r['snapshot_id']==sid]
        for row in records:library_row('records',row)
        for bid in {r['binding_id'] for r in records}:
            if not any(r['binding_id']==bid and r['snapshot_id'] not in removed_snapshots for r in lib.get('records',[])):
                for row in lib.get('history',[]):
                    if row['binding_id']==bid:library_row('history',row)
                for row in lib.get('bindings',[]):
                    if row['id']==bid:library_row('bindings',row)
        library_row('snapshots',snap)
        # PDF belongs to the source registry, and can remain shared by other tasks/cases.
        sha=snap['source_hash']
        remaining=[s for s in lib.get('snapshots',[]) if s['id'] not in {x['id'] for x in snapshots} and s['source_hash']==sha]
        task_refs=[t for t in tasks if t['target']!=target and references(t['run'],{sha})]
        case_refs=any(references(payload(r),{sha}) for d,ts in dbs.items() if d!=DBS[0] for rs in ts.values() for r in rs)
        if not remaining and not task_refs and not case_refs:
            for row in lib.get('sources',[]):
                if row['hash']==sha:library_row('sources',row)
            plan['files'].append(str(paths.output_dir/'slope-library/sources'/(sha+'.pdf')))
    removed_snapshots={s['id'] for s in snapshots}
    for row in lib.get('intakes',[]):
        value=dict(payload(row))
        if any(s.get('id') in removed_snapshots for s in value.get('snapshots',[])):
            value['snapshots']=[s for s in value.get('snapshots',[]) if s.get('id') not in removed_snapshots]
            if not value['snapshots']:library_row('intakes',row)
            else:
                value['message']=f"已保存 {len(value['snapshots'])} 份识别资料"
                plan.setdefault('updates',[]).append({'database':DBS[0],'table':'intakes','where':{'id':row['id']},'payload':canonical(value)})
    from .deletion_artifacts import extend
    extend(paths, target, plan, tasks, dbs, block, library_row, index)
    plan['files']=sorted(set(plan['files']))
    plan['rows'].sort(key=canonical)
    plan['blockers'].sort(key=canonical)
    for file in [*plan['files'],*(r['path'] for r in plan['rewrites'])]:
        try:_safe(paths,file,plan['owned_roots'])
        except ValueError as exc:block(str(exc))
    # A preview revision includes all persisted dependencies, not just the displayed count.
    plan['revision']=digest({'db':dbs,'tasks':[(t['target'],t['run']) for t in tasks], 'plan':plan})
    plan['allowed']=not plan['blockers']
    return plan


def public(plan):
    return {k:plan[k] for k in ('target','label','blockers','revision','allowed')} | {
        'row_count':len(plan['rows']), 'paths':[str(p) for p in plan['files']], 'effects':plan['effects'],
        **({'selection':plan['selection']} if 'selection' in plan else {}),
        'message':'删除所列记录和专属文件；其他记录仍在使用的文件保留。'}


def _finish(paths, file, operation):
    plan=operation['plan']
    try:
        for path in plan['files']: _remove(paths,path,plan.get('owned_roots',()))
        for change in plan['rewrites']:
            writer=write_jsonl if change.get('jsonl') else write_json
            writer(_safe(paths,change['path']),change['value'])
        for relative in DBS:
            changes=[r for r in plan['rows'] if r['database']==relative]
            updates=[r for r in plan.get('updates',[]) if r['database']==relative]
            releases=plan.get('binding_releases',[]) if relative==DBS[0] else []
            if not changes and not updates and not releases:continue
            with closing(sqlite3.connect(paths.output_dir/relative)) as db, db:
                db.execute('PRAGMA foreign_keys=ON')
                db.execute('PRAGMA secure_delete=ON')
                for row in releases:
                    db.execute('UPDATE bindings SET slope_id=NULL,revision=? WHERE id=?',(row['revision'],row['id']))
                order=['attribute_changes','attribute_reviews','attribute_records','records','history','bindings','snapshots','intakes','sources','slope_identity_events','slope_identity_keys','slope_identity_profiles','slopes','slope_source_event','slope_dossier']
                for row in sorted(changes,key=lambda r:order.index(r['table']) if r['table'] in order else -1):
                    where=' AND '.join('"'+k+'"=?' for k in row['where'])
                    db.execute('DELETE FROM "'+row['table']+'" WHERE '+where,tuple(row['where'].values()))
                for row in updates:
                    db.execute('UPDATE "'+row['table']+'" SET payload=? WHERE id=?',(row['payload'],row['where']['id']))
                db.commit()
                db.execute('VACUUM')
        deleted=read_json(paths.output_dir/'maintenance/deleted.json',{})
        for target in slope_targets(plan['target']):deleted[key(target)]=target
        write_json(paths.output_dir/'maintenance/deleted.json',deleted)
        log=paths.output_dir/'maintenance/operations.jsonl'
        from ..core.storage import read_jsonl
        entries=read_jsonl(log)
        entries=[x for x in entries if x.get('id')!=operation['id']][-499:]
        write_jsonl(log,[*entries,{'id':operation['id'],'at':now(),'target':plan['target'],'rows':len(plan['rows']),'status':'complete'}])
        file.unlink(missing_ok=True)
        return {'id':operation['id'],'status':'complete','message':'已删除并完成清理'}
    except (OSError,sqlite3.Error,ValueError) as exc:
        operation.update(status='pending',error=str(exc));write_json(file,operation)
        return {'id':operation['id'],'status':'pending','error':str(exc),'reason':cleanup_reason(str(exc)),
                'message':'删除尚未完成', 'label':plan['label'], 'target':plan['target']}


def execute(paths, body):
    with guard(paths):
        if body.get('operation_id'):
            oid=str(body['operation_id'])
            if not oid.isalnum():raise ValueError('无效操作编号')
            file=paths.output_dir/'maintenance/pending'/(oid+'.json')
            operation=read_json(file)
            if not operation:return {'id':oid,'status':'complete'}
            return _finish(paths,file,operation)
        check_writes(paths)
        plan=preview(paths,body.get('target',{}))
        if not plan['allowed']:return {'status':'blocked',**public(plan)}
        if plan['revision']!=body.get('revision'):raise ValueError('数据或关联已变化，请重新查看删除范围')
        oid=uuid.uuid4().hex;file=paths.output_dir/'maintenance/pending'/(oid+'.json')
        operation={'id':oid,'target':plan['target'],'status':'pending','plan':plan}
        write_json(file,operation)
        return _finish(paths,file,operation)


def recover(paths):
    with guard(paths):
        return [_finish(paths,file,read_json(file)) for file in (paths.output_dir/'maintenance/pending').glob('*.json')]
