"""Retired trial producers stay absent; ordinary recognition/results remain usable."""
import json
import unittest
from pathlib import Path
from urllib.parse import urlparse
from slopekg.core.storage import write_json, read_json
from slopekg.library import deletion
from slopekg.standard_assessment import debug_flow, debug_http
from slopekg.standard_assessment.store import AssessmentStore
from tests import test_deletion, test_standard_assessment


class RetirementTests(unittest.TestCase):
    setUp = test_deletion.DeletionTests.setUp
    run_data = test_deletion.DeletionTests.run_data

    def test_trial_deletion_releases_only_its_last_shared_snapshot(self):
        run=self.run_data()
        history='h_owned_trial'
        folder=self.paths.output_dir/'debug-history'/history
        write_json(folder/'record.json',{'label':'Agent国标提交 · sample.pdf','id':history,'route':'agent'})
        write_json(folder/'prediction/run.json',{'run_id':run['run_id']})
        store=AssessmentStore(self.paths.output_dir/'assessment-debug/assessment.sqlite')
        for cid in ('trial-one','trial-two'):
            with store.transaction() as db:
                store.put('assessment_case',{'case_id':cid,'recognition_lineage':{'history_id':history,'agent_run_id':run['run_id']}},db)
        receipt=self.paths.output_dir/'assessment-debug/intake/receipt.json'
        write_json(receipt,{'cases':[{'case_id':'trial-one'},{'case_id':'trial-two'}]})
        extra=Path(run['run_directory'])/'workspace/outputs/assessment.json'
        write_json(extra,{'old':'trial-only'})
        resume_extra=Path(run['run_directory'])/'control/resume-drafts/assessment.json'
        write_json(resume_extra,{'old':'trial-only'})
        for cid in ('trial-one','trial-two'):
            target=deletion.ref('assessment',cid,'assessment-debug/assessment.sqlite|assessment_case')
            plan=deletion.preview(self.paths,target)
            self.assertTrue(plan['allowed'])
            result=deletion.execute(self.paths,{'target':target,'revision':plan['revision']})
            self.assertEqual(result['status'],'complete')
            if cid=='trial-one':
                self.assertTrue(folder.exists());self.assertTrue(extra.exists())
                self.assertEqual(read_json(receipt)['cases'],[{'case_id':'trial-two'}])
        self.assertFalse(folder.exists());self.assertFalse(receipt.exists());self.assertFalse(extra.exists())
        self.assertFalse(resume_extra.exists())
        self.assertTrue(self.pdf.exists());self.assertTrue((Path(run['run_directory'])/'run.json').exists())
        with store.transaction() as db:
            for bid,status in [('agentbinding_orphan','agent_proposed'),('manual-binding','manual')]:
                store.put('identity_binding',{'binding_id':bid,'mapping_status':status,'basis_refs':['gone-context']},db)
        plan=deletion.preview(self.paths,target)
        result=deletion.execute(self.paths,{'target':target,'revision':plan['revision']})
        self.assertEqual(result['status'],'complete')
        self.assertEqual([r['binding_id'] for r in store.rows('identity_binding')],['manual-binding'])

    def test_old_creation_handlers_are_removed(self):
        self.assertFalse(hasattr(debug_flow,'prepare'))
        self.assertFalse(hasattr(debug_http,'post_route'))
        for path in ('catalog','agent-contract'):
            self.assertFalse(debug_http.get_route(None,urlparse('/api/assessment-debug/'+path),self.paths))


class ExistingResultTests(unittest.TestCase):
    setUp=test_standard_assessment.AnonymousWorkflowTests.setUp
    tearDown=test_standard_assessment.AnonymousWorkflowTests.tearDown
    run_case=test_standard_assessment.AnonymousWorkflowTests.run_case

    def test_existing_result_remains_readable_without_recognition_producer(self):
        self.run_case([])
        data=debug_flow.flow(self.service.paths,'anonymous-software-test',workspace='main')
        self.assertIsNone(data['recognition_link'])
        self.assertEqual(data['selected_result']['workflow_status'],'needs_evidence')


if __name__=='__main__':unittest.main()
