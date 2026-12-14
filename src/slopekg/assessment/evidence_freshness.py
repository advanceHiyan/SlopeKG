"""Compare only the adopted values and rule dependencies of this assessment."""
from copy import deepcopy

from ..library import slope_attributes as attrs, slope_library, slope_identity
from ..standard_assessment.contract import identity
from .evidence_binding import applicable, archive_slots, matches, parameter, part_of, rule_fields
from .evidence_contract import PROTOCOL_VERSION, check_reference_scope


def _sources_key(row):
    return identity("support_", {k: row.get(k) for k in
                    ("source", "field_code", "value", "unit", "fact_scope", "normalized_value", "item_key")})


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
        for row in rows:
            rid = row.get("attribute_record_id")
            if not rid or not row.get("field_code") or not row.get("admissible") or row.get("issues"):
                continue
            if row.get("review_status") != "archive_adopted":
                continue
            record = self.records.get(rid, {})
            if rid not in by_record:
                item = deepcopy(row)
                for key in ("item_key", "supporting_sources", "normalized_value"):
                    if key in record:
                        item.setdefault(key, deepcopy(record[key]))
                item["references"] = []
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
    if part_of(row["fact_scope"]) != part_of(scope) or not matches(row["field_code"], fields):
        return False
    try:
        check_reference_scope(row, {"scope": scope, "protocol_version": PROTOCOL_VERSION})
    except ValueError:
        return False
    return True


def _related_rules(rules, entries):
    def overlaps(r, other):
        if r.get("method_id"):
            return r["method_id"] == other.get("method_id")
        return (r.get("output_kind") and r["output_kind"] == other.get("output_kind")
                and r.get("branch") == other.get("branch")
                and (not r.get("hazard_types") or not other.get("hazard_types")
                     or set(r["hazard_types"]) & set(other["hazard_types"])))
    return {e["id"]: e["title"] for e in entries if e.get("context_available")
            and any(overlaps(r, e) for r in rules)}


def _method_versions(rules):
    from .assessment_calculations import methods
    methods_used = {r.get("method_id") for r in rules} - {None}
    return {m["id"]: m["method_version"] for m in methods() if m["id"] in methods_used} if methods_used else {}


def requirements(rules, evidence, scope):
    """Record the explicit slots and absences available to the model and reviewer."""
    available = []
    for row in evidence:
        try:
            applicable(row, scope)
        except ValueError:
            continue
        available.append(row)
    result = []
    for rule in rules:
        for key, name, fields in archive_slots(rule):
            candidates = [r["evidence_id"] for r in available if matches(r["field_code"], fields)
                          and (not rule.get("method_id") or (parameter(r, part_raw=part_of(scope)) or {}).get("name") == key)]
            result.append({"rule_id": rule["rule_id"], "slot": key, "name": name,
                           "fields": list(fields), "candidate_ids": candidates})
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
                "rules": _related_rules(rules, self._entries)}

    def inspect(self, case):
        issues, changes = set(), []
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
                if problems and record and record["revision"] != row.get("attribute_revision"):
                    changes.append(_change(row, record))
            expected = case["dependencies"]
            actual = self.dependencies(packet, latest.adopted.values())
            for row in latest.adopted.values():
                rid = row["attribute_record_id"]
                if rid in actual["records"] and actual["records"][rid] != expected["records"].get(rid):
                    kind = "新增相关档案值" if rid not in expected["records"] else "档案值或相关出处已更新"
                    issues.add(f"{kind}（{row['field']}），请核对影响")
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
        return {"stale_reasons": sorted(issues), "evidence_changes": changes}
