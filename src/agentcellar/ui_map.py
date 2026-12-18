"""The Map page and the scope of an agent (ADR 0018). Read only.

The map is built from the registered folders and the two user folders. The page never walks the
disk for other folders: that is `agentcellar scan`.
"""

import os
import shlex
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path, PurePath
from urllib.parse import urlencode

from agentcellar.agent_map import (
    AgentMap,
    Folder,
    Occurrence,
    Project,
    build_map,
    candidates,
    map_counts,
    project_agents,
    project_name,
    shown,
    worktree_folds,
)
from agentcellar.listing import copy_notes
from agentcellar.locations import TOOL_FOLDERS, TOOL_NAMES, claude_order, codex_order
from agentcellar.map_fs import FsMapProbe, user_folders
from agentcellar.models import PLATFORMS, Agent, Platform
from agentcellar.sources import Source
from agentcellar.ui_html import (
    Html,
    Page,
    agent_url,
    badge,
    code,
    element,
    join,
    level_mark,
    link,
    mark,
    page,
    short,
    table,
    void,
)
from agentcellar.ui_pages import (
    MAX_QUERY,
    Levels,
    Query,
    View,
    claude_sources,
    empty_state,
    keeps,
    level_legend,
    note_mark,
    problems_section,
    search_form,
    search_results,
    select,
    sources_section,
)

PROMOTE_AVAILABLE = True  # `agentcellar promote` exists (ADR 0018 D4, ADR 0019)
RELATION_WORDS = {"unique": "only copy", "identical": "identical", "divergent": "divergent"}


def _placed(source: Source) -> bool:
    """Whether the map can place the folder: it is `.claude/agents` or `.codex/agents`."""
    path = Path(source.path)
    return path.name == "agents" and path.parent.name == TOOL_FOLDERS[source.platform]


def map_of(view: View) -> tuple[AgentMap, int]:
    """The map of the registered folders, and how many registered folders it cannot place."""
    folders: list[Folder] = []
    ignored = 0
    for source, _ in view.registered:
        path = Path(source.path)
        if _placed(source):
            # the root is the project folder itself, so git is read there and never above it
            folders.append(Folder(source.platform, str(path), str(path.parent.parent)))
        else:
            ignored += 1
    users = user_folders(os.environ, str(Path.home()))
    return build_map([], folders, users, FsMapProbe()), ignored


def _registered(view: View) -> set[tuple[str, str]]:
    return {(a.platform, a.name) for a in view.loaded}


def _name(view: View, platform: str, name: str, cellared: bool = False) -> Html:
    """Link a name the page can open; `cellared` also links a name only in the cellar (`/` only)."""
    if (platform, name) in _registered(view) or (
        cellared and (platform, name) in view.resolution.state
    ):
        return link(agent_url(platform, name), shown(name))
    return element("span", shown(name))


def _kept(query: Query, platform: str, *texts: str) -> bool:
    if query.platform and platform != query.platform:
        return False
    needle = query.q.casefold()
    return not needle or any(needle in t.casefold() for t in texts)


def _filter_form(query: Query) -> Html:
    def target(platform: str) -> str:
        params = {k: v for k, v in (("platform", platform), ("q", query.q)) if v}
        return "/map" + (f"?{urlencode(params)}" if params else "")

    links = [
        link(target(value), text) if value != query.platform else element("strong", text)
        for value, text in (("", "All"), ("claude", "Claude"), ("codex", "Codex"))
    ]
    form = element(
        "form",
        element(
            "label",
            "Filter by name or project",
            void("input", type="search", name="q", value=query.q, maxlength=MAX_QUERY),
        ),
        select(
            "platform",
            "Platform",
            (("", "any"), ("claude", "Claude"), ("codex", "Codex")),
            query.platform,
        ),
        void("input", type="submit", value="Show"),
        link("/map", "Clear"),
        method="get",
        action="/map",
        cls="search",
    )
    return join([form, element("p", "Platform: ", *_spaced(links))])


def _spaced(items: list[Html]) -> list[Html]:
    return [part for i, item in enumerate(items) for part in ([Html(" ")] if i else []) + [item]]


