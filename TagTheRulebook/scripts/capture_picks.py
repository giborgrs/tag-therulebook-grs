"""Run a split end to end and save, per case, the raw model picks and what the post-model rules see.

    cd app/agent && uv run --no-sync python ../../scripts/capture_picks.py --split tune --holdout sections --out /tmp/x.json

Each row is evalkit's row plus `model_calls`: one entry per model call (the retry is the second) with the
picks (term, confidence), the shortlisted candidates (term, retrieval score; 0 = heading / example
term), the example terms marked *, plus the group-heading terms and the owners of every pick, so
tag-selection rules (postprocess.select_tags) can be replayed offline without model calls.
"""

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import evalkit  # noqa: E402
import examples  # noqa: E402
import main  # noqa: E402

CAPTURE: dict[str, dict] = {}
_orig_classify = main._classify


async def _recording_classify(request, pack, model, limit):
    selection, candidates = await _orig_classify(request, pack, model, limit)
    neighbors = examples.similar(request)
    marked = list(dict.fromkeys(t for ex in neighbors for t in ex["gold"] if t in pack.terms_by_id))
    owners = examples.owners() if examples.ENABLED else {}
    entry = CAPTURE.setdefault(request.unit_id, {"model_calls": [], "group_terms": examples.group_terms(request)})
    entry["model_calls"].append({
        "limit": limit,
        "picks": [(p.term_id, p.confidence) for p in selection.tags],
        "candidates": [(t.term_id, round(s, 4)) for t, s in candidates],
        "marked": marked,
    })
    entry["owners"] = {t: sorted(owners.get(t, ())) for c in entry["model_calls"] for t, _ in c["picks"]}
    return selection, candidates


main._classify = _recording_classify


async def run() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", default="tune", help="tune, validation, examlike, or train:<customs>:<ip>")
    parser.add_argument("--holdout", choices=["parts", "sections"], default="sections")
    parser.add_argument("--concurrency", type=int, default=8)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    if args.split.startswith("train:"):
        _, customs, ip = args.split.split(":")
        cases = evalkit.train_cases(int(customs), int(ip))
    else:
        cases = evalkit.split_cases(args.split)
    rows = await evalkit.evaluate(cases, args.concurrency, args.holdout)
    docs = {r["unit_id"]: r["doc_id"] for r, _ in cases}
    for row in rows:
        row.update(CAPTURE.get(row["unit"], {}))
        row["doc_id"] = docs[row["unit"]]
    Path(args.out).write_text(json.dumps(rows))
    print("SUMMARY " + json.dumps(evalkit.summarize(rows, evalkit.model_id())))


if __name__ == "__main__":
    asyncio.run(run())
