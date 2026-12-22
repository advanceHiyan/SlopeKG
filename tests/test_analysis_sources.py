"""Read-only assessment using disposable archives and PDFs."""
from contextlib import closing
from copy import deepcopy
import json
import sqlite3
import unittest
from unittest.mock import patch

import fitz

from slopekg.assessment.analysis_references import Materials
from slopekg.assessment.analysis_sources import SourceBook
from slopekg.assessment.analysis_stability import compare
from slopekg.models.prompts import Analysis
from slopekg.library import slope_attributes as attrs, slope_library as lib
from tests import test_slope_form as forms, test_dossier_storage as storage
from tests.support import bind_fixture
from tests.test_slope_form import SITE, NEXT, fact


class SourceTests(unittest.TestCase):
    setUp = forms.FormTests.setUp
    make = forms.FormTests.make
    save = forms.FormTests.save
    show = forms.FormTests.show
    body = forms.FormTests.body
    commit = forms.FormTests.commit
    start = forms.FormTests.start

    def test_blind_pdf_has_no_access_to_archive(self):
        pdf = self.make()
        book = SourceBook.from_pdf(pdf['path'], '盲测')
        sha = pdf['source_sha256']
        self.assertEqual(book.context()['rows'], [])
        self.assertIn('about 28 m', book.text(sha, 1))
        full = fitz.Pixmap(book.page(sha, 1))
        clip = fitz.Pixmap(book.page(sha, 1, [0, 0, 1, .25]))
        self.assertLess(clip.height, full.height)
        for page in (0, True, 3):
            with self.assertRaises(ValueError):
                book.page(sha, page)
        with self.assertRaises(ValueError):
            book.page(sha, 1, [-1, 0, 1, 1])
        self.assertFalse(lib.database_path(self.paths).exists())

    def test_adoption_keeps_other_material_and_respects_ownership(self):
        sid = self.start()
        extra = self.make('extra', {SITE: [fact('slope_length_m', 120, 'm'),
                                            fact('@gap', 'context', role='citation', gap_reason='missing')]})
        foreign = self.make('foreign', {NEXT: [fact('slope_height_m', 99, 'm')]})
        preview = self.show(extra, foreign)
        index = next(i for i, group in enumerate(preview['groups']) if 'K10+000' in group['name'])
        self.commit(forms.assign(self, preview, sid, index))
        book = SourceBook(self.paths, sid)
        data = book.context()
        json.dumps(data)
        self.assertEqual(data['rows'], attrs.view(self.paths, sid)['adopted_records'])
        self.assertEqual(len(data['documents']), 2)
        self.assertEqual(len(data['recognition']), 3)
        self.assertEqual(data['gaps'][0]['raw']['value'], 'context')
        self.assertEqual({r['adopted_record_id'] for r in data['recognition'] if r['adopted_record_id']},
                         {r['record_id'] for r in data['rows']})
        with self.assertRaises(KeyError):
            book.text(foreign['source_sha256'], 1)
        sha = extra['source_sha256']
        self.assertIn('120 m', book.text(sha, 1))
        lib.source_file(self.paths, sha).write_bytes(b'changed')
        with self.assertRaises(ValueError):
            book.text(sha, 1)
        self.assertTrue(SourceBook(self.paths, sid).context()['issues'])

    def test_archived_document_transcription_matches_exact_snapshot(self):
        pdf = self.make()
        pdf['pages'] = [dict(page=1, blocks=[dict(text='cross-page remark')])]
        sid = self.commit(self.show(pdf))['slopes'][0]['id']
        folder = self.paths.output_dir / 'document-recognition'
        (folder / 'history').mkdir(parents=True)
        run = dict(recognizer='document', run_id=self.scope['run_id'],
                   documents=[pdf], processing_status='completed')
        (folder / 'history' / 'earlier.json').write_text(json.dumps(run), encoding='utf8')
        pdf['facts'][0]['value'] = 42
        pdf['pages'][0]['blocks'][0]['text'] = 'wrong snapshot'
        (folder / 'run.json').write_text(json.dumps(run), encoding='utf8')
        report, = SourceBook(self.paths, sid).context()['reports']
        self.assertIn('cross-page remark', report['text'])
        self.assertNotIn('wrong snapshot', report['text'])

    def test_monitoring_and_inspections_only_after_association(self):
        sid = self.start()
        folder = self.paths.monitoring_dir
        folder.mkdir(parents=True, exist_ok=True)
        db = folder / 'readings.db'
        with closing(sqlite3.connect(db)) as conn:
            conn.execute('CREATE TABLE observations(series_id,stamp,source_row,payload)')
            conn.executemany('INSERT INTO observations VALUES(?,?,?,?)',
                             [('s', 2, 2, '{"value": 9}'), ('s', 1, 1, '{"value": 7}')])
            conn.commit()
        def assign(owner):
            catalog = dict(site=dict(slope_id=owner), database=db.name, database_sha256=lib.file_hash(db),
                           series=[dict(id='s'), dict(id='foreign', slope_id='other')], batch_id='test')
            (folder / 'catalog.json').write_text(json.dumps(catalog), encoding='utf8')
        history = self.paths.inspection_history_dir
        history.mkdir(parents=True, exist_ok=True)
        path = history / 'rows.json'
        rows = [dict(slope_id=owner, asset_type=kind) for owner in (sid, None, 'elsewhere')
                for kind in ('边坡', '桥梁')]
        path.write_text(json.dumps(dict(rows=rows)), encoding='utf8')
        (history / 'catalog.json').write_text(json.dumps(dict(events_file=path.name,
            events_sha256=lib.file_hash(path))), encoding='utf8')
        assign(None)
        book = SourceBook(self.paths, sid)
        self.assertEqual(book.context()['inspections'], rows[:1])
        self.assertEqual(book.context()['monitoring'], [])
        with self.assertRaises(KeyError):
            book.monitoring('s')
        assign(sid)
        book = SourceBook(self.paths, sid)
        self.assertEqual(book.monitoring('s'), [{'value': 7}, {'value': 9}])
        with self.assertRaises(KeyError):
            book.monitoring('foreign')
        assign('elsewhere')
        with self.assertRaises(ValueError):
            book.monitoring('s')

    def test_stability_scope_uses_only_the_declared_object(self):
        from slopekg.assessment.analysis_stability import _description
        scope = dict(subject=dict(part_raw=''), scope_kind='whole', parameter_kind='危岩稳定性系数')
        row = dict(subject_id=None, field_code='stability.factor', field_label='挡墙', fact_scope=scope)
        self.assertEqual(_description(row, {}), '整坡')
        scope['scope_kind'] = 'unknown'
        self.assertEqual(_description(row, {}), '对象未注明')
        scope['scope_kind'] = 'local'
        self.assertEqual(_description(row, {}), '局部对象（单体未注明）')
        scope['subject']['part_raw'] = '东侧'
        self.assertEqual(_description(row, {}), '东侧')
        self.assertEqual(_description(dict(row, subject_id='w'), {'w':'危岩 W2'}), '危岩 W2 · 东侧')

    def test_adopted_measurement_types_and_qualifiers_reach_first_handout(self):
        from slopekg.assessment.analysis_math import archive_calcs
        q = 'On March 11 final reading 20 mm and change 2 mm'
        opt = dict(child='point1', kind='monitoring_point', item_key='p1',
                   time='2025年3月1日至2025年3月11日', quote=q, role='observed')
        increment = fact('monitoring.measurement', 2, 'mm', type='增量', **opt)
        pdf = self.make('monitoring', {SITE: [increment]})
        preview = self.show(pdf)
        sid = self.commit(preview)['slopes'][0]['id']
        book = SourceBook(self.paths, sid)
        scalar, = book.context()['rows']
        self.assertEqual(scalar['fact_scope']['measurement']['type'], '增量')
        self.assertEqual(archive_calcs([scalar])[0]['result']['value'], .2)

    def test_combined_adopted_remarks_and_all_citations_in_handout(self):
        q1, q2, q3 = 'first measurement 42 m', 'second line of the same survey', 'other document 42 m'
        doc = self.make('first', {SITE:[fact('slope_height_m', 42, 'm',
            uncertainty='the first observation is approximate', printed=q1+'\n'+q2,
            evidence=[dict(physical_page=1, quote=q1),dict(physical_page=1,quote=q2)])]})
        sid = self.commit(self.show(doc))['slopes'][0]['id']
        extra = self.make('second', {SITE:[fact('slope_height_m',42,'m',quote=q3,
                                              uncertainty='measurement from a different period')]})
        self.commit(forms.assign(self, self.show(extra), sid))
        book = SourceBook(self.paths, sid)
        data = book.context()
        self.assertEqual(len(data['rows']),1)
        self.assertEqual(len(data['recognition']),2)
        self.assertEqual({r['adopted_record_id'] for r in data['recognition']},{data['rows'][0]['record_id']})
        material = Materials(self.paths,book)
        handout = material.handout()
        section, = [s for s in material.sections if s.startswith('A1 ')]
        self.assertIn(section,handout)
        payload = json.loads(section[section.index('{'):])
        for key in ('references','supporting_sources','recognition'):
            self.assertEqual(payload[key], material.index['A1'][key])
        self.assertEqual(payload['recognition'],material.records['A1']['recognition'])
        self.assertNotIn('recognition',data['rows'][0])
        self.assertEqual([ref['quote'] for ref in payload['references']], [q1,q2])
        self.assertEqual(payload['supporting_sources'][0]['references'][0]['quote'], q3)
        self.assertNotEqual(payload['document'], payload['supporting_sources'][0]['document'])
        self.assertEqual({detail['uncertainty'] for detail in payload['recognition']},
                         {'the first observation is approximate','measurement from a different period'})

    def test_stability_verdict_and_change_only_for_like_cases(self):
        def row(i, value, scenario, raw, code='factor'):
            scope = dict(subject=dict(part_raw='block'), observation_time=dict(start='', raw=''),
                         mode='滑移', report_time={}, scenario=dict(code=scenario, raw=raw, status='known'),
                         method='极限平衡', symbol='F')
            return dict(slope_id='s', subject_id='body', record_id=i, field_code='stability.'+code,
                        item_key=raw, source=dict(source_hash='document', snapshot_id='snapshot'),
                        normalized_value=dict(value=value, unit='1'), raw_value=value, fact_scope=scope,
                        issues=[], admissible=True)
        first = row('f1', 1.27, 'natural', '天然')
        second = row('f2', 1.05, 'storm', '暴雨')
        verdict = row('v2', '欠稳定', 'storm', '暴雨', 'conclusion')
        required = row('r1', 1.30, 'normal', '正常工况', 'requirement')
        results = compare(dict(rows=[first, second, verdict, required], subjects=[]))
        by_refs = {tuple(r['refs']): r['result'] for r in results}
        self.assertEqual(by_refs['f1', 'f2']['value'], -.22)
        self.assertEqual(by_refs['f2', 'v2']['intermediates']['conclusion'], '欠稳定')
        self.assertEqual(by_refs['r1',]['value'], 1.30)
        storm2 = deepcopy(second)
        storm2['record_id'] = 'f3'
        storm2['fact_scope']['scenario'].update(key='72h', raw='72h暴雨')
        second_day = deepcopy(second)
        second_day['fact_scope']['scenario'].update(key='24h', raw='24h暴雨')
        separated = compare(dict(rows=[first,second_day,storm2], subjects=[]))
        self.assertEqual(sum('before' in r['inputs'] for r in separated),3)
        second_day['fact_scope']['subject']['part_raw'] = '另一侧'
        self.assertFalse(any('before' in r['inputs'] for r in compare(dict(rows=[first,second_day],subjects=[]))))
        for key, change in [('', dict(subject_id='other')), ('', dict(issues=['stale'])),
                            ('source', dict(snapshot_id='other')), ('fact_scope', dict(mode='倾倒')),
                            ('fact_scope', dict(calculation_unit='other')), ('fact_scope', dict(method='other')),
                            ('normalized_value', dict(qualifier='≥'))]:
            changed = deepcopy(second)
            (changed[key] if key else changed).update(change)
            results = compare(dict(rows=[first, changed], subjects=[]))
            self.assertFalse(any(len(r['refs']) > 1 for r in results))


