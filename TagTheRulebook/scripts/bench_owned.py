"""Offline shortlist recall vs main.OWNED_ELSEWHERE_FACTOR and candidate limit (no model calls).

    cd app/agent && uv run --no-sync python ../../scripts/bench_owned.py --holdout sections [--splits tune validation]

Recall counts gold terms among the candidates the model would see (retrieved, example terms, headings).
"""

import argparse
import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import evalkit  # noqa: E402
import examples  # noqa: E402
import main  # noqa: E402
import taxonomy  # noqa: E402


async def run() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--splits", nargs="+", default=["tune", "validation"])
    parser.add_argument("--holdout", choices=["parts", "sections"], default="sections")
    parser.add_argument("--limits", nargs="+", type=int, default=[60, 90, 120])
    parser.add_argument("--factors", nargs="+", type=float, default=[1.0, 0.8, 0.7, 0.6])
    args = parser.parse_args()
    taxonomy.LOCAL_FALLBACK_DIR = os.environ.get("TAG_THE_RULEBOOK_LOCAL_PACKS", str(evalkit.DEV.parent))
    cases = [c for s in args.splits for c in evalkit.split_cases(s)]
    evalkit.set_holdout(cases, args.holdout)
    prepared = []
    for request, gold in cases:
        req = main.parse_payload(request)
        pack = await taxonomy.get_pack(req.pack_id)
        ids = dict.fromkeys(t for ex in examples.similar(req) for t in ex["gold"] if t in pack.terms_by_id)
        prepared.append((req, set(gold), pack, [pack.terms_by_id[t] for t in ids][: examples.MAX_ADDED_CANDIDATES]))
    n_gold = sum(len(g) for _, g, _, _ in prepared)
    for factor in args.factors:
        main.OWNED_ELSEWHERE_FACTOR = factor
        line = []
        for limit in args.limits:
            hits = shown = 0
            for req, gold, pack, extra in prepared:
                ids = {t.term_id for t, _ in main.shortlist(req, pack, limit, extra)}
                hits += len(gold & ids)
                shown += len(ids)
            line.append(f"@{limit}={100 * hits / n_gold:.1f}%/{shown / len(prepared):.0f}")
        print(f"{args.holdout} owned-elsewhere x{factor:<4g} " + "  ".join(line))


if __name__ == "__main__":
    asyncio.run(run())
