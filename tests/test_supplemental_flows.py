"""Supplementary matrix A/B/C/D/I. Synthetic records and PDFs in disposable SQLite stores."""
from pathlib import Path
import unittest

from slopekg.assessment.evidence_binding import exact_measurement
from slopekg.library import deletion, slope_attributes as attrs, slope_library as lib
from tests import test_slope_map as maps, test_subject_dossiers as fixture
from tests.test_slope_form import SITE, NEXT, fact


class SupplementalFlows(unittest.TestCase):
    base = fixture.SubjectDossierTests
    setUp = base.setUp
    audit, empty, field = base.audit, base.empty, base.field
    make, save, show, body, commit = base.make, base.save, base.show, base.body, base.commit
    record, get = maps.MapTests.record, maps.MapTests.get

    def test_a_qualified_quantities_round_trip_to_trial_boundary(self):
        sid = self.empty()
        examples = [
            ('slope_height_m', '最大约28', 'm', {'stat':'最大','about':True,'value':'28'}),
            ('slope_height_m', '≥28', 'm', {'op':'>=','value':'28'}),
            ('slope_height_m', '25～31', 'm', {'range':['25','31']}),
            ('slope_gradient', '1∶0.75', '坡比', {'ratio':['1','0.75']}),
            ('plane.direction_deg', '350°～10°', '°', {'range':['350','10']}),
        ]
        for i,(code,raw,unit,norm) in enumerate(examples):
            with self.subTest(code=code,raw=raw):
                key={'item_key':'结构面J1'} if code.startswith('plane.') else {}
                item=self.field(sid,code,raw,unit=unit,fact_scope={'subject':{'part_raw':f'断面{i}'}},**key)
                row=next(r for r in attrs.view(self.paths,sid)['adopted_records'] if r['record_id']==item['record_id'])
                self.assertEqual((row['raw_value'],row['normalized_value']),(raw,dict(norm,unit=unit)))
                self.assertIsNone(exact_measurement(row))
        exact=self.field(sid,'slope_height_m',2800,unit='cm')
        self.assertEqual(exact_measurement(exact),(28,'m'))

    def test_b_project_and_drill_coordinates_cannot_make_an_endpoint(self):
        for basis in ['项目中心坐标', '钻孔 ZK1', '导线控制点 A', '边坡起点',
                      '钻孔 ZK1 WGS84 109, 31；边坡起点', '边坡起点 WGS84 110.1, 31.1；钻孔 ZK1']:
            with self.subTest(origin=basis):
                sid=self.empty(basis)
                for field,value in [('x_or_longitude',110.1),('y_or_latitude',31.2),('crs','WGS84')]:
                    self.record(sid,'start_coordinate.'+field,value,
                                source={'kind':'manual','basis':basis+' WGS84 110.1, 31.2'})
                    result=next(r for r in self.get() if r['id']==sid)
                    if basis.endswith('边坡起点') and field=='crs':
                        self.assertEqual(result['points'],[{'kind':'start','lng':110.1,'lat':31.2,'crs':'WGS84'}])
                    else:
                        self.assertFalse(result['points'])

    def test_c_same_crack_report_reject_adopt_and_replace_require_confirmation(self):
        sid=self.empty()
        date='2026-05-03'
        self.field(sid,'remarks','裂缝待调查')
        def submit(field,value):
            return attrs.submit_report(self.paths,sid,self.audit(sid, field_code='cracks.items.'+field+'_mm',
                raw_value=value,unit='cm',item_key='裂缝1',part='路肩',observed_at=date,observer='现场甲',
                description=f'路肩裂缝 {value} cm',decision='adopt',confirmed=True))['record']
        def handle(report,decision,**extra):
            return attrs.handle_report(self.paths,self.audit(sid,decision=decision,
                record_id=report['record_id'],record_revision=report['revision'],**extra))
        width=submit('width','5～20')
        rejected=submit('offset','最大18')
        self.assertEqual(width['status'],'pending')
        self.assertEqual([r['field_code'] for r in attrs.adopted_evidence(self.paths,sid)],['remarks'])
        with self.assertRaises(ValueError):
            handle(width,'adopt',confirmed=False)
        handle(rejected,'reject')
        accepted=handle(width,'adopt')['record']
        self.assertEqual(accepted['normalized_value'],{'unit':'mm','range':['50','200']})
        self.assertEqual(accepted['source']['observer'],'现场甲')
        offset=handle(submit('offset','最大20'),'adopt')['record']
        self.assertEqual(offset['normalized_value'],{'unit':'mm','stat':'最大','value':'200'})
        self.assertEqual(accepted['subject_id'],offset['subject_id'])
        changed=submit('width','5～21')
        self.assertEqual(changed['current_record_id'],accepted['record_id'])
        for override in ({},{'replace_record_id':accepted['record_id'],'replace_revision':0},
                         {'replace_record_id':offset['record_id'],'replace_revision':1}):
            with self.assertRaises(attrs.AttributeConflict):
                handle(changed,'adopt',**override)
        updated=handle(changed,'adopt',replace_record_id=accepted['record_id'],replace_revision=accepted['revision'])
        self.assertEqual(len(updated['adopted_records']),3)
        self.assertEqual(updated['record']['record_id'],accepted['record_id'])
        self.assertEqual(updated['record']['changes'][0]['changes']['raw_value']['before'],'5～20')
        self.assertEqual(updated['record']['raw_value'],'5～21')
        for record in (width,changed,accepted):
            self.assertFalse(deletion.preview(self.paths,deletion.ref('attribute',record['record_id']))['allowed'])

    def test_d_wall_and_road_negation_do_not_hide_local_observations(self):
        sid=self.empty()
        self.field(sid,'cracks.exists',False,fact_scope={'subject':{'part_raw':'其他路面'}})
        self.field(sid,'cracks.items.width_mm','5～20',unit='cm',item_key='墙后路肩')
        wall=self.field(sid,'facility_dimensions','3～5',unit='m',item_key='挡墙',
                        fact_scope={'measure_kind':'墙高'})
        self.field(sid,'facility_damages.items.severity','墙身完整，局部外鼓',item_key='挡墙')
        self.field(sid,'deformation_signs','墙段沉降长度30 m',fact_scope={'subject':{'part_raw':'挡墙'}},
                   subject_id=wall['subject_id'])
        with self.assertRaises(attrs.AttributeConflict):
            self.field(sid,'facility_damages.exists',False,fact_scope={'subject':{'part_raw':'整坡'}})
        rows={r['field_code']:r for r in attrs.view(self.paths,sid)['adopted_records']}
        self.assertEqual(rows['facility_damages.items.severity']['subject_id'],wall['subject_id'])
        self.assertEqual(rows['facility_dimensions']['normalized_value'],{'range':['3','5'],'unit':'m'})
        self.assertNotIn('facility_function',rows)
        self.assertNotIn('overall_slope_deformation_severity',rows)
        self.assertEqual(len(rows),5)

    def test_i_two_slopes_share_one_pdf_and_a_stale_plan_cannot_erase_new_manual_data(self):
        sites={SITE:[fact('slope_height_m',21,'m')],NEXT:[fact('slope_height_m',35,'m')]}
        doc=self.make('shared',sites)
        ids=self.commit(self.show(doc))['slopes']
        first,second=(r['id'] for r in ids)
        plan=deletion.preview(self.paths,deletion.ref('slope',first))
        self.assertTrue(plan['allowed'],plan.get('blockers'))
        self.commit(self.show(self.make('supporting',sites)))
        manual=self.field(first,'remarks','保留的人工备注')
        with self.assertRaisesRegex(ValueError,'变化'):
            deletion.execute(self.paths,{'target':deletion.ref('slope',first),'revision':plan['revision']})
        values=attrs.view(self.paths,first)['adopted_records']
        self.assertIn(manual['record_id'],[r['record_id'] for r in values])
        removed=deletion.ref('slope',second)
        deletion.execute(self.paths,{'target':removed,'revision':deletion.preview(self.paths,removed)['revision']})
        self.assertEqual(values,attrs.view(self.paths,first)['adopted_records'])
        height=next(r for r in values if r['field_code']=='slope_height_m')
        self.assertEqual(len(height['supporting_sources']),1)
        self.assertFalse(deletion.preview(self.paths,deletion.ref('source',height['source']['snapshot_id']))['allowed'])
        self.assertEqual(lib.file_hash(Path(doc['path'])),doc['source_sha256'])
        with lib.database(self.paths) as db:
            self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0],'ok')
