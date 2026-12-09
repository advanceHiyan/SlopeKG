"""Preview/apply one reviewed update package to one explicitly named workspace."""
from dataclasses import replace
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from slopekg.config import PATHS
from slopekg.assessment.assessment_rule_updates import apply_update, preview_update


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="One workspace output directory, never a search root")
    parser.add_argument("--apply", action="store_true", help="Without this flag, preview only")
    parser.add_argument("--package", type=Path, help="Explicit rule update JSON; otherwise use the 20261127 package")
    parser.add_argument("--actor", default="Codex")
    args = parser.parse_args()
    root, output = args.root.resolve(), args.output.resolve()
    if not root.is_dir() or not (root / "data/standards/assessment_rules.review.json").is_file():
        parser.error("root must contain the existing rule seed")
    if not output.is_relative_to(root) or output == root:
        parser.error("output must be a specific workspace inside root")
    if any(part.lower() in {"sealed_holdout", "evaluation"} for part in output.relative_to(root).parts):
        parser.error("evaluation workspaces are excluded")
    paths = replace(PATHS, root=root, raw_dir=root / "data/rawPDF", output_dir=output)
    package = json.loads(args.package.read_text(encoding="utf-8")) if args.package else None
    result = apply_update(paths, package, actor=args.actor) if args.apply else preview_update(paths, package)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 2 if result["counts"].get("blocked") or result["counts"].get("conflict") else 0


if __name__ == "__main__":
    raise SystemExit(main())
