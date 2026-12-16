"""Read-only web page on loopback (ADR 0011): the agents, their versions and the pairs.

Only GET and HEAD are served. The cellar is read with `CellarFiles` and `read_cellar`, never with
the lock, so nothing here repairs, records or writes. Every value that reaches a page is
untrusted and goes through `esc`.
"""

import html
import json
import re
import shlex
import sys
import traceback
import unicodedata
import webbrowser
from collections import Counter
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from string import Template
from typing import cast
from urllib.parse import parse_qsl, quote, unquote

from agentcellar.cellar import (
    CellarEntry,
    DamagedRecord,
    Resolution,
    Version,
    cellar_key,
    read_cellar,
    resolve,
)
from agentcellar.cellar_files import CellarFiles
from agentcellar.find import MAX_LIMIT, QueryError, find
from agentcellar.listing import Row, build_listing, summary_counts
from agentcellar.models import PLATFORMS, Agent, Platform, Skipped
from agentcellar.replica_files import read_manifest
from agentcellar.replicate import ManifestEntry, ReplicationError, unpaired
from agentcellar.sources import (
    Loaded,
    Source,
    SourceError,
    agentcellar_home,
    load_agents,
    load_sources,
)

HOST = "127.0.0.1"
MAX_PATH_BYTES = 2048
MAX_NAME = 256
MAX_QUERY = 500
DESCRIPTION_WIDTH = 120
VERSION_DIGITS = 9
OTHER = {"claude": "codex", "codex": "claude"}
SCORE_NOTE = "The rank only orders the candidates. The score is not a probability."
SECURITY_HEADERS = (
    ("Content-Security-Policy", "default-src 'self'"),
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "no-referrer"),
    ("Cache-Control", "no-store"),
)
HTML_TYPE = "text/html; charset=utf-8"
CSS_TYPE = "text/css; charset=utf-8"

Response = tuple[int, str, bytes]


# -- escaping -------------------------------------------------------------------------------


class Html(str):
    """Markup built here from escaped values. Agent text is never an `Html`."""


def esc(value: object) -> Html:
    """The one way a value enters a page: control characters replaced, then HTML-escaped."""
    if isinstance(value, Html):
        return value
    text = "".join(
        " " if unicodedata.category(c) == "Cc" and c not in "\n\r\t" else c for c in str(value)
    )
    return Html(html.escape(text, quote=True))


def element(tag: str, /, *content: object, **attributes: object) -> Html:
    pairs = "".join(f' {"class" if k == "cls" else k}="{esc(v)}"' for k, v in attributes.items())
    return Html(f"<{tag}{pairs}>{''.join(esc(c) for c in content)}</{tag}>")


def void(tag: str, /, **attributes: object) -> Html:
    pairs = "".join(f' {k}="{esc(v)}"' for k, v in attributes.items())
    return Html(f"<{tag}{pairs}>")


def fill(template: Template, **values: object) -> Html:
    return Html(template.substitute({k: esc(v) for k, v in values.items()}))


def link(url: str, text: object) -> Html:
    return element("a", text, href=url)


def join(parts: list[Html]) -> Html:
    return Html("".join(parts))


LAYOUT = Template(
    """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>$title - AgentCellar</title>
<link rel="stylesheet" href="/static/style.css">
</head>
<body>
<header>
<span class="brand">AgentCellar</span>
<nav><a href="/">Agents</a> <a href="/pairs">Pairs</a></nav>
</header>
<main>
$body
</main>
<footer>Read-only view of the agents on this machine. It changes nothing.</footer>
</body>
</html>
"""
)


def page(title: str, *body: Html) -> Html:
    return fill(LAYOUT, title=title, body=join(list(body)))


def table(headers: tuple[str, ...], rows: list[list[object]]) -> Html:
    head = element("tr", *[element("th", h, scope="col") for h in headers])
    lines = [element("tr", *[element("td", cell) for cell in row]) for row in rows]
    inner = element("table", element("thead", head), element("tbody", *lines))
    return element("div", inner, cls="scroll", tabindex="0")


def badge(platform: str) -> Html:
    return element("span", platform, cls=f"badge {platform}")


def short(text: str) -> str:
    return text if len(text) <= DESCRIPTION_WIDTH else text[: DESCRIPTION_WIDTH - 1] + "…"


def agent_url(platform: str, name: str) -> str:
    return f"/agent/{platform}/{quote(name, safe='')}"


def agent_link(platform: str, name: str) -> Html:
    return link(agent_url(platform, name), name)


# -- request parsing ------------------------------------------------------------------------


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


