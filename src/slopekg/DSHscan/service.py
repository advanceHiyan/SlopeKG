"""智能识别的应用接口：解析启动/接续参数、查询任务、读取成果、请求停止。

server.py 将 HTTP 请求交给本模块；实际执行交给 pipeline.py。
select_run/read 接口以保存记录为依据，stop_agent 写停止请求，不能据此断言
执行进程已退出。保留原始交付，选择采用只发生在档案核对表。
"""
from pathlib import Path
import json
import re
from .gateway import dump, utc_now
from .form_audit import delivery_counts
from .trace import trace_snapshot
from .pipeline import AgentPipeline, sha, selection_matches
from .settings import AgentSettings, VERSION
from ..core.pipeline_lock import pipeline_run_guard
from ..recognition.recognition import model_job_options
from ..core.storage import read_json


def run_agent_recognition(paths, *, input_pdfs, model_profile, agent_settings=None,
                          prepare_only=False, progress_callback=None, resume_from=None, page_selections=None, task_run_id=None):
    if not input_pdfs or model_profile is None:
        raise ValueError('自主识别需要明确PDF和项目模型配置')
    with pipeline_run_guard(paths.output_dir/'.pipeline.lock'):
        from .cache import recover
        recover(paths.output_dir)
        return AgentPipeline(paths, model_profile, settings=AgentSettings(**(agent_settings or {})),
            progress_callback=progress_callback).run(input_pdfs, prepare_only=prepare_only,
                resume_from=resume_from, page_selections=page_selections, task_run_id=task_run_id)


def can_resume(run):
    status = run.get('processing_status')
    return run.get('version') == VERSION and status in {'failed', 'partial', 'cancelled', 'interrupted'}


def web_resume_issue(run):
    if run.get('version') != VERSION:
        return '旧任务只供查阅，请用原 PDF 重新识别后核对入库。'
    if not can_resume(run) or not run.get('documents'):
        return ''
    if any(not (d.get('path') or d.get('source_document_id')) for d in run['documents']):
        return '这次任务没有绑定可供网页接续的原 PDF。使用固定资料包的任务需从原资料包接续，网页重新选文件会新建任务。'
    return ''


def resume_inputs(paths, run):
    if not can_resume(run) or not run.get('documents'):
        raise ValueError('这个任务没有可以接续的选页草稿')
    if issue := web_resume_issue(run):
        raise ValueError(issue)
    root = run_root(paths, run)
    manifest = read_json(root/'workspace/manifest.json', {})
    saved = {d['document_id']: d for d in manifest.get('documents', [])}
    raw = paths.raw_dir.resolve()
    files, pages = [], {}
    for doc in run['documents']:
        from ..library.source_catalog import resolve
        source = resolve(paths.root, doc, must_exist=False)
        entry = saved.get(doc['id'], {})
        selected = doc.get('selection', {}).get('selected_pages')
        if (not source.is_relative_to(raw) or source.suffix.lower() != '.pdf' or not source.is_file()
                or not selection_matches(doc, entry)
                or sha(source) != doc.get('source_sha256')):
            raise ValueError('原 PDF 或所选页与旧任务不一致：'+doc['name']+'。请先恢复原资料，再接续。')
        files.append(source.relative_to(raw).as_posix())
        pages[str(source)] = selected
    return files, pages


