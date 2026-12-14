"""Compare completed smart-scan runs on the frozen open set. Never calls a model.

With PYTHONPATH=src, run python tests/compare_agent_open.py REFERENCE RUN [RUN ...]
[--output report.json]. Input files are read-only. Results are *candidate pairs*,
not accuracy, rule readiness, engineering judgements or an import decision.
"""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import unicodedata

from slopekg.library import quantities
from slopekg.library.recognition_cells import NativePage
from slopekg.library.source_groups import slope_kind


REFERENCE = '7b3aba171b96736731812382a4c1f01b3893bdb7cae100f80dc166ca54deff38'


def read(path, digest=None):
    data = path.read_bytes()
    if digest and sha256(data).hexdigest() != digest:
        raise ValueError(f'冻结内容有变 {path}')
    return json.loads(data.decode('utf-8-sig'))


def compact(text):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', str(text)).lower()).replace('—', '-')


def number(reference, value, unit):
    expected = quantities.unit_name(reference.get('unit', ''))
    if not unit and expected != '1' and not re.search('[a-zA-Z°º米度]', str(value)):
        raise ValueError('缺少计量单位')
    return quantities.number({'unit': expected, 'code': reference['field_code']}, value, unit)


def same_value(reference, fact):
    target, value = reference.get('value', reference['raw_value']), fact['value']
    if 'normalized_value' in reference:
        try:
            expected = {k: v for k, v in reference['normalized_value'].items() if k != 'canonical_m'}
            return quantities.equal(expected, number(reference, value, fact.get('unit', '')))
        except ValueError:
            return False
    if isinstance(target, bool) or isinstance(value, bool):
        return value is target
    if isinstance(target, list):
        return isinstance(value, list) and all(v in value for v in target)
    return compact(value) == compact(target)


def locations(doc):
    objects = {o['id']: o for o in doc['objects']}
    for f in doc['facts']:
        chain, key = [], f.get('object')
        seen = set()
        while key and key in objects and key not in seen:
            o = objects[key]
            seen.add(key)
            chain.append(o)
            if slope_kind(o.get('type')):
                break
            key = o.get('parent_object')
        site = chain.pop()['name'] if chain and slope_kind(chain[-1].get('type')) else ''
        anchors = [o['name'] for o in chain] + [f.get(a, '') for a in ('item_key', 'scope', 'mode')]
        quotes = f['evidence'] if isinstance(f['evidence'], list) else [f['evidence']]
        yield {**f, 'worksite': site, 'anchor': ' '.join(filter(None, anchors)), 'quotes': quotes}


def eligible(f):
    return f.get('attribute_mapping_status') == 'mapped' and f.get('status') == 'ok' and (
        f.get('validation_status') == 'valid' and not f.get('validation_errors'))


def same_site(site, name):
    def stations(s):
        s = compact(s)
        s = re.sub(r'(\d+)\+(\d+)[~\-至]\+?(\d+)(?![\d+])', r'\1+\2-\1+\3', s)
        return re.findall(r'\d+\+\d+(?:\.\d+)?', s)
    expected = stations(site)
    return (len(expected) == 2 and stations(name) == expected and
            all(side in name for side in ('左侧', '右侧') if side in site))


def same_part(e, f):
    where, anchor = compact(e['object']), compact(f['anchor'])
    if where == '整坡':
        return f.get('scope_kind') != 'local' and (
            not anchor or '整体' in anchor or '整坡' in anchor or '全坡' in anchor)
    if e['check'] == 'table_only':
        trace = anchor + compact(' '.join(q.get('locator', '') for q in f['quotes']))
        table = re.search(r'表(\d+(?:\.\d+)*-\d+)', compact(e.get('table') or where))
        return bool(table and table[1] in trace)
    for key in re.findall(r'w\d+|l\d+|yc|a-a|大里程|小里程|上部|下部|原开挖|自然山坡|开挖边坡', where):
        if not re.search(re.escape(key) + r'(?!\d)', anchor):
            return False
    if e['field_code'].startswith('plane.') and re.search('交线|线[（(]|组合', anchor):
        return False
    if e['field_code'].startswith(('body.', 'plane.')) and not anchor:
        return False
    if '未编号' in where and re.search(r'w\d+', anchor):
        return False
    return True


