"""Suggestions are a projection of approved, typed archive rows only."""
from copy import deepcopy
import unittest

from slopekg.assessment.assessment_suggestions import scope_hint, suggest
from slopekg.assessment.evidence_contract import normalize_fact_scope
from tests import test_hybrid_assessment as fixtures


def evidence(key, **changes):
    scope = normalize_fact_scope({"subject":{"part_raw":""}, "scope_kind":"whole", "stage":"current", "role":"observed",
        "scenario":{"raw":"天然","code":"natural","status":"known"}},object_id="s")
    return {"evidence_id": key, "attribute_record_id": key, "admissible":True, "identity_ready":True,
            "review_status":"archive_adopted", "source_kind":"document_excerpt", "field_code":"collapses.exists",
            "field":"滑塌", "value":True, "normalized_value":True, "quote":"有滑塌。", "fact_scope":scope,
            **changes}


def rule(key, **changes):
    return {"id": key, "revision":3, "title":"变形迹象", "branch":"macro",
            "hazard_types":["边坡"], "output_kind":"deformation_possible", "kind":"qualitative",
            "mode":"context", "source_status":"current",
            "context":{"archive_inputs":{"observed_slump":"collapses.exists"}}, **changes}


class SuggestionTests(unittest.TestCase):
    def test_report_date_never_substitutes_for_unknown_observation(self):
        row = evidence("a")
        row["fact_scope"]["report_time"]["raw"]="2023年"
        self.assertIn("报告时间：2023年", scope_hint(row))
        self.assertIn("观测时间", "".join(suggest([row],[rule("r")])["gaps"]))

    def test_only_current_applicable_rules_are_offered(self):
        unavailable = [{"mode":"disabled"}, {"source_status":"unavailable"}, {"source_stale":True},
                       {"stale":True}, {"latest_revision":4}, {"kind":"incomplete"}, {"branch":"calculation"},
                       {"context_available":False}, {"branch":"standard","hazard_types":["滑坡"]}]
        rules = [rule(str(i), **change) for i,change in enumerate(unavailable)] + [rule("ok")]
        result = suggest([evidence("a")], rules)
        self.assertEqual(result["rule_ids"], ["ok"])
        self.assertIn("第3版","".join(result["reasons"]))
        self.assertFalse(suggest([evidence("a")], rules[:-1])["evidence_ids"])

    def test_no_hazard_inference_from_slump_or_warning_from_technical_grade(self):
        standard = rule("s", branch="standard", output_kind="development", hazard_types=["崩塌"],
                        context={"archive_inputs":{"nearby":"disaster_history.disaster_types"}})
        warning = rule("w", output_kind="risk", context={"archive_inputs":{"warning":"conclusion"}})
        grade = evidence("g", field_code="technical_condition_grade", value=5)
        self.assertFalse(suggest([evidence("a"),grade],[standard,warning])["rule_ids"])
        past = evidence("p",field_code="disaster_history.disaster_types",value=["崩塌"])
        result = suggest([past],[standard])
        self.assertEqual(result["rule_ids"],["s"])
        self.assertIn("灾害历史","".join(result["gaps"]))

    def test_original_aliases_unadopted_records_and_unresolved_values_never_enter(self):
        invalid = [{"attribute_record_id":None}, {"review_status":"pending"}, {"review_status":"rejected"},
                   {"review_status":"human_adopted"},
                   {"identity_ready":False},{"issues":["冲突"]},{"admissible":False},{"field_code":"remarks"}]
        self.assertFalse(suggest([evidence(str(i),**change) for i,change in enumerate(invalid)],
                                 [rule("r")])["evidence_ids"])
        rows = [evidence("a"), evidence("b",attribute_record_id="a"), evidence("c")]
        self.assertEqual(suggest(rows,[rule("r")])["evidence_ids"],["a","c"])

    def test_scope_and_role_partition(self):
        first = evidence("a")
        for update in [{"subject":{"canonical_object_id":"other","part_raw":""}},
                       {"subject":{"canonical_object_id":"s","part_raw":"坡脚"}}, {"stage":"design"},
                       {"observation_time":{"precision":"year","start":"2020","end":"2020"}},
                       {"scenario":{"status":"known","raw":"暴雨","code":"rainfall"}}]:
            other=evidence("b")
            other["fact_scope"].update(update)
            result=suggest([first,other],[rule("r")])
            self.assertEqual(result["evidence_ids"],["a"])
            self.assertIn("分开","".join(result["gaps"]))
        for role in ("computed","judgement","requirement","design","unknown"):
            other=evidence("b")
            other["fact_scope"]["role"]=role
            self.assertFalse(suggest([other],[rule("r")])["rule_ids"])

    def test_local_scope_must_be_explicit_even_if_it_has_more_evidence(self):
        rows = [evidence(key) for key in "abcd"]
        for row,part in zip(rows, ("整　坡", "分区乙 / 断面 1", "分区乙 / 断面 1", "分区乙 / 断面 10")):
            row["fact_scope"]["subject"]["part_raw"] = part
            if part.startswith("分区"):
                row["subject_id"] = "B10" if part.endswith("10") else "B1"
                row["fact_scope"]["scope_kind"] = "local"
        rules = [rule("r")]
        self.assertEqual(suggest(rows, rules)["evidence_ids"], ["a"])
        self.assertFalse(suggest(rows[1:], rules)["evidence_ids"])
        self.assertEqual(suggest(rows, rules, part_raw="分区乙 / 断面 1",target_id="B1")["evidence_ids"], ["b","c"])
        self.assertFalse(suggest(rows, rules, part_raw="分区乙")["evidence_ids"])

    def test_require_relevant_typed_value_and_preserve_counterevidence(self):
        rules=[rule("m",branch="macro",output_kind="deformation_possible",hazard_types=["边坡"])]
        self.assertFalse(suggest([evidence("a",field_code="remarks")],rules)["rule_ids"])
        rows=[evidence("a"),evidence("b",value=False,normalized_value=False,quote="现场未见崩塌。")]
        self.assertEqual(suggest(rows,rules)["evidence_ids"],["a","b"])

    def test_no_implicit_trial_from_qualified_coefficient_or_non_normal_scenario(self):
        r=rule("fs",kind="deterministic",mode="trial",method_id="stability_gb",executable=True)
        row=evidence("s",field_code="stability.factor",value=1.3,normalized_value={"value":"1.3","unit":"1"})
        row["fact_scope"].update(role="computed",symbol="Fs")
        self.assertEqual(suggest([row],[r])["rule_ids"],["fs"])
        for value in ({"value":"1.3","unit":"1","about":True},{"range":["1","1.3"],"unit":"1"}):
            self.assertFalse(suggest([dict(row,normalized_value=value)],[r])["evidence_ids"])
        row["fact_scope"]["scenario"].update(code="rainfall",raw="暴雨")
        self.assertFalse(suggest([row],[r])["rule_ids"])


