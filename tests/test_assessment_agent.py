"""Synthetic contract tests for the assessment Agent, never engineering labels."""
from __future__ import annotations

import copy
from dataclasses import replace
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import urllib.request

from slopekg.config import PATHS
from slopekg.models.model_client import ModelProfile
from slopekg.DSHscan.gateway import AgentGateway, DOCUMENT_TOOLS, ASSESSMENT_TOOLS, dump
from slopekg.assessment.assessment_agent import (
    packet_hash,
    run_assessment,
    tool_operation,
    validate_packet,
    validate_submission,
    _json,
)

ROOT = Path(__file__).resolve().parents[1]
SCOPE = {"subject": "synthetic-slope", "time": "2026-01-01", "scenario": "normal"}


def packet():
    return {"case_id": "anonymous-unit", "scope": copy.deepcopy(SCOPE),
            "rules": [{"rule_id": "unit-rule", "revision": 1, "title": "合成测试条款",
                       "kind": "qualitative", "mode": "context", "allowed_outputs": ["待复核迹象"],
                       "condition_text": "只能按原述解释，不能推断未来风险"}],
            "evidence": [{"evidence_id": "unit-evidence", "quote": "调查记载：后缘出现新裂缝，但尚未确定整体滑移。",
                          "scope": copy.deepcopy(SCOPE), "source_hash": "0" * 64, "page": 1}],
            "calculation_requests": []}


def answer():
    return {"decision": "propose", "summary": "合成资料中有待复核迹象，整体运动未定。",
            "judgments": [{"rule_id": "unit-rule", "revision": 1, "label": "待复核迹象", "reason": "与给定条款对应"}],
            "support": [{"evidence_id": "unit-evidence", "quote": "后缘出现新裂缝", "reason": "原文直接记载"}],
            "counterevidence": [{"evidence_id": "unit-evidence", "quote": "尚未确定整体滑移", "reason": "整体范围仍有限制"}],
            "missing": ["整体运动依据"], "rule_refs": [{"rule_id": "unit-rule", "revision": 1}],
            "calculation_refs": []}


def add_calculation(p, value="不稳定", *, status="ok", rule_id="unit-rule", revision=1):
    request = {"request_id": "c", "rule_id": rule_id, "rule_revision": revision,
               "method_id": "stability_gb", "inputs": {"fs": 1.0}, "evidence_ids": ["unit-evidence"]}
    p["calculation_requests"] = [request]
    receipt = {**request, "result": {"status": status, "value": value}}
    receipt["receipt_id"] = "calculation_" + packet_hash(receipt)[:24]
    return receipt