def _global_band(view: View, found: AgentMap, query: Query, levels: Levels | None) -> Html:
    sections: list[Html] = []
    for platform in PLATFORMS:
        if query.platform and platform != query.platform:
            continue
        folders = [g for g in found.globals if g.platform == platform]
        paths = {
            o.name: o.path
            for o in sorted(found.occurrences, key=lambda o: o.path, reverse=True)
            if o.scope == "global" and o.platform == platform
        }
        items = [
            element("li", _name(view, platform, n), *_level(levels, platform, paths[n]))
            for n in sorted(paths)
            if _kept(query, platform, n)
        ]
        sections.append(
            element(
                "section",
                element("h3", TOOL_NAMES[platform], " ", badge(platform)),
                *[element("p", code(shown(g.path)), f" ({g.count})") for g in folders],
                element("ul", *items) if items else element("p", "No agents.", cls="muted"),
            )
        )
    return join([element("h2", "Global"), element("div", *sections, cls="compare")])


def _level(levels: Levels | None, platform: str, path: str) -> list[Html]:
    level = levels.by_path.get((platform, path)) if levels else None
    if not levels or not level:
        return []
    return [Html(" "), level_mark(level, levels.last_by_path.get((platform, path), ""))]


def _badge(view: View, platform: str, text: str, other: Occurrence | None, extra: str = "") -> Html:
    kind = {"identical to global": "ok", "only here": "none", "differs": "warn"}.get(
        text.split(" from")[0], "info"
    )
    if other is None:
        return mark(text + extra, kind)
    where = text.removeprefix("differs from ")
    return element(
        "span",
        "differs from ",
        link(agent_url(platform, other.name), shown(where))
        if (platform, other.name) in _registered(view)
        else shown(where),
        extra,
        cls=f"mark {kind} wrap",
    )


def _project_block(
    view: View, found: AgentMap, project: Project, query: Query, levels: Levels | None
) -> Html | None:
    name = project_name(project)
    rows = [a for a in project_agents(found, project) if _kept(query, a.platform, a.name, name)]
    if not rows:
        return None
    counts = ", ".join(f"{n} {platform}" for platform, n in project.counts if n)
    copies = f", {len(project.copies)} other worktree(s)" if project.copies else ""
    items = [
        element(
            "li",
            _name(view, a.platform, a.name),
            " ",
            badge(a.platform),
            " ",
            _badge(view, a.platform, a.badge, a.other),
            *_level(levels, a.platform, a.path),
        )
        for a in rows
    ]
    return element(
        "details",
        element("summary", shown(name), f" ({counts or 'no agents'}{copies})"),
        element("p", code(shown(project.canonical)), cls="muted"),
        element("ul", *items),
        **({"open": "open"} if query.q else {}),
    )


def _candidates(view: View, found: AgentMap, query: Query) -> Html:
    rows: list[list[object]] = [
        [
            _name(view, c.platform, c.name),
            badge(c.platform),
            c.projects,
            code(f"agentcellar promote {shlex.quote(shown(c.name))}"),
        ]
        for c in candidates(found)
        if _kept(query, c.platform, c.name)
    ]
    parts = [
        element("h2", "Candidates to make global"),
        element("p", "The same file in two or more projects and no global copy.", cls="muted"),
    ]
    if not PROMOTE_AVAILABLE:
        parts.append(element("p", "The promote command is coming soon.", cls="warning"))
    if not rows:
        return join([*parts, element("p", "None.")])
    return join([*parts, table(("Name", "Platform", "Projects", "Command to copy"), rows)])


def map_page(view: View, query: Query, levels: Levels | None = None) -> Page:
    found, ignored = map_of(view)
    counts = map_counts(found)
    notes = [
        element(
            "p",
            "Only registered folders and your user folders appear here. A folder that is not "
            "registered is not shown: run ",
            code("agentcellar scan"),
            " to see it and ",
            code("agentcellar init"),
            " to register it.",
            cls="muted",
        )
    ]
    if ignored:
        notes.append(
            element(
                "p",
                f"{ignored} registered folder(s) are not the agents folder of a Claude or Codex "
                "project and are not on the map.",
                cls="muted",
            )
        )
    notes += [element("p", shown(w), cls="warning") for w in found.warnings]
    blocks = [_project_block(view, found, p, query, levels) for p in found.projects]
    shown_blocks = [b for b in blocks if b is not None]
    projects = (
        element("ul", *[element("li", b) for b in shown_blocks])
        if shown_blocks
        else element("p", "No project agents match." if found.projects else "No projects found.")
    )
    return page(
        "Map",
        "/map",
        element("h1", "Map"),
        element(
            "p",
            f"{counts.global_agents} global agents, {counts.project_agents} project agents in "
            f"{counts.projects} projects; {counts.identical_groups} identical groups, "
            f"{counts.divergent_groups} divergent groups",
            cls="counts",
        ),
        *notes,
        _filter_form(query),
        _global_band(view, found, query, levels),
        join([element("h2", "Projects"), projects]),
        level_legend(levels),
        _candidates(view, found, query),
    )


