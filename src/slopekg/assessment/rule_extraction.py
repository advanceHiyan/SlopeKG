from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from pypdf import PdfReader

from ..config import PATHS, DemoPaths
from ..models.prompts import RuleExtraction
from ..models.llm import DEFAULT_DEEPSEEK_MODEL, call_deepseek_json
from ..library.source_catalog import resolve as resolve_source, safe_path
from ..basic_scan.ocr import call_paddle_ocr, make_paddle_ocr
from ..core.storage import discover_pdf_files, ensure_dir, read_json, write_json, write_jsonl


class RuleExtractionPipeline:
    def __init__(self, paths: DemoPaths = PATHS) -> None:
        self.paths = paths

    def run(
        self,
        *,
        use_llm: bool = True,
        llm_model: str = DEFAULT_DEEPSEEK_MODEL,
        force_ocr: bool = False,
        page_selection: dict[str, str] | None = None,
        include_unselected: bool = False,
        progress_callback: Callable[[int, str, str], None] | None = None,
    ) -> dict[str, Any]:
        def progress(percent: int, stage: str, message: str) -> None:
            if progress_callback:
                progress_callback(percent, stage, message)

        progress(1, "cataloging", "正在递归登记规范、指南、论文和工程应用资料")
        documents = self.catalog_documents()
        if not isinstance(include_unselected, bool):
            raise ValueError("include_unselected 必须是布尔值")
        selections = validate_page_selection(documents, page_selection)
        # include_unselected may extend local reading, never the paid request.
        selected_for_model = {key for key, choice in selections.items()
                              if choice.strip().lower() not in {"none", "auto"}}
        selected_total = 0
        for document in documents:
            choice = selections.get(document["id"], "auto")
            selected = select_rule_pages(choice, document["pages"], document.get("target_pages", []),
                include_unselected=include_unselected and document["source_type"] not in {"engineering_application", "duplicate_reference"})
            document.update(selection_basis=choice, selected_pages=selected, selected_page_count=len(selected))
            selected_total += len(selected)
        if not selected_total or (use_llm and not selected_for_model):
            raise ValueError("请明确选择要提取的文档和页码。")
        ensure_dir(self.paths.rules_dir)
        ensure_dir(self.paths.rules_dir / "pages")
        cached_pages = {
            (row.get("document_id"), int(row.get("page", 0)), row.get("source_sha256")): row
            for row in read_json(self.paths.rules_dir / "page_text.json", [])
        }
        processed = 0
        page_rows: list[dict[str, Any]] = []
        ocr_engine: Any = None
        for document in documents:
            target_pages = document["selected_pages"]
            if target_pages:
                pdf = resolve_source(self.paths.root, document["path"], sha256=document.get("source_sha256"))
            for page_no in target_pages:
                cache_key = (document["id"], page_no, document["source_sha256"])
                cached = cached_pages.get(cache_key)
                if cached and not force_ocr:
                    row = cached
                else:
                    row, ocr_engine = extract_rule_page(
                        pdf,
                        document,
                        page_no,
                        self.paths.rules_dir / "pages",
                        root=self.paths.root,
                        ocr_engine=ocr_engine,
                    )
                row = {
                    **row,
                    "source_type": document["source_type"],
                    "document_priority": document["priority"],
                    "authority": document["authority"],
                }
                page_rows.append(row)
                processed += 1
                progress(
                    5 + round(50 * processed / selected_total),
                    "ocr",
                    f"规则页识别 {document['code']} 第{page_no}页（{processed}/{selected_total}）",
                )
            own_pages = [row for row in page_rows if row["document_id"] == document["id"]]
            document["read_pages"] = [row["page"] for row in own_pages if row.get("text_chars", 0) > 0]
            document["empty_pages"] = [row["page"] for row in own_pages if not row.get("text_chars", 0)]
            document["processing_status"] = ("cataloged_only" if not target_pages else
                                              "content_read" if document["read_pages"] else "read_empty")
        write_json(self.paths.rules_dir / "page_text.json", page_rows)
        write_jsonl(self.paths.rules_dir / "page_text.jsonl", page_rows)

        progress(58, "structuring", "正在按编号整理条文")
        clauses = extract_clauses(page_rows)
        llm_rules: list[dict[str, Any]] = []
        llm_formulas: list[dict[str, Any]] = []
        threshold_tables: list[dict[str, Any]] = []
        llm_runs: list[dict[str, Any]] = []
        llm_cache_path = self.paths.rules_dir / "llm_cache.json"
        llm_cache = read_json(llm_cache_path, {})
        if use_llm:
            from ..models.settings import resolve
            from ..models.model_client import CompatibleVisionClient
            selected_profile = resolve(self.paths.root, 'rules')
            configured_client = CompatibleVisionClient(selected_profile, self.paths.root)
            llm_model = selected_profile.model
            selected_docs = [row for row in documents if row["read_pages"] and row["id"] in selected_for_model]
            for index, document in enumerate(selected_docs, start=1):
                samples = [row for row in page_rows if row["document_id"] == document["id"] and row.get("text")]
                if not samples:
                    continue
                progress(
                    60 + round(25 * (index - 1) / len(selected_docs)),
                    "semantic",
                    f"正在结构化 {document['code']} 的规则、公式和阈值表",
                )
                cache_key = semantic_cache_key(document, samples, json.dumps(selected_profile.identity(), sort_keys=True))
                cached_result = llm_cache.get(cache_key)
                if isinstance(cached_result, dict) and isinstance(cached_result.get("payload"), dict):
                    payload = cached_result["payload"]
                    metadata = {**cached_result.get("metadata", {}), "cache_hit": True}
                else:
                    payload, metadata = extract_with_llm(document, samples, model=llm_model, client=configured_client)
                    metadata = {**metadata, "cache_hit": False}
                    llm_cache[cache_key] = {"payload": payload, "metadata": metadata}
                    write_json(llm_cache_path, llm_cache)
                validated = validate_llm_payload(document, samples, payload)
                llm_rules.extend(validated["rules"])
                llm_formulas.extend(validated["formulas"])
                threshold_tables.extend(validated["threshold_tables"])
                llm_runs.append(
                    {
                        "document_id": document["id"],
                        "model": metadata.get("model", llm_model),
                        "cache_hit": metadata.get("cache_hit", False),
                        "usage": metadata.get("usage", {}),
                        "accepted_rules": len(validated["rules"]),
                        "accepted_formulas": len(validated["formulas"]),
                        "accepted_tables": len(validated["threshold_tables"]),
                        "rejected": validated["rejected"],
                    }
                )
        rules = _distinct(llm_rules)
        formulas = _distinct(llm_formulas)
        threshold_tables = _distinct(threshold_tables)
        for document in documents:
            count = sum(row.get("document_id") == document["id"] for row in [*clauses, *rules, *formulas, *threshold_tables])
            document["extracted_candidate_count"] = count
            document["content_status"] = ("candidates_extracted" if count else
                                           "read_no_candidates" if document.get("read_pages") else document["processing_status"])
        library = {
            "schema_name": "slope_rule_library",
            "schema_version": "1.0.0-candidate",
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "publication_status": "candidate_not_approved",
            "execution_enabled": False,
            "documents": documents,
            "clauses": clauses,
            "formulas": formulas,
            "threshold_tables": threshold_tables,
            "rules": rules,
            "llm_runs": llm_runs,
            "stats": {
                "documents": len(documents),
                "selected_pages": len(page_rows),
                "native_pages": sum(1 for row in page_rows if row.get("extractor") == "pymupdf_native"),
                "ocr_pages": sum(1 for row in page_rows if row.get("extractor") == "PaddleOCR"),
                "clauses": len(clauses),
                "formulas": len(formulas),
                "threshold_tables": len(threshold_tables),
                "rules": len(rules),
                "approved_rules": 0,
                "evidence_validated_rules": sum(1 for row in rules if row.get("evidence_validation") == "passed"),
            },
        }
        progress(91, "writing", "正在写入规则库、公式库、证据链和质量报告")
        write_json(self.paths.rules_json, library)
        write_jsonl(self.paths.rules_dir / "documents.jsonl", documents)
        write_jsonl(self.paths.rules_dir / "clauses.jsonl", clauses)
        write_jsonl(self.paths.rules_dir / "formulas.jsonl", formulas)
        write_jsonl(self.paths.rules_dir / "threshold_tables.jsonl", threshold_tables)
        write_jsonl(self.paths.rules_dir / "rules.jsonl", rules)
        state = {
            "updated_at": library["generated_at"],
            "status": "completed",
            "publication_status": library["publication_status"],
            "execution_enabled": False,
            "stats": library["stats"],
            "llm": {**(selected_profile.identity() if use_llm else {}),
                    "enabled": use_llm, "model": llm_model, "runs": llm_runs},
            "quality": rule_quality_report(library),
            "outputs": {
                "library": str(self.paths.rules_json.relative_to(self.paths.root)),
                "rules_dir": str(self.paths.rules_dir.relative_to(self.paths.root)),
            },
        }
        write_json(self.paths.rules_state_json, state)
        progress(100, "completed", f"候选规则库已生成：{len(rules)}条规则、{len(formulas)}个公式")
        return state

    def catalog_documents(self) -> list[dict[str, Any]]:
        """Use the managed source folders. A filename declares neither a standard nor its edition."""
        documents = []
        root = self.paths.raw_dir / "02_规则来源"
        for pdf in discover_pdf_files(self.paths.raw_dir, recursive=True):
            try:
                safe_path(self.paths.root, pdf)
            except ValueError:
                continue
            rule_source = pdf.parent in (root, root / "互联网下载")
            documents.append(document_record(pdf, self.paths, rule_source))
        return documents


