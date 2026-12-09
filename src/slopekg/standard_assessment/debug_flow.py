"""Read and export saved assessment evidence; never creates recognition trials."""
from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
from urllib.parse import urlencode
import zipfile

from ..debug.recognition_debug import (
    _document,
    _clean,
    _safe_location,
    DENIED_HASHES,
    debug_source,
)
from .contract import applicability, encoded
from .service import StandardAssessmentService
from ..core.provenance import source_revision

STAGES=[('source','PDF与识别快照'),('raw','识别原始候选'),('mapping','字段转换与未采用项'),
        ('scope','对象、时期与工况校核'),('inputs','有效输入与来源选择'),('judgment','专业判断与模型输入输出'),
        ('table15','表15：危害程度'),('table17','表17：危险性'),('gaps','缺口、冲突与不确定结果'),
        ('versions','评估版本与人工复核')]
BRIDGE_REVISION=source_revision(Path(__file__).parent)


def service(paths,workspace='debug'):
    if workspace not in {'debug','main'}:raise ValueError('无效评估工作区')
    return StandardAssessmentService(paths,database=paths.output_dir/'assessment-debug/assessment.sqlite' if workspace=='debug' else None)










def flow(paths,case_id,result_id=None,workspace='debug'):
    api=service(paths,workspace);data=api.get_case(case_id);case=data['case']
    for source_path,digest in case.get('source_hashes',{}).items():
        if digest in DENIED_HASHES:raise ValueError('该案例引用非开放资料，不在本调试展示范围')
        _safe_location(source_path,paths.root)
    for ctx in data['contexts']:
        if ctx.get('source_sha256') in DENIED_HASHES:raise ValueError('该案例引用非开放资料，不在本调试展示范围')
        _safe_location(ctx['source_path'],paths.root)
    results=data['results'];result=next((r for r in results if r['result_id']==result_id),None) if result_id else next((r for r in reversed(results) if r['is_current']),None)
    if result_id and not result:raise ValueError('结果版本不属于此案例')
    lineage=case.get('recognition_lineage',{})
    # Only validate saved provenance when present; no candidate generation.
    if lineage:
        ctx=lineage['source_context']
        run,_,doc=_document(paths,ctx['route'],ctx['run_id'],ctx['document'])
        source=debug_source(paths,route=ctx['route'],run_id=ctx['run_id'],document=ctx['document'])
        if hashlib.sha256(source.read_bytes()).hexdigest()!=lineage['source_sha256'] or hashlib.sha256(encoded(run).encode()).hexdigest()!=lineage['recognition_run_hash']:
            raise ValueError('绑定的识别快照校验失败')
    initial_ids=set(case['fact_ids'])
    if result:
        initial_ids={f['typed_fact_id'] for f in case.get('debug_mapping',[]) if f.get('accepted')} if 'debug_mapping' in case else (set(case['fact_ids']) if result.get('is_current') else set())
        for resolution in result.get('resolved_variables',{}).values():
            initial_ids.update(resolution.get('candidate_fact_ids',[]))
            if resolution.get('selected_fact_id'):initial_ids.add(resolution['selected_fact_id'])
    judgment_id=(result or {}).get('partials',{}).get('professional_context_task',{}).get('derivation_id')
    derivations=[d for d in data['derivations'] if not result or d['derivation_id'] in result['trace_derivation_ids'] or d['derivation_id']==judgment_id]
    for d in derivations:initial_ids.update(d['input_fact_ids']);initial_ids.update(d['output_fact_ids'])
    facts=[api.store.get('fact_assertion',fid) for fid in sorted(initial_ids)]
    scope=result.get('assessment_scope',case['scope']) if result else case['scope']
    scope_rows=[{'record_type':'assessment_scope','assessment_scope':scope,'hazard_type_supported':case.get('hazard_type_supported',False),
                 'reason':'已绑定来源滑坡候选；时期、工况和逐条事实适用性仍按下列记录核查。' if case.get('hazard_type_supported') else
                          '来源对象尚未确认为本流程适用的滑坡体；本次停止套用滑坡表，不将危岩体、工程或普通边坡自动当作滑坡。'},
                *[{'fact_id':f['fact_id'],'variable':f['variable_code'],'value':f['value'],'source_role':f['role'],
                 'source_scope':f['scope'],'assessment_scope':scope,**applicability(f,{'scope':scope})} for f in facts]
                ]
    r=result or {};partials=r.get('partials',{})
    rule_snapshot=case.get('debug_rule_snapshots',{}).get(r.get('rule_snapshot_hash'),case.get('debug_rule_snapshot') or (api.rules if r.get('rule_snapshot_hash')==api.rules_hash else {'status':'该历史规则快照未保存，不用当前规则冒充旧版'}))
    old_sources=[]
    if not case.get('debug_raw_records'):
        for sid in sorted({sid for f in facts for sid in f['source_record_refs']}):
            try:old_sources.append(api.store.get('source_record',sid))
            except KeyError:old_sources.append({'record_ref_id':sid,'status':'not_saved','reason':'该历史来源实体未保存，不按引用ID补造原文。'})
    records={'source':[{'lineage':lineage,'case_id':case_id,'scope':case['scope'],'rules_version':r.get('rule_version'),
                        'rule_snapshot_hash':r.get('rule_snapshot_hash'),'note':'仅本地确定性预评估；模型辅助与专业确认分别执行'}],
             'raw':case.get('debug_raw_records') or old_sources,
             'mapping':case.get('debug_mapping') or [{'fact_id':f['fact_id'],'variable':f['variable_code'],'origin_kind':f['origin_kind'],'value':f['value'],'source_record_refs':f['source_record_refs'],'note':'既有评估输入；未保存新版识别字段转换日志，不补造日志。'} for f in facts],
             'scope':scope_rows,
             'inputs':[{'variable':k,**v} for k,v in r.get('resolved_variables',{}).items()],
             'judgment':[d for d in derivations if d.get('method_kind')=='llm'] or [{'execution_status':'not_run','reason':'尚未发送专业判断模型请求；已有结论可直接查表，缺依据则保留缺口。'}],
             'table15':[{'rule':rule_snapshot.get('table15'),'calculation':partials.get('table15'),
                         'derivations':[d for d in derivations if d.get('method_id')=='M-T15']}],
             'table17':[{'result':r.get('table17_result'),'branches':r.get('table17_branches'),
                         'rule':rule_snapshot.get('table17'),'basis_status':r.get('basis_status'),
                         'derivations':[d for d in derivations if d.get('method_id')=='M-T17'],
                         'workflow_status':r.get('workflow_status'),'formal_assessment_enabled':False}],
             'gaps':[*({'record_type':'missing',**m} for m in r.get('minimal_missing',[])),
                     *({'record_type':'conflict',**c} for c in r.get('conflicts',[]))],
             'versions':[{'record_type':'result',**v} for v in results]+[{'record_type':'review',**v} for v in data['reviews']]}
    if r.get('table17_result',{}).get('grade') is None and len(r.get('table17_result',{}).get('possible_grades',[]))>1:
        records['gaps'].append({'record_type':'multiple_outcomes','possible_grades':r['table17_result']['possible_grades'],'reason':'输入范围已给，保留可能结果，不取均值或补造单值。'})
    if case['scope']['time']['kind']=='unknown' or case['scope']['scenario']['code']=='unspecified':
        records['gaps'].append({'record_type':'scope_unresolved','scope':case['scope'],
            'reason':'本次对象时期或工况仍未明确；即使存在查表格值，也仅可作带此待核前提的候选，不视为已具备可靠适用输入。'})
    link='./recognition-debug.html?'+urlencode({**lineage.get('source_context',{}),'run':lineage.get('source_context',{}).get('run_id',''),'stage':'facts','assessment_case':case_id}) if lineage else None
    if not lineage:records['source'].append({'record_type':'recognition_history_unbound','reason':'此既有案例尚未关联识别历史；现有评估输入、规则及复核可读，上游识别过程不补造。'})
    return _clean({'case':case,'workspace':workspace,'selected_result':result,'results':results,'facts':facts,'contexts':data['contexts'],
                   'stages':[{'id':key,'label':label,'count':len(records[key])} for key,label in STAGES],
                   'records':records,'recognition_link':link,'new_model_requests':0})


def export(paths,case_id,workspace='debug'):
    from ..debug.debug_history import export_record
    data=flow(paths,case_id,workspace=workspace);buffer=io.BytesIO()
    with zipfile.ZipFile(buffer,'w',zipfile.ZIP_DEFLATED) as z:
        z.writestr('assessment-flow.json',json.dumps(data,ensure_ascii=False,indent=2))
        history=data['case'].get('recognition_lineage',{}).get('history_id')
        if history:z.writestr('recognition-history.zip',export_record(paths,history))
    return buffer.getvalue()
