#!/usr/bin/env bash
# Merge gate: run before asking the integrator to merge into main and deploy.
#   scripts/gate.sh            # hard checks + improvement-loop gate on the validation split
# Exits non-zero if any hard check fails (schema, verbatim evidence, valid pack IDs, single-fetch
# caching) or the change regresses F1 / breaches the cost or latency budget against evals/baseline.json.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
AGENT="$ROOT/app/agent"
: "${DASHBOARD_URL:?export DASHBOARD_URL=<LeaderboardUrl> first}"

echo "== 1/3 local smoke test (3 customs + 2 us-37cfr-ip, single-fetch caching) =="
(cd "$AGENT" && uv run python ../../scripts/test_local.py 2>&1 | grep -E "well_formed|Fetched pack|^PASS|^FAIL") \
  | tee /dev/stderr | grep -q "^PASS"

echo "== 2/3 promptfoo hard checks (schema, verbatim evidence, valid pack ids) =="
(cd "$ROOT" && PROMPTFOO_PYTHON="$AGENT/.venv/bin/python" npx --yes promptfoo@latest eval \
  -c evals/promptfooconfig.yaml --no-cache -o evals/results.json >/dev/null 2>&1 || true)
node -e '
  const r = require(process.argv[1]).results.results;
  const hard = ["schema", "evidence", "pack_ids"];
  let bad = 0;
  for (const x of r) for (const c of x.gradingResult.componentResults)
    if (hard.includes(c.assertion.metric) && !c.pass) { bad++; console.error(`FAIL ${c.assertion.metric}: ${c.reason}`); }
  console.log(`${r.length} cases, ${bad} hard-check failures`);
  process.exit(bad ? 1 : 0);
' "$ROOT/evals/results.json"

echo "== 3/3 improvement-loop gate (validation split vs baseline) =="
cd "$AGENT" && uv run python ../../scripts/loop.py --gate --note "${GATE_NOTE:-gate.sh}" 2>&1 \
  | grep -vE "INFO|^$|timestamp|Tool #"
echo "GATE PASSED"