def agent_job_options(paths, body):
    if any(k in body for k in ('document_settings','review_profile')):
        raise ValueError('自主 Agent 使用独立设置，不接受其他路线或复核模型设置')
    resume = body.get('resume_run')
    if 'resume_run' in body:
        if not isinstance(resume, str) or not resume or {'input_pdfs', 'agent_settings'} & body.keys():
            raise ValueError('接续任务必须使用已保存的原资料、选页和识别设置')
        previous = select_run(paths, resume)
        files, pages = resume_inputs(paths, previous)
        body = {**body, 'input_pdfs': files}
    from ..models.settings import bindings, resolve
    chosen = body.get('model_profile') or bindings(paths.root)['agent']
    resolve(paths.root, 'agent', chosen)
    options = model_job_options(paths, {**body,'model_profile':chosen})
    options.pop('review_profile')
    limits = body.get('agent_settings', {})
    if not isinstance(limits,dict) or set(limits)-{'max_calls','timeout_seconds','record_model_inputs','task_instruction','archive_sheets'}:
        raise ValueError('无效自主识别设置')
    if resume:
        from ..models.model_client import ModelProfile
        old = previous.get('model', {})
        current = ModelProfile.load(Path(options['model_profile'])).identity()
        if any(old.get(k) != current[k] for k in ('model', 'base_url')):
            raise ValueError('接续须使用原任务的模型及发送地址')
        limits = {key: value for key, value in previous.get('settings', {}).items()
                  if key in AgentSettings.__dataclass_fields__}
        options.update(resume_from=resume, page_selections=pages)
    AgentSettings(**limits)
    return {**options,'recognizer':'agent','agent_settings':limits}


def run_root(paths, run):
    root = Path(run.get('run_directory','')).resolve()
    standard = root.is_relative_to((paths.output_dir/'agent-recognition/runs').resolve())
    published = (root.is_relative_to((paths.root/'outputs').resolve()) and root.parent.name=='runs'
        and root.name==run.get('run_id') and root.name.startswith('agent-'))
    if not (standard or published):
        raise ValueError('Invalid Agent run directory')
    return root


def select_run(paths, run_id=''):
    from ..library.deletion import blocked_ids
    if run_id and run_id in blocked_ids(paths,'task'):raise ValueError('任务已删除或正在清理')
    latest=read_json(paths.output_dir/'agent-recognition/run.json', {})
    def view(run):
        from ..core.task_state import reconcile_run
        return reconcile_run(paths, run)
    if not run_id or run_id==latest.get('run_id'):return view(latest)
    if not re.fullmatch(r'agent-[A-Za-z0-9-]+',run_id):raise ValueError('无效任务编号')
    base=(paths.output_dir/'agent-recognition/runs').resolve()
    file=(base/run_id/'run.json').resolve()
    if not file.is_relative_to(base):raise ValueError('无效任务路径')
    run=read_json(file,{})
    if not run:run=read_json(paths.output_dir/'agent-recognition/history'/f'{run_id}.json',{})
    if run.get('run_id')!=run_id:raise ValueError('任务不存在')
    run_root(paths,run)
    return view(run)


def _summary(run):
    # Backfill missing dispositions only in the read view of a complete
    # current-format delivery. Never replace the stored model receipt.
    summary = dict(run.get('summary') or {})
    if run.get('version') != VERSION or 'unresolved' in summary:
        return summary
    rows = [f for doc in run.get('documents', []) for f in doc.get('facts', []) if isinstance(f, dict)]
    rows.extend(f for f in run.get('unassigned_facts', []) if isinstance(f, dict))
    if rows and len(rows) == summary.get('facts'):
        summary.update(delivery_counts(rows))
    return summary


