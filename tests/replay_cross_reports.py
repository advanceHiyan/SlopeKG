"""Offline acceptance from unmodified local originals, with manually curated fact inputs.

Run with python -B -m tests.replay_cross_reports D:/project/VScode/SlopeKG
and PYTHONPATH=src. Nothing is sent to a model. The old run is an evidence
index, not an admissible extraction. Normal intake, adoption, fresh evidence,
and revision paths run on a temporary database, never the user's library.
"""
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
import json
import shutil
import sys
import unittest

import fitz

from slopekg.library import slope_attributes as attrs, slope_library as lib
from slopekg.library import source_catalog
from slopekg.library.recognition_cells import NativePage
from tests.support import workspace_paths
from tests.test_slope_form import FormTests, fact


ARCHIVE = 'backups/20261214_边坡填表重构前_四次智能识别结果.zip'
ARCHIVE_HASH = 'df0de245683a367ab29d9b11b1bc8399d666ec63a03d48450e26ef9389d4abb8'
PDFS = {
    'drawing': ('G359/G359-449.000-450.000-施工图设计文件-173151.pdf',
                'add4ffe1054112eafdb441e490767b9214f1dead8a9af0229f99dc578c59f659'),
    'survey': ('G209/G209-2388.976-2435.900-其他文件-185255.pdf',
               '48c5da9cf568db6af93fee6ce5df0b579f8c511a762b6c5167505a3403c05c0e'),
    'design': ('G209/G209-2388.976-2435.900-施工图设计文件-185203.pdf',
               'a6b13df9f177cd53c2cd7b3f587b9c27832c1da6b38ca8879b273476c7a860a7'),
    'independent': ('G351/G351-1570.950-1625.800-其他文件-185055.pdf',
                    '33adfa946573bb3c1bc92b454f6e08d90b0175db37d43e2ac362c7d46b2fc91d'),
}
BODY = '崩塌体及危岩体'
SINGLE = '单个危岩体（未指明编号）'
SITE = 'G209 K2388+976-K2389+036左侧危岩体'
DRAIN = 'protection_engineering.drainage_facility_types'
PROJECT = Path.cwd()


