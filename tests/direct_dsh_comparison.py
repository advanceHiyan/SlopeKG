"""Independent raw-originals reference via the installed DSH headless CLI.

Run without flags for the loopback-only source/page/transport smoke check.
--live explicitly opts in to billable generations on the named case.
"""
from __future__ import annotations

import argparse
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET
import zipfile

import fitz

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from slopekg.DSHscan.gateway import AgentGateway, utc_now
from slopekg.models.model_client import CompatibleVisionClient, ModelProfile

OUT = ROOT / '.tmp' / 'professional-check'
TITLE = 'G541 K366+000～K368+000 报告所涉边坡（按工点分列）'
QUESTION = ('请依据所给工程原件与专家规则，针对【{}】出具逐方法专业分析。按原资料时期区分对象、工况和事实，'
            '优先指出最重要的发现、依据页码、应算结果与原报告矛盾，给出你能做出的专业判断。不要跨体系强行折算整坡总等级。')
SLOPES = {'salt': 'slope-1a490ed7a9f54cf28cdadcfd2240f40e', 's08': 'slope-ad25fffabb0b4ea68ca598e4f49965c7'}


def digest(file):
    with file.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def engineering(case):
    if case == 'blind':
        pdf, = (ROOT/'data/rawPDF/01_工程原件/202611新的PDF样例').rglob(
            'G541-366.000-368.000-其他文件-重庆-2022年08月18日-110950.pdf')
        return TITLE, pdf.name, pdf
    root = ROOT/'output/demo/slope-library'
    db = sqlite3.connect((root/'dossiers.sqlite3').as_uri() + '?mode=ro', uri=True)
    try:
        (title, sha, doc), = db.execute(
            """SELECT DISTINCT s.name, h.source_hash, json_extract(h.payload, '$.name')
                 FROM slopes s JOIN bindings b ON s.id=b.slope_id
                 JOIN records r ON r.binding_id=b.id JOIN snapshots h ON h.id=r.snapshot_id
                 WHERE s.id=? AND b.source_hash=h.source_hash""", (SLOPES[case],)).fetchall()
    finally:
        db.close()
    pdf = root/'sources'/(sha + '.pdf')
    if digest(pdf) != sha:
        raise ValueError('原件哈希已变化')
    return title, Path(doc).name, pdf


def office(file, work, key):
    """Read all body paragraphs, tables and formula runs in document order."""
    def text(node):
        tag = node.tag.split('}')[-1]
        if tag == 't':
            return node.text or ''
        parts = [text(el) for el in node if not el.tag.endswith('Pr')]
        if tag == 'nary':
            symbol = node.find('{*}naryPr/{*}chr')
            return (next(iter(symbol.attrib.values())) if symbol is not None else '∫') + ''.join(parts)
        if tag in ('f', 'sSup', 'sSub') and len(parts) == 2:
            return '(' + parts[0] + ')' + {'f':'/', 'sSup':'^', 'sSub':'_'}[tag] + '(' + parts[1] + ')'
        if tag == 'tr':
            return ' | '.join(s.strip() for s in parts) + '\n'
        return ''.join(parts) + ('\n' if tag in ('p', 'br') else '')
    with zipfile.ZipFile(file) as source:
        for item in sorted(source.namelist()):
            if re.fullmatch(r'word/document\.xml|ppt/slides/slide\d+\.xml', item):
                yield item + '\n' + text(ET.fromstring(source.read(item)))
            if re.fullmatch(r'(word|ppt)/media/[^/]+\.(png|jpeg|jpg)', item, re.I):
                dest = work/(key + '-' + Path(item).name)
                dest.write_bytes(source.read(item))
                yield '内嵌原图 ' + dest.name


