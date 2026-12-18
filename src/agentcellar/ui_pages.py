"""The pages of the read-only web page (ADR 0011, 0013) and what they read.

Each page is a function of `View`, the sources and the cellar read just now. Nothing here writes,
and the page runs no other program: `shutil.which` only says whether `claude` and `codex` exist.
"""

import json
import re
import shlex
import shutil
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from itertools import zip_longest
from pathlib import Path
from typing import cast

from agentcellar import __version__
from agentcellar.cellar import (
    CellarEntry,
    DamagedRecord,
    Resolution,
    Version,
    build_status,
    cellar_key,
    read_cellar,
    resolve,
)
from agentcellar.cellar_files import CellarFiles
from agentcellar.find import MAX_LIMIT, QueryError, find
from agentcellar.listing import LOADS_ONE, Row, build_listing, copy_notes, summary_counts
from agentcellar.locations import (
    CODEX_NOTE,
    NOT_READ_TEXT,
    Locations,
    claude_order,
    codex_order,
    label,
    trust_notice,
)
from agentcellar.locations_fs import read_locations
from agentcellar.models import Agent, Platform, Skipped
from agentcellar.replica_files import gather, read_manifest
from agentcellar.replicate import (
    ManifestEntry,
    Plan,
    ReplicationError,
    Request,
    build_plan,
    unpaired,
)
from agentcellar.retrieval import explain, tokenize
from agentcellar.sources import (
    Loaded,
    Source,
    SourceError,
    load_agents,
    load_sources,
)
from agentcellar.ui_html import (
    Html,
    Page,
    agent_link,
    agent_url,
    badge,
    cellar_mark,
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

MAX_QUERY = 500
VERSION_DIGITS = 9
OTHER = {"claude": "codex", "codex": "claude"}
SCORE_NOTE = "The rank only orders the candidates. The score is not a probability."
DIFF_LINES = 2000
VERSION_WORDS = ("cellar", "source")
TOOLS = ("claude", "codex")


class Reject(Exception):
    def __init__(self, status: int, message: str = ""):
        super().__init__(message)
        self.status = status
        self.message = message


@dataclass(frozen=True)
class Query:
    platform: str = ""
    cellar: str = ""
    q: str = ""
    frm: str = ""  # `from`, for the diff route
    to: str = ""
    level: str = ""  # the filters of /quality
    rule: str = ""
    stale: str = ""


@dataclass(frozen=True)
class Levels:
    """The level of each agent as `check` computes it, for the list and the Map page."""

    by_name: dict[tuple[str, str], str]
    by_path: dict[tuple[str, str], str]
    last_by_name: dict[tuple[str, str], str] = field(default_factory=dict)
    last_by_path: dict[tuple[str, str], str] = field(default_factory=dict)
    copies_by_path: dict[tuple[str, str], int] = field(default_factory=dict)  # worktree files


# -- what is read ---------------------------------------------------------------------------


@dataclass(frozen=True)
class View:
    store: CellarFiles
    registered: list[tuple[Source, int]]
    nothing_registered: bool
    loaded: list[Agent]  # the source copies
    entries: list[CellarEntry]
    resolution: Resolution
    skipped: list[Skipped]
    problems: list[str]
    locations: Locations
    start: Path  # the folder the page was started in; the places are read from it


def claude_sources(view: View) -> list[str]:
    return [s.path for s, _ in view.registered if s.platform == "claude"]


def load_view(home: Path) -> View:
    """Read sources and cellar now. A missing home is an empty state: nothing is created."""
    store = CellarFiles(home)
    start = Path.cwd()
    if not home.is_dir():
        places = read_locations(None, Path.home(), start)
        return View(store, [], True, [], [], resolve([], []), [], [], places, start)
    problems: list[str] = []
    try:
        loaded = load_agents(home)
        sources = load_sources(home)
        places = read_locations(home, Path.home(), start)
    except SourceError as exc:
        problems.append(str(exc))
        loaded, sources = Loaded(True, [], []), []
        places = read_locations(None, Path.home(), start)
    entries = read_cellar(store)
    resolution = resolve(loaded.agents, entries)
    registered = [
        (
            s,
            sum(
                a.platform == s.platform and Path(a.source_path).is_relative_to(s.path)
                for a in loaded.agents
            ),
        )
        for s in sources
    ]
    skipped = [*loaded.skipped, *resolution.skipped]
    return View(
        store,
        registered,
        loaded.nothing_registered,
        loaded.agents,
        entries,
        resolution,
        skipped,
        problems,
        places,
        start,
    )


# -- pages ----------------------------------------------------------------------------------


def select(name: str, label: str, options: tuple[tuple[str, str], ...], current: str) -> Html:
    items = [
        element(
            "option", text, value=value, **({"selected": "selected"} if value == current else {})
        )
        for value, text in options
    ]
    return element("label", label, element("select", *items, name=name))


def search_form(query: Query) -> Html:
    return element(
        "form",
        element(
            "label",
            "Find an agent for a task",
            void("input", type="search", name="q", value=query.q, maxlength=MAX_QUERY),
        ),
        select(
            "platform",
            "Platform",
            (("", "any"), ("claude", "Claude"), ("codex", "Codex")),
            query.platform,
        ),
        select(
            "cellar",
            "Cellar",
            (("", "any"), ("only", "in cellar"), ("not", "not in cellar")),
            query.cellar,
        ),
        void("input", type="submit", value="Show"),
        link("/", "Clear"),
        method="get",
        action="/",
        cls="search",
    )


def summary_line(view: View) -> str:
    counts = summary_counts(build_listing(view.resolution.agents, view.skipped))
    total = counts["claude"] + counts["codex"]
    text = (
        f"{total} agents: {counts['claude']} Claude, {counts['codex']} Codex; "
        f"{len(view.resolution.state)} in cellar"
    )
    return text + (f"; {counts['skipped']} skipped" if counts["skipped"] else "")


def sources_section(view: View) -> Html:
    if not view.registered:
        return element("h2", "Sources")
    rows: list[list[object]] = [[s.path, s.platform, count] for s, count in view.registered]
    return join([element("h2", "Sources"), table(("Path", "Platform", "Agents found"), rows)])


def problems_section(view: View) -> Html:
    if not view.skipped and not view.problems:
        return Html("")
    rows: list[list[object]] = [[p, "configuration"] for p in view.problems]
    rows += [[s.path, s.reason] for s in view.skipped]
    return join([element("h2", "Problems"), table(("Item", "Reason"), rows)])


def empty_state(view: View) -> Html:
    if view.nothing_registered:
        return element(
            "p",
            "No sources are registered. Register a folder of agent files with ",
            code("agentcellar sources add PATH"),
            ", or let ",
            code("agentcellar init"),
            " find your folders, then reload this page.",
        )
    return element(
        "p",
        "No agents were found in the registered sources. Check the folders with ",
        code("agentcellar sources list"),
        ".",
    )


def keeps(agent_platform: str, in_cellar: bool, query: Query) -> bool:
    if query.platform and agent_platform != query.platform:
        return False
    return not (query.cellar == "only" and not in_cellar or query.cellar == "not" and in_cellar)


def note_mark(note: str) -> Html:
    kind = "warn" if note.startswith("shadowed by") or note == LOADS_ONE else "ok"
    return mark(note, kind)


def copies_marks(copies: int) -> list[Html]:
    return [Html(" "), mark(f"{copies} copies", "info")] if copies > 1 else []


def rows_table(rows: list[Row], levels: Levels | None = None) -> Html:
    cells: list[list[object]] = [
        [
            agent_link(r.agent.platform, r.agent.name),
            badge(r.agent.platform),
            short(r.agent.description),
            mark("in cellar", "ok") if r.in_cellar else "",
            join(
                ([mark("source differs", "warn")] if r.source_differs else [])
                + [note_mark(n) for n in r.notes]
            ),
            *(
                [
                    join(
                        [
                            level_mark(
                                levels.by_name[r.agent.platform, r.agent.name],
                                levels.last_by_name.get((r.agent.platform, r.agent.name), ""),
                            )
                        ]
                        + copies_marks(
                            levels.copies_by_path.get((r.agent.platform, r.agent.source_path), 1)
                        )
                    )
                ]
                if levels and (r.agent.platform, r.agent.name) in levels.by_name
                else ([""] if levels else [])
            ),
        ]
        for r in rows
    ]
    headers = ("Name", "Platform", "Description", "Cellar", "Source")
    return table(headers + (("Level",) if levels else ()), cells)


def matched_text(tokens: list[str], copies: list[Agent]) -> str:
    """ "matched: name (x); instructions (y, z)" from the first copy that shares a word."""
    for agent in sorted(copies, key=lambda a: (a.platform, a.source_path)):
        found = explain(
            tokens,
            {
                "name": agent.name,
                "description": agent.description,
                "instructions": agent.instructions,
            },
        )
        if found:
            return "matched: " + "; ".join(f"{f} ({', '.join(words)})" for f, words in found)
    return "no query word is a whole word of the text"


def search_results(view: View, query: Query) -> Html:
    state = view.resolution.state
    agents = [
        a for a in view.resolution.agents if keeps(a.platform, (a.platform, a.name) in state, query)
    ]
    try:
        result = find(agents, query.q, MAX_LIMIT, cellar_state=state)
    except QueryError as exc:
        raise Reject(400, str(exc)) from exc
    if result.status == "NO_MATCH":
        return element(
            "p",
            "No agent matches this task. Try other words, or add more agents with ",
            code("agentcellar sources add PATH"),
            ".",
        )
    tokens = tokenize(query.q)
    cells: list[list[object]] = [
        [
            c.rank,
            c.name,
            join(
                [
                    part
                    for i, p in enumerate(c.platforms)
                    for part in ([Html(" ")] if i else []) + [link(agent_url(p, c.name), p)]
                ]
            ),
            short(c.description),
            matched_text(tokens, [a for a in agents if a.name == c.name]),
            cellar_mark(c.in_cellar, c.source_differs),
        ]
        for c in result.candidates
    ]
    return join(
        [
            element("p", f"{len(result.candidates)} candidate(s) for ", element("q", query.q)),
            element("p", SCORE_NOTE, cls="muted"),
            table(("Rank", "Name", "Open on", "Description", "Why it matched", "In cellar"), cells),
        ]
    )


def list_page(view: View, query: Query, levels: Levels | None = None) -> Page:
    parts = [
        element("h1", "Agents"),
        element("p", summary_line(view), cls="counts"),
        search_form(query),
    ]
    if view.problems:
        parts.append(element("p", *view.problems, cls="error"))
    if not view.resolution.agents:
        parts.append(empty_state(view))
    elif query.q:
        parts.append(search_results(view, query))
    else:
        listing = build_listing(
            view.resolution.agents,
            [],
            view.resolution.state,
            claude_order(view.locations),
            claude_sources(view),
            *codex_order(view.locations),
        )
        rows = [r for r in listing.rows if keeps(r.agent.platform, r.in_cellar, query)]
        parts.append(
            rows_table(rows, levels)
            if rows
            else element(
                "p",
                "No agent matches these filters. ",
                link("/", "Clear the filters"),
                ", or register another folder with ",
                code("agentcellar sources add PATH"),
                ".",
            )
        )
    parts += [problems_section(view), sources_section(view)]
    return page("Agents", "/", *parts)


def field_value(value: object) -> str:
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, default=str, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(value)


def decode(data: bytes) -> str:
    return data.decode("utf-8", errors="replace")


def versions_section(view: View, entry: CellarEntry) -> Html:
    try:
        versions: list[Version] = view.store.versions(entry.platform, cellar_key(entry.name))
    except DamagedRecord as exc:
        return element("p", str(exc), cls="error")
    base = agent_url(entry.platform, entry.name)
    previous = {
        later.version: earlier.version
        for earlier, later in zip(versions, versions[1:], strict=False)
    }
    rows: list[list[object]] = [
        [
            link(f"{base}/v/{v.version}", f"version {v.version}"),
            link(f"{base}/diff?from={previous[v.version]}&to={v.version}", "changes since the last")
            if v.version in previous
            else "first version",
            v.timestamp,
            v.reason,
            v.sha256,
        ]
        for v in reversed(versions)
    ]
    parts = [
        element("h2", "Versions"),
        table(("Version", "Changes", "Time", "Reason", "SHA-256"), rows),
    ]
    if len(versions) > 1:
        numbers = tuple((str(v.version), f"version {v.version}") for v in versions)
        parts.append(
            element(
                "form",
                select("from", "Compare", numbers, str(versions[0].version)),
                select("to", "with", numbers, str(versions[-1].version)),
                void("input", type="submit", value="Show the differences"),
                method="get",
                action=f"{base}/diff",
                cls="search",
            )
        )
    return join(parts)


def compare_section(view: View, entry: CellarEntry, copies: list[Agent]) -> Html:
    first = copies[0]
    try:
        cellar_text = decode(
            view.store.read_version(entry.platform, cellar_key(entry.name), entry.version)
        )
    except OSError as exc:
        cellar_text = f"cannot read the cellar text: {exc.strerror or exc}"
    try:
        source_text = decode(Path(first.source_path).read_bytes())
    except OSError as exc:
        source_text = f"cannot read the source file: {exc.strerror or exc}"
    parts = [
        element("h2", "The source differs from the cellar"),
        element(
            "div",
            element(
                "section",
                element("h3", f"Cellar, version {entry.version}"),
                element("pre", cellar_text),
            ),
            element(
                "section",
                element("h3", f"Source: {first.source_path}"),
                element("pre", source_text),
            ),
            cls="compare",
        ),
    ]
    base = agent_url(entry.platform, entry.name)
    parts.append(element("p", link(f"{base}/diff?from=cellar&to=source", "Compare line by line")))
    if len(copies) > 1:
        others = ", ".join(a.source_path for a in copies[1:])
        parts.append(element("p", f"Other source copies that differ: {others}"))
    return join(parts)


def detail_page(view: View, platform: str, name: str, scope: Html | None = None) -> Page:
    key = cellar_key(name)
    entry = next(
        (
            e
            for e in view.entries
            if e.platform == platform and (e.key == key if e.damaged else e.name == name)
        ),
        None,
    )
    agents = sorted(
        (a for a in view.resolution.agents if a.platform == platform and a.name == name),
        key=lambda a: a.source_path,
    )
    if entry is None and not agents:
        raise Reject(404)
    copies = sorted(
        (a for a in view.loaded if (a.platform, a.name) == (platform, name)),
        key=lambda a: a.source_path,
    )
    parts = [element("h1", name, " ", badge(platform)), scope or Html("")]
    if agents or (entry is not None and entry.agent is not None):
        parts.append(take_section(platform, name))
    if entry is not None and entry.problem:
        parts.append(element("p", f"This agent cannot be shown: {entry.problem}", cls="error"))
    agent = agents[0] if agents else None
    if agent is not None:
        parts += agent_body(agent, entry, copies)
        if len(agents) > 1:
            others = ", ".join(a.source_path for a in agents[1:])
            parts.append(element("p", f"Also defined in: {others}"))
    notes = copy_notes(
        copies, claude_order(view.locations), claude_sources(view), *codex_order(view.locations)
    )
    if notes:
        shown: list[list[object]] = [
            [a.source_path, join([note_mark(n) for n in notes.get(a.source_path, ())])]
            for a in copies
        ]
        parts += [element("h2", "Copies"), table(("Path", "Note"), shown)]
    if entry is not None and not entry.damaged:
        parts.append(versions_section(view, entry))
        differing = [a for a in copies if a.content_hash != entry.sha256]
        if entry.agent is not None and differing:
            parts.append(compare_section(view, entry, differing))
    return page(name, "/", *parts)


def take_section(platform: str, name: str) -> Html:
    target = OTHER[platform]
    return element(
        "section",
        element("h2", f"Take it to {target.title()}"),
        element("p", "See what translating this agent would do. Nothing is written."),
        element("p", link(f"{agent_url(platform, name)}/to/{target}", "Preview the translation")),
        cls="take",
    )


def agent_body(agent: Agent, entry: CellarEntry | None, copies: list[Agent]) -> list[Html]:
    fields: list[list[object]] = [
        [k, field_value(v)] for k, v in agent.native.items() if k != "developer_instructions"
    ]
    where: list[Html] = [
        element("dt", "Platform"),
        element("dd", agent.platform),
        element("dt", "Source path" if entry is None else "Cellar path"),
        element("dd", agent.source_path),
    ]
    if entry is not None:
        paths = ", ".join(a.source_path for a in copies) or "no source copy found"
        where += [element("dt", "Source path"), element("dd", paths)]
    where += [
        element("dt", "SHA-256"),
        element("dd", agent.content_hash),
    ]
    status = "Not in the cellar." if entry is None else f"In the cellar, version {entry.version}."
    return [
        element("p", status),
        element("h2", "Description"),
        element("p", agent.description),
        element("h2", "Settings"),
        table(("Field", "Value"), fields),
        element("h2", "Instructions"),
        element("pre", agent.instructions),
        element("h2", "Where"),
        element("dl", *where),
    ]


def version_page(view: View, platform: Platform, name: str, number: str) -> Page:
    entry = next(
        (e for e in view.entries if e.platform == platform and e.name == name and not e.damaged),
        None,
    )
    if entry is None or not re.fullmatch(rf"\d{{1,{VERSION_DIGITS}}}", number):
        raise Reject(404)
    try:
        found = {v.version: v for v in view.store.versions(platform, cellar_key(name))}
    except DamagedRecord as exc:
        raise Reject(404) from exc
    version = found.get(int(number))
    if version is None:
        raise Reject(404)
    try:
        text = decode(view.store.read_version(platform, cellar_key(name), version.version))
    except OSError as exc:
        text = f"cannot read this version: {exc.strerror or exc}"
    return page(
        f"{name}, version {version.version}",
        "/",
        element("h1", name, ", version ", version.version),
        element("p", link(agent_url(platform, name), "Back to the agent")),
        element(
            "dl",
            element("dt", "Time"),
            element("dd", version.timestamp),
            element("dt", "Reason"),
            element("dd", version.reason),
            element("dt", "SHA-256"),
            element("dd", version.sha256),
        ),
        element("pre", text),
    )


@dataclass(frozen=True)
class DiffRow:
    sign: str  # " " same, "+" added, "-" removed, "~" changed
    old: str | None  # None: no line on this side
    new: str | None


SIGN_WORDS = {" ": "", "+": "added", "-": "removed", "~": "changed"}
SIGN_CLASS = {" ": "same", "+": "added", "-": "removed", "~": "changed"}


def diff_rows(old: str, new: str) -> tuple[list[DiffRow], bool]:
    """Line diff, aligned. `splitlines` makes CRLF equal to LF. Each side is cut at DIFF_LINES."""
    left, right = old.splitlines(), new.splitlines()
    truncated = len(left) > DIFF_LINES or len(right) > DIFF_LINES
    left, right = left[:DIFF_LINES], right[:DIFF_LINES]
    rows: list[DiffRow] = []
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, left, right).get_opcodes():
        if tag == "equal":
            rows += [DiffRow(" ", line, line) for line in left[i1:i2]]
            continue
        for a, b in zip_longest(left[i1:i2], right[j1:j2]):
            rows.append(
                DiffRow("~" if a is not None and b is not None else "-" if b is None else "+", a, b)
            )
    return rows, truncated


