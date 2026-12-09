"""Record names/statuses are based on saved facts, not internal IDs or guesses."""
import json
import unittest
from slopekg.library import record_presentation as display, deletion
from slopekg.standard_assessment.store import AssessmentStore
from tests import test_deletion


def row(value):
    return {'record_id':value.get('case_id','r'), 'payload':json.dumps(value)}


class RecordPresentationTests(unittest.TestCase):
    def test_debug_names_sources_and_current_results_are_distinct(self):
        case={'case_id':'c','target_ref':'source-object:pdf_hash:object','resolution_version':2,
              'recognition_lineage':{'subject_label':'北岭 B2 滑坡','source_name':'巡查.pdf'},
              'scope':{'time':{'start':'2026-11-03','end':'2026-11-03'},'scenario':{'code':'natural'}},
              'agent_proposal':{'gaps':['legacy gap',{'code':'simulated_data'}]}}
        result={'case_id':'c','result_id':'r','resolution_version':1,'workflow_status':'ready_for_review',
                'table17_result':{'grade':'高'}}
        items=display.assessment_items({'assessment-debug/assessment.sqlite':{'assessment_case':[row(case)],'assessment_result':[row(result)]}})
        item=items[0]
        self.assertEqual(item['label'],'北岭 B2 滑坡')
        self.assertEqual(item['category'],'debug');self.assertEqual(item['test_label'],'模拟测试资料')
        self.assertEqual(item['period'],'2026-11-03');self.assertEqual(item['source_names'],['巡查.pdf'])
        self.assertEqual(item['status'],'资料已更新，需重新评估');self.assertNotIn('高',item['result_summary'])

    def test_followup_answer_does_not_replace_assessment_or_its_review(self):
        case={'packet_hash':'p'}
        results=[{'result_id':'r','packet_hash':'p','status':'completed','assessment':{'decision':'propose','summary':'原评估建议'}},
                 {'result_id':'reply','packet_hash':'p','status':'completed','question':'解释一下','assessment':{'decision':'propose','summary':'解释回答'}}]
        reviews=[{'result_id':'r','decision':'needs_evidence','reason':'需补调查'}]
        shown=display.assessment_state(case,results,reviews,True)
        self.assertEqual(shown['status'],'复核要求补充资料');self.assertEqual(shown['result_summary'],'原评估建议')
        self.assertNotIn('专业',shown['status'])

    def test_no_result_does_not_claim_completion_and_fact_review_does_not_accept_result(self):
        case={'resolution_version':1}
        self.assertEqual(display.assessment_state(case,[],[])['status'],'尚未评估')
        result={'case_id':'c','result_id':'r','resolution_version':1,'workflow_status':'ready_for_review','table17_result':{'grade':'中'}}
        review={'target_id':'some-fact','decision':'accept','professional_acceptance':True}
        self.assertEqual(display.assessment_state(case,[result],[review])['status'],'已有候选等级，待复核')

    def test_legacy_links_open_the_actual_assessment(self):
        for folder,workspace in [('assessment-debug','debug'),('assessment-pilot','main')]:
            url=deletion.target_url(deletion.ref('assessment','case-1',folder+'/assessment.sqlite|assessment_case'))
            self.assertEqual(url,f'/web/assessment-debug.html?case=case-1&workspace={workspace}')

    def test_execution_record_identifies_followup_and_preserves_its_actual_summary(self):
        record={'target':{'kind':'assessment_run','id':'run-1'},'label':'internal-run-id','status':'附属执行记录',
                'data':{'status':'completed','started_at':'2026-12-01T10:00:00Z',
                        'packet':{'scope':{'subject':{'canonical_object_id':'s1'}},'evidence':[{'document':'勘察.pdf'}]},
                        'assessment':{'decision':'answer','summary':'这是追问的解释，不是另一处边坡。'}}}
        shown=display.independent_summary(record,{'s1':'孔家山滑坡'})
        self.assertEqual(shown['label'],'孔家山滑坡 · 追问回复')
        self.assertEqual(shown['category'],'execution')
        self.assertEqual(shown['source_names'],['勘察.pdf'])
        self.assertEqual(shown['created_at'],'2026-12-01T10:00:00Z')
        self.assertEqual(shown['result_summary'],record['data']['assessment']['summary'])


class ReferencePresentationTests(unittest.TestCase):
    setUp=test_deletion.DeletionTests.setUp
    run_data=test_deletion.DeletionTests.run_data

    def test_task_and_original_references_show_one_blocker_per_case(self):
        run=self.run_data()
        store=AssessmentStore(self.paths.output_dir/'assessment-debug/assessment.sqlite')
        with store.transaction() as db:
            store.put('source_record',{'record_ref_id':'source1','recognition_context':{'run_id':run['run_id']}},db)
            store.put('assessment_case',{'case_id':'case1','recognition_lineage':{'subject_label':'测试边坡','agent_run_id':run['run_id']},'source_refs':['source1']},db)
        plan=deletion.preview(self.paths,deletion.ref('task',run['run_id'],'agent'))
        blockers=[b for b in plan['blockers'] if b.get('target',{}).get('id')=='case1']
        self.assertFalse(plan['allowed']);self.assertEqual(len(blockers),1)
        self.assertEqual(blockers[0]['label'],'测试边坡');self.assertEqual(len(blockers[0]['reasons']),2)
        self.assertIn('assessment-debug.html?case=case1',blockers[0]['url'])


if __name__=='__main__':unittest.main()
