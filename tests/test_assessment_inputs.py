"""Executable checks on reviewed inputs. Source examples are software tests only."""
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import unittest

from slopekg.assessment.assessment_agent import validate_packet
from slopekg.assessment.assessment_calculations import methods
from slopekg.assessment.evidence_binding import check_condition, rule_fields
from slopekg.assessment.evidence_contract import normalize_fact_scope
from slopekg.assessment.evidence_freshness import requirements
from slopekg.assessment.rule_inputs import input_slots, reviewed
from tests import test_hybrid_assessment as fixtures


def revisions():
    # Read versioned public rule definitions only. Do not modify the live library.
    root = Path(__file__).resolve().parents[1] / "data/standards"
    seed = json.loads((root / "assessment_rules.review.json").read_text(encoding="utf-8-sig"))
    rules = {r["id"]: r for r in seed["entries"]}
    for package in sorted(root.glob("assessment_rules.2*.review.json")):
        for change in json.loads(package.read_text(encoding="utf-8-sig"))["items"]:
            rid = change["rule_id"]
            current = rules.setdefault(rid, {"id": rid})
            current.update(change["entry"])
            current["revision"] = change["expected_revision"] + 1
    return {rid: dict(r, rule_id=rid, executable=bool(r.get("method_id")), source_status="current")
            for rid, r in rules.items()}


class RuleDefinitionTests(unittest.TestCase):
    def test_regional_or_single_observation_cannot_supply_unverified_qualitative_criteria(self):
        from tests.test_evidence_contract import (
            upgrade, old_packet, upgrade_answer, old_answer, archived, reference, validate_submission,
        )
        rules = revisions()
        for rid, code, quote, expected in (
            ("PROJECT-DEFORMATION-COLOR","monitoring.measurement","测点累计位移1.6 mm","正式预警"),
            ("PROJECT-DEFORMATION-COLOR","conclusion","区域预警说明记载黄色预警","适用对象"),
            ("GBT40112-T4-CONTEXT","groundwater","区域地下水补给充分","综合核查"),
            ("GBT40112-T4-CONTEXT","slope_gradient","坡度45°","综合核查"),
            ("GBT40112-T6-CONTEXT","stability.factor","Fs=1.05","综合核查"),
            ("PROJECT-DEFORMATION-LARGE","stability.factor","F=1.38","缺同一对象"),
            ("PROJECT-DEFORMATION-MEDIUM","stability.factor","F=1.09","缺同一对象"),
        ):
            with self.subTest(code=code):
                rule = rules[rid]
                p = upgrade(old_packet())
                role = {"conclusion":"judgement","stability.factor":"computed"}.get(code,"observed")
                row = archived("e",code,quote,role=role,value=quote)
                if code == "conclusion":
                    row["fact_scope"]["topic"] = "预警"
                p.update(rules=[rule],evidence=[row])
                if rid == "PROJECT-DEFORMATION-COLOR":
                    standard = next(r for r in requirements([rule],[row],p["scope"]) if r["slot"]=="standard")
                    self.assertIn("适用对象",standard["note"])
                ref = dict(rule_id=rid,revision=rule["revision"])
                a = upgrade_answer(old_answer())
                a.update(rule_refs=[ref],missing=[],support=[reference(row)])
                a["judgments"][0].update(**ref,label=rule["allowed_outputs"][0],support=a["support"])
                with self.assertRaisesRegex(ValueError,expected):
                    validate_submission(a,p,{})
                row["fact_scope"]["scope_kind"] = "unknown"
                with self.assertRaisesRegex(ValueError,"未明确"):
                    validate_packet(p)

    def test_reviewed_revisions_have_exact_independent_slots(self):
        from slopekg.assessment.rule_inputs import archive_guide
        from slopekg.library.attribute_contract import compile_dictionary
        file = Path(__file__).resolve().parents[1] / "config/slope-fields.json"
        fields = compile_dictionary(json.loads(file.read_text(encoding="utf8")),[])["fields"]
        rules = revisions()
        self.assertEqual(set(rules), set(reviewed()))
        slots = [s for r in rules.values() for s in input_slots(r).values()]
        self.assertEqual(len({s["id"] for s in slots}), 279)
        self.assertEqual(sum(len(s["fields"]) for s in slots), 505)
        self.assertEqual(sum(bool(s["fields"]) for s in slots), 157)
        counts = Counter(s["kind"] for s in slots)
        self.assertEqual((counts["deferred"], counts["parameter"]), (24, 6))
        self.assertEqual(len(input_slots(rules["PROJECT-DEFORMATION-LOW-GAP"])), 18)
        self.assertFalse({code for s in slots for code in s["fields"]} -
                         {f["code"] for f in fields if f["selectable"]})
        guides = [archive_guide(r,fields) for r in rules.values()]
        self.assertEqual(sum(g["special"] for g in guides), 5)
        self.assertEqual(sum(len(g["slots"]) for g in guides), 128)
        self.assertEqual(sum(len(s["codes"]) for g in guides for s in g["slots"]), 444)
        for r in rules.values():
            self.assertTrue(input_slots(r))
            self.assertNotIn("design_note", rule_fields(r))
            self.assertFalse(input_slots(dict(r, revision=99)))
        self.assertFalse(rule_fields({"kind":"qualitative","output_kind":"development"}))

    def test_explicit_scope_and_qualified_values_survive_without_inventing_conditions(self):
        self.assertEqual(normalize_fact_scope(object_id="s")["scope_kind"], "unknown")
        scope = normalize_fact_scope({"scope_kind":"local", "topic":"交通", "method":"平面",
                                      "mode":"滑移", "parameter_kind":"推荐", "measure_kind":"烈度",
                                      "scenario":{"status":"not_applicable"}}, object_id="s")
        self.assertEqual(scope["scenario"], {"code":"","raw":"","status":"not_applicable"})
        self.assertEqual(scope["method"], "平面")
        for key in ("code", "raw"):
            with self.assertRaises(ValueError):
                normalize_fact_scope({"scenario":{"status":"not_applicable",key:"normal"}}, object_id="s")


