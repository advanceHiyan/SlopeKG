"""Synthetic source PDFs and temporary dossiers only, no model or HTTP calls."""
import unittest

from slopekg.library import slope_attributes as attrs, slope_library as lib, deletion
from tests import test_slope_form as fixtures
from tests.test_slope_form import SITE, NEXT, fact


class ArchiveFactGroups(unittest.TestCase):
    setUp = fixtures.FormTests.setUp
    make = fixtures.FormTests.make
    save = fixtures.FormTests.save
    show = fixtures.FormTests.show
    body = fixtures.FormTests.body
    commit = fixtures.FormTests.commit

    def test_two_calculation_units_and_repeat(self):
        def calculation(unit, value):
            return fact('stability.factor',value,item_key='mode1',mode='mode1',role='computed',
                        calculation_unit=unit,quote=f'{unit} F={value}',scope_kind='whole')
        page = self.make(sites={SITE:[calculation('A-A',1.2), calculation('B-B',1.3)]})
        view = self.show(page)
        self.assertEqual(view['groups'][0]['gaps'],[])
        slope = self.commit(view)['slopes'][0]['id']
        cells = attrs.view(self.paths,slope)['adopted_records']
        self.assertEqual({r['fact_scope']['calculation_unit'] for r in cells},{'A-A','B-B'})
        self.assertEqual(len({r['position_key'] for r in cells}),2)
        again = self.show(**self.scope)
        self.assertEqual([r['state'] for r in again['groups'][0]['rows']],['attached','attached'])

    def group(self, ids=None, quote='L1 + L2 mode II'):
        return self.make(sites={SITE:[
            fact('plane.dip_deg',33,'deg',child='L1',kind='plane',item_key='L1',scope='L1'),
            fact('plane.dip_deg',76,'deg',child='L2',kind='plane',item_key='L2',scope='L2'),
            fact('conclusion',quote,role='judgement',scope_kind='whole',mode='II',
                 related_subjects=ids or ['source_slope0_L2','source_slope0_L1'])],
            NEXT:[fact('plane.dip_deg',40,'deg',child='L3',kind='plane',item_key='L3',scope='L3')]})

    def adopted_group(self):
        view = self.show(self.group())
        self.assertFalse([gap for g in view['groups'] for gap in g['gaps']])
        slopes = self.commit(view)['slopes']
        archives = [attrs.view(self.paths,s['id']) for s in slopes]
        return sorted(archives,key=lambda d:-len(d['adopted_records']))

    def withdraw(self, archive, row):
        return attrs.amend(self.paths,dict(operation='withdraw',confirmed=True,actor='test',reason='test',
            version=archive['version'],slope_id=archive['slope_id'],record_id=row['record_id'],
            record_revision=row['revision']))

    def test_remap_and_withdrawal(self):
        archive,_ = self.adopted_group()
        sid = archive['slope_id']
        anchor, = [r for r in archive['adopted_records'] if r['field_code']=='conclusion']
        members = [r for r in archive['adopted_records'] if r['field_code']=='plane.dip_deg']
        self.assertEqual(anchor['fact_scope']['related_subjects'],sorted(r['subject_id'] for r in members))
        frozen, = [r for r in attrs.adopted_evidence(self.paths,sid) if r['field_code']=='conclusion']
        self.withdraw(archive,members[0])
        self.assertTrue(attrs.validate_frozen(self.paths,frozen))
        current = attrs.view(self.paths,sid)
        anchor, = [r for r in current['adopted_records'] if r['field_code']=='conclusion']
        self.assertEqual(anchor['missing_related_subjects'],[members[0]['subject_id']])
        self.withdraw(current,anchor)
        with lib.database(self.paths) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM fact_subject_links').fetchone()[0],0)

    def test_cross_slope_members(self):
        view = self.show(self.group(['source_slope0_L1','source_slope1_L3'],'L1 + L3 mode II'))
        self.assertTrue(any('组合成员' in str(g['gaps']) for g in view['groups']),view)

    def test_shared_caption_need_not_repeat_every_member_label(self):
        view = self.show(self.group(quote='Both joints interact in the second scenario'))
        self.assertFalse([gap for group in view['groups'] for gap in group['gaps']])
        slopes = self.commit(view)['slopes']
        records = [r for site in slopes for r in attrs.view(self.paths,site['id'])['adopted_records']]
        anchor, = [r for r in records if r['field_code']=='conclusion']
        self.assertEqual(len(anchor['fact_scope']['related_subjects']),2)
        self.assertEqual(anchor['source']['references'][0]['quote'],'Both joints interact in the second scenario')

    def test_site_report(self):
        a,b = self.adopted_group()
        ids = [r['subject_id'] for r in a['adopted_records'] if r['subject_id']]
        scope = dict(related_subjects=ids,role='observed',stage='current')
        report = dict(version=a['version'],part='整坡',observer='test',observed_at='2025-01-01',
                      description='L1 + L2 observed',fact_scope=scope)
        with self.assertRaisesRegex(ValueError,'本坡'):
            attrs.submit_report(self.paths,a['slope_id'],dict(report,fact_scope=dict(scope,
                related_subjects=[ids[0],b['subjects'][0]['id']])))
        pending = attrs.submit_report(self.paths,a['slope_id'],report)
        saved = attrs.handle_report(self.paths,dict(slope_id=a['slope_id'],version=pending['version'],
            decision='adopt',confirmed=True,record_id=pending['record']['record_id'],record_revision=1,
            actor='reviewer',reason='confirmed'))
        self.assertEqual(saved['record']['fact_scope']['related_subjects'],sorted(ids))

    def test_manual_entry_removes_entire_group_with_history(self):
        a,_ = self.adopted_group()
        ids = [r['subject_id'] for r in a['adopted_records'] if r['subject_id']]
        scope = dict(subject={'part_raw':'整坡'},related_subjects=ids,role='observed',stage='current',
                     calculation_unit='B-B')
        entry = dict(slope_id=a['slope_id'],version=a['version'],actor='tester',reason='notes',confirmed=True,
            field_code='remarks',raw_value='B-B L1 + L2',fact_scope=scope,
            source=dict(kind='field_observation',observer='tester',observed_at='2025-01-01',
                        original_description='乙剖面两组结构面联合观测'))
        with self.assertRaisesRegex(ValueError,'计算单元'):
            attrs.save_adopted(self.paths,dict(entry,fact_scope=dict(scope,calculation_unit=['B-B'])))
        saved = attrs.save_adopted(self.paths,entry)
        rid = saved['record']['record_id']
        scope.pop('related_subjects')
        changed = attrs.save_adopted(self.paths,dict(entry,record_id=rid,record_revision=1,version=saved['version']))
        self.assertNotIn('related_subjects',changed['record']['fact_scope'])
        self.assertEqual(changed['record']['changes'][0]['changes']['fact_scope']['before']['related_subjects'],sorted(ids))
        with lib.database(self.paths) as db:
            self.assertFalse(db.execute('SELECT 1 FROM fact_subject_links WHERE record_id=?',(rid,)).fetchone())

    def remove(self, target, n):
        plan = deletion.preview(self.paths,target)
        self.assertTrue(plan['allowed'],plan['blockers'])
        self.assertEqual(sum(r['table']=='fact_subject_links' for r in plan['rows']),n)
        result = deletion.execute(self.paths,dict(target=target,revision=plan['revision']))
        self.assertEqual(result['status'],'complete')

    def test_remove_anchor_and_keep_members(self):
        a,_ = self.adopted_group()
        anchor, = [r for r in a['adopted_records'] if r['field_code']=='conclusion']
        self.remove(deletion.ref('attribute',anchor['record_id']),2)
        self.assertEqual(len(attrs.adopted_evidence(self.paths,a['slope_id'])),2)
        with lib.database(self.paths) as db:
            self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())
            self.assertEqual(db.execute('SELECT count(*) FROM fact_subject_links').fetchone()[0],0)

    def test_remove_slope_preserves_neighbor(self):
        a,b = self.adopted_group()
        self.remove(deletion.ref('slope',a['slope_id']),2)
        self.assertEqual(len(attrs.adopted_evidence(self.paths,b['slope_id'])),1)
        with lib.database(self.paths) as db:
            self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())
            self.assertEqual(db.execute('SELECT count(*) FROM fact_subject_links').fetchone()[0],0)
