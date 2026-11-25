"""Versioned assessment rules: calculations, qualitative context and explicit gaps.

Generated extraction candidates remain separate from human revisions. Reading this
catalog never registers sources or writes a database. A rule's source verification,
software executability and professional adoption are intentionally separate facts.
"""
from __future__ import annotations

from copy import deepcopy
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import threading
import uuid

from .source_catalog import catalog_path, digest_file, resolve, safe_path
from .standard_assessment.contract import VersionConflict
from .storage import read_json, write_json

SCHEMA_VERSION = "slopekg.assessment-rules/1"
SEED_FILE = "data/standards/assessment_rules.review.json"
KINDS = {"deterministic", "qualitative", "incomplete"}
MODES = {"candidate", "context", "trial", "disabled"}
BRANCHES = {"macro", "calculation", "standard", "scoring", "monitoring", "external", "integration"}
METHOD_IDS = {"bishop_d30", "imbalance_d30", "thrust_3334", "stability_gb", "stability_3334", "interval_score"}
TEXT_FIELDS = {"title", "branch", "condition_text", "output_text", "output_kind", "kind", "mode"}
LIST_FIELDS = {"hazard_types", "allowed_outputs", "input_requirements", "limitations", "review_issues"}
EDITABLE = TEXT_FIELDS | LIST_FIELDS | {"method_id", "method_parameters", "context", "sources", "origin_candidate_id"}
_WRITE_LOCK = threading.RLock()


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha(value):
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _manual_file(paths):
    return paths.manual_dir / "assessment_rules.json"


def _read_revisions(paths):
    seed = read_json(paths.root / SEED_FILE, {"entries": []})
    rows = {}
    for record in seed.get("entries", []):
        if record["id"] in rows:
            raise ValueError("duplicate seed rule id")
        rows[record["id"]] = [deepcopy(record)]
    manual = read_json(_manual_file(paths), {"schema_version": SCHEMA_VERSION, "entries": {}})
    if manual.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("unsupported assessment rule library version")
    for rid, record in manual.get("entries", {}).items():
        revisions = record.get("revisions", [])
        if not revisions or any(r.get("id") != rid or r.get("revision") != n for n, r in enumerate(revisions, 1)):
            raise ValueError("invalid assessment rule revision history")
        rows[rid] = deepcopy(revisions)
    return rows


def _source_status(paths, source):
    result = deepcopy(source)
    try:
        path = resolve(paths.root, source.get("path"),
                       document_id=source.get("source_document_id"), sha256=source.get("sha256"))
        if not source.get("sha256"):
            raise ValueError("来源缺少已冻结的内容指纹")
        result.update(status="current", resolved_path=path.relative_to(paths.root.resolve()).as_posix())
        # Resolve a previously registered stable identity without registering on GET.
        cp = catalog_path(paths.root)
        if cp.is_file() and not result.get("source_document_id"):
            with closing(sqlite3.connect(cp.resolve().as_uri() + "?mode=ro", uri=True)) as db:
                ids = db.execute("SELECT document_id FROM versions WHERE sha256=? AND relative_path=?",
                                 (source["sha256"], result["resolved_path"])).fetchall()
            if len(ids) == 1:
                result["source_document_id"] = ids[0][0]
    except FileNotFoundError:
        result.update(status="missing", error="原件当前不可用")
    except (OSError, ValueError, sqlite3.Error) as exc:
        result.update(status="stale", error=str(exc))
    return result


def _method_available(method_id):
    if method_id not in METHOD_IDS:
        return False
    try:
        from .assessment_calculations import methods
        available = methods()
        return any((r.get("id") or r.get("method_id")) == method_id for r in available)
    except ImportError:
        return False


