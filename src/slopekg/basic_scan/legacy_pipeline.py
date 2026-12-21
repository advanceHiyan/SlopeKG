"""基读 Basic implementation (legacy compatibility module); no external model calls."""
from __future__ import annotations
from ..library.source_catalog import basic_files

from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from ..config import PATHS, DemoPaths
from ..core.deps import dependency_report
from .extractors import extract_domain_candidates
from ..graph.multimodal import build_multimodal_outputs
from .ocr import OcrRunner, with_layout_groups
from .geometry import project_ocr_boxes
from .parsers import PdfParser, file_sha256, GEOMETRY_VERSION
from ..evaluation.quality import evaluate_automatic_pipeline
from ..graph.schema import interface_payload, schema_payload
from ..core.provenance import runtime_identity, version_status
from ..core.storage import (
    discover_pdf_files,
    ensure_dir,
    read_json,
    read_jsonl,
    write_json,
    write_jsonl,
)
from ..core.pipeline_lock import single_pipeline_run


class LegacyPipeline:
    def __init__(self, paths: DemoPaths = PATHS):
        self.paths = paths

    @single_pipeline_run
    def run(
        self,
        ocr_pages: int = 1000,
        force_ocr: bool = False,
        parse_mode: str = "basic",
        reuse_parsed: bool = False,
        ocr_scope: str = "all",
        ocr_device: str = "auto",
        ocr_workers: int = 4,
        ocr_batch_size: int = 0,
        progress_callback: Callable[[int, str, str], None] | None = None,
    ) -> dict[str, Any]:
        if parse_mode != "basic":
            raise ValueError("旧文字deep已移除，请选择基读、整读或智能识别")
        if ocr_scope not in {"all", "changed"}:
            raise ValueError("ocr_scope must be 'all' or 'changed'")
        if ocr_device not in {"auto", "cpu", "gpu"}:
            raise ValueError("ocr_device must be 'auto', 'cpu' or 'gpu'")
        ocr_workers = max(1, min(16, int(ocr_workers)))
        ocr_batch_size = max(0, min(32, int(ocr_batch_size)))
        def progress(percent: int, stage: str, message: str) -> None:
            if progress_callback:
                progress_callback(percent, stage, message)

        progress(1, "preparing", "正在检查输入目录和运行环境")
        ensure_dir(self.paths.output_dir)
        if reuse_parsed:
            progress(8, "parsing", "正在载入已有逐页解析结果")
            parsed = self.load_parsed_documents()
            progress(50, "parsing", f"已载入 {len(parsed['documents'])} 份文档、{len(parsed['pages'])} 页")
        else:
            parsed = self.parse_documents(
                progress_callback=lambda current, total, file_name, page_no: progress(
                    5 + round(45 * current / max(total, 1)),
                    "parsing",
                    f"逐页解析 {file_name} 第 {page_no} 页（{current}/{total}）",
                )
            )

        current_tasks = {row.get("id"): row for row in parsed["ocr_tasks"]}
        existing_ocr_results = [
            row for row in read_jsonl(self.paths.parsed_dir / "ocr_results.jsonl")
            if ocr_result_is_current(row, current_tasks.get(row.get("task_id")))
        ]
        existing_ocr_results = project_ocr_boxes(existing_ocr_results, parsed["ocr_tasks"], self.paths.root)
        checkpoint_tasks = mark_cached_ocr_tasks(parsed["ocr_tasks"], existing_ocr_results)
        checkpoint_parsed = {**parsed, "ocr_results": existing_ocr_results}
        if existing_ocr_results:
            checkpoint_parsed["text_blocks"] = [*parsed["text_blocks"], *existing_ocr_results]
        progress(52, "extracting", "正在先发布原生文本基读结果，避免OCR阻塞更新")
        checkpoint_extracted = extract_domain_candidates(checkpoint_parsed)
        checkpoint_evaluation = self.publish_extraction(
            checkpoint_parsed,
            checkpoint_tasks,
            existing_ocr_results,
            checkpoint_extracted,
            parse_mode="basic",
            activate=True,
        )
        self.publish_state(
            checkpoint_parsed,
            checkpoint_tasks,
            existing_ocr_results,
            checkpoint_extracted,
            checkpoint_evaluation,
            parse_mode="basic",
            publication_stage="native_checkpoint",
        )

        all_ocr_tasks = parsed["ocr_tasks"]
        changed_document_ids = set(parsed.get("changed_document_ids", []))
        selected_ocr_tasks = (
            [row for row in all_ocr_tasks if row.get("document_id") in changed_document_ids]
            if ocr_scope == "changed"
            else all_ocr_tasks
        )
        progress(55, "ocr", f"基读结果已更新；正在处理 {len(selected_ocr_tasks)} 个按页识别任务")
        ocr_tasks, ocr_results = self.run_ocr(
            selected_ocr_tasks,
            max_pages=ocr_pages,
            force=force_ocr,
            all_tasks=all_ocr_tasks,
            device=ocr_device,
            workers=ocr_workers,
            batch_size=ocr_batch_size,
            progress_callback=lambda current, total: progress(
                55 + round(7 * current / max(total, 1)),
                "ocr",
                f"基读结果已发布；按页识别 {current}/{total}",
            ),
        )
        parsed["ocr_results"] = ocr_results
        if ocr_results:
            parsed["text_blocks"] = [*parsed["text_blocks"], *ocr_results]
        progress(63, "extracting", "正在抽取边坡、工程属性与证据")
        same_text = ocr_results == existing_ocr_results
        extracted = checkpoint_extracted if same_text else extract_domain_candidates(parsed)
        progress(68, "extracting", "正在整理基读结果")
        if same_text and ocr_tasks == checkpoint_tasks:
            evaluation = checkpoint_evaluation
        else:
            evaluation = self.publish_extraction(
                parsed, ocr_tasks, ocr_results, extracted, parse_mode="basic", activate=True
            )
        progress(97, "writing", "正在写入提取结果、评测和接口数据")
        state = self.publish_state(
            parsed,
            ocr_tasks,
            ocr_results,
            extracted,
            evaluation,
            parse_mode=parse_mode,
            publication_stage="completed",
        )
        progress(100, "completed", "基础解析和提取已完成")
        return state

    def load_parsed_documents(self) -> dict[str, list[dict[str, Any]]]:
        names = ["documents", "pages", "text_blocks", "tables", "ocr_tasks"]
        parsed = {name: read_jsonl(self.paths.parsed_dir / f"{name}.jsonl") for name in names}
        if not parsed["documents"] or not parsed["pages"]:
            raise FileNotFoundError("Parsed sidecars are missing; run without --reuse-parsed first")
        files = {file.name: file for file in basic_files(self.paths.raw_dir)}
        records = {row.get("file_name"): row for row in parsed["documents"]}
        if set(files) != set(records) or any(
            not source_file_matches_record(file, records.get(name)) for name, file in files.items()
        ):
            raise ValueError("Parsed sidecars do not match current PDFs; run without --reuse-parsed")
        parsed["changed_document_ids"] = []
        return parsed

    def parse_documents(
        self,
        progress_callback: Callable[[int, int, str, int], None] | None = None,
    ) -> dict[str, list[dict[str, Any]]]:
        parser = PdfParser(self.paths.root)
        pdf_files = basic_files(self.paths.raw_dir)
        if not pdf_files:
            raise FileNotFoundError(f"No PDF files found in {self.paths.raw_dir}")
        sidecar_names = ["documents", "pages", "text_blocks", "tables", "ocr_tasks"]
        existing = {name: read_jsonl(self.paths.parsed_dir / f"{name}.jsonl") for name in sidecar_names}
        document_by_name = {row.get("file_name"): row for row in existing["documents"]}
        unchanged_names = {
            file.name
            for file in pdf_files
            if source_file_matches_record(file, document_by_name.get(file.name))
        }
        unchanged_ids = {
            row.get("id") for row in existing["documents"] if row.get("file_name") in unchanged_names
        }
        changed_files = [file for file in pdf_files if file.name not in unchanged_names]
        if changed_files:
            result = parser.parse_many(changed_files, text_sample_pages=None, progress_callback=progress_callback)
            fresh = {
                "documents": result.documents,
                "pages": result.pages,
                "text_blocks": result.text_blocks,
                "tables": result.tables,
                "ocr_tasks": result.ocr_tasks,
            }
        else:
            fresh = {name: [] for name in sidecar_names}
            if progress_callback:
                progress_callback(1, 1, "无新增或变更PDF", 0)
        combined = {
            "documents": [row for row in existing["documents"] if row.get("id") in unchanged_ids] + fresh["documents"],
            "pages": [row for row in existing["pages"] if row.get("document_id") in unchanged_ids] + fresh["pages"],
            "text_blocks": [row for row in existing["text_blocks"] if row.get("document_id") in unchanged_ids] + fresh["text_blocks"],
            "tables": [row for row in existing["tables"] if row.get("document_id") in unchanged_ids] + fresh["tables"],
            "ocr_tasks": [row for row in existing["ocr_tasks"] if row.get("document_id") in unchanged_ids] + fresh["ocr_tasks"],
        }
        combined["documents"].sort(key=lambda row: str(row.get("file_name", "")).lower())
        ensure_dir(self.paths.parsed_dir)
        for name in sidecar_names:
            write_jsonl(self.paths.parsed_dir / f"{name}.jsonl", combined[name])
        combined["changed_document_ids"] = [row.get("id") for row in fresh["documents"]]
        return combined

    def run_ocr(
        self,
        tasks: list[dict[str, Any]],
        max_pages: int,
        force: bool,
        all_tasks: list[dict[str, Any]] | None = None,
        device: str = "auto",
        workers: int = 4,
        batch_size: int = 0,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        all_tasks = all_tasks if all_tasks is not None else tasks
        existing_results = read_jsonl(self.paths.parsed_dir / "ocr_results.jsonl")
        current_tasks = {row.get("id"): row for row in all_tasks}
        existing_results = [row for row in existing_results if ocr_result_is_current(row, current_tasks.get(row.get("task_id")))]
        existing_results = project_ocr_boxes(existing_results, all_tasks, self.paths.root)
        prepared_tasks = tasks if force else mark_cached_ocr_tasks(tasks, existing_results)
        runner = OcrRunner(
            self.paths.root,
            self.paths.assets_dir,
            device=device,
            render_workers=workers,
            batch_size=batch_size,
        )
        tasks_by_id = {row["id"]: row for row in mark_cached_ocr_tasks(all_tasks, existing_results)}
        results_by_id = {row["id"]: row for row in existing_results}

        def on_task(current: int, total: int, updated: dict[str, Any], page_results: list[dict[str, Any]]) -> None:
            tasks_by_id[updated["id"]] = updated
            for row in page_results:
                results_by_id[row["id"]] = row
            if current % 5 == 0 or current == total:
                write_jsonl(self.paths.parsed_dir / "ocr_tasks.jsonl", tasks_by_id.values())
                write_jsonl(self.paths.parsed_dir / "ocr_results.jsonl", results_by_id.values())
            if progress_callback:
                progress_callback(current, total)

        updated_selected_tasks, new_results = runner.run(
            prepared_tasks,
            max_pages=max_pages,
            force=force,
            task_callback=on_task,
        )
        if force:
            existing_results = [row for row in existing_results if row.get("task_id") not in runner.last_selected_ids]
        for row in updated_selected_tasks:
            tasks_by_id[row["id"]] = row
        updated_tasks = list(tasks_by_id.values())
        results_by_id = {row["id"]: row for row in [*existing_results, *new_results]}
        results = with_layout_groups(list(results_by_id.values()))
        write_jsonl(self.paths.parsed_dir / "ocr_tasks.jsonl", updated_tasks)
        write_jsonl(self.paths.parsed_dir / "ocr_results.jsonl", results)
        return updated_tasks, results

    def publish_extraction(
        self,
        parsed: dict[str, list[dict[str, Any]]],
        ocr_tasks: list[dict[str, Any]],
        ocr_results: list[dict[str, Any]],
        extracted: dict[str, Any],
        parse_mode: str,
        activate: bool,
    ) -> dict[str, Any]:
        if parse_mode != "basic":
            raise ValueError("旧文字deep已移除，基读不接受模型候选")
        multimodal = build_multimodal_outputs(
            [self.paths.assets_dir, self.paths.root / "data" / "multimodal"],
            self.paths.root, self.paths.output_dir / "multimodal",
            documents=parsed["documents"],
            active_pdf_asset_hrefs={
                str(row.get("image_path"))
                for row in [*ocr_tasks, *ocr_results]
                if row.get("image_path")
            },
        )
        evaluation = evaluate_automatic_pipeline(extracted)
        evaluation["multimodal"] = multimodal["quality"]["summary"]
        write_json(self.paths.schema_json, schema_payload())
        write_json(self.paths.interfaces_json, interface_payload())
        ensure_dir(self.paths.extracted_dir)
        summary = {k:v for k,v in extracted.items() if k!='document_assertions'}
        write_json(self.paths.extracted_dir / "extraction_summary.json", summary)
        write_jsonl(self.paths.extracted_dir / "slopes.jsonl", extracted.get("slopes", []))
        write_jsonl(self.paths.extracted_dir / f"property_assertions.{parse_mode}.jsonl", extracted.get("document_assertions", []))
        write_json(self.paths.output_dir / f"evaluation.{parse_mode}.json", evaluation)
        if activate:
            write_json(self.paths.evaluation_json, evaluation)
        return evaluation


    def make_state(
        self,
        parsed: dict[str, list[dict[str, Any]]],
        ocr_tasks: list[dict[str, Any]],
        ocr_results: list[dict[str, Any]],
        extracted: dict[str, Any],
        evaluation: dict[str, Any],
        parse_mode: str,
        publication_stage: str = "completed",
    ) -> dict[str, Any]:
        ocr_status_counts: dict[str, int] = {}
        ocr_device_counts: dict[str, int] = {}
        for task in ocr_tasks:
            status = task.get("status", "unknown")
            ocr_status_counts[status] = ocr_status_counts.get(status, 0) + 1
            device = task.get("device")
            if device:
                ocr_device_counts[str(device)] = ocr_device_counts.get(str(device), 0) + 1
        return {
            "updated_at": datetime.now().isoformat(timespec="seconds"),
            "producer": runtime_identity(),
            "parse_mode": parse_mode,
            "publication_stage": publication_stage,
            "requested_parse_mode": parse_mode,
            "processing_status": "completed",
            "dependencies": dependency_report(),
            "parsed": {
                "documents": len(parsed["documents"]),
                "pages": len(parsed["pages"]),
                "text_blocks": len(parsed["text_blocks"]),
                "tables": len(parsed["tables"]),
                "ocr_tasks": len(ocr_tasks),
                "ocr_results": len(ocr_results),
                "ocr_status_counts": ocr_status_counts,
                "ocr_device_counts": ocr_device_counts,
                "ocr_geometry_issues": sum(bool(row.get("geometry_issue")) for row in ocr_results),
            },
            "extracted": extracted.get("stats", {}),
            "evaluation": evaluation,
            "outputs": {
                "parsed_dir": str(self.paths.parsed_dir.relative_to(self.paths.root)),
                "assets_dir": str(self.paths.assets_dir.relative_to(self.paths.root)),
                "schema_json": str(self.paths.schema_json.relative_to(self.paths.root)),
                "interfaces_json": str(self.paths.interfaces_json.relative_to(self.paths.root)),
                "extracted_dir": str(self.paths.extracted_dir.relative_to(self.paths.root)),
                "evaluation_json": str(self.paths.evaluation_json.relative_to(self.paths.root)),
            },
        }

    def publish_state(
        self,
        parsed: dict[str, list[dict[str, Any]]],
        ocr_tasks: list[dict[str, Any]],
        ocr_results: list[dict[str, Any]],
        extracted: dict[str, Any],
        evaluation: dict[str, Any],
        *,
        parse_mode: str,
        publication_stage: str,
    ) -> dict[str, Any]:
        state = self.make_state(
            parsed,
            ocr_tasks,
            ocr_results,
            extracted,
            evaluation,
            parse_mode,
            publication_stage,
        )
        recognition_only = getattr(self, 'recognition_only', False)
        if recognition_only:
            state['workflow'] = 'recognition_to_library'
        write_json(self.paths.state_json, state)
        write_json(self.paths.basic_state_json, state)
        return state

    def status(self) -> dict[str, Any]:
        state = read_json(self.paths.state_json, None)
        if state is None:
            state = {
                "updated_at": None,
                "dependencies": dependency_report(),
                "parsed": {
                    "documents": len(read_jsonl(self.paths.parsed_dir / "documents.jsonl")),
                    "pages": len(read_jsonl(self.paths.parsed_dir / "pages.jsonl")),
                    "text_blocks": len(read_jsonl(self.paths.parsed_dir / "text_blocks.jsonl")),
                    "tables": len(read_jsonl(self.paths.parsed_dir / "tables.jsonl")),
                    "ocr_tasks": len(read_jsonl(self.paths.parsed_dir / "ocr_tasks.jsonl")),
                    "ocr_results": len(read_jsonl(self.paths.parsed_dir / "ocr_results.jsonl")),
                    "ocr_status_counts": {},
                },
            }
        state["runtime"] = runtime_identity()
        state["version_status"] = version_status(state.get("producer"))
        return state

    def parsed_table(self, name: str) -> list[dict[str, Any]]:
        allowed = {
            "documents": "documents.jsonl",
            "pages": "pages.jsonl",
            "text_blocks": "text_blocks.jsonl",
            "tables": "tables.jsonl",
            "ocr_tasks": "ocr_tasks.jsonl",
            "ocr_results": "ocr_results.jsonl",
        }
        if name not in allowed:
            raise KeyError(name)
        return read_jsonl(self.paths.parsed_dir / allowed[name])

    def parsed_extracted_table(self, name: str) -> list[dict[str, Any]]:
        allowed = {
            "slopes": "slopes.jsonl",
            "property_assertions": "property_assertions.basic.jsonl",
        }
        if name not in allowed:
            raise KeyError(name)
        return read_jsonl(self.paths.extracted_dir / allowed[name])


def ocr_result_is_current(result: dict[str, Any], task: dict[str, Any] | None) -> bool:
    if task is None:
        return False
    task_hash = task.get("source_sha256")
    return not task_hash or result.get("source_sha256") == task_hash


def mark_cached_ocr_tasks(tasks: list[dict[str, Any]], results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    done_ids = {row.get("task_id") for row in results}
    rows = []
    for task in tasks:
        if task.get("id") in done_ids:
            rows.append({**task, "status": "done"})
        elif task.get("status") == "done" and task.get("items") != 0:
            rows.append({**task, "status": "pending"})
        else:
            rows.append(task)
    return rows


def source_file_matches_record(file: Path, record: dict[str, Any] | None) -> bool:
    if not record or record.get('geometry_version') != GEOMETRY_VERSION:
        return False
    stat = file.stat()
    if record.get("source_size_bytes") != stat.st_size or record.get("source_mtime_ns") != stat.st_mtime_ns:
        return False
    expected_hash = record.get("source_sha256")
    return not expected_hash or file_sha256(file) == expected_hash
