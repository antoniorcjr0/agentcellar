"""The Map page and the scope of an agent (ADR 0018). Read only.

The map is built from the registered folders and the two user folders. The page never walks the
disk for other folders: that is `agentcellar scan`.
"""

import os
import shlex
from pathlib import Path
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
)
from agentcellar.locations import TOOL_FOLDERS, TOOL_NAMES
from agentcellar.map_fs import FsMapProbe, user_folders
from agentcellar.models import PLATFORMS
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
    table,
    void,
)
from agentcellar.ui_pages import MAX_QUERY, Levels, Query, View, select

PROMOTE_AVAILABLE = True  # `agentcellar promote` exists (ADR 0018 D4, ADR 0019)
RELATION_WORDS = {"unique": "only copy", "identical": "identical", "divergent": "divergent"}


def map_of(view: View) -> tuple[AgentMap, int]:
    """The map of the registered folders, and how many registered folders it cannot place."""
    folders: list[Folder] = []
    ignored = 0
    for source, _ in view.registered:
        path = Path(source.path)
        if path.name == "agents" and path.parent.name == TOOL_FOLDERS[source.platform]:
            # the root is the project folder itself, so git is read there and never above it
            folders.append(Folder(source.platform, str(path), str(path.parent.parent)))
        else:
            ignored += 1
    users = user_folders(os.environ, str(Path.home()))
    return build_map([], folders, users, FsMapProbe()), ignored


def _registered(view: View) -> set[tuple[str, str]]:
    return {(a.platform, a.name) for a in view.loaded}


def _name(view: View, platform: str, name: str) -> Html:
    if (platform, name) in _registered(view):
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


def _badge(view: View, platform: str, text: str, other: Occurrence | None) -> Html:
    kind = {"identical to global": "ok", "only here": "none", "differs": "warn"}.get(
        text.split(" from")[0], "info"
    )
    if other is None:
        return mark(text, kind)
    where = text.removeprefix("differs from ")
    return element(
        "span",
        "differs from ",
        link(agent_url(platform, other.name), shown(where))
        if (platform, other.name) in _registered(view)
        else shown(where),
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
