"""One iteration of the improvement loop: evaluate, compare with the baseline, gate, record.

    cd app/agent
    uv run python ../../scripts/loop.py                      # validation split vs baseline
    uv run python ../../scripts/loop.py --split tune         # iterate on the tuning split
    uv run python ../../scripts/loop.py --gate               # exit 1 on regression / cost / latency breach
    uv run python ../../scripts/loop.py --accept --note "…"  # validation + frozen test; update baseline if it wins

Gate, against the baseline for the same split (same cases, so differences are paired):
  F1 drop > 0.02 -> REGRESSED; F1 gain >= 0.02 -> IMPROVED; else NEUTRAL (within run-to-run noise);
  cost per case > +10% or p50 latency > +0.5s -> fails the gate regardless of F1.
Every run appends to evals/history.jsonl; per-case rows go to evals/runs/ (gitignored).
"""

import argparse
import asyncio
import datetime
import json
import subprocess
import sys
from pathlib import Path

import evalkit

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "evals" / "baseline.json"
HISTORY = ROOT / "evals" / "history.jsonl"
RUNS = ROOT / "evals" / "runs"

F1_NOISE = 0.02
MAX_COST_RATIO = 1.10
MAX_P50_INCREASE_S = 0.5


def _commit() -> str:
    sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    dirty = subprocess.run(["git", "status", "--porcelain", "app/agent"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    return sha + ("+dirty" if dirty else "")


async def _measure(split: str) -> tuple[dict, list[dict]]:
    rows = await evalkit.evaluate(evalkit.split_cases(split))
    return evalkit.summarize(rows, evalkit.model_id()), rows


def _judge(current: dict, base: dict | None) -> tuple[str, list[str]]:
    if base is None:
        return "NO_BASELINE", []
    failures = []
    if current["usd_per_case"] > base["usd_per_case"] * MAX_COST_RATIO:
        failures.append(f"cost/case {current['usd_per_case']:.5f} > {MAX_COST_RATIO:.0%} of baseline {base['usd_per_case']:.5f}")
    if current["latency_p50"] > base["latency_p50"] + MAX_P50_INCREASE_S:
        failures.append(f"p50 {current['latency_p50']}s > baseline {base['latency_p50']}s + {MAX_P50_INCREASE_S}s")
    delta = current["mean_f1"] - base["mean_f1"]
    verdict = "REGRESSED" if delta < -F1_NOISE else "IMPROVED" if delta >= F1_NOISE else "NEUTRAL"
    return verdict, failures


def _report(split: str, s: dict, base: dict | None, verdict: str, failures: list[str]) -> None:
    def delta(key, fmt):
        return f" ({s[key] - base[key]:+{fmt}})" if base else ""

    b = s["breakdown"]
    print(f"\n[{split}] {s['cases']} cases  verdict={verdict}")
    print(f"  F1 {s['mean_f1']:.3f}{delta('mean_f1', '.3f')}  soft {s['mean_soft']:.3f}{delta('mean_soft', '.3f')}  "
          f"passes {s['passes']}/{s['cases']}{delta('passes', 'd')}  abstains {s['abstains']}")
    print(f"  cost ${s['usd_per_case']:.5f}/case{delta('usd_per_case', '.5f')}  tokens in/out {s['avg_in_tokens']}/{s['avg_out_tokens']} (cached {s.get('cached_input_share', 0):.0%})  "
          f"calls {s['model_calls']} (escalated {s.get('escalated', 0)})  p50 {s['latency_p50']}s{delta('latency_p50', '.2f')}  max {s['latency_max']}s")
    print(f"  errors: {b['gold_terms']} gold terms -> {b['not_shortlisted']} never shortlisted, {b['shown_missed']} shown but missed; "
          f"{b['predicted']} predicted -> {b['extra_related']} parent/child of gold, {b['extra_unrelated']} unrelated")
    for f in failures:
        print(f"  GATE FAIL: {f}")


def _record(split: str, s: dict, rows: list[dict], verdict: str, failures: list[str], note: str) -> None:
    ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    RUNS.mkdir(exist_ok=True)
    (RUNS / f"{ts}-{split}.json").write_text(json.dumps(rows, indent=1))
    entry = {"ts": ts, "commit": _commit(), "model": evalkit.model_id(), "split": split,
             "verdict": verdict, "gate_failures": failures, "note": note, **s}
    with HISTORY.open("a") as f:
        f.write(json.dumps(entry) + "\n")


async def run() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", choices=["tune", "validation", "test"], default="validation")
    parser.add_argument("--gate", action="store_true", help="exit 1 if the run regresses or breaches cost/latency")
    parser.add_argument("--accept", action="store_true", help="run validation and test; update the baseline if it wins")
    parser.add_argument("--set-baseline", action="store_true", help="record the current code as the baseline (validation + test)")
    parser.add_argument("--note", default="", help="what changed, for the history log")
    args = parser.parse_args()

    baseline = json.loads(BASELINE.read_text()) if BASELINE.exists() else {}
    splits = ["validation", "test"] if (args.accept or args.set_baseline) else [args.split]
    results, ok = {}, True
    for split in splits:
        s, rows = await _measure(split)
        base = None if args.set_baseline else baseline.get(split)
        verdict, failures = _judge(s, base)
        _report(split, s, base, verdict, failures)
        _record(split, s, rows, verdict, failures, args.note)
        results[split] = s
        ok = ok and not failures and verdict != "REGRESSED"
        if args.accept and split == "validation" and verdict != "IMPROVED":
            print("  not accepted: validation did not improve beyond noise; test split left untouched")
            ok = False
            break

    if args.set_baseline or (args.accept and ok):
        BASELINE.write_text(json.dumps({**results, "commit": _commit(), "model": evalkit.model_id()}, indent=1) + "\n")
        print(f"\nbaseline updated -> {BASELINE.relative_to(ROOT)}")
    elif args.accept:
        print("\nbaseline unchanged")
    return 0 if (ok or not args.gate) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(run()))
