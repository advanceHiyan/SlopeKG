"""Adversarial lifecycle checks using temporary fixtures and a substituted runner."""
from copy import deepcopy
import unittest
from unittest.mock import Mock, patch

from tests import test_hybrid_assessment as fixture
from slopekg.assessment.hybrid_assessment import start_job


class UnknownScenarioLifecycleTests(unittest.TestCase):
    setUp = fixture.HybridLifecycleTests.setUp
    create = fixture.HybridLifecycleTests.create

    def test_all_execution_modes_reject_before_runner_thread_or_job_write(self):
        self.body['scenario'] = 'unknown'
        old = self.create()
        runner = Mock(side_effect=AssertionError('must not call a model'))
        self.api.runner = runner
        task_dir = self.paths.output_dir / 'assessment-workspace/tasks'
        before = set(task_dir.glob('*'))
        with patch('threading.Thread', side_effect=AssertionError('must not create worker')):
            for extra in ({}, {'calculate_only': True}, {'question': 'why?', 'result_id': 'missing'}):
                body = {'case_id': old['case_id'], **extra}
                with self.subTest(mode=extra):
                    with self.assertRaisesRegex(ValueError, '工况待核对'):
                        self.api.evaluate(body)
                    with self.assertRaisesRegex(ValueError, '工况待核对'):
                        start_job(self.paths, body)
        runner.assert_not_called()
        self.assertEqual(set(task_dir.glob('*')), before)
        self.assertEqual(self.api.get(old['case_id'])['results'], [])

    def test_confirmed_new_version_runs_and_preserves_unknown_original(self):
        self.body['scenario'] = 'unknown'
        old = self.create()
        corrected = {**deepcopy(self.body), 'scenario': 'natural', 'previous_case_id': old['case_id']}
        new = self.api.create(corrected)['case']
        result = self.api.evaluate({'case_id': new['case_id']})
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(new['previous_case_id'], old['case_id'])
        self.assertNotEqual(new['case_id'], old['case_id'])
        saved_old = self.api.get(old['case_id'])
        self.assertEqual(saved_old['case']['packet']['scope']['scenario']['code'], 'unknown')
        self.assertEqual(saved_old['results'], [])


if __name__ == '__main__':
    unittest.main()