def diff_table(rows: list[DiffRow], old_label: str, new_label: str) -> Html:
    head = element(
        "tr",
        element("th", element("span", "Change", cls="sr"), scope="col"),
        element("th", old_label, scope="col"),
        element("th", new_label, scope="col"),
    )
    lines = [
        element(
            "tr",
            element(
                "td",
                element("span", r.sign.strip(), **{"aria-hidden": "true"}),
                element("span", SIGN_WORDS[r.sign], cls="sr"),
                cls="sign",
            ),
            element(
                "td", "" if r.old is None else r.old, cls="line old" + (" gap" * (r.old is None))
            ),
            element(
                "td", "" if r.new is None else r.new, cls="line new" + (" gap" * (r.new is None))
            ),
            cls=SIGN_CLASS[r.sign],
        )
        for r in rows
    ]
    inner = element("table", element("thead", head), element("tbody", *lines), cls="diff")
    return element("div", inner, cls="scroll", tabindex="0")


def diff_section(old: bytes, new: bytes, old_label: str, new_label: str) -> Html:
    if old == new:
        return element("p", "No differences.")
    rows, truncated = diff_rows(decode(old), decode(new))
    parts: list[Html] = []
    if truncated:
        parts.append(
            element(
                "p",
                f"Truncated: only the first {DIFF_LINES:,} lines of each side are compared.",
                cls="warning",
            )
        )
    elif all(r.sign == " " for r in rows):
        return element("p", "Only line endings differ.")
    # The column headers stay short; the heading above the table has the full source path.
    columns = (old_label.partition(":")[0], new_label.partition(":")[0])
    return join([*parts, diff_table(rows, *columns)])


