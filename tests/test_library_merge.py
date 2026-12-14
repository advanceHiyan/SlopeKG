"""Cross-document decisions on independent text PDFs, with no production writes."""
import json
import sqlite3
import unittest
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor

import fitz

from tests import test_slope_library as fixture
from tests.test_attribute_contract import dictionary
from slopekg.DSHscan.gateway import dump
from slopekg.library import slope_attributes as attrs, slope_library as lib, library_merge as merge


def example(paths):
    label='G112 K8+100-K8+300右侧边坡'
    for n, values in enumerate(([('坡高',10,'坡脚'),('坡高',20,'坡顶'),('坡高',13,'坡腰')],
                                [('坡高',10,'坡脚'),('坡高',22,'坡顶'),('坡长',9,'坡体中部')])):
        file=paths.raw_dir/('design.pdf' if n else 'survey.pdf')
        facts=[]
        with fitz.open() as pdf:
            for i,(name,value,part) in enumerate(values):
                measure='height' if name=='坡高' else 'length'
                quote=f'{file.name} section {i+1} {measure} {value} m'
                pdf.new_page().insert_text((32,55),quote)
                facts.append(dict(id='f'+str(i),object='s',document_id='doc',field=name,value=value,unit='m',
                                  scope=part,role='observed',status='ok',evidence=dict(physical_page=i+1,quote=quote)))
            pdf.save(file)
        doc=dict(id='doc',path=str(file),source_sha256=lib.file_hash(file),
                 objects=[dict(id='s',document_id='doc',name=label,type='边坡')],facts=facts)
        snap=lib.ingest(paths,dict(recognizer='agent',run_id=file.stem,processing_status='completed',documents=[doc]))['snapshots'][0]['id']
        b=lib.detail(paths,snapshot_id=snap)['sources'][0]
        body=dict(binding_id=b['id'],revision=b['revision'],actor='测试',reason='原页核对',confirmed=True)
        if not n:
            sid=lib.bind(paths,dict(body,name=label,identity=dict(route_code='G112',side='右侧',start_station_m=8100,end_station_m=8300)))['slope']['id']
            view=attrs.view(paths,sid)
            attrs.batch_adopt(paths,dict(slope_id=sid,actor='测试',reason='勘察原件',confirmed=True,version=view['version'],
                                 items=[dict(candidate_id=c['candidate_id']) for c in view['candidates']]))
    return dict(body,slope_id=sid,target_revision=1,snapshot_id=snap,include_related=False,merge_confirmed=True)


