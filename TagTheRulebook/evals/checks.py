"""Promptfoo custom assertions for Tag the Rulebook.

Each function is referenced from promptfooconfig.yaml as `file://checks.py:<name>`.
`output` is always the provider's JSON string; `context["vars"]["request"]` is the
original request JSON string and `context["vars"]["gold"]` the gold term IDs.
"""

import asyncio
import json
import sys
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parents[1] / "app" / "agent"
sys.path.insert(0, str(AGENT_DIR))

import taxonomy  # noqa: E402

ALLOWED_ITEM_FIELDS = {"key", "tags", "evidence", "confidence", "new_term_proposals"}


def _request(context: dict) -> dict:
    return json.loads(context["vars"]["request"])


def valid_json_schema(output: str, context: dict) -> dict:
    """Output is one JSON object; items holds exactly one item with only allowed fields and key == unit_id."""
    try:
        data = json.loads(output)
    except (TypeError, ValueError) as exc:
        return {"pass": False, "score": 0, "reason": f"output is not valid JSON: {exc}"}

    if not isinstance(data, dict) or "items" not in data:
        return {"pass": False, "score": 0, "reason": "response is missing items"}

    if data.get("abstain"):
        if data["items"] != []:
            return {"pass": False, "score": 0, "reason": "abstain response must have empty items"}
        return {"pass": True, "score": 1, "reason": "honest abstain"}

    items = data["items"]
    if not isinstance(items, list) or len(items) != 1:
        return {"pass": False, "score": 0, "reason": "items must hold exactly one item"}

    item = items[0]
    extra = set(item.keys()) - ALLOWED_ITEM_FIELDS
    if extra:
        return {"pass": False, "score": 0, "reason": f"disallowed fields on item: {sorted(extra)}"}

    unit_id = _request(context)["unit_id"]
    if item.get("key") != unit_id:
        return {"pass": False, "score": 0, "reason": f"key {item.get('key')!r} != unit_id {unit_id!r}"}

    if "tags" in item and not isinstance(item["tags"], list):
        return {"pass": False, "score": 0, "reason": "tags must be a list"}

    return {"pass": True, "score": 1, "reason": "schema ok"}


def verbatim_evidence(output: str, context: dict) -> dict:
    """evidence must be a >=12 char quote copied word for word from text, whenever tags is non-empty."""
    data = json.loads(output)
    if data.get("abstain") or not data.get("items"):
        return {"pass": True, "score": 1, "reason": "no item to check (abstain)"}

    item = data["items"][0]
    tags = item.get("tags", [])
    if not tags:
        return {"pass": True, "score": 1, "reason": "no tags, evidence gate not applicable"}

    evidence = item.get("evidence", "")
    text = _request(context)["text"]
    if len(evidence) < 12 or evidence not in text:
        return {"pass": False, "score": 0, "reason": f"evidence not a verbatim >=12 char quote from text: {evidence!r}"}
    return {"pass": True, "score": 1, "reason": "verbatim evidence ok"}


def valid_pack_ids(output: str, context: dict) -> dict:
    """Every reported tag must be a term_id that actually exists in the request's pack."""
    data = json.loads(output)
    if data.get("abstain") or not data.get("items"):
        return {"pass": True, "score": 1, "reason": "no tags to check (abstain)"}

    tags = data["items"][0].get("tags", [])
    if not tags:
        return {"pass": True, "score": 1, "reason": "no tags"}

    pack_id = _request(context)["pack_id"]
    pack = asyncio.run(taxonomy.get_pack(pack_id))
    if pack is None:
        return {"pass": False, "score": 0, "reason": f"could not load pack {pack_id} to validate tags"}

    unknown = [t for t in tags if t not in pack.terms_by_id]
    if unknown:
        return {"pass": False, "score": 0, "reason": f"unknown term ids not in pack {pack_id}: {unknown}"}
    return {"pass": True, "score": 1, "reason": "all tags are valid pack term ids"}


def gold_overlap(output: str, context: dict) -> dict:
    """Score tag-set F1 against gold_dev.jsonl; an abstain scores the brief's 0.3, never a pass."""
    data = json.loads(output)
    raw_gold = context["vars"].get("gold") or "[]"
    gold = set(json.loads(raw_gold) if isinstance(raw_gold, str) else raw_gold)

    if data.get("abstain"):
        return {"pass": False, "score": 0.3, "reason": "honest abstain: 0.3, never a pass"}

    predicted = set(data["items"][0].get("tags", [])) if data.get("items") else set()
    if not gold:
        return {"pass": True, "score": 1, "reason": "no gold tags for this unit"}

    true_positives = len(predicted & gold)
    precision = true_positives / len(predicted) if predicted else 0.0
    recall = true_positives / len(gold) if gold else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    return {
        "pass": f1 >= 0.5,
        "score": f1,
        "reason": f"precision={precision:.2f} recall={recall:.2f} f1={f1:.2f} overlap={sorted(predicted & gold)}",
    }
