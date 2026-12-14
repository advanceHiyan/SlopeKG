"""Anonymous native PDFs exercise the document preview, group binding and atomic adoption."""
from copy import deepcopy
import unittest
from unittest.mock import patch

import fitz

from slopekg.DSHscan.gateway import dump
from slopekg.library import library_batch as batch, slope_attributes as attrs, slope_library as lib
from tests import test_slope_library as fixture
from tests.test_attribute_contract import dictionary


class LibraryBatchTests(unittest.TestCase):
    setUp = fixture.SlopeLibraryTests.setUp

    def prepare(self, *, shared=False, conflict=False, extra=False, uncoded=False):
        fields = dictionary()
        fields['sections'][0]['fields'].append({'code': 'route_name', 'label_zh': '路线名称'})
        dump(self.paths.attribute_dictionary_file, fields)
        self.path = self.paths.raw_dir / 'two-slope-survey.pdf'
        self.objects, self.facts = [], []
        if shared:
            self.objects.append({'id': 'site', 'name': 'G101 K1+000-K1+100 右侧崩塌', 'type': '灾害点'})
        with fitz.open() as doc:
            for n, side in ((1, '右侧'), (2, '左侧')):
                km = 1 if shared else n
                side = '右侧' if shared else side
                station = f'G101 K{km}+000-K{km}+100'
                obj = {'id': f'part{n}', 'type': '边坡',
                       'name': f'{station} {side}第{n}段边坡', 'document_id': 'doc'}
                if shared:
                    obj['parent_object'] = 'site'
                self.objects.append(obj)
                quote = f'{station}, section {n}, height {n * 10} m'
                doc.new_page().insert_text((45, 80), 'East Road survey: ' + quote)
                self.facts.append({'id': f'height{n}', 'object': obj['id'], 'document_id': 'doc',
                                   'field': '坡高', 'scope': f'第{n}段', 'value': n * 10, 'unit': 'm',
                                   'status': 'ok', 'role': 'observed',
                                   'evidence': {'physical_page': n, 'quote': quote}})
            doc.save(self.path)
        if conflict:
            self.facts.append({**self.facts[-1], 'id': 'side', 'field': '左右侧', 'value': '右侧'})
        if uncoded:
            self.facts.append({**self.facts[0], 'id': 'observation', 'field': '未归类观察', 'value': 'height 10 m'})
        if extra:
            self.objects[0]['parent_object'] = 'worksite'
            self.objects.append({'id': 'worksite', 'name': 'G101 K1+000-K1+100 右侧示例工点',
                                 'type': '项目', 'document_id': 'doc'})
            self.facts.append({**self.facts[0], 'id': 'site-height', 'object': 'worksite', 'scope': '坡脚部位'})
        self.sha = lib.file_hash(self.path)
        self.run = {'recognizer': 'agent', 'run_id': 'local-source', 'processing_status': 'completed',
                    'documents': [{'id': 'doc', 'path': str(self.path), 'source_sha256': self.sha,
                                   'objects': self.objects, 'facts': self.facts}]}
        self.snapshot = lib.ingest(self.paths, self.run)['snapshots'][0]['id']
        return batch.preview(self.paths, snapshot=self.snapshot)

    def test_position_preview_explains_matches_conflicts_and_missing_sides(self):
        self.prepare()
        name = self.objects[0]['name']
        for start, end, side in ((1000,1100,'右侧'),(1500,1600,'右侧'),(1000,1100,'')):
            batch.identity.create(self.paths, dict(name=name, actor='核对人', reason='核对来源',
                confirmed=True, distinct_confirmed=True, distinct_reason='独立测试档案',
                attributes=dict(route_code='G101',start_station_m=start,end_station_m=end,side=side)))
        first = next(row for row in batch.preview(self.paths, snapshot=self.snapshot)['rows'] if name in row['parts'])
        statuses = {m['position_status']:m for m in first['matches']}
        self.assertEqual(set(statuses), {'位置一致','有冲突','待核对'})
        self.assertIn('桩号范围不重合', statuses['有冲突']['conflicts'])
        self.assertIn('缺少可对照的左右侧', statuses['待核对']['reasons'])
        self.assertFalse(first['slope_id'])

    def body(self, preview, edit=False):
        rows = []
        for row in preview['rows']:
            items = []
            for item in row['items']:
                if item['blocked']:
                    continue
                if 'candidate_id' in item:
                    items.append({'candidate_id': item['candidate_id']})
                elif edit:
                    items.append({'record_id': item['record_id'], 'record_revision': item['record_revision'],
                                  'raw_value': f"现场复核约{item['value']}米"})
            rows.append({'id': row['id'], 'identity': deepcopy(row['identity']),
                         'name': row['name'] or row['parts'][0], 'items': items})
        return {'version': preview['version'], 'snapshot_id': preview['snapshot_id'], 'slope_id': preview['slope_id'],
                'actor': '核对人', 'confirmed': True, 'reason': '已核对原页、部位和桩号', 'rows': rows}

    def assert_not_written(self):
        with lib.database(self.paths) as db:
            for table in ('slopes', 'slope_identity_events', 'history', 'attribute_records', 'attribute_reviews'):
                self.assertEqual(db.execute(f'SELECT count(*) FROM {table}').fetchone()[0], 0, table)
            self.assertIsNone(db.execute('SELECT 1 FROM bindings WHERE slope_id IS NOT NULL OR revision != 0').fetchone())
            self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())
        self.assertEqual(lib.file_hash(self.path), self.sha)
        self.assertEqual(lib.file_hash(lib.source_file(self.paths, self.sha)), self.sha)

    def test_document_creates_adopts_revises_and_preserves_each_page(self):
        view = self.prepare()
        self.assertEqual(len(view['rows']), 2)
        body = self.body(view)
        with patch.object(lib, 'source_file', wraps=lib.source_file) as check:
            receipt = batch.commit(self.paths, body)
        self.assertEqual(check.call_count, 1)
        self.assertEqual((receipt['created'], receipt['adopted_count']), (2, 2))
        self.assertEqual(len(set(r['slope_id'] for r in receipt['rows'])), 2)
        with self.assertRaises(attrs.AttributeConflict):
            batch.commit(self.paths, body)
        with patch.object(lib, 'read_json', wraps=lib.read_json) as reads:
            latest = batch.preview(self.paths, snapshot=self.snapshot)
        # The legacy graph is shared by all dossiers in one preview, never across requests.
        self.assertEqual(sum(args[0] == self.paths.graph_json for args, _ in reads.call_args_list), 1)
        self.assertTrue(all(len(r['items']) == 1 and 'record_id' in r['items'][0] for r in latest['rows']))
        updated = batch.commit(self.paths, self.body(latest, edit=True))
        self.assertEqual((updated['created'], updated['adopted_count']), (0, 2))
        for n, row in enumerate(updated['rows'], 1):
            value = attrs.view(self.paths, row['slope_id'])['adopted_records'][0]
            self.assertEqual(value['revision'], 2)
            self.assertEqual(value['source']['physical_page'], n)
            self.assertEqual(value['source']['quote'], self.facts[n-1]['evidence']['quote'])
            self.assertEqual(value['source']['source_hash'], self.sha)
            self.assertEqual(value['source']['snapshot_id'], self.snapshot)
            self.assertEqual(value['candidate_reference']['raw_value'], 10 * n)
            self.assertEqual(value['raw_value'], f'现场复核约{10 * n}米')
            self.assertEqual(value['reviews'][0]['actor'], '核对人')
        self.assertEqual(lib.file_hash(self.path), self.sha)
        self.assertEqual(list((lib.folder(self.paths) / 'sources').glob('*.pdf')), [lib.source_file(self.paths, self.sha)])

    def test_saved_fields_keep_dictionary_context_in_table(self):
        from slopekg.library import attribute_contract
        original = self.prepare()
        batch.commit(self.paths, self.body(original))
        compiled = attribute_contract.contract(self.paths)
        height = next(f for f in compiled['fields'] if f['label'] == '坡高')
        height.update(label='数值', label_path='坡高 / 数值')
        with patch.object(attribute_contract, 'contract', return_value=compiled):
            self.assertEqual(batch.preview(self.paths, snapshot=self.snapshot)['rows'][0]['items'][0]['label'],
                             '坡高 / 数值')

    def test_single_dossier_revision_isolated_from_other_slope_and_stales_document(self):
        rows = batch.commit(self.paths, self.body(self.prepare()))['rows']
        stale_document = batch.preview(self.paths, snapshot=self.snapshot)
        one, two = (r['slope_id'] for r in rows)
        before = attrs.view(self.paths, two)
        view = batch.preview(self.paths, slope_id=one)
        self.assertEqual(len(view['rows']), 1)
        result = batch.commit(self.paths, self.body(view, edit=True))
        self.assertEqual((result['created'], result['adopted_count']), (0, 1))
        self.assertEqual(attrs.view(self.paths, one)['records'][0]['revision'], 2)
        self.assertEqual(attrs.view(self.paths, two)['version'], before['version'])
        with self.assertRaises(attrs.AttributeConflict):
            batch.commit(self.paths, self.body(stale_document, edit=True))
        self.assertEqual(attrs.view(self.paths, two)['version'], before['version'])

    def test_adoption_and_revision_can_share_one_commit_but_not_switch_owners(self):
        body = self.body(self.prepare())
        body['rows'][1]['items'] = []
        initial = batch.commit(self.paths, body)
        self.assertEqual((initial['created'], initial['adopted_count']), (2, 1))
        latest = batch.preview(self.paths, snapshot=self.snapshot)
        mixed = self.body(latest, edit=True)
        foreign = deepcopy(mixed)
        foreign['rows'][1]['items'] = foreign['rows'][0]['items']
        with self.assertRaises(ValueError):
            batch.commit(self.paths, foreign)
        self.assertEqual(batch.preview(self.paths, snapshot=self.snapshot)['version'], latest['version'])
        result = batch.commit(self.paths, mixed)
        self.assertEqual((result['created'], result['adopted_count']), (0, 2))
        self.assertEqual([attrs.view(self.paths, r['slope_id'])['records'][0]['revision']
                          for r in result['rows']], [2, 1])

    def test_changed_archived_original_blocks_commit_without_touching_input(self):
        view = self.prepare()
        archived = lib.source_file(self.paths, self.sha)
        archived.write_bytes(b'changed anonymous test fixture')
        with self.assertRaises(ValueError):
            batch.commit(self.paths, self.body(view))
        self.assertFalse(lib.catalog(self.paths)['slopes'])
        self.assertEqual(lib.file_hash(self.path), self.sha)

    def test_shared_excerpt_links_to_each_slope_and_late_failure_rolls_back_everything(self):
        view = self.prepare()
        self.assertEqual([r['code'] for r in view['fields'] if r['shared']], ['route_name'])
        body = self.body(view)
        for row in body['rows']:
            row['shared'] = [{'field_code': 'route_name', 'raw_value': 'East Road',
                              'physical_page': 1, 'quote': 'East Road survey'}]
        bad = deepcopy(body)
        bad['rows'][1]['shared'][0]['raw_value'] = 'West Road'
        with self.assertRaisesRegex(ValueError, '引句'):
            batch.commit(self.paths, bad)
        self.assert_not_written()
        with patch.object(lib, 'source_file', wraps=lib.source_file) as opened:
            receipt = batch.commit(self.paths, body)
        self.assertEqual(opened.call_count, 1)
        self.assertEqual((receipt['created'], receipt['adopted_count']), (2, 4))
        for row in receipt['rows']:
            records = attrs.view(self.paths, row['slope_id'])['adopted_records']
            common = next(r for r in records if r['field_code'] == 'route_name')
            self.assertEqual(common['source']['binding_id'], row['id'])
            self.assertEqual(common['source']['physical_page'], 1)
            self.assertEqual(common['source']['source_hash'], self.sha)
            self.assertEqual(common['fact_scope']['subject']['part_raw'], '报告所列路段')
            single = batch.preview(self.paths, slope_id=row['slope_id'])
            self.assertFalse(any(r['shared'] for r in single['fields']))
            invalid = self.body(single)
            invalid['rows'][0]['shared'] = body['rows'][0]['shared']
            with self.assertRaises(ValueError):
                batch.commit(self.paths, invalid)

    def test_manual_classification_requires_user_selection_and_preserves_source_scope(self):
        view = self.prepare(uncoded=True)
        first = view['rows'][0]
        item = next(r for r in first['items'] if r['can_classify'])
        self.assertTrue(item['blocked'])
        body = self.body(view)
        self.assertEqual(len(body['rows'][0]['items']), 1)
        bad = deepcopy(body)
        bad['rows'][0]['items'][0]['part_note'] = '无权修改已匹配属性的部位'
        with self.assertRaises(ValueError):
            batch.commit(self.paths, bad)
        self.assert_not_written()
        manual = {'candidate_id': item['candidate_id'], 'part_note': '坡顶第二级'}
        body['rows'][0]['items'].append(manual)
        for code in (None, 'photo', 'items.description'):
            manual['field_code'] = code
            with self.subTest(code=code), self.assertRaises(ValueError):
                batch.commit(self.paths, body)
            self.assert_not_written()
        manual['item_key'] = '测点甲'
        receipt = batch.commit(self.paths, body)
        self.assertEqual(receipt['adopted_count'], 3)
        records = attrs.view(self.paths, receipt['rows'][0]['slope_id'])['adopted_records']
        new = next(r for r in records if r['field_code'] == 'items.description')
        self.assertEqual(new['candidate_reference']['raw_field'], '未归类观察')
        self.assertIsNone(new['candidate_reference']['field_code'])
        self.assertEqual(new['item_key'], '测点甲')
        self.assertEqual(new['fact_scope']['subject']['part_raw'], '第1段；坡顶第二级')
        self.assertEqual(new['source']['physical_page'], 1)

    def test_foreign_candidate_wrong_side_or_duplicate_row_roll_back_other_slope(self):
        preview = self.prepare()
        for mistake in ('foreign', 'side', 'duplicate', 'not_confirmed'):
            body = self.body(preview)
            first, last = body['rows']
            if mistake == 'foreign':
                last['items'] = first['items']
            elif mistake == 'side':
                last['identity']['side'] = '右侧'
            elif mistake == 'duplicate':
                last['id'] = first['id']
            else:
                body['confirmed'] = False
            with self.subTest(mistake=mistake), self.assertRaises(ValueError):
                batch.commit(self.paths, body)
            self.assert_not_written()

    def test_conflicting_identity_in_source_cannot_be_forced_past_preview(self):
        view = self.prepare(conflict=True)
        self.assertTrue(view['rows'][1]['issues'])
        with self.assertRaises(ValueError):
            batch.commit(self.paths, self.body(view))
        self.assert_not_written()

    def test_overlapping_station_edit_requires_individual_review(self):
        view = self.prepare()
        for field, changed in [('start_station_m', 2050), ('end_station_m', 2150)]:
            body = self.body(view)
            body['rows'][1]['identity'][field] = changed
            with self.subTest(field=field), self.assertRaises(ValueError):
                batch.commit(self.paths, body)
            self.assert_not_written()

    def test_superseded_snapshot_cannot_be_used_even_with_refreshed_preview(self):
        old = self.prepare()
        newer = deepcopy(self.run)
        newer['run_id'] = 'second'
        newer['documents'][0]['facts'][0]['value'] = 12
        lib.ingest(self.paths, newer)
        with self.assertRaises(attrs.AttributeConflict):
            batch.commit(self.paths, self.body(old))
        outdated = batch.preview(self.paths, snapshot=self.snapshot)
        self.assertTrue(all(row['issues'] for row in outdated['rows']))
        with self.assertRaises(ValueError):
            batch.commit(self.paths, self.body(outdated))
        self.assert_not_written()

    def test_review_multiple_parts_in_one_group_before_binding(self):
        view = self.prepare(shared=True)
        self.assertEqual(len(view['rows']), 1)
        self.assertEqual(len(view['rows'][0]['parts']), 2)
        body = self.body(view)
        with self.assertRaisesRegex(ValueError, '部位'):
            batch.commit(self.paths, body)
        self.assert_not_written()
        body['rows'][0]['confirm_parts'] = True
        result = batch.commit(self.paths, body)
        self.assertEqual((result['created'], result['adopted_count']), (1, 2))
        slope = result['rows'][0]['slope_id']
        self.assertTrue(all(r['slope_id'] == slope and r['identity_ready']
                            for r in lib.detail(self.paths, snapshot_id=self.snapshot)['sources']))
        self.assertEqual({r['fact_scope']['subject']['part_raw'] for r in attrs.view(self.paths, slope)['records']},
                         {'第1段', '第2段'})

    def test_additional_worksite_group_is_still_present_after_binding_and_can_be_revised(self):
        view = self.prepare(extra=True)
        primary, other = view['rows']
        self.assertEqual(len(primary['extra']), 1)
        self.assertEqual(len(primary['items']), 2)
        self.assertFalse(other['extra'])
        body = self.body(view)
        with self.assertRaisesRegex(ValueError, '部位'):
            batch.commit(self.paths, body)
        self.assert_not_written()
        body['rows'][0]['confirm_parts'] = True
        result = batch.commit(self.paths, body)
        self.assertEqual(result['adopted_count'], 3)
        reopened = batch.preview(self.paths, snapshot=self.snapshot)
        again, unrelated = reopened['rows']
        self.assertEqual(again['extra'], primary['extra'])
        self.assertEqual(len(again['items']), 2)
        self.assertEqual(len(unrelated['items']), 1)
        self.assertNotIn(primary['extra'][0], unrelated['source_labels'])
        revised = batch.commit(self.paths, self.body(reopened, edit=True))
        self.assertEqual(revised['adopted_count'], 3)
        records = attrs.view(self.paths, result['rows'][0]['slope_id'])['records']
        self.assertEqual([r['revision'] for r in records], [2, 2])
