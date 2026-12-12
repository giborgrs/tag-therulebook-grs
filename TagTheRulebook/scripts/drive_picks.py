"""Run a split, save per-case rows plus the raw model picks (for threshold sweeps), print a summary.

    cd app/agent && uv run python ../../scripts/drive_picks.py tune label
"""

import asyncio
import json
import sys

import evalkit
import postprocess

PICKS: dict[str, list] = {}
_orig_build = postprocess.build_response


def _recording_build(request, selection, pack):
    PICKS[request.unit_id] = [(p.term_id, p.confidence) for p in selection.tags]
    return _orig_build(request, selection, pack)


postprocess.build_response = _recording_build


async def run() -> None:
    split, label = sys.argv[1], sys.argv[2]
    rows = await evalkit.evaluate(evalkit.split_cases(split), 8)
    for r in rows:
        r["picks"] = PICKS.get(r["unit"], [])
    s = evalkit.summarize(rows, evalkit.model_id())
    with open(f"/tmp/drive_picks-{split}-{label}.json", "w") as f:
        json.dump({"summary": s, "rows": rows}, f)
    keys = ("passes", "mean_f1", "mean_soft", "usd_per_case", "latency_p50", "avg_out_tokens")
    print(label, split, {k: s[k] for k in keys}, s["breakdown"])


if __name__ == "__main__":
    asyncio.run(run())
