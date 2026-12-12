"""Shared eval machinery: practice sampling, scoring, token metering and error breakdown.

Import from app/agent as the working directory (the code under test is imported from cwd).

`soft` approximates the brief's tag score: exact gold term = 1, a parent or child
of an otherwise-unmatched gold term = 0.5, scored as F1. The brief's exact
formula is not published, so treat it as a relative signal, not the leaderboard.
"""

import asyncio
import contextvars
import json
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))

import examples  # noqa: E402
import main  # noqa: E402
import taxonomy  # noqa: E402
from strands import Agent  # noqa: E402

DEV = Path.home() / "environment" / "practice" / "tag-the-rulebook" / "dev"
PASS_BAR = 0.8
# First-party list prices per 1M tokens (input, output); Bedrock bills separately, use for ratios.
PRICES = {
    "global.anthropic.claude-sonnet-5-5": (2.0, 10.0),
    "global.anthropic.claude-opus-5-5": (4.0, 20.0),
    "global.anthropic.claude-haiku-4-5-20251001-v1:0": (1.0, 5.0),
}

_usage: dict[str, list[int]] = {}
_current_unit: contextvars.ContextVar[str] = contextvars.ContextVar("unit", default="?")
_orig_invoke_async = Agent.invoke_async


async def _metered_invoke_async(self, *args, **kwargs):
    result = await _orig_invoke_async(self, *args, **kwargs)
    usage = result.metrics.accumulated_usage
    bucket = _usage.setdefault(_current_unit.get(), [0, 0, 0, 0, 0, 0.0])
    bucket[0] += usage.get("inputTokens", 0)
    bucket[1] += usage.get("outputTokens", 0)
    bucket[2] += 1
    bucket[3] += usage.get("cacheReadInputTokens", 0)
    bucket[4] += usage.get("cacheWriteInputTokens", 0)
    bucket[5] += _call_cost(usage, self.model.config["model_id"])
    return result


Agent.invoke_async = _metered_invoke_async


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


SPLITS = json.loads((Path(__file__).resolve().parents[1] / "evals" / "splits.json").read_text())
SUBDIRS = {"customs": "", "ip": "us-37cfr-ip"}


def indexed_sections(sub: str) -> list[tuple[dict, list[str]]]:
    gold = {g["unit_id"]: g for g in read_jsonl(DEV / sub / "gold_dev.jsonl")}
    return [(u, gold[u["unit_id"]]["gold"]) for u in read_jsonl(DEV / sub / "units.jsonl")
            if gold.get(u["unit_id"], {}).get("indexed")]


def held_out_parts() -> set[str]:
    return {d for split in SPLITS["parts"].values() for parts in split.values() for d in parts}


