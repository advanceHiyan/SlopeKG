"""Give the expert the entire case and tools. No question generator, retrieval ranking or grading by vote."""
import hashlib
import json
import re
from io import BytesIO

import fitz
from PIL import Image

from ..models.prompts import Analysis
from .analysis_api import compact, inline, Incomplete, ModelError
from .analysis_references import Materials


def _tool(name, properties, required):
    return dict(type='function', function=dict(name=name, description=Analysis.TOOL_DESCRIPTIONS[name],
        parameters=dict(type='object', properties=properties, required=required)))


def _functions():
    string = {'type':'string'}
    integer = {'type':'integer', 'minimum':1}
    return [
        _tool('read_pages', {
              'document':string, 'pages':{'type':'array','items':integer}, 'format':{'type':'string','enum':['image','text']},
              'box':{'type':'array','items':{'type':'number'}}}, ['document','pages']),
        _tool('read_material', {'key':string, 'offset':{'type':'integer','minimum':0}}, ['key']),
        _tool('calculate', {'method':string, 'title':string,
              'inputs':{'type':'object'}, 'refs':{'type':'array','items':string}}, ['method','inputs','title','refs'])
    ]


class Cancelled(Exception):
    pass


def parse_report(body, catalog):
    """Accept explanatory free text too. Unknown sections are preserved for review."""
    # Keep section labels on Word sources clickable, including citations such as [N2 §5.1].
    body = re.sub(r'\[(N\d+)(?=\s+(?:§|表|第))([^\]\n]*)\]',r'[\1:1]\2',body)
    rules = {r['method']:r['title'] for r in catalog}
    headings = list(re.finditer(r'(?m)^##(?!#)\s*([^\n]+)', body))
    summary = body[:headings[0].start()].strip() if headings else body.strip()
    findings = []
    for i,m in enumerate(headings):
        end = headings[i+1].start() if i+1 < len(headings) else len(body)
        title = m[1].strip(' #*')
        codes = re.match(r'[\[【]([^\]】]+)[\]】]\s*(.*)', title)
        if codes:
            keys = [k for k in re.split(r'[,，/、+\s]+',codes[1]) if k in rules]
            if keys:
                title = codes[2].strip(' ：:·—-*') or '、'.join(rules[k] for k in keys)
        else:
            keys = [k for k in rules if re.search(r'(?<![a-z0-9_])'+re.escape(k)+r'(?![a-z0-9_])',title)]
        method = (keys[0] if len(keys)==1 else 'other') if keys else next(
            (k for k,v in rules.items() if v in title), 'other')
        text = body[m.end():end].strip()
        if i==0 and not summary and method=='other' and re.search('摘要|概览|主要发现|核心判断|重要结论|结论先行|核心结论',title):
            summary=text
            continue
        findings.append(dict(method=method, title=title, body=text, refs=references(text)))
    return summary,findings


def require_body(summary, findings):
    """Reject empty delivery, not a style of reasoning. A short free-text judgment counts."""
    for text in [summary, *(f.get('body') for f in findings)]:
        for line in (text or '').splitlines():
            # A heading, citation or acknowledgment alone is not an analysis.
            line = re.sub(r'\[(?:[DN]\d+(?::\d+(?:[-～]\d+)?)?|[FAUC]\d+)\]', '', line)
            plain = re.sub(r'[\W_]+', '', line).lower()
            if not plain or re.fullmatch(
                r'(?:好的?|了解|明白|已?收到(?:资料|材料|请求|任务)?|已阅|ok|'
                r'(?:专业分析|分析)(?:报告|结果|完成|已完成)?|摘要|结论先行|核心结论|结论|'
                r'(?:共|本次)?(?:0|零)(?:个|条|项)?(?:有效)?(?:发现|结论|分项)|'
                r'(?:有效)?(?:发现|结论|分项)(?:数量|数)?为?0(?:个|条|项)?|'
                r'(?:暂?无|没有|未提供)(?:有效)?(?:发现|结论|正文|摘要)?|待补充|null|none|findings|summary)+', plain):
                continue
            return
    raise ModelError('模型未交付有效的专业分析正文，未给出摘要或分项判断。请重新分析。')


def references(text):
    return list(dict.fromkeys(re.findall(r'\[((?:[DN]\d+:\d+|[FAUC]\d+))\]', text)))