def agent_runs(paths):
    latest=select_run(paths)
    found={latest.get('run_id'):latest} if latest else {}
    files=[*(paths.output_dir/'agent-recognition/runs').glob('agent-*/run.json'),
           *(paths.output_dir/'agent-recognition/history').glob('agent-*.json')]
    for file in files:
        try:
            run=read_json(file,{});run_root(paths,run)
            from ..core.task_state import reconcile_run
            run=reconcile_run(paths,run)
            if run.get('run_id') in {file.parent.name,file.stem}:found[run['run_id']]=run
        except (OSError,ValueError):continue
    saved={}
    from ..library import slope_library
    from ..library.source_state import from_database
    from ..library.deletion import CleanupPending
    if slope_library.database_path(paths).is_file():
        try:
            with slope_library.database(paths) as db:
                for state in from_database(db).values():
                    if state['route']!='agent':continue
                    counts=saved.setdefault(state['run_id'], {'drafts':0,'linked':0,'documents':0,'recognized_slopes':0,'linked_slopes':0})
                    counts['drafts' if state['stage']=='draft' else 'linked']+=1
                    counts['documents']+=1
                    for key in ('recognized_slopes','linked_slopes'):counts[key]+=state[key]
        except CleanupPending:pass
    rows=[]
    for run in sorted(found.values(),key=lambda r:r.get('started_at',''),reverse=True):
        summary = _summary(run)
        # One audit row per recognized worksite, available before library intake.
        if run.get('processing_status') == 'completed' and isinstance(run.get('site_review'), list):
            summary['recognized_slopes'] = len(run['site_review'])
        elif run.get('processing_status') == 'completed' and run.get('local_archive_only'):
            summary['recognized_slopes'] = 0
        rows.append({k:run.get(k) for k in ('run_id','started_at','finished_at','processing_status','elapsed_seconds','resumed_from')} |
            {'summary':summary,'title':'、'.join(d.get('name',d.get('id','')) for d in run.get('documents',[])) or '准备资料中', 'library_counts':saved.get(run['run_id'])})
    return {'runs':rows,'latest_id':latest.get('run_id')}


def stop_agent(paths, run_id):
    run=select_run(paths,run_id)
    if not run_id or run.get('run_id')!=run_id:raise ValueError('必须指定正在执行的任务')
    if run.get('processing_status') not in {'preparing','running','stopping'}:raise ValueError('此任务已结束')
    dump(run_root(paths,run)/'control/stop.request.json',{'requested_at':utc_now(),'source':'user_stop'})
    return {'run_id':run_id,'status':'stopping','message':'正在停止，已生成文件会保留'}


def agent_artifact(paths, name, run_id=''):
    run = select_run(paths,run_id)
    root = run_root(paths,run)
    target = (root/name).resolve()
    if (not target.exists() and re.fullmatch(r'workspace/inputs/pdf_[0-9a-f]{20}/p[1-9][0-9]*\.png',name)
            and target == root/name):
        from .page_cache import restored_page
        return restored_page(paths,root,run,name.removeprefix('workspace/'))
    if not target.is_relative_to(root) or not target.is_file():
        raise ValueError('Run artifact does not exist')
    rel = target.relative_to(root).as_posix()
    allowed = rel in {'run.json','control/protocol.json','control/compatibility.json',
        'control/tool_calls.jsonl','control/events.jsonl','control/sdk_result.json','workspace/manifest.json',
        'control/delivery-check.json','control/delivery-repair.json','control/sdk_repair_result.json'}
    allowed |= rel.startswith(('workspace/inputs/','workspace/outputs/','workspace/scratch/','control/exchanges/',
        'control/resume-drafts/','control/delivery-repair-drafts/'))
    if not allowed or target.suffix.lower() not in {'.json','.jsonl','.sse','.txt','.md','.png','.jpg','.jpeg','.webp'}:
        raise ValueError('Artifact is outside the read-only evidence catalog')
    return target