class AssessmentAnswerTests(unittest.TestCase):
    def test_proposal_and_counterevidence_preserved(self):
        self.assertEqual(validate_submission(answer(), packet(), {})["counterevidence"], answer()["counterevidence"])

    def test_unknown_rule_version_and_forged_quote_rejected(self):
        for mutate in (lambda a: a["rule_refs"][0].update(revision=2),
                       lambda a: a["support"][0].update(quote="已整体滑动"),
                       lambda a: a["support"][0].update(evidence_id="another-slope"),
                       lambda a: a["judgments"][0].update(label="高风险")):
            a = answer(); mutate(a)
            with self.assertRaises(ValueError):
                validate_submission(a, packet(), {})

    def test_missing_rule_not_treated_as_computable(self):
        p = packet(); p["rules"][0]["kind"] = "incomplete"
        with self.assertRaisesRegex(ValueError, "incomplete"):
            validate_submission(answer(), p, {})

    def test_abstention_requires_actual_gap_and_no_label(self):
        a = answer(); a.update(decision="abstain")
        with self.assertRaisesRegex(ValueError, r"judgments 必须改为 \[\]"): validate_submission(a, packet(), {})
        a["judgments"] = []
        self.assertEqual(validate_submission(a, packet(), {})["decision"], "abstain")
        a["missing"] = []
        with self.assertRaises(ValueError): validate_submission(a, packet(), {})

    def test_abstention_and_answer_reject_null_and_placeholder_judgments_with_actionable_error(self):
        for decision in ("abstain", "answer"):
            for label in (None, "", "无法判定（缺证据）"):
                a = answer(); a["decision"] = decision; a["judgments"][0]["label"] = label
                with self.assertRaisesRegex(ValueError, r"judgments 必须改为 \[\].*理由放 summary.*具体缺项放 missing"):
                    validate_submission(a, packet(), {}, question=decision == "answer")
                a["judgments"] = []
                self.assertEqual(validate_submission(a, packet(), {}, question=decision == "answer")["judgments"], [])

    def test_no_candidate_from_unread_tail(self):
        p = packet()
        access = {"evidence": {"unit-evidence": [[0, 8]]},
                  "rules": {"unit-rule@1": [[0, len(_json(p["rules"][0]))]]}}
        with self.assertRaisesRegex(ValueError, "unread"):
            validate_submission(answer(), p, {}, access=access)

    def test_cross_period_evidence_cannot_support_current_candidate(self):
        p = packet(); p["evidence"][0]["scope"]["time"] = "2020-01-01"
        with self.assertRaisesRegex(ValueError, "object, time and scenario"):
            validate_submission(answer(), p, {})

    def test_question_cannot_create_new_label(self):
        a = answer(); a["decision"] = "answer"
        with self.assertRaisesRegex(ValueError, r"judgments 必须改为 \[\]"):
            validate_submission(a, packet(), {}, question=True)
        a["judgments"] = []
        self.assertEqual(validate_submission(a, packet(), {}, question=True)["decision"], "answer")

    def test_calculation_receipts_cannot_be_forged_or_failed(self):
        a = answer(); a["calculation_refs"] = ["bad"]
        with self.assertRaisesRegex(ValueError, "unknown calculation"):
            validate_submission(a, packet(), {})
        p = packet(); receipt = add_calculation(p, status="missing_input")
        a["calculation_refs"] = [receipt["receipt_id"]]
        with self.assertRaisesRegex(ValueError, "failed or incomplete"):
            validate_submission(a, p, {receipt["receipt_id"]: receipt})

    def test_deterministic_label_must_equal_matching_tool_result(self):
        p = packet(); p["rules"][0].update(kind="deterministic", method_id="stability_gb", allowed_outputs=["不稳定", "稳定"])
        a = answer(); a["judgments"][0]["label"] = "不稳定"
        with self.assertRaisesRegex(ValueError, "matching successful"):
            validate_submission(a, p, {})
        receipt = add_calculation(p)
        a["calculation_refs"] = [receipt["receipt_id"]]
        receipts = {receipt["receipt_id"]: receipt}
        self.assertEqual(validate_submission(a, p, receipts)["judgments"][0]["label"], "不稳定")
        a["judgments"][0]["label"] = "稳定"
        with self.assertRaisesRegex(ValueError, "matching successful"):
            validate_submission(a, p, receipts)

    def test_numeric_output_name_is_not_compared_to_numeric_value(self):
        p = packet(); p["rules"][0].update(kind="deterministic", method_id="stability_gb", allowed_outputs=["稳定系数Fs"])
        a = answer(); a["judgments"][0]["label"] = "稳定系数Fs"
        receipt = add_calculation(p, value=1.234)
        a["calculation_refs"] = [receipt["receipt_id"]]
        self.assertEqual(validate_submission(a, p, {receipt["receipt_id"]: receipt})["judgments"][0]["label"], "稳定系数Fs")

    def test_receipt_from_other_rule_or_revision_cannot_support_judgment(self):
        for rid, revision in (("other-rule", 1), ("unit-rule", 2)):
            p = packet(); p["rules"][0].update(kind="deterministic", method_id="stability_gb", allowed_outputs=["不稳定"])
            a = answer(); a["judgments"][0]["label"] = "不稳定"
            receipt = add_calculation(p, rule_id=rid, revision=revision)
            a["calculation_refs"] = [receipt["receipt_id"]]
            with self.assertRaisesRegex(ValueError, "matching successful"):
                validate_submission(a, p, {receipt["receipt_id"]: receipt})
        receipt = add_calculation(p)
        receipt["inputs"] = {"fs": 100.0}
        a["calculation_refs"] = [receipt["receipt_id"]]
        with self.assertRaisesRegex(ValueError, "frozen rule or inputs"):
            validate_submission(a, p, {receipt["receipt_id"]: receipt})

    def test_snapshot_rejects_nonfinite_values_duplicate_ids_and_unbound_requests(self):
        p = packet(); p["evidence"][0]["value"] = float("nan")
        with self.assertRaises(ValueError): validate_packet(p)
        p = packet(); p["evidence"].append(copy.deepcopy(p["evidence"][0]))
        with self.assertRaises(ValueError): validate_packet(p)
        p = packet(); p["calculation_requests"] = [{"request_id": "r", "method_id": "m", "inputs": {}, "evidence_ids": []}]
        with self.assertRaises(ValueError): validate_packet(p)


