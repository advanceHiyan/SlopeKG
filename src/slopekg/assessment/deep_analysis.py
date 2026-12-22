"""One free-form turn. Only case-bound read tools and the existing calculation registry."""
from contextlib import closing
import json
import re
import sqlite3
from urllib.parse import urlencode

from ..models.prompts import Analysis, Discussion
from . import analysis_jobs, analysis_math, deep_attachments
from .analysis_api import compact, Incomplete
from .analysis_engine import Investigation, _functions, _CITATION, references
from .analysis_references import Materials

# Explicit citations only. T = temporary, K = session calculation, H = historical evidence.
_CHAT_REF = re.compile(r'\[(?P<prefix>[DNT][1-9][0-9]*:|[BCH][1-9][0-9]*\.|[DNTFAUCBHKL])(?P<start>[1-9][0-9]*)'
                       r'(?:[-～–—](?P=prefix)?(?P<stop>[1-9][0-9]*))?\]')


def reports(paths, sid, ids=None):
    """Read just the catalog or one consistent batch of selected reports, never another slope."""
    if ids == []:
        return {}
    path = analysis_jobs._file(paths)
    if not path.is_file():
        return {}
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True)) as db:
        if ids is None:
            rows = db.execute("""SELECT id,json_extract(report,'$.created'),json_extract(report,'$.method'),
                                 json_extract(report,'$.status') FROM analyses
                                 WHERE slope_id=? ORDER BY rowid DESC""", (sid,))
            return {k:dict(id=k, created=date, method=method, status=status) for k,date,method,status in rows}
        binds = ','.join('?' for _ in ids)
        rows = db.execute(f'SELECT id,report FROM analyses WHERE slope_id=? AND id IN ({binds})', (sid,*ids))
        result = {}
        for rid, raw in rows:
            item = json.loads(raw)
            if item['slope_id'] == sid and item['id'] == rid:
                result[rid] = item
        return result


def functions():
    pages, material, calculate = _functions()
    pages['function']['description'] = Discussion.PAGES
    material['function']['description'] = Discussion.MATERIAL
    params = material['function']['parameters']
    params['properties']['keys'] = dict(type='array', items=dict(type='string'))
    params.pop('required')
    return [pages, material, calculate]


class CaseMaterials(Materials):
    def read(self, key, page, image=False, box=None):
        if key in self.temporary:
            return deep_attachments.page(self.folder, self.temporary[key], page, image, box)
        return super().read(key, page, image, box)


def _alias(prefix, slot, number):
    # Slot one retains the original B1/C1/H1 spelling. Never renumber the remaining reports.
    return f'{prefix}{slot}.{number}' if slot != 1 else f'{prefix}{number}'


def _historical(mat, old, slot):
    """Keep report-local calculations and evidence distinct across removal and reselection."""
    origin = dict(report_id=old['id'], report_slot=slot, report_created=old.get('created'))
    current = {s['id']: k for k, s in mat.sources.items() if not s.get('temporary')}
    mapping = {k: current.get(v.get('id'), '') for k, v in old.get('sources', {}).items()}
    for row in old.get('receipts', []):
        mapping[row['id']] = _alias('C', slot, row['id'][1:])
    for i, (key, entry) in enumerate(old.get('references', {}).items(), 1):
        alias = mapping[key] = _alias('H', slot, i)
        item = dict(entry, document=mapping.get(entry.get('document'), ''), **origin)
        item['supporting_sources'] = [dict(s, document=mapping.get(s.get('document'), ''))
                                      for s in entry.get('supporting_sources', [])]
        mat.index[alias] = mat.records[alias] = item

    def reference(key):
        code, sep, page = key.partition(':')
        target = mapping.get(code, '')
        return target + sep + page if target else '旧报告·' + key

    def transform(match):
        return ''.join('['+reference(k)+']' for k in references(match[0])) or match[0]

    parts = [dict(title='报告摘要与人工勘误', body=old.get('summary') or '', notes=old.get('notes', []))]
    parts.extend(old.get('findings', []))
    for i, part in enumerate(parts, 1):
        entry = dict(part, body=_CITATION.sub(transform, part.get('body') or ''), **origin,
                     refs=[reference(k) for k in part.get('refs', [])])
        key = _alias('B', slot, i)
        mat.records[key] = entry
        mat.index[key] = dict(label=entry['title'], quote=entry['body'], notes=entry.get('notes'), **origin)
    for row in old.get('receipts', []):
        yield dict(row, id=mapping[row['id']], refs=[reference(k) for k in row.get('refs', [])],
                   locators=[], **origin)