def agent_payload(paths, *, document='', stage='facts', offset=0, limit=50, run_id=''):
    if stage not in {'facts','objects','coverage','calls','tools','errors'} or offset<0 or not 1<=limit<=100:
        raise ValueError('无效自主识别筛选')
    run = select_run(paths,run_id)
    read_only = bool(run) and run.get('version') != VERSION
    docs = run.get('documents',[])
    if document and document not in {d['id'] for d in docs}: raise ValueError('文档不存在')
    # Count the whole delivery, independent of the visible tab, page and document.
    summary = _summary(run)
    rows = []
    if stage in {'facts','objects'}:
        rows=[{'document_id':d['id'],'record':r} for d in docs if not document or d['id']==document for r in d.get(stage,[])]
        if stage == 'facts' and not document:
            rows.extend({'document_id': r.get('document_id', ''), 'record': r} for r in run.get('unassigned_facts', []))
        if stage=='facts' and run:
            from ..library.attribute_contract import contract
            labels={} if read_only else {f['code']:f['label_path'] for f in contract(paths)['fields']}
            names={(d['id'],o['id']):o.get('name',o['id']) for d in docs for o in d.get('objects',[]) if isinstance(o.get('id'),str)}
            rows=[{**row,'record':{**row['record'],
                     'attribute_label':row['record'].get('attribute_label') if read_only else labels.get(row['record'].get('attribute_code')),
                     'object_name':names.get((str(row['document_id']),str(row['record'].get('object'))),row['record'].get('object'))}} for row in rows]
            manifest=read_json(run_root(paths,run)/'workspace/manifest.json',{})
            images={(d['document_id'],f['physical_page']):'workspace/'+f['path']
                for d in manifest.get('documents',[]) for f in d['files'] if f['kind']=='source_page_image'}
            for row in rows:
                members = row['record'].get('related_subjects')
                if isinstance(members, list) and members:
                    row['record']['related_names'] = [
                        names.get((str(row['document_id']), str(key)), '未找到对应对象') for key in members]
                evidence=row['record'].get('evidence',[])
                evidence=evidence if isinstance(evidence,list) else [evidence]
                keys = [(e.get('document_id', row['document_id']), e.get('physical_page'))
                        for e in evidence if isinstance(e, dict) and isinstance(e.get('document_id', row['document_id']),str)
                        and type(e.get('physical_page')) is int]
                row['artifacts'] = list(dict.fromkeys(images[key] for key in keys if key in images))
    elif stage == 'coverage':
        rows=[{'document_id':p.get('document_id',''),'record':p} for p in run.get('coverage',{}).get('pages',[]) if not document or p.get('document_id')==document]
    elif run:
        root = run_root(paths,run)
        if stage=='calls':
            exchanges = root/'control/exchanges'
            saved = {p.name for p in exchanges.iterdir() if p.is_file()} if exchanges.is_dir() else set()
            rows = [
                {'document_id': '', 'record': receipt, 'artifacts': [
                    'control/exchanges/'+name for key in ('request_file', 'response_file')
                    if isinstance(name := receipt.get(key), str) and name in saved
                ]}
                for receipt in read_json(exchanges/'receipts.json', [])
            ]
        elif stage=='tools':
            log=root/'control/tool_calls.jsonl'
            if log.exists():
                for line in log.read_text(encoding='utf-8').splitlines():
                    try: rows.append({'document_id':'','record':json.loads(line)})
                    except ValueError: continue  # Last record may still be writing.
        else:
            rows=[{'document_id':'','record':{'error':e}} for e in run.get('errors',[])]
            rows.extend({'document_id':'','record':r} for r in run.get('validation_diagnostics',[]))
    artifacts=[]
    if run:
        root=run_root(paths,run)
        artifacts=[p for p in ['run.json','control/protocol.json','control/compatibility.json','control/events.jsonl',
            'control/tool_calls.jsonl','workspace/manifest.json','workspace/outputs/report.md',
            'control/delivery-check.json','control/delivery-repair.json'] if (root/p).exists()]
        artifacts += [p.relative_to(root).as_posix() for p in sorted((root/'control/resume-drafts').glob('*')) if p.is_file()]
        artifacts += [p.relative_to(root).as_posix() for p in sorted((root/'control/delivery-repair-drafts').glob('*')) if p.is_file()]
    from ..library.slope_library import receipt_for_run
    resume_issue = web_resume_issue(run) if run else ''
    return {k:run.get(k) for k in ('usage','elapsed_seconds','metric_note','run_id','started_at','finished_at',
        'settings','model','run_directory','resumed_from','delivery_repair_attempted','workflow','image_policy',
        'attribute_contract','validation_diagnostics','errors')} | {
        'read_only':read_only,
        'summary':summary, 'field_conflicts':summary.get('field_conflicts',0),
        'slope_library': None if read_only else receipt_for_run(paths, run.get('run_id', '')),
        'processing_status':run.get('processing_status','not_generated'),
        'can_resume':bool(docs) and can_resume(run) and not resume_issue,
        'resume_issue':resume_issue,
        'documents':[{k:d.get(k) for k in ('id','name','status','selection')} for d in docs],
        'rows':rows[offset:offset+limit],'count':len(rows),'artifacts':artifacts}


