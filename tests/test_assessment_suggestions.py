"""Review suggestions must never become confirmed evidence or an assessment."""
from copy import deepcopy
import unittest
from unittest.mock import Mock, patch

from slopekg.assessment.assessment_suggestions import scope_hint, suggest
from slopekg.assessment.hybrid_assessment import HybridAssessment


def evidence(key, **changes):
    return {"evidence_id": key, "admissible": True, "identity_ready": True,
            "source_kind": "document_excerpt", "label": "坡段崩塌", "binding_id": "s1",
            "snapshot_id": "doc", "field": "现场迹象", "value": "松动",
            "quote": "坡顶发现松动岩块，有掉块。", "reported_scope": {"scope": "坡顶"}, **changes}


def rule(key, **changes):
    return {"id": key, "revision": 3, "title": "崩塌发育程度表", "branch": "standard",
            "hazard_types": ["崩塌"], "output_kind": "development", "kind": "qualitative",
            "mode": "context", "source_status": "current", **changes}


class SuggestionTests(unittest.TestCase):
    def test_legacy_hints_do_not_turn_scenarios_into_observation_dates(self):
        row = evidence("r", reported_scope={"scope": "危岩体", "time": "暴雨工况", "condition": "滑移式"})
        original = deepcopy(row)
        text = scope_hint(row)
        self.assertIn("工况线索：暴雨工况", text)
        self.assertNotIn("观测时间", text)
        self.assertIn("危岩体", text)
        self.assertIn("滑移式", text)
        self.assertEqual(row, original)
        self.assertIn("时间线索：2024年5月", scope_hint(evidence("d", reported_scope={"time": "2024年5月"})))

    def test_report_date_does_not_supply_missing_observation_date(self):
        row = evidence("a", reported_scope={}, fact_scope={"report_time": {"raw": "2023年"}})
        self.assertEqual(scope_hint(row), "报告时间：2023年")
        self.assertIn("观测时间", "".join(suggest([row], [rule("r")])["gaps"]))

    def test_only_current_qualitative_rules_for_the_directly_named_hazard(self):
        unavailable = [{"mode": "disabled"}, {"source_status": "unavailable"}, {"source_stale": True},
                       {"stale": True}, {"latest_revision": 4}, {"kind": "incomplete"},
                       {"branch": "calculation"}, {"context_available": False}, {"hazard_types": ["滑坡"]}]
        rules = [rule(str(i), **change) for i, change in enumerate(unavailable)] + [rule("ok")]
        result = suggest([evidence("a")], rules)
        self.assertEqual(result["rule_ids"], ["ok"])
        self.assertIn("第3版", "".join(result["reasons"]))
        self.assertFalse(suggest([evidence("a")], rules[:-1])["evidence_ids"])
        self.assertFalse(suggest([], rules)["rule_ids"])

    def test_different_objects_parts_snapshots_and_scenarios_are_separate(self):
        first = evidence("a", reported_scope={"scope": "坡顶", "time": "天然工况"})
        others = [dict(first, evidence_id=str(i), **changes) for i, changes in enumerate([
            {"binding_id": "s2"}, {"snapshot_id": "another"},
            {"reported_scope": {"scope": "坡脚", "time": "天然工况"}},
            {"reported_scope": {"scope": "坡顶", "time": "暴雨工况"}},
            {"fact_scope": {"observation_time": {"raw": "2024年"}}}])]
        result = suggest([first, *others], [rule("r")])
        self.assertEqual(result["evidence_ids"], ["a"])
        self.assertIn("分开核对", "".join(result["gaps"]))

    def test_keep_counterevidence_and_flag_disagreement(self):
        result = suggest([evidence("a"), evidence("b", value="无松动", quote="未见异常。"),
                          evidence("c", admissible=False), evidence("d", issues=["争议"]),
                          evidence("e", identity_ready=False)], [rule("r")])
        self.assertEqual(result["evidence_ids"], ["a", "b"])
        self.assertIn("不同取值", "".join(result["gaps"]))
        self.assertIn("3 条记录", "".join(result["gaps"]))

    def test_do_not_merge_mixed_scenarios_in_one_excerpt(self):
        row = evidence("x", reported_scope={"time": "天然工况、暴雨工况"})
        result = suggest([row], [rule("r")])
        self.assertFalse(result["evidence_ids"])
        self.assertIn("不同工况", "".join(result["gaps"]))

    def test_different_hazards_at_same_scope_require_clarification(self):
        rows = [evidence("a"), evidence("b", field="灾害类型", value="滑坡")]
        result = suggest(rows, [rule("r"), rule("s", hazard_types=["滑坡"])])
        self.assertFalse(result["evidence_ids"])
        self.assertIn("多种灾害", "".join(result["gaps"]))

    def test_local_factors_and_planned_measures_do_not_trigger_grades_or_trial(self):
        rows = [evidence("a", field="局部危岩稳定性系数", value=1.1),
                evidence("b", field="处治方案"), evidence("c", reported_scope={"role": "design"})]
        result = suggest(rows, [rule("r"), rule("calc", mode="trial", kind="deterministic")])
        self.assertFalse(result["evidence_ids"])
        self.assertFalse(result["rule_ids"])
        self.assertIn("整坡风险", "".join(result["gaps"]))

    def test_field_notes_require_adoption_and_only_route_to_observation_checks(self):
        notes = [evidence(s, field="备注", label="", field_code="remarks", source_kind="field_observation",
                          review_status=s, quote="后缘出现裂缝。") for s in ("pending", "rejected", "human_adopted")]
        rules = [rule("macro", branch="macro", hazard_types=["边坡"], output_kind="deformation_possible"),
                 rule("risk", branch="macro", hazard_types=["边坡"], output_kind="risk")]
        result = suggest(notes, rules)
        self.assertEqual(result["evidence_ids"], ["human_adopted"])
        self.assertEqual(result["rule_ids"], ["macro"])

    def test_archived_values_are_distinct_from_unusable_evidence(self):
        row = evidence('a', attribute_record_id='height1', review_status='archive_adopted')
        only = suggest([row], [rule('r')])
        self.assertEqual(only['evidence_ids'], [])
        self.assertIn('档案采用值未自动勾选', ''.join(only['gaps']))
        self.assertNotIn('归属', ''.join(only['gaps']))
        mixed = suggest([row, evidence('b', admissible=False)], [rule('r')])
        self.assertIn('1 条记录的归属', ''.join(mixed['gaps']))

    def test_dictionary_classification_alone_cannot_create_observation(self):
        rows = [evidence("a", label="块体", field="裂缝 / 长度", quote="长度约7米"),
                evidence("b", label="块体", field="破坏形式", quote="滑移式崩塌危岩体")]
        rules = [rule("m", branch="macro", hazard_types=["边坡"], output_kind="deformation_possible")]
        self.assertFalse(suggest(rows, rules)["rule_ids"])

    def test_display_hints_are_absent_from_the_frozen_source_selection(self):
        api = HybridAssessment.__new__(HybridAssessment)
        api.paths, api.runner = Mock(), Mock()
        raw = {"value": "有", "time": "暴雨工况", "role": "observed"}
        fact = {"raw": raw, "field_label": "裂缝", "issues": [],
                "evidence": [{"physical_page": 2, "quote": "后缘出现裂缝"}]}
        binding = {"id": "b", "revision": 1, "source_hash": "hash", "identity_ready": True,
                   "label": "坡段崩塌", "identity_issues": [], "versions": [
                       {"id": "v", "document": "记录", "pdf_url": "local", "object": {"facts": [fact]}}]}
        detail = {"sources": [binding], "identity": {"revision": 1}, "slope": {"id": "s"}}
        with patch("slopekg.library.slope_library.detail", return_value=detail), \
                patch("slopekg.library.slope_attributes.adopted_evidence", return_value=[]), \
                patch("slopekg.assessment.assessment_rule_library.catalog", return_value={"entries": [rule("r")]}):
            shown = api.sources("s")
            frozen = api._selection("s")
        self.assertEqual(shown["selection_version"], frozen["selection_version"])
        self.assertEqual(shown["suggestions"]["rule_ids"], ["r"])
        self.assertIn("暴雨工况", shown["evidence"][0]["scope_hint"])
        self.assertNotIn("scope_hint", frozen["evidence"][0])
        self.assertNotIn("suggestions", frozen)
        self.assertNotIn("review_status", shown["evidence"][0])
        api.runner.assert_not_called()