def version_ref(value: str, role: str) -> str:
    if value in VERSION_WORDS or re.fullmatch(rf"[0-9]{{1,{VERSION_DIGITS}}}", value):
        return value
    raise Reject(400, f"{role} must be a version number, cellar or source")


def diff_page(view: View, platform: Platform, name: str, query: Query) -> Page:
    entry = next(
        (e for e in view.entries if e.platform == platform and e.name == name and not e.damaged),
        None,
    )
    refs = (version_ref(query.frm, "from"), version_ref(query.to, "to"))
    if entry is None:
        raise Reject(404)
    key = cellar_key(name)
    try:
        found = {v.version: v for v in view.store.versions(platform, key)}
    except DamagedRecord as exc:
        raise Reject(404) from exc
    sources = sorted(
        (a for a in view.loaded if (a.platform, a.name) == (platform, name)),
        key=lambda a: (a.content_hash == entry.sha256, a.source_path),
    )

    def read(ref: str) -> tuple[str, bytes]:
        try:
            if ref == "source":
                if not sources:
                    raise Reject(404)
                return f"source: {sources[0].source_path}", Path(
                    sources[0].source_path
                ).read_bytes()
            number = entry.version if ref == "cellar" else int(ref)
            if number not in found:
                raise Reject(404)
            label = f"cellar, version {number}" if ref == "cellar" else f"version {number}"
            return label, view.store.read_version(platform, key, number)
        except OSError as exc:
            raise Reject(404, "the text cannot be read") from exc

    (old_label, old), (new_label, new) = read(refs[0]), read(refs[1])
    return page(
        f"{name}: {old_label} and {new_label}",
        "/",
        element("h1", name, " ", badge(platform)),
        element("p", link(agent_url(platform, name), "Back to the agent")),
        element("h2", f"Differences: {old_label} to {new_label}"),
        diff_section(old, new, old_label, new_label),
    )