def same_condition(e, f):
    terms = {'天然': 'natural', '自然': 'natural', '饱和': 'saturated', '饱水': 'saturated',
             '暴雨': 'storm', '降雨': 'rainfall', '地震': 'seismic', '正常': 'normal'}
    def normalize(word):
        word = re.sub('(工况|状态|条件)$', '', compact(word))
        return terms.get(word, word)
    target = normalize(e['scenario'])
    actual = normalize(f.get('condition') or f.get('scenario', ''))
    if target in terms.values() and f.get('scenario') not in ('', None, 'other', target):
        return False
    return target == actual


def quote_pages(e, f):
    pages = {e['page'], *e.get('also_pages', [])}
    return [q for q in f['quotes'] if q['physical_page'] in pages]


def checks(e, f, pages):
    """Keep reasons separate. Missing labels do not prove an incorrect source."""
    reasons = []
    if not eligible(f):
        reasons.append('非可用候选')
    if not same_value(e, f):
        reasons.append('数值、单位、限定或文字不同')
    if e['check'] != 'table_only' and not same_site(e['site'], f['worksite']):
        reasons.append('工点未对齐')
    if not same_part(e, f):
        reasons.append('部位或表号待核')
    if not same_condition(e, f):
        reasons.append('工况未对齐')
    if e['stage'] != f.get('stage') and not (e['stage'] == 'current' and not f.get('stage')):
        reasons.append('阶段未对齐')
    if e['role'] != 'unknown' and e['role'] != f.get('role'):
        reasons.append('角色未对齐')
    if 'normalized_value' in e:
        try:
            quantities.check_excerpt({'data_type': 'number', 'unit': e['unit']}, f['value'],
                                     [q['quote'] for q in quote_pages(e, f)], f.get('unit', ''))
        except ValueError:
            reasons.append('同页引句不含目标数值或量纲')
    if not all(pages[f['document_id'], q['physical_page']].matches(q['quote']) for q in f['quotes']):
        reasons.append('引句未逐字匹配原页文字层')
    return reasons



def apply_current_gate(by_doc, docs, pages):
    """Replay only already coded, valid proposals. Do not reclassify unfilled evidence."""
    from slopekg.DSHscan.pipeline import _check_cell
    from slopekg.library.attribute_contract import compile_dictionary

    contract = compile_dictionary(read(Path(__file__).resolve().parents[1] / 'config/slope-fields.json'))
    specs = {f['code']: f for f in contract['fields']}
    rejected = []
    for key, rows in by_doc.items():
        objects = {o['id']: o for o in docs[key]['objects']}
        for f in rows:
            if not eligible(f):
                continue
            try:
                _check_cell(f, specs.get(f['field_code']), objects, f['quotes'], lambda d, p: pages[d, p])
            except (KeyError, TypeError, ValueError) as exc:
                rejected.append({'doc': key, 'id': f['id'], 'field': f['field_code'], 'reason': str(exc)})
                f['validation_status'] = 'quarantined'
    return {'dictionary': contract['fingerprint'], 'rejected': rejected}


