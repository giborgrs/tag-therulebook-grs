"""Summarize recent exam runs from the deployed runtime's CloudWatch logs.

    cd app/agent && uv run python ../../scripts/watch_runs.py [--hours 3] [--include-practice]

Exam gold is not visible, so this reports what can drift: requests answered, abstains,
errors, latency, tags per section and stated confidence, and whether each run hit the
code deployed last. Per-request result fields come from the `tag_the_rulebook_result`
log line, which only runs deployed after it was added will have.
"""

import argparse
import datetime
import re
import statistics

import boto3

REGION = "us-east-1"
PREFIX = "/aws/bedrock-agentcore/runtimes/TagTheRulebook_"
RUN_GAP_S = 600
FIELDS = re.compile(r"(\w+)=(\S+)")


def _events(logs, group: str, start_ms: int):
    paginator = logs.get_paginator("filter_log_events")
    for page in paginator.paginate(logGroupName=group, startTime=start_ms, filterPattern='"tag_the_rulebook"'):
        yield from page["events"]


def _error_count(logs, group: str, start_ms: int, end_ms: int) -> int:
    paginator = logs.get_paginator("filter_log_events")
    pattern = '?Traceback ?"structured output failed" ?"is missing or invalid" ?"Task exception"'
    return sum(len(p["events"]) for p in paginator.paginate(
        logGroupName=group, startTime=start_ms, endTime=end_ms, filterPattern=pattern))


def _fmt(ts: float) -> str:
    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime("%H:%M:%S")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--hours", type=float, default=3)
    parser.add_argument("--include-practice", action="store_true")
    args = parser.parse_args()

    logs = boto3.client("logs", region_name=REGION)
    groups = [g["logGroupName"] for g in logs.describe_log_groups(logGroupNamePrefix=PREFIX)["logGroups"]]
    if not groups:
        raise SystemExit(f"no log group under {PREFIX}")
    group = groups[0]
    runtime_id = group.removeprefix("/aws/bedrock-agentcore/runtimes/").rsplit("-", 1)[0]
    runtime = boto3.client("bedrock-agentcore-control", region_name=REGION).get_agent_runtime(agentRuntimeId=runtime_id)
    deployed_at = runtime["lastUpdatedAt"].timestamp()
    print(f"runtime {runtime_id} version {runtime['agentRuntimeVersion']} {runtime['status']}, "
          f"last deployed {_fmt(deployed_at)} UTC")

    start_ms = int((datetime.datetime.now(datetime.timezone.utc).timestamp() - args.hours * 3600) * 1000)
    requests: dict[str, dict] = {}
    for event in _events(logs, group, start_ms):
        msg = event["message"]
        kind = "result" if "tag_the_rulebook_result" in msg else "start" if "tag_the_rulebook request_id" in msg else None
        if not kind:
            continue
        fields = dict(FIELDS.findall(msg.replace('"', " ")))
        rid = fields.get("request_id")
        if not rid or (rid.startswith("practice-") and not args.include_practice):
            continue
        rec = requests.setdefault(rid, {"ts": event["timestamp"] / 1000, "pack": fields.get("pack_id")})
        rec["ts"] = min(rec["ts"], event["timestamp"] / 1000)
        if kind == "result":
            rec["result"] = fields

    ordered = sorted(requests.values(), key=lambda r: r["ts"])
    runs, current = [], []
    for rec in ordered:
        if current and rec["ts"] - current[-1]["ts"] > RUN_GAP_S:
            runs.append(current)
            current = []
        current.append(rec)
    if current:
        runs.append(current)
    if not runs:
        print(f"no exam requests in the last {args.hours}h")

    for run in runs:
        first, last = run[0]["ts"], run[-1]["ts"]
        results = [r["result"] for r in run if "result" in r]
        packs = {p: sum(r["pack"] == p for r in run) for p in sorted({r["pack"] for r in run})}
        code = "latest deploy" if first >= deployed_at else "OLDER code (before last deploy)"
        print(f"\nrun {_fmt(first)}-{_fmt(last)} UTC: {len(run)} requests {packs} -> {code}")
        errors = _error_count(logs, group, int(first * 1000), int(last * 1000) + 300_000)
        if not results:
            print(f"  errors {errors}; no result lines (run predates the result log line)")
            continue
        elapsed = [int(r["elapsed_ms"]) / 1000 for r in results]
        tags = [int(r["tags"]) for r in results]
        conf = [float(r["confidence"]) for r in results if int(r["tags"])]
        print(f"  answered {len(results)}/{len(run)}  abstains {sum(r['abstain'] == 'True' for r in results)}  "
              f"errors {errors}  empty tag lists {sum(t == 0 for t in tags)}")
        print(f"  latency p50 {statistics.median(elapsed):.1f}s max {max(elapsed):.1f}s  "
              f"tags/section mean {statistics.mean(tags):.1f}  confidence mean {statistics.mean(conf) if conf else 0:.2f}")

    now = datetime.datetime.now(datetime.timezone.utc)
    print(f"\nnow {now:%H:%M} UTC. Exam runs have arrived at :00; deploy between :05 and :50 so the next run uses the new code.")


if __name__ == "__main__":
    main()
