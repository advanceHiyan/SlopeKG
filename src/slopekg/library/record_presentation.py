"""Readable record summaries. Display metadata never changes stored business facts."""
from collections import defaultdict
import json
import re

RESULT_TABLES = {'assessment_result', 'hybrid_result', 'review_decision', 'hybrid_review'}
VARIABLES = {'development': '发育程度', 'harm': '危害程度', 'assessment_basis': '灾情／险情口径',
             'threatened_people': '受威胁人数', 'potential_loss_wan': '潜在经济损失',
             'direct_loss_wan': '直接经济损失', 'deaths': '伤亡情况', 'observations': '现场观察',
             'geological_context': '地质环境', 'triggers_and_geological_context_review': '环境与诱因核对'}
SCENARIOS = {'natural': '天然工况', 'rainstorm': '暴雨工况', 'earthquake': '地震工况',
             'normal': '正常工况', 'rainfall': '降雨工况', 'unknown': '工况待核对',
             'unspecified': '工况未明确', 'other': '其他工况'}


def payload(row):
    try: return json.loads(row.get('payload', '{}'))
    except (ValueError, TypeError): return {}


def readable(value):
    return isinstance(value, str) and value.strip() and not re.match(
        r'^(?:source-object:|(?:agentcase|debugcase|workspacecase|hybrid|slope|pdf|fact|attr)_|slope-[0-9a-f]{20})', value)


def filename(value):
    return str(value).replace('\\', '/').rsplit('/', 1)[-1]


def period(scope):
    time = scope.get('time') or {}
    start, end = time.get('start'), time.get('end')
    return (start if start == end or not end else f'{start} 至 {end}') if start else time.get('raw') or '资料时期未明确'


def assessment_context(case):
    scope = case.get('scope') or case.get('packet', {}).get('scope') or {}
    scenario = scope.get('scenario') or {}
    return period(scope) + ' · ' + (scenario.get('raw') or SCENARIOS.get(scenario.get('code'), '工况未明确'))


def slope_names(tables):
    names = {r['id']: r['name'] for r in tables.get('slopes', [])}
    for row in tables.get('slope_dossier', []): names[row['id']] = row['label']
    return names


def assessment_label(case, names=None):
    names = names or {}
    lineage = case.get('recognition_lineage') or {}
    subject = (case.get('scope') or case.get('packet', {}).get('scope') or {}).get('subject', {})
    for value in (case.get('slope_name'), case.get('workspace_slope_label'), case.get('label'),
                  lineage.get('subject_label'), (case.get('agent_proposal') or {}).get('label'), subject.get('label'),
                  names.get(case.get('slope_id')), names.get(case.get('workspace_slope_id')),
                  names.get(subject.get('canonical_object_id')), names.get(case.get('target_ref'))):
        if readable(value): return value
    return '边坡 ' + case['slope_id'] if readable(case.get('slope_id')) else '名称未记录的评估对象'


