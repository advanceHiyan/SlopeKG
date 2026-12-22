"""Read-only projections of adopted engineering facts and saved analysis reports."""
from collections import defaultdict
from contextlib import closing, contextmanager
import json
import sqlite3

from ..library import attribute_journal, slope_library

# The dictionary remains authoritative for names, units and ordering.
METRICS = {
    'slope_height_m', 'slope_length_m', 'slope_gradient', 'slide_direction_deg',
    'body.height_m', 'body.width_m', 'body.length_m', 'body.thickness_m', 'body.volume_m3',
    'body.size_class', 'body.failure_mode', 'hazard_site.type', 'technical_condition_grade',
    'stability.factor', 'stability.requirement', 'stability.conclusion', 'stability.residual_thrust_kn_m',
    'disaster_history.event_volume_m3', 'cracks.items.width_mm', 'cracks.items.strike_deg',
    'plane.direction_deg', 'plane.dip_deg', 'facility_function', 'surface_deformation_grade',
}
KINDS = dict(body='滑体或危岩体', section='剖面', plane='结构面', crack='裂缝', facility='工程设施',
             rock='岩体', material='岩土材料', segment='坡段', hazard_site='灾点', event='灾害事件',
             monitoring_point='监测点', uplift='隆起')
@contextmanager
def _read(path):
    if not path.is_file():
        yield None
        return
    # Do not use the normal initializing/repairing database context for a GET.
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        yield db


def _latest(db, slope_id):
    if db is None:
        return
    for row in db.execute('SELECT summary,report FROM analyses WHERE slope_id=? ORDER BY rowid DESC', (slope_id,)):
        meta = json.loads(row['summary'])
        if meta.get('status') == 'complete' and not meta.get('method'):
            report = json.loads(row['report'])
            if report.get('slope_id') == slope_id and report.get('status') == 'complete' and not report.get('method'):
                return report


def _text(value):
    if isinstance(value, list):
        return '、'.join(map(str, value))
    if isinstance(value, bool):
        return '是' if value else '否'
    return '' if value is None else str(value)


def _summary(report):
    if not report:
        return '暂无专业分析'
    return report.get('summary') or '已有专业分析，详见报告'


class Graph:
    def __init__(self):
        self.nodes = {}
        self.edges = {}

    def node(self, key, layer, role, label, subtitle='', **data):
        return self.nodes.setdefault(key, dict(id=key, layer=layer, role=role, label=label,
                                              subtitle=subtitle, details=[], pages=[], **data))

    def edge(self, start, end, label, detail=None):
        if start not in self.nodes or end not in self.nodes or start == end:
            return
        edge = self.edges.setdefault((start, end, label), dict(source=start, target=end, label=label, details=[]))
        if detail and detail not in edge['details']:
            edge['details'].append(detail)

    def payload(self, **data):
        return dict(nodes=list(self.nodes.values()), edges=list(self.edges.values()), **data)


def _page(node, source, page, quote=''):
    if not isinstance(page, int) or isinstance(page, bool) or page < 1:
        return
    ref = dict(source=source, page=page, quote=quote)
    if ref not in node['pages']:
        node['pages'].append(ref)


def _slope(g, slope, report, hazards):
    sid = slope['id']
    station = '～'.join(filter(None, (slope['start_station_raw'], slope['end_station_raw'])))
    address = ' '.join(filter(None, (slope['route_code'], station, slope['side'])))
    node = g.node(sid, 'object', 'slope', slope['name'], address, slope_id=sid,
                  hazards=hazards, report_id=report['id'] if report else '')
    node['details'].append(dict(title='灾害类型', text='、'.join(hazards) or '未填'))
    if report:
        node['details'].append(dict(title='专业分析', text=_summary(report)))
    return node


def _facts(db, sid):
    return [attribute_journal.read(row) for row in db.execute("""
        SELECT r.* FROM attribute_records r LEFT JOIN attribute_fields f ON f.field_code=r.field_code
        WHERE r.slope_id=? AND r.status='adopted' AND r.entry_kind='dossier'
        ORDER BY f.ordinal,r.created_at,r.record_id""", (sid,))]


def _hazards(facts):
    values = defaultdict(list)
    for row in facts:
        if row['field_code'] in ('hazard_site.type', 'disaster_history.disaster_types'):
            v = json.loads(row['raw_value']) if isinstance(row, sqlite3.Row) else row['raw_value']
            values[row['field_code']].extend(v if isinstance(v, list) else [v])
    return list(dict.fromkeys(values['hazard_site.type'] or values['disaster_history.disaster_types']))


def _documents(db, sid):
    return dict(db.execute("""SELECT DISTINCT s.hash,s.name FROM bindings b JOIN sources s
                              ON s.hash=b.source_hash WHERE b.slope_id=? ORDER BY s.name""", (sid,)))


def _metric_group(code):
    if code.startswith('stability.'):
        return '稳定性与推力'
    if code.startswith('plane.'):
        return '结构面产状'
    if code.startswith('cracks.'):
        return '裂缝特征'
    if code in ('body.failure_mode', 'hazard_site.type', 'facility_function', 'technical_condition_grade',
                'surface_deformation_grade'):
        return '灾害与工程状态'
    return '几何与规模'


