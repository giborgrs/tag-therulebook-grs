# ADR 001: Tag the Rulebook — AgentCore Architecture, Taxonomy Caching, and Deterministic Gates

* **Status:** Accepted
* **Date:** 2026-12-10
* **Context:** "Tag the Rulebook" hackathon challenge on Amazon Bedrock AgentCore Runtime (Python + Strands Agents), scored on tag accuracy, hierarchy specificity, verbatim evidence, latency (< 50s/case avg), and security.

## 1. Context & Problem Statement

The agent operates as a **batch JSON-in / JSON-out classification service** (not a chat assistant). Each request supplies one CFR section (up to ~12,000 chars) and a `pack_id` referencing a 3,400–5,500 term taxonomy (`us-19cfr-customs`, `us-37cfr-ip`, or unseen packs). We must:
1. Replace the default Strands `prompt` payload handler with the structured batch request/response contract.
2. Dynamically fetch and cache taxonomy packs without pasting thousands of terms into the LLM context.
3. Guarantee zero `INVALID_OUTPUT` or paraphrased-evidence failures via deterministic Python post-processing.
4. Verify accuracy and single-fetch caching locally with `scripts/test_local.py` and **Promptfoo** before deploying.

## 2. Architectural Decisions

### Decision A: Batch Entrypoint Returning Single JSON Object
* **Choice:** Replace the template's `parse_payload` and return a Python `dict` directly from `@app.entrypoint` (no streaming).
* **Rationale:** The scorer requires the entire HTTP response body to be one JSON object with strict field whitelisting. Streaming partial text or prose causes `INVALID_OUTPUT` (score 0).

### Decision B: Two-Stage Retrieve-Then-Rank Pipeline with In-Memory Pack Cache
* **Choice:** Fetch `{DASHBOARD_URL}/practice/tag-the-rulebook/packs/{pack_id}/taxonomy.json` once per `pack_id` (validating JSON + matching `pack_id` to guard against HTTP 200 HTML pages), cache it in memory, and build a local search index over `label`, `path`, and `synonyms`. Shortlist the top ~40–80 candidates in Python before calling the Strands Agent to select final tags and evidence.
* **Rationale:** Keeps token usage and latency well under the ~40s/case target, avoids hard-coding a single pack, and prevents context-window dilution across 5,482 terms.

### Decision C: Deterministic Post-Processing & Verbatim Evidence Gate
* **Choice:** Construct the final output JSON in `app/agent/postprocess.py`: set `key` from `unit_id`, drop unknown/duplicate term IDs, prune redundant parent tags when a more specific child is present, and programmatically verify/extract `evidence` so `evidence in text` and `len(evidence) >= 12` hold by construction.
* **Rationale:** A single hallucinated term ID incurs a -0.5 penalty, and a single paraphrased character in `evidence` zeroes the entire section score. Enforcing these invariants in deterministic code eliminates avoidable score drops.

### Decision D: Authenticated Gateway for Optional Tools
* **Choice:** Keep baseline retrieval in-process for speed; if exposing taxonomy search or path-lookup tools to the agent, host them behind an authenticated **AgentCore Gateway**.
* **Rationale:** Earns Architecture credit while avoiding the -50 Security penalty for anonymous Gateway endpoints.

### Decision E: Local Verification & Promptfoo Regression Suite
* **Choice:** Use `scripts/test_local.py` for quick verification against 3 `units.jsonl` cases (+ `gold_dev.jsonl` diff) and 1 `us-37cfr-ip` case, paired with **Promptfoo** (`evals/promptfoo_provider.py` + `evals/promptfooconfig.yaml`) for automated schema, verbatim-evidence, and gold-set scoring.
* **Rationale:** Enables rapid, measurable iteration on candidate retrieval and prompting before each timed evaluation run.

## 3. Consequences
* **Positive:** High precision/recall within the 26-minute evaluation window; zero schema or verbatim-quote failures; seamless support for `us-37cfr-ip` and unseen packs.
* **Negative:** Candidate recall in the local retriever (`taxonomy.py`) becomes a critical bottleneck—if the gold term is not in the shortlist, the LLM cannot select it. Promptfoo evals on `gold_dev.jsonl` must therefore track shortlist recall alongside final tag F1.