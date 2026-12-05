"""CLI for AST Three-Way Merge Resolver."""
import argparse
import json
from typing import List, Optional
from .core import AstThreeWayMerger


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="AST-aware three-way Python source merge resolver")
    parser.add_argument("--base", help="Path to common base Python file")
    parser.add_argument("--ours", help="Path to ours Python file")
    parser.add_argument("--theirs", help="Path to theirs Python file")
    parser.add_argument("--output", help="Optional path to write merged source")
    args = parser.parse_args(argv)

    if args.base and args.ours and args.theirs:
        with open(args.base, "r", encoding="utf-8") as fb:
            base = fb.read()
        with open(args.ours, "r", encoding="utf-8") as fo:
            ours = fo.read()
        with open(args.theirs, "r", encoding="utf-8") as ft:
            theirs = ft.read()
    else:
        base = "import os\n\nclass Service:\n    def ping(self):\n        return 'ok'\n"
        ours = "import os\nimport json\n\nclass Service:\n    def ping(self):\n        return 'ok'\n\n    def status(self):\n        return json.dumps({'up': True})\n"
        theirs = "import os\nimport sys\n\nclass Service:\n    def ping(self):\n        return 'ok'\n\n    def version(self):\n        return sys.version_info[0]\n"

    result = AstThreeWayMerger().merge(base, ours, theirs)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as fh:
            fh.write(result.merged_code)

    print(json.dumps({
        "clean": result.clean,
        "conflict_count": len(result.conflicts),
        "auto_resolved_symbols": result.auto_resolved_symbols,
        "import_summary": result.import_summary,
        "merged_code": result.merged_code,
    }, indent=2))
    return 0 if result.clean else 1


if __name__ == "__main__":
    raise SystemExit(main())
