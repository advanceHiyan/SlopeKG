"""Store user-authored rules and their audit history."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
import threading
import uuid
from typing import Any

from ..config import PATHS, DemoPaths
from ..core.storage import read_json, read_jsonl, write_json, write_jsonl
from .manual_contract import manual_schema
from .manual_validation import normalize_manual_rule


_WRITE_LOCK = threading.Lock()


def merged_rule_library(base: dict[str, Any], paths: DemoPaths = PATHS) -> dict[str, Any]:
    result = deepcopy(base)
    manual_rows = read_json(paths.manual_rules_json, {"rules": []}).get("rules", [])
    # Historical execution flags are not part of the current catalogue.
    # Leave the stored manual records and their original audit history intact.
    for row in manual_rows:
        for key in ("execution_enabled", "execution_status", "risk_engine_candidate"):
            row.pop(key, None)
    result["rules"] = [*result.get("rules", []), *manual_rows]
    stats = result.setdefault("stats", {})
    stats["rules"] = len(result["rules"])
    stats["manual_rules"] = len(manual_rows)
    return result


def save_manual_rule(body: dict[str, Any], paths: DemoPaths = PATHS) -> dict[str, Any]:
    now = datetime.now().isoformat(timespec="seconds")
    rule_id = str(body.get("id") or f"manual_rule_{uuid.uuid4().hex[:12]}")
    rule = normalize_manual_rule(body, rule_id=rule_id, now=now)
    with _WRITE_LOCK:
        payload = read_json(paths.manual_rules_json, {"schema_version": "1.0", "rules": []})
        rows = payload.setdefault("rules", [])
        previous = next((index for index, row in enumerate(rows) if row.get("id") == rule_id), None)
        if previous is None:
            rows.append(rule)
        else:
            rule["created_at"] = rows[previous].get("created_at", now)
            rows[previous] = rule
        rule.setdefault("created_at", now)
        payload["updated_at"] = now
        write_json(paths.manual_rules_json, payload)
        append_audit(paths, "manual_rule_saved", rule_id, {"approval_status": rule["approval_status"]})
    return rule


def delete_manual_rule(rule_id: str, paths: DemoPaths = PATHS) -> bool:
    if not rule_id.startswith("manual_rule_"):
        return False
    with _WRITE_LOCK:
        payload = read_json(paths.manual_rules_json, {"schema_version": "1.0", "rules": []})
        before = len(payload.get("rules", []))
        payload["rules"] = [row for row in payload.get("rules", []) if row.get("id") != rule_id]
        existed = len(payload["rules"]) != before
        payload["updated_at"] = datetime.now().isoformat(timespec="seconds")
        write_json(paths.manual_rules_json, payload)
        if existed:
            append_audit(paths, "manual_rule_deleted", rule_id, {})
    return existed


def append_audit(paths: DemoPaths, action: str, target_id: str, detail: dict[str, Any]) -> None:
    rows = read_jsonl(paths.manual_audit_jsonl)
    rows.append({
        "id": f"audit_{uuid.uuid4().hex[:12]}", "time": datetime.now().isoformat(timespec="seconds"),
        "action": action, "target_id": target_id, "detail": detail,
    })
    write_jsonl(paths.manual_audit_jsonl, rows[-5000:])