class MergeTests(unittest.TestCase):
    def setUp(self):
        fixture.SlopeLibraryTests.setUp(self)
        data=dictionary()
        data['sections'][0]['fields'].append(dict(code='length',label_zh='坡长',data_type='number',unit='m'))
        dump(self.paths.attribute_dictionary_file,data)
        self.body=example(self.paths)
        self.sid=self.body['slope_id']

    def plan(self,action='keep'):
        p=merge.preview(self.paths,self.body)
        self.assertEqual([r['status'] for r in p['rows']],['same','conflict','new','old'])
        choices={r['id']:dict(action=action if r['status']=='conflict' else r['default']) for r in p['rows'] if r['after']}
        return dict(self.body,version=p['version'],decisions=choices)

    def check_untouched(self):
        with lib.database(self.paths) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM attribute_changes').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT count(*) FROM history').fetchone()[0],1)
        self.assertEqual(len(lib.catalog(self.paths)['unassigned']),1)

    def test_preview_no_write_then_atomic_merge(self):
        b=self.plan('replace')
        self.check_untouched()
        self.assertEqual(merge.commit(self.paths,b)['counts'],dict(replace=1,support=1,add=1))
        v=attrs.view(self.paths,self.sid)
        records={r['raw_value']:r for r in v['records']}
        self.assertEqual(set(records), {10,22,9,13})
        self.assertEqual(len(records[10]['supporting_sources']),1)
        self.assertEqual(records[10]['supporting_sources'][0]['physical_page'],1)
        self.assertEqual(records[10]['changes'][0]['operation_id'],records[22]['changes'][0]['operation_id'])
        self.assertEqual(records[22]['changes'][0]['changes']['raw_value'],dict(before=20,after=22))
        self.assertEqual(records[13]['changes'],[])
        self.assertEqual(len(attrs.adopted_evidence(self.paths,self.sid)),4)
        self.assertTrue(all(c['existing_record_id'] for c in v['candidates'] if c['source']['snapshot_id']==b['snapshot_id']))

    def test_original_recognition_link_survives_replacement(self):
        from slopekg.assessment.evidence_freshness import EvidenceChecks, recognition_id
        old=next(r for r in attrs.view(self.paths,self.sid)['records'] if r['raw_value']==20)
        src=old['source']
        ref=recognition_id(src['binding_id'],src['snapshot_id'],1,0)
        merge.commit(self.paths,self.plan('replace'))
        with EvidenceChecks(self.paths) as checks:
            change=checks.sources(self.sid).conflict(dict(evidence_id=ref,field='坡高',unit='m',value=20))
        self.assertEqual(change['current_value'],22)
        self.assertEqual(change['record_id'],old['record_id'])
        self.assertTrue(all(c['existing_record_id'] for c in attrs.view(self.paths,self.sid)['candidates']))

    def test_registered_location_is_not_a_new_measurement(self):
        detail=lib.detail(self.paths,slope_id=self.sid,compact=True)
        self.assertEqual(merge._identity_value(detail,dict(key=('','start_station'))),'K8+100')
        self.assertIsNone(merge._identity_value(detail,dict(key=('控制点A','start_station'))))

    def creation(self):
        return dict(self.body,create=True,slope_id='',name='独立边坡',identity=dict(route_code='G112',
                    start_station_m=8100,end_station_m=8300,side='右侧'),distinct_confirmed=True,distinct_reason='不同级平台')

    def test_create_after_review_and_correct_one_item(self):
        b=self.creation()
        with self.assertRaisesRegex(ValueError,'相似边坡'):
            merge.preview(self.paths,dict(b,distinct_confirmed=False))
        p=merge.preview(self.paths,b)
        self.check_untouched()
        self.assertEqual([r['default'] for r in p['rows']],['keep']*3)
        decisions={r['id']:dict(action='keep') for r in p['rows']}
        decisions[p['rows'][1]['id']]=dict(action='add',raw_value='23',unit='m')
        b.update(decisions=decisions,version=p['version'])
        with self.assertRaises(ValueError):
            merge.commit(self.paths,dict(b,name='已改名'))
        with self.assertRaises(ValueError):
            merge.commit(self.paths,dict(b,identity_only=True))
        with patch.object(attrs,'_insert_review',side_effect=ValueError('中断')),self.assertRaisesRegex(ValueError,'中断'):
            merge.commit(self.paths,b)
        self.check_untouched()
        self.assertEqual(len(lib.catalog(self.paths)['slopes']),1)
        result=merge.commit(self.paths,b)
        self.assertTrue(result['created'])
        self.assertEqual(result['counts'],dict(add=1,keep=2))
        view=attrs.view(self.paths,result['slope']['id'])
        self.assertEqual([str(r['raw_value']) for r in view['adopted_records']],['23'])
        self.assertEqual(view['adopted_records'][0]['source']['physical_page'],2)
        self.assertEqual(len(view['candidates']),3)
        with self.assertRaises(ValueError):
            merge.commit(self.paths,b)

    def test_creation_without_attributes_requires_explicit_choice(self):
        b=self.creation()
        p=merge.preview(self.paths,b)
        b.update(version=p['version'],decisions={r['id']:dict(action='keep') for r in p['rows']})
        with self.assertRaisesRegex(ValueError,'只建档'):
            merge.commit(self.paths,b)
        self.check_untouched()
        result=merge.commit(self.paths,dict(b,identity_only=True))
        self.assertEqual(attrs.view(self.paths,result['slope']['id'])['records'],[])

    def test_invalid_choice_and_stale_view_rollback(self):
        b=self.plan()
        for bad in (dict(b,version='stale'),dict(b,decisions={}),dict(b,merge_confirmed=False)):
            with self.assertRaises(ValueError):
                merge.commit(self.paths,bad)
        list(b['decisions'].values())[0]['action']='replace'
        with self.assertRaises(ValueError):
            merge.commit(self.paths,b)
        self.check_untouched()

    def test_error_after_binding_rolls_back_journal_and_decision(self):
        b=self.plan('replace')
        with patch.object(attrs,'_insert_review',side_effect=ValueError('中断')), self.assertRaisesRegex(ValueError,'中断'):
            merge.commit(self.paths,b)
        self.check_untouched()

    def test_keep_preserves_previous_or_separate_requires_part(self):
        b=self.plan('separate')
        with self.assertRaises(ValueError):
            merge.commit(self.paths,b)
        self.check_untouched()
        list(b['decisions'].values())[1]['part']='二级平台独立观测'
        merge.commit(self.paths,b)
        v=attrs.view(self.paths,self.sid)
        self.assertEqual(len(v['adopted_records']),5)
        self.assertEqual({r['raw_value'] for r in v['records']},{10,20,22,9,13})

    def test_two_reviewers_only_one_commit(self):
        b=self.plan()
        def save(_):
            try:
                merge.commit(self.paths,b)
                return True
            except ValueError:
                return False
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(save,range(2))),1)
        self.assertEqual({r['raw_value'] for r in attrs.view(self.paths,self.sid)['records']},{10,20,9,13})

    def test_history_impact_is_read_only(self):
        path=self.paths.output_dir/'assessment-workspace'/'assessment.sqlite'
        path.parent.mkdir(exist_ok=True)
        rid=attrs.view(self.paths,self.sid)['records'][0]['record_id']
        value=json.dumps(dict(slope_id=self.sid,packet=dict(evidence=[dict(attribute_record_id=rid)])))
        with sqlite3.connect(path) as db:
            db.execute('CREATE TABLE hybrid_case(record_id,payload)')
            db.execute("INSERT INTO hybrid_case VALUES('example',?)",(value,))
        db.close()
        plan=merge.preview(self.paths,self.body)
        self.assertEqual(plan['assessments'][0]['records'],[rid])
        merge.commit(self.paths,self.plan('replace'))
        db=sqlite3.connect(path)
        self.assertEqual(db.execute('SELECT payload FROM hybrid_case').fetchone()[0],value)
        db.close()
