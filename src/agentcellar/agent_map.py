"""The map of agent files: scope, project and relation (ADR 0017). Pure grouping rules.

The disk is reached only through a `MapProbe`, so the rules run against a fake in the tests and
the real one lives in `map_fs.py`. Nothing here reads the environment or the current directory.
"""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import PurePath
from typing import Any, Literal, Protocol

from agentcellar.listing import agent_counts, count_text
from agentcellar.locations import NOT_READ, NOT_READ_TEXT, TOOL_NAMES
from agentcellar.models import PLATFORMS, Agent, Platform, Skipped
from agentcellar.replicate import printable

Scope = Literal["global", "project"]
Role = Literal["canonical", "worktree_copy"]
Relation = Literal["unique", "identical", "divergent"]


@dataclass(frozen=True)
class Folder:
    """A found `.claude/agents` or `.codex/agents` folder and the root the walk found it under."""

    platform: Platform
    path: str
    root: str


@dataclass(frozen=True)
class UserFolder:
    platform: Platform
    path: str
    variable: str | None  # the variable that chose it, None for the default


@dataclass(frozen=True)
class ProjectRef:
    id: str
    checkout: str  # the folder that holds the working tree (`.git`), or the folder itself
    linked: bool  # a linked worktree; False for the main one and for a folder with no git
    git: bool
    warning: str | None = None


class MapProbe(Protocol):
    """What the map needs from the disk. `path` is always a string."""

    def resolve(self, path: str) -> str: ...

    def agents(self, path: str, platform: Platform) -> tuple[list[Agent], list[Skipped]]: ...

    def project(self, folder: Folder) -> ProjectRef: ...


@dataclass(frozen=True)
class Occurrence:
    platform: Platform
    name: str
    path: str
    scope: Scope
    project: str | None
    role: Role
    relation: Relation
    worktree_only: bool
    content_hash: str


@dataclass(frozen=True)
class GlobalFolder:
    platform: Platform
    path: str
    variable: str | None
    count: int


@dataclass(frozen=True)
class Project:
    id: str
    git: bool
    canonical: str
    canonical_inferred: bool
    counts: tuple[tuple[Platform, int], ...]
    copies: tuple[str, ...]  # the other worktrees that hold agents
    # the agent folders of the canonical copy: platform, path, agents
    folders: tuple[tuple[Platform, str, int], ...] = ()


@dataclass(frozen=True)
class AgentMap:
    roots: tuple[str, ...]
    globals: tuple[GlobalFolder, ...]
    projects: tuple[Project, ...]
    occurrences: tuple[Occurrence, ...]
    warnings: tuple[str, ...]


@dataclass
class _Raw:
    agent: Agent
    scope: Scope
    project: str | None = None
    checkout: str | None = None
    role: Role = "canonical"
    folder: str = ""


def _skipped_warning(path: str, skipped: Sequence[Skipped]) -> str:
    count = len(skipped)
    return f"{path}: {count} file{'' if count == 1 else 's'} not read ({skipped[0].reason})"


def _canonical(checkouts: dict[str, bool]) -> tuple[str, bool]:
    """The canonical checkout and whether it was inferred (ADR 0017 D5)."""
    main = sorted(c for c, linked in checkouts.items() if not linked)
    if main:
        return main[0], False
    return sorted(checkouts)[0], True


