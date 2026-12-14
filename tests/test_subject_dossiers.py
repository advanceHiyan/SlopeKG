"""Exercise v2 storage on synthetic PDFs and an empty local dossier only."""
import json
import sqlite3
from tempfile import TemporaryDirectory
from pathlib import Path

from scripts import check_dossier_migration as migration
import unittest

from slopekg.library import attribute_contract as definitions, deletion
from slopekg.library import slope_attributes as attrs, slope_identity as identity, slope_library as lib
from tests import test_slope_form as form_fixture
from tests.test_slope_form import SITE, fact


class SubjectDossierTests(unittest.TestCase):
    setUp = form_fixture.FormTests.setUp
    make = form_fixture.FormTests.make
    save = form_fixture.FormTests.save
    show = form_fixture.FormTests.show
    body = form_fixture.FormTests.body
    commit = form_fixture.FormTests.commit
    start = form_fixture.FormTests.start

    def audit(self, sid, **changes):
        return {'actor':'测试人员','reason':'独立核对原件','confirmed':True,'slope_id':sid,
                'version':attrs.view(self.paths,sid)['version'],**changes}

    def empty(self, name='测试边坡'):
        return identity.create(self.paths,{'actor':'测试人员','reason':'核对位置','confirmed':True,
                                          'attributes':{},'name':name})['slope_id']

    def field(self,sid,code,value,**extra):
        return attrs.save_adopted(self.paths,self.audit(sid,field_code=code,raw_value=value,
                                 source={'kind':'manual','basis':'复核现场填报'},**extra))['record']

    def test_renamed_and_moved_manual_object_cannot_capture_an_unrelated_label(self):
        sid=self.empty()
        first=self.field(sid,'body.length_m','20m',item_key='W1')
        attrs.amend(self.paths,self.audit(sid,operation='update_subject',
                    subject_id=first['subject_id'],subject_revision=1,label='W2'))
        other=self.field(sid,'body.height_m','8m',item_key='W1')
        self.assertNotEqual(first['subject_id'],other['subject_id'])
        fixed=self.field(sid,'body.height_m','7m',item_key='W2')
        self.assertEqual(fixed['subject_id'],first['subject_id'])
        with self.assertRaisesRegex(ValueError,'同名'):
            attrs.amend(self.paths,self.audit(sid,operation='update_subject',
                        subject_id=other['subject_id'],subject_revision=1,label='W2'))
        attrs.amend(self.paths,self.audit(sid,operation='update_subject',
                    subject_id=first['subject_id'],subject_revision=2,parent_id=other['subject_id']))
        root=self.field(sid,'body.height_m','6m',item_key='W2')
        self.assertNotEqual(first['subject_id'],root['subject_id'])
        subjects={s['id']:s['display_path'] for s in attrs.view(self.paths,sid)['subjects']}
        self.assertEqual(subjects[first['subject_id']],'W1 / W2')
        self.assertEqual(subjects[root['subject_id']],'W2')

    def test_human_citation_and_field_record_never_promote_designed_slope_angle(self):
        import fitz
        from slopekg.assessment import evidence_binding
        doc=self.make('design')
        note='原设计坡度40°，实际坡度35°'
        with fitz.open(doc['path']) as pdf:
            pdf[0].insert_text((30,190),note+'，最大坡高约27米',fontname='china-s')
            pdf.saveIncr()
        doc['source_sha256']=lib.file_hash(Path(doc['path']))
        sid=self.commit(self.show(doc))['slopes'][0]['id']
        src=attrs.view(self.paths,sid)['adopted_records'][0]['source']
        excerpt={k:src[k] for k in ('kind','source_hash','binding_id','snapshot_id')}
        excerpt.update(physical_page=1,quote=note)
        observation=dict(kind='field_observation',observer='甲',observed_at='2025-01-01',
                         original_description=note)
        scope={'subject':{'part_raw':'整坡'},'stage':'current','role':'observed'}
        def write(value,source,code='slope_gradient',unit='°'):
            return attrs.save_adopted(self.paths,self.audit(sid,field_code=code,raw_value=value,
                                      unit=unit,source=source,fact_scope=scope))
        for source in (excerpt,observation):
            with self.subTest(source=source),self.assertRaisesRegex(ValueError,'design_note'):
                write(40,source)
        with self.assertRaisesRegex(ValueError,'保留'):
            write(27,dict(excerpt,quote='最大坡高约27米'),'slope_height_m','m')
        write(35,excerpt)
        angle,=[r for r in attrs.adopted_evidence(self.paths,sid) if r['field_code']=='slope_gradient']
        self.assertEqual(angle['source']['verification'],'native_text_match')
        self.assertEqual(evidence_binding.parameter(angle)['value'],35)

    def test_legacy_database_open_is_non_mutating(self):
        path=lib.database_path(self.paths)
        path.parent.mkdir(parents=True,exist_ok=True)
        db=sqlite3.connect(path)
        db.execute('CREATE TABLE slopes(id TEXT)')
        db.execute("INSERT INTO slopes VALUES('preserved')")
        db.commit()
        db.close()
        before=path.read_bytes()
        with self.assertRaisesRegex(ValueError,'结构与当前程序不匹配'):
            lib.catalog(self.paths)
        self.assertEqual(before,path.read_bytes())

    def test_approved_field_order_and_types(self):
        contract=definitions.contract(self.paths)
        fields=contract['fields']
        self.assertEqual((len(fields),fields[127]['code']),(135,'design_note'))
        self.assertEqual([s['code'] for s in fields[-3:]],
                         ['hazard_site.type','rock.joint_set_count','rock.joint_development'])
        by_code={s['code']:s for s in fields}
        prompt=definitions.recognition_prompt(contract)
        for spec in fields:
            self.assertIn(spec['code']+' | ',prompt)
            self.assertTrue(spec['description'].strip())
        def norm(code,value):
            return definitions.normalize_value(by_code[code],value)['normalized_value']
        self.assertEqual(norm('slope_structure','切向坡'),'切向坡')
        self.assertEqual(norm('monitoring.measurement','1.6cm'),{'value':'16','unit':'mm'})
        self.assertEqual(norm('body.volume_m3','2.2万m³'),{'value':'22000','unit':'m3'})
        self.assertEqual(norm('rock.joint_set_count','3组'),3)
        self.assertEqual(norm('hazard_site.type',['崩塌','危岩体']),['崩塌','危岩体'])
        with self.assertRaises(ValueError):
            norm('hazard_site.type',['崩塌','崩塌'])
        for typ in ['滑塌','崩落','落石','垮塌']:
            self.assertEqual(norm('disaster_history.disaster_types',[typ]),[typ])
        with self.assertRaises(ValueError):
            norm('rock.joint_set_count','3条/m')
        self.assertEqual(norm('plane.direction_deg','350°～10°')['range'],['350','10'])
        with self.assertRaises(ValueError):
            norm('plane.dip_deg','70°～10°')

    def test_probe_readings_separate_axes_and_reject_same_cell_overwrite(self):
        sid=self.empty()
        def reading(value,**axes):
            measurement={'metric':'位移','direction':'横向','type':'累计','basis':'首期',**axes}
            return self.field(sid,'monitoring.measurement',value,item_key='P1',fact_scope={
                'measurement':measurement,'stage':'current','role':'observed',
                'observation_time':{'precision':'day','start':'2025-01-03'}})
        reading('1.6cm')
        reading('5mm',direction='纵向')
        reading('3mm',basis='昨日')
        reading('8mm',type='增量')
        with self.assertRaises(attrs.AttributeConflict):
            reading('9mm')
        adopted=attrs.view(self.paths,sid)['adopted_records']
        self.assertEqual(len(adopted),4)
        self.assertEqual(len({r['subject_id'] for r in adopted}),1)

    def test_numeric_station_cannot_contradict_original(self):
        pair={'start_station_raw':'K12+1.1','end_station_raw':'K12+201',
              'start_station_m':12001.1, 'end_station_m':12201}
        self.assertEqual(identity.validate_attributes(pair),pair)
        with self.assertRaisesRegex(ValueError,'桩号原文'):
            identity.validate_attributes({**pair,'start_station_m':11999.1})

    def test_dry_run_only_replays_saved_drafts_and_protects_occupied_target(self):
        doc=self.make('saved')
        root=self.paths.root
        output=self.paths.output_dir
        run={'run_id':'fixture','recognizer':'agent','processing_status':'completed','documents':[doc],
             'attribute_contract':{'fingerprint':'before-review','structure_hash':'shape'}}
        file=output/'agent-recognition/runs/fixture/run.json'
        file.parent.mkdir(parents=True)
        file.write_text(json.dumps(run),encoding='utf8')
        self.assertEqual(lib.ingest(self.paths,run)['status'],'stored')
        with lib.database(self.paths) as db:
            data=json.loads(db.execute('SELECT payload FROM snapshots').fetchone()[0])
            self.assertEqual((data['dictionary_fingerprint'],data['structure_hash']),('before-review','shape'))
        with TemporaryDirectory() as temporary:
            safe=Path(temporary)/'clean'
            with self.assertRaisesRegex(ValueError,'原项目外'):
                migration.rehearse(root,output/'unsafe')
            report=migration.rehearse(root,safe)
            self.assertTrue(report['rollback_verified'])
            self.assertFalse(report['service_switched'])
            self.assertEqual(report['rehearsal']['drafts'],report['source']['database']['drafts'])
            with self.assertRaisesRegex(ValueError,'全新目录'):
                migration.rehearse(root,safe)
            lock=output/'.pipeline.lock'
            lock.write_text('{}',encoding='utf8')
            with self.assertRaisesRegex(ValueError,'流水线锁'):
                migration.rehearse(root,Path(temporary)/'busy')
            self.assertFalse((Path(temporary)/'busy').exists())
            lock.unlink()
            self.empty()
            with self.assertRaisesRegex(ValueError,'受保护'):
                migration.rehearse(root,Path(temporary)/'manual')
            self.assertFalse((Path(temporary)/'manual').exists())

    def test_independent_design_reference_and_conclusions(self):
        sid=self.empty()
        self.field(sid,'design_note','拟在坡顶设截水沟')
        self.field(sid,'design_note','原设计每级8 m')
        for index in range(7):
            self.field(sid,'conclusion',f'不同原文观点 {index}')
        records=attrs.view(self.paths,sid)['adopted_records']
        self.assertEqual(len(records),9)
        self.assertNotIn('slope_height_m',{r['field_code'] for r in records})
        self.assertTrue(all(r['fact_scope']['stage']=='design' for r in records if r['field_code']=='design_note'))
        self.assertEqual({r['field_code'] for r in attrs.adopted_evidence(self.paths,sid)},{'conclusion'})
        with self.assertRaises(ValueError):
            self.field(sid,'slope_height_m',8,unit='m',fact_scope={'stage':'design'})
        with self.assertRaises(attrs.AttributeConflict):
            self.field(sid,'conclusion','不同原文观点 2')

    def test_same_subject_rename_keeps_scope_and_move_invalidates_descendants(self):
        sid=self.empty()
        first=self.field(sid,'body.height_m','约10m',item_key='W1')
        second=self.field(sid,'body.height_m','约10m',item_key='W2')
        third=self.field(sid,'body.height_m','约10m',item_key='W3')
        frozen=attrs.adopted_evidence(self.paths,sid)
        one=next(r for r in frozen if r['subject_id']==first['subject_id'])
        def change(row,**options):
            return attrs.amend(self.paths,self.audit(sid,operation='update_subject',
                          subject_id=row['subject_id'],**options))
        change(first,subject_revision=1,label='正名 W-1')
        self.assertFalse(attrs.validate_frozen(self.paths,one))
        change(first,subject_revision=2,parent_id=second['subject_id'])
        paths={s['id']:s['display_path'] for s in attrs.view(self.paths,sid)['subjects']}
        self.assertEqual(paths[first['subject_id']], 'W2 / 正名 W-1')
        self.assertTrue(attrs.validate_frozen(self.paths,one))
        with self.assertRaisesRegex(ValueError,'循环'):
            change(second,subject_revision=1,parent_id=first['subject_id'])
        with self.assertRaisesRegex(ValueError,'其他边坡'):
            change(second,subject_revision=1,parent_id='unknown')
        self.assertEqual({r['subject_id'] for r in attrs.adopted_evidence(self.paths,sid)},
                         {second['subject_id'],third['subject_id']})

    def test_foreign_slope_subject_rejected_by_service_and_sql(self):
        a=self.empty('坡A')
        b=self.empty('坡B')
        item=self.field(a,'body.height_m',3,unit='m',item_key='A')
        self.field(b,'body.height_m',4,unit='m',item_key='B')
        with self.assertRaisesRegex(ValueError,'不属于'):
            self.field(b,'body.height_m',3,unit='m',subject_id=item['subject_id'])
        with self.assertRaises(sqlite3.IntegrityError), lib.database(self.paths) as db:
            db.execute('UPDATE attribute_records SET subject_id=? WHERE slope_id=?',(item['subject_id'],b))

    def test_release_promotes_verified_evidence_then_withdraws_last_source(self):
        sid=self.start()
        self.commit(self.show(self.make('other')))
        original,=attrs.view(self.paths,sid)['adopted_records']
        supplement,=original['supporting_sources']
        def release(source):
            return attrs.amend(self.paths,self.audit(sid,operation='release',binding_id=source['binding_id']))
        revised,=release(original['source'])['adopted_records']
        self.assertEqual(revised['record_id'],original['record_id'])
        self.assertEqual(revised['source']['snapshot_id'],supplement['snapshot_id'])
        self.assertEqual(revised['changes'][0]['changes']['source']['before'],original['source'])
        last=release(revised['source'])
        self.assertFalse(last['adopted_records'])
        removed,=last['records']
        self.assertEqual(removed['status'],'withdrawn')
        self.assertEqual(removed['changes'][0]['changes']['status']['before'],'adopted')
        self.assertFalse(attrs.adopted_evidence(self.paths,sid))
        with lib.database(self.paths) as db:
            self.assertIsNone(db.execute('SELECT cell_key FROM attribute_records').fetchone()[0])
            self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())

    def test_single_withdraw_frees_cell_keeps_history_and_checks_version(self):
        sid=self.empty()
        item=self.field(sid,'slope_height_m','约28m')
        body=self.audit(sid,operation='withdraw',record_id=item['record_id'],record_revision=1)
        attrs.amend(self.paths,body)
        with self.assertRaises(attrs.AttributeConflict):
            attrs.amend(self.paths,body)
        current=self.field(sid,'slope_height_m','约26m')
        self.assertNotEqual(item['record_id'],current['record_id'])
        self.assertEqual(len(attrs.adopted_evidence(self.paths,sid)),1)

    def test_field_report_evidence_is_not_counted_twice_or_deleted_alone(self):
        sid=self.empty()
        proposal=attrs.submit_report(self.paths,sid,self.audit(sid,field_code='slope_height_m',raw_value=10,
                      unit='m',part='整坡',observed_at='2025-02-15',observer='观察人',description='10m'))['record']
        self.assertFalse(attrs.adopted_evidence(self.paths,sid))
        result=attrs.handle_report(self.paths,self.audit(sid,decision='adopt',
                       record_id=proposal['record_id'],record_revision=proposal['revision']))
        self.assertEqual(len(result['adopted_records']),1)
        for rid in [proposal['record_id'],result['record']['record_id']]:
            plan=deletion.preview(self.paths,deletion.ref('attribute',rid))
            self.assertFalse(plan['allowed'],plan)

    def test_same_source_reread_reuses_verified_cross_document_binding(self):
        def document(label):
            return self.make(label,{SITE:[fact('body.height_m',4,'m',child='W1',item_key='W1')]})
        sid=self.commit(self.show(document('first')))['slopes'][0]['id']
        other=document('source_2')
        preview=self.show(other)
        link,=preview['groups'][0]['subject_matches']
        candidate,=link['choices']
        same={link['id']:{'subject_id':candidate['id'],'reason':'原件调查编号已核实'}}
        self.commit(self.show(**self.scope,resolutions=same))
        again=self.show(other)
        row,=again['groups'][0]['rows']
        self.assertIn(row['state'],('same','attached'))
        self.assertFalse(again['groups'][0]['subject_matches'])
        self.assertEqual(len(attrs.view(self.paths,sid)['subjects']),1)

    def test_change_slope_after_release_preserves_former_owner(self):
        doc=self.make('moved',{SITE:[fact('body.height_m',4,'m',child='W1',item_key='W1')]})
        preview=self.show(doc)
        gid=preview['groups'][0]['id']
        sid=self.commit(preview)['slopes'][0]['id']
        old,=attrs.view(self.paths,sid)['adopted_records']
        attrs.amend(self.paths,self.audit(sid,operation='release',binding_id=gid))
        other=self.empty('正确的工点')
        revised=self.show(**self.scope,targets={gid:{'slope_id':other,'reason':'工点已纠正'}})
        self.commit(revised)
        moved,=attrs.view(self.paths,other)['adopted_records']
        self.assertNotEqual(old['subject_id'],moved['subject_id'])
        former,=attrs.view(self.paths,sid)['records']
        self.assertEqual(former['status'],'withdrawn')
        self.assertEqual(former['subject_id'],old['subject_id'])

    def test_manual_excerpt_cannot_cross_an_existing_subject_binding(self):
        doc=self.make('owned',{SITE:[fact('body.height_m',4,'m',child='W1',item_key='W1')]})
        sid=self.commit(self.show(doc))['slopes'][0]['id']
        row,=attrs.view(self.paths,sid)['adopted_records']
        other=self.field(sid,'body.height_m',5,unit='m',item_key='W2')
        with self.assertRaisesRegex(attrs.AttributeConflict,'其他局部对象'):
            attrs.save_adopted(self.paths,self.audit(sid,field_code='body.height_m',raw_value=4,
                unit='m',item_key='W2',subject_id=other['subject_id'],source=row['source']))
        self.assertEqual(len(attrs.view(self.paths,sid)['adopted_records']),2)

    def test_delete_slope_clears_local_ids_but_keeps_original(self):
        doc=self.make('fixture',{SITE:[fact('body.height_m',4,'m',child='W1',item_key='W1')]})
        sid=self.commit(self.show(doc))['slopes'][0]['id']
        target=deletion.ref('slope',sid)
        plan=deletion.preview(self.paths,target)
        self.assertTrue(plan['allowed'],plan)
        self.assertIn('局部对象',''.join(plan['effects']))
        deletion.execute(self.paths,{'target':target,'revision':plan['revision']})
        with lib.database(self.paths) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM slope_subjects').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT count(subject_id) FROM bindings').fetchone()[0],0)
            self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())
        self.assertEqual(lib.file_hash(self.paths.raw_dir/'fixture.pdf'),doc['source_sha256'])
