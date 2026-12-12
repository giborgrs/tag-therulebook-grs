"""Run a split with the section holdout and save per-case rows plus the features item confidence
can be computed from (kept-tag confidences, group terms, neighbours), for calibration fits.

    cd app/agent && uv run --no-sync python ../../scripts/capture_conf.py tune /tmp/calib/tune-1.json
    (split may also be "train:<customs>:<ip>" for a train-part sample)
"""

import asyncio
import json
import sys

import evalkit
import examples
import postprocess

FEATURES: dict[str, dict] = {}
_orig_build = postprocess.build_response


def _recording_build(request, selection, pack, group_terms=None):
    response = _orig_build(request, selection, pack, group_terms)
    neighbors = examples.similar(request)
    example_terms = {t for ex in neighbors for t in ex["gold"]}
    best = postprocess._confidences(selection.tags, pack)
    item = response["items"][0]
    FEATURES[request.unit_id] = {
        "confidence": item.get("confidence", 0.0),
        "picks": [(p.term_id, p.confidence) for p in selection.tags],
        "kept": {t: max(best.get(t, 0.0), (group_terms or {}).get(t, 0.0)) for t in item.get("tags", [])},
        "group_terms": group_terms or {},
        "n_neighbors": len(neighbors),
        "kept_in_examples": sum(t in example_terms for t in item.get("tags", [])),
    }
    return response


postprocess.build_response = _recording_build


async def run() -> None:
    split, out = sys.argv[1], sys.argv[2]
    if split.startswith("train:"):
        _, customs, ip = split.split(":")
        cases = evalkit.train_cases(int(customs), int(ip))
    else:
        cases = evalkit.split_cases(split)
    rows = await evalkit.evaluate(cases, 8, "sections")
    for r in rows:
        r.update(FEATURES.get(r["unit"], {}))
    with open(out, "w") as f:
        json.dump(rows, f)
    s = evalkit.summarize(rows, evalkit.model_id())
    print("SUMMARY", split, json.dumps({k: s[k] for k in ("cases", "passes", "mean_f1", "mean_soft", "usd_per_case", "latency_p50")}))


if __name__ == "__main__":
    asyncio.run(run())