# -- translation preview --------------------------------------------------------------------

ACTION_KIND = {"carried": "ok", "approximated": "warn", "stored only": "info", "dropped": "bad"}


def reasons(plan: Plan) -> list[Html]:
    return [element("li", b) for b in plan.blocked]


def plan_sections(plan: Plan) -> list[Html]:
    request = plan.request
    where = "the cellar copy" if plan.in_cellar else "a registered source, adopted first"
    parts = [element("p", f"Source: {plan.source_path} ({where})")]
    if plan.blocked:
        parts += [
            element("h2", "Blocked: nothing would be written"),
            element("ul", *reasons(plan), cls="error"),
        ]
    if plan.steps:
        parts += [element("h2", "Steps"), element("ol", *[element("li", t) for t in plan.steps])]
    rows: list[list[object]] = [
        [
            f.field,
            mark(f.action, ACTION_KIND.get(f.action, "info")),
            f.target,
            f.reason if f.status == "verified" else f"inferred: {f.reason}",
        ]
        for f in plan.fields
    ]
    parts += [element("h2", "Fields"), table(("Field", "What happens", "Target", "Why"), rows)]
    if plan.inferred:
        extra: list[list[object]] = [[f.field, f.target, f.reason] for f in plan.inferred]
        parts += [
            element("h2", "Reported, not generated"),
            element("p", "These are inferred, not verified. Nothing is generated from them."),
            table(("Field", "Target", "Why"), extra),
        ]
    if plan.warnings:
        parts += [
            element("h2", "Warnings"),
            element("ul", *[element("li", w) for w in plan.warnings]),
        ]
    if plan.candidates:
        similar: list[list[object]] = [
            [c.rank, c.name, short(c.description), ", ".join(c.source_paths)]
            for c in plan.candidates[:3]
        ]
        parts += [
            element("h2", f"Similar agents on {request.to.title()}"),
            element("p", "The rank only orders the candidates.", cls="muted"),
            table(("Rank", "Name", "Description", "Path"), similar),
        ]
    if plan.files:
        listed: list[list[object]] = [[how, path] for how, path in plan.files]
        parts += [element("h2", "Files that would be written"), table(("How", "Path"), listed)]
    return parts


