from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from slopekg.assessment.rule_extraction import RuleExtractionPipeline  # noqa: E402
from slopekg.models.llm import DEFAULT_DEEPSEEK_MODEL  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Extract a candidate rule and formula library from standards and project PDFs")
    parser.add_argument("--list", action="store_true", help="列出可选文档编号、页数及路径，不读取候选内容或调用模型")
    parser.add_argument("--pages", action="append", default=[], metavar="ID=PAGES",
                        help="指定文档和物理页，例如 rule_doc_123456789abc=1-3,5 或 ID=all，可重复指定不同文档")
    parser.add_argument("--no-llm", action="store_true", help="Skip DeepSeek semantic structuring")
    parser.add_argument("--force-ocr", action="store_true", help="Ignore cached rule-page OCR")
    parser.add_argument("--llm-model", default=DEFAULT_DEEPSEEK_MODEL)
    args = parser.parse_args()
    pipeline = RuleExtractionPipeline()
    if args.list:
        for doc in pipeline.catalog_documents():
            print(f"{doc['id']}\t{doc['pages']}\t{doc['path']}")
        return
    if not args.pages:
        parser.error("请先用 --list 查看文档，再用 --pages ID=PAGES 选择资料和页码。")
    selections = {}
    for option in args.pages:
        key, sep, pages = option.partition("=")
        if not key or not sep or not pages or key in selections:
            parser.error("每份资料请只指定一次 --pages ID=PAGES。")
        selections[key] = pages
    state = pipeline.run(
        page_selection=selections,
        use_llm=not args.no_llm,
        llm_model=args.llm_model,
        force_ocr=args.force_ocr,
        progress_callback=lambda percent, stage, message: print(f"[{percent:3d}%] {stage}: {message}", flush=True),
    )
    print(json.dumps(state, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