class OriginalEvidence(unittest.TestCase):
    save, show, body, commit = FormTests.save, FormTests.show, FormTests.body, FormTests.commit

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.paths = workspace_paths(Path(self.temp.name))
        self.paths.raw_dir.mkdir(parents=True)
        backup = PROJECT / ARCHIVE
        self.assertEqual(lib.file_hash(backup), ARCHIVE_HASH)
        self.records = {}
        with ZipFile(backup) as archive:
            for name in archive.namelist():
                if not name.endswith('/run.json'):
                    continue
                old = json.loads(archive.read(name))
                if old['processing_status'] != 'completed':
                    continue
                for doc in old['documents']:
                    for key in ('survey', 'design'):
                        if doc['source_sha256'] == PDFS[key][1]:
                            self.records[key] = {f['id']: f for f in doc['facts']}
        self.assertEqual({k: len(v) for k, v in self.records.items()}, {'survey': 627, 'design': 548})

    def document(self, key, pages):
        filename, digest = PDFS[key]
        original = PROJECT / 'data/rawPDF/01_工程原件' / filename
        self.assertEqual(lib.file_hash(original), digest)
        path = self.paths.raw_dir / original.name
        shutil.copyfile(original, path)
        self.assertEqual(lib.file_hash(path), digest)
        with fitz.open(path) as pdf:
            self.native = {n: NativePage(pdf[n - 1].get_text()) for n in pages}
        self.doc = dict(id=key, name=path.name, path=str(path), source_sha256=digest,
                        selection={'selected_pages': pages}, objects=[], facts=[])
        return self.doc

    def owner(self, oid, label, kind='slope', parent=''):
        self.doc['objects'].append(dict(id=oid, name=label, type=kind,
                                        document_id=self.doc['id'], parent_object=parent))

    def row(self, owner, code, value, unit, page, quote, *, old_id='', **options):
        if old_id:
            old = self.records[self.doc['id']][old_id]
            self.assertEqual(page, old['evidence']['physical_page'])
            self.assertIn(''.join(quote.split()), ''.join(old['evidence']['quote'].split()))
        self.assertTrue(self.native[page].matches(quote), (page, quote))
        parent = next(o['parent_object'] for o in self.doc['objects'] if o['id'] == owner)
        self.doc['facts'].append(fact(
            code, value, unit, id='manual_' + str(len(self.doc['facts'])),
            document_id=self.doc['id'], object=owner, parent_object=parent,
            evidence=[dict(physical_page=page, quote=quote, locator='原件人工核页 ' + old_id)],
            stage=options.pop('stage', 'current'), **options))

    def geometry(self, key):
        survey = key == 'survey'
        self.document(key, [16, 17] if survey else [21, 30, 39])
        self.owner('site', SITE)
        self.owner('body', BODY, 'rock', 'site')
        page = 16 if survey else 21
        self.assertTrue(self.native[page].matches('崩塌体及危岩体位于宣恩县干沟塘村处，属于中低山地貌区，长度约60m，最大坡高约28m'))
        self.row('body', 'body.length_m', '约60', 'm', page, '长度约60m', item_key=BODY,
                 old_id='f_s1_0004' if survey else 'F0108')
        self.row('site', 'slope_height_m', '最大约28', 'm', page, '最大坡高约28m',
                 old_id='f_s1_0005' if survey else 'F0109', scope_kind='whole')
        if survey:
            self.owner('single', SINGLE, 'rock', 'site')
            self.assertTrue(self.native[17].matches('表5.1-4单个危岩体稳定性计算表'))
            for raw, number, condition, conclusion, quote, remark, n, j in [
                ('天然', '1.24', 'natural', '基本稳定', '天然 24.0 23 15 1.24', '天然状态稳定性为1.24，状态为基本稳定', '0040', '0047'),
                ('饱和', '1.05', 'saturated', '欠稳定', '饱和 24.5 20 13 1.05', '根据计算得到单个危岩体饱和状态稳定性系数为1.05，状态为欠稳定', '0044', '0046'),
            ]:
                axes = dict(item_key=SINGLE, condition=raw, scenario=condition, mode='滑移式', symbol='Fs')
                self.row('single', 'stability.factor', number, '1', 17, quote, old_id='f_s1_' + n, role='computed', **axes)
                self.row('single', 'stability.conclusion', conclusion, '', 17, remark, old_id='f_s1_' + j, role='judgement', **axes)
        return self.doc

    def test_cross_reports(self):
        first = self.show(self.geometry('survey'))
        group, = first['groups']
        self.assertEqual(len(group['rows']), 6, group['gaps'])
        sid = self.commit(first)['slopes'][0]['id']
        second = self.geometry('design')
        self.assertTrue(self.native[30].matches('截水沟断面尺寸为上底宽0.8m，深0.5m，下底宽0.6m'))
        # Old F0332 substitutes preliminary values for the final ditch dimensions.
        bad = self.records['design']['F0332']['evidence']
        self.assertEqual(bad['physical_page'], 39)
        self.assertFalse(self.native[39].matches(bad['quote']))
        self.owner('drainage', 'G209 K2434+460-K2434+585左侧危岩体')
        preliminary = '截排水沟初定尺寸为上底1.15m，下底0.6m，高0.55m的梯形断面'
        final = '截水沟断面尺寸为上底1.243m，下底0.6m，高0.6m的梯形断面'
        chute = '急流槽上截面尺寸为1.15m，下截面尺寸为0.6m，高度为0.55m'
        for text in (preliminary, final, chute):
            self.row('drainage', 'design_note', text, '', 39, text, role='design', stage='design')
        self.row('drainage', DRAIN, ['截水沟'], '', 39, final, role='design', stage='design')
        preview = self.show(second)
        match, = [g for g in preview['groups'] if g['slope_id'] == sid]
        self.assertFalse(match['problem'])
        self.assertIn(('body.length_m', 'new'), [(r['field_code'], r['state']) for r in match['rows']])
        link, = [x for x in match['subject_matches'] if x['name'] == BODY]
        option, = [c for c in link['choices'] if c['label'] == BODY]
        mapping = {link['id']: {'subject_id': option['id'], 'reason': '两份原件5.1同侧同桩号同位置同范围'}}
        preview = self.show(**self.scope, resolutions=mapping)
        match, = [g for g in preview['groups'] if g['slope_id'] == sid]
        self.assertCountEqual([r['field_code'] for r in match['rows'] if r['state']=='same'],
                              ['body.length_m', 'slope_height_m'])
        drain, = [g for g in preview['groups'] if not g['slope_id']]
        self.assertEqual([r['field_code'] for r in drain['rows']], ['design_note']*3, drain['gaps'])
        self.assertTrue(drain['gaps'])
        result = self.commit(preview)
        existing, = [s for s in result['slopes'] if s['id'] == sid]
        self.assertEqual((existing['added'], existing['supported'], existing['replaced']), (0, 2, 0))
        drainage_id, = [s['id'] for s in result['slopes'] if s['id'] != sid]
        self.assertEqual(attrs.adopted_evidence(self.paths, drainage_id), [])
        self.assertEqual({r['raw_value'] for r in attrs.view(self.paths, drainage_id)['adopted_records']},
                         {preliminary, final, chute})
        reopened = self.show(second)
        self.assertFalse(self.body(reopened)['groups'])
        current = attrs.view(self.paths, sid)
        rows = current['adopted_records']
        self.assertEqual(len(rows), 6)
        self.assertNotIn('slope_length_m', [r['field_code'] for r in rows])
        height, = [r for r in rows if r['field_code'] == 'slope_height_m']
        length, = [r for r in rows if r['field_code'] == 'body.length_m']
        self.assertTrue(length['subject_id'])
        self.assertTrue(length['normalized_value']['about'])
        self.assertEqual(height['normalized_value']['stat'], '最大')
        self.assertTrue(height['normalized_value']['about'])
        for row in (height, length):
            extra, = row['supporting_sources']
            self.assertEqual([row['source']['physical_page'], extra['physical_page']], [16, 21])
            self.assertNotEqual(row['source']['source_hash'], extra['source_hash'])
        stable = [r for r in rows if r['field_code'].startswith('stability.')]
        owner, = {r['subject_id'] for r in stable}
        self.assertTrue(owner and owner != length['subject_id'])
        self.assertCountEqual([(r['fact_scope']['scenario']['code'], r['raw_value']) for r in stable],
                              [('natural','1.24'), ('natural','基本稳定'), ('saturated','1.05'), ('saturated','欠稳定')])
        frozen, = [r for r in attrs.adopted_evidence(self.paths, sid) if r['field_code']=='slope_height_m']
        # Deliberate artificial revision: the two PDFs do not attest the new value.
        edited = attrs.save_adopted(self.paths, dict(
            actor='隔离验收', reason='模拟手工修订，非工程结论', confirmed=True, slope_id=sid,
            version=current['version'], record_id=height['record_id'], record_revision=height['revision'],
            field_code='slope_height_m', raw_value='最大约29', unit='m', fact_scope=height['fact_scope'],
            source={'kind':'manual', 'basis':'仅作修订测试'}))['record']
        self.assertEqual(edited['source']['kind'], 'manual')
        self.assertFalse(edited.get('supporting_sources'))
        self.assertFalse(edited.get('candidate_reference'))
        self.assertTrue(attrs.validate_frozen(self.paths, frozen))
        self.assertEqual(frozen['value'], '最大约28')
        self.assertEqual(edited['revision'], height['revision']+1)
        change, = [e['changes'] for e in edited['changes'] if 'raw_value' in e['changes']]
        self.assertEqual(change['raw_value'], {'before':'最大约28', 'after':'最大约29'})
        self.assertEqual(change['source']['before']['physical_page'], 16)
        self.assertEqual(change['source']['after']['kind'], 'manual')
        self.assertEqual(change['supporting_sources']['before'][0]['physical_page'], 21)
        self.assertFalse(change['supporting_sources']['after'])
        later = self.show(second)
        match, = [g for g in later['groups'] if g['slope_id'] == sid]
        changed, = [r for r in match['rows'] if r['field_code']=='slope_height_m']
        self.assertEqual(changed['state'], 'conflict')
        self.assertFalse(self.body(later)['groups'])

    def test_merged_design_quote_does_not_pass_source_check(self):
        doc = self.document('design', [39])
        self.owner('drainage', 'G209 K2434+460-K2434+585左侧危岩体')
        original = self.records['design']['F0332']
        doc['facts'].append(fact(
            'design_note', original['value'], id='F0332', document_id='design', object='drainage',
            parent_object='', stage='design', role='design', evidence=[original['evidence']]))
        view = self.show(doc)
        group, = view['groups']
        self.assertFalse(group['rows'])
        self.assertFalse(self.body(view)['groups'])
        rejected, = group['gaps']
        self.assertIn('引句', rejected['reason'])

    def test_observed_flag_is_not_proof_of_current_slope_geometry_or_existing_drainage(self):
        # Deliberately wrong model labels. Keep actual current facts from a design PDF
        # while refusing the same nouns or values in an incompatible printed context.
        doc = self.document('design', [21, 23, 29, 39])
        self.owner('body', SITE)
        self.owner('length', 'G209 K2397+685-K2397+760右侧危岩体')
        self.owner('mixed', 'G209 K2402+458-K2402+500右侧危岩体')
        self.owner('plan', 'G209 K2434+460-K2434+585左侧危岩体')
        self.row('body', 'slope_length_m', '约60', 'm', 21,
                 '崩塌体及危岩体位于宣恩县干沟塘村处，属于中低山地貌区，长度约60m，最大坡高约28m', scope_kind='whole')
        self.row('length', 'slope_length_m', '约75', 'm', 23,
                 'K2397+685-K2397+760右侧危岩体边坡属于中低山地貌区，边坡长度约75m，高约30m', scope_kind='whole')
        mixed = '原边坡位于坡腰位置有截水沟，现在在两侧设置急流槽进行跌水。'
        self.assertFalse(self.native[29].matches(self.records['design']['F0196']['evidence']['quote']))
        self.row('mixed', DRAIN, ['截水沟'], '', 29, mixed, scope_kind='whole')
        self.row('mixed', DRAIN, ['截水沟', '跌水与急流槽'], '', 29, mixed, scope_kind='whole')
        self.row('plan', DRAIN, ['截水沟'], '', 39,
                 '3）排水设施在边坡坡顶设置梯形截水沟，边坡两侧设置急流槽进行跌水。'
                 '截水沟采用M7.5浆砌片石，截水沟断面尺寸为上底1.243m，下底0.6m，高0.6m的梯形断面。', scope_kind='whole')
        view = self.show(doc)
        self.assertEqual(len(view['groups']), 4)
        for prefix, code, rejected in [('K2388', None, 1), ('K2397', 'slope_length_m', 0),
                                       ('K2402', DRAIN, 1), ('K2434', None, 1)]:
            group, = [g for g in view['groups'] if prefix in g['name']]
            with self.subTest(prefix=prefix):
                self.assertEqual(len(group['gaps']), rejected, group['gaps'])
                self.assertEqual([(r['field_code'], r['state']) for r in group['rows']],
                                 [(code, 'new')] if code else [])
        adopted = self.commit(view)
        self.assertEqual(len(adopted['slopes']), 2)
        results = [r for slope in adopted['slopes'] for r in attrs.adopted_evidence(self.paths, slope['id'])]
        self.assertEqual({r['field_code']: r['value'] for r in results}, {'slope_length_m':'约75', DRAIN:['截水沟']})

    def test_g359_existing_slope_and_design_on_same_page(self):
        doc = self.document('drawing', [4])
        self.owner('real', 'G359 K449+200-K449+420路堑边坡')
        self.row('real','slope_gradient','约20～35','°',4,'自然坡度约20～35°',scope='自然坡')
        self.row('real','slope_gradient','约35-45','°',4,'山坡被开挖形成边坡，边坡坡度约35°-45°',scope='开挖边坡')
        plan = '部分边坡不稳定区域采用插打松木桩加固边坡'
        self.row('real','design_note',plan,'',4,plan,role='design',stage='design')
        preview = self.show(doc)
        group, = preview['groups']
        self.assertEqual(len(group['rows']), 3, group['gaps'])
        sid = self.commit(preview)['slopes'][0]['id']
        self.assertEqual(len(attrs.view(self.paths,sid)['adopted_records']),3)
        self.assertCountEqual([(r['field_code'],r['value'],r['fact_scope']['subject']['part_raw'])
                               for r in attrs.adopted_evidence(self.paths,sid)],
                              [('slope_gradient','约20～35','自然坡'), ('slope_gradient','约35-45','开挖边坡')])

    def test_design_only_has_no_real_worksite(self):
        # Use the real construction requirement but explicitly simulate a proposed-only object.
        doc = self.document('drawing', [4])
        self.owner('proposed', '拟建边坡（人工反例）', kind='proposed_slope')
        plan = '部分边坡不稳定区域采用插打松木桩加固边坡'
        self.row('proposed','design_note',plan,'',4,plan,role='design',stage='design')
        preview = self.show(doc)
        self.assertEqual(preview['groups'], [])
        self.assertFalse(self.body(preview)['groups'])
        self.assertFalse(lib.catalog(self.paths)['slopes'])

    def test_g347_partial_then_full_then_renamed(self):
        # Real saved 81-page model run. No changes to any objects, facts or citations.
        run = json.loads((PROJECT/'output/demo/agent-recognition/runs/agent-20261214-221916-e23797e3/run.json').read_text('utf8'))
        self.assertEqual(run['processing_status'],'completed')
        doc, = run['documents']
        self.assertEqual(doc['source_sha256'],'640d9987cf42ec29b6f7c43f4619f9c20af993aced4a332e017d65cf0f02f650')
        self.assertEqual(len(doc['selection']['selected_pages']),81)
        source = (PROJECT/doc['path']).resolve()
        self.assertTrue(source.is_relative_to((PROJECT/'data/rawPDF').resolve()))
        path = self.paths.raw_dir / source.name
        shutil.copyfile(source, path)
        ref = source_catalog.register(self.paths.root,path)
        self.assertEqual(doc['source_sha256'],ref['source_sha256'])
        doc.update(path=ref['relative_path'],source_document_id=ref['source_document_id'])
        first = self.show(doc)
        self.assertEqual(len(first['groups']),8)
        choose = {g['id'] for g in first['groups'] if any(k in g['name'] for k in ('1361+560','1367+630'))}
        selection = [s for s in self.body(first)['groups'] if s['id'] in choose]
        self.assertEqual(len(selection),2)
        selected = self.commit(first,selection)
        seeded = {s['id'] for s in selected['slopes']}
        self.assertEqual(len(seeded),2)
        self.assertEqual(sum(item['added'] for item in selected['slopes']), 74)
        self.assertEqual(len(lib.catalog(self.paths)['slopes']),2)
        later = self.show(doc)
        linked = {g['slope_id'] for g in later['groups'] if g['slope_id']}
        self.assertEqual(linked,seeded)
        self.assertEqual(len(later['groups']),8)
        ambiguous = [g for g in later['groups'] if g['problem']]
        if ambiguous:
            candidate, = ambiguous
            self.assertIn('1367+585',candidate['name'])
            self.assertFalse(candidate['slope_id'])
            self.assertNotIn(candidate['id'],[g['id'] for g in self.body(later)['groups']])
            later = self.show(**self.scope,targets={candidate['id']:{
                'slope_id':'@new','reason':'5.5挡墙下沉与5.6崩塌的桩号重叠10m，原件分别列项'}})
        self.assertEqual(len(self.body(later)['groups']),6,
                         [(g['name'],g['problem'],len(g['rows'])) for g in later['groups']])
        added = self.commit(later)
        self.assertEqual(len(added['slopes']),6)
        self.assertEqual(sum(item['added'] for item in added['slopes']), 157)
        ids = seeded | {s['id'] for s in added['slopes']}
        self.assertEqual(len(ids),8)
        def state():
            return {sid: [(r['record_id'],r['revision'],len(r.get('supporting_sources',[])))
                          for r in attrs.view(self.paths,sid)['adopted_records']] for sid in ids}
        previous = state()
        self.assertEqual(sum(map(len,previous.values())),sum(s['added'] for s in selected['slopes']+added['slopes']))
        # A second path and new document registration must not manufacture a new citation.
        renamed = path.with_name('更名试验.pdf')
        shutil.copyfile(path,renamed)
        second_ref = source_catalog.register(self.paths.root,renamed)
        self.assertNotEqual(ref['source_document_id'],second_ref['source_document_id'])
        self.assertEqual(ref['source_sha256'],second_ref['source_sha256'])
        again = self.show({**doc,'name':renamed.name,'path':second_ref['relative_path'],
                           'source_document_id':second_ref['source_document_id']})
        unmatched = [g for g in again['groups'] if not g['slope_id']]
        if unmatched:
            candidate, = unmatched
            self.assertIn('1367+585',candidate['name'])
            self.assertTrue(candidate['problem'])
            self.assertNotIn(candidate['id'],[g['id'] for g in self.body(again)['groups']])
            original, = [s for s in added['slopes'] if '1367+585' in s['name']]
            again = self.show(**self.scope,targets={candidate['id']:{
                'slope_id':original['id'],'reason':'原文件同指纹，5.5同页同位置挡墙下沉，未注明侧别'}})
        self.assertEqual({g['slope_id'] for g in again['groups']},ids)
        self.assertFalse(any(g['problem'] for g in again['groups']))
        self.assertEqual(sum(r['state']=='attached' for g in again['groups'] for r in g['rows']), 231)
        self.assertFalse(self.body(again)['groups'],
                         [(g['name'],[(r['field_code'],r['state']) for r in g['rows']
                                      if r['state'] in ('new','same')][:4]) for g in again['groups']])
        self.assertEqual(state(),previous)
        self.assertEqual(len(lib.catalog(self.paths)['slopes']),8)

    def test_independent_measurements(self):
        doc = self.document('independent', [15])
        for i, (start, end, length, height, gradient) in enumerate([
                ('120', '180', 60, '约26', '58.6'), ('410', '470', 50, '约30', '约50')]):
            oid = 'open' + str(i)
            self.owner(oid, f'G351 K1576+{start}-K1576+{end}左侧崩塌')
            quote = f'K1576+{start}~K1576+{end}崩塌位于公路左侧，影响里程长度{length}m，开挖边坡高{height}m，坡度{gradient}°'
            self.assertTrue(self.native[15].matches(quote))
            self.row(oid, 'disaster_history.affected_length_m', length, 'm', 15, f'影响里程长度{length}m')
            self.row(oid, 'slope_height_m', height, 'm', 15, f'开挖边坡高{height}m')
            self.row(oid, 'slope_gradient', gradient, '°', 15, f'坡度{gradient}°')
        self.row('open1', 'slope_length_m', 50, 'm', 15,
                 '崩塌位于公路左侧，影响里程长度50m，开挖边坡高约30m', scope_kind='whole')
        view = self.show(doc)
        self.assertEqual(sum(len(g['gaps']) for g in view['groups']), 1)
        self.assertEqual([len(g['rows']) for g in view['groups']], [3, 3], [g['gaps'] for g in view['groups']])
        result = self.commit(view)
        self.assertEqual(len(result['slopes']), 2)
        tuples = set()
        for slope in result['slopes']:
            records = attrs.view(self.paths, slope['id'])['adopted_records']
            values = {r['field_code']:r['raw_value'] for r in records}
            self.assertNotIn('slope_length_m', values)
            tuples.add((values['disaster_history.affected_length_m'], values['slope_height_m'], values['slope_gradient']))
        self.assertEqual(tuples, {(60,'约26','58.6'),(50,'约30','约50')})


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('Supply the read-only source repository as the sole argument')
    PROJECT = Path(sys.argv.pop()).resolve(strict=True)
    unittest.main(defaultTest='OriginalEvidence', verbosity=2)