def parse_query(text: str) -> Query:
    try:
        pairs = parse_qsl(text, keep_blank_values=True, max_num_fields=20)
    except ValueError as exc:
        raise Reject(400, "the query string is not valid") from exc
    found: dict[str, str] = {}
    for key, value in pairs:
        if key in found:
            raise Reject(400, f"the parameter {key!r} is repeated")
        found[key] = value
    query = Query(found.get("platform", ""), found.get("cellar", ""), found.get("q", ""))
    if query.platform not in ("", *PLATFORMS):
        raise Reject(400, "platform must be claude or codex")
    if query.cellar not in ("", "only", "not"):
        raise Reject(400, "cellar must be only or not")
    if len(query.q) > MAX_QUERY:
        raise Reject(400, f"the search text is longer than {MAX_QUERY} characters")
    return query


def split_target(target: str) -> tuple[list[str], Query]:
    path, _, query_text = target.partition("?")
    if not path.startswith("/") or len(path.encode("utf-8", "replace")) > MAX_PATH_BYTES:
        raise Reject(400, "the path is not acceptable")
    query = parse_query(query_text)
    if path == "/":
        return [], query
    segments = [unquote(s) for s in path[1:].split("/")]
    for index, segment in enumerate(segments):
        # A name is only looked up among loaded agents, never joined into a path: "/" is fine.
        slash_allowed = index == 2 and segments[0] == "agent"
        if ("/" in segment and not slash_allowed) or any(
            unicodedata.category(c) == "Cc" for c in segment
        ):
            raise Reject(400, "the path is not acceptable")
        if len(segment) > MAX_NAME:
            raise Reject(400, "a name in the path is too long")
    return segments, query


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


def load_view(home: Path) -> View:
    """Read sources and cellar now. A missing home is an empty state: nothing is created."""
    store = CellarFiles(home)
    if not home.is_dir():
        return View(store, [], True, [], [], resolve([], []), [], [])
    problems: list[str] = []
    try:
        loaded = load_agents(home)
        sources = load_sources(home)
    except SourceError as exc:
        problems.append(str(exc))
        loaded, sources = Loaded(True, [], []), []
    entries = read_cellar(store)
    resolution = resolve(loaded.agents, entries)
    counts = Counter((a.platform, Path(a.source_path).parent) for a in loaded.agents)
    registered = [(s, counts[(s.platform, Path(s.path))]) for s in sources]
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
    )


# -- pages ----------------------------------------------------------------------------------


def cellar_mark(in_cellar: bool, differs: bool) -> str:
    return "no" if not in_cellar else "yes, source differs" if differs else "yes"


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
            element("code", "agentcellar sources add PATH"),
            ", then reload this page.",
        )
    return element("p", "No agents were found in the registered sources.")


def keeps(agent_platform: str, in_cellar: bool, query: Query) -> bool:
    if query.platform and agent_platform != query.platform:
        return False
    return not (query.cellar == "only" and not in_cellar or query.cellar == "not" and in_cellar)


def rows_table(rows: list[Row]) -> Html:
    cells: list[list[object]] = [
        [
            agent_link(r.agent.platform, r.agent.name),
            badge(r.agent.platform),
            short(r.agent.description),
            "in cellar" if r.in_cellar else "",
            "source differs" if r.source_differs else "",
        ]
        for r in rows
    ]
    return table(("Name", "Platform", "Description", "Cellar", "Source"), cells)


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
        return element("p", "No agent matches this task.")
    cells: list[list[object]] = [
        [
            c.rank,
            c.name,
            join([link(agent_url(p, c.name), p) for p in c.platforms]),
            short(c.description),
            cellar_mark(c.in_cellar, c.source_differs),
        ]
        for c in result.candidates
    ]
    return join(
        [
            element("p", f"{len(result.candidates)} candidate(s) for ", element("q", query.q)),
            element("p", SCORE_NOTE, cls="muted"),
            table(("Rank", "Name", "Open on", "Description", "In cellar"), cells),
        ]
    )


def list_page(view: View, query: Query) -> Html:
    parts = [
        element("h1", "Agents"),
        element("p", summary_line(view)),
        search_form(query),
    ]
    if view.problems:
        parts.append(element("p", *view.problems, cls="error"))
    if not view.resolution.agents:
        parts.append(empty_state(view))
    elif query.q:
        parts.append(search_results(view, query))
    else:
        listing = build_listing(view.resolution.agents, [], view.resolution.state)
        rows = [r for r in listing.rows if keeps(r.agent.platform, r.in_cellar, query)]
        parts.append(rows_table(rows) if rows else element("p", "No agent matches these filters."))
    parts += [problems_section(view), sources_section(view)]
    return page("Agents", *parts)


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
    rows: list[list[object]] = [
        [link(f"{base}/v/{v.version}", f"version {v.version}"), v.timestamp, v.reason, v.sha256]
        for v in reversed(versions)
    ]
    return join([element("h2", "Versions"), table(("Version", "Time", "Reason", "SHA-256"), rows)])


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
    if len(copies) > 1:
        others = ", ".join(a.source_path for a in copies[1:])
        parts.append(element("p", f"Other source copies that differ: {others}"))
    return join(parts)