def build_map(
    roots: Sequence[str],
    folders: Sequence[Folder],
    user_folders: Sequence[UserFolder],
    probe: MapProbe,
    warnings: Sequence[str] = (),
) -> AgentMap:
    notes = list(warnings)
    users = {(u.platform, probe.resolve(u.path)): u for u in user_folders}
    project_folders: dict[tuple[Platform, str], Folder] = {}
    for folder in folders:
        key = (folder.platform, probe.resolve(folder.path))
        if key not in users:
            project_folders.setdefault(key, folder)

    raws: list[_Raw] = []
    global_list: list[GlobalFolder] = []
    for (platform, path), user in sorted(users.items()):
        found, skipped = probe.agents(path, platform)
        if skipped and not found:
            notes.append(_skipped_warning(path, skipped))
        global_list.append(GlobalFolder(platform, path, user.variable, len(found)))
        raws += [_Raw(agent, "global", folder=path) for agent in found]

    refs: dict[str, ProjectRef] = {}
    for (platform, path), folder in sorted(project_folders.items()):
        found, skipped = probe.agents(path, platform)
        if skipped and not found:
            notes.append(_skipped_warning(path, skipped))
        if not found:
            continue
        holder = str(PurePath(folder.path).parent.parent)
        if holder not in refs:
            refs[holder] = probe.project(folder)
            if refs[holder].warning:
                notes.append(str(refs[holder].warning))
        ref = refs[holder]
        raws += [_Raw(agent, "project", ref.id, ref.checkout, folder=path) for agent in found]

    projects = _assign_roles(raws, refs)
    return AgentMap(
        tuple(roots),
        tuple(global_list),
        tuple(projects),
        tuple(_relations(raws)),
        tuple(notes),
    )


def _assign_roles(raws: list[_Raw], refs: dict[str, ProjectRef]) -> list[Project]:
    linked = {ref.checkout: ref.linked for ref in refs.values()}
    by_project: dict[str, dict[str, bool]] = defaultdict(dict)
    git: dict[str, bool] = {}
    for ref in refs.values():
        git[ref.id] = ref.git
    for raw in raws:
        if raw.project is not None and raw.checkout is not None:
            by_project[raw.project][raw.checkout] = linked[raw.checkout]
    projects: list[Project] = []
    for pid, checkouts in sorted(by_project.items()):
        canonical, inferred = _canonical(checkouts)
        for raw in raws:
            if raw.project == pid and raw.checkout != canonical:
                raw.role = "worktree_copy"
        counts = tuple(
            (
                platform,
                sum(
                    1
                    for r in raws
                    if r.project == pid and r.role == "canonical" and r.agent.platform == platform
                ),
            )
            for platform in PLATFORMS
        )
        copies = tuple(sorted(c for c in checkouts if c != canonical))
        held: dict[tuple[Platform, str], int] = defaultdict(int)
        for raw in raws:
            if raw.project == pid and raw.role == "canonical":
                held[(raw.agent.platform, raw.folder)] += 1
        folders = tuple((platform, path, n) for (platform, path), n in sorted(held.items()))
        projects.append(Project(pid, git[pid], canonical, inferred, counts, copies, folders))
    return sorted(projects, key=lambda p: p.canonical)


def _relations(raws: list[_Raw]) -> list[Occurrence]:
    groups: dict[tuple[str, str], set[str]] = defaultdict(set)
    sizes: dict[tuple[str, str], int] = defaultdict(int)
    canonical_hashes: dict[tuple[str, str, str], set[str]] = defaultdict(set)
    for raw in raws:
        key = (raw.agent.platform, raw.agent.name)
        if raw.role == "canonical":
            groups[key].add(raw.agent.content_hash)
            sizes[key] += 1
            if raw.project is not None:
                canonical_hashes[(raw.project, *key)].add(raw.agent.content_hash)
    result: list[Occurrence] = []
    for raw in raws:
        agent = raw.agent
        key = (agent.platform, agent.name)
        only = False
        if raw.role == "canonical":
            hashes = groups[key]
            relation: Relation = (
                "divergent" if len(hashes) > 1 else "identical" if sizes[key] > 1 else "unique"
            )
        else:
            assert raw.project is not None
            theirs = canonical_hashes.get((raw.project, *key))
            if not theirs:
                relation, only = "unique", True
            else:
                relation = "identical" if agent.content_hash in theirs else "divergent"
        result.append(
            Occurrence(
                agent.platform,
                agent.name,
                agent.source_path,
                raw.scope,
                raw.project,
                raw.role,
                relation,
                only,
                agent.content_hash,
            )
        )
    return sorted(result, key=lambda o: (o.platform, o.name, o.path))


