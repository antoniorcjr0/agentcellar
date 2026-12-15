"""Order agents, flag duplicate names and count them. Pure: it reads nothing itself."""

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass

from agentcellar.models import PLATFORMS, Agent, Skipped, CellarState


@dataclass(frozen=True)
class Row:
    agent: Agent
    duplicate_name: bool
    in_cellar: bool = False
    source_differs: bool = False


@dataclass(frozen=True)
class Listing:
    rows: tuple[Row, ...]
    skipped: tuple[Skipped, ...]


def build_listing(
    agents: Iterable[Agent], skipped: Iterable[Skipped], cellar_state: CellarState | None = None
) -> Listing:
    ordered = sorted(agents, key=lambda a: (a.platform, a.name, a.source_path))
    names = Counter(a.name for a in ordered)
    state = cellar_state or {}
    rows = tuple(
        Row(
            a,
            names[a.name] > 1,
            (a.platform, a.name) in state,
            state.get((a.platform, a.name), False),
        )
        for a in ordered
    )
    return Listing(rows, tuple(skipped))


def summary_counts(listing: Listing) -> dict[str, int]:
    per_platform = Counter(row.agent.platform for row in listing.rows)
    counts: dict[str, int] = {platform: per_platform[platform] for platform in PLATFORMS}
    counts["skipped"] = len(listing.skipped)
    return counts