class FrozenAssessmentToolsTests(unittest.TestCase):
    def setUp(self):
        (ROOT / ".tmp").mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix="assessment-agent-", dir=ROOT / ".tmp")
        self.base = Path(self.temp.name)
        self.workspace = self.base / "workspace"; self.workspace.mkdir()
        self.control = self.base / "control"; self.control.mkdir()
        self.p = packet()
        self.write_packet()

    def tearDown(self): self.temp.cleanup()

    def write_packet(self):
        dump(self.workspace / "packet.json", self.p)
        dump(self.control / "protocol.json", {"packet_hash": packet_hash(self.p), "question": ""})

    def read_all(self):
        tool_operation(self.workspace, "get_case_evidence", {"evidence_id": "unit-evidence"})
        tool_operation(self.workspace, "get_rule_context", {"rule_id": "unit-rule", "revision": 1})

    def test_paginated_read_has_full_coverage_not_silent_truncation(self):
        self.p["evidence"][0]["quote"] = "甲" * 30000 + "反证：无整体变形"
        self.write_packet()
        first = tool_operation(self.workspace, "get_case_evidence", {"evidence_id": "unit-evidence", "char_count": 24000})
        self.assertEqual(first["next_char"], 24000)
        last = tool_operation(self.workspace, "get_case_evidence", {"evidence_id": "unit-evidence", "start_char": first["next_char"]})
        self.assertIsNone(last["next_char"])
        self.assertTrue(last["text"].endswith("反证：无整体变形"))

    def test_batch_reads_29_evidence_items_without_29_tool_calls(self):
        self.p["evidence"] += [{**copy.deepcopy(self.p["evidence"][0]), "evidence_id": f"evidence-{i}"} for i in range(28)]
        self.write_packet()
        offset, seen, calls = 0, [], 0
        while offset is not None:
            batch = tool_operation(self.workspace, "get_case_evidence", {"offset": offset, "limit": 12})
            seen.extend(r["evidence_id"] for r in batch["items"])
            self.assertTrue(all(r["next_char"] is None for r in batch["items"]))
            offset = batch["next_offset"]; calls += 1
        self.assertEqual((len(set(seen)), calls), (29, 3))
        tool_operation(self.workspace, "get_rule_context", {"rule_id": "unit-rule", "revision": 1})
        self.assertTrue(tool_operation(self.workspace, "submit_assessment", {"assessment": answer()})["accepted"])

    def test_batch_budget_exposes_both_tail_and_unread_entry_cursor(self):
        self.p["evidence"][0]["quote"] += "甲" * 30000
        self.p["evidence"].append({**copy.deepcopy(self.p["evidence"][0]), "evidence_id": "second", "quote": "末条"})
        self.write_packet()
        batch = tool_operation(self.workspace, "get_case_evidence", {"offset": 0, "limit": 12})
        self.assertEqual(len(batch["items"]), 1)
        self.assertEqual(batch["items"][0]["next_char"], 24000)
        self.assertEqual(batch["next_offset"], 1)
        self.assertEqual(tool_operation(self.workspace, "get_case_evidence", {"offset": 1})["items"][0]["text"], "末条")
        tool_operation(self.workspace, "get_rule_context", {"rule_id": "unit-rule", "revision": 1})
        self.assertFalse(tool_operation(self.workspace, "submit_assessment", {"assessment": answer()})["accepted"])
        tool_operation(self.workspace, "get_case_evidence", {"evidence_id": "unit-evidence", "start_char": 24000})
        self.assertTrue(tool_operation(self.workspace, "submit_assessment", {"assessment": answer()})["accepted"])
        for args in ({"offset": -1}, {"offset": 3}, {"limit": 13}, {"offset": True}):
            with self.assertRaisesRegex(ValueError, "batch range"):
                tool_operation(self.workspace, "get_case_evidence", args)

    def test_submit_one_correction_and_freeze_hash(self):
        self.read_all()
        a = answer(); a["support"][0]["quote"] = "不存在的文字"
        rejected = tool_operation(self.workspace, "submit_assessment", {"assessment": a})
        self.assertFalse(rejected["accepted"])
        self.assertEqual(rejected["corrections_left"], 1)
        accepted = tool_operation(self.workspace, "submit_assessment", {"assessment": answer()})
        self.assertTrue(accepted["accepted"])
        self.assertEqual(tool_operation(self.workspace, "submit_assessment", {"assessment": answer()}), accepted)
        changed = answer(); changed["summary"] = "changed"
        with self.assertRaisesRegex(ValueError, "already submitted"):
            tool_operation(self.workspace, "submit_assessment", {"assessment": changed})
        self.p["evidence"][0]["quote"] += "changed"
        dump(self.workspace / "packet.json", self.p)
        with self.assertRaisesRegex(ValueError, "changed"):
            tool_operation(self.workspace, "get_case_evidence", {})

    def test_arbitrary_inputs_and_unknown_tools_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "verified frozen"):
            tool_operation(self.workspace, "calculate", {"request_id": "invented", "inputs": {"fs": 100}})
        with self.assertRaisesRegex(ValueError, "unknown assessment tool"):
            tool_operation(self.workspace, "shell", {"command": "anything"})

    def test_calculation_uses_frozen_values_even_if_agent_supplies_other_values(self):
        self.p["rules"].append({"rule_id": "calculation-rule", "revision": 2, "kind": "deterministic", "method_id": "stability_gb"})
        add_calculation(self.p, rule_id="calculation-rule", revision=2)
        self.write_packet(); self.read_all()
        with patch("slopekg.assessment.assessment_calculations.calculate", return_value={"status": "ok", "value": "不稳定"}) as calc:
            result = tool_operation(self.workspace, "calculate", {"request_id": "c", "inputs": {"fs": 500}})
        calc.assert_called_once_with("stability_gb", {"fs": 1.0})
        self.assertEqual(result["inputs"], {"fs": 1.0})
        self.assertEqual((result["rule_id"], result["rule_revision"]), ("calculation-rule", 2))

    def test_prepare_does_not_access_credentials_or_launch_model(self):
        profile = ModelProfile(name="unit", base_url="https://api.deepseek.com", credential_endpoint="https://api.deepseek.com",
                               model="deepseek-chat", api_key_env="SLOPEKG_UNIT_TEST_UNUSED")
        with patch("slopekg.assessment.assessment_agent.AgentGateway", side_effect=AssertionError("must not launch")):
            result = run_assessment(replace(PATHS, output_dir=self.base), packet(), profile=profile, prepare_only=True)
        self.assertEqual(result["status"], "prepared")
        saved = json.loads((Path(result["run_dir"]) / "workspace/packet.json").read_text(encoding="utf-8"))
        self.assertEqual(saved, packet())

    def test_question_requires_same_snapshot(self):
        with self.assertRaisesRegex(ValueError, "exact input snapshot"):
            run_assessment(replace(PATHS, output_dir=self.base), packet(), question="为什么？",
                           previous_result={"status": "completed", "packet_hash": "different"})

    def test_followup_to_answer_preserves_receipts_and_forbids_new_judgments(self):
        p = packet()
        p["rules"].append({"rule_id": "calculation-rule", "revision": 1, "kind": "deterministic", "method_id": "stability_gb"})
        receipt = add_calculation(p, rule_id="calculation-rule")
        a = answer(); a.update(decision="answer", judgments=[], calculation_refs=[receipt["receipt_id"]])
        previous = {"status": "completed", "packet_hash": packet_hash(p), "assessment": a, "calculations": [receipt]}
        profile = ModelProfile(name="unit", base_url="https://api.deepseek.com", credential_endpoint="https://api.deepseek.com",
                               model="deepseek-chat", api_key_env="SLOPEKG_UNIT_TEST_UNUSED")
        for question in ("再解释来源。", "继续说明限制。"):
            with patch("slopekg.assessment.assessment_agent.AgentGateway", side_effect=AssertionError("must not launch")):
                run = run_assessment(replace(PATHS, output_dir=self.base), p, profile=profile,
                                     question=question, previous_result=previous, prepare_only=True)
            self.assertEqual(run["status"], "prepared")
            workspace = Path(run["run_dir"]) / "workspace"
            state = json.loads((workspace.parent / "control/tool-state.json").read_text(encoding="utf-8"))
            self.assertEqual(state["calculations"][receipt["receipt_id"]], receipt)
            tool_operation(workspace, "get_case_evidence", {"offset": 0})
            tool_operation(workspace, "get_rule_context", {"rule_id": "unit-rule", "revision": 1})
            invalid = copy.deepcopy(a); invalid["judgments"] = answer()["judgments"]
            self.assertFalse(tool_operation(workspace, "submit_assessment", {"assessment": invalid})["accepted"])
            submitted = tool_operation(workspace, "submit_assessment", {"assessment": a})
            self.assertTrue(submitted["accepted"])
            previous = {"status": "completed", "packet_hash": run["packet_hash"],
                        "assessment": submitted["assessment"], "calculations": [receipt]}

    def test_followup_revalidates_answer_provenance(self):
        a = answer(); a.update(decision="answer", judgments=[])
        previous = {"status": "completed", "packet_hash": packet_hash(packet()), "assessment": a, "calculations": []}
        for mutate in (lambda value: value["assessment"]["support"][0].update(quote="并不存在的原句"),
                       lambda value: value["assessment"]["rule_refs"][0].update(revision=2),
                       lambda value: value["assessment"]["calculation_refs"].append("forged")):
            invalid = copy.deepcopy(previous); mutate(invalid)
            with self.assertRaises(ValueError):
                run_assessment(replace(PATHS, output_dir=self.base), packet(), question="继续解释。",
                               previous_result=invalid, prepare_only=True)


