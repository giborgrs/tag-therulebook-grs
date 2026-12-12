import asyncio
import time
from pathlib import Path

from bedrock_agentcore.runtime import BedrockAgentCoreApp
from strands import Agent
from strands.agent.conversation_manager.null_conversation_manager import NullConversationManager
from strands.types.exceptions import StructuredOutputException

import examples
import postprocess
import taxonomy
from model.load import load_model
from parse import parse_payload

SYSTEM_PROMPT = (Path(__file__).parent / "prompts" / "system.md").read_text()

_model = None
_model_lock = asyncio.Lock()


async def _get_model():
    """Lazily create the Bedrock model client once; reused by every request's Agent."""
    global _model
    if _model is None:
        async with _model_lock:
            if _model is None:
                _model = load_model()
    return _model


# Retrieval recall of gold terms on tune/train-part sections: 75% at 80, 80% at 120, 85% at 200.
# A second text-only search or adding reordered variants beat no larger flat list of the same size.
# On validation 120 matched 150 (soft 0.612 both) at +24% cost per case vs the old 80, not +46%.
# With OWNED_ELSEWHERE_FACTOR, 90 matched the old 120 on section-holdout evals (the exam's case:
# F1 0.686/0.703 vs 0.685/0.710 tune/validation, 2 runs each) at -14% cost per case and -0.2s p50;
# on part-holdout tune it was 0.03 F1 lower (0.617 vs 0.646), as was 0.7 at 120 (0.620).
# On examlike (2 runs each) 80 lost 0.015 F1 for -4.5% cost; 100 gained nothing over 90.
CANDIDATE_LIMIT = 90
# Candidates sharing this share of path words under another parent are linked as one idea filed twice.
VARIANT_JACCARD = 0.6
RETRY_CANDIDATE_LIMIT = 300
# Candidate lines are keyed `t1`, `t2`, ... instead of pack IDs: the candidate tree is ~60% of the
# uncached input and an ID like CBP.02361 costs ~5 tokens. On examlike (6 runs vs 4 with the IDs) it
# cut cost per case 13.7% (0.01113 vs 0.01289) and p50 0.1s at F1 0.622 vs 0.624, soft 0.624 vs 0.625,
# passes 35.2 vs 33.25; tune/validation (2 runs each): -13% cost, soft +0.003/-0.014. Bare numbers
# (-16% cost) scored F1 0.618 on examlike (4 runs) and 0.716 vs 0.761 on validation.
KEY_PREFIX = "t"
# Retrieval score multiplier for entries that are gold only in other parts' practice sections (examples.owners).
# 0.7 beat 1.0/0.8/0.6 on shortlist recall (scripts/bench_owned.py): at 120 candidates +2-4 points on
# held-out sections; dropping them outright (0) lost recall and F1. Idf-weighted centroids of the
# sections each term is gold for (fused with the lexical score at any weight) lowered recall: the
# terms are part-specific, so a profile mostly promotes other parts' entries.
OWNED_ELSEWHERE_FACTOR = 0.7


def _format_candidates(terms, marked: set[str] = frozenset(),
                       links: dict[str, list[str]] | None = None) -> tuple[str, dict[str, str]]:
    """Candidates as an index tree: each heading once, its entries indented beneath it.

    Each line is keyed by its position in the tree (KEY_PREFIX + 1, 2, ...) rather than the pack's
    term ID; the returned map turns a key back into the term ID. `links` maps a candidate to other
    listed candidates that file the same idea under other lead words; they are printed as `~key`
    so the model weighs them together.

    Headings come in retrieval order (the first time any of their entries was retrieved);
    entries under a heading are alphabetical, as in the printed index.
    """
    by_id = {t.term_id: t for t in terms}
    children: dict[str, list] = {}
    roots: list = []
    for term in terms:
        if term.parent in by_id:
            children.setdefault(term.parent, []).append(term)
        else:
            roots.append(term)
    first_seen: dict[str, int] = {}
    for i, term in enumerate(terms):
        top = term
        while top.parent in by_id:
            top = by_id[top.parent]
        first_seen.setdefault(top.term_id, i)
    roots.sort(key=lambda t: first_seen[t.term_id])

    order: list[tuple] = []

    def walk(term, depth: int) -> None:
        order.append((term, depth))
        for child in sorted(children.get(term.term_id, []), key=lambda t: t.label.lower()):
            walk(child, depth + 1)

    for root in roots:
        walk(root, 0)
    key_of = {term.term_id: f"{KEY_PREFIX}{i + 1}" for i, (term, _) in enumerate(order)}

    lines = []
    for term, depth in order:
        line = f"{'  ' * depth}{'*' if term.term_id in marked else ''}{key_of[term.term_id]} | {term.label}"
        if term.synonyms:
            line += f" (syn: {', '.join(term.synonyms)})"
        if links and links.get(term.term_id):
            line += " " + " ".join(f"~{key_of[other]}" for other in links[term.term_id])
        lines.append(line)
    return "\n".join(lines), {key: term_id for term_id, key in key_of.items()}


def _variant_links(terms, pack) -> dict[str, list[str]]:
    """For each candidate, the other listed candidates that are reordered entries of the same idea."""
    listed = {t.term_id for t in terms}
    links: dict[str, list[str]] = {}
    for term in terms:
        others = [v.term_id for v in pack.variants(term.term_id, VARIANT_JACCARD, limit=5) if v.term_id in listed]
        if others:
            links[term.term_id] = others
    return links