def compare(ref, path, replay=False):
    run = read(path)
    if run['processing_status'] != 'completed' or run.get('errors'):
        raise ValueError(f"未完成运行不可评分 {run['run_id']}")
    folder = Path(run['run_directory']) / 'workspace' / 'inputs'
    docs = {d['id']: d for d in run['documents']}
    if len(docs) != len(run['documents']) or set(docs) != set(ref['meta']['pages']):
        raise ValueError('原件清单不符')
    pages = {}
    for key, selection in ref['meta']['pages'].items():
        if docs[key]['selection']['selected_pages'] != selection:
            raise ValueError(f'选页不符 {key}')
        for p in selection:
            stem = folder / key / f'p{p}'
            if sha256(stem.with_suffix('.png').read_bytes()).hexdigest() != ref['meta']['sha256']['png'][key][str(p)]:
                raise ValueError(f'原页图不符 {stem}')
            pages[key, p] = NativePage(stem.with_suffix('.txt').read_text(encoding='utf-8-sig'))
    by_doc = {key: list(locations(d)) for key, d in docs.items()}
    original = sum(eligible(f) for rows in by_doc.values() for f in rows)
    gate = apply_current_gate(by_doc, docs, pages) if replay else {}
    output, chosen = {}, set()
    for e in ref['expected']:
        options = [f for f in by_doc[e['doc']] if quote_pages(e, f) and f['field_code'] == e['field_code']]
        candidates = [(checks(e, f, pages), f) for f in options]
        candidates.sort(key=lambda x: (not same_value(e, x[1]), not eligible(x[1]), len(x[0])))
        good = [f for reasons, f in candidates if not reasons and (e['doc'], f['id']) not in chosen]
        if good:
            chosen.add((e['doc'], good[0]['id']))
        output[e['id']] = {
            'doc': e['doc'], 'page': e['page'], 'field': e['field_code'], 'check': e['check'],
            'field_value': [f['id'] for _, f in candidates if eligible(f) and same_value(e, f)],
            'pair': good[0]['id'] if good else None,
            'nearest': [{'id': f['id'], 'issues': reasons or ['同一事实已被配对']}
                        for reasons, f in candidates[:2]] if not good else [],
        }
    def entry(e):
        near = [f for f in by_doc[e['doc']] if quote_pages(e, f)]
        return {
            'id': e['id'], 'doc': e['doc'], 'page': e['page'], 'reason': e['reason'],
            'same_page_field': [f['id'] for f in near if f['field_code'] == e['field_code']],
            'quote_overlap': [f['id'] for f in near if any(
                (compact(e['raw_value']) in compact(q['quote']) if not e.get('unit') else
                 compact(e['quote']) in compact(q['quote'])) for q in quote_pages(e, f))],
        }
    forbidden, uncertain = ([entry(e) for e in ref[k]] for k in ('forbidden', 'uncertain'))
    designs = {e['id']: [{'id': f['id'], 'code': f['field_code']} for f in by_doc[e['doc']]
                         if quote_pages(e, f) and (f['field_code'] == 'design_note' or
                              any(compact(e['raw_value']) in compact(q['quote']) for q in quote_pages(e, f)))]
               for e in ref['expected'] if e['stage'] == 'design'}
    external = {k: {'mapped': [f['id'] for f in by_doc[k] if f.get('attribute_mapping_status') == 'mapped'],
                    'worksites': [o['id'] for o in docs[k]['objects'] if slope_kind(o.get('type'))]}
                for k in ('guide', 'paper')}
    summary = {'gate': 'offline_current' if replay else 'as_delivered', 'original': original,
               'eligible': sum(eligible(f) for rows in by_doc.values() for f in rows)}
    for name, predicate in [('same_page_field_value', lambda e: e['field_value']), ('scoped_pair', lambda e: e['pair'])]:
        counts = Counter(o['check'] for o in output.values() if predicate(o))
        summary[name] = {'total': sum(counts.values()), **counts}
    summary['forbidden_same_page_field_for_inspection'] = [r['id'] for r in forbidden if r['same_page_field']]
    return {'run': run['run_id'], 'run_sha256': sha256(path.read_bytes()).hexdigest(),
            'documents': {k: d['source_sha256'] for k, d in docs.items()}, 'summary': summary, 'external': external,
            'gate_replay': gate, 'expected': output, 'forbidden': forbidden, 'uncertain': uncertain, 'designs_to_review': designs}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('reference', type=Path)
    parser.add_argument('runs', type=Path, nargs='+')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--replay', action='store_true', help='Also replay the first completed run through current typed cell checks')
    args = parser.parse_args()
    ref = read(args.reference, REFERENCE)
    results = [compare(ref, path) for path in args.runs]
    if args.replay:
        results.append(compare(ref, args.runs[0], replay=True))
    if any(r['documents'] != results[0]['documents'] for r in results):
        raise ValueError('前后原件哈希不一致')
    report = {'reference_sha256': REFERENCE, 'note': '同页同字段同值为线索。严格配对还核工点、主要部位锚点、'
              '工况、角色、阶段、原页文字和去重。table_only 仅核表，不确认桩段。保留旧参照字段编码，'
              '设计改存、文字同义和拆分另查。禁填同页同字段只作排查，非误填统计。10个存疑项均不计分。',
              'runs': results}
    if args.output:
        with args.output.open('x', encoding='utf-8') as handle:
            json.dump(report, handle, ensure_ascii=False, indent=2)
    for result in results:
        print(result['run'], json.dumps(result['summary'], ensure_ascii=False), result['external'])


if __name__ == '__main__':
    main()