def scope_section(view: View, platform: str, name: str) -> Html:
    """Where the copies of one agent live: global, or which project, and how they compare."""
    found, _ = map_of(view)
    copies = [o for o in found.occurrences if (o.platform, o.name) == (platform, name)]
    names = {p.id: project_name(p) for p in found.projects}
    if not copies:
        return join(
            [
                element("h2", "Scope"),
                element(
                    "p",
                    "Not on the map: no copy is in the agents folder of a registered project "
                    "or in your user folder.",
                ),
            ]
        )
    homes = sorted({"global" if o.project is None else names[o.project] for o in copies})
    rows: list[list[object]] = [
        [
            shown(o.path),
            o.scope,
            "" if o.project is None else shown(names[o.project]),
            "worktree copy" if o.role == "worktree_copy" else "main copy",
            "only in this worktree" if o.worktree_only else RELATION_WORDS[o.relation],
        ]
        for o in copies
    ]
    return join(
        [
            element("h2", "Scope"),
            element("p", "Found in: " + ", ".join(shown(h) for h in homes) + "."),
            table(("Path", "Scope", "Project", "Copy", "Compared with the others"), rows),
        ]
    )


# -- the Agents page, grouped by scope (ADR 0025) ---------------------------------------------


@dataclass(frozen=True)
class _Row:
    platform: Platform
    name: str
    path: str
    scope: str  # "global", "project", or "" for a block that has no scope
    note: Html | None = None
    folded: tuple[str, ...] = ()  # identical worktree copies, shown inside this row
    show_path: bool = False


@dataclass(frozen=True)
class _Look:
    """What a row needs besides the map: descriptions, cellar state, notes and levels."""

    view: View
    levels: Levels | None
    by_path: dict[tuple[str, str], Agent]
    by_name: dict[tuple[str, str], Agent]
    notes: dict[str, tuple[str, ...]]


def _look(view: View, levels: Levels | None) -> _Look:
    notes = copy_notes(
        view.loaded,
        claude_order(view.locations),
        claude_sources(view),
        *codex_order(view.locations),
    )
    by_name: dict[tuple[str, str], Agent] = {
        (e.platform, e.name): e.agent for e in view.entries if e.agent and not e.damaged
    }
    by_name.update({(a.platform, a.name): a for a in view.resolution.agents})
    return _Look(
        view, levels, {(a.platform, a.source_path): a for a in view.loaded}, by_name, notes
    )


def _scope_badge(scope: str) -> Html:
    return element("span", scope, cls=f"badge {scope}")


def _level_cell(look: _Look, row: _Row) -> Html:
    levels = look.levels
    if levels is None:
        return Html("")
    key = (row.platform, row.path)
    if key in levels.by_path:
        return level_mark(levels.by_path[key], levels.last_by_path.get(key, ""))
    level = levels.by_name.get((row.platform, row.name))
    if level is None:
        return Html("")
    return level_mark(level, levels.last_by_name.get((row.platform, row.name), ""))


def _agent_table(look: _Look, rows: list[_Row]) -> Html:
    state = look.view.resolution.state
    cells: list[list[object]] = []
    for row in rows:
        key = (row.platform, row.name)
        agent = look.by_path.get((row.platform, row.path)) or look.by_name.get(key)
        name_parts: list[Html] = [_name(look.view, row.platform, row.name, True)]
        if row.show_path:
            name_parts.append(element("div", code(shown(row.path)), cls="muted"))
        if row.folded:
            name_parts.append(
                element(
                    "details",
                    element("summary", f"+{len(row.folded)} worktree copies"),
                    element("ul", *[element("li", code(shown(p))) for p in row.folded]),
                )
            )
        in_cellar = [mark("in cellar", "ok")] if key in state else []
        differs = [mark("source differs", "warn")] if state.get(key) else []
        cells.append(
            [
                join(name_parts),
                badge(row.platform),
                join(
                    ([_scope_badge(row.scope)] if row.scope else [])
                    + ([Html(" "), row.note] if row.note else [])
                ),
                short(agent.description) if agent else "",
                join(in_cellar + differs),
                join([note_mark(n) for n in look.notes.get(row.path, ())]),
                *([_level_cell(look, row)] if look.levels else []),
            ]
        )
    headers = ("Name", "Platform", "Scope", "Description", "Cellar", "Notes")
    return table(headers + (("Level",) if look.levels else ()), cells)


