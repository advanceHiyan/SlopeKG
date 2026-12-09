"""将已保存图谱导出为单个离线 HTML，供脱离 web/ 服务查看与交付。

模板和打包逻辑在 slopekg.graph.exporter；默认输出位置由该模块定义，可用 --output
指定。导出文件是可分享成果，不能仅因位于 output/ 就当缓存清理。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from slopekg.graph.exporter import DEFAULT_OUTPUT, export_standalone_html  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Export SlopeKG as one self-contained offline HTML file")
    parser.add_argument("--mode", choices=["basic", "active"], default="active")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    result = export_standalone_html(args.output.resolve(), graph_mode=args.mode)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