def _local(db, slope, report):
    sid = slope['id']
    g = Graph()
    facts = _facts(db, sid)
    root = _slope(g, slope, report, _hazards(facts))
    subjects = list(db.execute('SELECT * FROM slope_subjects WHERE slope_id=? ORDER BY rowid', (sid,)))
    for row in subjects:
        g.node(row['id'], 'object', 'subject', row['label'], KINDS.get(row['kind'], '局部对象'),
               kind=row['kind'])
    for row in subjects:
        g.edge(row['parent_id'] or sid, row['id'], '包含')
    documents = _documents(db, sid)
    for h, name in documents.items():
        g.node(h, 'source', 'document', name)
        g.edge(sid, h, '依据')
    record_nodes = {}
    for row in facts:
        code, owner, scope = row['field_code'], row['subject_id'] or sid, row['fact_scope']
        if owner not in g.nodes:
            continue
        name = row.get('field_label') or code
        unit = row['unit'] if row['unit'] != '1' else ''
        value = _text(row['raw_value'])
        if unit and not value.endswith(unit):
            value += ' ' + unit
        scenario = scope.get('scenario', {}).get('raw')
        parts = [scope.get(k) for k in ('calculation_unit','mode','symbol')] + [scenario]
        context = ' · '.join(dict.fromkeys(filter(None, parts))) or row['item_key']
        detail = dict(title=name + (' · ' + context if context else ''), text=value,
                      record=row['record_id'], field=code, scenario=scenario, mode=scope.get('mode'), pages=[])
        target = owner
        if code in METRICS:
            group = _metric_group(code)
            target = owner + ':' + group
            metric = g.node(target, 'metric', 'metric', group, g.nodes[owner]['label'], owner=owner)
            g.edge(owner, target, '指标')
            metric['details'].append(detail)
        record_nodes[row['record_id']] = (target,detail)
        for member in scope.get('related_subjects', []):
            if member in g.nodes and g.nodes[member]['role'] == 'subject':
                g.edge(owner, member, '共同参与', detail)
        for source in [row['source'], *row.get('supporting_sources', [])]:
            h = source.get('source_hash')
            if h not in documents:
                continue
            for ref in source.get('references') or [source]:
                page = ref.get('physical_page')
                quote = ref.get('quote', '')
                _page(detail, h, page, quote)
                _page(g.nodes[h], h, page)
                _page(g.nodes[owner], h, page)
            if target!=sid:
                g.edge(target, h, '见原页', detail if code in METRICS else None)
        if owner != sid and (code in METRICS or not g.nodes[owner]['details']):
            g.nodes[owner]['details'].append(detail)
    for node in g.nodes.values():
        if node['role'] == 'metric':
            node['values'] = [d['text'] for d in node['details'] if d['field']=='stability.factor'] or [
                d['text'] for d in node['details'][:3]]
    if report:
        _analysis(g, root, report, record_nodes, documents)
    for h in documents:
        pages = sorted(set(p['page'] for p in g.nodes[h]['pages']))
        g.nodes[h]['subtitle'] = f'引用 {len(pages)} 页' if pages else '已关联 · 暂无页码'
    return g.payload(slope_id=sid, report_id=root['report_id'])


def _refs(item):
    from ..assessment.analysis_engine import references
    return dict.fromkeys([*item.get('refs', []), *references(item.get('body', ''))])


def _methods(report):
    for item in report.get('findings', []):
        if item.get('method') and item['method'] != 'other':
            yield item


