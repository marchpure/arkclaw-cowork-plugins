from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from intent.eval_runner import (  # noqa: E402
    format_eval_summary,
    load_eval_cases,
    run_eval_cases,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run tenant intent routing evals.")
    parser.add_argument(
        "--eval-file",
        default=str(ROOT / "intent" / "evals" / "tenant_intent_eval.jsonl"),
        help="Path to jsonl eval cases.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print machine-readable JSON instead of text summary.",
    )
    args = parser.parse_args()

    cases = load_eval_cases(args.eval_file)
    summary = run_eval_cases(cases)
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(format_eval_summary(summary))
    return 0 if summary["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
