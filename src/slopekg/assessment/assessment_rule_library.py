"""Versioned assessment rules: calculations, qualitative context and explicit gaps.

Generated extraction candidates remain separate from human revisions. Reading this
catalog never registers sources or writes a database. A rule's source verification,
software executability and professional adoption are intentionally separate facts.
"""
from __future__ import annotations

from copy import deepcopy
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import posixpath
import re
import sqlite3
import threading
import uuid
from zipfile import BadZipFile, ZipFile
from xml.etree import ElementTree

from ..library.source_catalog import catalog_path, digest_file, resolve, safe_path
from ..standard_assessment.contract import VersionConflict
from ..core.storage import read_json, write_json

SCHEMA_VERSION = "slopekg.assessment-rules/1"
SEED_FILE = "data/standards/assessment_rules.review.json"
KINDS = {"deterministic", "qualitative", "incomplete"}
MODES = {"candidate", "context", "trial", "disabled"}
BRANCHES = {"macro", "calculation", "standard", "scoring", "monitoring", "external", "integration"}
METHOD_IDS = {"bishop_d30", "imbalance_d30", "thrust_3334", "stability_gb", "stability_3334", "interval_score",
              "circular_project_20261127", "planar_project_20261127"}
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


@contextmanager
def _write_guard(paths):
    """Serialize API and CLI writers; OS locks release even if a process exits."""
    with _WRITE_LOCK:
        paths.manual_dir.mkdir(parents=True, exist_ok=True)
        with (paths.manual_dir / ".assessment_rules.lock").open("a+b") as lock:
            lock.seek(0, os.SEEK_END)
            if lock.tell() == 0:
                lock.write(b"0")
                lock.flush()
            lock.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise VersionConflict("规则正在被另一进程修改，请稍后重试") from exc
            try:
                yield
            finally:
                lock.seek(0)
                if os.name == "nt":
                    msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def _pptx_slides(path):
    """Validate logical slide order, rather than counting arbitrary ZIP members."""
    ns = {"p": "http://schemas.openxmlformats.org/presentationml/2006/main",
          "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships"}
    try:
        with ZipFile(path) as archive:
            presentation = ElementTree.fromstring(archive.read("ppt/presentation.xml"))
            rels = ElementTree.fromstring(archive.read("ppt/_rels/presentation.xml.rels"))
            relation = {}
            for rel in rels:
                rid = rel.get("Id")
                if rid in relation:
                    raise ValueError("PPT包含重复关系编号")
                relation[rid] = rel
            ordered = []
            for slide in presentation.findall("./p:sldIdLst/p:sldId", ns):
                rel = relation.get(slide.get("{" + ns["r"] + "}id"))
                if rel is None or rel.get("TargetMode") == "External" or not rel.get("Type", "").endswith("/slide"):
                    raise ValueError("PPT幻灯片关系无效")
                raw = rel.get("Target", "")
                if "\\" in raw or not raw:
                    raise ValueError("PPT幻灯片位置无效")
                part = posixpath.normpath(raw.lstrip("/") if raw.startswith("/") else "ppt/" + raw)
                if not part.startswith("ppt/") or part in ordered:
                    raise ValueError("PPT幻灯片位置重复或越界")
                xml = ElementTree.fromstring(archive.read(part))
                if xml.tag != "{" + ns["p"] + "}sld":
                    raise ValueError("PPT幻灯片内容无效")
                ordered.append(part)
            if not ordered:
                raise ValueError("PPT没有可定位的幻灯片")
            return ordered
    except (BadZipFile, KeyError, ElementTree.ParseError) as exc:
        raise ValueError("PPT结构损坏或缺少幻灯片关系") from exc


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
        if path.suffix.lower() == ".pptx":
            slides = _pptx_slides(path)
            if any(type(p) is not int or not 1 <= p <= len(slides) for p in source.get("pages", [])):
                raise ValueError("幻灯片编号超出原件范围")
            result.update(source_kind="slides", slide_count=len(slides))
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
    if row.get("kind") == "deterministic" and row.get("mode") == "trial" and row["method_available"]:
        from .assessment_calculations import validate_rule_parameters
        try:
            validate_rule_parameters(row["method_id"], row.get("method_parameters", {}))
        except ValueError as exc:
            row["parameter_error"] = str(exc)
    row["executable"] = (row.get("kind") == "deterministic" and row.get("mode") == "trial"
                         and row["method_available"] and row["source_status"] == "current" and not row.get("parameter_error"))
    row["context_available"] = (row.get("mode") in {"context", "trial"}
                                and row.get("kind") != "incomplete" and row["source_status"] == "current" and not row.get("parameter_error"))
    row["expert_approved"] = False
    from .assessment_conditions import get_policy
    row["evaluation_policy"] = get_policy(record)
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
        if path.suffix.lower() not in {".pdf", ".docx", ".md", ".txt", ".pptx"}:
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
        if len(pages) != len(set(pages)):
            raise ValueError("来源页码不能重复")
        if path.suffix.lower() == ".pptx":
            slides = _pptx_slides(actual)
            if not pages or any(p > len(slides) for p in pages):
                raise ValueError("PPT来源须提供有效的幻灯片编号")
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
    from .assessment_conditions import validate_project_method_output
    validate_project_method_output(record)
    if record.get("id") == "PROJECT-DEFORMATION-LOW-GAP" and record["kind"] != "incomplete":
        if (record["kind"] != "qualitative" or record["mode"] not in {"candidate", "context", "disabled"}
                or record["allowed_outputs"] not in ([], ["低风险—蠕变变形"])):
            raise ValueError("低风险条款必须使用固定的定性条件核对，不能修改为其他算法或等级")
    for name in ("method_parameters", "context"):
        if not isinstance(record.get(name, {}), dict):
            raise ValueError(name + " must be an object")
    if record["kind"] == "deterministic" and record["mode"] == "trial":
        from .assessment_calculations import validate_rule_parameters
        try:
            validate_rule_parameters(method, record.get("method_parameters", {}))
        except ValueError as exc:
            raise ValueError(f"请核对规则固定参数。{exc}") from exc
    _canonical(record)  # reject NaN/Infinity and non-JSON objects