def preview_page(view: View, platform: Platform, name: str, target: str) -> Page:
    if target != OTHER[platform]:
        raise Reject(404)
    key = cellar_key(name)
    known = any(a.platform == platform and a.name == name for a in view.resolution.agents) or any(
        e.platform == platform and (e.key == key if e.damaged else e.name == name)
        for e in view.entries
    )
    if not known:
        raise Reject(404)
    command = f"agentcellar replicate {shlex.quote(name)} --to {target} --platform {platform}"
    head = [
        element("h1", f"Take {name} to {target.title()}"),
        element("p", "Preview only. Nothing was written.", cls="banner", role="status"),
        element("p", link(agent_url(platform, name), "Back to the agent")),
        element("h2", "Run it in a terminal"),
        element("p", "Check it with ", code(command + " --dry-run"), ", then run the command."),
        element("p", code(command)),
    ]
    try:
        plan = build_plan(
            gather(
                view.store.home, view.store, Request(name, cast(Platform, target), platform)
            ).inputs
        )
    except (ReplicationError, SourceError) as exc:
        body = [
            element("h2", "Blocked: nothing would be written"),
            element("p", str(exc), cls="error"),
        ]
    else:
        body = plan_sections(plan)
    return page(f"Take {name} to {target.title()}", "/", *head, *body)


