"""Similar labeled practice sections, retrieved per request as evidence for tag selection.

The pool is the practice split's indexed sections (section heading, text tokens, gold term IDs),
grouped by CFR part. For a request, the most similar sections of the same part are shown to the
model with their index entries, and their terms are added to / marked in the candidate list.
"""

import gzip
import json
import math
import os
from pathlib import Path

import taxonomy

PRACTICE_DIR = Path(os.environ.get("TAG_THE_RULEBOOK_PRACTICE_DIR",
                                   str(Path.home() / "environment" / "practice" / "tag-the-rulebook" / "dev")))
BUNDLE = Path(__file__).parent / "data" / "practice_examples.json.gz"
# 5 beat 2 and 3 on held-out practice sections (F1 +0.057, passes +24% over 96 cases).
NEIGHBORS = 5
MAX_ENTRIES_PER_EXAMPLE = 8
MAX_ADDED_CANDIDATES = 20
TEXT_CHARS = 1500
# A term on this share of the practice sections under the section's own group heading (the heading
# path above the section: part, subpart, centre heading) is tagged without the model. Leave-one-out
# over all 2,134 labeled sections: share >= 0.6 with >= 2 siblings is right 80% of the time on Customs
# and 91% on 37 CFR (break-even is ~32%), covering 16% / 23% of gold; one sibling alone is right only
# 64% / 83% and lost passes. On 96 section-held-out tune+validation cases: soft +0.035, passes +5.5.
MIN_SIBLINGS = 2
MIN_SIBLING_SHARE = 0.6

ENABLED = True
EXCLUDE_DOCS: set[str] = set()  # parts never used as examples (the eval sets this to its held-out parts)
EXCLUDE_UNITS: set[str] = set()  # sections never used as examples (the section-holdout eval sets this to its cases)

_pool: dict[str, list[dict]] | None = None
_idf: dict[str, float] = {}
_owners: dict[tuple, dict[str, set[str]]] = {}


def _read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()] if path.is_file() else []


def _tokens(heading: str, text: str) -> set[str]:
    return taxonomy._tokenize(heading) | taxonomy._tokenize(text[:TEXT_CHARS])


def _rows() -> list[dict]:
    if BUNDLE.is_file():
        with gzip.open(BUNDLE, "rt") as f:
            return json.load(f)
    rows = []  # local development: read the practice split directly
    for sub in ("", "us-37cfr-ip"):
        gold = {g["unit_id"]: g for g in _read_jsonl(PRACTICE_DIR / sub / "gold_dev.jsonl") if g.get("indexed")}
        for unit in _read_jsonl(PRACTICE_DIR / sub / "units.jsonl"):
            if unit["unit_id"] in gold:
                hp = unit["context"]["heading_path"]
                rows.append({"unit_id": unit["unit_id"], "doc_id": unit["doc_id"], "pack_id": unit["pack_id"],
                             "heading": hp[-1] if hp else "", "group": hp[:-1], "text": unit["text"],
                             "gold": gold[unit["unit_id"]]["gold"]})
    return rows


def _load() -> dict[str, list[dict]]:
    global _pool
    if _pool is None:
        _pool, df = {}, {}
        for row in _rows():
            tokens = _tokens(row["heading"], row["text"])
            for t in tokens:
                df[t] = df.get(t, 0) + 1
            _pool.setdefault(row["doc_id"], []).append({**row, "tokens": tokens})
        n = sum(len(v) for v in _pool.values()) or 1
        _idf.update({t: math.log(1 + n / c) for t, c in df.items()})
    return _pool


def similar(request) -> list[dict]:
    """Up to NEIGHBORS labeled sections from the same part and pack, most similar first."""
    if not ENABLED:
        return []
    hp = request.context.heading_path
    query = _tokens(hp[-1] if hp else "", request.text)
    scored = []
    if request.doc_id in EXCLUDE_DOCS:
        return []
    for ex in _load().get(request.doc_id, []):
        if ex["unit_id"] == request.unit_id or ex["pack_id"] != request.pack_id or ex["unit_id"] in EXCLUDE_UNITS:
            continue
        shared = query & ex["tokens"]
        norm = math.sqrt(sum(_idf[t] for t in query if t in _idf) * sum(_idf[t] for t in ex["tokens"])) or 1.0
        score = sum(_idf.get(t, 0.0) for t in shared) / norm
        if score > 0:
            scored.append((score, ex))
    scored.sort(key=lambda s: (-s[0], s[1]["unit_id"]))
    return [ex for _, ex in scored[:NEIGHBORS]]


def group_terms(request) -> dict[str, float]:
    """Terms carried by most labeled sections under the request's group heading, with their share.

    The index posts subpart and centre-heading entries to every section beneath them, so a term on
    most of a section's practice siblings is very likely on the section too.
    """
    if not ENABLED or request.doc_id in EXCLUDE_DOCS:
        return {}
    group = list(request.context.heading_path[:-1])
    siblings = [ex for ex in _load().get(request.doc_id, [])
                if ex.get("group") == group and ex["pack_id"] == request.pack_id
                and ex["unit_id"] != request.unit_id and ex["unit_id"] not in EXCLUDE_UNITS]
    if len(siblings) < MIN_SIBLINGS:
        return {}
    counts: dict[str, int] = {}
    for ex in siblings:
        for term_id in set(ex["gold"]):
            counts[term_id] = counts.get(term_id, 0) + 1
    shares = {t: c / len(siblings) for t, c in counts.items()}
    return {t: share for t, share in sorted(shares.items(), key=lambda ts: (-ts[1], ts[0])) if share >= MIN_SIBLING_SHARE}


def owners() -> dict[str, set[str]]:
    """Gold term -> the parts whose practice sections it is gold in (built once per exclusion set).

    Index entries are part-specific: 94% of the terms used in practice gold are used in one part
    only, and on held-out sections a retrieved entry that is gold only in other parts is gold
    here 0.3% of the time (vs 4% for the other retrieved entries).
    """
    key = (tuple(sorted(EXCLUDE_DOCS)), tuple(sorted(EXCLUDE_UNITS)))
    if key not in _owners:
        table: dict[str, set[str]] = {}
        for rows in _load().values():
            for row in rows:
                if row["doc_id"] not in EXCLUDE_DOCS and row["unit_id"] not in EXCLUDE_UNITS:
                    for term_id in row["gold"]:
                        table.setdefault(term_id, set()).add(row["doc_id"])
        _owners[key] = table
    return _owners[key]


def format_examples(neighbors: list[dict], pack) -> str:
    lines = []
    for ex in neighbors:
        entries = [" > ".join(pack.terms_by_id[t].path) for t in ex["gold"] if t in pack.terms_by_id]
        lines.append(f"- \"{ex['heading']}\": " + "; ".join(entries[:MAX_ENTRIES_PER_EXAMPLE]))
    return "\n".join(lines)
