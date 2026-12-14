"""Compare only the adopted values and rule dependencies of this assessment."""
from copy import deepcopy
import re

from ..library import slope_attributes as attrs, slope_library, slope_identity
from ..standard_assessment.contract import identity
from .evidence_binding import excluded_reason, matches, same_target, slot_issue
from .rule_inputs import external_gap, input_slots, rule_fields
from .evidence_contract import PROTOCOL_VERSION, check_reference_scope


def _sources_key(row):
    return identity("support_", {k: row.get(k) for k in
                    ("source", "field_code", "value", "unit", "fact_scope", "normalized_value", "item_key",
                     "subject_id", "subject_scope_revision", "subject_ancestry")})


def _change(row, current):
    return {"evidence_id": row["evidence_id"], "field": row["field"],
            "previous_value": row["value"], "previous_unit": row.get("unit", ""),
            "current_value": current["raw_value"], "current_unit": current.get("unit", ""),
            "record_id": current["record_id"], "revision": current["revision"],
            "reason": current.get("reason", ""), "current_field": current["field_label"]}


class _Sources:
    def __init__(self, checks, slope_id, detail):
        self.detail = detail
        self.records = {}
        rows = attrs.adopted_evidence(checks.paths, slope_id, detail=detail, checks=checks,
                                      records=self.records)
        # A single accepted value may have many citations. Keep them attached
        # to it instead of offering multiple independent votes.
        by_record = {}
        subjects = {s["id"]: s for s in detail.get("subjects", [])}
        for row in rows:
            rid = row.get("attribute_record_id")
            if not rid or not row.get("field_code") or not row.get("admissible") or row.get("issues"):
                continue
            if row.get("review_status") != "archive_adopted":
                continue
            record = self.records.get(rid, {})
            if rid not in by_record:
                item = deepcopy(row)
                for key in ("item_key", "supporting_sources", "normalized_value", "subject_id", "subject_scope_revision"):
                    if key in record:
                        item.setdefault(key, deepcopy(record[key]))
                item["references"] = []
                if sid := item.get("subject_id"):
                    if sid not in subjects:
                        raise ValueError("档案值所指向的局部对象已不存在")
                    item["subject_path"] = subjects[sid].get("display_path") or subjects[sid]["label"]
                    item["subject_kind"] = subjects[sid]["kind"]
                    item["ancestor_kinds"] = [subjects[k]["kind"] for k in item.get("subject_ancestry", {})
                                              if k in subjects]
                by_record[rid] = item
            primary = {k: row[k] for k in ("quote", "page", "source_hash", "pdf_url", "document") if k in row}
            refs = by_record[rid]["references"]
            if primary not in refs:
                refs.append(primary)
            for citation in row.get("source", {}).get("references", []):
                ref = {**primary, "page": citation["physical_page"], "quote": citation["quote"]}
                if ref not in refs:
                    refs.append(ref)
        self.adopted = {r["evidence_id"]: r for r in by_record.values()}


def _relevant(row, scope, fields):
    if not same_target(row, scope) or excluded_reason(row) or not matches(row["field_code"], fields):
        return False
    try:
        check_reference_scope(row, {"scope": scope, "protocol_version": PROTOCOL_VERSION})
    except ValueError:
        return False
    return True


def _related_rules(rules, entries):
    def overlaps(r, other):
        return (r.get("branch") == other.get("branch")
                and r.get("method_id") == other.get("method_id")
                and bool(set(rule_fields(r)).intersection(rule_fields(other)))
                and (not r.get("hazard_types") or not other.get("hazard_types")
                     or set(r["hazard_types"]) & set(other["hazard_types"])))
    return {e["id"]: e["title"] for e in entries if e.get("context_available")
            and any(overlaps(r, e) for r in rules)}


def _method_versions(rules):
    from .assessment_calculations import methods
    methods_used = {r.get("method_id") for r in rules} - {None}
    return {m["id"]: m["method_version"] for m in methods() if m["id"] in methods_used} if methods_used else {}


def requirements(rules, evidence, scope, requests=()):
    """One frozen entry per reviewed slot, with sources and the reason for any gap."""
    result = []
    for rule in rules:
        rid = rule["rule_id"]
        requests_for_rule = [r for r in requests if r["rule_id"] == rid]
        for key, slot in input_slots(rule).items():
            fields = slot["fields"]
            kind = "constant" if key in rule.get("method_parameters", {}) else slot["kind"]
            candidates, rejected = [], []
            if kind in {"evidence", "parameter"}:
                for row in evidence:
                    if row["field_code"] not in fields:
                        continue
                    issue = slot_issue(row, scope, key, slot)
                    if issue:
                        rejected.append({"evidence_id": row["evidence_id"], "reason": issue})
                    else:
                        candidates.append(row["evidence_id"])
            used = {eid for r in requests_for_rule for path, eid in r["parameter_evidence"].items()
                    if re.sub(r"^slices\[\d+\]", "slices[]", path) == key}
            uses = [r["request_id"] for r in requests_for_rule
                    if key in r["parameter_evidence"] or key in r["inputs"] or any(
                        re.sub(r"^slices\[\d+\]", "slices[]", path) == key
                        for path in r.get("input_provenance", {}))]
            note = {"constant": "规则定义或固定参数", "derived": "按算法输出，不由档案填写",
                    "external": external_gap(rule, key) or slot.get("usage"), "deferred": "判据不足或暂缓",
                    "special": "已随专项计算书提交" if uses else "取自专项计算书，按同一剖面及工况核实"}.get(kind)
            result.append({"rule_id": rid, "revision": rule["revision"], "slot": key,
                           "id": slot.get("id"), "name": slot["label"], "kind": kind,
                           "fields": list(fields), "candidate_ids": candidates,
                           "excluded": rejected, "requests": uses, "used_ids": sorted(used),
                           "scope": slot.get("scope"),
                           "note": note or ("" if candidates else "本项尚无适用的已采用值")})
    return result