def spread(cases: list, n: int) -> list:
    """n cases evenly spaced through `cases` (all of them when there are fewer)."""
    if n >= len(cases):
        return cases
    return [cases[i * len(cases) // n] for i in range(n)]


EXAMLIKE = json.loads((Path(__file__).resolve().parents[1] / "evals" / "examlike.json").read_text())["units"]


def split_cases(split: str) -> list[tuple[dict, list[str]]]:
    """The split's sections: every indexed section of its held-out parts, evenly sampled to the split's size.

    "examlike" is instead the practice sections nearest the exam's own (evals/examlike.json); use it
    with the "sections" holdout.
    """
    if split == "examlike":
        wanted = set(EXAMLIKE)
        return [c for sub in SUBDIRS.values() for c in indexed_sections(sub) if c[0]["unit_id"] in wanted]
    out = []
    for key, sub in SUBDIRS.items():
        parts = set(SPLITS["parts"][split][key])
        out += spread([c for c in indexed_sections(sub) if c[0]["doc_id"] in parts], SPLITS["cases"][split][key])
    return out


def train_cases(customs: int, ip: int) -> list[tuple[dict, list[str]]]:
    """Sections of the parts no split holds out (the reranker's training data)."""
    held = held_out_parts()
    return [c for key, sub, n in (("customs", "", customs), ("ip", "us-37cfr-ip", ip))
            for c in spread([c for c in indexed_sections(sub) if c[0]["doc_id"] not in held], n)]


def related(a: str, b: str, pack) -> bool:
    ta, tb = pack.terms_by_id.get(a), pack.terms_by_id.get(b)
    return bool(ta and tb and (ta.parent == b or tb.parent == a))


def scores(pred: list[str], gold: list[str], pack) -> tuple[float, float]:
    p, g = set(pred), set(gold)
    exact = p & g
    f1 = 2 * len(exact) / (len(p) + len(g)) if p or g else 1.0
    credit = float(len(exact))
    open_gold = g - exact
    for tag in p - exact:
        match = next((x for x in open_gold if related(tag, x, pack)), None)
        if match:
            credit += 0.5
            open_gold.discard(match)
    soft = 2 * credit / (len(p) + len(g)) if p or g else 1.0
    return f1, soft


async def _run_case(request: dict, gold: list[str], sem: asyncio.Semaphore) -> dict:
    async with sem:
        _current_unit.set(request["unit_id"])
        start = time.perf_counter()
        response = await main.app.handlers["main"](request, None)
        latency = time.perf_counter() - start
    pack = await taxonomy.get_pack(request["pack_id"])
    pred = response["items"][0]["tags"] if response.get("items") else []
    if pred:
        f1, soft = scores(pred, gold, pack)
    else:
        f1, soft = 0.0, 0.3 if response.get("abstain") else 0.0

    shown = {t.term_id for t, _ in main.shortlist(main.parse_payload(request), pack, main.CANDIDATE_LIMIT)}
    g, p = set(gold), set(pred)
    extra = p - g
    in_tok, out_tok, calls, cache_read, cache_write, usd = _usage.get(request["unit_id"], [0, 0, 0, 0, 0, 0.0])
    return {
        "unit": request["unit_id"], "pack": request["pack_id"], "f1": f1, "soft": soft, "latency": latency,
        "pred": sorted(p), "gold": sorted(g), "in_tokens": in_tok + cache_read + cache_write, "uncached_in": in_tok, "cache_read": cache_read,
        "cache_write": cache_write, "out_tokens": out_tok, "calls": calls, "usd": usd,
        "abstain": bool(response.get("abstain")),
        "not_shortlisted": sorted(g - shown),
        "shown_missed": sorted((g & shown) - p),
        "extra_related": sorted(t for t in extra if any(related(t, x, pack) for x in g)),
        "extra_unrelated": sorted(t for t in extra if not any(related(t, x, pack) for x in g)),
    }


def _call_cost(usage: dict, model: str) -> float:
    # 5-minute cache writes bill at 1.25x input; reads at 0.1x (0.05x on Opus 5.5).
    price_in, price_out = PRICES.get(model, (float("nan"), float("nan")))
    read_mult = 0.05 if "opus-5-5" in model else 0.1
    return ((usage.get("inputTokens", 0) + 1.25 * usage.get("cacheWriteInputTokens", 0)
             + read_mult * usage.get("cacheReadInputTokens", 0)) * price_in + usage.get("outputTokens", 0) * price_out) / 1e6


def summarize(rows: list[dict], model_id: str) -> dict:
    n_gold = sum(len(r["gold"]) for r in rows)
    n_pred = sum(len(r["pred"]) for r in rows)
    lat = [r["latency"] for r in rows]
    return {
        "cases": len(rows),
        "mean_f1": round(statistics.mean(r["f1"] for r in rows), 4),
        "mean_soft": round(statistics.mean(r["soft"] for r in rows), 4),
        "passes": sum(r["soft"] >= PASS_BAR for r in rows),
        "abstains": sum(r["abstain"] for r in rows),
        "model_calls": sum(r["calls"] for r in rows),
        "avg_in_tokens": round(statistics.mean(r["in_tokens"] for r in rows)),
        "avg_out_tokens": round(statistics.mean(r["out_tokens"] for r in rows)),
        "cached_input_share": round(sum(r["cache_read"] for r in rows) / max(1, sum(r["in_tokens"] for r in rows)), 3),
        "usd_per_case": round(statistics.mean(r["usd"] for r in rows), 5),
        "escalated": sum(r["calls"] > 1 for r in rows),
        "latency_p50": round(statistics.median(lat), 2),
        "latency_max": round(max(lat), 2),
        "breakdown": {
            "gold_terms": n_gold,
            "not_shortlisted": sum(len(r["not_shortlisted"]) for r in rows),
            "shown_missed": sum(len(r["shown_missed"]) for r in rows),
            "predicted": n_pred,
            "extra_related": sum(len(r["extra_related"]) for r in rows),
            "extra_unrelated": sum(len(r["extra_unrelated"]) for r in rows),
        },
    }


def model_id() -> str:
    model = main._model or main.load_model()
    return model.config["model_id"]


def set_holdout(cases: list, holdout: str = "parts") -> None:
    """What the eval hides from the example pool and term profiles.

    "parts": every section of the held-out parts (unseen parts). "sections": only the eval's own
    sections, other sections of their parts stay visible. The exam is the second kind: 31 of the
    32 sections of the deployed runs (CloudWatch, Dec 2026) are new sections of practice parts.
    """
    examples.EXCLUDE_DOCS = held_out_parts() if holdout == "parts" else set()
    examples.EXCLUDE_UNITS = set() if holdout == "parts" else {r["unit_id"] for r, _ in cases}


async def evaluate(cases: list[tuple[dict, list[str]]], concurrency: int = 4, holdout: str = "parts") -> list[dict]:
    set_holdout(cases, holdout)
    _usage.clear()
    sem = asyncio.Semaphore(concurrency)
    return await asyncio.gather(*[_run_case(r, g, sem) for r, g in cases])
