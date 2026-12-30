"""Order agents, flag duplicate names and count them. Pure: it reads nothing itself."""

from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import PurePath

from agentcellar.models import PLATFORMS, VERIFIED, Agent, CellarState, Skipped

USED = "used by Claude Code"
USED_CODEX = "used by Codex"
LOADS_ONE = "Claude Code loads only one"
CODEX_UNDOCUMENTED = "duplicate name (which one loads: inferred)"
CODEX_INFERRED = "(inferred)"


@dataclass(frozen=True)
class Row:
    agent: Agent
    duplicate_name: bool
    in_cellar: bool = False
    source_differs: bool = False
    notes: tuple[str, ...] = ()  # which copy a tool loads, and what is not known (ADR 0014)


@dataclass(frozen=True)
class Listing:
    rows: tuple[Row, ...]
    skipped: tuple[Skipped, ...]


def _folder_of(agent: Agent, folders: Sequence[str]) -> int | None:
    """The rank of the most specific Claude folder that holds the agent's file."""
    held = [i for i, f in enumerate(folders) if PurePath(agent.source_path).is_relative_to(f)]
    return max(held, key=lambda i: len(folders[i])) if held else None


def _source_of(agent: Agent, sources: Sequence[str]) -> str | None:
    held = [s for s in sources if PurePath(agent.source_path).is_relative_to(s)]
    return max(held, key=len) if held else None


def _codex_status(winner: int, others: Iterable[int], projects: int) -> str:
    """Project over personal was tested; the order among project folders was not (ADR 0015 D10)."""
    proven = winner < projects and all(rank >= projects for rank in others)
    return f", {VERIFIED}" if proven else f" {CODEX_INFERRED}"


def _codex_notes(
    copies: list[tuple[int, Agent]],
    folders: Sequence[str],
    projects: int,
    notes: dict[str, list[str]],
) -> None:
    best = min(rank for rank, _ in copies)
    winners = sorted(a.source_path for rank, a in copies if rank == best)
    others = [rank for rank, _ in copies if rank != best]
    for rank, agent in copies:
        same_folder = [a for r, a in copies if r == rank]
        if len(same_folder) > 1:
            notes[agent.source_path].append(CODEX_UNDOCUMENTED)
        if len(copies) == len(same_folder):
            continue
        if rank == best:
            notes[agent.source_path].append(USED_CODEX + _codex_status(best, others, projects))
        else:
            where = winners[0] if len(winners) == 1 else folders[best]
            status = _codex_status(best, [rank], projects)
            notes[agent.source_path].append(f"shadowed by {where}{status}")


def copy_notes(
    agents: Iterable[Agent],
    claude_folders: Sequence[str],
    claude_sources: Sequence[str] = (),
    codex_projects: Sequence[str] = (),
    codex_user: Sequence[str] = (),
) -> dict[str, tuple[str, ...]]:
    """Notes per source path. `claude_folders` is in the order Claude Code prefers them.

    Claude: among copies with the same name in different folders of the model, the first folder
    wins and the others are `shadowed by <path>`; two copies in one folder are both warned about.
    A registered Claude source outside the model claims no winner, but the same name twice inside
    it still gets the "loads only one" warning, because that is a property of the tree.
    Codex: the same, with the project folders nearest first, then the personal folder. Project
    over personal is verified; the order among project folders is inferred (ADR 0015 D10).
    """
    notes: dict[str, list[str]] = defaultdict(list)
    by_name: defaultdict[str, list[tuple[int, Agent]]] = defaultdict(list)
    codex_folders = [*codex_projects, *codex_user]
    codex: defaultdict[str, list[Agent]] = defaultdict(list)
    codex_model: defaultdict[str, list[tuple[int, Agent]]] = defaultdict(list)
    outside: defaultdict[tuple[str, str], list[Agent]] = defaultdict(list)
    for agent in agents:
        if agent.platform == "codex":
            if (rank := _folder_of(agent, codex_folders)) is not None:
                codex_model[agent.name].append((rank, agent))
            else:
                codex[agent.name].append(agent)
        elif (rank := _folder_of(agent, claude_folders)) is not None:
            by_name[agent.name].append((rank, agent))
        elif (root := _source_of(agent, claude_sources)) is not None:
            outside[(root, agent.name)].append(agent)
    for twins in outside.values():
        if len(twins) > 1:
            for agent in twins:
                notes[agent.source_path].append(LOADS_ONE)
    for copies in by_name.values():
        best = min(rank for rank, _ in copies)
        winners = sorted(a.source_path for rank, a in copies if rank == best)
        for rank, agent in copies:
            same_folder = [a for r, a in copies if r == rank]
            if len(same_folder) > 1:
                notes[agent.source_path].append(LOADS_ONE)
            if len(copies) == len(same_folder):
                continue
            if rank == best:
                notes[agent.source_path].append(USED)
            else:
                where = winners[0] if len(winners) == 1 else claude_folders[best]
                notes[agent.source_path].append(f"shadowed by {where}")
    for model_copies in codex_model.values():
        _codex_notes(model_copies, codex_folders, len(codex_projects), notes)
    for twins in codex.values():
        if len(twins) > 1:
            for agent in twins:
                notes[agent.source_path].append(CODEX_UNDOCUMENTED)
    return {path: tuple(found) for path, found in notes.items()}


def build_listing(
    agents: Iterable[Agent],
    skipped: Iterable[Skipped],
    cellar_state: CellarState | None = None,
    claude_folders: Sequence[str] = (),
    claude_sources: Sequence[str] = (),
    codex_projects: Sequence[str] = (),
    codex_user: Sequence[str] = (),
) -> Listing:
    ordered = sorted(agents, key=lambda a: (a.platform, a.name, a.source_path))
    names = Counter(a.name for a in ordered)
    state = cellar_state or {}
    notes = copy_notes(ordered, claude_folders, claude_sources, codex_projects, codex_user)
    rows = tuple(
        Row(
            a,
            names[a.name] > 1,
            (a.platform, a.name) in state,
            state.get((a.platform, a.name), False),
            notes.get(a.source_path, ()),
        )
        for a in ordered
    )
    return Listing(rows, tuple(skipped))


def count_text(agents: int, files: int) -> str:
    """The one way a count of agents is written: distinct agents, then files when they differ."""
    text = f"{agents} agent" if agents == 1 else f"{agents} agents"
    if agents == files:
        return text
    return f"{text} ({files} file{'' if files == 1 else 's'})"


def agent_counts(keys: Iterable[tuple[str, str]]) -> tuple[int, int]:
    """Distinct agents and files, from one `(platform, name)` per file."""
    found = list(keys)
    return len(set(found)), len(found)


def summary_counts(listing: Listing) -> dict[str, int]:
    per_platform = Counter(row.agent.platform for row in listing.rows)
    counts: dict[str, int] = {platform: per_platform[platform] for platform in PLATFORMS}
    counts["skipped"] = len(listing.skipped)
    return counts


def copy_marks(paths: Iterable[str], notes: dict[str, tuple[str, ...]]) -> list[str]:
    """`path: note` for each source copy that has notes, so a row with several copies says which."""
    return [f"{path}: {note}" for path in paths for note in notes.get(path, ())]
