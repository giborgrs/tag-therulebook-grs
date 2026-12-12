"""Score the DEPLOYED runtime on practice splits: invoke each case over the wire and compare with gold.

    cd app/agent && uv run python ../../scripts/eval_deployed.py --split validation --split test

The deployed example pool holds every practice section, so each case is scored leave-one-out
(its own section is never its example or sibling), which is the exam's situation.
"""

import argparse
import asyncio
import json
import statistics
import sys
import time
import uuid
from pathlib import Path

import boto3

sys.path.insert(0, str(Path(__file__).resolve().parent))
import evalkit  # noqa: E402
import taxonomy  # noqa: E402

REGION = "us-east-1"


def _runtime_arn(name_prefix: str = "TagTheRulebook_") -> str:
    control = boto3.client("bedrock-agentcore-control", region_name=REGION)
    runtimes = control.list_agent_runtimes()["agentRuntimes"]
    return next(r["agentRuntimeArn"] for r in runtimes if r["agentRuntimeName"].startswith(name_prefix))


def _invoke(client, arn: str, request: dict) -> tuple[dict, float]:
    start = time.perf_counter()
    resp = client.invoke_agent_runtime(agentRuntimeArn=arn, runtimeSessionId=f"eval-deployed-{uuid.uuid4()}",
                                       payload=json.dumps(request).encode())
    body = json.loads(resp["response"].read())
    return body, time.perf_counter() - start


async def run() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", action="append", choices=["tune", "validation", "test", "examlike"])
    parser.add_argument("--concurrency", type=int, default=6)
    parser.add_argument("--rows", help="write per-case rows to this JSON file")
    args = parser.parse_args()

    arn = _runtime_arn()
    client = boto3.client("bedrock-agentcore", region_name=REGION)
    sem = asyncio.Semaphore(args.concurrency)
    print(f"runtime {arn}")

    async def case(request: dict, gold: list[str]) -> dict:
        async with sem:
            try:
                body, latency = await asyncio.to_thread(_invoke, client, arn, request)
            except Exception as exc:  # a failed invoke scores 0, as on the exam
                return {"unit": request["unit_id"], "soft": 0.0, "f1": 0.0, "latency": 0.0, "error": str(exc)}
        pack = await taxonomy.get_pack(request["pack_id"])
        item = body["items"][0] if body.get("items") else {}
        pred = item.get("tags", [])
        valid = item.get("key") == request["unit_id"] and (not pred or (
            len(item.get("evidence", "")) >= 12 and item["evidence"] in request["text"]))
        f1, soft = evalkit.scores(pred, gold, pack) if pred and valid else (0.0, 0.3 if body.get("abstain") else 0.0)
        return {"unit": request["unit_id"], "pack": request["pack_id"], "soft": soft, "f1": f1, "latency": latency,
                "valid": valid, "pred": sorted(pred), "gold": sorted(gold)}

    all_rows = []
    for split in args.split or ["validation"]:
        rows = await asyncio.gather(*[case(r, g) for r, g in evalkit.split_cases(split)])
        all_rows += rows
        lat = [r["latency"] for r in rows if r["latency"]]
        print(f"[{split}] {len(rows)} cases  passes {sum(r['soft'] >= evalkit.PASS_BAR for r in rows)}  "
              f"F1 {statistics.mean(r['f1'] for r in rows):.3f}  soft {statistics.mean(r['soft'] for r in rows):.3f}  "
              f"errors {sum('error' in r for r in rows)}  invalid {sum(r.get('valid') is False for r in rows)}  "
              f"latency p50 {statistics.median(lat):.1f}s max {max(lat):.1f}s")
    if args.rows:
        Path(args.rows).write_text(json.dumps(all_rows))


if __name__ == "__main__":
    asyncio.run(run())