def assessment_state(case, results, reviews, hybrid=False, *, checks=None):
    # Follow-up answers are not new assessment conclusions. Never report an old
    # input revision as the current result, or a fact review as a result review.
    if hybrid and checks is not None:
        from ..assessment.evidence_contract import is_v2
        packet = case.get('packet', {})
        if not is_v2(packet):
            return {'status': '历史评价只读', 'tone': 'pending', 'result_summary': '',
                    'next_action': '打开记录查看原结果，重新选择资料后可建立新评价。'}
        stale = checks.inspect(case)['stale_reasons']
        if stale:
            return {'status': '依据已变化，需重新核对', 'tone': 'pending', 'result_summary': '',
                    'issue': '；'.join(stale), 'next_action': '打开记录，选择“补充资料 / 重新核对”。'}
        if packet.get('scope', {}).get('scenario', {}).get('code') == 'unknown':
            return {'status': '资料已保存，工况待核对', 'tone': 'pending', 'result_summary': '',
                    'next_action': '打开记录，核对工况后建立新评价。'}
    evaluations = [r for r in results if not r.get('question')]
    current = [r for r in evaluations if hybrid and r.get('packet_hash') == case.get('packet_hash') or
               not hybrid and r.get('resolution_version') == case.get('resolution_version')]
    if not current:
        return {'status': '资料已更新，需重新评估' if evaluations else '尚未评估', 'tone': 'pending',
                'next_action': '打开记录，检查资料后再评估。', 'result_summary': ''}
    result = current[-1]
    matched = [r for r in reviews if (r.get('result_id') or r.get('target_id')) == result.get('result_id')]
    review = matched[-1] if matched else {}
    if hybrid:
        from ..assessment.evidence_contract import has_unresolved_calculation
        assessment = result.get('assessment') or {}
        status = {'failed': '评估失败', 'calculated': '计算已完成，待复核'}.get(result.get('status'),
                  '已有研判建议，待复核' if assessment.get('decision') == 'propose' else '依据不足，未形成结论')
        issue = '；'.join(str(v) for v in (result.get('agent', {}).get('errors') or [])) if result.get('status') == 'failed' else ''
        summary = assessment.get('summary') or ''
        if review:
            status = {'agree': '已记录认可意见', 'disagree': '已有不同意见', 'needs_evidence': '复核要求补充资料'}.get(review.get('decision'), status)
            issue = review.get('reason') or issue
        elif result.get('status') == 'calculated' and has_unresolved_calculation(result):
            status = '计算未得到完整结果，需核对'
        next_action = '打开评估，查看依据、缺口和复核意见。'
    else:
        workflow = result.get('workflow_status')
        status = {'invalid_request': '对象不适用此评估', 'needs_resolution': '存在冲突，待处理',
                  'needs_evidence': '缺少依据，尚未定级', 'ready_for_review': '已有候选等级，待复核',
                  'reviewed': '已有复核记录'}.get(workflow, '已有计算记录，待核对')
        if result.get('execution_status') == 'failed': status = '评估失败'
        grade = (result.get('table17_result') or {}).get('grade')
        summary = f'候选等级：{grade}' if grade else '尚未形成确定等级'
        missing = list(dict.fromkeys(VARIABLES.get(r.get('variable_or_feature'), '其他评估依据')
                                    for r in result.get('minimal_missing', [])))
        issue = '缺少可采用的' + '、'.join(missing) + '依据。' if missing else ''
        if workflow == 'invalid_request': issue = '当前对象不符合这套滑坡评估的适用条件。'
        if workflow == 'needs_resolution': issue = '资料存在冲突或多个可能结果，需核对后再评估。'
        next_action = '打开评估，查看缺口并补充或核对资料。' if workflow in {'needs_evidence', 'needs_resolution'} else '打开评估，查看结果与适用范围。'
        if review.get('professional_acceptance') is True and review.get('decision') == 'accept':
            status = '已专业复核'; summary = f'复核等级：{grade}' if grade else summary
    return {'status': status, 'tone': 'error' if status == '评估失败' else 'pending',
            'result_summary': summary, 'issue': issue, 'next_action': next_action}