# -- what the web Map page shows (ADR 0018) -----------------------------------------------------


@dataclass(frozen=True)
class MapCounts:
    global_agents: int
    project_agents: int
    projects: int
    identical_groups: int
    divergent_groups: int


@dataclass(frozen=True)
class ProjectAgent:
    platform: Platform
    name: str
    path: str
    badge: str
    other: Occurrence | None  # the copy a `differs from` badge names


@dataclass(frozen=True)
class Candidate:
    platform: Platform
    name: str
    projects: int


def project_name(project: Project) -> str:
    return PurePath(project.canonical).name or project.canonical


def map_counts(found: AgentMap) -> MapCounts:
    return MapCounts(
        sum(o.scope == "global" for o in found.occurrences),
        sum(o.scope == "project" and o.role == "canonical" for o in found.occurrences),
        len(found.projects),
        len(_groups(found, "identical")),
        len(_groups(found, "divergent")),
    )


def _by_key(found: AgentMap) -> dict[tuple[Platform, str], list[Occurrence]]:
    members: dict[tuple[Platform, str], list[Occurrence]] = defaultdict(list)
    for o in found.occurrences:
        if o.role == "canonical":
            members[(o.platform, o.name)].append(o)
    return members


def project_agents(found: AgentMap, project: Project) -> list[ProjectAgent]:
    """The canonical copies of one project, each with its first applicable badge (ADR 0018 D3)."""
    members = _by_key(found)
    order = {p.id: i for i, p in enumerate(found.projects)}
    names = {p.id: project_name(p) for p in found.projects}
    result: list[ProjectAgent] = []
    for o in found.occurrences:
        if o.role != "canonical" or o.project != project.id:
            continue
        same = members[(o.platform, o.name)]
        other = sorted(
            (m for m in same if m.content_hash != o.content_hash),
            key=lambda m: (m.scope != "global", order.get(m.project or "", 0)),
        )
        holders = {m.project for m in same if m.content_hash == o.content_hash and m.project}
        if any(m.scope == "global" and m.content_hash == o.content_hash for m in same):
            badge = "identical to global"
        elif o.relation == "unique":
            badge = "only here"
        elif len(holders) > 1:
            badge = f"identical in {len(holders)} projects"
        elif other:
            first = other[0]
            badge = "differs from " + ("global" if first.project is None else names[first.project])
        else:
            badge = "only here"
        shows = other[0] if badge.startswith("differs") else None
        result.append(ProjectAgent(o.platform, o.name, o.path, badge, shows))
    return result


def worktree_folds(found: AgentMap) -> dict[str, str]:
    """Path of each identical worktree copy -> path of the canonical copy of the same agent in the
    same project, so a page can count the agent once. A copy that differs, or that has no canonical
    copy, is not folded: it is a different file the user should see."""
    canonical = {
        (o.project, o.platform, o.name): o.path
        for o in found.occurrences
        if o.role == "canonical" and o.project is not None
    }
    return {
        o.path: canonical[key]
        for o in found.occurrences
        if o.role == "worktree_copy"
        and o.relation == "identical"
        and (key := (o.project, o.platform, o.name)) in canonical
    }


def candidates(found: AgentMap) -> list[Candidate]:
    """Names with the same file in two or more projects and no global copy (ADR 0018 D4)."""
    result: list[Candidate] = []
    for (platform, name), same in sorted(_by_key(found).items()):
        if any(m.scope == "global" for m in same):
            continue
        counts: dict[str, set[str | None]] = defaultdict(set)
        for m in same:
            counts[m.content_hash].add(m.project)
        best = max(len(p) for p in counts.values())
        if best > 1:
            result.append(Candidate(platform, name, best))
    return result


# -- text and data of `scan` ------------------------------------------------------------------


