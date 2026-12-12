"""End-to-end eval printing the full summary (incl. usd_per_case and breakdown) as one JSON line.

    cd app/agent && uv run --no-sync python ../../scripts/eval_json.py --split tune
"""

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import evalkit  # noqa: E402


async def run() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", choices=["tune", "validation", "test", "examlike"], default="tune")
    parser.add_argument("--concurrency", type=int, default=8)
    parser.add_argument("--holdout", choices=["parts", "sections"], default="parts")
    parser.add_argument("--rows", help="also write the per-case rows to this JSON file")
    parser.add_argument("--set", nargs="*", default=[], help="override module constants, e.g. main.CANDIDATE_LIMIT=80")
    args = parser.parse_args()
    for assignment in args.set:
        name, value = assignment.split("=")
        module, attr = name.split(".")
        setattr(sys.modules[module], attr, type(getattr(sys.modules[module], attr))(value))
    rows = await evalkit.evaluate(evalkit.split_cases(args.split), args.concurrency, args.holdout)
    if args.rows:
        Path(args.rows).write_text(json.dumps(rows))
    print("SUMMARY " + json.dumps(evalkit.summarize(rows, evalkit.model_id())))


if __name__ == "__main__":
    asyncio.run(run())