def _kept_rows(look: _Look, rows: list[_Row], query: Query) -> list[_Row]:
    state = look.view.resolution.state
    return sorted(
        (r for r in rows if keeps(r.platform, (r.platform, r.name) in state, query)),
        key=lambda r: (r.platform, r.name, r.path),
    )


def _also_in(hashes: list[str], global_hash: str) -> Html | None:
    """The project copies of a global agent, in the `/map` words: identical and differs."""
    if not hashes:
        return None
    same = sum(h == global_hash for h in hashes)
    pairs = ((same, "identical"), (len(hashes) - same, "differs"))
    parts = ", ".join(f"{n} {word}" for n, word in pairs if n)
    return mark(f"also in {len(hashes)} project(s): {parts}", "info")


def _global_blocks(look: _Look, found: AgentMap, query: Query) -> list[Html]:
    homes: dict[tuple[Platform, str], list[str]] = defaultdict(list)
    for o in found.occurrences:
        if o.scope == "project" and o.role == "canonical":
            homes[(o.platform, o.name)].append(o.content_hash)
    blocks: list[Html] = []
    for g in found.globals:
        if query.platform and g.platform != query.platform:
            continue
        rows = [
            _Row(
                o.platform,
                o.name,
                o.path,
                "global",
                _also_in(homes.get((o.platform, o.name), []), o.content_hash),
            )
            for o in found.occurrences
            if o.scope == "global"
            and o.platform == g.platform
            and PurePath(o.path).is_relative_to(g.path)
        ]
        rows = _kept_rows(look, rows, query)
        if rows:
            blocks.append(
                join(
                    [
                        element(
                            "h3", TOOL_NAMES[g.platform], " ", code(shown(g.path)), f" ({g.count})"
                        ),
                        _agent_table(look, rows),
                    ]
                )
            )
    return blocks


def _project_rows(
    view: View, found: AgentMap, project: Project, folds: dict[str, str]
) -> list[_Row]:
    folded: dict[str, list[str]] = defaultdict(list)
    for copy_path, canonical in folds.items():
        folded[canonical].append(copy_path)
    global_keys = {(o.platform, o.name) for o in found.occurrences if o.scope == "global"}
    rows = [
        _Row(
            a.platform,
            a.name,
            a.path,
            "project",
            _badge(
                view,
                a.platform,
                a.badge,
                a.other,
                ", differs from global"
                if (a.platform, a.name) in global_keys
                and a.badge not in ("identical to global", "differs from global")
                else "",
            ),
            tuple(sorted(folded.get(a.path, ()))),
        )
        for a in project_agents(found, project)
    ]
    for o in found.occurrences:  # a worktree copy that is not folded is a different file
        if o.role == "worktree_copy" and o.project == project.id and o.path not in folds:
            words = "only in a worktree" if o.worktree_only else "worktree copy, differs"
            rows.append(_Row(o.platform, o.name, o.path, "project", mark(words, "warn"), (), True))
    return rows


def _project_blocks(look: _Look, found: AgentMap, query: Query) -> list[Html]:
    folds = worktree_folds(found)
    opened = {"open": "open"} if len(found.projects) <= 3 else {}
    blocks: list[Html] = []
    for project in found.projects:
        rows = _kept_rows(look, _project_rows(look.view, found, project, folds), query)
        if not rows:
            continue
        counts = ", ".join(f"{n} {platform}" for platform, n in project.counts if n)
        copies = f", {len(project.copies)} other worktree(s)" if project.copies else ""
        blocks.append(
            element(
                "details",
                element(
                    "summary", shown(project_name(project)), f" ({counts or 'no agents'}{copies})"
                ),
                element("p", code(shown(project.canonical)), cls="muted"),
                _agent_table(look, rows),
                **opened,
            )
        )
    return blocks


def _other_groups(look: _Look, found: AgentMap) -> list[tuple[str, list[_Row]]]:
    """Agents of registered folders the map cannot place, by folder (ADR 0025 D6)."""
    placed = {(o.platform, o.path) for o in found.occurrences}
    seen: set[tuple[str, str]] = set()
    groups: list[tuple[str, list[_Row]]] = []
    for source, _ in look.view.registered:
        if _placed(source):
            continue
        rows: list[_Row] = []
        for a in look.view.loaded:
            key = (a.platform, a.source_path)
            if (
                a.platform == source.platform
                and PurePath(a.source_path).is_relative_to(source.path)
                and key not in placed
                and key not in seen
            ):
                seen.add(key)
                note = mark("not on the map", "none")
                rows.append(_Row(a.platform, a.name, a.source_path, "", note))
        groups.append((source.path, rows))
    return groups


