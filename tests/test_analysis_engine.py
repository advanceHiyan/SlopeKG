"""The transport is synthetic. These tests do not assert model quality."""
import json
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from slopekg.config import PATHS
from slopekg.models.settings import resolve
from slopekg.assessment import analysis_jobs as jobs, professional_http
from slopekg.assessment.analysis_api import DirectAPI, Incomplete, ModelError
from slopekg.assessment.analysis_engine import parse_report, references, require_body
from tests import test_analysis_sources as fixture


def response(body, calls=(), finish=None):
    return {"choices":[{"finish_reason":finish or ("tool_calls" if calls else "stop"),"message":{
        "role":"assistant", "content":body,"reasoning_content":"internal-only","tool_calls":[
            {"index":n, "id":str(n),"type":"function","function":{"name":name,"arguments":json.dumps(args)}}
            for n,(name,args) in enumerate(calls)]}}]}


class AnalysisTest(unittest.TestCase):
    def setUp(self):
        self.source=fixture.SourceTests()
        self.addCleanup(self.source.doCleanups)
        self.source.setUp()
        self.paths=self.source.paths
        self.sid=self.source.start()
        self.profile=resolve(PATHS.root,'professional')
        self.entered=threading.Event()
        self.resume=threading.Event()
        self.inputs=[]
        def transport(data):
            self.inputs.append(data)
            if len(data['messages'])==2:
                self.entered.set()
                self.resume.wait(4)
                return response('',[
                    ('read_pages',dict(document='D1',pages=[1],format='image')),
                    ('read_pages',dict(document='D8',pages=[999])),
                    ('calculate',dict(method='monitor',title='合成',refs=['D1:1'], inputs=dict(
                        unit='cm',samples=[dict(time='2025-01-02',value=13),dict(time='2025-01-03',value=17)])))])
            return response("发现变化 [D1:1]\n## [monitor] 变化量\n有解释和不同意见 [C1]\n## 新发现\n另一项分析。")
        for p in [patch.object(jobs,'resolve',return_value=self.profile),
                  patch.object(jobs,'DirectAPI',side_effect=lambda *a,**k: DirectAPI(*a,**k,transport=transport))]:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.resume.set)

    def request(self,path,body=None,expect=200):
        class Request:
            command='GET' if body is None else 'POST'
            def read_json_body(self): return body
            def write_json(self,data,status=200):
                self.reply,self.status=data,status
        request=Request()
        self.assertTrue(professional_http.route(request,urlsplit('/api/professional/'+path),self.paths))
        self.assertEqual(request.status,expect,request.reply)
        return request.reply

    def wait(self,key):
        self.resume.set()
        for _ in range(200):
            if not jobs.busy():
                return self.request('analysis?id='+key)
            time.sleep(.03)
        self.fail('worker did not finish')

    def test_complete_read_recalculate_note_delete(self):
        self.assertFalse(self.request('analyses?slope_id='+self.sid)['items'])
        self.assertFalse(jobs._file(self.paths).exists())
        body=dict(slope_id=self.sid)
        first=self.request('analyze',body)
        self.assertTrue(self.entered.wait(4))
        self.assertEqual(first['id'],self.request('analyze',body)['id'])
        self.request('remove',dict(id=first['id']),400)
        job=self.wait(first['id'])
        self.assertEqual(job['status'],'complete',job.get('error'))
        self.assertEqual(job['findings'][0]['method'],'monitor')
        self.assertIn('不同意见',job['findings'][0]['body'])
        self.assertEqual(job['findings'][1]['method'],'other')
        self.assertEqual(job['receipts'][-1]['result']['value'],4)
        self.assertEqual(job['pages'][0]['page'],'D1:1')
        self.assertTrue(all(p[self.profile.token_parameter]==self.profile.max_output_tokens for p in self.inputs))
        self.assertIn('image_url',str(self.inputs[-1]['messages'][-1]))
        self.assertNotIn('internal-only',json.dumps(job))
        self.assertNotIn('base64',json.dumps(job))
        prompt=str(self.inputs[0]['messages'])
        for topic in ('原始勘察','桩号','坐标','方量','重算均值','抗滑桩','多部位联动',
                      'target_slice','parameter_basis','extra_kn_m'):
            self.assertIn(topic, prompt)
        self.request('note',dict(id=job['id'],text='人工复核',method='monitor'))
        parent=self.request('analyses?slope_id='+self.sid)['items'][0]
        self.assertEqual(parent['note_count'],1)
        new=self.request('analyze',dict(body,parent_id=job['id'],method='monitor'))
        child=self.wait(new['id'])
        self.assertEqual(child['parent_id'],job['id'])
        self.assertIn('此次仅交付 monitor',str(self.inputs[-1]['messages']))
        self.assertTrue(self.request('remove',dict(id=job['id']))['removed'])
        self.request('analysis?id='+job['id'],expect=404)
        self.assertEqual(jobs.get(self.paths,child['id'])['parent_id'],'')
        self.assertTrue(jobs.SourceBook(self.paths,self.sid).context()['rows'])

    def test_cancellation_and_invalid_requests(self):
        self.request('analyze',dict(slope_id=self.sid,method='not-real'),400)
        self.request('analyze',dict(slope_id='unknown'),404)
        key=self.request('analyze',dict(slope_id=self.sid))['id']
        self.assertTrue(self.entered.wait(4))
        self.request('cancel',dict(id=key))
        self.assertEqual(self.wait(key)['status'],'cancelled')
        self.assertEqual(len(self.inputs),1)

    def test_citations_headings_and_recovery_by_route(self):
        from slopekg.assessment.analysis_engine import Investigation, _locators
        self.assertEqual(_locators('D1:10 图4-8'),['D1:10'])
        self.assertEqual(_locators('[D1:10-11]'),['D1:10', 'D1:11'])
        self.assertEqual(_locators('C10 混凝土'),['C10 混凝土'])
        self.assertEqual(references('C10 混凝土 [N1] [D1] [C3-C5] [C4] [D1:2-3] [A5～6]'),
                         ['N1', 'D1', 'C3', 'C4', 'C5', 'D1:2', 'D1:3', 'A5', 'A6'])
        self.assertEqual(references('[D1:2-D2:3] [A2-C3] [C99-1] [D1:1-99999999] [N1 §5.1]'), [])
        self.assertEqual(references('[N2:2-N2:3] [C10] [D1:1000]'), ['N2:2','N2:3','C10','D1:1000'])
        rules=jobs.professional_rules.catalog()
        summary,parts=parse_report('## 摘要\n要点 [N1 §5.1]\n## [slide / phase] 关联\n正文。',rules)
        self.assertEqual(summary, '')
        self.assertEqual(parts[0], dict(method='other', title='摘要', body='要点 [N1 §5.1]', refs=[]))
        self.assertEqual(parts[1]['method'],'other')
        self.assertIn('关联',parts[1]['title'])
        for ordinary in ('无需 monitor',rules[0]['title'],'[monitor 例外] 其他'):
            self.assertEqual(parse_report('## '+ordinary+'\n无',rules)[1][0]['method'],'other')
        def transport(data):
            if len(data['messages'])==2:
                return response('不完整内容',finish='length')
            return response('## 分路线分析\n取证 [D1:1]')
        api=DirectAPI(self.paths.root,self.profile,transport)
        inv=Investigation(self.paths,jobs.SourceBook(self.paths,self.sid),api)
        report=inv.run()
        self.assertNotIn('不完整内容',json.dumps(report,ensure_ascii=False))
        self.assertEqual(len(report['findings']),len({r['route'].split(' · ')[0] for r in rules}))
        self.assertEqual(report['calls'][0]['finish'],'length')
        self.assertEqual(report['calls'][-1]['finish'],'stop')

    def test_storm_sensitivity_tool_receipt_reaches_model_and_saved_report(self):
        from slopekg.assessment.analysis_engine import Investigation
        def transport(data):
            if len(data['messages'])==2:
                rows=[dict(alpha_deg=30, phi_deg=0, c_kpa=10, l_m=1, w_kn_m=100, extra_kn_m=q)
                      for q in (40,0)]
                return response('', [('calculate',dict(method='thrust_3334',title='试验桩位',refs=['D1:1'],
                    inputs=dict(scenario='storm',parameter_basis='reduced',target_slice=1,grade='Ⅱ级',
                                ks=1.1,t0_kn_m=0,slices=rows)))])
            feedback=next(m['content'] for m in data['messages'] if m['role']=='tool')
            for label in ('暴雨工况','采用饱和参数折减','未计入裂隙水压力','第 1 条块 40 kN/m','第 1 条块出口'):
                self.assertIn(label,feedback)
            return response('假设首条另加荷载，第一条出口推力为 67 kN/m。')
        api=DirectAPI(self.paths.root,self.profile,transport)
        r=Investigation(self.paths,jobs.SourceBook(self.paths,self.sid),api).run()['receipts'][-1]
        self.assertEqual(r['inputs']['scenario'],'storm')
        self.assertAlmostEqual(r['result']['value'],67)
        self.assertAlmostEqual(r['result']['intermediates']['terminal_kn_m'],112)

    def test_length_and_free_text(self):
        for reason in ('length','content_filter','unknown'):
            api=DirectAPI(PATHS.root,self.profile,lambda _:response('半句',finish=reason))
            with self.assertRaises(Incomplete):
                api.answer([])
        self.assertEqual(parse_report('自定义分析。',[]),('自定义分析。',[]))

    @patch('slopekg.assessment.analysis_math.archive_calcs', return_value=[])
    def test_no_delivery_never_published_as_complete(self, _no_automatic_calculations):
        for raw in ('', '  ', '## [monitor] 监测\n\n', '## 结论先行\n## [monitor] 监测'):
            with self.subTest(raw=raw), patch.object(jobs.Investigation, '_investigate', return_value=raw):
                item = self.wait(self.request('analyze', dict(slope_id=self.sid))['id'])
                self.assertEqual(item['status'], 'failed')
                self.assertIn('未交付', item['error'])
                self.assertNotIn('已完成', item['progress'])
                self.assertEqual(self.request('analyses?slope_id='+self.sid)['items'][0]['status'], 'failed')
        # Check the job boundary independently of the report parser.
        with patch.object(jobs.Investigation, 'run', return_value=dict(summary='', findings=[])):
            item = self.wait(self.request('analyze', dict(slope_id=self.sid))['id'])
            self.assertEqual(item['status'], 'failed')

    def test_calculations_survive_without_prose(self):
        def transport(data):
            if len(data['messages']) == 2:
                return response('', [('calculate', dict(method='stability_gb', title='滑坡',
                    refs=['D1:1'], inputs=dict(fs=0.95)))])
            return response('', finish='stop')
        with patch.object(jobs, 'DirectAPI', side_effect=lambda *a,**kw: DirectAPI(*a,**kw,transport=transport)):
            item = self.wait(self.request('analyze', dict(slope_id=self.sid, method='stability_gb'))['id'])
        self.assertEqual(item['status'], 'partial')
        self.assertIn('未交付', item['error'])
        self.assertEqual(item['receipts'][-1]['result']['value'], '不稳定')

    def test_short_and_unstructured_judgments_are_valid(self):
        for raw in ('欠稳定。', '未发现明显变形。', '## 结论先行\n防护网已失效。',
                    '## 自拟标题\n无滑带，滑坡分期不适用。', '已收到。经复核，Fs=0.97。'):
            with self.subTest(raw=raw):
                require_body(*parse_report(raw, []))
        with self.assertRaises(ModelError):
            require_body('', [{'body':'  '}, {'body':''}])

    def test_wording_does_not_trigger_retry_partial_or_extra_issues(self):
        for text in ('已收到。', '0 个有效发现', '## 摘要\n无', '待补充', '结论'):
            with self.subTest(text=text):
                api=DirectAPI(self.paths.root,self.profile,lambda _:response(text))
                job=jobs.Investigation(self.paths,jobs.SourceBook(self.paths,self.sid),api)
                report=job.run()
                self.assertEqual(len(api.calls),1)
                self.assertFalse(report['issues'])
                self.assertEqual(report['summary'] or report['findings'][0]['body'],text.splitlines()[-1])

    def test_empty_route_does_not_hide_valid_routes(self):
        def investigate(task):
            if len(task.messages) == 2:
                raise Incomplete('分路线')
            return '## 标题' if '此次只分析监测' in task.messages[-1]['content'] else '## 专业判断\n危岩后缘张开。'
        with patch.object(jobs.Investigation, '_investigate', investigate):
            item = self.wait(self.request('analyze', dict(slope_id=self.sid))['id'])
        self.assertEqual(item['status'], 'partial')
        self.assertIn('监测 未完成', str(item['issues']))
        self.assertTrue(item['findings'])
        self.assertNotIn('标题', str(item['findings']))