def select_rule_pages(choice: str, total: int, automatic: list[int], *, include_unselected: bool = False) -> list[int]:
    """One page grammar for every source; explicit choices never expand silently."""
    if not isinstance(choice, str):
        raise ValueError("选页必须是auto、all、none或页码范围")
    choice = choice.strip().lower()
    if choice == "auto":
        return sorted(set(automatic)) if automatic else (list(range(1, total + 1)) if include_unselected else [])
    if choice == "all":
        return list(range(1, total + 1))
    if choice == "none":
        return []
    pages = set()
    for token in choice.replace("，", ",").split(","):
        match = re.fullmatch(r"\s*(\d+)\s*(?:-\s*(\d+))?\s*", token)
        if not match:
            raise ValueError("选页格式错误，例如1-3,5；也可填写auto、all或none")
        start, stop = int(match[1]), int(match[2] or match[1])
        if not 1 <= start <= stop <= total:
            raise ValueError(f"选页必须在1到{total}之间，且范围起点不大于终点")
        pages.update(range(start, stop + 1))
    return sorted(pages)


def validate_page_selection(documents: list[dict[str, Any]], choices: Any) -> dict[str, str]:
    if choices is None:
        return {}
    if not isinstance(choices, dict):
        raise ValueError("page_selection必须是资料ID到选页表达式的对象")
    by_id = {row["id"]: row for row in documents}
    for doc_id, choice in choices.items():
        if doc_id not in by_id:
            raise ValueError(f"选页资料不存在：{doc_id}")
        select_rule_pages(choice, by_id[doc_id]["pages"], [])
    return choices


