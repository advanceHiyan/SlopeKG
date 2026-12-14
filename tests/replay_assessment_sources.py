"""Read-only E/F/J/K audit. Use Python -B tests/replay_assessment_sources.py.
Reads only loopback GET endpoints. No case creation, source edits or model calls.
The server can be restarted independently. Compare loaded and working-tree suggestions.
"""
from collections import Counter, defaultdict
import argparse
import http.client
import json
from pathlib import Path
import sys
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from slopekg.assessment.assessment_suggestions import suggest
from slopekg.assessment.assessment_calculations import calculate, prepare_rule_inputs
from slopekg.assessment.evidence_binding import excluded_reason
from slopekg.assessment.evidence_freshness import requirements
from slopekg.assessment.rule_inputs import reviewed_contract, rule_fields
from slopekg.library.attribute_contract import compile_dictionary, normalize_value


def read(port, endpoint, **query):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    try:
        conn.request("GET", "/api/" + endpoint + ("?" + urlencode(query) if query else ""))
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError((endpoint, response.status))
        return json.loads(response.read())
    finally:
        conn.close()


def counts(rows, rules):
    slots, eligible = defaultdict(set), defaultdict(set)
    for row in rows:
        fact = row["fact_scope"]
        scope = {"subject":dict(fact["subject"], subject_id=row.get("subject_id") or ""),
                 "time":fact["observation_time"],
                 "scenario":{"code":fact["scenario"]["code"] or "unknown"}}
        for ref, rule in rules.items():
            if row["field_code"] not in rule_fields(rule):
                continue
            for check in requirements([rule], [row], scope):
                if check["candidate_ids"]:
                    slots[ref].add(check["slot"])
                    eligible[ref].add(row["evidence_id"])
    return {rid:{"distinct_adopted":len(eligible[rid]), "slots_across_contexts":len(slots[rid])}
            for rid in rules}


def summary(obj, rules, selected):
    rows = obj["evidence"]
    parts = [("", "", rows)] + [(p["subject_id"],p["part_raw"],[e for e in rows if e.get("subject_id")==p["subject_id"]])
                                 for p in obj["parts"]]
    hints = [suggest(group, list(rules.values()),part_raw=part,target_id=sid) for sid,part,group in parts]
    for proposal in hints:
        for eid in proposal["evidence_ids"]:
            assert not excluded_reason(next(e for e in rows if e["evidence_id"] == eid))
    name = obj["slope"]["name"]
    focus = [e for e in rows if e.get("page") in ({13} if "K1124" in name else {23,24,25,26})]
    leads = {item["evidence_id"] for item in hints[0]["leads"]}
    def refs(points):
        return Counter(reviewed_contract(rules[rid])["reference"] for p in points for rid in p["rule_ids"])
    missing = {e["evidence_id"] for e in rows if not e["fact_scope"].get("stage") or e["fact_scope"]["stage"]=="unknown"}
    unknown = {e["evidence_id"] for e in rows if e["fact_scope"].get("scope_kind") not in {"whole","local"}}
    return dict(name=name, adopted=len(rows), excluded=len(obj.get("excluded_records", [])),
                missing_stage=len(missing), missing_extent=len(unknown), missing_both=len(missing & unknown),
                leads=len(leads), focus_rows=len(focus), focus_leads=sum(e["evidence_id"] in leads for e in focus),
                focus_fields=Counter(e["field_code"] for e in focus if e["evidence_id"] in leads),
                service_suggestions=refs([p["suggestions"] for p in [obj,*obj["parts"]]]),
                code_suggestions=refs(hints), slots=counts(rows,selected))


def main(port):
    catalog = read(port, "slope-library")
    rules = {r["id"]:dict(r, rule_id=r["id"]) for r in read(port, "rules/entries")["entries"]}
    byref = {reviewed_contract(r)["reference"]:r for r in rules.values() if reviewed_contract(r)}
    assert len(byref)==27 and all(r["source_status"]=="current" for r in byref.values())
    assert not any(rule_fields(byref[ref]) for ref in ["R04","R05","R06"])
    assert len(byref["R12"]["archive_guide"]["slots"]) == 18
    selected={ref:byref[ref] for ref in ["R03","R08","R09","R10","R11","R12","R20","R21","R24","R25"]}
    data, all_rows = [], []
    for slope in catalog["slopes"]:
        obj=read(port,"slope-assessment/library-sources",slope_id=slope["id"])
        rows=obj["evidence"]
        if not any(e.get("document","").startswith(("G347-","G209-")) for e in rows):
            continue
        item = summary(obj,rules,selected)
        if any(e.get("document","").startswith("G347-") for e in rows):
            data.append(item)
            all_rows.extend(rows)
        else:
            factors = [e for e in rows if e["field_code"]=="stability.factor" and e.get("subject_kind")=="body"]
            if factors:
                assert not any(item["slots"][k]["distinct_adopted"] for k in ("R20","R21"))
                print("J body excluded",[(r["value"],r["unit"]) for r in factors])
    print("E",json.dumps(data,ensure_ascii=False))
    print("E sum", {k:sum(i[k] for i in data) for k in ("adopted","excluded","missing_stage","missing_extent","missing_both","leads","focus_rows","focus_leads")})
    print("E candidate records across separate contexts",counts(all_rows,selected))
    print("F vegetation, water in adopted records", Counter(r["field_code"] for r in all_rows
          if r["field_code"].startswith("vegetation") or "积水" in r["quote"]))
    print("F direct slope fields", [rule_fields(byref[k]) for k in ("R04","R05","R06")])
    for ref in ("R24","R25"):
        for angle in (40,45):
            r=byref[ref]
            result=calculate(r["method_id"],prepare_rule_inputs(r["method_id"],r["method_parameters"],{"x":angle}))
            print("J",ref,angle,result["status"],result["value"],[m["score"] for m in result["intermediates"]["matches"]])
    fields = compile_dictionary(json.loads((ROOT/"config/slope-fields.json").read_text(encoding="utf8")),[])["fields"]
    for spec in fields:
        if spec["code"] in {"fault_density","valley_density"}:
            normalize_value(spec,"3","条/单元")
            for u in ("条/m","条/km²"):
                try:
                    normalize_value(spec,"3",u)
                except ValueError:
                    continue
                raise AssertionError((spec["code"],u))
    print("K units passed. Explicit cross-slope coverage not verified.",
          Counter(r["field_code"] for r in all_rows if r["field_code"] in {"valley_density","fault_density","seismic_fortification_level"}))


if __name__ == "__main__":
    arg = argparse.ArgumentParser()
    arg.add_argument("--port",type=int,default=1584)
    main(arg.parse_args().port)