class AssessmentGatewayTests(unittest.TestCase):
    def test_default_capability_is_still_recognition(self):
        profile = ModelProfile(name="unit", base_url="https://api.deepseek.com", credential_endpoint="https://api.deepseek.com",
                               model="deepseek-chat", api_key_env="SLOPEKG_UNIT_TEST_UNUSED")
        self.assertEqual(AgentGateway(profile, ROOT, ROOT / ".tmp").allowed_tools, DOCUMENT_TOOLS)
        self.assertEqual(AgentGateway(profile, ROOT, ROOT / ".tmp", allowed_tools=ASSESSMENT_TOOLS).allowed_tools, ASSESSMENT_TOOLS)
        with self.assertRaises(ValueError): AgentGateway(profile, ROOT, ROOT / ".tmp", allowed_tools={"shell"})

    def test_assessment_keeps_receipts_and_session_without_full_exchange(self):
        from slopekg.assessment import assessment_agent

        profile = ModelProfile(name="unit", base_url="https://api.deepseek.com",
                               credential_endpoint="https://api.deepseek.com", model="deepseek-chat",
                               api_key_env="SLOPEKG_UNIT_TEST_UNUSED")
        raw = b'data: {"choices":[{"finish_reason":"stop"}],"usage":{"total_tokens":7}}\n\ndata: [DONE]\n\n'
        class Upstream(io.BytesIO): status = 200
        class FinishedProcess:
            returncode = 0
            def poll(self): return 0
            def wait(self, timeout=None): return 0

        def gateway(*args, **kwargs):
            return AgentGateway(*args, **kwargs, transport=lambda *_a, **_k: Upstream(raw))

        def sdk_stub(command, **kwargs):
            spec = json.loads(Path(command[-1]).read_text(encoding="utf-8"))
            request = urllib.request.Request(spec["gateway_url"] + "/chat/completions",
                data=json.dumps({"model": profile.model, "messages": [{"role": "user", "content": "synthetic"}]}).encode(),
                headers={"Authorization": "Bearer " + kwargs["env"]["SLOPEKG_GATEWAY_TOKEN"],
                         "Content-Type": "application/json"})
            with urllib.request.urlopen(request, timeout=5) as response:
                self.assertEqual(response.read(), raw)
            workspace = Path(spec["workspace"])
            tool_operation(workspace, "get_case_evidence", {"offset": 0})
            tool_operation(workspace, "get_rule_context", {"rule_id": "unit-rule", "revision": 1})
            self.assertTrue(tool_operation(workspace, "submit_assessment", {"assessment": answer()})["accepted"])
            session = Path(spec["dsh_home"]) / "sessions/synthetic/session.jsonl"
            session.parent.mkdir(parents=True)
            session.write_bytes(b'{"synthetic_session":true}\n')
            return FinishedProcess()

        (ROOT / ".tmp").mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="assessment-retention-", dir=ROOT / ".tmp") as folder:
            base = Path(folder)
            node, modules = base / "node.exe", base / "modules"
            node.touch(); modules.mkdir()
            original_load = assessment_agent._load
            def load(path, *args):
                if path == ROOT / ".private/agent-runtime/runtime.json":
                    return {"node": str(node), "modules": str(modules)}
                return original_load(path, *args)

            with patch("slopekg.assessment.assessment_agent._load", side_effect=load), \
                 patch("slopekg.assessment.assessment_agent.AgentGateway", side_effect=gateway), \
                 patch("slopekg.DSHscan.gateway.CompatibleVisionClient._key", return_value="test-only"), \
                 patch("slopekg.assessment.assessment_agent.subprocess.Popen", side_effect=sdk_stub):
                result = run_assessment(replace(PATHS, output_dir=base), packet(), profile=profile)
            self.assertEqual(result["status"], "completed", result["errors"])
            self.assertEqual(result["usage"]["total_tokens"], 7)
            control = Path(result["run_dir"]) / "control"
            self.assertEqual({p.name for p in (control / "exchanges").iterdir()}, {"0001.receipt.json", "receipts.json"})
            receipt = json.loads((control / "exchanges/0001.receipt.json").read_text(encoding="utf-8"))
            self.assertEqual(receipt["status"], "complete")
            self.assertEqual(len(receipt["request_sha256"]), 64)
            self.assertEqual((control / "dsh-home/sessions/synthetic/session.jsonl").read_bytes(),
                             b'{"synthetic_session":true}\n')

    def test_full_exchange_capture_and_output_ceiling(self):
        profile = ModelProfile(name="unit", base_url="https://api.deepseek.com", credential_endpoint="https://api.deepseek.com",
                               model="deepseek-chat", api_key_env="SLOPEKG_UNIT_TEST_UNUSED", max_output_tokens=1)
        raw = b'data: {"choices":[{"delta":{"content":"ok"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n'
        class Upstream(io.BytesIO): status = 200
        class Handler:
            wfile = io.BytesIO()
            def send_response(self, *_): pass
            def send_header(self, *_): pass
            def end_headers(self): pass
        with tempfile.TemporaryDirectory() as folder:
            gateway = AgentGateway(profile, ROOT, Path(folder), allowed_tools=ASSESSMENT_TOOLS,
                                   capture_exchange=True, transport=lambda *_a, **_k: Upstream(raw))
            gateway._key = "test-only"
            receipt = {"number": 1}; gateway.receipts.append(receipt)
            gateway.forward(Handler(), {"model": profile.model, "messages": [{"role": "user", "content": "完整请求"}], "max_tokens": 1}, receipt)
            saved = json.loads((Path(folder) / "0001.request.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["max_tokens"], profile.max_output_tokens)
            self.assertEqual((Path(folder) / "0001.response.sse").read_bytes(), raw)
            self.assertNotIn("test-only", _json(saved))
            self.assertEqual(receipt["status"], "complete")


if __name__ == "__main__": unittest.main()
