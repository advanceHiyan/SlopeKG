"""Cleanup adapters for materialized views and shared recognition artifacts."""
from pathlib import Path
from ..core.storage import read_json, read_jsonl


def extend(paths, target, plan, tasks, dbs, block, library_row, index):
    from .deletion import ROUTES, DBS, ref, slope_targets
    references=index.references; payload=index.payload
    lib=dbs.get(DBS[0],{})
    def rewrite(file,value,lines=False):
        plan['rewrites']=[r for r in plan['rewrites'] if r['path']!=str(file)]
        plan['rewrites'].append({'path':str(file),'value':value,'jsonl':lines})
    def remove(file):
        if file.exists():plan['files'].append(str(file))
    if target['kind']=='task':
        task=next(t for t in tasks if t['target']==target)
        run=task['run'];others=[t['run'] for t in tasks if t['target']!=target]
        ids={target['id'],*task.get('aliases',[])}
        for item in tasks:
            if item['target']!=target and references(item['run'].get('resumed_from'),ids):
                # Resume owns its copied drafts. Its parent link is just provenance.
                for file in item['files']:
                    value=read_json(Path(file),{})
                    if value.get('resumed_from') in ids:
                        value.pop('resumed_from');rewrite(Path(file),value)
        # Evidence consumers can reference a run path/hash rather than its ID.
        hashes={d.get('source_sha256') or d.get('sha256') for d in run.get('documents',[])}-{None,''}
        for database,tables in dbs.items():
            if database==DBS[0]:continue
            evidence={r['record_id'] for table in ('source_record','evidence_context') for r in tables.get(table,[])
                if references(payload(r),ids)}
            for table in ('assessment_case','hybrid_case'):
                for row in tables.get(table,[]):
                    if references(payload(row),ids|evidence):
                        block('先删除引用任务原件的评估',ref('assessment',row['record_id'],database+'|'+table))
        route=target['route'];base=paths.output_dir/ROUTES[route]
        if route in {'knowledge','document','visual'}:
            survivors=[t['run'] for t in tasks if t['target']!=target and t['target']['route']==route]
            docs=run.get('documents',[])
            shared={d.get('source_sha256') for r in survivors for d in r.get('documents',[])}
            def image_paths(value):
                if isinstance(value,dict):return set().union(*(image_paths(v) for v in value.values()))
                if isinstance(value,list):return set().union(*(image_paths(v) for v in value))
                if not isinstance(value,str) or not value.lower().endswith(('.png','.jpg','.jpeg','.webp')):return set()
                if '\n' in value or '?' in value:return set()
                p=Path(value)
                p=(p if p.is_absolute() else paths.root/p).absolute()
                return {p} if p.is_relative_to(base) else set()
            protected=set().union(*(image_paths(r) for r in survivors),
                *(image_paths(payload(r)) for ts in dbs.values() for rs in ts.values() for r in rs))
            owned_images=image_paths(run)
            # Route-local assets are content addressed. Other routes have their own stores.
            for sha in hashes-shared:
                folder=base/'assets'/sha[:20]
                if not any(p.is_relative_to(folder) for p in protected):remove(folder)
                source_cache=base/'source-cache'/(sha+'.json')
                owned_images |= image_paths(read_json(source_cache,{}))
                remove(source_cache)
            for doc in docs:
                did=doc.get('id')
                if did and not any(d.get('id')==did for r in survivors for d in r.get('documents',[])):
                    remove(base/'documents'/(did+'.json'))
            # Current flattened views are invalidated, not left showing deleted facts.
            latest=read_json(base/'run.json',{})
            if latest==run:
                for name in ('facts.jsonl','relations.jsonl','verified_facts.jsonl','review_queue.jsonl','coverage.json','index.html'):
                    remove(base/name)
            def cache_keys(value):
                if isinstance(value,dict):
                    return ({value['cache_key']} if value.get('cache_key') else set()) | set().union(*(cache_keys(v) for v in value.values()))
                if isinstance(value,list):return set().union(*(cache_keys(v) for v in value))
                return set()
            shared_keys=set().union(*(cache_keys(r) for r in survivors))
            for cache_key in shared_keys:
                if str(cache_key).isalnum():protected |= image_paths(read_json(base/'inputs'/(cache_key+'.json'),{}))
            for cache_key in cache_keys(run)-shared_keys:
                if not str(cache_key).isalnum():continue
                owned_images |= image_paths(read_json(base/'inputs'/(cache_key+'.json'),{}))
                for folder in ('cache','inputs','exchanges'):remove(base/folder/(cache_key+'.json'))
            for file in owned_images-protected:remove(file)
            if not survivors:
                for folder in ('cache','inputs','exchanges','source-cache','assets','images','documents'):
                    if not any(p.is_relative_to(base/folder) for p in protected):remove(base/folder)
        # Collect a managed PDF left behind when its last snapshot was deleted first.
        for source in lib.get('sources',[]):
            sha=source['hash']
            if sha not in hashes:continue
            snapshots=[s for s in lib.get('snapshots',[]) if s['source_hash']==sha and s['id'] not in plan['draft_snapshots']]
            consumers=any(references(r,{sha}) for r in others) or any(references(payload(r),{sha}) for db,ts in dbs.items() if db!=DBS[0] for rs in ts.values() for r in rs)
            if not snapshots and not consumers:
                library_row('sources',source);remove(paths.output_dir/'slope-library/sources'/(sha+'.pdf'))
        if route=='basic':
            # Basic publishes graph data which existing library slopes may still use.
            graph=read_json(paths.graph_json,{})
            slopes={n['id'] for n in graph.get('nodes',[]) if n.get('type')=='Slope'}
            for other in tasks:
                if other['target']==target:continue
                if any(d.get('source_adapter')=='basic_cache' or d.get('ocr_evidence') for d in other['run'].get('documents',[])):
                    block('先删除使用基读解析的任务：'+other['label'],other['target'])
            for row in lib.get('slopes',[]):
                if row['id'] in slopes:block('先删除基读已发布的边坡',ref('slope',row['id']))
            for table in ('assessment_case','hybrid_case'):
                for db,ts in dbs.items():
                    for row in ts.get(table,[]):
                        if references(payload(row),slopes):block('先删除基读关联评估',ref('assessment',row['record_id'],db+'|'+table))
            for folder in (paths.parsed_dir,paths.extracted_dir,paths.graph_dir):
                remove(folder)
            for file in (paths.state_json,paths.basic_state_json,paths.graph_json,paths.basic_graph_json,paths.completeness_json,paths.evaluation_json,
                         paths.multimodal_catalog_json,paths.multimodal_quality_json):remove(file)
            for name in ('screening.json','evaluation.json','screening.basic.json','evaluation.basic.json'):
                remove(paths.output_dir/'risk'/name)
            for name in ('SlopeKG_成果展示_离线版.html','SlopeKG_风险研判_离线版.html'):remove(paths.output_dir/'share'/name)
            from .source_catalog import basic_files
            from .deletion import digest
            fingerprints=tuple((p.name,p.stat().st_size,p.stat().st_mtime_ns) for p in basic_files(paths.raw_dir))
            rewrite(paths.output_dir/'maintenance/basic-suppression.json',{'fingerprint':digest(fingerprints)})
            # Shared OCR/model cache stays; task-owned rendered page assets are checked per document.
            def strings(value):
                if isinstance(value,str):yield value
                elif isinstance(value,dict):
                    for k,v in value.items():yield k;yield from strings(v)
                elif isinstance(value,list):
                    for v in value:yield from strings(v)
            other_refs=set(strings(others))
            other_names={Path(s).name for s in other_refs if len(s)<4096 and ('/' in s or '\\' in s)}
            for doc in read_jsonl(paths.parsed_dir/'documents.jsonl'):
                did=doc.get('id')
                if did and did not in other_refs:remove(paths.assets_dir/did)
            images={row['image_path'] for name in ('ocr_tasks.jsonl','ocr_results.jsonl') for row in read_jsonl(paths.parsed_dir/name) if row.get('image_path')}
            for image in images:
                file=Path(image);file=file if file.is_absolute() else paths.root/file
                if file.is_relative_to(paths.assets_dir) and image not in other_refs and file.name not in other_names:remove(file)
    if target['kind'] in {'slope','slope_batch'}:
        ids={t['id'] for t in slope_targets(target)}
        # Delete materialized rows carrying this slope, including generated fields and audit payloads.
        folders=(paths.graph_dir,paths.web_data_dir,paths.extracted_dir,paths.output_dir/'risk',paths.manual_dir)
        def prune(value):
            if isinstance(value,list):return [prune(v) for v in value if not references(v,ids)]
            if isinstance(value,dict):return {k:prune(v) for k,v in value.items() if k not in ids}
            return value
        for folder in folders:
            for file in folder.glob('*'):
                if file.suffix not in {'.json','.jsonl'} or file.name in {'rules.json','dossier_recognition.json','slope_overrides.json'}:continue
                value=read_jsonl(file) if file.suffix=='.jsonl' else read_json(file,{})
                if references(value,ids):rewrite(file,prune(value),file.suffix=='.jsonl')
        # These are generated exports, never original source evidence.
        for file in paths.graph_dir.glob('*.graphml'):
            if references(file.read_text(encoding='utf-8'),ids):remove(file)
    if target['kind']=='assessment':
        database,_,table=target['route'].partition('|')
        case=next((payload(r) for r in dbs.get(database,{}).get(table,[]) if r['record_id']==target['id']),{})
        lineage=case.get('recognition_lineage') or {}
        other_cases=[payload(r) for ts in dbs.values() for name in ('assessment_case','hybrid_case')
                     for r in ts.get(name,[]) if r['record_id']!=target['id']]
        history=lineage.get('history_id')
        if history and Path(history).name==history:
            folder=paths.output_dir/'debug-history'/history
            meta=read_json(folder/'record.json',{})
            removed={(r['database'],r['table'],r['where'].get('record_id')) for r in plan['rows']}
            shared=any(references(payload(r),{history,'history-'+history}) for db,ts in dbs.items()
                       for name,rows in ts.items() for r in rows
                       if (db,name,r.get('record_id')) not in removed)
            if not shared and str(meta.get('label','')).startswith(('Agent国标提交','国标评估来源')) and not read_json(folder/'reviews.json',[]):
                remove(folder)
        # Intake receipts are derived indexes, not recognition facts.
        for file in (paths.output_dir/'assessment-debug/intake').glob('*.json'):
            receipt=read_json(file,{})
            rows=receipt.get('cases',[])
            kept=[r for r in rows if r.get('case_id')!=target['id']]
            if kept!=rows:
                if kept:rewrite(file,{**receipt,'cases':kept})
                else:remove(file)
        run_id=lineage.get('agent_run_id')
        if run_id and not any(references(c,{run_id}) for c in other_cases):
            for task in tasks:
                if task['target']!=ref('task',run_id,'agent'):continue
                for name in task['files']:
                    file=Path(name);value=read_json(file,{})
                    for field in ('assessment','assessment_submission','assessment_preview'):value.pop(field,None)
                    rewrite(file,value)
                root=paths.output_dir/'agent-recognition/runs'/run_id
                for name in ('workspace/outputs/assessment.json','workspace/assessment-contract.json',
                             'control/assessment-receipt.json','control/final-assessment-preview.json',
                             'control/assessment-previews','control/assessment-receipts',
                             'control/resume-drafts/assessment.json'):
                    remove(root/name)
    if target['kind'] in {'task','slope','slope_batch','assessment','adopted','monitoring','inspection'}:
        ids={t['id'] for t in slope_targets(target)}
        # Assessment runs include SDK dependencies; inspect their small ownership
        # manifests, never traverse those trees to search report text.
        for file in (paths.output_dir/'hybrid-assessment/agent-runs').glob('*/result.json'):
            value=read_json(file,{})
            if target['kind']=='assessment' and value.get('case_id')==target['id']:
                from ..core.task_state import alive
                if value.get('status')=='running' and (not value.get('execution') or alive(value['execution'])):block('相关研判执行记录仍在运行，请先确认退出')
                elif value.get('sdk_execution') and alive(value['sdk_execution']):block('相关研判子进程仍在运行')
                else:remove(file.parent)
        if target['kind']=='monitoring':
            folder=paths.output_dir/'monitoring_experiments'
            for file in folder.rglob('*.json'):
                value=read_json(file,{})
                if value.get('monitoring_batch_id')==target['id']:
                    remove(file)
                    pointer=read_json(folder/'catalog.json',{})
                    if pointer.get('report_file')==file.relative_to(folder).as_posix():remove(folder/'catalog.json')
        def report_files(folder):
            import stat
            if not folder.is_dir():return
            for child in folder.iterdir():
                info=child.lstat()
                if stat.S_ISLNK(info.st_mode) or getattr(info,'st_file_attributes',0)&getattr(stat,'FILE_ATTRIBUTE_REPARSE_POINT',0):continue
                if stat.S_ISDIR(info.st_mode):yield from report_files(child)
                else:yield child
        for folder in (paths.output_dir/'share',):
            for file in report_files(folder):
                if file.is_file() and file.suffix in {'.html','.json','.jsonl','.md','.txt'}:
                    needles=[i.encode('utf-8') for i in ids]
                    overlap=max(map(len,needles),default=1)
                    with file.open('rb') as stream:
                        tail=b''
                        while chunk:=stream.read(1024*1024):
                            if any(needle in tail+chunk for needle in needles):remove(file);break
                            tail=chunk[-overlap:]
        audit=paths.manual_dir/'audit.jsonl'
        rows=read_jsonl(audit)
        if any(references(r,ids) for r in rows):rewrite(audit,[r for r in rows if not references(r,ids)],True)