def detail_page(view: View, platform: str, name: str) -> Html:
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
    parts = [element("h1", name, " ", badge(platform))]
    if entry is not None and entry.problem:
        parts.append(element("p", f"This agent cannot be shown: {entry.problem}", cls="error"))
    agent = agents[0] if agents else None
    if agent is not None:
        parts += agent_body(agent, entry, copies)
        if len(agents) > 1:
            others = ", ".join(a.source_path for a in agents[1:])
            parts.append(element("p", f"Also defined in: {others}"))
    if entry is not None and not entry.damaged:
        parts.append(versions_section(view, entry))
        differing = [a for a in copies if a.content_hash != entry.sha256]
        if entry.agent is not None and differing:
            parts.append(compare_section(view, entry, differing))
    return page(name, *parts)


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


def version_page(view: View, platform: Platform, name: str, number: str) -> Html:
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


def pairs_page(view: View) -> Html:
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
        parts.append(element("p", "Every agent exists on both platforms, or has a recorded copy."))
    parts.append(element("h2", "Recorded replications"))
    if manifest:
        links: list[list[object]] = [
            [e.source_platform, e.source_name, e.path, e.cellar_version, e.time] for e in manifest
        ]
        parts.append(table(("From", "Name", "Created file", "Cellar version", "Time"), links))
    else:
        parts.append(element("p", "No replication is recorded."))
    return page("Pairs", *parts)


# -- routing --------------------------------------------------------------------------------


def error_response(status: int, message: str = "") -> Response:
    phrase = HTTPStatus(status).phrase
    body = page(
        f"{status} {phrase}",
        element("h1", f"{status} {phrase}"),
        element("p", message) if message else Html(""),
        element("p", link("/", "Back to the list")),
    )
    return status, HTML_TYPE, body.encode("utf-8", "replace")


def html_response(body: Html) -> Response:
    return 200, HTML_TYPE, body.encode("utf-8", "replace")


def dispatch(target: str, home: Path) -> Response:
    segments, query = split_target(target)
    if segments == ["static", "style.css"]:
        css = resources.files("agentcellar").joinpath("static", "style.css").read_bytes()
        return 200, CSS_TYPE, css
    if not segments:
        return html_response(list_page(load_view(home), query))
    if segments == ["pairs"]:
        return html_response(pairs_page(load_view(home)))
    if segments[0] == "agent" and len(segments) in (3, 5) and segments[1] in PLATFORMS:
        platform = cast(Platform, segments[1])
        if len(segments) == 3:
            return html_response(detail_page(load_view(home), platform, segments[2]))
        if segments[3] == "v":
            return html_response(version_page(load_view(home), platform, segments[2], segments[4]))
    raise Reject(404)


def route(target: str, home: Path | None = None) -> Response:
    """Answer a GET of `target` (path and query, as sent). No socket is involved."""
    try:
        return dispatch(target, home or agentcellar_home())
    except Reject as exc:
        return error_response(exc.status, exc.message)
    except Exception:  # the reader gets no detail; the owner gets it on stderr
        traceback.print_exc()
        return error_response(500)


class Handler(BaseHTTPRequestHandler):
    server_version = "AgentCellar"
    sys_version = ""

    def _send(self, response: Response, extra: tuple[tuple[str, str], ...] = ()) -> None:
        status, content_type, body = response
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for name, value in (*SECURITY_HEADERS, *extra):
            self.send_header(name, value)
        self.end_headers()
        if getattr(self, "command", None) != "HEAD":
            self.wfile.write(body)

    def do_GET(self) -> None:
        self._send(route(self.path))

    do_HEAD = do_GET

    def _refuse(self) -> None:
        length = self.headers.get("Content-Length", "")
        if length.isdigit():  # read what was sent, so the client sees the answer and not a reset
            self.rfile.read(min(int(length), 65536))
        self._send(error_response(405), (("Allow", "GET, HEAD"),))

    do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _refuse

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        self._send(error_response(code))

    def log_message(self, format: str, *args: object) -> None:
        pass


def make_server(port: int) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((HOST, port), Handler)
    server.daemon_threads = True
    return server


def run(port: int, open_browser: bool) -> int:
    try:
        server = make_server(port)
    except OSError as exc:
        print(f"error: cannot listen on {HOST}:{port}: {exc.strerror or exc}", file=sys.stderr)
        return 1
    url = f"http://{HOST}:{server.server_address[1]}/"
    print(f"AgentCellar is showing your agents at {url} (read-only, Ctrl+C to stop)", flush=True)
    if open_browser:
        try:
            webbrowser.open(url)
        except Exception:  # no browser is not a reason to stop
            pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
