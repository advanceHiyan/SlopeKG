"""Synthetic SQLite regressions: incomplete evidence must never reach a model."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from slopekg.config import PATHS
from slopekg.standard_assessment import StandardAssessmentService
from slopekg.standard_assessment.contract import CONTRACT_VERSION, fact_record


SCOPE = {
    "subject": {"source_object_ref": "synthetic/body"},
    "time": {"kind": "instant", "raw": "2020-01-01", "start": "2020-01-01", "end": "2020-01-01"},
    "scenario": {"code": "natural", "raw": "natural", "basis_refs": []},
}


class JudgmentCompletenessTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="workflow-integrity-")
        self.addCleanup(temp.cleanup)
        self.paths = replace(PATHS, output_dir=Path(temp.name))
        self.model = Mock()
        self.model.identity.return_value = {"name": "synthetic-completeness-test"}
        self.model.complete.return_value = ({
            "decision": "abstain", "development": None, "support": [], "counterevidence": [],
            "missing": ["synthetic missing observation"], "rationale": "synthetic input only", "rule_refs": [],
        }, {"synthetic": True})
        self.service = StandardAssessmentService(self.paths, judgment_model=self.model)

    def case_with_quotes(self, quotes):
        facts, contexts = [], []
        for index, quote in enumerate(quotes):
            cid = "synthetic-context-" + str(index)
            contexts.append({"context_id": cid, "spans": [{"file_page_1_based": 1, "quote": quote}]})
            facts.append(fact_record("observations", {"kind": "text", "text": "synthetic observation"},
                deepcopy(SCOPE), source_refs=["synthetic-source"], evidence_refs=[cid],
                origin="manual", role="observation", support="literal_matched"))
        case = {"case_id": "synthetic-case", "scope": deepcopy(SCOPE), "resolution_version": 1,
                "fact_ids": [f["fact_id"] for f in facts], "context_ids": [c["context_id"] for c in contexts],
                "hazard_type_supported": True, "source_hashes": {}}
        with self.service.store.transaction() as db:
            for f in facts:
                self.service.store.put("fact_assertion", f, db)
            for c in contexts:
                self.service.store.put("evidence_context", c, db)
            self.service.store.put("assessment_case", case, db)
        return case

    def judge(self, case):
        return self.service.judge_assessment({"contract_version": CONTRACT_VERSION,
            "case_id": case["case_id"], "expected_resolution_version": case["resolution_version"]})

    def assert_incomplete_failure(self, case):
        result = self.judge(case)
        run = result["judgment"]
        self.model.complete.assert_not_called()
        self.assertEqual(run["execution_status"], "failed")
        self.assertEqual(run["error"], "incomplete_evidence_packet")
        self.assertTrue(run["packet"]["truncated"])
        self.assertEqual(run["output_fact_ids"], [])
        self.assertFalse(any(f["origin_kind"] == "llm" for f in self.service.store.rows("fact_assertion")))
        self.assertEqual(self.service.store.get("derivation_run", run["derivation_id"]), run)
        return result

    def test_long_quote_blocks_model_and_retains_full_source(self):
        full = "A" * 2600 + "COUNTEREVIDENCE_AT_TAIL"
        result = self.assert_incomplete_failure(self.case_with_quotes([full]))
        packet_quote = result["judgment"]["packet"]["facts"][0]["quotes"][0]
        self.assertEqual(packet_quote["original_chars"], len(full))
        self.assertTrue(packet_quote["truncated"])
        source = self.service.store.get("evidence_context", "synthetic-context-0")
        self.assertEqual(source["spans"][0]["quote"], full)

    def test_total_packet_omissions_block_model_without_dropping_originals(self):
        case = self.case_with_quotes([f"synthetic item {i}: " + "A" * 2400 for i in range(15)])
        result = self.assert_incomplete_failure(case)
        packet = result["judgment"]["packet"]
        self.assertTrue(packet["omitted_fact_ids"])
        self.assertTrue(all(not q["truncated"] for f in packet["facts"] for q in f["quotes"]))
        self.assertEqual(len(self.service.store.rows("evidence_context")), 15)
        self.assertEqual(set(packet["omitted_fact_ids"]) | {r["fact_id"] for r in packet["facts"]}, set(case["fact_ids"]))

    def test_failed_incomplete_packet_is_never_reused_as_success(self):
        first = self.assert_incomplete_failure(self.case_with_quotes(["A" * 2601]))
        second = self.assert_incomplete_failure(first["case"])
        self.assertFalse(second["cache_reused"])
        self.assertEqual(second["judgment"]["attempt"], 2)
        self.assertNotEqual(first["judgment"]["derivation_id"], second["judgment"]["derivation_id"])

    def test_complete_boundary_quote_still_calls_model(self):
        result = self.judge(self.case_with_quotes(["A" * 2600]))
        self.model.complete.assert_called_once()
        self.assertFalse(result["judgment"]["packet"]["truncated"])
        self.assertEqual(result["judgment"]["execution_status"], "abstained")


if __name__ == "__main__":
    unittest.main()
