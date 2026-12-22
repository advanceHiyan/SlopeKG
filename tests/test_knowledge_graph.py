"""Use the real dossier schema in a temporary workspace. No model or live writes."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from slopekg.graph.knowledge_graph import project
from slopekg.library import slope_library
from tests.support import workspace_paths


class KnowledgeGraphTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.paths = workspace_paths(Path(temp.name))
        self.library = slope_library.database_path(self.paths)
        self.reports = self.paths.output_dir/'professional-analysis/reports.sqlite3'

    def populate(self):
        with slope_library.database(self.paths) as db:
            for sid, route in [('s1','G100'),('s2','G200')]:
                db.execute("INSERT INTO slopes(id,name,created_at,revision,scope_revision,route_code) VALUES(?,?,?,1,1,?)",
                           (sid,'边坡'+sid,'2026-01-01',route))
            for key, sid in [('a','s1'),('b','s1'),('other','s2')]:
                db.execute("""INSERT INTO slope_subjects(id,slope_id,kind,label,revision,scope_revision)
                            VALUES(?,?,'plane',?,1,1)""",(key,sid,'结构面'+key))
            db.execute("INSERT INTO sources VALUES('pdf','勘察.pdf',1,1)")
            for sid in ('s1','s2'):
                db.execute("""INSERT INTO bindings(id,source_hash,label,slope_id,revision,group_id)
                           VALUES(?,'pdf','资料',?,1,?)""",(sid,sid,sid))
            for i, (code, status) in enumerate([('stability.factor','adopt'),('remarks','adopt'),('body.volume_m3','withdraw')]):
                db.execute("""INSERT INTO attribute_records(record_id,slope_id,subject_id,field_code,cell_key,
                    revision,created_at,raw_value,unit,normalized_value,item_key,fact_scope,source,recorded_by,
                    reason,entry_kind,decision,context) VALUES(?,'s1','a',?,?,1,'now','1.25','1','1.25',
                    '测试',?,?,'测试','现场','dossier',?,?)""",('r'+str(i),code,str(i) if status=='adopt' else None,
                    json.dumps(dict(subject={'canonical_object_id':'s1'},related_subjects=['b'], scenario={'raw':'天然'})),
                    json.dumps(dict(source_hash='pdf',physical_page=3,quote='系数1.25')),
                    json.dumps({'decision':status}),json.dumps(dict(field_label=code, collection_kind='attribute'))))

    def test_empty_does_not_create_databases(self):
        self.assertEqual(project(self.paths)['nodes'], [])
        with self.assertRaises(KeyError):
            project(self.paths,slope_id='missing')
        self.assertFalse(self.library.exists())
        self.assertFalse(self.reports.exists())

    def test_direction_pages_and_layer_boundaries(self):
        self.populate()
        before = self.library.read_bytes()
        data = project(self.paths,slope_id='s1')
        self.assertFalse(data['report_id'])
        self.assertEqual(before,self.library.read_bytes())
        self.assertFalse(self.reports.exists())
        self.assertEqual({n['layer'] for n in data['nodes']},{'metric','source','object'})
        self.assertNotIn('other',{n['id'] for n in data['nodes']})
        combo, = [e for e in data['edges'] if e['label']=='共同参与']
        self.assertEqual((combo['source'],combo['target']),('a','b'))
        metric, = [n for n in data['nodes'] if n['layer']=='metric']
        item, = metric['details']
        self.assertEqual((item['field'],item['record']),('stability.factor','r0'))
        self.assertIn('天然',item['title'])
        self.assertEqual(item['pages'],[dict(source='pdf',page=3,quote='系数1.25')])

    def test_latest_whole_report_only_and_citation_chain(self):
        self.populate()
        self.reports.parent.mkdir()
        with closing(sqlite3.connect(self.reports)) as db, db:
            db.execute('CREATE TABLE analyses(id,slope_id,summary,report)')
            for key, status, method in [('early','complete',''),('final','complete',''),
                                         ('trial','complete','slide'),('late','failed','')]:
                meta=dict(id=key,status=status,method=method,slope_id='s1',created='2026-01-01')
                report=dict(**meta,summary='风险复核',sources={'D1':{'id':'pdf'}},
                            references={'A1':dict(record_id='r0',document='D1',page=3)},
                            findings=[dict(method='other',title='主要矛盾',body='矛盾见[C1-C2][D1:4]'),
                                      dict(method='synthesis', title='综合判据', body='现状风险：高风险。'),
                                      dict(method='collapse', title='崩塌', body='**不适用。**')],
                            receipts=[dict(id='C'+str(i),title='剖面',method='slide',refs=['A1'],
                                           inputs={},result={'value':1.25}) for i in [1,2]])
                report['receipts'].append(dict(id='C10',method='materials',title='原计算标题',
                    refs=[], inputs={},result={'value':{'c_kpa':3,'phi_deg':12.5}}))
                report['findings'][2]['body']+=' 同页有C10混凝土'
                db.execute('INSERT INTO analyses VALUES(?,?,?,?)',(key,'s1',json.dumps(meta),json.dumps(report)))
        before = self.reports.read_bytes()
        data = project(self.paths,slope_id='s1')
        self.assertEqual(data['report_id'],'final')
        by_id = {n['id']: n for n in data['nodes']}
        self.assertNotIn('risk_label', by_id['s1'])
        self.assertFalse(any(n['role']=='issue' for n in data['nodes']))
        self.assertEqual(by_id['method:synthesis']['details'][0]['text'], '现状风险：高风险。')
        self.assertIn('method:collapse', by_id)
        self.assertEqual(self.reports.read_bytes(),before)
        edges={(e['source'],e['target']) for e in data['edges']}
        self.assertTrue({('final','C1'),('final','C2'),('C1','a:稳定性与推力')} <= edges)
        self.assertIn('c=3 kPa，φ=12.5°',by_id['C10']['subtitle'])
        self.assertIn('原计算标题',by_id['C10']['details'][0]['title'])
        self.assertFalse(any(e['label']=='复算' and e['target']=='C10' and e['source']=='method:collapse'
                             for e in data['edges']))
        self.assertFalse(project(self.paths,slope_id='s2')['report_id'])

    def test_route_and_keyword_filter_shared_source(self):
        self.populate()
        all_nodes=project(self.paths)['nodes']
        self.assertEqual(next(n for n in all_nodes if n['id']=='pdf')['count'],2)
        filtered=project(self.paths,route='g100',query='勘察')
        self.assertEqual([n['id'] for n in filtered['nodes'] if n['role']=='slope'], ['s1'])
        self.assertEqual(project(self.paths,route='G100',query='s2')['nodes'],[])
