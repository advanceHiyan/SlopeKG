"""Cleanup adapters for materialized views and shared recognition artifacts."""
from pathlib import Path
from ..core.storage import read_json, read_jsonl


def extend(paths, target, plan, tasks, lib, block, library_row, index):
    from .deletion import ROUTES, slope_targets
    from .slope_library import folder as library_folder
    references=index.references; payload=index.payload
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
            if (item['target'] != target and item['target']['route'] == target['route']
                    and references(item['run'].get('resumed_from'), ids)):
                block('续接任务仍在引用本次识别，请先处理续接任务：'+item['label'], item['target'])
        hashes={d.get('source_sha256') or d.get('sha256') for d in run.get('documents',[])}-{None,''}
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
                *(image_paths(payload(r)) for rows in lib.values() for r in rows))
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
            consumers = any(references(r, {sha}) for r in others)
            if not snapshots and not consumers:
                library_row('sources',source)
                if source['managed']:remove(library_folder(paths)/'sources'/(sha+'.pdf'))
        if route=='basic':
            # Other tasks may still depend on the parsed pages or shared OCR.
            for other in tasks:
                if other['target']==target:continue
                if any(d.get('source_adapter')=='basic_cache' or d.get('ocr_evidence') for d in other['run'].get('documents',[])):
                    block('先删除使用基读解析的任务：'+other['label'],other['target'])
            for folder in (paths.parsed_dir,paths.extracted_dir,paths.graph_dir):
                remove(folder)
            for file in (paths.state_json,paths.basic_state_json,paths.graph_json,paths.basic_graph_json,paths.completeness_json,paths.evaluation_json,
                         paths.multimodal_catalog_json,paths.multimodal_quality_json):remove(file)
            remove(paths.output_dir/'share/SlopeKG_成果展示_离线版.html')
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
    if target['kind'] in {'task','slope','slope_batch','monitoring','inspection'}:
        ids={t['id'] for t in slope_targets(target)}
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