def _prepare_entry(paths, body, rows):
    """Shared validation for single edits and atomic, version-checked batches."""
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
    history = rows.get(rid, [])
    latest = history[-1] if history else None
    current = latest["revision"] if latest else 0
    if expected != current or (body.get("expected_snapshot_hash") is not None
                              and (not latest or _sha(latest) != body["expected_snapshot_hash"])):
        raise VersionConflict("规则已被修改，请刷新后再保存")
    record = deepcopy(latest) if latest else {
            "id": rid, "kind": "qualitative", "mode": "candidate", "branch": "macro",
            "title": "", "condition_text": "", "output_text": "", "output_kind": "observation",
            "method_id": None, "method_parameters": {}, "context": {},
    }
    for marker in ("update_package_id", "update_item_hash", "update_content_hash"):
        record.pop(marker, None)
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
    return rid, history + [record]


def _save_entries_locked(paths, bodies, *, update_metadata=None):
    rows = _read_revisions(paths)
    manual = read_json(_manual_file(paths), {"schema_version": SCHEMA_VERSION, "entries": {}})
    ids = []
    for body in bodies:
        rid, revisions = _prepare_entry(paths, body, rows)
        if rid in ids:
            raise ValueError("一次更新不能重复修改同一规则")
        if update_metadata and rid in update_metadata:
            revisions[-1]["update_content_hash"] = _sha(revisions[-1])
            revisions[-1].update(update_metadata[rid])
        manual["entries"][rid] = {"revisions": revisions}
        rows[rid] = revisions
        ids.append(rid)
    if ids:
        write_json(_manual_file(paths), manual)
    return ids


def save_entry(paths, body):
    """Append one revision, preserving the same checks used for package updates."""
    with _write_guard(paths):
        rid = _save_entries_locked(paths, [body])[0]
    return get_entry(paths, rid)