def prepare(case, work):
    title, name, eng = engineering(case)
    rules = sorted(p for p in (ROOT/'data/rawPDF/02_规则来源').iterdir()
                   if p.is_file() and p.suffix.lower() in {'.md','.svg','.pptx','.pdf','.docx'} and not p.name.startswith('~'))
    if len(rules) != 13:
        raise ValueError('核对规则原件范围后再对照')
    docs, index, hashes = {}, [], {}
    for key, name, source in [('E', name, eng)] + [(f'R{n:02}', p.name, p) for n, p in enumerate(rules, 1)]:
        if source.is_symlink() or not source.resolve().is_relative_to(ROOT):
            raise ValueError('原件路径异常')
        dest = work/name
        shutil.copyfile(source, dest)
        hashes[name] = digest(dest)
        lines = []
        if dest.suffix == '.pdf':
            docs[key] = docs[name] = dest
            with fitz.open(dest) as pdf:
                for i, page in enumerate(pdf, 1):
                    body = page.get_text().strip()
                    lines.append(f'【物理页 {i}】\n{body}' + ('\n[文字很少，可查看原图]' if len(body)<50 else ''))
                desc = f'{len(pdf)} 页，view_pdf_page({key}, 页码) 可按需看原图'
        elif dest.suffix in ('.docx', '.pptx'):
            lines = list(office(dest, work, key))
            desc = '正文、表格和内嵌图'
        elif dest.suffix == '.svg':
            svg = ET.fromstring(dest.read_bytes())
            lines = [''.join(el.itertext()) for el in svg.iter() if el.tag.split('}')[-1] == 'text']
            with fitz.open(dest) as doc:
                doc[0].get_pixmap(matrix=fitz.Matrix(2, 2)).save(work/(key+'.png'))
            desc = f'导图（{key}.png）'
        else:
            lines = [dest.read_text('utf-8-sig')]
            desc = '原文'
        (work/(key+'.txt')).write_text('\n'.join(lines), encoding='utf-8')
        index.append(f'{key}.txt  {name}  {desc}')
    (work/'目录.txt').write_text('\n'.join(index), encoding='utf-8')
    return QUESTION.format(title), docs, hashes


def render(docs, args):
    src = docs[args['file'].removesuffix('.txt')]
    with fitz.open(src) as doc:
        n = args['page']
        if not 1 <= n <= len(doc):
            raise ValueError('页码')
        page = doc[n - 1]
        x,y,r,b = map(float, args.get('crop','0,0,1,1').split(','))
        if not (0 <= x < r <= 1 and 0 <= y < b <= 1):
            raise ValueError('裁剪')
        w,h = page.rect.width, page.rect.height
        clip = fitz.Rect(x*w,y*h,r*w,b*h)
        scale = min(10, 2000 / max(clip.width,clip.height))
        return page.get_pixmap(clip=clip,matrix=fitz.Matrix(scale,scale),alpha=False).tobytes('png')


def cli(runtime, transport, tmp, question):
    modules = Path(runtime['modules'])
    entry = modules/'@deepseek-ai/dsh/lib/bin.js'
    p = transport.profile
    # Standard CLI task, no SDK, no recognition persona, no external web access or extra model jobs.
    disabled = ('session-title-llm session-log-deepseek plugin-package-inventory-deepseek tool-web '
                'tool-pwsh tool-jobs tool-subagent tool-subagent-fork tool-workflow tool-ralph '
                'agent-instructions skill-filesystem tool-skill').split()
    overlay = [dict(id=i,disabled=True) for i in disabled] + [
        dict(id='agent-default-model',config=dict(provider='deepseek-official',model=p.model)),
        dict(id='llm-deepseek',config=dict(
            baseURL=transport.url, apiKeyEnv='SLOPEKG_LOCAL_TOKEN', maxTokens=p.max_output_tokens,
            thinking='enabled',reasoningEffort='max',retryPolicy=dict(mode='normal',maxRetries=0),
            models=[dict(id=p.model,name=p.model,maxTokens=p.max_output_tokens,
                         inputModalities=p.input_modalities,contextWindow=p.context_window)],
            filesApiTimeoutMs=180000,fileExpiresAfterSeconds=7200,fileRefreshMarginSeconds=300,
            streamIdleTimeoutMs=600000,maxInlineRequestImageBytes=20*1024*1024)),
        dict(id='compaction-basic',config=dict(thresholdRatio=.55,retainRatio=.16,maxTokens=p.max_output_tokens)),
        dict(insert=[dict(id='source-pages',name=Path(__file__).with_name('direct_dsh_pages.mjs').as_uri())])]
    patch = tmp/'overlay.json'
    patch.write_text(json.dumps(overlay),encoding='utf8')
    env = {k: os.environ[k] for k in ['SystemRoot','WINDIR','COMSPEC','PATH','PATHEXT','SystemDrive',
                                      'PROCESSOR_ARCHITECTURE','NUMBER_OF_PROCESSORS','LANG'] if k in os.environ}
    for name,subdir in dict(DSH_HOME='dsh',HOME='home',USERPROFILE='home',APPDATA='app',LOCALAPPDATA='local',
                            TEMP='temp',TMP='temp',XDG_CACHE_HOME='cache',XDG_CONFIG_HOME='config').items():
        (tmp/subdir).mkdir(exist_ok=True)
        env[name] = str(tmp/subdir)
    env.update(DSH_TELEMETRY_DISABLED='1',DSH_MAX_TOKENS_AS_SUCCESS='false',DSH_PERMISSION_MODE='read-only',
               SLOPEKG_RELAY=transport.url,SLOPEKG_LOCAL_TOKEN=transport.secret,SLOPEKG_MODULES=str(modules))
    prompt = question + '\n附件目录见当前工作区的目录.txt。提供工程和规则原文件，另附按物理页或原表整理的文本，公式和图表可按需查看原件。'
    return subprocess.run([runtime['node'],str(entry),'--profile','headless','--patch',str(patch),prompt],
                          cwd=tmp/'sources',env=env,stdin=subprocess.DEVNULL,capture_output=True,
                          encoding='utf-8',errors='replace',timeout=3600)


