"""Editable metadata cannot turn the new PPT numeric tools into risk classifiers."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from slopekg.assessment import assessment_rule_library as library
from slopekg.assessment.assessment_agent import packet_hash, validate_packet, validate_submission
from slopekg.assessment.assessment_calculations import calculate, methods, PROJECT_METHODS
from tests.support import workspace_paths


OUTPUT = "计算稳定性系数Ks"


def rule(method):
    return {"id": "copied-project-rule", "rule_id": "copied-project-rule", "revision": 1,
            "title": "合成PPT试算", "kind": "deterministic", "mode": "trial", "branch": "calculation",
            "condition_text": "合成软件测试", "output_text": "仅系数", "output_kind": "stability_factor",
            "allowed_outputs": [OUTPUT], "method_id": method, "method_parameters": {}, "context": {}}


def packet_and_answer(method):
    r = rule(method)
    scope = {"subject": "synthetic", "time": "2026-11-10", "scenario": "normal"}
    data = deepcopy(next(m["example"] for m in methods() if m["id"] == method))
    request = {"request_id": "c", "rule_id": r["rule_id"], "rule_revision": 1,
               "method_id": method, "inputs": data, "evidence_ids": ["e"]}
    receipt = {**request, "result": calculate(method, data)}
    receipt["receipt_id"] = "calculation_" + packet_hash(receipt)[:24]
    p = {"case_id": "output-contract", "scope": scope, "rules": [r],
         "evidence": [{"evidence_id": "e", "scope": scope, "quote": "合成参数及另行采用的标准判据均已经核对。"}],
         "calculation_requests": [request]}
    a = {"decision": "propose", "summary": "仅给出试算系数。", "judgments": [{"rule_id": r["rule_id"],
         "revision": 1, "label": OUTPUT, "reason": "使用成功数值回执"}],
         "support": [{"evidence_id": "e", "quote": "合成参数", "reason": "合成协议测试"}],
         "counterevidence": [], "missing": [], "rule_refs": [{"rule_id": r["rule_id"], "revision": 1}],
         "calculation_refs": [receipt["receipt_id"]]}
    return p, a, {receipt["receipt_id"]: receipt}


class ProjectOutputGuardTests(unittest.TestCase):
    def test_frozen_packet_and_submission_reject_copied_id_risk_or_state_labels(self):
        for method in PROJECT_METHODS:
            for label in ("低风险", "高风险", "稳定", "低风险—蠕变变形"):
                with self.subTest(method=method, label=label):
                    p, a, receipts = packet_and_answer(method)
                    p["rules"][0].update(allowed_outputs=[label], output_kind="risk")
                    a["judgments"][0]["label"] = label
                    with self.assertRaisesRegex(ValueError, "不能通过编辑标签"):
                        validate_packet(p)
                    with self.assertRaisesRegex(ValueError, "不能通过编辑标签"):
                        validate_submission(a, p, receipts)

    def test_kind_and_allowed_labels_are_independently_checked(self):
        for change in ({"output_kind": "risk"}, {"allowed_outputs": ["低风险"]}, {"kind": "qualitative"}):
            p, a, receipts = packet_and_answer("planar_project_20261127")
            p["rules"][0].update(change)
            with self.assertRaisesRegex(ValueError, "不能通过编辑标签"):
                validate_submission(a, p, receipts)

    def test_numeric_candidate_and_explicitly_disabled_label_remain_supported(self):
        for method in PROJECT_METHODS:
            p, a, receipts = packet_and_answer(method)
            self.assertEqual(validate_submission(a, p, receipts)["judgments"][0]["label"], OUTPUT)
            p["rules"][0]["allowed_outputs"] = []
            validate_packet(p)
            a.update(decision="abstain", judgments=[], missing=["尚缺本次需要的独立标准依据"])
            self.assertEqual(validate_submission(a, p, receipts)["decision"], "abstain")

    def test_separate_standard_rule_can_classify_with_its_own_parameters_and_receipt(self):
        p, a, receipts = packet_and_answer("planar_project_20261127")
        r = {"rule_id": "independent-standard", "revision": 1, "kind": "deterministic", "mode": "trial",
             "method_id": "stability_gb", "output_kind": "stability", "allowed_outputs": ["不稳定"]}
        p["rules"].append(r)
        request = {"request_id": "standard-calc", "rule_id": r["rule_id"], "rule_revision": 1,
                   "method_id": "stability_gb", "inputs": {"fs": 1, "fst": 1.2}, "evidence_ids": ["e"]}
        p["calculation_requests"].append(request)
        receipt = {**request, "result": calculate("stability_gb", request["inputs"])}
        receipt["receipt_id"] = "calculation_" + packet_hash(receipt)[:24]
        receipts[receipt["receipt_id"]] = receipt
        a["rule_refs"].append({"rule_id": r["rule_id"], "revision": 1})
        a["calculation_refs"].append(receipt["receipt_id"])
        a["judgments"].append({"rule_id": r["rule_id"], "revision": 1, "label": "不稳定", "reason": "独立标准回执"})
        validate_packet(p)
        self.assertEqual(validate_submission(a, p, receipts)["judgments"][-1]["label"], "不稳定")

    def test_real_manual_revision_and_source_replacement_cannot_add_risk_label(self):
        with tempfile.TemporaryDirectory(prefix="project-rule-output-") as folder:
            paths = workspace_paths(Path(folder))
            raw = paths.root / "data/rawPDF"
            raw.mkdir(parents=True, exist_ok=True)
            for name in ("first.txt", "replacement.txt"):
                (raw / name).write_text("合成原件，用于校验规则修订与来源更新。", encoding="utf-8")
            for method in PROJECT_METHODS:
                r = rule(method)
                r["sources"] = [{"path": "data/rawPDF/first.txt", "clause": "合成公式"}]
                changes = {k: v for k, v in r.items() if k in library.EDITABLE}
                rid = "copied-" + method
                original = library.save_entry(paths, {"id": rid, "expected_revision": 0, "entry": changes,
                                                       "actor": "test", "reason": "合成建档"})
                for label in ("低风险", "高风险"):
                    body = {"id": rid, "expected_revision": 1, "actor": "test", "reason": "反例测试",
                            "source_change_reason": "真实走来源更换与修订接口",
                            "entry": {"sources": [{"path": "data/rawPDF/replacement.txt", "clause": "替换原件"}],
                                      "allowed_outputs": [label], "output_kind": "risk"}}
                    with self.assertRaisesRegex(ValueError, "不能通过编辑标签"):
                        library.save_entry(paths, body)
                    current = library.get_entry(paths, rid)
                    self.assertEqual(current["revision"], 1)
                    self.assertEqual(current["sources"], original["sources"])
                # Source maintenance itself remains available and preserves old revisions.
                updated = library.save_entry(paths, {**body, "entry": {"sources": body["entry"]["sources"]}})
                self.assertEqual(updated["revision"], 2)
                self.assertEqual(library.get_entry(paths, rid, 1)["sources"], original["sources"])


if __name__ == "__main__":
    unittest.main()
