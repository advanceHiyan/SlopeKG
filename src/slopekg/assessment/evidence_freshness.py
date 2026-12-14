"""Compare immutable assessment evidence to a request-local view of its sources."""
from ..library import slope_attributes as attrs, slope_library
from ..standard_assessment.contract import encoded, identity


def recognition_id(binding_id, snapshot_id, fact_index, reference_index):
    return identity("ev_", [binding_id, snapshot_id, fact_index, reference_index])


def _change(row, current):
    return {"evidence_id": row["evidence_id"], "field": row["field"],
            "previous_value": row["value"], "previous_unit": row.get("unit", ""),
            "current_value": current["raw_value"], "current_unit": current.get("unit", ""),
            "record_id": current["record_id"], "revision": current["revision"],
            "reason": current.get("reason", ""), "current_field": current["field_label"]}


class _Sources:
    def __init__(self, checks, slope_id, detail):
        self.detail = detail
        self.bindings = {b["id"]: b for b in detail["sources"]}
        self.records = {}
        rows = attrs.adopted_evidence(checks.paths, slope_id, detail=detail, checks=checks,
                                      records=self.records)
        self.adopted = {row["evidence_id"]: row for row in rows}
        self.originals = {}
        # A common field, page or quote does not establish that two measurements
        # describe the same fact. Only the exact adoption lineage qualifies.
        links = {(r.get("candidate_reference") or {}).get("candidate_id"): r
                 for r in self.records.values() if r.get("candidate_reference")}
        links.update({key:r for r in self.records.values() for key in r.get('prior_candidate_ids',[])})
        if not links:
            return
        for binding in self.bindings.values():
            if not binding["versions"]:
                continue
            version = binding["versions"][0]
            for i, fact in enumerate(version["object"]["facts"]):
                record = links.get(attrs.candidate_key(binding["id"], version["id"], i))
                if record is not None:
                    for j in range(len(fact["evidence"])):
                        self.originals[recognition_id(binding["id"], version["id"], i, j)] = record

    def conflict(self, row):
        record = self.originals.get(row["evidence_id"])
        if record:
            code = (record.get("candidate_reference") or {}).get("field_code")
            if (encoded(record["raw_value"]) != encoded(row["value"])
                    or record["unit"] != row.get("unit", "") or (code and code != record["field_code"])):
                return _change(row, record)
        return None


class EvidenceChecks(attrs.PdfChecks):
    """One verification per PDF, slope and rule per request. Never cache across requests."""

    def __init__(self, paths):
        super().__init__(paths)
        self.slopes = {}
        self.rules = {}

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

    def inspect(self, case):
        issues, changes = set(), []
        reviewed = case.get("acknowledged_archive_changes", {})
        try:
            latest = self.sources(case["slope_id"])
            if latest.detail["identity"]["revision"] != case.get("identity_revision"):
                issues.add("边坡身份已经修改，请核对后新建评价版本")
            for row in case["packet"]["evidence"]:
                if row.get("attribute_record_id"):
                    problems = attrs.validate_frozen(self.paths, row, index=latest.adopted)
                    issues.update(problems)
                    record = latest.records.get(row["attribute_record_id"])
                    if problems and record and record["revision"] != row.get("attribute_revision"):
                        changes.append(_change(row, record))
                    continue
                binding = latest.bindings.get(row["binding_id"])
                if not binding or not binding["identity_ready"] or binding["revision"] != row["revision"]:
                    issues.add("资料归属已经改变，请核对后新建评价版本")
                elif not binding["versions"] or binding["versions"][0]["id"] != row["snapshot_id"]:
                    issues.add("识别证据已有新版本，请核对后新建评价版本")
                else:
                    change = latest.conflict(row)
                    if reviewed.get(row["evidence_id"]) != change:
                        issues.add("原始识别对应的档案属性已变化，请重新核对原文和现值")
                        if change:
                            changes.append(change)
                        elif row["evidence_id"] in latest.originals:
                            changes.append(_change(row, latest.originals[row["evidence_id"]]))
                try:
                    self.source(row["source_hash"])
                except (KeyError, OSError, ValueError):
                    issues.add("原始资料不可用或指纹已经变化")
        except (KeyError, OSError, ValueError):
            issues.add("原始资料不可用或指纹已经变化")
        for rule in case["packet"].get("rules", []):
            try:
                current = self.rule(rule["rule_id"])
                if (current["revision"] != rule["revision"] or current.get("source_status") == "unavailable"
                        or current.get("snapshot_hash") != rule.get("snapshot_hash")
                        or current.get("stale") or current.get("source_stale") or current.get("parameter_error")):
                    issues.add("规则或其原件已更新，请新建评价版本")
            except (KeyError, ValueError, OSError):
                issues.add("规则来源不可用，请先核对")
        return {"stale_reasons": sorted(issues), "evidence_changes": changes}
