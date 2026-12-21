"""Explicitly invoked paid comparison only. Never collected by the test suite."""
import argparse
import time
from tempfile import TemporaryDirectory
from pathlib import Path
from slopekg.assessment.analysis_api import DirectAPI, compact
from slopekg.assessment.analysis_sources import SourceBook
from slopekg.assessment.analysis_engine import Investigation
from slopekg.config import PATHS
from slopekg.models.prompts import DirectComparison
from direct_dsh_comparison import SLOPES, engineering, digest


def synthetic_pdf(target):
    import fitz
    from test_analysis_scenarios import cases
    with fitz.open() as doc:
        for key, body in cases().items():
            page = doc.new_page()
            space = page.insert_textbox((40,50,548,780),key+'（合成）\n'+body,
                                         fontname='china-s',fontsize=12)
            if space < 0:
                raise ValueError('试题排版溢出')
        doc.save(target)
    return DirectComparison.SYNTHETIC_TITLE


def run(case, *, live=False):
    if case=='synthetic':
        with TemporaryDirectory(dir=PATHS.cache_dir) as work:
            pdf=Path(work)/'合成算例.pdf'
            title=synthetic_pdf(pdf)
            return compare(case,title,pdf,live)
    title, _, pdf = engineering(case)
    return compare(case,title,pdf,live)


def compare(case,title,pdf,live):
    book = SourceBook.from_pdf(pdf, title) if case in ('blind','synthetic') else SourceBook(PATHS, SLOPES[case])
    api = DirectAPI(PATHS.root)
    profile = api.profile
    if (profile.model, profile.base_url.rstrip('/'), profile.max_output_tokens) != (
            'deepseek-flash', 'https://api.deepseek.com', 393216):
        raise ValueError('专业分析模型与实验约定不符')
    start = time.monotonic()
    state = {'title':title}
    def progress(**change):
        state.update(change)
        if 'calls' in change or 'pages' in change:
            print(round(time.monotonic()-start), len(api.calls), 'calls',
                  len(state.get('receipts',[])), 'calculations', [p['page'] for p in state.get('pages',[])][-4:])
    task = Investigation(PATHS, book, api, progress=progress)
    for k, (p, _) in list(task.mat.rules.items()):
        if p.parent.name == '互联网下载':
            del task.mat.rules[k], task.mat.sources[k]
    if len(task.mat.rules) != 13 or [v['id'] for v in task.mat.originals.values()] != [digest(pdf)]:
        raise ValueError('对照组资料不一致')
    if not live:
        task.prepare()
        print(title,len(compact(task.messages)),state['counts'],len(task.receipts))
        return
    try:
        state.update(task.run())
    except Exception:
        print([(c.get('id'),c.get('error')) for c in api.calls])
        print('pages', [p['page'] for p in task.seen])
        print('calcs', [(c['method'], c['result'].get('status')) for c in task.receipts])
        raise
    state.pop('references',None)
    state['seconds'] = round(time.monotonic()-start)
    dest = PATHS.root/'.tmp/professional-check'
    dest.mkdir(parents=True, exist_ok=True)
    (dest/f'system-{case}.json').write_text(compact(state),encoding='utf8')
    md = state['summary'] + ''.join('\n\n## '+f['title']+'\n'+f['body'] for f in state['findings'])
    (dest/f'system-{case}.md').write_text(md,encoding='utf8')
    print(case,len(md),[x['method'] for x in state['findings']],state['issues'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--case',choices=['salt','s08','blind','synthetic'], required=True)
    parser.add_argument('--live',action='store_true')
    run(**vars(parser.parse_args()))