# -- status and setup -----------------------------------------------------------------------

STATE_KIND = {"same": "ok", "differs": "warn", "missing": "bad"}


def status_page(view: View) -> Page:
    status = build_status(view.entries, view.loaded)
    parts = [element("h1", "Status"), element("p", "The cellar compared with the source copies.")]
    try:
        manifest: list[ManifestEntry] = read_manifest(view.store.home)
    except ReplicationError as exc:
        manifest = []
        parts.append(element("p", str(exc), cls="error"))
    if status.rows:
        notes = copy_notes(
            view.loaded,
            claude_order(view.locations),
            claude_sources(view),
            *codex_order(view.locations),
        )
        heads: tuple[str, ...] = ("Platform", "Name", "Version", "Source copy", "Differing copies")
        rows: list[list[object]] = [
            [
                badge(r.platform),
                r.name if r.state.startswith("damaged") else agent_link(r.platform, r.name),
                str(r.version) if r.version else "-",
                mark(r.state, STATE_KIND.get(r.state, "bad")),
                "; ".join(r.differing),
            ]
            for r in status.rows
        ]
        if any(notes.get(path) for r in status.rows for path in r.copies):
            heads += ("Copy used",)
            for cells_, r in zip(rows, status.rows, strict=True):
                cells_.append(
                    join(
                        [
                            element("div", path + ": ", note_mark(n))
                            for path in r.copies
                            for n in notes.get(path, ())
                        ]
                    )
                )
        parts.append(table(heads, rows))
    else:
        parts.append(
            element(
                "p",
                "The cellar is empty. Copy an agent in with ",
                code("agentcellar adopt NAME"),
                ".",
            )
        )
    if status.not_in_cellar:
        loose: list[list[object]] = [
            [badge(a.platform), agent_link(a.platform, a.name), a.source_path]
            for a in status.not_in_cellar
        ]
        parts += [element("h2", "Not in the cellar"), table(("Platform", "Name", "Source"), loose)]
    lonely = unpaired(view.resolution.agents, manifest, lambda path: Path(path).exists())
    parts.append(element("h2", "Only on one platform"))
    if lonely:
        commands: list[list[object]] = [
            [
                badge(platform),
                agent_link(platform, name),
                code(f"agentcellar replicate {shlex.quote(name)} --to {OTHER[platform]}"),
            ]
            for platform, name in lonely
        ]
        parts.append(table(("Platform", "Name", "Command"), commands))
    else:
        parts.append(
            element(
                "p",
                "Every agent exists on both platforms, or has a recorded copy. To translate one "
                "anyway, run ",
                code("agentcellar replicate NAME --to codex"),
                ".",
            )
        )
    if view.problems or view.skipped:
        parts.append(problems_section(view))
    return page("Status", "/status", *parts)