def document_record(pdf: Path, paths: DemoPaths, rule_source: bool) -> dict[str, Any]:
    source_hash = sha256_file(pdf)
    reader = PdfReader(str(pdf))
    doc_id = f"rule_doc_{hashlib.sha1(str(pdf.relative_to(paths.root)).encode('utf-8')).hexdigest()[:12]}"
    return {
        "id": doc_id,
        "code": pdf.stem,
        "title": pdf.stem,
        "authority": "",
        "source_type": "rule_source" if rule_source else "engineering_application",
        "priority": "primary" if rule_source else "application",
        "file_name": pdf.name,
        "path": str(pdf.relative_to(paths.root)),
        "pages": len(reader.pages),
        "target_pages": [],
        "source_sha256": source_hash,
        "review_status": "source_cataloged",
    }


def extract_rule_page(
    pdf: Path,
    document: dict[str, Any],
    page_no: int,
    image_dir: Path,
    *,
    root: Path = PATHS.root,
    ocr_engine: Any,
) -> tuple[dict[str, Any], Any]:
    import fitz  # type: ignore

    fitz_doc = fitz.open(pdf)
    try:
        page = fitz_doc.load_page(page_no - 1)
        native = clean_text(page.get_text("text") or "")
        compact = "".join(native.split())
        use_native = len(compact) >= 120 and mojibake_ratio(native) < 0.08
        image_name = f"{document['id']}_p{page_no:04d}.png"
        image_path = image_dir / image_name
        # Called only for a cache miss or forced extraction. The stable page
        # image name must be refreshed too, or changed PDFs show old evidence.
        pixmap = page.get_pixmap(matrix=fitz.Matrix(2.2, 2.2), alpha=False)
        pixmap.save(image_path)
    finally:
        fitz_doc.close()
    if use_native:
        text = native
        extractor = "pymupdf_native"
        confidence = 1.0
    else:
        if ocr_engine is None:
            ocr_engine = make_paddle_ocr()
        raw = call_paddle_ocr(ocr_engine, image_path)
        items = normalize_ocr_text(raw)
        text = "\n".join(row["text"] for row in items)
        extractor = "PaddleOCR"
        scores = [row["confidence"] for row in items if row["confidence"] is not None]
        confidence = round(sum(scores) / len(scores), 4) if scores else None
    return {
        "id": f"{document['id']}_p{page_no:04d}",
        "document_id": document["id"],
        "document_code": document["code"],
        "page": page_no,
        "text": text,
        "extractor": extractor,
        "confidence": confidence,
        "image_path": str(image_path.relative_to(root)),
        "source_path": document["path"],
        "source_sha256": document["source_sha256"],
        "text_chars": len("".join(text.split())),
        "review_status": "automatic_extraction_pending_review",
    }, ocr_engine


