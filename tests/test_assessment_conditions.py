"""Synthetic protocol attacks, not an engineering validation of the labels."""
import copy
import unittest

from slopekg.assessment.assessment_agent import validate_packet, validate_submission, _json
from slopekg.assessment.assessment_conditions import (
    LOW_RULE_ID,
    LOW_LABEL,
    SOURCE_SHA256,
    SCREENING_RULE_IDS,
    get_policy,
)


def packet():
    scope = {"subject": "synthetic", "time": "2026-11-01/2026-11-10", "scenario": "natural"}
    low = {"rule_id": LOW_RULE_ID, "revision": 2, "kind": "qualitative", "mode": "context",
           "allowed_outputs": [LOW_LABEL], "sources": [{"sha256": SOURCE_SHA256}]}
    low["evaluation_policy"] = get_policy(low)
    return {"case_id": "condition-protocol-test", "scope": scope,
            "rules": [low] + [{"rule_id": rid, "revision": 2, "kind": "qualitative", "mode": "context",
                                "allowed_outputs": ["大变形可能"], "auto_included": True} for rid in SCREENING_RULE_IDS],
            "evidence": [{"evidence_id": "e1", "scope": copy.deepcopy(scope),
                          "quote": "合成协议测试：核对记录A支持条件，核对记录B不支持条件。"}],
            "calculation_requests": []}


def ref(contrary=False):
    return {"evidence_id": "e1", "quote": "核对记录B不支持条件" if contrary else "核对记录A支持条件",
            "reason": "仅供协议测试，不代表工程结论"}


def answer(p=None, mode="existing"):
    p = p or packet()
    conditions = [{"condition_id": c["id"], "status": "met", "support": [ref()],
                   "counterevidence": [], "reason": "合成核对结果"}
                  for c in get_policy(p["rules"][0])["conditions"]
                  if "facilities_modes" not in c or mode in c["facilities_modes"]]
    return {"decision": "propose", "summary": "合成条件齐全，提出待复核候选。",
            "judgments": [{"rule_id": LOW_RULE_ID, "revision": 2, "label": LOW_LABEL, "reason": "逐项核对"}],
            "support": [ref()], "counterevidence": [], "missing": [], "calculation_refs": [],
            "rule_refs": [{"rule_id": r["rule_id"], "revision": r["revision"]} for r in p["rules"]],
            "rule_checks": [{"rule_id": LOW_RULE_ID, "revision": 2, "facilities_mode": mode,
                             "conditions": conditions}]}


def condition(a, cid):
    return next(c for c in a["rule_checks"][0]["conditions"] if c["condition_id"] == cid)


