"""Local smoke test: invoke the entrypoint directly (no AgentCore Runtime) against
real practice data, and confirm the taxonomy pack cache fetches each pack once.

Run with:
    cd app/agent && DASHBOARD_URL=<LeaderboardUrl> uv run python ../../scripts/test_local.py
"""

import asyncio
import json
import logging
import sys
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parents[1] / "app" / "agent"
sys.path.insert(0, str(AGENT_DIR))

import main  # noqa: E402

PRACTICE_DIR = Path.home() / "environment" / "practice" / "tag-the-rulebook" / "dev"
UNITS_PATH = PRACTICE_DIR / "units.jsonl"
GOLD_PATH = PRACTICE_DIR / "gold_dev.jsonl"
IP_UNITS_PATH = PRACTICE_DIR / "us-37cfr-ip" / "units.jsonl"

NUM_CUSTOMS_CASES = 3


def _read_jsonl(path: Path) -> list[dict]:
    with path.open() as f:
        return [json.loads(line) for line in f if line.strip()]


async def _invoke(payload: dict) -> dict:
    handler = main.app.handlers["main"]
    return await handler(payload, None)


def _well_formed(request: dict, response: dict) -> tuple[bool, str]:
    items = response.get("items")
    if not isinstance(items, list) or len(items) != 1:
        return False, "items is not a list of exactly one item"
    item = items[0]
    if set(item.keys()) - {"key", "tags", "evidence", "confidence", "new_term_proposals"}:
        return False, f"extra fields on item: {item.keys()}"
    if item.get("key") != request["unit_id"]:
        return False, f"key {item.get('key')!r} != unit_id {request['unit_id']!r}"
    tags = item.get("tags", [])
    evidence = item.get("evidence", "")
    if tags and (len(evidence) < 12 or evidence not in request["text"]):
        return False, f"evidence not a verbatim >=12 char quote from text: {evidence!r}"
    return True, "ok"


async def run_customs_cases() -> bool:
    units = _read_jsonl(UNITS_PATH)
    gold_by_unit = {row["unit_id"]: row for row in _read_jsonl(GOLD_PATH)}
    indexed_units = [u for u in units if gold_by_unit.get(u["unit_id"], {}).get("indexed")]
    cases = indexed_units[:NUM_CUSTOMS_CASES]

    print(f"\n=== {len(cases)} units.jsonl cases vs gold_dev.jsonl (us-19cfr-customs) ===")
    all_well_formed = True
    for request in cases:
        response = await _invoke(request)
        gold_tags = set(gold_by_unit[request["unit_id"]]["gold"])
        item = response["items"][0] if response.get("items") else {}
        predicted_tags = set(item.get("tags", []))

        ok, reason = _well_formed(request, response)
        all_well_formed = all_well_formed and ok

        overlap = predicted_tags & gold_tags
        print(f"- {request['unit_id']}: well_formed={ok} ({reason})")
        print(f"    predicted={sorted(predicted_tags)}")
        print(f"    gold     ={sorted(gold_tags)}")
        print(f"    overlap={sorted(overlap)} missing={sorted(gold_tags - predicted_tags)} extra={sorted(predicted_tags - gold_tags)}")

    return all_well_formed


async def run_ip_case() -> bool:
    units = _read_jsonl(IP_UNITS_PATH)
    request = units[0]
    assert request["pack_id"] == "us-37cfr-ip"

    print(f"\n=== 1 us-37cfr-ip case: {request['unit_id']} (first fetch of this pack) ===")
    response = await _invoke(request)
    ok1, reason1 = _well_formed(request, response)
    print(f"well_formed={ok1} ({reason1})")
    print(json.dumps(response, indent=2))

    request2 = units[1] if len(units) > 1 else units[0]
    print(f"\n=== second us-37cfr-ip request ({request2['unit_id']}): pack should be a cache hit ===")
    response2 = await _invoke(request2)
    ok2, reason2 = _well_formed(request2, response2)
    print(f"well_formed={ok2} ({reason2})")

    return ok1 and ok2


async def main_async() -> None:
    logging.basicConfig(level=logging.INFO, format="%(name)s %(levelname)s: %(message)s", stream=sys.stdout)

    customs_ok = await run_customs_cases()
    ip_ok = await run_ip_case()

    print(
        "\nCheck the 'taxonomy' log lines above: exactly one 'Fetched pack ...' per pack_id, "
        "followed only by 'Cache hit for pack ...' on later requests for the same pack_id."
    )

    if customs_ok and ip_ok:
        print("\nPASS")
    else:
        print("\nFAIL: at least one response was not well-formed (schema / key / verbatim evidence).")
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main_async())
