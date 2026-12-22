"""Dossier assignment is explicit even where two surveys cover identical chainages."""
import unittest

from slopekg.assessment.analysis_sources import SourceBook
from slopekg.library import slope_attributes as attrs, slope_library as lib
from tests import test_slope_form as forms
from tests.test_slope_form import assign, fact, position


class ReviewIdentityTests(unittest.TestCase):
    setUp = forms.FormTests.setUp
    make, save, show = forms.FormTests.make, forms.FormTests.save, forms.FormTests.show
    body, commit = forms.FormTests.body, forms.FormTests.commit

    def document(self, name, field, number, namespace=''):
        measurement = (fact('slope_height_m',35,'m') if field=='height' else fact('slope_length_m',67,'m'))
        code = fact('slope_code',number, namespace=namespace)
        return self.make(name,{name:position()+[code,measurement]})

    def pair(self):
        return self.document('upper','height','register BP-001'), self.document('lower','length','register BP-002')

    def test_combined_code_without_namespace_keeps_each_worksite_separate(self):
        preview = self.show(*self.pair())
        upper,lower = preview['groups']
        self.assertIn('BP-001',upper['worksites'][0]['number'])
        self.assertIn('BP-002',lower['worksites'][0]['number'])
        self.assertEqual([g['name'] for g in preview['groups']],['upper','lower'])
        a,b = self.commit(preview)['slopes']
        self.assertNotEqual(a['id'],b['id'])
        for slope,expected in [(a,35),(b,67)]:
            entry, = attrs.adopted_evidence(self.paths,slope['id'])
            self.assertEqual(entry['value'],expected)
            self.assertEqual(len(lib.detail(self.paths,slope_id=slope['id'])['sources']),1)

    def test_registered_number_can_link_in_batch_and_on_duplicate_reading(self):
        a = self.document('survey','height','BP-01','road A')
        b = self.document('design','length','BP-01','road A')
        view = self.show(a,b)
        merged, = view['groups']
        self.assertEqual(len(merged['worksites']),2)
        self.assertEqual(len(merged['rows']),2)
        slope, = self.commit(view)['slopes']
        again = self.show(self.document('repeat','height','BP-01','road A'))
        self.assertEqual(again['groups'][0]['slope_id'],slope['id'])
        self.assertEqual(again['groups'][0]['rows'][0]['state'],'same')
        for serial,namespace in [('BP-02','road A'),('BP-01','road B')]:
            group, = self.show(self.document(namespace,'length',serial,namespace))['groups']
            self.assertFalse(group['slope_id'])
            self.assertFalse(group['match'])

    def test_unselected_source_does_not_enter_dossier_or_analysis_after_join(self):
        view = self.show(*self.pair())
        master,other = view['groups']
        join = assign(self,view,'@source:'+master['id'],1)
        group, = join['groups']
        self.assertEqual([x['name'] for x in group['worksites']],['upper','lower'])
        row, = [r for r in group['rows'] if r['field_code']=='slope_height_m']
        slope, = self.commit(join,[{'id':group['id'],'accept':[row['id']]}])['slopes']
        detail = lib.detail(self.paths,slope_id=slope['id'])
        self.assertEqual([s['label'] for s in detail['sources']],['upper'])
        self.assertEqual(len(SourceBook(self.paths,slope['id']).context()['documents']),1)
        again = self.show(run_id=self.scope['run_id'],route='document')
        pending, = [g for g in again['groups'] if g['id']==other['id']]
        self.assertFalse(pending['slope_id'])
        self.assertEqual(pending['rows'][0]['state'],'new')

    def test_self_foreign_cycle_and_missing_reason_cannot_join_sources(self):
        view=self.show(*self.pair())
        scope=self.scope.copy()
        a,b=(g['id'] for g in view['groups'])
        def target(gid):
            return {'slope_id':'@source:'+gid,'reason':'共同来源'}
        for choices in [{a:target(a)}, {a:target('missing')}, {a:target(b),b:target(a)},
                        {a:{**target(b),'reason':' '}}]:
            with self.subTest(choices=choices), self.assertRaises(ValueError):
                self.show(**scope,targets=choices)
        self.assertFalse(lib.catalog(self.paths)['slopes'])

    def test_skipping_first_source_does_not_transfer_its_name_or_number(self):
        view=self.show(self.document('upper','height','BP-01','register'),
                       self.document('lower','length','register BP-002'))
        join=assign(self,view,'@source:'+view['groups'][0]['id'],1)
        group,=join['groups']
        row,=[r for r in group['rows'] if r['field_code']=='slope_length_m']
        self.assertEqual(row['snapshot_ids'],[group['worksites'][1]['snapshot_id']])
        slope,=self.commit(join,[{'id':group['id'],'accept':[row['id']]}])['slopes']
        self.assertEqual(slope['name'],'lower')
        detail=lib.detail(self.paths,slope_id=slope['id'])
        self.assertNotIn('external_id',detail['identity']['attributes'])
        self.assertEqual([s['label'] for s in detail['sources']],['lower'])
