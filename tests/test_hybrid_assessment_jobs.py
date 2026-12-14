"""Job lifecycle faults use temporary SQLite/JSON stores and no model calls."""
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import Mock, patch

from slopekg.assessment import hybrid_assessment as hybrid
from slopekg.standard_assessment.contract import VersionConflict
from slopekg.core.storage import read_json, write_json
from tests.support import workspace_paths
from tests.test_evidence_contract import calculation_case


REAL_THREAD = threading.Thread
REAL_EVALUATE = hybrid.HybridAssessment.evaluate


class HybridJobTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.paths = workspace_paths(Path(temp.name))
        self.body = {"case_id": "hybrid_test"}
        self.key = (str(self.paths.output_dir.resolve()), self.body["case_id"])
        self.service = hybrid.HybridAssessment(self.paths)
        packet, _, _ = calculation_case()
        packet["case_id"] = self.body["case_id"]
        with self.service.store.transaction() as db:
            self.service.store.put("hybrid_case", {
                **self.body, "packet_hash": "synthetic-packet",
                "packet": packet}, db)
        self.threads = []
        self.release_events = []
        self.thread_errors = []
        self.addCleanup(patch.stopall)
        # No archive is opened in job scheduling tests. The frozen synthetic
        # packet is validated by the real evaluator in the write-failure cases.
        patch.object(hybrid.HybridAssessment, "staleness", return_value=[]).start()
        patch.object(hybrid, "_ACTIVE", {}).start()
        patch.object(threading, "excepthook", side_effect=self.thread_errors.append).start()
        self.evaluate = patch.object(hybrid.HybridAssessment, "evaluate", return_value={
            "status": "completed", "result_id": "hybrid_result_test"}).start()
        patch.object(hybrid.threading, "Thread", side_effect=self.make_thread).start()
        self.addCleanup(self.finish_threads)

    def make_thread(self, **kwargs):
        thread = REAL_THREAD(**kwargs)
        self.threads.append(thread)
        return thread

    def finish_threads(self):
        for event in self.release_events:
            event.set()
        for thread in self.threads:
            if thread.ident is not None:
                thread.join(5)
                self.assertFalse(thread.is_alive(), "test worker did not finish")

    def stored_jobs(self):
        return [read_json(p) for p in sorted(
            (self.paths.output_dir / "assessment-workspace/tasks").glob("*.json"))]

    def assert_retry_succeeds(self):
        retry = hybrid.start_job(self.paths, self.body)
        self.finish_threads()
        self.assertEqual(hybrid.get_job(self.paths, retry["job_id"])["status"], "completed")
        self.assertNotIn(self.key, hybrid._ACTIVE)

    def test_initial_write_failure_releases_reservation_and_allows_retry(self):
        calls = 0

        def fail_once(path, job):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise OSError("initial write failed")
            write_json(path, job)

        with patch.object(hybrid, "write_json", side_effect=fail_once):
            with self.assertRaisesRegex(OSError, "initial write failed"):
                hybrid.start_job(self.paths, self.body)
        self.assertNotIn(self.key, hybrid._ACTIVE)
        self.evaluate.assert_not_called()
        saved, = self.stored_jobs()
        self.assertEqual(saved["status"], "failed")
        self.assertIn("initial write failed", saved["error"])
        self.assertIn("finished_at", saved)
        self.assert_retry_succeeds()

    def assert_launch_failure(self, factory):
        with patch.object(hybrid.threading, "Thread", factory):
            with self.assertRaisesRegex(RuntimeError, "thread launch failed"):
                hybrid.start_job(self.paths, self.body)
        self.assertNotIn(self.key, hybrid._ACTIVE)
        self.evaluate.assert_not_called()
        saved, = self.stored_jobs()
        self.assertEqual(saved["status"], "failed")
        self.assertIn("thread launch failed", saved["error"])
        self.assertIn("finished_at", saved)
        self.assert_retry_succeeds()

    def test_thread_construction_failure_releases_reservation(self):
        self.assert_launch_failure(Mock(side_effect=RuntimeError("thread launch failed")))

    def test_thread_start_failure_releases_reservation(self):
        factory = Mock()
        factory.return_value.start.side_effect = RuntimeError("thread launch failed")
        self.assert_launch_failure(factory)

    def test_recovered_final_write_preserves_real_sqlite_outcomes(self):
        for result_status in ("completed", "failed", "calculated"):
            with self.subTest(result_status=result_status):
                failed = False
                committed = []

                def fail_once(path, job):
                    nonlocal failed
                    if job["status"] != "running" and not failed:
                        failed = True
                        # Read via a fresh SQLite connection before failing JSON:
                        # evaluate must already have committed this exact result.
                        committed.append(self.service.store.get("hybrid_result", job["result_id"]))
                        raise OSError("final write failed")
                    write_json(path, job)

                answer = {"status": "completed", "assessment": {"decision": "abstain", "judgments": []}}
                with patch.object(hybrid.HybridAssessment, "evaluate", REAL_EVALUATE), patch(
                        "slopekg.assessment.assessment_agent.run_assessment", return_value=answer,
                        side_effect=RuntimeError("synthetic runner failed") if result_status == "failed" else None
                        ) as runner, patch.object(hybrid, "write_json", side_effect=fail_once):
                    job = hybrid.start_job(self.paths, {**self.body, "calculate_only": result_status == "calculated"})
                    self.finish_threads()
                self.assertEqual(runner.call_count, 0 if result_status == "calculated" else 1)
                self.assertEqual(len(committed), 1)
                self.assertEqual(committed[0]["status"], result_status)
                saved = hybrid.get_job(self.paths, job["job_id"])
                result = self.service.store.get("hybrid_result", saved["result_id"])
                self.assertEqual(result, committed[0])
                self.assertNotIn(self.key, hybrid._ACTIVE)
                self.assertEqual(saved["status"], "failed" if result_status == "failed" else "completed")
                self.assertIn("final write failed", saved["persistence_warning"])
                self.assertNotIn("error", saved)
                if result_status == "failed":
                    self.assertEqual(result["agent"]["errors"], ["synthetic runner failed"])
        self.assertEqual(len(self.service.store.rows("hybrid_result")), 3)
        self.assertEqual(self.thread_errors, [])
        self.assert_retry_succeeds()

    def test_persistent_initial_write_error_keeps_original_error_and_allows_retry(self):
        with patch.object(hybrid, "write_json", side_effect=[
                OSError("initial write failed"), OSError("recovery write failed")]):
            with self.assertLogs(hybrid.__name__, level="ERROR") as logs:
                with self.assertRaisesRegex(OSError, "initial write failed"):
                    hybrid.start_job(self.paths, self.body)
        self.assertIn("recovery write failed", "\n".join(logs.output))
        self.assertNotIn(self.key, hybrid._ACTIVE)
        self.evaluate.assert_not_called()
        self.assertEqual(self.stored_jobs(), [])
        self.assert_retry_succeeds()

    def test_launch_failure_with_unwritable_status_still_releases(self):
        def fail_terminal(path, job):
            if job["status"] != "running":
                raise OSError("recovery write failed")
            write_json(path, job)

        with patch.object(hybrid, "write_json", side_effect=fail_terminal), patch.object(
                hybrid.threading, "Thread", side_effect=RuntimeError("thread launch failed")):
            with self.assertLogs(hybrid.__name__, level="ERROR"):
                with self.assertRaisesRegex(RuntimeError, "thread launch failed"):
                    hybrid.start_job(self.paths, self.body)
        self.assertNotIn(self.key, hybrid._ACTIVE)
        old, = self.stored_jobs()
        saved = hybrid.get_job(self.paths, old["job_id"])
        self.assertEqual(saved["status"], "interrupted")
        self.assertNotIn("重启", saved["error"])
        self.assert_retry_succeeds()

    def test_persistent_final_write_error_still_releases_and_reports_interruption(self):
        def fail_terminal(path, job):
            if job["status"] != "running":
                raise OSError("final storage unavailable")
            write_json(path, job)

        with patch.object(hybrid.HybridAssessment, "evaluate", REAL_EVALUATE), patch(
                "slopekg.assessment.assessment_agent.run_assessment", return_value={
                    "status": "completed", "assessment": {"decision": "abstain", "judgments": []}}), patch.object(
                hybrid, "write_json", side_effect=fail_terminal):
            job = hybrid.start_job(self.paths, self.body)
            self.finish_threads()
        result, = self.service.store.rows("hybrid_result")
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["result_id"], job["result_id"])
        self.assertNotIn(self.key, hybrid._ACTIVE)
        self.assertEqual(len(self.thread_errors), 1)
        self.assertIsInstance(self.thread_errors[0].exc_value, OSError)
        saved = hybrid.get_job(self.paths, job["job_id"])
        self.assertEqual(saved["status"], "interrupted")
        self.assertNotIn("重启", saved["error"])
        self.assert_retry_succeeds()

    def test_normal_and_failed_outcomes_remain_terminal_and_retryable(self):
        for status in ("completed", "calculated", "failed"):
            with self.subTest(status=status):
                self.evaluate.return_value = {"status": status, "result_id": "hybrid_result_" + status}
                job = hybrid.start_job(self.paths, self.body)
                self.finish_threads()
                saved = hybrid.get_job(self.paths, job["job_id"])
                self.assertEqual(saved["status"], "failed" if status == "failed" else "completed")
                self.assertEqual(saved["result_id"], "hybrid_result_" + status)
                self.assertIn("finished_at", saved)
                self.assertNotIn(self.key, hybrid._ACTIVE)
        self.assertEqual(self.thread_errors, [])
        self.assertEqual(len(self.stored_jobs()), 3)

    def test_evaluation_exception_and_base_exception_release_the_reservation(self):
        for error, status in [(ValueError("evaluation failed"), "failed"),
                              (SystemExit("worker exited"), "interrupted")]:
            with self.subTest(error=type(error).__name__):
                self.evaluate.side_effect = error
                job = hybrid.start_job(self.paths, self.body)
                self.finish_threads()
                saved = hybrid.get_job(self.paths, job["job_id"])
                self.assertEqual(saved["status"], status)
                self.assertIn("finished_at", saved)
                self.assertNotIn(self.key, hybrid._ACTIVE)
        self.assertEqual(len(self.thread_errors), 1)
        self.assertIsInstance(self.thread_errors[0].exc_value, SystemExit)
        self.evaluate.side_effect = None
        self.assert_retry_succeeds()

    def block_evaluation(self):
        entered, release = threading.Event(), threading.Event()
        self.release_events.append(release)

        def evaluate(body):
            entered.set()
            if not release.wait(5):
                raise TimeoutError("test did not release evaluation")
            return {"status": "completed", "result_id": "hybrid_result_test"}

        self.evaluate.side_effect = evaluate
        return entered, release

    def test_start_raising_after_worker_enters_does_not_release_live_job(self):
        entered, release = self.block_evaluation()

        def start_then_raise(**kwargs):
            thread = self.make_thread(**kwargs)

            def start():
                thread.start()
                self.assertTrue(entered.wait(5))
                raise RuntimeError("start raised after launching")

            return Mock(start=start)

        with patch.object(hybrid.threading, "Thread", side_effect=start_then_raise):
            with self.assertRaisesRegex(RuntimeError, "start raised after launching"):
                hybrid.start_job(self.paths, self.body)
        saved, = self.stored_jobs()
        self.assertEqual(hybrid._ACTIVE[self.key], saved["job_id"])
        self.assertEqual(hybrid.get_job(self.paths, saved["job_id"])["status"], "running")
        with self.assertRaises(VersionConflict):
            hybrid.start_job(self.paths, self.body)
        release.set()
        self.finish_threads()
        self.assertEqual(hybrid.get_job(self.paths, saved["job_id"])["status"], "completed")
        self.assertNotIn(self.key, hybrid._ACTIVE)

    def test_cancelled_late_worker_cannot_run_or_release_retry(self):
        targets = []

        def delayed_thread(**kwargs):
            targets.append(kwargs["target"])
            return Mock(start=Mock(side_effect=RuntimeError("thread launch failed")))

        with patch.object(hybrid.threading, "Thread", side_effect=delayed_thread):
            with self.assertRaisesRegex(RuntimeError, "thread launch failed"):
                hybrid.start_job(self.paths, self.body)
        old, = self.stored_jobs()
        entered, release = self.block_evaluation()
        retry = hybrid.start_job(self.paths, self.body)
        self.assertTrue(entered.wait(5))
        targets[0]()
        self.evaluate.assert_called_once()
        self.assertEqual(hybrid._ACTIVE[self.key], retry["job_id"])
        self.assertEqual(hybrid.get_job(self.paths, old["job_id"]), old)
        release.set()
        self.finish_threads()
        self.assertEqual(hybrid.get_job(self.paths, retry["job_id"])["status"], "completed")

    def test_finishing_worker_never_removes_another_owner(self):
        entered, release = self.block_evaluation()
        hybrid.start_job(self.paths, self.body)
        self.assertTrue(entered.wait(5))
        other_key = (self.key[0], "unrelated_case")
        with hybrid._LOCK:
            hybrid._ACTIVE[self.key] = "hybrid_job_replacement"
            hybrid._ACTIVE[other_key] = "hybrid_job_unrelated"
        release.set()
        self.finish_threads()
        self.assertEqual(hybrid._ACTIVE, {
            self.key: "hybrid_job_replacement", other_key: "hybrid_job_unrelated"})

    def test_simultaneous_requests_start_only_one_evaluation(self):
        entered, release = self.block_evaluation()
        barrier = threading.Barrier(3)
        outcomes = []

        def request():
            barrier.wait(5)
            try:
                outcomes.append(hybrid.start_job(self.paths, self.body))
            except Exception as exc:
                outcomes.append(exc)

        requests = [REAL_THREAD(target=request) for _ in range(2)]
        for thread in requests:
            thread.start()
        barrier.wait(5)
        for thread in requests:
            thread.join(5)
            self.assertFalse(thread.is_alive())
        self.assertTrue(entered.wait(5))
        self.assertEqual(sum(isinstance(outcome, dict) for outcome in outcomes), 1)
        self.assertEqual(sum(isinstance(outcome, VersionConflict) for outcome in outcomes), 1)
        self.evaluate.assert_called_once()
        self.assertEqual(len(self.stored_jobs()), 1)
        saved, = self.stored_jobs()
        self.assertEqual(hybrid.get_job(self.paths, saved["job_id"])["status"], "running")
        release.set()
        self.finish_threads()
        self.assertNotIn(self.key, hybrid._ACTIVE)

    def test_completion_during_get_job_does_not_become_interrupted(self):
        entered, release = self.block_evaluation()
        job = hybrid.start_job(self.paths, self.body)
        self.assertTrue(entered.wait(5))
        reads = 0

        def read_then_complete(path):
            nonlocal reads
            reads += 1
            saved = read_json(path)
            if reads == 1:
                self.assertEqual(saved["status"], "running")
                release.set()
                self.finish_threads()
            return saved

        with patch.object(hybrid, "read_json", side_effect=read_then_complete):
            saved = hybrid.get_job(self.paths, job["job_id"])
        self.assertEqual(saved["status"], "completed")
        self.assertEqual(saved["result_id"], "hybrid_result_test")


if __name__ == "__main__":
    unittest.main()