def _analysis(g, root, report, records, documents):
    rid = report['id']
    core = g.node(rid, 'analysis', 'report', '专业分析', '生成于 ' + report['created'][:10])
    g.edge(root['id'], rid, '研判')
    core['details'].append(dict(title='报告摘要', text=_summary(report)))
    receipts = {r['id']:r for r in report.get('receipts', [])}
    sources = report.get('sources', {})
    references = report.get('references', {})

    def cite(node, item):
        key = node['id']
        for ref in _refs(item):
            if ref in receipts:
                g.edge(key, ref, '复算')
                continue
            if ref in references:
                r = references.get(ref, {})
                current = records.get(r.get('record_id'))
                if current:
                    owner, field = current
                    g.edge(key, owner, '引用', dict(title=ref+' · '+r.get('label',''), text=r.get('quote',''),
                                                  record=field['record'], field=field['field']))
                doc, page, quote = r.get('document'), r.get('page'), r.get('quote','')
            elif ref.startswith('D') and ':' in ref and ref.partition(':')[2].isdigit():
                doc, number = ref.split(':')
                page, quote = int(number), ''
            else:
                continue
            h = sources.get(doc, {}).get('id')
            if h in documents:
                _page(node, h, page, quote)
                _page(g.nodes[h], h, page)
                g.edge(key, h, '引证')

    # Keep receipt identifiers local to this one saved report. No recalculation or model call.
    for ref, item in receipts.items():
        result = item['result']
        value = result.get('value')
        unit = result.get('unit')
        title = item['title']
        # Keep the saved title in details. Do not derive scope from its wording.
        if item['method'] == 'materials' and isinstance(value, dict) and {'c_kpa','phi_deg'} <= value.keys():
            title = '抗剪参数'
            display = f"c={value['c_kpa']} kPa，φ={value['phi_deg']}°"
        elif isinstance(value, dict):
            display = ''
        else:
            display = _text(value) + (' '+unit if unit and unit!='1' else '')
        node = g.node(ref, 'analysis', 'receipt', title, ref+' · '+(display or result.get('message','')),
                      method=item['method'])
        node['details'].append(dict(title='复算回执 '+ref+' · '+item['title'], text=str(result.get('message') or display)))
        if isinstance(value, dict) and not display:
            node['details'].append(dict(title='计算结果', text=json.dumps(value, ensure_ascii=False, indent=2)))
        node['details'].append(dict(title='计算输入', text=json.dumps(item['inputs'], ensure_ascii=False, indent=2)))
    for ref, item in receipts.items():
        cite(g.nodes[ref], item)
    cite(core, {'body': report.get('summary', '')})

    for item in _methods(report):
        key = 'method:'+item['method']
        method = g.node(key,'analysis','method',item['title'],'报告方法')
        method['details'].append(dict(title=item['title'], text=item['body']))
        g.edge(rid, key, '核查')
        cite(method, item)
    for ref, item in receipts.items():
        method = 'method:'+item['method']
        g.edge(method if method in g.nodes else rid, ref, '复算')

    for item in report.get('findings', []):
        if not item.get('method') or item['method'] == 'other':
            core['details'].append(dict(title=item['title'], text=item['body']))
            cite(core, item)


def _overview(db, reports, route, query):
    g = Graph()
    routes = set()
    for slope in db.execute('SELECT * FROM slopes ORDER BY route_code,start_station_m,name'):
        sid, road = slope['id'], slope['route_code'] or ''
        if road:
            routes.add(road)
        if route and route.casefold()!=road.casefold():
            continue
        facts = list(db.execute("""SELECT field_code,raw_value FROM attribute_records WHERE slope_id=?
            AND entry_kind='dossier' AND status='adopted' AND (field_code IN ('hazard_site.type',
            'disaster_history.disaster_types') OR field_code LIKE 'administrative_division.%')""",(sid,)))
        hazards = _hazards(facts)
        areas = {r['field_code'].split('.')[-1]: _text(json.loads(r['raw_value'])) for r in facts}
        region = ''.join(areas.get(k,'') for k in ('province','city','county_or_district'))
        report = _latest(reports, sid)
        documents = _documents(db, sid)
        methods = list(_methods(report)) if report else []
        search = [slope['name'],road,region,slope['start_station_raw'],slope['end_station_raw'],*hazards,
                  *documents.values(),_summary(report),*(m['title'] for m in methods)]
        if query and query.casefold() not in ' '.join(filter(None, search)).casefold():
            continue
        _slope(g, slope, report, hazards)
        for kind, label in [('路线',road),('区域',region)]:
            if label:
                key = kind+':'+label
                g.node(key,'object','route',label,kind)
                g.edge(key, sid, '沿线' if road==label else '辖区')
        for h, name in documents.items():
            g.node(h,'source','document',name)
            g.edge(sid, h, '依据')
        for row in db.execute("""SELECT source,context FROM attribute_records WHERE slope_id=?
                              AND entry_kind='dossier' AND status='adopted'""", (sid,)):
            for source in [json.loads(row['source']), *json.loads(row['context']).get('supporting_sources',[])]:
                h = source.get('source_hash')
                if h in documents:
                    for ref in source.get('references') or [source]:
                        _page(g.nodes[h], h, ref.get('physical_page'))
        for hazard in hazards:
            g.node('hazard:'+hazard,'metric','hazard',hazard,'灾害类型')
            g.edge(sid,'hazard:'+hazard,'灾害')
        for method in methods:
            key = 'method:'+method['method']
            node = g.node(key,'analysis','method',method['title'],'专业分析方法')
            finding = dict(title=slope['name'], text=method['body'], slope_id=sid, report_id=report['id'])
            node['details'].append(finding)
            g.edge(sid,key,'核查',finding)
    for edge in g.edges.values():
        for key in (edge['source'],edge['target']):
            node = g.nodes[key]
            if node['role']!='slope':
                node['count'] = node.get('count',0)+1
    return g.payload(routes=sorted(routes))


def project(paths, *, slope_id=None, route='', query=''):
    with _read(slope_library.database_path(paths)) as db, _read(
            paths.output_dir/'professional-analysis'/'reports.sqlite3') as reports:
        if slope_id is None:
            return _overview(db, reports, route.strip(), query.strip()) if db else Graph().payload(routes=[])
        slope = db.execute('SELECT * FROM slopes WHERE id=?',(slope_id,)).fetchone() if db else None
        if not slope:
            raise KeyError('未找到边坡档案')
        return _local(db, slope, _latest(reports,slope_id))