class EvidenceChecks(attrs.PdfChecks):
    """One verification per PDF, slope and rule per request. Never cache across requests."""

    def __init__(self, paths):
        super().__init__(paths)
        self.slopes = {}
        self.rules = {}
        self._entries = None

    def sources(self, slope_id, detail=None):
        if slope_id not in self.slopes:
            if detail is None:
                detail = slope_library.detail(self.paths, slope_id=slope_id)
            self.slopes[slope_id] = _Sources(self, slope_id, detail)
        return self.slopes[slope_id]

    def rule(self, rid):
        from .assessment_rule_library import get_entry
        if rid not in self.rules:
            self.rules[rid] = get_entry(self.paths, rid)
        return self.rules[rid]

    def dependencies(self, packet, available):
        from .assessment_rule_library import catalog
        if self._entries is None:
            self._entries = catalog(self.paths)["entries"]
        rules = packet["rules"]
        fields = {r["field_code"] for r in packet["evidence"]}
        fields.update(field for r in rules for field in rule_fields(r))
        relevant = {r["attribute_record_id"]: _sources_key(r) for r in available
                    if _relevant(r, packet["scope"], fields)}
        return {"records": relevant, "methods": _method_versions(rules),
                "inputs": {r["rule_id"]: identity("inputs_", input_slots(r)) for r in rules},
                "rules": _related_rules(rules, self._entries)}

    def inspect(self, case):
        issues, changes, support = set(), [], []
        packet = case["packet"]
        try:
            latest = self.sources(case["slope_id"])
            identity_info = latest.detail["identity"]
            if not slope_identity.same_scope_since(identity_info, case["identity_revision"]):
                issues.add("边坡身份已经修改，请核对后新建评价版本")
            for row in packet["evidence"]:
                problems = attrs.validate_frozen(self.paths, row, index=latest.adopted)
                issues.update(problems)
                record = latest.records.get(row["attribute_record_id"])
                active = latest.adopted.get(row["evidence_id"], {})
                before = {identity("citation_", s) for s in row.get("supporting_sources", [])}
                current = {identity("citation_", s) for s in active.get("supporting_sources", [])}
                if before - current:
                    issues.add(f"所用证据（{row['field']}）的补充出处已撤回或变化，请核对影响")
                if current - before and not problems:
                    support.append({"field": row["field"], "count": len(current - before)})
                if record and (record.get("subject_id") != row.get("subject_id")
                               or record.get("subject_scope_revision") != row.get("subject_scope_revision")):
                    issues.add("局部对象归属或适用范围已变化，请核对影响")
                if problems and record and record["revision"] != row.get("attribute_revision"):
                    changes.append(_change(row, record))
            expected = case["dependencies"]
            actual = self.dependencies(packet, latest.adopted.values())
            for rid in expected["records"].keys() - actual["records"].keys():
                name = latest.records.get(rid, {}).get("field_label", "原相关档案值")
                issues.add(f"{name}已撤回或不再适用，请核对影响")
            for row in latest.adopted.values():
                rid = row["attribute_record_id"]
                if rid in actual["records"] and actual["records"][rid] != expected["records"].get(rid):
                    kind = "新增相关档案值" if rid not in expected["records"] else "档案值或相关出处已更新"
                    issues.add(f"{kind}（{row['field']}），请核对影响")
            if expected.get("inputs") != actual["inputs"]:
                issues.add("所用条款的输入定义已更新，请重新核对")
            if expected["methods"] != actual["methods"]:
                issues.add("所用试算方法已更新，请重新核对")
            for rid in actual["rules"].keys() - expected["rules"].keys():
                issues.add(f"新增相关条款（{actual['rules'][rid]}），请核对适用性")
        except (KeyError, OSError, ValueError):
            issues.add("档案、原件或规则依据暂不可核验，请先核对来源")
        for rule in packet.get("rules", []):
            try:
                current = self.rule(rule["rule_id"])
                if (current["revision"] != rule["revision"] or current.get("source_status") == "unavailable"
                        or current.get("snapshot_hash") != rule.get("snapshot_hash")
                        or current.get("stale") or current.get("source_stale") or current.get("parameter_error")):
                    issues.add("规则或其原件已更新，请新建评价版本")
            except (KeyError, ValueError, OSError):
                issues.add("规则来源不可用，请先核对")
        return {"stale_reasons": sorted(issues), "evidence_changes": changes, "support_changes": support}