def where_section(locations: Locations, start: Path) -> list[Html]:
    """The same places as `agentcellar where` (ADR 0014)."""
    variables = [
        part
        for name, value in locations.env
        for part in (
            element("dt", name),
            element("dd", "not set" if value is None else value or "empty, ignored"),
        )
    ]
    places: list[list[object]] = [
        [
            p.tool,
            p.path,
            label(p.reason, p.inferred),
            "not found" if not p.exists else "a file, not a folder" if not p.is_dir else "yes",
            p.count if p.is_dir else "",
            "yes" if p.registered else "no",
            p.trust or "",
            "; ".join(p.warnings),
        ]
        for p in locations.places
    ]
    parts = [
        element("h2", "Where the tools look for agents"),
        element(
            "p", "Places are read from ", code(str(start)), ", the folder this page was started in."
        ),
        element("dl", *variables),
        table(
            ("Tool", "Path", "Why", "Exists", "Agents", "Registered", "Trust", "Warning"), places
        ),
        element("p", CODEX_NOTE + ".", cls="muted"),
        element("p", NOT_READ_TEXT + ".", cls="muted"),
    ]
    if notice := trust_notice(locations):
        parts.append(element("p", notice, cls="error"))
    if locations.warnings:
        parts.append(element("ul", *[element("li", w) for w in locations.warnings], cls="error"))
    return parts