def _build_user_prompt(request, candidate_block: str, example_block: str = "") -> str:
    heading = " > ".join(request.context.heading_path)
    examples_part = (
        f"Similar sections of the same part and some of their index entries (reference only; "
        f"this section's answer may differ). Candidates marked * were indexed on one of them:\n{example_block}\n\n"
        if example_block else ""
    )
    return (
        f"Section {request.unit_id}\n"
        f"Heading path: {heading}\n\n"
        f"{examples_part}"
        f"Candidate pack terms as an index tree, one per line as `number | label`, each entry indented "
        f"under its heading; `~number` links an entry to the same idea filed under other lead words "
        f"(choose only numbers from this list):\n"
        f"{candidate_block}\n\n"
        f"Section text:\n{request.text}"
    )


def _with_ancestors(scored: list, extra_terms: list, pack) -> list:
    """Retrieved (term, score) pairs, then extra terms and every ancestor not yet listed (score 0)."""
    out = list(scored)
    seen = {term.term_id for term, _ in out}
    for term in [t for t, _ in scored] + list(extra_terms):
        for term_id in [term.term_id, *pack.ancestors(term.term_id)]:
            if term_id not in seen:
                seen.add(term_id)
                out.append((pack.terms_by_id[term_id], 0.0))
    return out


def shortlist(request, pack, limit, extra_terms=()) -> list:
    """The top `limit` retrieved (term, score) pairs plus their index headings, so each entry is read in context."""
    scored = pack.search_scored(" ".join(request.context.heading_path), request.text, limit=limit * 2)
    owners = examples.owners() if examples.ENABLED else {}

    def adjusted(term, score: float) -> float:
        parts = owners.get(term.term_id)
        return score * OWNED_ELSEWHERE_FACTOR if parts and request.doc_id not in parts else score

    scored = sorted(((t, adjusted(t, s)) for t, s in scored), key=lambda ts: (-ts[1], ts[0].term_id))
    return _with_ancestors(scored[:limit], extra_terms, pack)


async def _classify(request, pack, model, limit) -> tuple[postprocess.TagSelection, list]:
    neighbors = examples.similar(request)
    example_terms = list(dict.fromkeys(t for ex in neighbors for t in ex["gold"] if t in pack.terms_by_id))
    extra = [pack.terms_by_id[t] for t in example_terms][: examples.MAX_ADDED_CANDIDATES]
    candidates = shortlist(request, pack, limit, extra)
    if not candidates:
        return postprocess.TagSelection(tags=[], evidence=""), candidates

    terms = [term for term, _ in candidates]
    block, term_of = _format_candidates(terms, set(example_terms), _variant_links(terms, pack))
    prompt = _build_user_prompt(request, block, examples.format_examples(neighbors, pack))
    # A fresh Agent per call: each section is its own request and its own session (no shared history).
    agent = Agent(model=model, system_prompt=SYSTEM_PROMPT, conversation_manager=NullConversationManager())
    result = await agent.invoke_async(prompt, structured_output_model=postprocess.TagSelection)
    selection = result.structured_output
    # Only numbers the model was actually shown count; anything else is a guessed ID.
    selection.tags = [pick for pick in selection.tags if pick.term_id.strip() in term_of]
    for pick in selection.tags:
        pick.term_id = term_of[pick.term_id.strip()]
    for proposal in selection.new_term_proposals:
        proposal.parent_term_id = term_of.get(proposal.parent_term_id.strip(), "")
    return selection, candidates


def create_app():
    app = BedrockAgentCoreApp()
    log = app.logger

    @app.entrypoint
    async def invoke(payload, context):
        request = parse_payload(payload)
        log.info(
            f"tag_the_rulebook request_id={request.request_id} unit_id={request.unit_id} pack_id={request.pack_id}"
        )
        started = time.perf_counter()
        response = await _handle(request)
        item = response["items"][0] if response.get("items") else {}
        # One summary line per request; scripts/watch_runs.py reads these after each exam run.
        log.info(
            f"tag_the_rulebook_result request_id={request.request_id} unit_id={request.unit_id} "
            f"tags={len(item.get('tags', []))} confidence={item.get('confidence', 0)} "
            f"abstain={bool(response.get('abstain'))} elapsed_ms={int((time.perf_counter() - started) * 1000)}"
        )
        return response

    async def _handle(request):
        pack = await taxonomy.get_pack(request.pack_id)
        if pack is None:
            return postprocess.abstain_response(f"pack {request.pack_id} is unavailable")

        model = await _get_model()
        group_terms = examples.group_terms(request)
        owners = examples.owners() if examples.ENABLED else None

        try:
            selection, candidates = await _classify(request, pack, model, limit=CANDIDATE_LIMIT)
        except StructuredOutputException:
            log.warning(f"structured output failed for unit_id={request.unit_id}")
            return postprocess.abstain_response("model could not produce a structured classification")

        response = postprocess.build_response(request, selection, pack, group_terms, owners)

        if not response["items"][0]["tags"] and candidates:
            log.info(f"no tags survived for unit_id={request.unit_id}; retrying with broader candidates")
            try:
                selection, candidates = await _classify(request, pack, model, limit=RETRY_CANDIDATE_LIMIT)
                response = postprocess.build_response(request, selection, pack, group_terms, owners)
            except StructuredOutputException:
                log.warning(f"retry structured output failed for unit_id={request.unit_id}")

        return response

    return app


app = create_app()
if __name__ == "__main__":
    app.run()
