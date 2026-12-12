import asyncio
import json
import logging
import math
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import httpx

logger = logging.getLogger(__name__)

DASHBOARD_URL = os.environ.get("DASHBOARD_URL", "").rstrip("/")
# Optional bundled fallback for when the leaderboard path is unreachable, e.g. ~/environment/practice/tag-the-rulebook
LOCAL_FALLBACK_DIR = os.environ.get("TAG_THE_RULEBOOK_LOCAL_PACKS", "")

_STOPWORDS = {
    "the", "and", "for", "that", "this", "with", "from", "shall", "may", "any",
    "such", "which", "under", "upon", "into", "than", "then", "when", "where",
    "unless", "other", "section", "paragraph", "subpart", "part", "title",
    "shall", "not", "all", "its", "his", "her", "their", "has", "have", "had",
    "are", "was", "were", "been", "being", "will", "would", "should", "could",
}


@dataclass(frozen=True)
class Term:
    term_id: str
    label: str
    parent: Optional[str]
    path: tuple[str, ...]
    synonyms: tuple[str, ...]


_SUFFIXES = ("ations", "ation", "ments", "ment", "ings", "ing", "ies", "ers", "er", "ed", "es", "s")


def _stem(word: str) -> str:
    # Crude suffix stripping so "entries"/"entry", "importation"/"imported" share a key.
    for suffix in _SUFFIXES:
        if len(word) > len(suffix) + 3 and word.endswith(suffix):
            return word[: -len(suffix)] + ("y" if suffix == "ies" else "")
    return word


def _tokenize(text: str) -> set[str]:
    return {
        _stem(word) for word in re.findall(r"[a-z0-9]+", text.lower())
        if len(word) >= 3 and word not in _STOPWORDS
    }


class Pack:
    """A loaded taxonomy pack with an in-memory search index over label/path/synonyms."""

    def __init__(self, pack_id: str, terms: list[Term]):
        self.pack_id = pack_id
        self.terms_by_id: dict[str, Term] = {t.term_id: t for t in terms}
        self._token_index: dict[str, set[str]] = {}
        self._label_lower: dict[str, str] = {}
        self._term_token_count: dict[str, int] = {}
        self._path_tokens: dict[str, frozenset[str]] = {}
        self._headings: set[str] = {t.parent for t in terms if t.parent}
        for term in terms:
            self._path_tokens[term.term_id] = frozenset(_tokenize(" ".join(term.path)))
            self._label_lower[term.term_id] = term.label.lower()
            blob = " ".join([term.label, *term.path, *term.synonyms])
            term_tokens = _tokenize(blob)
            self._term_token_count[term.term_id] = len(term_tokens) or 1
            for token in term_tokens:
                self._token_index.setdefault(token, set()).add(term.term_id)
        # Inverse-frequency weight: a token shared by few terms (a place name, a
        # specific noun) should count far more than one shared by hundreds (e.g.
        # "duty", "customs"), so generic siblings stop out-scoring the real match.
        n_terms = len(terms) or 1
        self._token_weight: dict[str, float] = {
            token: math.log(1 + n_terms / len(term_ids))
            for token, term_ids in self._token_index.items()
        }

    def ancestors(self, term_id: str) -> list[str]:
        """The term's ancestors, nearest first."""
        chain: list[str] = []
        current = self.terms_by_id.get(term_id)
        while current is not None and current.parent and current.parent not in chain:
            chain.append(current.parent)
            current = self.terms_by_id.get(current.parent)
        return chain

    def has_children(self, term_id: str) -> bool:
        """Whether the term is a heading with entries beneath it."""
        return term_id in self._headings

    def variants(self, term_id: str, min_jaccard: float = 0.5, limit: int = 3) -> list[Term]:
        """Entries filing the same idea under other lead words: most of the same path words, another parent.

        The index lists one idea several times ("Fees, late payment" / "Late payment, fees"), often
        under different roots, and every such entry pointing at the section is a correct tag.
        """
        words = self._path_tokens.get(term_id, frozenset())
        if len(words) < 2:
            return []
        lineage = {term_id, *self.ancestors(term_id)}
        parent = self.terms_by_id[term_id].parent
        pool = set().union(*(self._token_index.get(w, set()) for w in words))
        scored = []
        for other in pool:
            other_words = self._path_tokens[other]
            if other in lineage or self.terms_by_id[other].parent == parent or term_id in self.ancestors(other):
                continue
            jaccard = len(words & other_words) / len(words | other_words)
            if jaccard >= min_jaccard:
                scored.append((-jaccard, other))
        return [self.terms_by_id[t] for _, t in sorted(scored)[:limit]]

    def search(self, *query_texts: str, limit: int = 60) -> list[Term]:
        """Shortlist the top `limit` candidate terms for the given section text(s)."""
        return [term for term, _ in self.search_scored(*query_texts, limit=limit)]

    def search_scored(self, *query_texts: str, limit: int = 60) -> list[tuple[Term, float]]:
        """The top `limit` candidate terms with their retrieval scores, best first."""
        tokens: set[str] = set()
        for query_text in query_texts:
            tokens.update(_tokenize(query_text))

        raw_scores: dict[str, float] = {}
        for token in tokens:
            weight = self._token_weight.get(token)
            if not weight:
                continue
            for term_id in self._token_index.get(token, ()):
                raw_scores[term_id] = raw_scores.get(term_id, 0.0) + weight

        # Damp by term vocabulary size so long multi-word terms don't win on sheer
        # token count in long sections; exponent 0.75 and the +1.0 exact-label bonus
        # were tuned on held-out practice sections (scripts/bench_retrieval.py).
        scores: dict[str, float] = {
            term_id: raw / self._term_token_count[term_id] ** 0.75 for term_id, raw in raw_scores.items()
        }

        haystack = "\n".join(query_texts).lower()
        for term_id, label_lower in self._label_lower.items():
            if label_lower and label_lower in haystack:
                scores[term_id] = scores.get(term_id, 0.0) + 1.0

        # Tie-break on term_id so the shortlist is reproducible across processes
        # (plain reverse=True on score ties to dict insertion order, which here
        # depends on hash-randomized set iteration and differs per process).
        ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
        return [(self.terms_by_id[term_id], score) for term_id, score in ranked[:limit]]