def setup_page(view: View, home: Path) -> Page:
    parts: list[Html] = [
        element("h1", "Setup"),
        element(
            "dl",
            element("dt", "AgentCellar home"),
            element("dd", str(home) + ("" if home.is_dir() else " (does not exist yet)")),
            element("dt", "Version"),
            element("dd", __version__),
        ),
        element("h2", "Registered sources"),
    ]
    if view.registered:
        rows: list[list[object]] = [[s.path, s.platform, count] for s, count in view.registered]
        parts.append(table(("Path", "Platform", "Agents found"), rows))
    else:
        parts.append(
            element(
                "p",
                "No sources are registered. Register a folder with ",
                code("agentcellar sources add PATH"),
                ".",
            )
        )
    if view.skipped:
        skipped: list[list[object]] = [[s.path, s.reason] for s in view.skipped]
        parts += [element("h3", "Skipped files"), table(("File", "Reason"), skipped)]
    parts += where_section(view.locations, view.start)
    tools: list[list[object]] = [
        [tool, f"found at {found}" if (found := shutil.which(tool)) else "not found on the PATH"]
        for tool in TOOLS
    ]
    parts += [
        element("h2", "Tools"),
        element("p", "Looked up on the PATH only. The page never runs them."),
        table(("Tool", "On this machine"), tools),
        element("h2", "Commands to run in a terminal"),
        element("p", "See what the guided setup would do; it changes nothing:"),
        element("p", code("agentcellar init --dry-run")),
        element("p", "Run it. It asks before each step:"),
        element("p", code("agentcellar init")),
        element("h2", "MCP registration"),
        element(
            "p",
            "This page does not check whether the MCP server is registered. The only way to see "
            "it is ",
            code("claude mcp list"),
            " or ",
            code("codex mcp list"),
            ", and those commands connect to the servers. This page never runs another program.",
        ),
    ]
    return page("Setup", "/setup", *parts)


def pairs_page(view: View) -> Page:
    parts = [element("h1", "Agents on one platform")]
    try:
        manifest: list[ManifestEntry] = read_manifest(view.store.home)
    except ReplicationError as exc:
        manifest = []
        parts.append(element("p", str(exc), cls="error"))
    lonely = unpaired(view.resolution.agents, manifest, lambda p: Path(p).exists())
    parts.append(
        element("p", "Copy a command into a terminal to translate the agent. Nothing runs here.")
    )
    if lonely:
        rows: list[list[object]] = [
            [
                badge(platform),
                agent_link(platform, name),
                element(
                    "code", f"agentcellar replicate {shlex.quote(name)} --to {OTHER[platform]}"
                ),
            ]
            for platform, name in lonely
        ]
        parts.append(table(("Platform", "Name", "Command"), rows))
    else:
        parts.append(
            element(
                "p",
                "Every agent exists on both platforms, or has a recorded copy. To translate one "
                "anyway, run ",
                code("agentcellar replicate NAME --to codex"),
                ".",
            )
        )
    parts.append(element("h2", "Recorded replications"))
    if manifest:
        links: list[list[object]] = [
            [e.source_platform, e.source_name, e.path, e.cellar_version, e.time] for e in manifest
        ]
        parts.append(table(("From", "Name", "Created file", "Cellar version", "Time"), links))
    else:
        parts.append(element("p", "No replication is recorded."))
    return page("Pairs", "/pairs", *parts)
