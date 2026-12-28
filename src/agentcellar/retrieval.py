"""Tokenizer and BM25 ranking over the standard library. Pure: it reads nothing itself."""

import math
import re
import unicodedata
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Protocol

STOP_WORDS = frozenset(
    # English
    "a an and any are as at be can do does for from have how i if in is it me my of on or our "
    "please that the there this to we what which with you your "
    # Portuguese, written without accents because tokens are accent-folded
    "a o os as um uma uns umas de do da dos das em no na nos nas para por com e ou que se eu "
    "meu minha tenho algum alguma existe ha".split()
)

_TOKEN = re.compile(r"[^\W_]+")


def tokenize(text: str) -> list[str]:
    """Lowercase, fold accents, split on anything that is not a letter or digit, drop stop words."""
    decomposed = unicodedata.normalize("NFKD", text)
    folded = "".join(c for c in decomposed if unicodedata.category(c) != "Mn").casefold()
    return [t for t in _TOKEN.findall(folded) if t not in STOP_WORDS]


# Words that say what an agent is, not what it is for. They never make a candidate relevant alone.
GENERIC_TERMS = frozenset("agent agents assistant help helper task tasks use using work".split())
# Words of a small edit ("fix the typo in the README"). When most of a query is made of
# them, a hit also needs a second term in its text: one incidental word such as "readme" in a
# description does not make an agent the right one for a chore (heuristic, ADR 0024).
CHORE_TERMS = frozenset("fix typo typos rename variable variables update edit tweak".split())
GATE_FIELDS = ("name", "description")
SPAN_SLACK = 2


def _span(tokens: Sequence[str], wanted: set[str]) -> int | None:
    """The length of the shortest run of `tokens` that holds every wanted term, or None."""
    best: int | None = None
    seen: dict[str, int] = {}
    for position, token in enumerate(tokens):
        if token in wanted:
            seen[token] = position
            if len(seen) == len(wanted):
                length = position - min(seen.values()) + 1
                best = length if best is None else min(best, length)
    return best


def strong_hits(
    query_tokens: Sequence[str],
    hits: Sequence[tuple[int, float]],
    fields: Sequence[Mapping[str, str]],
) -> set[int]:
    """The indexes of the strong hits (see `apply_floor`)."""
    wanted = {t for t in query_tokens if t not in GENERIC_TERMS}
    chore = 2 * len(wanted & CHORE_TERMS) > len(wanted)
    strong: set[int] = set()
    for index, _ in hits:
        tokens = {t for name in GATE_FIELDS for t in tokenize(fields[index].get(name, ""))}
        if wanted & tokens:
            anywhere = tokens | set(tokenize(fields[index].get("instructions", "")))
            if not chore or len(wanted & anywhere) >= 2:
                strong.add(index)
    return strong


def apply_floor(
    query_tokens: Sequence[str],
    hits: Sequence[tuple[int, float]],
    fields: Sequence[Mapping[str, str]],
) -> list[tuple[int, float]]:
    """The relevance floor (I12), applied to the hits of a retriever.

    A hit is strong when a non-generic query term is a whole token of its name or description;
    when more than half of the terms are `CHORE_TERMS`, it must also hold a second term in its
    instructions or there.
    When at least one hit is strong, every hit stays here, weaker ones ranked below (`find` then
    drops them once it has enough strong hits). When none is, a hit stays only if every non-generic
    query term occurs close together in its instructions (within `SPAN_SLACK` extra words), so
    scattered common words in a long text do not make an agent a match.
    """
    wanted = {t for t in query_tokens if t not in GENERIC_TERMS}
    if not wanted:
        return []
    if strong_hits(query_tokens, hits, fields):
        return list(hits)
    kept = []
    for index, score in hits:
        span = _span(tokenize(fields[index].get("instructions", "")), wanted)
        if span is not None and span <= len(wanted) + SPAN_SLACK:
            kept.append((index, score))
    return kept


EXPLAINED_FIELDS = ("name", "description", "instructions")


def explain(
    query_tokens: Sequence[str], fields: Mapping[str, str]
) -> list[tuple[str, tuple[str, ...]]]:
    """Per field, the query tokens that occur there as whole tokens, in query order.

    It uses `tokenize` and no stemming, so it agrees with what `Bm25Retriever` scores. A field
    with no match is left out.
    """
    wanted = list(dict.fromkeys(query_tokens))
    result = []
    for field in EXPLAINED_FIELDS:
        present = set(tokenize(fields.get(field, "")))
        found = tuple(t for t in wanted if t in present)
        if found:
            result.append((field, found))
    return result


class Retriever(Protocol):
    def search(self, query_tokens: Sequence[str], limit: int) -> list[tuple[int, float]]:
        """Return (document index, score) for documents with a score above 0, best first."""
        ...


class Bm25Retriever:
    """A weighted sum of one BM25 score per field (BM25F-lite)."""

    K1 = 1.2
    B = 0.75

    def __init__(
        self, documents: Sequence[Mapping[str, Sequence[str]]], weights: Mapping[str, float]
    ) -> None:
        self._weights = dict(weights)
        self._count = len(documents)
        self._frequencies = {
            field: [Counter(doc.get(field, ())) for doc in documents] for field in weights
        }
        self._lengths = {
            field: [sum(c.values()) for c in counters]
            for field, counters in self._frequencies.items()
        }
        self._average = {
            field: sum(lengths) / max(self._count, 1) for field, lengths in self._lengths.items()
        }
        self._document_frequency = {
            field: Counter(term for c in counters for term in c)
            for field, counters in self._frequencies.items()
        }

    def _field_score(self, field: str, index: int, term: str) -> float:
        frequency = self._frequencies[field][index][term]
        if frequency == 0:
            return 0.0
        average = self._average[field]
        containing = self._document_frequency[field][term]
        idf = math.log(1 + (self._count - containing + 0.5) / (containing + 0.5))
        norm = 1 - self.B + self.B * self._lengths[field][index] / average
        return idf * frequency * (self.K1 + 1) / (frequency + self.K1 * norm)

    def search(self, query_tokens: Sequence[str], limit: int) -> list[tuple[int, float]]:
        terms = list(dict.fromkeys(query_tokens))
        scored = []
        for index in range(self._count):
            score = sum(
                weight * self._field_score(field, index, term)
                for field, weight in self._weights.items()
                for term in terms
            )
            if score > 0:
                scored.append((index, score))
        scored.sort(key=lambda item: (-item[1], item[0]))
        return scored[:limit]