def mock(handler, payload, number):
    """Exercise actual DSH tool turns and image delivery, with no real provider."""
    tool = [('read', {'file_path':'目录.txt'}), ('view_pdf_page', {'file':'E','page':1})]
    delta = dict(role='assistant',content='本地模拟成功')
    if number <= len(tool):
        name, args = tool[number-1]
        delta = dict(role='assistant',tool_calls=[dict(index=0,id=f'call_{number}',type='function',
                 function=dict(name=name,arguments=json.dumps(args)))])
    elif number == 3:
        if 'E.txt' not in json.dumps(payload['messages']) or 'data:image/' not in json.dumps(payload['messages']):
            raise ValueError('原生工具未能提交目录或原页')
    else:
        raise ValueError('模拟任务存在额外调用')
    response = [dict(choices=[dict(index=0,delta=delta,finish_reason=None)]),
                dict(choices=[dict(index=0,delta={},finish_reason='tool_calls' if number < 3 else 'stop')],
                     usage=dict(prompt_tokens=100,completion_tokens=30,total_tokens=130))]
    body = ''.join('data: '+json.dumps(x)+'\n\n' for x in response)+'data: [DONE]\n\n'
    handler.send_response(200)
    handler.send_header('Content-Type','text/event-stream')
    handler.end_headers()
    handler.wfile.write(body.encode())