def _page_overview(mat):
    """For bitmap-only reports, supply a legible contact index. Originals remain available."""
    for key, doc in mat.originals.items():
        if not doc['pages'] or sum(len(mat.pages[f'{key}:{n}'].strip()) for n in range(1,doc['pages']+1)) >= 100*doc['pages']:
            continue
        # Read each original once. Page numbers are printed outside the source image.
        from PIL import ImageDraw
        with mat.book._open(doc['id'],1) as raw:
            for start in range(0,len(raw),9):
                grid=Image.new('RGB',(1560,1350),'white')
                for pos in range(start,min(start+9,len(raw))):
                    p=raw[pos]
                    scale=min(510/p.rect.width,416/p.rect.height)
                    pix=p.get_pixmap(matrix=fitz.Matrix(scale,scale), alpha=False)
                    x,y=(pos%3)*520,((pos-start)//3)*450
                    grid.paste(Image.frombytes('RGB',(pix.width,pix.height),pix.samples),(x,y+20))
                    ImageDraw.Draw(grid).text((x,y),f'{key}:{pos+1}',fill='black')
                stream=BytesIO()
                grid.save(stream,format='JPEG',quality=86)
                yield Analysis.SCAN_INDEX.format(key=key, page=start+1), stream.getvalue()


def _locator(ref):
    # Preserve the accompanying table or figure name separately from the clickable page.
    text = str(ref).strip('[] ')
    match = re.match(r'([DN]\d+:\d+|[FAUC]\d+)(?:\s+|[，、(（]|$)',text)
    return match[1] if match else text


def _ref_ok(key, mat, ids):
    if key in mat.records or key in ids or key in mat.sources:
        return True
    doc,_,num=key.partition(':')
    return doc in mat.sources and num.isdigit() and 1<=int(num)<=mat.sources[doc]['pages']


class Investigation:
    def __init__(self, paths, book, api, method='', progress=None):
        self.mat=Materials(paths,book)
        self.api=api
        self.method=method
        self.progress=progress or (lambda **change: None)
        self.receipts=[]
        self.issues=list(self.mat.data['issues'])
        self.seen=[]
        self.messages=[]
        self.refs=set()

    def _add(self, item):
        item=dict(item, id=f'C{len(self.receipts)+1}')
        item['refs']=[self.mat.record_ids.get(k,k) for k in item['refs']]
        self.receipts.append(item)
        self.refs.add(item['id'])
        return item

    def prepare(self):
        from .analysis_math import archive_calcs, tools, summarize_series
        mat=self.mat
        data=mat.data
        if self.method and self.method not in {r['method'] for r in mat.catalog}:
            raise ValueError('规则库中没有这个分析方法')
        self.progress(progress='正在整理档案、工程原页与规则原文')
        for item in mat.book.comparisons()+archive_calcs(data['rows']):
            self._add(item)
        for series in data['monitoring']:
            try:
                result = summarize_series(mat.book.monitoring(series['id']))
                self._add(dict(method='monitor', title=series.get('name') or series['id'],
                    refs=[], inputs=dict(series_id=series['id'], batch=series['batch_id'],
                                         unit=series.get('unit')), result=result))
            except (ValueError, KeyError, OSError) as exc:
                self.issues.append(f"监测序列 {series['id']} 未能复算，{exc}")
        handout=mat.handout()
        sources={k:dict(s,url=('/api/slope-library/source?source=' if k.startswith('D') else
                                   '/api/professional/original?sha=')+s['id']) for k,s in mat.sources.items()}
        self.progress(progress='已整理原件和档案，完成可直接复算的项目',receipts=self.receipts, sources=sources,
                      references=mat.index, issues=self.issues, archive_hash=data.get('version'),
                      rules_hash=hashlib.sha256(compact(mat.catalog).encode()).hexdigest(),
                      counts={k:len(data[k]) for k in ('rows','documents','subjects','gaps','recognition','monitoring')})
        task = Analysis.QUESTION.format(name=data['slope']['name'])
        if self.method:
            rule = next(r for r in mat.catalog if r['method'] == self.method)
            task += Analysis.SINGLE_METHOD.format(method=self.method, title=rule['title'])
        prompt = Analysis.USER.format(task=task, handout=handout, tools=compact(tools()),
                                      receipts=compact(self.receipts), style=Analysis.STYLE)
        content = [dict(type='text', text=prompt)]
        for label, image in _page_overview(mat):
            content.extend([dict(type='text',text=label),inline(self.api.profile,image)])
        self.messages=[dict(role='system',content=Analysis.ROLE),dict(role='user',content=content)]

    def _call(self, name, args, images):
        from .analysis_math import compute, tools
        if name=='read_pages':
            code=args['document']
            result=[]
            for n in args['pages']:
                obj=self.mat.read(code,n,args.get('format','image')=='image',args.get('box'))
                ref=f'{code}:{n}'
                if isinstance(obj,bytes):
                    images.extend([dict(type='text',text=ref+' '+self.mat.sources[code]['label']+
                                 (Analysis.CROP.format(box=args['box']) if args.get('box') else '')),inline(self.api.profile,obj)])
                    result.append(ref+Analysis.IMAGE_FOLLOWS)
                    self.seen.append(dict(page=ref, box=args.get('box'), sha256=hashlib.sha256(obj).hexdigest()))
                else:
                    result.append(ref+'\n'+(obj or Analysis.NO_TEXT))
            return result
        if name=='read_material':
            key=str(args['key'])
            if key in self.mat.records:
                return self.mat.records[key]
            if key.isdecimal() and 1 <= int(key) <= len(self.mat.sections):
                return self.mat.sections[int(key)-1]
            rows=self.mat.book.monitoring(key)
            start=max(0,int(args.get('offset',0)))
            return dict(total=len(rows), offset=start, rows=rows[start:start+200])
        if name=='calculate':
            key=args['method']
            if key not in tools():
                raise ValueError(Analysis.UNKNOWN_METHOD)
            locators=args.get('refs') or []
            refs=[_locator(v) for v in locators]
            unknown=[r for r in refs if not _ref_ok(r,self.mat,self.refs)]
            result=compute(key,args['inputs'])
            if unknown or not refs:
                result={**result,'source_issue':Analysis.UNLOCATED}
                self.issues.append(f"{args.get('title',key)} 的计算参数需核对出处。")
            row=self._add(dict(method=key, title=args.get('title') or key, inputs=args['inputs'],
                               refs=refs,result=result))
            if refs != locators:
                row['locators']=locators
            self.progress(receipts=self.receipts)
            return dict(id=row['id'],result=result)
        raise ValueError(Analysis.UNKNOWN_TOOL)

    def run(self):
        self.prepare()
        try:
            body = self._investigate()
        except Incomplete:
            # Discard the interrupted answer. Re-issue smaller tasks, retaining good tool results.
            if self.method:
                raise
            return self._by_route()
        return self._finish(body)

    def _by_route(self):
        groups = {}
        for rule in self.mat.catalog:
            groups.setdefault(rule['route'].split(' · ')[0],[]).append(rule['method'])
        root = self.messages[:2]
        reports = []
        for route, names in groups.items():
            self.progress(progress=f'回复未完整结束，按路线重新分析 · {route}')
            request = Analysis.BY_ROUTE.format(route=route, names='、'.join(names), receipts=compact(self.receipts))
            self.messages = root + [dict(role='user', content=request)]
            try:
                part = self._investigate()
                require_body(*parse_report(part, self.mat.catalog))
            except ModelError as exc:
                self.issues.append(f'{route} 未完成，{exc}')
                continue
            reports.append(part)
            interim=self._finish('\n\n'.join(reports))
            interim['progress']=f'{route} 已完成，正在复核后续路线'
            self.progress(**interim)
        if not reports:
            raise Incomplete('分路线重试仍未得到完整回答，请按方法重试。')
        return self._finish('\n\n'.join(reports))

    def _investigate(self):
        previous=None
        repeats=0
        while True:
            self.progress(progress=f'正在查证与分析 · 第 {len(self.api.calls)+1} 次模型调用 · 已取得 {len(self.seen)} 张原图或局部')
            msg=self.api.answer(self.messages,_functions() if repeats < 2 else ())
            self.progress(calls=self.api.calls)
            calls=msg.get('tool_calls') or []
            if not calls:
                break
            self.messages.append(msg)
            images=[]
            batch=[]
            for call in calls:
                fn=call['function']
                self.progress(progress={'calculate':'正在用 Python 复算','read_pages':'正在回查原件与图表',
                                       'read_material':'正在核对资料记录'}.get(fn['name'],'正在检查请求'))
                batch.append((fn['name'],fn['arguments']))
                try:
                    output=self._call(fn['name'], json.loads(fn['arguments']),images)
                    payload=compact(output)
                except (KeyError,IndexError,TypeError,ValueError,ArithmeticError,OSError) as exc:
                    payload=compact(dict(error=str(exc),action=Analysis.TOOL_RETRY))
                self.messages.append(dict(role='tool',tool_call_id=call['id'],content=payload))
            if images:
                self.messages.append(dict(role='user',content=images))
            self.progress(pages=self.seen)
            repeats = repeats+1 if previous==batch else 0
            if repeats:
                self.messages.append(dict(role='user',content=Analysis.REPEATED))
            previous=batch
        return msg['content']

    def _finish(self,body):
        summary, findings=parse_report(body,self.mat.catalog)
        require_body(summary, findings)
        linked = summary+'\n'+'\n'.join(f['body'] for f in findings)
        issues=list(self.issues)
        missing=[k for k in references(linked) if not _ref_ok(k,self.mat,self.refs)]
        if missing:
            issues.append('以下引用未能定位，请核对原文：'+'、'.join(missing))
        failed = [c['id'] for c in self.receipts if c['result'].get('status')=='invalid_input']
        if failed:
            issues.append('计算参数未通过校验，请核对试算记录 '+'、'.join(failed)+' 及后续是否修正。')
        return dict(summary=summary,findings=findings,receipts=self.receipts,calls=self.api.calls,
                    pages=self.seen,issues=issues,progress='专业分析已完成')