def _decorate(paths, record, source_cache=None):
    row = deepcopy(record)
    source_cache = {} if source_cache is None else source_cache
    verified = []
    for source in row.get("sources", []):
        key = _canonical(source)
        if key not in source_cache:
            source_cache[key] = _source_status(paths, source)
        verified.append(deepcopy(source_cache[key]))
    row["sources"] = verified
    row["source_status"] = "current" if verified and all(s["status"] == "current" for s in verified) else "unavailable"
    row["method_available"] = _method_available(row.get("method_id"))
    row["executable"] = (row.get("kind") == "deterministic" and row.get("mode") == "trial"
                         and row["method_available"] and row["source_status"] == "current")
    row["context_available"] = (row.get("mode") in {"context", "trial"}
                                and row.get("kind") != "incomplete" and row["source_status"] == "current")
    row["expert_approved"] = False
    row["snapshot_hash"] = _sha(record)
    return row


def catalog(paths):
    """Return current rules; rule snapshots and local source state stay distinguishable."""
    cache = {}
    entries = [_decorate(paths, revisions[-1], cache) for revisions in _read_revisions(paths).values()]
    return {"schema_version": SCHEMA_VERSION, "entries": entries,
            "stats": {"total": len(entries),
                      "calculable": sum(e["executable"] for e in entries),
                      "context": sum(e["context_available"] and e["kind"] == "qualitative" for e in entries),
                      "incomplete": sum(e["kind"] == "incomplete" for e in entries),
                      "source_unavailable": sum(e["source_status"] != "current" for e in entries)}}


def get_entry(paths, id, revision=None):
    rows = _read_revisions(paths)
    if id not in rows:
        raise KeyError("未找到规则")
    history = rows[id]
    if revision is None:
        record = history[-1]
    else:
        if type(revision) is not int or revision < 1:
            raise ValueError("revision must be a positive integer")
        record = next((r for r in history if r["revision"] == revision), None)
        if record is None:
            raise KeyError("未找到规则修订")
    result = _decorate(paths, record)
    result["latest_revision"] = history[-1]["revision"]
    result["history"] = [{k: r.get(k) for k in ("id", "revision", "title", "mode", "actor", "reason", "created_at")}
                         for r in history]
    return result


def _text(value, name, *, empty=False):
    if not isinstance(value, str) or (not empty and not value.strip()):
        raise ValueError(name + " must be nonempty text")
    return value.strip()


def _sources(paths, values):
    if not isinstance(values, list) or not values:
        raise ValueError("至少提供一个可定位的规则来源")
    result = []
    for source in values:
        if not isinstance(source, dict):
            raise ValueError("invalid rule source")
        unknown = source.keys() - {"path", "sha256", "source_document_id", "pages", "clause", "quote", "standard"}
        if unknown:
            raise ValueError("来源校核状态由服务端维护，不能通过编辑框提交")
        raw = _text(source.get("path"), "source.path")
        path = safe_path(paths.root, raw)
        data_root = (paths.root / "data" / "rawPDF").resolve()
        if not path.is_relative_to(data_root):
            raise ValueError("规则原件须在项目开放资料目录 data/rawPDF 中")
        if path.suffix.lower() not in {".pdf", ".docx", ".md", ".txt"}:
            raise ValueError("不支持的规则原件类型")
        actual = resolve(paths.root, raw, document_id=source.get("source_document_id"), sha256=source.get("sha256"))
        if not actual.is_relative_to(data_root):
            raise ValueError("规则原件须在项目开放资料目录 data/rawPDF 中")
        if source.get("source_document_id"):
            path_target = resolve(paths.root, raw, sha256=source.get("sha256"))
            if actual != path_target:
                raise ValueError("资料编号与所给路径不对应")
        pages = source.get("pages", [])
        if not isinstance(pages, list) or any(type(p) is not int or p < 1 for p in pages):
            raise ValueError("物理页码必须为正整数")
        clause = _text(source.get("clause", ""), "source.clause", empty=True)
        if not pages and not clause:
            raise ValueError("规则来源须有物理页码或条款位置")
        row = {"path": path.relative_to(paths.root.resolve()).as_posix(), "sha256": digest_file(actual),
               "pages": pages, "clause": clause, "quote": _text(source.get("quote", ""), "source.quote", empty=True),
               "standard": _text(source.get("standard", ""), "source.standard", empty=True),
               "source_check": "unchecked"}
        if source.get("source_document_id"):
            row["source_document_id"] = source["source_document_id"]
        result.append(row)
    return result