def evaluate(case, live):
    runtime = json.loads((ROOT/'.private/agent-runtime/runtime.json').read_text('utf-8-sig'))
    profile = ModelProfile.load(ROOT/'config/models/deepseek-knowledge-max.json')
    if (profile.base_url,profile.model,profile.max_output_tokens) != ('https://api.deepseek.com','deepseek-flash',393216):
        raise ValueError('对照模型、服务或上限变化')
    result = OUT/f'dsh-{case}.md'
    if live and result.exists():
        raise FileExistsError('已完成对照，不重复计费')
    with tempfile.TemporaryDirectory(prefix='slopekg-direct-') as folder:
        tmp = Path(folder)
        (tmp/'sources').mkdir()
        question, docs, hashes = prepare(case,tmp/'sources')
        gateway = AgentGateway(profile, ROOT, tmp/'receipts')
        pages, failures = [], []

        class Relay(BaseHTTPRequestHandler):
            """Loopback credentials & transport only. The CLI supplies its own native tools."""

            def log_message(self, *_):
                pass

            def reply_json(self, status, value):
                self.send_response(status)
                self.send_header('Content-Type','application/json')
                self.end_headers()
                self.wfile.write(json.dumps(value).encode())

            def reject(self, status, message, code=None):
                self.reply_json(status, {'error': {'message':message,'code':code,'type':'invalid_request_error'}})

            def do_POST(self):
                if not secrets.compare_digest(self.headers.get('Authorization',''),'Bearer '+gateway.secret):
                    return self.reject(401,'Unauthorized')
                endpoint = urlsplit(self.path).path.removeprefix('/v1')
                if endpoint == '/files' or endpoint.startswith('/files/'):
                    if live:
                        return gateway.files.handle(self)
                    return self.reject(404,'No mock files endpoint')
                try:
                    body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                    if endpoint == '/page':
                        with gateway._lock:
                            data = render(docs, body)
                            pages.append(body)
                        self.send_response(200)
                        self.send_header('Content-Type','image/png')
                        self.end_headers()
                        self.wfile.write(data)
                        return
                    if endpoint != '/chat/completions' or body.get('model') != profile.model:
                        raise ValueError('模型或服务错误')
                    with gateway._lock:
                        number = len(gateway.receipts)+1
                        rec = dict(number=number,started_at=utc_now(),status='started')
                        gateway.receipts.append(rec)
                    if not live:
                        if body.get('max_tokens') != profile.max_output_tokens or body.get('reasoning_effort') != 'max':
                            raise ValueError('原生 CLI 输出上限或思考档位异常')
                        print('mock',number,body.get('model'),body.get('reasoning_effort'),body.get('max_tokens'),
                              [t['function']['name'] for t in body.get('tools',[])] if number == 1 else '',flush=True)
                        return mock(self,body,number)
                    if any(r.get('truncated') for r in gateway.receipts):
                        raise ValueError('前次响应截断')
                    gateway.forward(self,body,rec)
                    print(case,number,rec['status'],rec.get('finish_reasons'),len(pages),
                          rec.get('error_type',''),rec.get('request_bytes'),flush=True)
                except (ValueError,KeyError,TypeError) as exc:
                    if endpoint != '/page':
                        failures.append(type(exc).__name__)
                        if not live:
                            print(type(exc).__name__,str(exc)[:100],flush=True)
                    self.reject(400,'Invalid request')

            do_DELETE = do_GET = do_POST

        if live:
            gateway._key = CompatibleVisionClient(profile,ROOT)._key()
        gateway.server = ThreadingHTTPServer(('127.0.0.1',0),Relay)
        gateway.url = f'http://127.0.0.1:{gateway.server.server_port}'
        gateway.thread = threading.Thread(target=gateway.server.serve_forever,daemon=True)
        gateway.thread.start()
        try:
            run = cli(runtime,gateway,tmp,question)
        finally:
            gateway.__exit__(None,None,None)
            if live and gateway.receipts:
                # No payloads, model reasoning or sessions on disk after cleanup.
                OUT.mkdir(parents=True,exist_ok=True)
                summary = dict(question=question,profile=profile.name,model=profile.model,max_tokens=profile.max_output_tokens,
                               effort=profile.request_options['reasoning_effort'],usage=gateway.usage(),files=hashes,
                               pages=pages,started=gateway.receipts[0]['started_at'],finished=utc_now())
                summary['status'] = 'incomplete'
                summary['errors'] = [{k:r.get(k) for k in ('number','status','error_type','http_status','truncated','request_bytes')}
                                     for r in gateway.receipts if r['status']!='complete']
                receipt_path = result.with_suffix('.receipt.json')
                receipt_path.write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8')
        if run.returncode or not run.stdout.strip() or failures or not gateway.receipts:
            if not live:
                print(run.stderr[-1500:].replace(gateway.secret,'[redacted]'))
            print([(r['status'],r.get('http_status')) for r in gateway.receipts][-3:])
            raise RuntimeError('CLI 运行失败，未记录为有效对照')
        if not live:
            if len(gateway.receipts) != 3 or '本地模拟成功' not in run.stdout:
                raise RuntimeError('本地检查失败')
            print('本地模拟通过',case,len(hashes),len(pages))
            return
        if any(r['status']!='complete' or r.get('requested_max_output_tokens')!=profile.max_output_tokens
               for r in gateway.receipts) or gateway.receipts[-1]['finish_reasons']!=['stop']:
            raise RuntimeError('响应或输出上限未核实')
        answer = run.stdout.strip()
        result.write_text(answer,encoding='utf8')
        summary.update(status='complete',answer_sha256=digest(result))
        receipt_path.write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8')
        print('saved',result.name,len(answer),summary['usage'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('case', choices=(*SLOPES,'blind'))
    parser.add_argument('--live', action='store_true')
    options = parser.parse_args()
    evaluate(options.case, options.live)
