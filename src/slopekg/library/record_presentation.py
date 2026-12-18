"""Readable record summaries. Display metadata never changes stored business facts."""


def filename(value):
    return str(value).replace('\\', '/').rsplit('/', 1)[-1]


def independent_summary(item):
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
    return result