def assessment_items(dbs, *, checks=None):
    names = {}
    for tables in dbs.values(): names.update(slope_names(tables))
    items = []
    for database, tables in dbs.items():
        for table, result_table, review_table in [('assessment_case', 'assessment_result', 'review_decision'),
                                                  ('hybrid_case', 'hybrid_result', 'hybrid_review')]:
            by_case, by_review = defaultdict(list), defaultdict(list)
            for row in tables.get(result_table, []):
                data = payload(row); by_case[data.get('case_id')].append(data)
            for row in tables.get(review_table, []):
                data = payload(row); by_review[data.get('case_id')].append(data)
            for rows in by_case.values(): rows.sort(key=lambda r: (r.get('resolution_version', 0), r.get('created_at', '')))
            for rows in by_review.values(): rows.sort(key=lambda r: r.get('created_at') or r.get('reviewed_at') or '')
            for row in tables.get(table, []):
                case = payload(row); rid = row['record_id']; lineage = case.get('recognition_lineage') or {}
                scope = case.get('scope') or case.get('packet', {}).get('scope') or {}
                scenario = scope.get('scenario') or {}
                sources = [lineage.get('source_name')]
                sources += [r.get('document') for r in case.get('packet', {}).get('evidence', [])]
                sources += [filename(p) for p in case.get('source_hashes', {}) if str(p).lower().endswith('.pdf')]
                sources = list(dict.fromkeys(s for s in sources if s))
                category = 'test' if case.get('test_run') else 'debug' if 'assessment-debug/' in database or case.get('test_only') else 'pilot' if 'assessment-pilot/' in database else 'business'
                simulated = case.get('test_only') is True or any(isinstance(g,dict) and g.get('code') == 'simulated_data' for g in (case.get('agent_proposal') or {}).get('gaps', []))
                item = {'target': {'kind': 'assessment', 'id': rid, 'route': database+'|'+table},
                        'label': assessment_label(case, names), 'category': category,
                        'category_label': '调试评估' if category == 'debug' else '历史试算' if category == 'pilot' else '资料与规则研判' if table == 'hybrid_case' else '国标预评估',
                        'test_label': '测试评估' if case.get('test_run') else '模拟测试资料' if simulated else '', 'period': period(scope),
                        'scenario': scenario.get('raw') or SCENARIOS.get(scenario.get('code'), '工况未明确'),
                        'source_names': sources, 'created_at': case.get('created_at', ''),
                        'version_label': (f"输入第 {case['resolution_version']} 版 · " if case.get('resolution_version') else '') + f'{len(by_case[rid])} 次结果',
                        'view_label': '查看评估', 'slope_id': case.get('workspace_slope_id') or case.get('slope_id', '')}
                item.update(assessment_state(case, by_case[rid], by_review[rid], table == 'hybrid_case',
                                            checks=checks if database == 'assessment-workspace/assessment.sqlite' else None))
                items.append(item)
    return items


def independent_summary(item, names):
    data = item['data']; kind = item['target']['kind']
    result = {k: item[k] for k in ('target', 'label', 'status')}
    result['created_at'] = data.get('generated_at') or data.get('created_at') or data.get('started_at') or ''
    if kind == 'monitoring':
        series = data.get('series') or []
        starts = sorted(s['first_time'] for s in series if s.get('first_time'))
        ends = sorted(s['last_time'] for s in series if s.get('last_time'))
        result.update(label=(data.get('site') or {}).get('label') or '监测资料', status='已保存监测数据',
                      source_names=[s.get('file_name') for s in series if s.get('file_name')],
                      period=f'{starts[0]} 至 {ends[-1]}' if starts and ends else '监测时期未记录',
                      result_summary=f"{data.get('files', len(series))} 份原表 · {data.get('observations', 0)} 条观测",
                      view_label='打开监测页面')
    elif kind == 'inspection':
        source = data.get('source') or {}
        result.update(label=filename(source.get('path') or source.get('file') or data.get('source_file') or '历史巡查资料') if isinstance(source, dict) else filename(source),
                      status='已保存巡查记录', period=f"{data.get('start') or '日期未记录'} 至 {data.get('end') or '日期未记录'}",
                      result_summary=f"{data.get('count', 0)} 条巡查记录", view_label='打开巡查页面')
    elif kind == 'adopted':
        result.update(label=names.get(item['target']['id']) or '历史人工采用记录', status='人工采用与资料关联', view_label='查看边坡')
    elif kind == 'assessment_run':
        packet = data.get('packet') or {}; scope = packet.get('scope') or {}
        sid = (scope.get('subject') or {}).get('canonical_object_id')
        assessment = data.get('assessment') or {}
        result.update(label=(names.get(sid) or '研判') + (' · 追问回复' if assessment.get('decision') == 'answer' else ' · 评估执行'), status={'completed':'执行完成','failed':'执行失败'}.get(data.get('status'), '执行记录'),
                      category='execution', category_label='执行过程', period=period(scope),
                      source_names=list(dict.fromkeys(e['document'] for e in packet.get('evidence', []) if e.get('document'))),
                      result_summary=assessment.get('summary') or '未保存评估结论',
                      errors=data.get('errors') or [], view_label='查看所属评估')
    return result
