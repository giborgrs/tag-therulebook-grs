"""Offline shortlist-recall benchmark (no model calls).

Measures what fraction of gold terms make it into the candidate shortlist the
LLM sees; a gold term outside the shortlist can never be tagged.

    cd app/agent && uv run python ../../scripts/bench_retrieval.py [--n 300] [--limit 60]
"""

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "agent"))

import main  # noqa: E402
import taxonomy  # noqa: E402

PRACTICE_DIR = Path.home() / "environment" / "practice" / "tag-the-rulebook" / "dev"
LOCAL_PACKS = Path.home() / "environment" / "practice" / "tag-the-rulebook"


def _read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _sample(units_path: Path, gold_path: Path, n: int) -> list[tuple[dict, list[str]]]:
    gold = {g["unit_id"]: g for g in _read_jsonl(gold_path)}
    scored = [(u, gold[u["unit_id"]]["gold"]) for u in _read_jsonl(units_path)
              if gold.get(u["unit_id"], {}).get("indexed")]
    step = max(1, len(scored) // n)
    return scored[::step][:n]


async def bench(pack_id: str, cases, limit: int) -> None:
    pack = await taxonomy.get_pack(pack_id)
    hits = total = full_cover = 0
    for request, gold_ids in cases:
        req = main.parse_payload(request)
        candidate_ids = {t.term_id for t, _ in main.shortlist(req, pack, limit)}
        found = sum(1 for g in gold_ids if g in candidate_ids)
        hits += found
        total += len(gold_ids)
        full_cover += found == len(gold_ids)
    print(f"{pack_id}: cases={len(cases)} limit={limit} "
          f"recall={hits}/{total} ({100 * hits / total:.1f}%) "
          f"all-gold-in-shortlist={full_cover}/{len(cases)}")


async def run() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--n", type=int, default=300)
    parser.add_argument("--limit", type=int, default=60)
    args = parser.parse_args()

    os.environ.setdefault("TAG_THE_RULEBOOK_LOCAL_PACKS", str(LOCAL_PACKS))
    taxonomy.LOCAL_FALLBACK_DIR = os.environ["TAG_THE_RULEBOOK_LOCAL_PACKS"]

    await bench("us-19cfr-customs", _sample(PRACTICE_DIR / "units.jsonl", PRACTICE_DIR / "gold_dev.jsonl", args.n), args.limit)
    ip_dir = PRACTICE_DIR / "us-37cfr-ip"
    await bench("us-37cfr-ip", _sample(ip_dir / "units.jsonl", ip_dir / "gold_dev.jsonl", args.n), args.limit)


if __name__ == "__main__":
    asyncio.run(run())