def agent_workspace(paths, *, run_id='', offset=-1, limit=40, event=None):
    if offset < -1 or not 1<=limit<=100:raise ValueError('无效轨迹分页')
    run=select_run(paths,run_id)
    if not run:return {'rows':[],'count':0,'offset':0,'files':[],'pages':[]}
    root=run_root(paths,run)
    trace=trace_snapshot(root,project=paths.root,offset=offset,limit=limit,event=event)
    if event is not None:return trace
    manifest=read_json(root/'workspace/manifest.json',{})
    selected = {d['id']: d.get('selection', {}) for d in run.get('documents', [])}
    pages = []
    for d in manifest.get('documents', []):
        doc_id = d['document_id']
        images = {f['physical_page']: 'workspace/'+f['path'] for f in d.get('files', [])
                  if f['kind'] == 'source_page_image'}
        selection = selected.get(doc_id, {})
        archived = set(selection.get('archived_sheet_pages', []))
        for p in selection.get('selected_pages') or images:
            if p not in archived and p not in images:
                continue
            pages.append({'document_id':doc_id, 'name':d.get('original_filename',doc_id),
                          'page':p, 'path':images.get(p, f'archive/{doc_id}/p{p}.png'),
                          'archived_sheet':p in archived})
    files=[]
    for folder in ['workspace/outputs','workspace/scratch']:
        for p in sorted((root/folder).rglob('*')):
            if not p.is_file():continue
            try:target=agent_artifact(paths,p.relative_to(root).as_posix(),run.get('run_id',''))
            except ValueError:continue
            files.append({'path':p.relative_to(root).as_posix(),'name':p.name,'bytes':target.stat().st_size})
    return trace | {'run_id':run.get('run_id'),'files':files,'pages':pages,
        'errors':run.get('errors',[]),
        'storage':{'root':str(root),'inputs':str(root/'workspace/inputs'),'outputs':str(root/'workspace/outputs'),
                   'trace':trace['source'],'exchanges':str(root/'control/exchanges')}}


def recognition_store(paths, run_id):
    from ..DSHscan.service import select_run, run_root
    from ..debug.recognition_debug import _safe_location, DENIED_HASHES
    run = select_run(paths, '' if run_id == 'live' else run_id)
    root = run_root(paths, run)
    manifest = read_json(root/'workspace/manifest.json', {})
    for doc in run.get('documents', []):
        if doc['source_sha256'] in DENIED_HASHES: raise ValueError('该资料不在开放调试范围')
        from ..library.source_catalog import resolve
        source = resolve(paths.root, doc)
        doc['path'] = str(source)
        doc['units'] = []
        entry = next((d for d in manifest.get('documents', []) if d['document_id'] == doc['id']), {})
        for f in entry.get('files', []):
            if f['kind'] != 'native_text_auxiliary_not_ground_truth': continue
            p = _safe_location(root/'workspace'/f['path'], paths.root)
            if not p.is_relative_to((root/'workspace/inputs').resolve()): raise ValueError('辅助文字路径越界')
            if sha(p) != f['sha256']: raise ValueError('智能识别输入文字发生变化')
            doc['units'].append({'id': f['path'], 'page': f['physical_page'], 'text': p.read_text(encoding='utf-8-sig')})
        doc['pages'] = [{'page': p} for p in doc['selection']['selected_pages']]
    return run, root