class AgentSourceTests(unittest.TestCase):
    setUp = storage.DossierStorageTests.setUp
    run_data = storage.DossierStorageTests.run_data
    save = storage.DossierStorageTests.save
    bind_request = storage.DossierStorageTests.bind_request

    def test_unassigned_report_guidance_reaches_analysis_handout(self):
        stored = self.save(self.current)
        sid = bind_fixture(self.paths, self.bind_request(stored))['slope']['id']
        run = self.paths.output_dir / 'agent-recognition/runs/agent-current/run.json'
        self.current['unassigned_facts'] = [{'quote': '原文 {name}'}]
        run.write_text(json.dumps(self.current), encoding='utf8')
        with patch.object(Analysis, 'CHECK_OWNERSHIP', '核实归属测试'), \
                patch('slopekg.assessment.analysis_references.rule_files', return_value=[]):
            handout = Materials(self.paths, SourceBook(self.paths, sid)).handout()
        self.assertIn(Analysis.UNASSIGNED['unassigned_facts'] + '核实归属测试', handout)
        self.assertEqual(handout.count('核实归属测试'), 1)
        self.assertIn('原文 {name}', handout)

    def test_agent_report_is_bound_to_recognition_delivery(self):
        stored = self.save(self.current)
        sid = bind_fixture(self.paths, self.bind_request(stored))['slope']['id']
        report, = SourceBook(self.paths, sid).context()['reports']
        self.assertEqual(report['text'], 'Synthetic storage test')
        self.current['documents'][0]['facts'][0]['value'] = 77
        run = self.paths.output_dir / 'agent-recognition/runs/agent-current/run.json'
        run.write_text(json.dumps(self.current), encoding='utf8')
        data = SourceBook(self.paths, sid).context()
        self.assertEqual(data['reports'], [])
        self.assertTrue(data['issues'])
        self.assertEqual(len(data['recognition']), 1)