def _cellar_only(look: _Look, found: AgentMap) -> list[_Row]:
    known = {(o.platform, o.name) for o in found.occurrences}
    known |= {(a.platform, a.name) for a in look.view.loaded}
    return [
        _Row(e.platform, e.name, e.path, "")
        for e in look.view.entries
        if e.agent and not e.damaged and (e.platform, e.name) not in known
    ]


def _headline(found: AgentMap) -> str:
    counts = map_counts(found)
    counted = [o for o in found.occurrences if o.scope == "global" or o.role == "canonical"]
    everywhere = {(o.platform, o.name) for o in counted if o.scope == "global"}
    also = sum(o.scope == "project" and (o.platform, o.name) in everywhere for o in counted)
    distinct = len({(o.platform, o.name) for o in counted})
    lead = f"{distinct} distinct agents" if distinct else "No agents placed on the map"
    only_projects = distinct - len(everywhere)
    return (
        f"{lead}: {len(everywhere)} global, {only_projects} only in projects, "
        f"across {counts.projects} projects (global agents with a project copy: {also}; "
        f"{len(found.occurrences)} files counting worktree copies)"
    )


def _also_listed(
    look: _Look, groups: list[tuple[str, list[_Row]]], cellar_only: list[_Row]
) -> list[Html]:
    others = sum(len(rows) for _, rows in groups)
    only = len(cellar_only)
    if not others and not only:
        return []
    text = (
        f"Also listed: {others} in other registered folders, {only} only in the cellar "
        f"({len(look.view.resolution.state)} in the cellar in all)."
    )
    return [element("p", text, cls="counts")]


def _scopes(found: AgentMap) -> dict[tuple[str, str], tuple[str, ...]]:
    found_scopes: dict[tuple[str, str], set[str]] = defaultdict(set)
    for o in found.occurrences:
        found_scopes[(o.platform, o.name)].add(o.scope)
    return {k: tuple(sorted(v)) for k, v in found_scopes.items()}


def agents_page(view: View, found: AgentMap, query: Query, levels: Levels | None = None) -> Page:
    """`/`: the agents grouped by scope, from the map built once for this request (ADR 0025)."""
    look = _look(view, levels)
    groups, cellar_only = _other_groups(look, found), _cellar_only(look, found)
    parts: list[Html] = [
        element("h1", "Agents"),
        element("p", _headline(found), cls="counts"),
        *_also_listed(look, groups, cellar_only),
        element(
            "p",
            "Only registered folders and your user folders appear here. A project folder that is "
            "not registered is not shown: run ",
            code("agentcellar scan"),
            " to find it and ",
            code("agentcellar init"),
            " to register it. Where the same agent lives in several places: ",
            link("/map", "see relations"),
            ".",
            cls="muted",
        ),
        search_form(query),
    ]
    if view.problems:
        parts.append(element("p", *view.problems, cls="error"))
    everything = bool(found.occurrences or view.resolution.agents)
    if not everything:
        parts.append(empty_state(view))
    elif query.q:
        parts.append(search_results(view, query, _scopes(found)))
    else:
        parts += _blocks(look, found, query, groups, cellar_only)
    parts += [level_legend(levels), problems_section(view), sources_section(view)]
    return page("Agents", "/", *parts)


def _blocks(
    look: _Look,
    found: AgentMap,
    query: Query,
    groups: list[tuple[str, list[_Row]]],
    cellar_only: list[_Row],
) -> list[Html]:
    parts: list[Html] = []
    if query.scope in ("", "global") and (blocks := _global_blocks(look, found, query)):
        parts += [element("h2", "Available everywhere (global)"), *blocks]
    if query.scope in ("", "project") and (blocks := _project_blocks(look, found, query)):
        parts += [element("h2", "Only in a project"), *blocks]
    if not query.scope:
        others = [
            join([element("h3", code(shown(path)), f" ({len(rows)})"), _agent_table(look, rows)])
            for path, found_rows in groups
            if (rows := _kept_rows(look, found_rows, query))
        ]
        if others:
            parts += [element("h2", "Other registered folders"), *others]
        if rows := _kept_rows(look, cellar_only, query):
            parts += [element("h2", "In the cellar only"), _agent_table(look, rows)]
    if not parts:
        parts.append(
            element(
                "p",
                "No agent matches these filters. ",
                link("/", "Clear the filters"),
                ", or register another folder with ",
                code("agentcellar sources add PATH"),
                ".",
            )
        )
    return parts