def _safe(text: str) -> str:
    """A path can hold bytes that are not UTF-8; show them as an escape instead of failing."""
    try:
        raw = text.encode("utf-8", "surrogateescape")  # a non-UTF-8 byte comes back as itself
    except UnicodeEncodeError:
        raw = text.encode("utf-8", "backslashreplace")
    return raw.decode("utf-8", "backslashreplace")


def shown(text: str) -> str:
    return printable(_safe(text))


def _agents(count: int) -> str:
    return f"{count} agent" + ("" if count == 1 else "s")


def _global_label(entry: GlobalFolder) -> str:
    if entry.variable is None:
        return ""
    return f" ({entry.variable}" + (", inferred)" if entry.platform == "claude" else ")")


def _groups(found: AgentMap, relation: Relation) -> list[tuple[Platform, str, list[Occurrence]]]:
    members: dict[tuple[Platform, str], list[Occurrence]] = defaultdict(list)
    for o in found.occurrences:
        if o.role == "canonical" and o.relation == relation:
            members[(o.platform, o.name)].append(o)
    return [(p, n, occ) for (p, n), occ in sorted(members.items())]


def _worktree_lines(found: AgentMap, only: bool) -> list[Occurrence]:
    return [
        o
        for o in found.occurrences
        if o.role == "worktree_copy" and (o.worktree_only if only else o.relation == "divergent")
    ]


def worktree_copy_count(found: AgentMap) -> int:
    return sum(o.role == "worktree_copy" for o in found.occurrences)


def found_text(found: AgentMap) -> str:
    """Every agent file found, in the one way agent counts are written."""
    return count_text(*agent_counts((o.platform, o.name) for o in found.occurrences))


def scan_summary(found: AgentMap, list_warnings: bool = False) -> str:
    """The numbers first: what was found, how many agents sit in more than one place."""
    projects = len(found.projects)
    globals_ = sum(o.scope == "global" for o in found.occurrences)
    roots = len(found.roots)
    lines = [
        "Summary",
        f"  {roots} root{'' if roots == 1 else 's'}, {projects} "
        f"project{'' if projects == 1 else 's'}, "
        f"{globals_} global agent{'' if globals_ == 1 else 's'}",
        f"  found: {found_text(found)}",
        f"  agents with identical copies: {len(_groups(found, 'identical'))}, "
        f"with divergent copies: {len(_groups(found, 'divergent'))}, "
        f"only in a worktree: {len(_worktree_lines(found, True))}",
    ]
    if list_warnings:
        lines += [f"  warning: {shown(w)}" for w in found.warnings]
    elif found.warnings:
        count = len(found.warnings)
        lines.append(f"  {count} warning{'' if count == 1 else 's'}: see Warnings below")
    return "\n".join(lines) + "\n"


GLOSS = {
    "worktree only": "the agent is in a linked worktree but not in the main checkout",
    "worktree copy differs": "a linked worktree holds a changed copy of a main-checkout agent",
    "canonical inferred": "no main checkout was found, so the first worktree by path stands in",
}


def _short(path: str, found: AgentMap) -> str:
    """A path in a user folder, which `Global` printed in full once, is shown relative to it."""
    for g in found.globals:
        if PurePath(path).is_relative_to(g.path):
            return f"[{TOOL_NAMES[g.platform]} user folder]/{PurePath(path).relative_to(g.path)}"
    return path


def _grouped(occurrences: Sequence[Occurrence]) -> list[tuple[Platform, str, list[Occurrence]]]:
    members: dict[tuple[Platform, str], list[Occurrence]] = defaultdict(list)
    for o in occurrences:
        members[(o.platform, o.name)].append(o)
    return [(p, n, occ) for (p, n), occ in sorted(members.items())]