class SelectionTests(unittest.TestCase):
    setUp = fixtures.HybridLifecycleTests.setUp

    def test_hints_do_not_modify_source_or_frozen_values(self):
        before=deepcopy(self.sources)
        shown=self.api.sources(self.slope["id"])
        frozen=self.api._selection(self.slope["id"])
        self.assertEqual(shown["selection_version"],frozen["selection_version"])
        self.assertNotIn("scope_hint",frozen["evidence"][0])
        self.assertNotIn("suggestions",frozen)
        self.assertEqual(before,self.sources)


class RuleBindingTests(unittest.TestCase):
    def test_reviewed_fields_keep_seed_hashes_and_follow_dictionary_descriptions(self):
        from pathlib import Path
        import json
        from slopekg.assessment import assessment_rule_library as library
        from slopekg.assessment.evidence_binding import archive_guide
        from slopekg.library.attribute_contract import compile_dictionary

        root = Path(__file__).resolve().parents[1]
        seed = json.loads((root / library.SEED_FILE).read_text(encoding='utf-8-sig'))
        entries = {r['id']:r for r in seed["entries"]}
        update = json.loads((root/'data/standards/assessment_rules.20261203.review.json').read_text(encoding='utf-8-sig'))
        expected = {r['rule_id']:r['expected_snapshot_hash'] for r in update['items']}
        dictionary = json.loads((root/'config/slope-fields.json').read_text(encoding='utf-8-sig'))
        fields = compile_dictionary(dictionary,[{'field_code':'slope_gradient','revision':1,'after':'合成坡度说明'}])['fields']
        for rid in ('APPENDIX-9-ANGLE','APPENDIX-10-ANGLE'):
            rule = entries[rid]
            guide = archive_guide(rule,fields)
            self.assertEqual(guide['parameters'],['x'])
            self.assertEqual(guide['slots'][0]['codes'],['slope_gradient'])
            self.assertEqual(guide['fields']['slope_gradient']['description'],'合成坡度说明')
            self.assertEqual(library._sha(rule),expected[rid])
            self.assertTrue(archive_guide(dict(rule,id='custom'),fields)['standalone_only'])
            self.assertTrue(archive_guide(dict(rule,input_requirements=['节理倾角']),fields)['standalone_only'])
        for rid,required in [('STABILITY-GB','fst'),('STABILITY-3334','ks')]:
            guide = archive_guide(entries[rid],fields)
            self.assertEqual(guide['parameters'],['fs',required])
            self.assertEqual([s['codes'] for s in guide['slots'] if s['slot'] in guide['parameters']],
                             [['stability.factor'],['stability.requirement']])
            if required == 'ks':
                self.assertIn(['road_grade'], [s['codes'] for s in guide['slots'] if s['slot']=='safety_basis'])
        for rule in entries.values():
            guide = archive_guide(rule,fields)
            self.assertTrue(all(s['codes'] for s in guide['slots']), rule['id'])
