import difflib
import math
import re

from pydantic import BaseModel, Field

from taxonomy import Pack

MIN_EVIDENCE_LEN = 12


class NewTermProposal(BaseModel):
    label: str
    parent_term_id: str = Field(description="The number of an existing candidate term.")
    rationale: str
    evidence: str = ""


class TagPick(BaseModel):
    term_id: str = Field(description="The number of a term in the candidate list.")
    confidence: float = Field(ge=0.0, le=1.0, description="Honest probability 0-1 that the index lists this term for this section.")


class TagSelection(BaseModel):
    """Structured output schema the model fills in; the final response is built in code from this."""

    tags: list[TagPick] = Field(
        default_factory=list,
        description="Candidate terms that apply to this section, each with its own confidence. Most specific term first.",
    )
    evidence: str = Field(
        default="",
        description="One quote copied word for word from the section text supporting the tags, at least 12 characters. Empty if tags is empty.",
    )
    new_term_proposals: list[NewTermProposal] = Field(
        default_factory=list,
        description="Only when a clearly applicable concept has no matching candidate term.",
    )


def extract_verbatim_evidence(raw_evidence: str, text: str, min_len: int = MIN_EVIDENCE_LEN) -> str:
    """Return a quote that is guaranteed to be an exact substring of `text`, >= min_len chars."""
    raw_evidence = (raw_evidence or "").strip()
    if len(raw_evidence) >= min_len and raw_evidence in text:
        return raw_evidence

    if raw_evidence:
        matcher = difflib.SequenceMatcher(None, text, raw_evidence, autojunk=False)
        match = matcher.find_longest_match(0, len(text), 0, len(raw_evidence))
        if match.size >= min_len:
            candidate = text[match.a : match.a + match.size].strip()
            if len(candidate) >= min_len:
                return candidate
        if match.size > 0:
            start = max(0, match.a - (min_len - match.size) // 2)
            end = min(len(text), start + max(match.size, min_len))
            start = max(0, end - min_len)
            candidate = text[start:end].strip()
            if len(candidate) >= min_len:
                return candidate

    clauses = [c.strip() for c in re.split(r"(?<=[.;:])\s+|\n+", text) if c.strip()]
    query_tokens = set(re.findall(r"[a-z0-9]+", raw_evidence.lower())) if raw_evidence else set()
    best_clause, best_score = "", -1
    for clause in clauses:
        if len(clause) < min_len:
            continue
        score = len(set(re.findall(r"[a-z0-9]+", clause.lower())) & query_tokens) if query_tokens else -len(clause)
        if score > best_score:
            best_score, best_clause = score, clause

    if best_clause:
        idx = text.find(best_clause)
        if idx != -1:
            return text[idx : idx + len(best_clause)]

    return text[: max(min_len, min(len(text), 80))].strip() or text[:min_len]


def prune_ancestors(tag_ids: list[str], pack: Pack) -> list[str]:
    """Drop a tag that is a strict ancestor of another selected tag, keeping the most specific term."""
    ancestor_ids: set[str] = set()
    for tag_id in tag_ids:
        ancestor_ids.update(pack.ancestors(tag_id))
    return [tag_id for tag_id in tag_ids if tag_id not in ancestor_ids]


def _valid_proposals(proposals: list[NewTermProposal], pack: Pack) -> list[dict]:
    cleaned = []
    for proposal in proposals:
        if not proposal.label or proposal.parent_term_id not in pack.terms_by_id:
            continue
        cleaned.append(
            {
                "label": proposal.label,
                "parent_term_id": proposal.parent_term_id,
                "rationale": proposal.rationale,
                "evidence": proposal.evidence,
            }
        )
    return cleaned


# Swept on the cached picks of 480 train-part and 64 tune-part sections (tree prompt, 200-term
# shortlist): 0.45 had the best soft score on both; 0.55 lost 3 tune passes. A logistic-regression
# reranker over the picks (confidence + retrieval/wording/hierarchy features) did no better.
# Re-swept with the worked-examples prompt (3 runs each, part-held-out tune/validation): 0.4 won
# tune but lost validation, 0.5+ the reverse; a confidence relative to the best pick, raising
# linked reorderings to their partner's confidence, and a tag cap all scored no better.
MIN_TAG_CONFIDENCE = 0.45
# The bar for a pick also depends on where the practice index uses the term (examples.owners), which
# the model's confidence ignores. Kept picks on 356 section-held-out sections (tune, validation and
# 260 train-part sections; scripts/capture_picks.py): an entry indexed on other sections of this part
# (mostly the * example terms) is right 67% of the time vs 78% for never-indexed entries, 35-47% at
# 0.45-0.55; one indexed only in other parts 19%; a never-indexed heading with entries under it 18%.
# Replayed offline: 0.6 / 0.7 / drop beat 0.45 on all three sets (soft 0.677 -> 0.693, passes
# 156 -> 174, precision 0.73 -> 0.80, recall 0.62 -> 0.59); 0.55 and 0.7 for this part scored within
# 0.001, 0.65 for the headings within 0.002. Group-heading terms are added regardless. End to end,
# examlike (2 runs): passes 33/33 -> 39/40, F1 0.621/0.625 -> 0.651/0.655, wrong unrelated tags
# ~85 -> 57, same tokens; section-held-out tune 33 -> 36 and validation 16 -> 18 passes (1 run).
MIN_CONFIDENCE_OWNED_HERE = 0.6
MIN_CONFIDENCE_OWNED_ELSEWHERE = 0.7
MIN_CONFIDENCE_UNUSED_HEADING = 1.01  # above 1: never taken from the model


def _confidences(picks: list[TagPick], pack: Pack) -> dict[str, float]:
    best: dict[str, float] = {}
    for pick in picks or []:
        if pick.term_id in pack.terms_by_id:
            best[pick.term_id] = max(best.get(pick.term_id, 0.0), pick.confidence)
    return best


def _min_confidence(term_id: str, pack: Pack, owners: dict[str, set[str]] | None, doc_id: str,
                    default: float) -> float:
    """The confidence a pick needs, by which parts' practice sections index the term (no owners: default)."""
    if not owners:
        return default
    parts = owners.get(term_id)
    if parts:
        return MIN_CONFIDENCE_OWNED_HERE if doc_id in parts else MIN_CONFIDENCE_OWNED_ELSEWHERE
    return MIN_CONFIDENCE_UNUSED_HEADING if pack.has_children(term_id) else default


def select_tags(picks: list[TagPick], pack: Pack, min_confidence: float = MIN_TAG_CONFIDENCE,
                group_terms: dict[str, float] | None = None, owners: dict[str, set[str]] | None = None,
                doc_id: str = "") -> list[str]:
    """Valid, deduplicated, confident-enough pack IDs plus the group-heading terms, redundant ancestors pruned."""
    best = _confidences(picks, pack)
    kept = [t for t in best if best[t] >= _min_confidence(t, pack, owners, doc_id, min_confidence)]
    kept += [t for t in group_terms or {} if t in pack.terms_by_id and t not in kept]
    if not kept and best:
        # An empty list scores 0 on a scored section; keep the single best guess instead.
        kept = [max(best, key=best.get)]
    return prune_ancestors(kept, pack)


# Item confidence is the brief's honesty input, so it estimates the section's score rather than
# echoing the tags: logistic in the kept tags' mean confidence and log(1 + the picks that fell below
# their bar), fitted to the soft score on 256 section-holdout tune/validation/train-part rows of this
# code (owner-aware bars, t-keys). On the examlike split (2 runs, 182 rows; mean soft 0.65, pass 0.42)
# Brier vs soft 0.081 -> 0.062 and vs pass 0.302 -> 0.245 against the plain tag mean, mean 0.75 -> 0.66.
# Fitted to pass instead it tracks pass better but overstates the soft score's misses.
CONFIDENCE_WEIGHTS = (-1.39, 4.44, -0.72)  # bias, mean kept-tag confidence, log1p(picks below their bar)


def item_confidence(kept: list[float], dropped: int) -> float:
    """Calibrated probability-like estimate of the section's score from its kept tags' confidences."""
    if not kept:
        return 0.0
    bias, w_mean, w_dropped = CONFIDENCE_WEIGHTS
    z = bias + w_mean * sum(kept) / len(kept) + w_dropped * math.log1p(dropped)
    return round(1 / (1 + math.exp(-z)), 2)


def build_response(request, selection: TagSelection, pack: Pack, group_terms: dict[str, float] | None = None,
                   owners: dict[str, set[str]] | None = None) -> dict:
    """Build the final response dict in code; never trust the raw LLM JSON directly.

    `group_terms` (term -> share of the group heading's labeled sections carrying it) are tagged
    whatever the model picked; a term's confidence is the higher of the model's and that share.
    `owners` (term -> parts whose practice sections index it) sets each pick's confidence bar.
    """
    pruned_tags = select_tags(selection.tags, pack, group_terms=group_terms, owners=owners, doc_id=request.doc_id)
    best = _confidences(selection.tags, pack)
    # Picks the model made that fell below their own confidence bar (the calibration's second feature).
    dropped = sum(c < _min_confidence(t, pack, owners, request.doc_id, MIN_TAG_CONFIDENCE) for t, c in best.items())
    for term_id, share in (group_terms or {}).items():
        best[term_id] = max(best.get(term_id, 0.0), share)

    item: dict = {"key": request.unit_id}
    if pruned_tags:
        item["tags"] = pruned_tags
        item["evidence"] = extract_verbatim_evidence(selection.evidence, request.text)
    else:
        item["tags"] = []
        item["evidence"] = ""

    item["confidence"] = item_confidence([best[t] for t in pruned_tags], dropped)

    proposals = _valid_proposals(selection.new_term_proposals, pack)
    if proposals:
        item["new_term_proposals"] = proposals

    return {"items": [item]}


def abstain_response(reason: str) -> dict:
    return {"items": [], "abstain": True, "abstain_reason": reason}
