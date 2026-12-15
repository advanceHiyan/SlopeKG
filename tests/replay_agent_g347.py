"""Offline source-and-cell replay. Takes paths to two completed runs; no writes or calls."""
import argparse
from collections import Counter
from decimal import Decimal
import hashlib
import json
from pathlib import Path

import fitz

from slopekg.DSHscan.form_audit import check_worksite, evidence
from slopekg.library import attribute_contract as fields
from slopekg.library.recognition_cells import NativePage, cell
from slopekg.library.source_groups import slope_kind


# Read from the printed tables. Order within a table matters. "现在" is in the
# scanned original on the continuation of table 5-1-1, not a natural condition.
YANCHI = '2cbbbfccc16d34f19406a8bba610b4200ac909837bba6ba70b78e47adee19196'
SHENNONGJIA = '640d9987cf42ec29b6f7c43f4619f9c20af993aced4a332e017d65cf0f02f650'
TABLES = {
    YANCHI: [
        (16, '1124+560', '模式一', '天然', '2.62', '稳定'),
        (16, '1124+560', '模式一', '暴雨', '2.4', '稳定'),
        (16, '1124+560', '模式二', '天然', '1.28', '基本稳定'),
        (16, '1124+560', '模式二', '暴雨', '1.23', '基本稳定'),
    ],
    SHENNONGJIA: [
        (15, '1361+560', '坠落式', '现状工况', '1.38', '基本稳定'),
        (15, '1361+560', '坠落式', '暴雨工况', '1.27', '欠稳定'),
        (16, '1361+560', '滑移式', '现在工况', '1.23', '基本稳定'),
        (16, '1361+560', '滑移式', '暴雨工况', '1.09', '欠稳定'),
        (18, '1362+280', '坠落式', '现状工况', '1.36', '基本稳定'),
        (18, '1362+280', '坠落式', '暴雨工况', '1.21', '欠稳定'),
        (18, '1362+280', '滑移式', '现状工况', '1.19', '基本稳定'),
        (18, '1362+280', '滑移式', '暴雨工况', '1.12', '欠稳定'),
        (25, '1367+630', '坠落式', '现状工况', '1.41', '基本稳定'),
        (25, '1367+630', '坠落式', '暴雨工况', '1.30', '欠稳定'),
        (25, '1367+630', '滑移式', '现状工况', '1.17', '基本稳定'),
        (25, '1367+630', '滑移式', '暴雨工况', '1.05', '欠稳定'),
        (25, '1367+630', '倾倒式', '现状工况', '1.31', '基本稳定'),
        (25, '1367+630', '倾倒式', '暴雨工况', '1.24', '欠稳定'),
    ],
}


def replay(root, run_file, specs):
    if not __debug__:
        raise ValueError("Run replay without -O so its verification assertions are active")
    source = json.loads(run_file.read_text(encoding='utf-8-sig'))
    from slopekg.DSHscan.settings import VERSION
    assert source.get('version') == VERSION, '本项验收须使用本版智能识别从原件交付的结果'
    assert source['processing_status'] == 'completed' and not source['errors']
    doc, = source['documents']
    path = (root / doc['path']).resolve()
    assert path.is_relative_to((root / 'data/rawPDF').resolve())
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    assert digest in TABLES and digest == doc['source_sha256']
    expected = {(doc['id'], page) for page in doc['selection']['selected_pages']}
    objects = {o['id']: o for o in doc['objects']}
    for obj in objects.values():
        check_worksite(obj, expected)
    worksites = {k for k, o in objects.items() if slope_kind(o['type'])}
    assert len(worksites) == (1 if digest == YANCHI else 8)

    def owner(key):
        seen = set()
        while key and key not in worksites:
            assert key not in seen
            seen.add(key)
            key = objects[key]['parent_object']
        return key

    rejected, passed, status = Counter(), Counter(), Counter()
    values = {}
    for f in doc['facts']:
        code = f['field_code']
        if code not in specs:
            continue
        site = owner(f['object'])
        assert site
        quotes = [e['quote'] for e in evidence(f)]
        try:
            proposal = cell(f, specs[code], slope_id=site, kind=objects[f['object']]['type'], quotes=quotes)
        except ValueError as exc:
            rejected[code + ' · ' + str(exc).split('。')[0]] += 1
            continue
        passed[code] += 1
        status['identity' if specs[code]['identity'] else f['status']] += 1
        if code not in ('stability.factor', 'stability.conclusion') or not f.get('condition'):
            continue
        scope = proposal['fact_scope']
        scenario = scope['scenario']
        if scenario['raw'] in ('现状工况', '现在工况'):
            assert not scenario['code']
        key = (site, scope['mode'], scenario['raw'])
        pair = values.setdefault(key, {})
        assert code not in pair
        pair[code] = (f, proposal)

    assert len(values) == len(TABLES[digest]) == passed['stability.factor']
    assert not any(k.startswith(('collapses.', 'river_relation.')) for k in passed)
    with fitz.open(path) as pdf:
        for page, station, mode, condition, value, decision in TABLES[digest]:
            site, = [k for k in worksites if station in objects[k]['name']]
            pair = values[site, mode, condition]
            factor, norm = pair['stability.factor']
            verdict, label = pair['stability.conclusion']
            assert factor['object'] == verdict['object']
            assert norm['fact_scope']['symbol'] == ('K' if digest == YANCHI else 'F')
            assert Decimal(norm['normalized_value']['value']) == Decimal(value)
            assert label['normalized_value'] == decision
            printed = NativePage(pdf[page-1].get_text('text'))
            assert all(printed.matches(t) for t in (mode, condition, value, decision)), (page, mode, condition)
            for fact in (factor, verdict):
                assert any(e['physical_page'] == page for e in evidence(fact))
                for ref in evidence(fact):
                    assert NativePage(pdf[ref['physical_page']-1].get_text('text')).matches(ref['quote']), fact['id']
    return {'run': source['run_id'], 'sha256': digest, 'worksites': len(worksites), 'facts': len(doc['facts']),
            'passed_cell_validation': sum(passed.values()), 'passed_by_status': dict(status),
            'blocked_cells': sum(rejected.values()),
            'blocked_by_reason': dict(rejected), 'matched_factor_decisions': len(values)}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('run_files', type=Path, nargs=2)
    args = parser.parse_args()
    dictionary = Path(__file__).resolve().parents[1] / 'config/slope-fields.json'
    specs = {f['code']: f for f in fields.compile_dictionary(json.loads(dictionary.read_text('utf-8-sig')))['fields']}
    results = [replay(args.root, p, specs) for p in args.run_files]
    assert {r['sha256'] for r in results} == set(TABLES)
    print(json.dumps(results, ensure_ascii=False, indent=2))