def _validate_entry(record):
    for name in TEXT_FIELDS:
        record[name] = _text(record.get(name, ""), name, empty=name in {"condition_text", "output_text"})
    if record["kind"] not in KINDS or record["mode"] not in MODES or record["branch"] not in BRANCHES:
        raise ValueError("未知规则类型、使用方式或分支")
    for name in LIST_FIELDS:
        value = record.get(name, [])
        if not isinstance(value, list) or any(not isinstance(x, str) or not x.strip() for x in value):
            raise ValueError(name + " must be a list of nonempty text")
        record[name] = value
    if record["kind"] == "incomplete" and record["mode"] not in {"candidate", "disabled"}:
        raise ValueError("缺失规则只能登记为候选或停用")
    method = record.get("method_id")
    if method is not None and method not in METHOD_IDS:
        raise ValueError("未知计算方法，不能执行编辑框中的代码")
    if record["kind"] == "deterministic" and record["mode"] == "trial" and not method:
        raise ValueError("试算规则须绑定已登记的计算方法")
    if record["kind"] != "deterministic" and (method or record["mode"] == "trial"):
        raise ValueError("定性或缺失条款不能伪装成已实现计算")
    for name in ("method_parameters", "context"):
        if not isinstance(record.get(name, {}), dict):
            raise ValueError(name + " must be an object")
    _canonical(record)  # reject NaN/Infinity and non-JSON objects


def save_entry(paths, body):
    """Append a full revision; editing never silently approves a source or a rule."""
    if not isinstance(body, dict) or not isinstance(body.get("entry"), dict):
        raise ValueError("entry object required")
    actor = _text(body.get("actor"), "actor")
    reason = _text(body.get("reason"), "reason")
    expected = body.get("expected_revision")
    if type(expected) is not int or expected < 0:
        raise ValueError("expected_revision must be a nonnegative integer")
    changes = deepcopy(body["entry"])
    if changes.keys() - EDITABLE:
        raise ValueError("包含只读字段或未知字段：" + ", ".join(sorted(changes.keys() - EDITABLE)))
    rid = body.get("id") or "rule_" + uuid.uuid4().hex
    if not isinstance(rid, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,119}", rid):
        raise ValueError("invalid rule id")
    with _WRITE_LOCK:
        rows = _read_revisions(paths)
        history = rows.get(rid, [])
        latest = history[-1] if history else None
        current = latest["revision"] if latest else 0
        if expected != current:
            raise VersionConflict("规则已被修改，请刷新后再保存")
        record = deepcopy(latest) if latest else {
            "id": rid, "kind": "qualitative", "mode": "candidate", "branch": "macro",
            "title": "", "condition_text": "", "output_text": "", "output_kind": "observation",
            "method_id": None, "method_parameters": {}, "context": {},
        }
        proposed_sources = changes.pop("sources", None)
        if proposed_sources is not None:
            if latest and proposed_sources == latest.get("sources"):
                pass
            else:
                if latest and not isinstance(body.get("source_change_reason"), str):
                    raise ValueError("更换来源须另写source_change_reason，原修订仍保留")
                if latest and not body["source_change_reason"].strip():
                    raise ValueError("更换来源须说明理由")
                record["sources"] = _sources(paths, proposed_sources)
                record["source_change_reason"] = body.get("source_change_reason", "首次登记")
        elif not latest:
            raise ValueError("新规则须提供原件来源")
        record.update(changes)
        _validate_entry(record)
        record.update(revision=current + 1, actor=actor, reason=reason,
                      created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                      interpretation_status="edited_unreviewed", expert_approved=False,
                      adoption_status="not_confirmed", schema_version=SCHEMA_VERSION)
        manual = read_json(_manual_file(paths), {"schema_version": SCHEMA_VERSION, "entries": {}})
        manual["entries"][rid] = {"revisions": history + [record]}
        write_json(_manual_file(paths), manual)
    return get_entry(paths, rid)