_pack_cache: dict[str, Pack] = {}
_cache_lock = asyncio.Lock()


def _parse_pack_payload(data: dict, pack_id: str) -> Optional[Pack]:
    if not isinstance(data, dict) or data.get("pack_id") != pack_id:
        return None
    terms = []
    for raw in data.get("terms", []):
        terms.append(
            Term(
                term_id=raw["term_id"],
                label=raw.get("label", ""),
                parent=raw.get("parent"),
                path=tuple(raw.get("path", []) or []),
                synonyms=tuple(raw.get("synonyms", []) or []),
            )
        )
    return Pack(pack_id, terms)


async def _fetch_remote(pack_id: str) -> Optional[dict]:
    if not DASHBOARD_URL:
        return None
    url = f"{DASHBOARD_URL}/practice/tag-the-rulebook/packs/{pack_id}/taxonomy.json"
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.get(url)
    except httpx.HTTPError as exc:
        logger.warning("Fetching pack %s from %s failed: %s", pack_id, url, exc)
        return None

    if resp.status_code != 200:
        logger.warning("Pack %s fetch returned HTTP %d from %s", pack_id, resp.status_code, url)
        return None

    try:
        data = resp.json()
    except ValueError:
        # A missing pack answers with the leaderboard's HTML page and status 200.
        logger.warning("Pack %s response at %s was not JSON (missing-pack HTML page?)", pack_id, url)
        return None

    if not isinstance(data, dict) or data.get("pack_id") != pack_id:
        got = data.get("pack_id") if isinstance(data, dict) else None
        logger.warning("Pack %s response pack_id mismatch (got %r) from %s", pack_id, got, url)
        return None

    return data


def _fetch_local_fallback(pack_id: str) -> Optional[dict]:
    if not LOCAL_FALLBACK_DIR:
        return None
    path = Path(LOCAL_FALLBACK_DIR) / "packs" / pack_id / "taxonomy.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text())
    except ValueError:
        return None
    if not isinstance(data, dict) or data.get("pack_id") != pack_id:
        return None
    logger.info("Loaded pack %s from local fallback %s", pack_id, path)
    return data


async def get_pack(pack_id: str) -> Optional[Pack]:
    """Fetch (once) and cache a taxonomy pack by pack_id, or return None if it is unavailable."""
    if pack_id in _pack_cache:
        logger.info("Cache hit for pack %s", pack_id)
        return _pack_cache[pack_id]

    async with _cache_lock:
        if pack_id in _pack_cache:
            logger.info("Cache hit for pack %s", pack_id)
            return _pack_cache[pack_id]

        data = await _fetch_remote(pack_id)
        if data is None:
            data = _fetch_local_fallback(pack_id)
        if data is None:
            logger.warning("Pack %s is missing or invalid; abstaining", pack_id)
            return None

        pack = _parse_pack_payload(data, pack_id)
        if pack is None:
            logger.warning("Pack %s payload failed validation; abstaining", pack_id)
            return None

        _pack_cache[pack_id] = pack
        logger.info("Fetched pack %s (%d terms)", pack_id, len(pack.terms_by_id))
        return pack
