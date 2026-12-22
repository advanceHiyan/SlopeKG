"""Conversation integration with temporary archives, mocked model and real local calculations."""
from contextlib import closing
from io import BytesIO
import json
import sqlite3
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

import fitz
from PIL import Image

from slopekg.assessment import deep_attachments as files, deep_sessions as jobs, analysis_jobs, professional_http
from slopekg.assessment.analysis_api import DirectAPI, Incomplete
from slopekg.assessment.analysis_math import tools
from slopekg.assessment.deep_analysis import Conversation, functions
from slopekg.assessment.analysis_sources import SourceBook
from slopekg.config import PATHS
from slopekg.library.slope_library import database_path
from slopekg.models.settings import resolve
from tests import test_analysis_sources as fixture
from tests.test_analysis_engine import response


def blocking_worker(pipe, *_):
    pipe.send(dict(progress='已开始'))
    time.sleep(60)


class DiscussionTests(unittest.TestCase):
    def setUp(self):
        source = fixture.SourceTests()
        self.addCleanup(source.doCleanups)
        source.setUp()
        self.paths = source.paths
        self.sid = source.start()
        self.profile = resolve(PATHS.root, 'professional')
        self.book = SourceBook(self.paths, self.sid)
        self.old = dict(id='saved', slope_id=self.sid, summary='原结论 [A1] [D1:1]', notes=[dict(text='人工勘误')],
                        references={'A1':dict(label='旧档案', document='D1', page=1)},
                        sources={'D1':self.book.context()['documents'][0]},
                        receipts=[dict(id='C1', method='monitor', title='历史计算', inputs=dict(unit='cm'),
                                       refs=['A1','D1:1'], result={})])
        self.reports = analysis_jobs._file(self.paths)
        self.reports.parent.mkdir(parents=True)
        with closing(sqlite3.connect(self.reports)) as db, db:
            db.execute('CREATE TABLE analyses (id TEXT, slope_id TEXT, report TEXT)')
            db.execute('INSERT INTO analyses VALUES (?,?,?)', ('saved',self.sid,json.dumps(self.old)))
        self.session = jobs.create(self.paths, self.sid, 'saved')
        self.path = jobs.folder(self.paths, self.session['id'])

    def test_scope_and_disposal(self):
        before = [f.read_bytes() for f in (database_path(self.paths), self.reports)]
        self.assertFalse(jobs.history(self.paths, 'other'))
        self.assertEqual(jobs.reports(self.paths,'other',['saved']),{})
        with self.assertRaises(KeyError):
            jobs.remove(self.path, 'other')
        with self.assertRaises(ValueError):
            jobs.folder(self.paths, '../reports')
        with self.assertRaises(ValueError):
            jobs.upload(self.path, self.sid, 'fake.png', b'not an image')
        with fitz.open() as pdf:
            pdf.new_page().insert_text((10,30),'field test 513')
            pdf.new_page()
            raw = pdf.tobytes()
        data = jobs.upload(self.path, self.sid, '../report.pdf', raw)
        temp = data['attachments'][0]
        self.assertIn('field test 513',files.page(self.path,temp,1,False))
        self.assertTrue(files.page(self.path,temp,2).startswith(b'\xff\xd8'))
        with self.assertRaises(ValueError):
            files.page(self.path,temp,3)
        self.assertEqual({p.name for p in self.path.iterdir()},{'T1','session.json'})
        jobs.remove(self.path, self.sid)
        self.assertFalse(self.path.exists())
        self.assertEqual(before,[f.read_bytes() for f in (database_path(self.paths),self.reports)])

    def test_catalog_history_images_citations_and_calculations(self):
        buf = BytesIO()
        Image.new('RGB',(120,80),'blue').save(buf,format='PNG')
        data = jobs.upload(self.path,self.sid,'new.png',buf.getvalue())
        data['turns'] = [dict(status='complete',question='前一问',answer='前一答'),
                         dict(status='cancelled',question='中途取消'),dict(question='第二问')]
        self.assertEqual(18,len(tools()))
        self.assertEqual(['read_pages','read_material','calculate'],[t['function']['name'] for t in functions()])
        def transport(payload):
            self.assertEqual(self.profile.max_output_tokens,payload[self.profile.token_parameter])
            msg=payload['messages']
            if msg[-1].get('content')=='第二问':
                self.assertIn('人工勘误', msg[1]['content'])
                self.assertIn('原结论 [H1] [D1:1]',msg[1]['content'])
                self.assertEqual([m['content'] for m in msg[2:]],['前一问','前一答','第二问'])
                return response(None,[('read_material',dict(keys=['C1','H1','B1'])),
                    ('read_pages',dict(document='T1',pages=[1],format='image')),
                    ('calculate',dict(method='intersection',inputs=dict(plane1=[182,70],plane2=[70,65],
                       slope=[200,80]),refs=['T1:1','C1'],title='交线'))])
            self.assertIn('旧档案',msg[-4]['content'])
            self.assertEqual(msg[-1]['content'][1]['type'],'image_url')
            return response('C10 属于普通文字。参照 [T1:1][D1:1][K1] 和 [B1]。')
        api=DirectAPI(PATHS.root,self.profile,transport)
        bot=Conversation(self.paths,self.book,api)
        bot.prepare_case(data,self.path,{'saved':self.old})
        events=[]
        result=bot.run_turn(events.append)
        self.assertEqual(result['refs'],['T1:1','D1:1','K1','B1'])
        self.assertEqual(result['related'][0]['inputs'],{'unit':'cm'})
        self.assertEqual(len([m for m in events if 'event' in m]),3)
        self.assertAlmostEqual(result['receipts'][0]['result']['value']['trend_deg'],121.247485,places=5)
        self.assertNotIn('base64',json.dumps(result))
        self.assertNotIn('internal-only',json.dumps(result))
        self.assertTrue(result['sources']['T1']['temporary'])
        self.assertFalse(any(d.get('temporary') for d in self.book.context()['documents']))
        with self.assertRaises(ValueError):
            bot._call('execute_python',{},[])

    def test_truncation_not_saved_as_answer(self):
        api=DirectAPI(PATHS.root,self.profile,lambda _:response('截断回答',finish='length'))
        bot=Conversation(self.paths,self.book,api)
        bot.prepare_case(dict(self.session,turns=[dict(question='提问')]),self.path,{})
        with self.assertRaises(Incomplete):
            bot.run_turn(lambda m:None)

    def request(self,action,body=None,expect=200):
        class Handler:
            command='GET' if body is None else 'POST'
            def read_json_body(self): return body
            def write_json(self,data,status=200):
                self.data,self.status=data,status
        h=Handler()
        url='/api/professional/chat/'+action
        if body is None:
            url+='?slope_id='+self.sid+'&id='+self.path.name
        self.assertTrue(professional_http.route(h,urlsplit(url),self.paths))
        self.assertEqual(h.status,expect,h.data)
        return h.data

    def test_slope_history_legacy_rename_and_reference_selection(self):
        # Read an old record without rewriting it. Its old turns keep their original scope.
        record=self.path/'session.json'
        legacy=dict(self.session,report_id='saved',report_created='2026-12-01',
                    turns=[dict(question='旧提问',status='complete',answer='过去的答复 [C1]')])
        del legacy['report_ids'],legacy['report_slots']
        raw=json.dumps(legacy)
        record.write_text(raw,encoding='utf-8')
        self.assertEqual(self.request('get')['report_ids'],['saved'])
        self.assertEqual(record.read_text(encoding='utf-8'),raw)
        base=dict(slope_id=self.sid,id=self.path.name)
        self.request('rename',dict(base,title='  '),400)
        self.request('rename',dict(base,title='名字 C10'),200)
        self.request('rename',dict(base,slope_id='other',title='串坡'),404)
        self.request('reports',dict(base,report_ids=['missing']),404)
        data=self.request('reports',dict(base,report_ids=[]))
        self.assertEqual(data['turns'][0]['report_ids'],['saved'])
        self.assertEqual(data['report_ids'],[])
        self.assertEqual(data['title'],'名字 C10')
        self.request('create',dict(slope_id=self.sid,report_id='saved'))
        summary=self.request('list')
        self.assertEqual(len(summary['items']),2)
        self.assertEqual({tuple(s['report_ids']) for s in summary['items']},{(),('saved',)})
        self.assertEqual([r['id'] for r in summary['reports']],['saved'])
        self.request('delete',base)
        self.assertEqual(len(self.request('list')['items']),1)
        self.assertFalse(self.path.exists())

    def test_duplicate_local_ids_remain_distinct_after_report_removal_and_followup(self):
        changed=dict(self.old,id='later',summary='另一份 [C1] [A1] C10',notes=[dict(text='第二份勘误')],
                     receipts=[dict(self.old['receipts'][0],inputs=dict(unit='mm'))])
        with closing(sqlite3.connect(self.reports)) as db, db:
            db.execute('INSERT INTO analyses VALUES (?,?,?)',('later',self.sid,json.dumps(changed)))
            db.execute('INSERT INTO analyses VALUES (?,?,?)',('foreign','other',json.dumps(changed)))
        base=dict(slope_id=self.sid,id=self.path.name)
        self.request('reports',dict(base,report_ids=['foreign']),404)
        data=self.request('reports',dict(base,report_ids=['later','saved','later']))
        self.assertEqual(data['report_ids'],['later','saved'])
        def run(data,body):
            api=DirectAPI(PATHS.root,self.profile,lambda _:response(body))
            bot=Conversation(self.paths,SourceBook(self.paths,self.sid),api)
            bot.prepare_case(data,self.path,jobs.reports(self.paths,self.sid,data['report_ids']))
            return bot,bot.run_turn(lambda m:None)
        first=dict(question='比较',status='running',report_ids=data['report_ids'])
        data['turns'].append(first)
        bot,result=run(data,'[C1] [C2.1] [B2.1] [H2.1] C10')
        self.assertEqual(set(result['refs']),{'C1','C2.1','B2.1','H2.1'})
        self.assertEqual(bot.mat.records['B2.1']['body'],'另一份 [C2.1] [H2.1] C10')
        self.assertEqual(bot.mat.records['C2.1']['refs'],['H2.1','D1:1'])
        self.assertEqual({r['id']:r['inputs']['unit'] for r in result['related']},{'C1':'cm','C2.1':'mm'})
        self.assertIn('第二份勘误',bot.messages[1]['content'])
        first.update(result)
        jobs._save(self.path,data)
        with closing(sqlite3.connect(self.reports)) as db, db:
            db.execute('DELETE FROM analyses WHERE id=?',('saved',))
        data=self.request('get')
        self.assertEqual(data['missing_report_ids'],['saved'])
        self.assertEqual(data['turns'][0]['related'],result['related'])
        data['turns'].append(dict(question='再问',status='running'))
        bot,answer=run(data,'还能读取档案 [D1:1] [C2.1]')
        self.assertIn('原报告已删除',bot.messages[1]['content'])
        self.assertNotIn('C1',bot.mat.records)
        self.assertIn('C2.1',bot.mat.records)
        self.assertEqual(answer['status'],'complete')
        self.assertIn('D1',answer['sources'])
        self.assertEqual(bot.messages[-2]['content'],result['answer'])
        data=self.request('reports',dict(base,report_ids=[]))
        data['turns'].append(dict(question='查档案',status='running'))
        bot,answer=run(data,'依据 [D1:1]')
        self.assertFalse(bot.historical)
        self.assertIn('D1',answer['sources'])
        self.assertTrue(any(k.startswith('A') for k in bot.mat.records))
        self.assertNotIn('第二份勘误',bot.messages[1]['content'])

    def test_stop_active_turn_and_reopen(self):
        with patch.object(jobs,'resolve',return_value=self.profile),patch.object(jobs,'_worker',blocking_worker):
            data=jobs.ask(self.paths,self.path,self.sid,'测试')
            try:
                with self.assertRaises(ValueError):
                    jobs.remove(self.path,self.sid)
                with self.assertRaises(ValueError):
                    jobs.stop(self.path,self.sid,'wrong')
                with self.assertRaises(KeyError):
                    jobs.stop(self.path,'other',data['turns'][0]['id'])
            finally:
                jobs.stop(self.path,self.sid,data['turns'][0]['id'])
            for _ in range(200):
                if not jobs.busy():
                    break
                time.sleep(.02)
        self.assertFalse(jobs.busy())
        self.assertEqual('cancelled',jobs._read(self.path,self.sid)['turns'][-1]['status'])
        jobs.remove(self.path,self.sid)

    def test_stop_blocked_worker_keeps_previous_answer_and_attachment(self):
        data=jobs._read(self.path,self.sid)
        data['turns'].append(dict(status='complete',question='上次',answer='保留上次'))
        jobs._save(self.path,data)
        buf=BytesIO()
        Image.new('RGB',(30,20),'white').save(buf,format='JPEG')
        jobs.upload(self.path,self.sid,'临时照片.jpg',buf.getvalue())
        with patch.object(jobs,'resolve',return_value=self.profile),patch.object(jobs,'_worker',blocking_worker):
            data=jobs.ask(self.paths,self.path,self.sid,'第二轮')
            try:
                for _ in range(300):
                    if jobs._read(self.path,self.sid)['turns'][-1]['progress']=='已开始':
                        break
                    time.sleep(.03)
                else:
                    self.fail('执行进程未报告进度')
            finally:
                jobs.stop(self.path,self.sid,data['turns'][-1]['id'])
                for _ in range(200):
                    if not jobs.busy():
                        break
                    time.sleep(.02)
        saved=jobs._read(self.path,self.sid)
        self.assertEqual(saved['turns'][0]['answer'],'保留上次')
        self.assertEqual(saved['turns'][1]['status'],'cancelled')
        self.assertTrue((self.path/'T1').exists())
        jobs.remove(self.path,self.sid)