class Conversation(Investigation):
    materials_type = CaseMaterials

    def prepare_case(self, session, folder, selected):
        mat = self.mat
        mat.folder = folder
        mat.temporary = {t['key']: t for t in session['attachments']}
        mat.sources.update(mat.temporary)
        self.documents = {}
        for k, doc in mat.sources.items():
            if k in mat.temporary:
                query = urlencode(dict(slope_id=session['slope_id'], id=session['id'], key=k))
                self.documents[k] = dict(doc, url='/api/professional/chat/file?'+query,
                                         preview='/api/professional/chat/page?'+query)
            else:
                prefix = '/api/slope-library/source?source=' if k.startswith('D') else '/api/professional/original?sha='
                self.documents[k] = dict(doc, url=prefix+doc['id'])
        ctx = mat.data
        sections = [('对象层级', ctx['subjects']), ('监测序列', ctx['monitoring']),
                    ('巡查记录', ctx['inspections']), ('资料状态', ctx['issues'])]
        sections += [('识别报告 '+r.get('run_id', ''), r) for r in ctx['reports']]
        sections += [('方法 · '+r['title'], r) for r in mat.catalog]
        sections += [('图件目录 · '+k, [f for snap in d['snapshots'] for f in snap['figures']])
                     for k, d in mat.originals.items()]
        for i, (label, content) in enumerate(sections, 1):
            key = f'L{i}'
            mat.records[key] = content
            mat.index[key] = dict(label=label)
        self.historical = []
        summaries = []
        for rid in session['report_ids']:
            slot = session['report_slots'][rid]['number']
            old = selected.get(rid)
            if not old:
                summaries.append(dict(报告编号=slot, 状态=Discussion.DELETED))
                continue
            self.historical.extend(_historical(mat, old, slot))
            key = _alias('B', slot, 1)
            header = mat.records[key]
            summaries.append(dict(报告编号=slot, 时间=old.get('created'), 摘要代号=key,
                摘要=header['body'] or mat.records.get(_alias('B', slot, 2), {}).get('body'),
                人工勘误=header['notes']))
        self.receipts = [r for turn in session['turns'] for r in turn.get('receipts', [])]
        self.previous = len(self.receipts)
        for r in self.historical + self.receipts:
            mat.records[r['id']] = r
            self.refs.add(r['id'])
        # Keep each source addressable, without embedding its body or a bitmap in the opening turn.
        catalog = {key: [v.get('label'), v.get('subject'), v.get('document'), v.get('page')]
                   for key, v in mat.index.items() if not key.startswith('H')}
        directory = dict(边坡=ctx['slope'], 档案版本=ctx.get('version'),
                         文件={k: [s['label'], s['pages']] for k, s in mat.sources.items()},
                         条目=catalog, 计算={r['id']: r['title'] for r in self.historical + self.receipts})
        directory['本轮参考报告'] = summaries
        if any(t.get('archive_hash') and t['archive_hash'] != ctx.get('version') for t in session['turns']):
            directory['档案变化'] = Discussion.CHANGED
        self.messages = [dict(role='system', content=Discussion.ROLE),
                         dict(role='user', content=Discussion.INDEX.format(
                             directory=compact(directory), methods=compact(analysis_math.tools())))]
        # Only completed exchanges go back to the model. Full tool outputs and pixels stay in this turn.
        for turn in session['turns'][:-1]:
            if turn['status'] == 'complete':
                self.messages.extend([dict(role='user', content=turn['question']),
                                      dict(role='assistant', content=turn['answer'])])
        self.messages.append(dict(role='user', content=session['turns'][-1]['question']))

    def _add(self, item):
        row = dict(item, id=f'K{len(self.receipts)+1}')
        self.receipts.append(row)
        self.mat.records[row['id']] = row
        self.refs.add(row['id'])
        return row

    def _call(self, name, args, images):
        if name == 'read_material':
            if 'keys' in args:
                return {k: self.mat.records[k] for k in args['keys']}
            if args['key'] in self.mat.records:
                return self.mat.records[args['key']]
            args = dict(args, key=str(args['key']))
            self.mat.sections = []
        if name == 'calculate':
            refs = args.get('refs') or []
            args = dict(args, refs=[key for s in ([refs] if isinstance(refs, str) else refs)
                                    for key in (references(str(s), _CHAT_REF) or [str(s)])])
        return super()._call(name, args, images)

    def _event(self, name, args):
        if name == 'read_pages':
            key = args['document']
            doc = self.documents[key]
            return dict(tool=name, label=doc['label'], document=key, pages=args['pages'],
                        box=args.get('box'), format=args.get('format', 'image'))
        if name == 'read_material':
            keys = args.get('keys') or [args.get('key')]
            labels = [self.mat.index.get(k, {}).get('label') or
                      (self.mat.records[k].get('title') if isinstance(self.mat.records.get(k), dict) else None)
                      or k for k in keys]
            return dict(tool=name, keys=keys, labels=labels)
        return dict(tool=name, label=args.get('title'), method=args.get('method'))

    def _evidence(self, refs):
        """Keep dependencies of cited computations, including references to previous turns."""
        rows = self.receipts[self.previous:]
        by_id = {r['id']: r for r in self.historical + self.receipts[:self.previous]}
        needed = set()
        queue = list(refs) + [k for row in rows for k in row['refs']]
        while queue:
            key = queue.pop()
            if key not in needed:
                needed.add(key)
                if key in by_id:
                    queue.extend(by_id[key]['refs'])
        return dict(references={k: v for k, v in self.mat.index.items() if k in needed},
                    related=[r for k, r in by_id.items() if k in needed], receipts=rows)

    def run_turn(self, emit):
        tools = functions()
        emit(dict(sources=self.documents, archive_hash=self.mat.data.get('version')))
        while True:
            emit(dict(progress='正在分析', calls=self.api.calls))
            try:
                msg = self.api.answer(self.messages, tools)
            except Incomplete as exc:
                if self.api.calls and self.api.calls[-1].get('finish') == 'length':
                    raise Incomplete('模型回复达到长度上限，未保留截断答案。请拆分提问或新开会话。') from exc
                raise
            calls = msg.get('tool_calls')
            if not calls:
                break
            self.messages.append(msg)
            images = []
            for call in calls:
                fn = call['function']
                event = dict(tool=fn['name'])
                try:
                    args = json.loads(fn['arguments'])
                    if not isinstance(args, dict):
                        raise ValueError(Analysis.CALCULATION_ARGS)
                    event = self._event(fn['name'], args)
                    emit(dict(progress='查证中', current=event, calls=self.api.calls))
                    result = self._call(fn['name'], args, images)
                    payload = compact(result)
                    if fn['name'] == 'calculate':
                        event['receipt'] = result['id']
                except (TypeError, KeyError, ValueError, IndexError, ArithmeticError, OSError) as exc:
                    event['error'] = str(exc)
                    payload = compact(dict(error=str(exc), action=Analysis.TOOL_RETRY))
                self.messages.append(dict(role='tool', tool_call_id=call['id'], content=payload))
                emit(dict(event=event, current=None, **(self._evidence([]) if 'receipt' in event else {})))
            if images:
                self.messages.append(dict(role='user', content=images))
        body = msg['content']
        refs = references(body, _CHAT_REF)
        return dict(status='complete', answer=body, refs=refs, sources=self.documents,
                    archive_hash=self.mat.data.get('version'), calls=self.api.calls, **self._evidence(refs))