def normalize_ocr_text(raw: Any) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if not raw:
        return rows
    mappings = raw if isinstance(raw, list) else [raw]
    for item in mappings:
        if isinstance(item, dict) or hasattr(item, "get"):
            texts = item.get("rec_texts") or item.get("texts") or []
            scores = item.get("rec_scores") or item.get("scores") or []
            for index, text in enumerate(texts):
                score = scores[index] if index < len(scores) else None
                rows.append({"text": str(text), "confidence": float(score) if score is not None else None})
            continue
        if isinstance(item, list):
            for nested in item:
                if isinstance(nested, dict) or hasattr(nested, "get"):
                    rows.extend(normalize_ocr_text(nested))
                elif isinstance(nested, list) and len(nested) == 2:
                    try:
                        text, score = nested[1]
                        rows.append({"text": str(text), "confidence": float(score)})
                    except Exception:
                        continue
    return rows


def extract_clauses(page_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    clauses: list[dict[str, Any]] = []
    heading = re.compile(r"(?m)^(?P<number>\d+(?:\.\d+){1,3})\s+(?P<title>[^\n]{2,80})$")
    for page in page_rows:
        if page.get("source_type") != "rule_source":
            continue
        text = page.get("text", "")
        matches = list(heading.finditer(text))
        for index, match in enumerate(matches):
            end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
            body = text[match.start():end].strip()
            clauses.append(
                {
                    "id": f"clause_{page['document_id']}_{page['page']:04d}_{index+1:02d}",
                    "document_id": page["document_id"],
                    "document_code": page["document_code"],
                    "clause_no": match.group("number"),
                    "title": match.group("title").strip(),
                    "text": body,
                    "page": page["page"],
                    "evidence_page_id": page["id"],
                    "review_status": "automatic_candidate",
                }
            )
    return clauses


def extract_with_llm(
    document: dict[str, Any],
    pages: list[dict[str, Any]],
    *,
    model: str,
    client=None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    source = "\n\n".join(RuleExtraction.PAGE.format(page=row['page'], text=row['text']) for row in pages)
    prompt = RuleExtraction.USER.format(
        code=document['code'], title=document['title'], source_type=document['source_type'],
        topics=json.dumps(document.get('topics', []), ensure_ascii=False), source=source,
    )
    if client is not None:
        return client.complete(system=RuleExtraction.SYSTEM, prompt=prompt, images=[])
    return call_deepseek_json(system_prompt=RuleExtraction.SYSTEM, user_prompt=prompt, model=model)


def validate_llm_payload(
    document: dict[str, Any],
    pages: list[dict[str, Any]],
    payload: dict[str, Any],
) -> dict[str, Any]:
    by_page = {int(row["page"]): row for row in pages}
    result: dict[str, Any] = {"rules": [], "formulas": [], "threshold_tables": [], "rejected": 0}
    for kind in ("rules", "formulas", "threshold_tables"):
        for item in payload.get(kind, []) if isinstance(payload.get(kind), list) else []:
            if not isinstance(item, dict):
                result["rejected"] += 1
                continue
            page_no = safe_int(item.get("page"))
            page = by_page.get(page_no)
            quote = clean_text(str(item.get("evidence_quote") or ""))
            if not page or not quote or normalized_quote(quote) not in normalized_quote(page["text"]):
                result["rejected"] += 1
                continue
            if kind == "formulas":
                expression = clean_text(str(item.get("expression_text") or ""))
                if not expression or normalized_quote(expression) not in normalized_quote(page["text"]):
                    result["rejected"] += 1
                    continue
            if kind == "threshold_tables":
                rows = item.get("rows")
                if not isinstance(rows, list) or not rows or not all(isinstance(r, dict) and r for r in rows):
                    result["rejected"] += 1
                    continue
            base = {
                **item,
                "document_id": document["id"],
                "document_code": document["code"],
                "page": page_no,
                "evidence_page_id": page["id"],
                "extraction_method": "deepseek_structured_candidate",
                "prompt_version": RuleExtraction.VERSION,
                "evidence_validation": "passed",
                "approval_status": "candidate_pending_review",
                "execution_enabled": False,
            }
            prefix = {"rules": "rule_llm", "formulas": "formula_llm", "threshold_tables": "table_llm"}[kind]
            seed = json.dumps([document['id'], page_no, item], ensure_ascii=False, sort_keys=True)
            base["id"] = f"{prefix}_{hashlib.sha256(seed.encode('utf-8')).hexdigest()[:16]}"
            result[kind].append(base)
    return result


def _distinct(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    # The same passage may support multiple rules, variables or applicability conditions.
    return list({row["id"]: row for row in rows}.values())


def rule_quality_report(library: dict[str, Any]) -> dict[str, Any]:
    rules = library.get("rules", [])
    formulas = library.get("formulas", [])
    documents = library.get("documents", [])
    return {
        "source_catalog_coverage": 1.0 if documents else 0.0,
        "rule_evidence_coverage": ratio(sum(row.get("evidence_validation") == "passed" for row in rules), len(rules)),
        "formula_evidence_coverage": ratio(sum(row.get("evidence_validation") == "passed" for row in formulas), len(formulas)),
        "approved_rule_count": sum(row.get("approval_status") == "approved" for row in rules),
        "executable_rule_count": sum(bool(row.get("execution_enabled")) for row in rules),
        "limitations": [
            "候选规则尚未经过交通部研究院审核，不参与正式风险计算。",
            "公式必须逐符号核验，当前仅作为公式候选展示。",
            "规范版本有效性和引用关系仍需建立审核记录。",
        ],
    }


def semantic_cache_key(document: dict[str, Any], pages: list[dict[str, Any]], model: str) -> str:
    payload = {
        "prompt_version": RuleExtraction.VERSION,
        "model": model,
        "document_id": document["id"],
        "source_sha256": document["source_sha256"],
        "pages": [(row["page"], row.get("text", "")) for row in pages],
    }
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def clean_text(value: str) -> str:
    value = value.replace("\u00a0", " ").replace("\r", "\n")
    return "\n".join(re.sub(r"[ \t]+", " ", line).strip() for line in value.splitlines() if line.strip())


def normalized_quote(value: str) -> str:
    return re.sub(r"\s+", "", clean_text(str(value))).replace("＜", "<").replace("＞", ">")


def mojibake_ratio(value: str) -> float:
    if not value:
        return 1.0
    suspicious = sum(1 for char in value if (ord(char) < 32 and char not in "\n\t") or char == "\ufffd")
    return suspicious / max(len(value), 1)


def safe_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def ratio(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator, 4) if denominator else None


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
