"""Reproduce late/renamed deliveries and failures in disposable synthetic dossiers."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from tests.support import bind_fixture
import json
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import fitz

from slopekg.DSHscan.pipeline import validate_outputs
from slopekg.DSHscan.settings import VERSION
from slopekg.assessment.hybrid_assessment import HybridAssessment
from slopekg.core.storage import read_json, write_json
from slopekg.library import deletion, slope_attributes as attrs, slope_library as lib, source_catalog
from slopekg.library.slope_identity import IdentityConflict
from tests.support import workspace_paths, write_form_contract


SITE = 'G209 K1+200-K1+240 左侧边坡'
SECOND = 'G209 K1+700-K1+740 右侧边坡'


class DossierStorageTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.paths = workspace_paths(Path(temporary.name).resolve())
        self.paths.raw_dir.mkdir(parents=True)
        self.pdf = self.paths.raw_dir / 'design.pdf'
        with fitz.open() as pdf:
            first = pdf.new_page()
            first.insert_text((50, 80), 'A  K1+200-K1+240  height 10 m')
            first.insert_text((50, 120), 'B  K1+700-K1+740  height 14 m')
            pdf.new_page().insert_text((50, 80), 'Appendix')
            pdf.save(self.pdf)
        self.reference = source_catalog.register(self.paths.root, self.pdf)
        self.current = self.run_data()

    def run_data(self, *, run_id='agent-current', label=SITE, value=10, partial=False, conflict=False):
        """Synthetic current-protocol delivery, validated offline against a disposable PDF."""
        directory = self.paths.output_dir / 'agent-recognition' / 'runs' / run_id
        work, control = directory / 'workspace', directory / 'control'
        earlier = run_id == 'agent-earlier'
        oid = 'other' if earlier else 'first'
        obj = dict(id=oid, document_id='doc', name=label, type='slope', parent_object='', relations=[],
                   source=dict(physical_page=1,locator='site'))
        fact = dict(id='fact', object=oid, document_id='doc', parent_object='', field='坡高',
                    field_code='slope_height_m', value=value, unit='m', role='observed', condition='',
                    scope='', scope_kind='unknown', stage='current', scenario='not_applicable', item_key='', time='',
                    status='conflict' if conflict else 'ok', uncertainty='合成矛盾' if conflict else '',
                    evidence=dict(physical_page=1,locator='body',quote=f'height {value} m'))
        page = work / 'inputs/page.png'
        page.parent.mkdir(parents=True)
        with fitz.open(self.pdf) as pdf:
            pdf[0].get_pixmap().save(page)
        manifest = dict(workflow='recognition_to_library', documents=[dict(
            document_id='doc', original_filename=self.pdf.name, original_source_sha256=self.reference['source_sha256'],
            selected_physical_pages=[1], files=[dict(kind='source_page_image',physical_page=1,
                                                      path='inputs/page.png',sha256=lib.file_hash(page))])])
        write_form_contract(work, manifest)
        fields = read_json(work/'attribute-contract.json')
        manifest['attribute_contract'] = {k:fields[k] for k in ('version','dictionary_version','fingerprint','structure_hash')}
        write_json(work/'manifest.json',manifest)
        selected = {'selected_pages':[1]}
        write_json(control/'protocol.json',dict(version=VERSION,manifest_sha256=lib.file_hash(work/'manifest.json'),
                                                 selection={'doc':selected}))
        calls = [dict(tool='view_image',status='ok',args={'path':'inputs/page.png'})]
        (control/'tool_calls.jsonl').write_text(json.dumps(calls[0]),encoding='utf8')
        if not partial:
            write_json(control/'sdk-completion.json',dict(schema_version=1,session_id=run_id,status='completed'))
        out = work/'outputs'
        write_json(out/'objects.json',dict(objects=[obj]))
        write_json(out/'coverage.json',dict(pages=[dict(document_id='doc',physical_page=1,status='complete')]))
        write_json(out/'figures.json',dict(figures=[]))
        (out/'facts.jsonl').write_text(json.dumps(fact), encoding='utf8')
        (out/'report.md').write_text('Synthetic storage test',encoding='utf8')
        checked = validate_outputs(work,manifest,calls)
        self.assertFalse(checked['errors'], checked['errors'])
        doc = dict(self.reference, id='doc', name=self.pdf.name, path=str(self.pdf),
                   selection=selected,objects=checked['objects'],facts=checked['facts'])
        result = {'recognizer': 'agent', 'version':VERSION, 'attribute_contract':manifest['attribute_contract'],
                  'run_id': run_id, 'run_directory': str(directory),
                  'started_at': '2026-10-01' if earlier else '2026-12-13',
                  'processing_status': 'partial' if partial else 'completed',
                  'errors': ['合成任务有未交付内容'] if partial else [], 'documents': [doc]}
        write_json(directory / 'run.json', result)
        return result

    def count(self, *tables):
        with lib.database(self.paths) as db:
            self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())
            return tuple(db.execute('SELECT count(*) FROM '+name).fetchone()[0] for name in tables)

    def delete(self, target):
        plan = deletion.preview(self.paths, target)
        self.assertTrue(plan['allowed'], plan['blockers'])
        response = deletion.execute(self.paths, {'target': target, 'revision': plan['revision']})
        self.assertEqual(response['status'], 'complete', response)

    def save(self, run):
        document = read_json(Path(run['run_directory']) / 'run.json')
        return lib.ingest(self.paths, document, explicit=True)

    def bind_request(self, first):
        binding, = lib.detail(self.paths, snapshot_id=first['snapshots'][0]['id'])['sources']
        return dict(binding_id=binding['id'], revision=binding['revision'], name=SITE,
                    identity={'route_code': 'G209', 'start_station_m': 1200, 'end_station_m': 1240, 'side': '左侧'},
                    actor='tester', reason='核对合成原件', confirmed=True)

    def assert_reingest(self, *, label=SITE, value=14, partial=True, replay=''):
        earlier = self.run_data(run_id='agent-earlier', label=label, value=value, partial=partial)
        first = self.save(self.current)
        self.assertEqual(first['status'], 'stored', first)
        sid = bind_fixture(self.paths, self.bind_request(first))['slope']['id']
        state = attrs.view(self.paths, sid)
        attrs.save_adopted(self.paths, {'slope_id': sid, 'field_code': 'slope_height_m',
            'source': {**state['sources'][0], 'kind':'document_excerpt', 'physical_page':1, 'quote':'height 10 m'},
            'raw_value': 10, 'unit':'m', 'version': state['version'],
            'actor': 'tester', 'reason': '人工核对原页', 'confirmed': True})
        api = HybridAssessment(self.paths, runner=lambda *_a, **_kw: self.fail('禁止发起推理'))
        before = api.sources(sid)
        self.assertEqual([e['value'] for e in before['evidence']], [10])
        if replay == 'rename':
            moved = self.pdf.with_name('renamed.pdf')
            self.pdf.rename(moved)
            source_catalog.relocate(self.paths.root, self.reference, moved)
            self.assertEqual(source_catalog.resolve(self.paths.root, self.reference), moved)
        if partial and not replay:
            with self.assertRaisesRegex(ValueError, '未完整交付'):
                self.save(earlier)
        else:
            result = self.save(self.current if replay else earlier)
            self.assertEqual(result['status'], 'stored', result)
            if replay:
                self.assertEqual(result, first)
        size = 1 if replay or partial else 2
        self.assertEqual(self.count('snapshots','sources','records','bindings','intakes'),
                         (size, 1, size, size, size))
        binding, = lib.detail(self.paths, slope_id=sid)['sources']
        self.assertTrue(binding['identity_ready'])
        version = binding['snapshot']
        self.assertEqual(version['id'], first['snapshots'][0]['id'])
        self.assertEqual(version['run_id'], self.current['run_id'])
        adopted, = attrs.view(self.paths, sid)['adopted_records']
        self.assertEqual(adopted['raw_value'], 10)
        self.assertTrue(adopted['assessment_eligible'], adopted['issues'])
        self.assertEqual(api.sources(sid), before)
        self.assertEqual(lib.receipt_for_run(self.paths, self.current['run_id'])['counts']['adopted_fields'], 1)
        if not replay and not partial:
            other = lib.detail(self.paths, snapshot_id=result['snapshots'][0]['id'])
            self.assertEqual(other['document']['stage'], 'draft')
            self.assertNotEqual(other['sources'][0]['id'], binding['id'])
            self.assertNotEqual(other['sources'][0]['record_id'], version['record_id'])
            self.delete(deletion.ref('task', earlier['run_id'], 'agent'))
            self.assertEqual(api.sources(sid), before)

    def test_partial_older_result_with_conflicting_value(self):
        self.assert_reingest()

    def test_partial_older_result_even_with_identical_value(self):
        self.assert_reingest(value=10)

    def test_completed_older_result_with_conflicting_value(self):
        self.assert_reingest(partial=False)

    def test_older_result_for_a_different_slope(self):
        self.assert_reingest(label=SECOND, partial=False)

    def test_same_run_reuses_original_receipt(self):
        self.assert_reingest(replay='same')

    def test_renamed_source_reuses_original_receipt(self):
        self.assert_reingest(replay='rename')

    def test_capture_and_receipt_roll_back_on_interruption_and_sql_error(self):
        insert = lib._ingest_document
        def interrupted(*args, **kwargs):
            insert(*args, **kwargs)
            raise InterruptedError('中途断开')
        with patch.object(lib, '_ingest_document', interrupted):
            result = self.save(self.current)
        self.assertEqual(result['status'], 'partial')
        self.assertFalse(result['snapshots'])
        self.assertEqual(self.count('snapshots','records','bindings','sources'), (0,0,0,0))
        self.assertFalse(list((lib.folder(self.paths)/'sources').glob('*')))
        with lib.database(self.paths) as db:
            db.execute("""CREATE TRIGGER fail_intake BEFORE INSERT ON intakes
                        BEGIN SELECT RAISE(ABORT,'forced receipt failure'); END""")
        with self.assertRaisesRegex(sqlite3.IntegrityError, 'forced receipt failure'):
            self.save(self.current)
        self.assertEqual(self.count('snapshots','records','bindings','sources'), (0,0,0,0))
        self.assertFalse(list((lib.folder(self.paths)/'sources').glob('*')))
        with lib.database(self.paths) as db:
            db.execute('DROP TRIGGER fail_intake')
        self.assertEqual(self.save(self.current)['status'], 'stored')
        self.assertEqual(self.count('snapshots','records','bindings','sources','intakes'), (1,1,1,1,1))

    def test_whole_batch_rolls_back_before_its_receipt(self):
        run = deepcopy(self.current)
        doc = deepcopy(run['documents'][0])
        doc['id'] = doc['objects'][0]['document_id'] = doc['facts'][0]['document_id'] = 'second'
        run['documents'].append(doc)
        insert = lib._ingest_document
        def crash(*args, **kwargs):
            result = insert(*args, **kwargs)
            if result['document_id'] == 'second':
                raise SystemExit('合成中断')
            return result
        with patch.object(lib, '_ingest_document', crash), self.assertRaises(SystemExit):
            lib.ingest(self.paths, run)
        self.assertEqual(self.count('snapshots','records','bindings','sources','intakes'), (0,0,0,0,0))
        self.assertFalse(list((lib.folder(self.paths)/'sources').glob('*')))
        result = lib.ingest(self.paths, run)
        self.assertEqual(result['status'], 'stored')
        self.assertEqual(self.count('snapshots','records','bindings','sources','intakes'), (2,2,2,1,1))
        self.delete(deletion.ref('source', result['snapshots'][0]['id']))
        remaining = lib.receipt_for_run(self.paths, run['run_id'])
        self.assertEqual([s['id'] for s in remaining['snapshots']], [result['snapshots'][1]['id']])
        self.assertIn('已清理', remaining['message'])
        with self.assertRaisesRegex(ValueError, '已清理'):
            lib.ingest(self.paths, run)
        self.assertEqual(self.count('snapshots','records','bindings','sources','intakes'), (1,1,1,1,1))

    def test_partial_retry_keeps_both_original_and_newly_saved_sources(self):
        run = deepcopy(self.current)
        other = self.pdf.with_name('other.pdf')
        other.write_bytes(self.pdf.read_bytes()+b'\n% appendix\n')
        doc = deepcopy(run['documents'][0])
        doc.update(source_catalog.register(self.paths.root, other), path=str(other), name=other.name)
        doc['id'] = doc['objects'][0]['document_id'] = doc['facts'][0]['document_id'] = 'second'
        run['documents'].append(doc)
        first, second = self.pdf.read_bytes(), other.read_bytes()
        other.write_bytes(b'changed')
        r1 = lib.ingest(self.paths, run)
        self.assertEqual((r1['status'],len(r1['snapshots'])), ('partial',1))
        self.pdf.write_bytes(b'changed')
        other.write_bytes(second)
        r2 = lib.ingest(self.paths, run)
        saved = lib.receipt_for_run(self.paths, run['run_id'])
        self.assertEqual(saved['message'], r2['message'])
        self.assertEqual((saved['status'],saved['counts']['documents']), ('partial',2))
        self.assertEqual([s['id'] for s in saved['snapshots']], [s['id'] for s in r2['snapshots']])
        self.assertEqual(r1['snapshots'][0], r2['snapshots'][0])
        self.pdf.write_bytes(first)
        r3 = lib.ingest(self.paths, run)
        self.assertEqual((r3['status'],r3['snapshots']), ('stored',r2['snapshots']))
        self.assertEqual(self.count('snapshots','records','bindings','sources','intakes'), (2,2,2,2,1))

    def test_saved_agent_task_requires_delivery_and_retains_raw_conflict(self):
        run = self.run_data(run_id='agent-partial', partial=True)
        with self.assertRaisesRegex(ValueError, '未完整交付'):
            lib.ingest_saved(self.paths, {'route':'agent','run':run['run_id']})
        self.assertFalse(lib.database_path(self.paths).exists())
        task = {'route':'agent','run':self.current['run_id']}
        file = Path(self.current['run_directory'])/'workspace/manifest.json'
        manifest = read_json(file)
        write_json(file,dict(manifest,documents=[]))
        with self.assertRaisesRegex(ValueError, '原件清单'):
            lib.ingest_saved(self.paths, task)
        self.assertFalse(lib.database_path(self.paths).exists())
        conflict = self.run_data(run_id='agent-conflict', conflict=True)
        receipt = lib.ingest_saved(self.paths, {'route':'agent','run':conflict['run_id']})
        doc = lib.detail(self.paths, snapshot_id=receipt['snapshots'][0]['id'])
        fact, = doc['sources'][0]['snapshot']['object']['facts']
        self.assertEqual((fact['raw']['status'], fact['admission']), ('conflict','withheld'))

    def test_two_clients_share_one_receipt_and_confirmation(self):
        with ThreadPoolExecutor(2) as pool:
            receipts = list(pool.map(lambda _: self.save(self.current), range(2)))
        self.assertEqual(receipts[0], receipts[1])
        request = self.bind_request(receipts[0])
        def confirm(_):
            with lib.database(self.paths) as db:
                db.execute('BEGIN IMMEDIATE')
                def apply():
                    target = lib.bind_in_transaction(db, self.paths, request,
                        members={request['binding_id']: 0}, inputs=lib.DetailInputs(db, self.paths))
                    return {'slope_id': target, 'saved': 1}
                return lib.confirm_once(db, 'same-click', request, apply)
        with ThreadPoolExecutor(2) as pool:
            first, second = pool.map(confirm, range(2))
        self.assertEqual(first, second)
        self.assertEqual(self.count('slopes','history','intakes','confirmations'), (1,1,1,1))
        with lib.database(self.paths) as db:
            db.execute('BEGIN IMMEDIATE')
            with self.assertRaisesRegex(IdentityConflict, '内容已变化'):
                lib.confirm_once(db, 'same-click', {**request, 'name': SECOND}, lambda: self.fail('duplicate'))
        self.delete(deletion.ref('slope', first['slope_id']))
        self.assertEqual(self.count('slopes','history','confirmations','retired_operations'), (0,0,0,1))
        with self.assertRaisesRegex(IdentityConflict, '已删除'):
            confirm(None)
        self.assertEqual(lib.receipt_for_run(self.paths, self.current['run_id'])['counts']['linked_slopes'], 0)

    def test_confirmation_is_a_savepoint_even_if_caller_handles_the_error(self):
        first = self.save(self.current)
        request = self.bind_request(first)
        with lib.database(self.paths) as db:
            def apply():
                sid = lib.bind_in_transaction(db, self.paths, request)
                raise ValueError('第二个字段校验失败，回滚 '+sid)
            with self.assertRaises(RuntimeError):
                lib.confirm_once(db, 'test', request, apply)
            db.execute('BEGIN IMMEDIATE')
            with self.assertRaisesRegex(ValueError, '第二个字段'):
                lib.confirm_once(db, 'test', request, apply)
            self.assertTrue(db.in_transaction)
        self.assertEqual(self.count('slopes','history','confirmations','slope_identity_events'), (0,0,0,0))
        self.assertEqual(lib.catalog(self.paths)['unassigned'][0]['revision'], 0)

    def test_parent_task_with_resume_reference_cannot_be_rewritten_or_removed(self):
        child = self.run_data(run_id='agent-child')
        child['resumed_from'] = self.current['run_id']
        path = Path(child['run_directory']) / 'run.json'
        write_json(path, child)
        original = path.read_bytes()
        target = deletion.ref('task', self.current['run_id'], 'agent')
        plan = deletion.preview(self.paths, target)
        self.assertFalse(plan['allowed'])
        self.assertEqual(plan['blockers'][0]['target']['id'], child['run_id'])
        self.assertEqual(deletion.execute(self.paths, {'target': target, 'revision': plan['revision']})['status'], 'blocked')
        self.assertEqual(path.read_bytes(), original)
        self.delete(deletion.ref('task', child['run_id'], 'agent'))
        self.delete(target)

    def test_preexisting_archive_and_other_database_are_never_claimed(self):
        old = lib.folder(self.paths) / 'library.sqlite3'
        old.parent.mkdir(parents=True, exist_ok=True)
        old.write_bytes(b'unrelated database')
        archive = old.parent / 'sources' / (self.reference['source_sha256']+'.pdf')
        archive.parent.mkdir()
        archive.write_bytes(self.pdf.read_bytes())
        first = self.save(self.current)
        self.assertEqual(first['status'], 'stored')
        self.assertEqual(lib.database_path(self.paths).name, 'dossiers.sqlite3')
        self.delete(deletion.ref('task', self.current['run_id'], 'agent'))
        self.assertEqual(self.count('snapshots','sources','intakes'), (0,0,0))
        self.assertEqual(archive.read_bytes(), self.pdf.read_bytes())
        self.assertEqual(old.read_bytes(), b'unrelated database')

    def test_explicit_subtrees_and_source_only_facts_never_merge_by_name(self):
        # Invalid metadata is a lower-layer test, not a verified AI delivery.
        doc = dict(self.reference, id='doc', name=self.pdf.name, path=str(self.pdf),
                   selection={'selected_pages':[1]}, objects=[dict(id='first',name=SITE,type='slope')],
                   facts=[dict(id='fact',object='first',document_id='doc',field='坡高',
                               field_code='slope_height_m',unit='m',value=10,status='ok',role='observed',
                               evidence=dict(physical_page=1,locator='body',quote='height 10 m'))])
        doc['objects'].extend([
            dict(id='second', name=SITE, type='slope'),
            dict(id='section', name='剖面', type='section', parent_object='first'),
            dict(id='left', name='同名', type='part', parent_object='section'),
            dict(id='right', name='同名', type='part', parent_object='second'),
            dict(id='not-slope', name='疑似边坡', type=''),
            dict(id='point', name='边坡控制点', type='survey_point', parent_object=SITE)])
        fact = doc['facts'][0]
        doc['facts'] += [dict(fact, id='gap', object='left', field_code='@gap'),
                         dict(fact, id='source', object='right', field_code='@source'),
                         dict(fact, id='empty', field_code='', field='slope_height_m'),
                         dict(fact, id='unknown', field_code='not_a_field', field='坡高')]
        saved = lib.ingest(self.paths,dict(recognizer='document',run_id='structures',documents=[doc],
                                           processing_status='completed'))['snapshots'][0]
        detail = lib.detail(self.paths, snapshot_id=saved['id'])
        groups = detail['document']['slope_groups']
        self.assertEqual(len(groups), 2)
        by_key = {s['snapshot']['object']['key']: s for s in detail['sources']}
        for root, keys in [('first', ('first','section','left')), ('second', ('second','right'))]:
            group = next(g for g in groups if g['id'] == by_key[root]['id'])
            self.assertEqual(set(group['member_ids']), {by_key[k]['id'] for k in keys})
        summary = detail['document']['source_summary']
        for code, state in [('@source','source'),('@gap','gap'),('','invalid'),('not_a_field','invalid')]:
            (row,) = summary[code]
            self.assertEqual(row['attribute_mapping_status'], state)
        source, = summary['slope_height_m']
        self.assertEqual((source['record_id'],source['binding_id'],source['fact_index'],source['physical_pages']),
                         (by_key['first']['record_id'],by_key['first']['id'],0,[1]))
        self.assertEqual(sum(e['admission']=='candidate' for rows in summary.values() for e in rows), 1)
        for item in detail['sources']:
            for item_fact in item['snapshot']['object']['facts']:
                if item_fact['raw']['id'] != 'fact':
                    self.assertIsNone(item_fact['attribute_code'])
                    self.assertEqual(item_fact['admission'], 'withheld')

    def test_same_task_changed_selection_is_new_and_evidence_is_confined(self):
        first = self.save(self.current)
        doc = self.current['documents'][0]
        doc['selection'] = {'selected_pages': [2]}
        second = lib.ingest(self.paths, self.current)
        self.assertNotEqual(first['intake_id'], second['intake_id'])
        changed = lib.detail(self.paths, snapshot_id=second['snapshots'][0]['id'])
        self.assertEqual(changed['document']['selected_pages'], [2])
        self.assertEqual(changed['sources'][0]['snapshot']['object']['facts'][0]['admission'], 'withheld')
        doc['selection'] = {'selected_pages': []}
        invalid = lib.ingest(self.paths, self.current)
        self.assertEqual(invalid['status'], 'partial')
        self.assertFalse(invalid['snapshots'])
        self.assertEqual(self.count('snapshots','records','bindings'), (2,2,2))