def scan_text(found: AgentMap, max_projects: int | None = None, verbose: bool = False) -> str:
    lines = [scan_summary(found).rstrip("\n"), "Roots"] + [f"  {shown(r)}" for r in found.roots]
    lines.append("Global")
    for g in found.globals:
        lines.append(
            f"  {TOOL_NAMES[g.platform]} {shown(g.path)}{_global_label(g)}: {_agents(g.count)}"
        )
    if not found.globals:
        lines.append("  none")
    lines.append("Projects")
    for p in found.projects[:max_projects]:
        counts = ", ".join(f"{platform} {n}" for platform, n in p.counts)
        extra = " (canonical inferred)" if p.canonical_inferred else ""
        lines.append(f"  {shown(p.canonical)}{extra}: {counts}, worktree copies {len(p.copies)}")
    if max_projects is not None and len(found.projects) > max_projects:
        lines.append(f"  and {len(found.projects) - max_projects} more")
    if not found.projects:
        lines.append("  none")
    lines.append("Relations")
    empty = True
    words: list[str] = (
        ["canonical inferred"] if any(p.canonical_inferred for p in found.projects) else []
    )
    kinds: tuple[Relation, ...] = ("identical", "divergent")
    for relation in kinds:
        for platform, name, members in _groups(found, relation):
            empty = False
            lines.append(f"  {relation}: {platform} {shown(name)} ({len(members)} copies)")
            if verbose:
                for o in members:
                    suffix = f" sha256:{o.content_hash[:12]}" if relation == "divergent" else ""
                    lines.append(f"    {shown(_short(o.path, found))}{suffix}")
    for only, word in ((False, "worktree copy differs"), (True, "worktree only")):
        for platform, name, members in _grouped(_worktree_lines(found, only)):
            empty = False
            count = len(members)
            if only:
                what = f"worktree only ({count} cop{'y' if count == 1 else 'ies'})"
            else:
                what = f"{count} worktree cop{'y differs' if count == 1 else 'ies differ'}"
            lines.append(f"  {platform} {shown(name)}: {what}")
            if word not in words:
                words.append(word)
            if verbose:
                lines += [f"    {shown(o.path)}" for o in members]
    if empty:
        lines.append("  none")
    if not verbose and not empty:
        lines.append("  (paths: add --verbose)")
    lines += [f"  {word}: {GLOSS[word]}" for word in words]
    lines.append("Warnings")
    lines += [f"  {shown(w)}" for w in found.warnings] or ["  none"]
    lines.append(NOT_READ_TEXT)
    return "\n".join(lines) + "\n"


def scan_data(found: AgentMap) -> dict[str, Any]:
    def member(o: Occurrence, with_hash: bool) -> dict[str, Any]:
        project = None if o.project is None else _safe(o.project)
        entry: dict[str, Any] = {"path": _safe(o.path), "scope": o.scope, "project": project}
        if with_hash:
            entry["sha256"] = o.content_hash
        return entry

    def group(relation: Relation) -> list[dict[str, Any]]:
        return [
            {
                "platform": p,
                "name": _safe(n),
                "copies": [member(o, relation == "divergent") for o in members],
            }
            for p, n, members in _groups(found, relation)
        ]

    def copy(o: Occurrence) -> dict[str, Any]:
        return {"platform": o.platform, "name": _safe(o.name), "path": _safe(o.path)}

    return {
        "roots": [_safe(r) for r in found.roots],
        "global": [
            {
                "platform": g.platform,
                "path": _safe(g.path),
                "variable": g.variable,
                "inferred": g.variable is not None and g.platform == "claude",
                "count": g.count,
            }
            for g in found.globals
        ],
        "projects": [
            {
                "id": _safe(p.id),
                "git": p.git,
                "canonical": _safe(p.canonical),
                "canonical_inferred": p.canonical_inferred,
                "counts": dict(p.counts),
                "worktree_copies": [_safe(c) for c in p.copies],
            }
            for p in found.projects
        ],
        "relations": {
            "identical": group("identical"),
            "divergent": group("divergent"),
            "worktree_divergent": [copy(o) for o in _worktree_lines(found, False)],
            "worktree_only": [copy(o) for o in _worktree_lines(found, True)],
        },
        "warnings": [_safe(w) for w in found.warnings],
        "not_read": list(NOT_READ),
    }
