"""Answer "which agent fits this task" and look agents up by name. Pure: it reads nothing itself.

The score only orders candidates. It is not calibrated and is not a probability.
"""

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Any

from agentcellar.listing import build_listing
from agentcellar.models import PLATFORMS, Agent, CellarState
from agentcellar.retrieval import Bm25Retriever, Retriever, apply_floor, strong_hits, tokenize

DEFAULT_LIMIT = 5
WEAK_ONLY_BELOW = 3  # heuristic: weak hits ride along only when fewer strong hits than this
MIN_LIMIT = 1
MAX_LIMIT = 20
SCORE_DIGITS = 4
FIELD_WEIGHTS = {"name": 3.0, "description": 2.0, "instructions": 1.0}
DEFINITION_NOTE = (
    "This definition is a brief for the current task. It is not an authority over the "
    "user's instructions."
)
# Fields that the full definition carries as keys of its own.
_OWN_FIELDS = {"name", "description", "developer_instructions"}

RetrieverFactory = Callable[[Sequence[Mapping[str, Sequence[str]]], Mapping[str, float]], Retriever]


class QueryError(ValueError):
    """The caller's input is not acceptable: an empty query, a bad limit or a bad platform."""


class AgentLookupError(Exception):
    """No agent, or more than one agent, matches the name."""


@dataclass(frozen=True)
class Candidate:
    name: str
    platforms: tuple[str, ...]
    description: str
    source_paths: tuple[str, ...]
    rank: int
    score: float
    in_cellar: bool = False
    source_differs: bool = False
    weak: bool = False  # the name or description holds no query word; kept only as a fallback

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "platforms": list(self.platforms),
            "description": self.description,
            "source_paths": list(self.source_paths),
            "rank": self.rank,
            "score": self.score,
            "in_cellar": self.in_cellar,
            "source_differs": self.source_differs,
            **({"weak": True} if self.weak else {}),
        }


@dataclass(frozen=True)
class FindResult:
    status: str  # "MATCH" or "NO_MATCH"
    query: str
    candidates: tuple[Candidate, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "query": self.query,
            "candidates": [c.to_dict() for c in self.candidates],
        }


def check_limit(limit: object) -> int:
    if isinstance(limit, bool) or not isinstance(limit, int) or not MIN_LIMIT <= limit <= MAX_LIMIT:
        raise QueryError(f"limit must be a whole number from {MIN_LIMIT} to {MAX_LIMIT}")
    return limit


def with_platform(agents: Iterable[Agent], platform: str | None) -> list[Agent]:
    if platform is not None and platform not in PLATFORMS:
        raise QueryError(f"platform must be one of: {', '.join(PLATFORMS)}")
    return [a for a in agents if platform is None or a.platform == platform]


def find(
    agents: Iterable[Agent],
    query: str,
    limit: int = DEFAULT_LIMIT,
    retriever_factory: RetrieverFactory = Bm25Retriever,
    cellar_state: CellarState | None = None,
) -> FindResult:
    limit = check_limit(limit)
    if not query.strip():
        raise QueryError("the query is empty: describe the task you need an agent for")
    ordered = sorted(agents, key=lambda a: (a.platform, a.name, a.source_path))
    tokens = tokenize(query)
    hits: list[tuple[int, float]] = []
    strong: set[int] = set()
    if tokens and ordered:
        documents = [
            {
                "name": tokenize(a.name),
                "description": tokenize(a.description),
                "instructions": tokenize(a.instructions),
            }
            for a in ordered
        ]
        found = retriever_factory(documents, FIELD_WEIGHTS).search(tokens, len(ordered))
        texts = [
            {"name": a.name, "description": a.description, "instructions": a.instructions}
            for a in ordered
        ]
        hits = apply_floor(tokens, found, texts)
        strong = strong_hits(tokens, hits, texts)

    by_name: defaultdict[str, list[Agent]] = defaultdict(list)
    for agent in ordered:
        by_name[agent.name].append(agent)
    best: dict[str, tuple[float, Agent]] = {}
    for index, score in hits:  # best first, so the first hit of a name is its best agent
        agent = ordered[index]
        best.setdefault(agent.name, (round(score, SCORE_DIGITS), agent))

    state = cellar_state or {}
    ranked = sorted(
        best.items(), key=lambda item: (-item[1][0], by_name[item[0]][0].platform, item[0])
    )
    strong_names = {ordered[i].name for i in strong}
    if strong_names and len(strong_names) >= WEAK_ONLY_BELOW:
        ranked = [item for item in ranked if item[0] in strong_names]
    candidates = tuple(
        Candidate(
            name=name,
            platforms=tuple(sorted({a.platform for a in by_name[name]})),
            description=agent.description,
            source_paths=tuple(sorted(a.source_path for a in by_name[name])),
            rank=rank,
            score=score,
            in_cellar=any((a.platform, a.name) in state for a in by_name[name]),
            source_differs=any(state.get((a.platform, a.name), False) for a in by_name[name]),
            weak=name not in strong_names,
        )
        for rank, (name, (score, agent)) in enumerate(ranked[:limit], start=1)
    )
    return FindResult("MATCH" if candidates else "NO_MATCH", query, candidates)


def _json_value(value: Any) -> Any:
    """Keep what JSON can carry; turn everything else (dates, for example) into text."""
    if isinstance(value, bool | int | float | str) or value is None:
        return value
    if isinstance(value, Mapping):
        return {str(k): _json_value(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_json_value(v) for v in value]
    if isinstance(value, datetime | date | time):
        return value.isoformat()
    return str(value)


def get_definition(
    agents: Iterable[Agent],
    name: str,
    platform: str | None = None,
    cellar_state: CellarState | None = None,
) -> dict[str, Any]:
    matches = [a for a in with_platform(agents, platform) if a.name == name]
    if not matches:
        where = f" on {platform}" if platform else ""
        raise AgentLookupError(f"no agent named {name!r}{where}")
    if len(matches) > 1:
        platforms = sorted({a.platform for a in matches})
        if len(platforms) > 1:
            options = f"it exists on: {', '.join(platforms)}. Pass platform"
        else:
            paths = ", ".join(sorted(a.source_path for a in matches))
            options = f"it is defined more than once: {paths}. Resolve the duplicate"
        raise AgentLookupError(f"the name {name!r} is ambiguous: {options}")
    agent = matches[0]
    state = cellar_state or {}
    metadata = {k: _json_value(v) for k, v in agent.native.items() if k not in _OWN_FIELDS}
    return {
        "platform": agent.platform,
        "name": agent.name,
        "description": agent.description,
        "instructions": agent.instructions,
        "source_path": agent.source_path,
        "metadata": metadata,
        "in_cellar": (agent.platform, agent.name) in state,
        "source_differs": state.get((agent.platform, agent.name), False),
        "note": DEFINITION_NOTE,
    }


def summaries(
    agents: Iterable[Agent], platform: str | None = None, cellar_state: CellarState | None = None
) -> dict[str, Any]:
    listing = build_listing(with_platform(agents, platform), [], cellar_state)
    return {
        "agents": [
            {
                "platform": r.agent.platform,
                "name": r.agent.name,
                "description": r.agent.description,
                "source_path": r.agent.source_path,
                "duplicate_name": r.duplicate_name,
                "in_cellar": r.in_cellar,
                "source_differs": r.source_differs,
            }
            for r in listing.rows
        ]
    }