class LowConditionTests(unittest.TestCase):
    def test_complete_candidate_is_enriched_by_server_and_roundtrips(self):
        p, a = packet(), answer()
        a["rule_checks"][0].update(outcome="forged", policy_id="editable")
        condition(a, "creep_confirmed").update(title="fake", group="fake")
        result = validate_submission(a, p, {})
        check = result["rule_checks"][0]
        self.assertEqual(check["outcome"], "candidate")
        self.assertEqual(check["policy_id"], "project-creep-low/1")
        self.assertEqual(condition(result, "creep_confirmed")["group"], "适用前提")
        self.assertEqual(validate_submission(result, p, {}), result)

    def test_removing_client_policy_or_rows_cannot_bypass(self):
        for mutation in (lambda a: a.pop("rule_checks"), lambda a: a["rule_checks"][0]["conditions"].pop()):
            p, a = packet(), answer()
            p["rules"][0].pop("evaluation_policy")
            mutation(a)
            with self.assertRaisesRegex(ValueError, "rule_checks"):
                validate_submission(a, p, {})

    def test_unknown_is_pending_and_cannot_be_no_match_or_low(self):
        for cid in ("trend_multiple_periods", "screen_deformation_color", "evidence_consistent"):
            a = answer()
            condition(a, cid).update(status="unknown", support=[], reason="尚缺对应调查记录")
            with self.assertRaisesRegex(ValueError, "候选被阻断"):
                validate_submission(a, packet(), {})
            a.update(decision="no_match", judgments=[])
            with self.assertRaisesRegex(ValueError, "no_match不能"):
                validate_submission(a, packet(), {})
            a.update(decision="abstain", missing=["缺对应调查记录"])
            self.assertEqual(validate_submission(a, packet(), {})["rule_checks"][0]["outcome"], "needs_review")

    def test_explicit_false_can_be_no_match_without_invented_missing(self):
        a = answer()
        condition(a, "trend_nonaccelerating").update(status="not_met", support=[ref(True)])
        a.update(decision="no_match", judgments=[])
        result = validate_submission(a, packet(), {})
        self.assertEqual(result["missing"], [])
        self.assertEqual(result["judgments"], [])
        self.assertEqual(result["rule_checks"][0]["outcome"], "no_match")

    def test_false_cannot_be_based_on_absence_of_evidence(self):
        a = answer()
        condition(a, "trend_nonaccelerating").update(status="not_met", support=[])
        a.update(decision="no_match", judgments=[])
        with self.assertRaisesRegex(ValueError, "原文依据"):
            validate_submission(a, packet(), {})

    def test_conflict_requires_both_sides_and_is_pending(self):
        a = answer()
        condition(a, "evidence_consistent").update(status="conflict")
        a.update(decision="abstain", judgments=[], missing=["调查与量测结论冲突"])
        with self.assertRaisesRegex(ValueError, "both supporting"):
            validate_submission(a, packet(), {})
        condition(a, "evidence_consistent")["counterevidence"] = [ref(True)]
        self.assertEqual(validate_submission(a, packet(), {})["rule_checks"][0]["outcome"], "needs_review")

    def test_absent_and_mixed_facilities_require_alternative_checks(self):
        for mode in ("absent", "mixed"):
            a = answer(mode=mode)
            self.assertEqual(validate_submission(a, packet(), {})["rule_checks"][0]["outcome"], "candidate")
            a["rule_checks"][0]["conditions"] = [c for c in a["rule_checks"][0]["conditions"]
                                                if c["condition_id"] != "natural_drainage_checked"]
            with self.assertRaisesRegex(ValueError, "each required condition"):
                validate_submission(a, packet(), {})
        a = answer(mode="unknown")
        condition(a, "facilities_inventory").update(status="unknown", support=[], reason="尚未调查设施存在情况")
        a.update(decision="abstain", judgments=[], missing=["设施存在情况待调查"])
        self.assertEqual(validate_submission(a, packet(), {})["rule_checks"][0]["outcome"], "needs_review")

    def test_scope_and_forged_quote_checked_for_both_sides(self):
        for wrong_scope in (False, True):
            p, a = packet(), answer()
            condition(a, "evidence_consistent").update(status="conflict", counterevidence=[ref(True)])
            a.update(decision="abstain", judgments=[], missing=["意见冲突"])
            if wrong_scope:
                p["evidence"].append({**p["evidence"][0], "evidence_id": "old", "scope": {"time": "old"}})
                condition(a, "evidence_consistent")["counterevidence"][0]["evidence_id"] = "old"
            else:
                condition(a, "evidence_consistent")["counterevidence"][0]["quote"] = "捏造原句"
            with self.assertRaisesRegex(ValueError, "condition (quote|evidence)"):
                validate_submission(a, p, {})

    def test_edited_allowed_outputs_and_source_are_not_authority(self):
        for mutation in (lambda r: r.update(allowed_outputs=["低风险"]),
                         lambda r: r.update(sources=[{"sha256": "old-source"}]),
                         lambda r: r.update(kind="deterministic")):
            p = packet(); mutation(p["rules"][0])
            with self.assertRaises(ValueError): validate_packet(p)
            with self.assertRaises(ValueError): validate_submission(answer(), p, {})

    def test_all_prerequisite_rules_must_be_frozen_cited_and_read(self):
        p = packet(); p["rules"].pop()
        with self.assertRaisesRegex(ValueError, "五条"):
            validate_packet(p)
        a = answer(); a["rule_refs"].pop()
        with self.assertRaisesRegex(ValueError, "引用并读取"):
            validate_submission(a, packet(), {})
        p, a = packet(), answer()
        access = {"evidence": {"e1": [[0, len(p["evidence"][0]["quote"])]]},
                  "rules": {f"{r['rule_id']}@2": [[0, len(_json(r))]] for r in p["rules"]}}
        access["rules"].pop(f"{SCREENING_RULE_IDS[-1]}@2")
        with self.assertRaisesRegex(ValueError, "unread"):
            validate_submission(a, p, {}, access=access)

    def test_possible_deformation_is_not_upgraded_and_blocks_low(self):
        p, a = packet(), answer()
        a["judgments"].append({"rule_id": SCREENING_RULE_IDS[1], "revision": 2,
                               "label": "大变形可能", "reason": "合成原文可能迹象"})
        with self.assertRaisesRegex(ValueError, "不能同时"):
            validate_submission(a, p, {})
        condition(a, "screen_deformation_large").update(status="unknown", support=[], reason="需复核大变形可能")
        a["judgments"].pop(0)
        a["missing"] = ["大变形可能需核查"]
        result = validate_submission(a, p, {})
        self.assertEqual(result["judgments"][0]["label"], "大变形可能")
        self.assertEqual(result["rule_checks"][0]["outcome"], "needs_review")

    def test_inapplicable_is_not_a_risk_label(self):
        a = answer()
        condition(a, "deformation_stage").update(status="not_met", support=[ref(True)])
        condition(a, "creep_confirmed").update(status="unknown", support=[])
        a.update(decision="no_match", judgments=[])
        self.assertEqual(validate_submission(a, packet(), {})["rule_checks"][0]["outcome"], "not_applicable")

    def test_no_match_does_not_silently_cover_other_manual_rules(self):
        p, a = packet(), answer()
        p["rules"].append({"rule_id": "unexamined", "revision": 1, "kind": "qualitative"})
        condition(a, "trend_nonaccelerating").update(status="not_met", support=[ref(True)])
        a.update(decision="no_match", judgments=[])
        with self.assertRaisesRegex(ValueError, "其它手动选用规则"):
            validate_submission(a, p, {})

    def test_old_incomplete_revision_and_followup_remain_compatible(self):
        p = packet(); p["rules"] = [p["rules"][0]]
        p["rules"][0].update(kind="incomplete", revision=1, allowed_outputs=[], sources=[])
        self.assertIsNone(get_policy(p["rules"][0]))
        a = {"decision": "abstain", "summary": "旧版缺条文", "judgments": [], "support": [],
             "counterevidence": [], "missing": ["缺低风险正文"], "rule_refs": [], "calculation_refs": []}
        self.assertEqual(validate_submission(a, p, {})["decision"], "abstain")
        a.update(decision="answer", summary="仅解释旧结果", rule_checks=[])
        self.assertEqual(validate_submission(a, packet(), {}, question=True)["rule_checks"], [])
        a["rule_checks"] = answer()["rule_checks"]
        with self.assertRaisesRegex(ValueError, "不得提交新的rule_checks"):
            validate_submission(a, packet(), {}, question=True)


if __name__ == "__main__":
    unittest.main()