class InputLifecycleTests(unittest.TestCase):
    setUp = fixtures.HybridLifecycleTests.setUp

    def use(self, rid):
        self.rule = revisions()[rid]
        self.body["rule_refs"] = [{"id":rid, "revision":self.rule["revision"]}]

    def freeze(self, request=None, **kwargs):
        selection = self.api.sources(self.slope["id"])
        return self.api.create(dict(self.body, selection_version=selection["selection_version"],
                                    calculation_requests=[deepcopy(request)] if request else [], **kwargs))["case"]

    def angle(self):
        row = self.sources[0]
        row.update(field_code="slope_gradient", field="坡度", unit="°", value=40, quote="下部岩质坡面40°",
                   normalized_value={"value":"40","unit":"°"}, subject_id="lower", subject_scope_revision=1)
        row["fact_scope"].update(scope_kind="local", scenario={"status":"not_applicable","raw":"","code":""})
        row["fact_scope"]["subject"]["part_raw"] = "下部岩质坡面"
        self.body.update(subject_id="lower", part_raw="下部岩质坡面", time={"precision":"unknown"},
                         scenario="not_applicable")
        return dict(method_id="interval_score", inputs={"x":40}, evidence_ids=["v1"], parameter_basis="实况原表")

    def test_exact_static_40_degrees_and_overlapping_boundary(self):
        req = self.angle()
        for rid in ("APPENDIX-9-ANGLE", "APPENDIX-10-ANGLE"):
            self.use(rid)
            hint = self.api.sources(self.slope["id"])["parts"][0]
            self.assertEqual(hint["suggestions"]["rule_ids"], [rid])
            self.assertEqual(hint["suggestions"]["scenario"], "not_applicable")
            case = self.freeze(req)
            packet = case["packet"]
            self.assertEqual(packet["requirements"][0]["candidate_ids"], ["v1"])
            self.assertEqual(packet["scope"]["subject"]["subject_id"], "lower")
            self.assertEqual(packet["evidence"][0]["fact_scope"]["scenario"]["code"], "")
            result = self.api.evaluate({"calculate_only":True,"case_id":case["case_id"]})
            trial = result["calculations"][0]["result"]
            if rid == "APPENDIX-9-ANGLE":
                self.assertEqual(trial["value"], 55)
            else:
                self.assertEqual(trial["status"], "unresolved_rule")
                self.assertCountEqual([x["score"] for x in trial["intermediates"]["matches"]], [25,55])

    def test_adopted_local_leads_require_confirmed_stage_and_cannot_be_used_as_slope_facts(self):
        self.use("PROJECT-STRUCTURE-LARGE")
        row = self.sources[0]
        row.update(field_code="facility_damages.items.severity", field="损毁程度",value="护栏下沉")
        row["fact_scope"].pop("stage")
        response = self.api.sources(self.slope["id"])
        self.assertEqual(response["suggestions"]["leads"][0]["reason"], "缺资料阶段")
        self.assertFalse(response["parts"][0]["suggestions"]["rule_ids"])
        row["fact_scope"]["stage"] = "current"
        response = self.api.sources(self.slope["id"])
        self.assertFalse(response["suggestions"]["rule_ids"])
        self.assertEqual(response["parts"][0]["suggestions"]["rule_ids"],["PROJECT-STRUCTURE-LARGE"])
        self.use("PROJECT-DEFORMATION-LARGE")
        row.update(field_code="stability.factor",value=1.09)
        row["fact_scope"].update(role="computed",symbol="F")
        selected = self.api.sources(self.slope["id"])["parts"][0]["suggestions"]
        self.assertFalse(selected["rule_ids"])
        self.assertIn("不能单独", selected["leads"][0]["reason"])
        self.use("PROJECT-DEFORMATION-COLOR")
        row.update(field_code="conclusion",value="本段为切向坡")
        row["fact_scope"].update(role="judgement",topic="结构")
        row["fact_scope"].pop("stage")
        self.assertEqual(self.api.sources(self.slope["id"])["suggestions"]["leads"],[])

    def test_same_name_different_id_and_design_rejected(self):
        req = self.angle()
        self.use("APPENDIX-9-ANGLE")
        other = deepcopy(self.sources[0])
        self.detail["subjects"][0]["label"] = self.detail["subjects"][1]["label"]
        other.update(evidence_id="v2", attribute_record_id="other", subject_id="upper")
        self.sources.append(other)
        shown = self.api.sources(self.slope["id"])
        self.assertEqual(len(shown["parts"]),2)
        self.assertFalse(shown["suggestions"]["evidence_ids"])
        case = self.freeze(req)
        with self.assertRaisesRegex(ValueError,"部位或对象"):
            self.freeze(req,subject_id="upper")
        other["value"] = 55
        self.assertEqual(self.api.staleness(case), [])
        self.sources[0]["subject_scope_revision"] += 1
        self.assertTrue(self.api.staleness(case))
        self.sources[0]["fact_scope"]["stage"] = "design"
        with self.assertRaisesRegex(ValueError,"拟设计"):
            self.freeze(req)
        self.sources[0]["fact_scope"]["stage"] = "current"
        self.sources[0]["normalized_value"]["about"] = True
        gap = self.freeze()["packet"]["requirements"][0]
        self.assertFalse(gap["candidate_ids"])
        self.assertIn("精确值", gap["excluded"][0]["reason"])

    def test_subject_id_without_raw_part_uses_verified_path_and_45_degree_bins(self):
        request = self.angle()
        row = self.sources[0]
        row.update(quote="45°", value=45, normalized_value={"value":"45","unit":"°"})
        row["fact_scope"]["subject"]["part_raw"] = ""
        self.detail["subjects"][1]["display_path"] = "一段 / 下部岩质坡面"
        request["inputs"]["x"] = 45
        for rid, expected in (("APPENDIX-9-ANGLE",20),("APPENDIX-10-ANGLE",55)):
            self.use(rid)
            case = self.freeze(request)
            self.assertEqual(case["packet"]["scope"]["subject"]["part_raw"],"一段 / 下部岩质坡面")
            self.assertEqual(case["packet"]["evidence"][0]["fact_scope"]["subject"]["part_raw"],"")
            self.assertEqual(case["packet"]["requirements"][0]["used_ids"],["v1"])
            receipt = self.api.evaluate({"case_id":case["case_id"], "calculate_only":True})
            self.assertEqual(receipt["calculations"][0]["result"]["value"],expected)

    def test_rate_increase_or_undefined_measurement_cannot_confirm_nonacceleration(self):
        scope = {"subject":{"canonical_object_id":self.slope["id"],"subject_id":"upper"},
                 "time":{"start":"2020-01-01","end":"2020-01-30"},"scenario":{"code":"natural"}}
        rows, support = {}, []
        for day, number in enumerate((1,2,24),1):
            row = deepcopy(self.sources[0])
            key = str(day)
            row.update(evidence_id=key,field_code="monitoring.measurement",value=number,
                       normalized_value={"value":str(number),"unit":"mm"})
            row["fact_scope"]["observation_time"].update(precision="day",start="2020-01-0"+key,end="2020-01-0"+key)
            rows[key] = row
            support.append({"evidence_id":key})
        item = dict(condition_id="trend_nonaccelerating", status="met", support=support, counterevidence=[])
        with self.assertRaisesRegex(ValueError,"测项"):
            check_condition(item, rows, scope)
        for row in rows.values():
            row["fact_scope"]["measurement"] = dict(metric="位移",type="累计",direction="横向",datum="0",basis="2019-12-31")
        with self.assertRaisesRegex(ValueError,"速率增大"):
            check_condition(item, rows, scope)
        rows["3"]["fact_scope"]["observation_time"].update(start="2020-01-24",end="2020-01-24")
        with self.assertRaisesRegex(ValueError,"调查"):
            check_condition(item, rows, scope)
        rows["sign"] = dict(deepcopy(rows["1"]),field_code="deformation_signs",evidence_id="sign")
        support.append({"evidence_id":"sign"})
        check_condition(item, rows, scope)

    def test_stability_method_and_role_checked_on_current_rules(self):
        row = self.sources[0]
        row.update(field_code="stability.factor",value=1.2,unit="1",normalized_value={"value":"1.2","unit":"1"})
        row["fact_scope"].update(role="computed",symbol="Fs",method="平面滑动")
        row["fact_scope"]["observation_time"].update(precision="day",start="2020-01-01",end="2020-01-01")
        threshold = deepcopy(row)
        threshold.update(field_code="stability.requirement",evidence_id="v2",attribute_record_id="a2",
                         value=1.25,normalized_value={"value":"1.25","unit":"1"})
        self.sources.append(threshold)
        self.body["evidence_ids"] = ["v1","v2"]
        for rid, key in (("STABILITY-GB","fst"),("STABILITY-3334","ks")):
            self.use(rid)
            threshold["fact_scope"].update(role="requirement", symbol="Fst" if key=="fst" else "Ks")
            inputs={"fs":1.2,key:1.25}
            if key=="ks":
                inputs["scenario"]="natural"
            req=dict(method_id=self.rule["method_id"],inputs=inputs,evidence_ids=["v1","v2"],parameter_basis="同一剖面")
            case=self.freeze(req)
            trial=self.api.evaluate({"case_id":case["case_id"],"calculate_only":True})
            self.assertEqual(trial["calculations"][0]["result"]["status"], "ok")
            threshold["fact_scope"]["method"]="圆弧"
            with self.assertRaisesRegex(ValueError,"方法"):
                self.freeze(req)
            threshold["fact_scope"]["method"]="平面滑动"
            self.detail["subjects"][0]["kind"]="body"
            self.assertIn("危岩体",self.freeze()["packet"]["requirements"][0 if key=="fst" else 1]["excluded"][0]["reason"])
            self.detail["subjects"][0]["kind"]="part"

    def test_facility_inventory_not_operating_proof(self):
        row = self.sources[0]
        row.update(field_code="protection_engineering.drainage_facility_types", value="截水沟")
        row["fact_scope"]["observation_time"].update(precision="day",start="2020-01-01",end="2020-01-01")
        scope = {"subject":dict(row["fact_scope"]["subject"],subject_id="upper"),"scenario":{"code":"natural"},"time":self.body["time"]}
        for rid in ("PROJECT-STRUCTURE-LARGE","PROJECT-STRUCTURE-MEDIUM","PROJECT-DEFORMATION-LOW-GAP"):
            rule = revisions()[rid]
            slots = requirements([rule], [row], scope)
            self.assertTrue(any(x["candidate_ids"] for x in slots))
            design = deepcopy(row)
            design["fact_scope"]["stage"] = "design"
            self.assertFalse(any(x["candidate_ids"] for x in requirements([rule],[design],scope)))
        with self.assertRaisesRegex(ValueError,"仅凭有无设施"):
            check_condition({"status":"met","condition_id":"facilities_function",
                             "support":[{"evidence_id":"v1"}],"counterevidence":[]},{"v1":row},scope)

    def test_five_special_methods_keep_row_sources_and_separate_manual_inputs(self):
        examples = {m["id"]:m["example"] for m in methods()}
        for rid, rule in revisions().items():
            if reviewed()[rid]["reference"] not in {"R17","R18","R19","R26","R27"}:
                continue
            self.use(rid)
            method = rule["method_id"]
            inputs = deepcopy(examples[method])
            key = "slices[0].c_kpa" if "slices" in inputs else "c_kpa"
            c = inputs.get("slices", [inputs])[0]["c_kpa"]
            row = self.sources[0]
            row.update(field_code="material.cohesion", field="黏聚力", unit="kPa", value=c,
                       normalized_value={"value":str(c),"unit":"kPa"})
            row["fact_scope"]["scenario"].update(code="normal", raw="正常")
            row["fact_scope"]["observation_time"].update(precision="day",start="2020-01-01",end="2020-01-01")
            req = dict(method_id=method, inputs=inputs, evidence_ids=["v1"], parameter_basis="测试条分表",
                       special={"section":"A","surface":"滑弧一","links":{key:"v1"}})
            case = self.freeze(req,scenario="normal")
            stored = case["packet"]["calculation_requests"][0]
            self.assertEqual(stored["input_provenance"][key], {"source":"archive","evidence_id":"v1"})
            self.assertEqual(stored["input_provenance"]["scenario"]["source"],"case_input")
            receipt = self.api.evaluate({"case_id":case["case_id"],"calculate_only":True})
            self.assertEqual(receipt["calculations"][0]["result"]["status"],"ok")
            invalid = deepcopy(case["packet"])
            invalid["calculation_requests"][0]["input_provenance"][key]["source"] = "case_input"
            with self.assertRaisesRegex(ValueError,"出处"):
                validate_packet(invalid)
            missing=deepcopy(req)
            del missing["inputs"].get("slices",[missing["inputs"]])[0]["phi_deg"]
            with self.assertRaisesRegex(ValueError,"专项计算缺少"):
                self.freeze(missing,scenario="normal")
            scope=row["fact_scope"]["scenario"]
            scope.update(raw="天然",code="natural")
            with self.assertRaisesRegex(ValueError,"工况"):
                self.freeze(req,scenario="normal")
            scope.update(code="normal",raw="正常")
            req["inputs"].get("slices",[req["inputs"]])[0]["c_kpa"] += 1
            with self.assertRaisesRegex(ValueError,"档案不一致"):
                self.freeze(req,scenario="normal")
