"""Explicit, idempotent source/rule upgrades; a catalog GET never applies these."""
from __future__ import annotations

from copy import deepcopy
import re

from . import assessment_rule_library as library
from ..core.storage import read_json

PACKAGE_FILE = "data/standards/assessment_rules.20261127.review.json"
PACKAGE_SCHEMA = "slopekg.assessment-rule-update/1"


def _package(paths, package):
    value = deepcopy(package) if package is not None else read_json(paths.root / PACKAGE_FILE)
    if not isinstance(value, dict) or value.get("schema_version") != PACKAGE_SCHEMA:
        raise ValueError("不支持的规则更新包")
    if not isinstance(value.get("package_id"), str) or not re.fullmatch(r"[A-Za-z0-9_.-]+", value["package_id"]):
        raise ValueError("更新包缺少有效编号")
    library._text(value.get("reason"), "更新包修订原因")
    items = value.get("items")
    if not isinstance(items, list) or not items:
        raise ValueError("更新包没有条目")
    ids = []
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("rule_id"), str):
            raise ValueError("更新条目缺少规则编号")
        ids.append(item["rule_id"])
        revision = item.get("expected_revision")
        if type(revision) is not int or revision < 0:
            raise ValueError("更新条目缺少原修订")
        digest = item.get("expected_snapshot_hash")
        if (revision and (not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest))) or (revision == 0 and digest is not None):
            raise ValueError("更新条目缺少原内容指纹")
        if not isinstance(item.get("entry"), dict) or not item["entry"].get("sources"):
            raise ValueError("更新条目须有新内容及来源")
        sources = item["entry"]["sources"]
        if (not isinstance(sources, list) or any(not isinstance(source, dict)
                or not isinstance(source.get("sha256"), str)
                or not re.fullmatch(r"[0-9a-f]{64}", source["sha256"]) for source in sources)):
            raise ValueError("更新包来源必须预先冻结内容指纹")
        deps = item.get("depends_on", [])
        if not isinstance(deps, list) or any(not isinstance(d, str) for d in deps):
            raise ValueError("更新依赖格式错误")
    if len(set(ids)) != len(ids) or any(d not in ids for item in items for d in item.get("depends_on", [])):
        raise ValueError("更新条目重复或依赖不存在")
    dependencies = {item["rule_id"]: set(item.get("depends_on", [])) for item in items}
    remaining = set(ids)
    while remaining:
        ready = {rid for rid in remaining if not dependencies[rid] & remaining}
        if not ready:
            raise ValueError("更新条目存在循环依赖")
        remaining -= ready
    return value


def _ready(item):
    entry = item["entry"]
    if item["rule_id"] == "PROJECT-DEFORMATION-LOW-GAP" and entry.get("kind") != "incomplete":
        try:
            from .assessment_conditions import get_policy
            from .assessment_agent import SUPPORTED_CONDITION_POLICY_VERSION
            policy = get_policy({**entry, "id": item["rule_id"]})
            if not policy or policy["policy_id"] != SUPPORTED_CONDITION_POLICY_VERSION:
                raise ValueError("低风险后端逐条件校验尚未就绪")
        except (ImportError, KeyError) as exc:
            raise ValueError("低风险后端逐条件校验尚未就绪") from exc
    if entry.get("kind") == "deterministic" and entry.get("mode") == "trial":
        if not library._method_available(entry.get("method_id")):
            raise ValueError("试算方法尚未实现，不能应用该规则")


def _request(package, item, actor):
    return {"id": item["rule_id"], "expected_revision": item["expected_revision"],
            "expected_snapshot_hash": item.get("expected_snapshot_hash"),
            "actor": actor, "reason": package["reason"], "entry": deepcopy(item["entry"]),
            "source_change_reason": item.get("source_change_reason", package["reason"])}


def _preview(paths, package, rows, actor):
    report = {"package_id": package["package_id"], "workspace": str(paths.output_dir.resolve()),
              "applied": False, "items": []}
    for item in package["items"]:
        rid = item["rule_id"]
        history = rows.get(rid, [])
        latest = history[-1] if history else None
        row = {"rule_id": rid, "title": item["entry"].get("title", rid),
               "current_revision": latest["revision"] if latest else 0,
               "expected_revision": item["expected_revision"], "status": "ready"}
        content = {k: v for k, v in (latest or {}).items()
                   if k not in {"update_content_hash", "update_package_id", "update_item_hash"}}
        already = (latest and latest.get("update_package_id") == package["package_id"]
                   and latest.get("update_item_hash") == library._sha(item)
                   and latest.get("update_content_hash") == library._sha(content))
        if already:
            row["status"] = "already_applied"
        elif (row["current_revision"] != item["expected_revision"]
              or (latest and library._sha(latest) != item["expected_snapshot_hash"])):
            row.update(status="conflict", message="已有人工修订或基线内容不同，保留现状并人工核对差异",
                       changed_fields=sorted(k for k, value in item["entry"].items()
                                             if not latest or latest.get(k) != value))
        else:
            try:
                _ready(item)
                library._prepare_entry(paths, _request(package, item, actor), rows)
            except (OSError, ValueError, KeyError) as exc:
                row.update(status="blocked", message=str(exc))
        if already:
            try:
                _ready(item)
                library._sources(paths, item["entry"]["sources"])
            except (OSError, ValueError) as exc:
                row.update(status="blocked", message="已应用版本的来源需核对：" + str(exc))
        report["items"].append(row)
    status = {row["rule_id"]: row for row in report["items"]}
    # Repeated propagation handles dependency chains without relying on input order.
    for _ in report["items"]:
        changed = False
        for item in package["items"]:
            row = status[item["rule_id"]]
            if row["status"] != "ready":
                continue
            blocked = [d for d in item.get("depends_on", []) if status[d]["status"] not in {"ready", "already_applied"}]
            if blocked:
                row.update(status="blocked", message="前置规则存在冲突或未就绪", dependencies=blocked)
                changed = True
        if not changed:
            break
    report["counts"] = {state: sum(row["status"] == state for row in report["items"])
                        for state in ("ready", "already_applied", "conflict", "blocked")}
    return report


def preview_update(paths, package=None):
    """Read-only preview. Source inspection never creates a source catalog."""
    value = _package(paths, package)
    return _preview(paths, value, library._read_revisions(paths), "规则更新预览")


def apply_update(paths, package=None, *, actor="Codex"):
    """Apply all eligible entries in one atomic file replacement, skip conflicts."""
    value = _package(paths, package)
    library._text(actor, "actor")
    with library._write_guard(paths):
        report = _preview(paths, value, library._read_revisions(paths), actor)
        eligible = {r["rule_id"] for r in report["items"] if r["status"] == "ready"}
        selected = [item for item in value["items"] if item["rule_id"] in eligible]
        bodies = [_request(value, item, actor) for item in selected]
        markers = {item["rule_id"]: {"update_package_id": value["package_id"],
                                     "update_item_hash": library._sha(item)} for item in selected}
        # Validation runs again under the same lock before the single atomic write.
        library._save_entries_locked(paths, bodies, update_metadata=markers)
        for row in report["items"]:
            if row["rule_id"] in eligible:
                row.update(status="applied", new_revision=row["current_revision"] + 1)
        report["applied"] = bool(eligible)
        report["counts"] = {state: sum(row["status"] == state for row in report["items"])
                            for state in ("applied", "already_applied", "conflict", "blocked")}
    return report
