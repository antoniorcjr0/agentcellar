"""Read-only web page on loopback (ADR 0011, 0013): the server, the routes and the headers.

Only GET and HEAD are served. The pages are in `ui_pages.py` and read the cellar without the lock,
so nothing here repairs, records or writes. The page runs no other program.
"""

import errno
import sys
import traceback
import unicodedata
import webbrowser
from collections.abc import Callable
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from typing import cast
from urllib.parse import parse_qsl, unquote

from agentcellar.models import PLATFORMS, Platform
from agentcellar.quality_rules import RULE_BY_ID
from agentcellar.quality_view import LEVEL_FILTERS
from agentcellar.sources import agentcellar_home
from agentcellar.ui_html import Html, Page, element, join, layout, link, page
from agentcellar.ui_map import agents_page, map_page, scope_section
from agentcellar.ui_pages import (
    MAX_QUERY,
    Query,
    Reject,
    View,
    detail_page,
    diff_page,
    load_view,
    pairs_page,
    preview_page,
    setup_page,
    status_page,
    version_page,
)
from agentcellar.ui_quality import (
    about_page,
    level_map,
    levels_of,
    load,
    quality_page,
    quality_section,
)

HOST = "127.0.0.1"
MAX_PATH_BYTES = 2048
MAX_NAME = 256
SECURITY_HEADERS = (
    ("Content-Security-Policy", "default-src 'self'"),
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "no-referrer"),
    ("Cache-Control", "no-store"),
)
HTML_TYPE = "text/html; charset=utf-8"
CSS_TYPE = "text/css; charset=utf-8"
PNG_TYPE = "image/png"
PNG_CACHE = "public, max-age=3600"  # ADR 0013 D4; pages and CSS stay no-store
ASSETS = {
    "style.css": CSS_TYPE,
    "logo-light.png": PNG_TYPE,
    "logo-dark.png": PNG_TYPE,
    "icon.png": PNG_TYPE,
}

Response = tuple[int, str, bytes]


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
    query = Query(
        found.get("platform", ""),
        found.get("cellar", ""),
        found.get("q", ""),
        found.get("from", ""),
        found.get("to", ""),
        found.get("level", ""),
        found.get("rule", ""),
        found.get("stale", ""),
        found.get("scope", ""),
    )
    if query.platform not in ("", *PLATFORMS):
        raise Reject(400, "platform must be claude or codex")
    if query.cellar not in ("", "only", "not"):
        raise Reject(400, "cellar must be only or not")
    if query.level not in ("", *LEVEL_FILTERS):
        raise Reject(400, "level must be L3, L2, L1, L0, L0 not reached or none")
    if query.rule not in ("", *RULE_BY_ID):
        raise Reject(400, "rule must be a rule id such as Q01")
    if query.scope not in ("", "global", "project"):
        raise Reject(400, "scope must be global or project")
    if query.stale not in ("", "only"):
        raise Reject(400, "stale must be only")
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


# -- routing --------------------------------------------------------------------------------


def error_response(status: int, message: str = "", home: Path | None = None) -> Response:
    phrase = HTTPStatus(status).phrase
    shown = page(
        f"{status} {phrase}",
        "",
        element("h1", f"{status} {phrase}"),
        element("p", message) if message else Html(""),
        element("p", link("/", "Back to the list")),
    )
    return status, HTML_TYPE, layout(home or agentcellar_home(), shown).encode("utf-8", "replace")


def html_response(shown: Page, home: Path) -> Response:
    return 200, HTML_TYPE, layout(home, shown).encode("utf-8", "replace")


def asset_response(name: str) -> Response:
    content_type = ASSETS.get(name)
    if content_type is None:
        raise Reject(404)
    return 200, content_type, resources.files("agentcellar").joinpath("static", name).read_bytes()


def dispatch(target: str, home: Path) -> Response:
    segments, query = split_target(target)
    if segments[:1] == ["static"] and len(segments) == 2:
        return asset_response(segments[1])
    pages: dict[str, Callable[[View], Page]] = {
        "pairs": pairs_page,
        "status": status_page,
        "setup": lambda view: setup_page(view, home),
    }
    if segments == ["map"]:
        view = load_view(home)
        return html_response(map_page(view, query, level_map(view, home)), home)
    if segments == ["quality"]:
        return html_response(quality_page(load_view(home), home, query), home)
    if segments == ["quality", "about"]:
        return html_response(about_page(), home)
    if not segments:
        view = load_view(home)
        data = load(view, home)  # the one map of this request (ADR 0025 D5)
        return html_response(agents_page(view, data.found, query, levels_of(data)), home)
    if len(segments) == 1 and segments[0] in pages:
        return html_response(pages[segments[0]](load_view(home)), home)
    if segments[0] == "agent" and len(segments) in (3, 4, 5) and segments[1] in PLATFORMS:
        platform, name = cast(Platform, segments[1]), segments[2]
        shape = tuple(segments[3:4])
        if len(segments) == 3:
            view = load_view(home)
            scope = join(
                [scope_section(view, platform, name), quality_section(view, home, platform, name)]
            )
            return html_response(detail_page(view, platform, name, scope), home)
        if shape == ("diff",) and len(segments) == 4:
            return html_response(diff_page(load_view(home), platform, name, query), home)
        if shape == ("v",) and len(segments) == 5:
            return html_response(version_page(load_view(home), platform, name, segments[4]), home)
        if shape == ("to",) and len(segments) == 5:
            return html_response(preview_page(load_view(home), platform, name, segments[4]), home)
    raise Reject(404)


def route(target: str, home: Path | None = None) -> Response:
    """Answer a GET of `target` (path and query, as sent). No socket is involved."""
    home = home or agentcellar_home()
    try:
        return dispatch(target, home)
    except Reject as exc:
        return error_response(exc.status, exc.message, home)
    except Exception:  # the reader gets no detail; the owner gets it on stderr
        traceback.print_exc()
        return error_response(500, "", home)


class Handler(BaseHTTPRequestHandler):
    server_version = "AgentCellar"
    sys_version = ""

    def _send(self, response: Response, extra: tuple[tuple[str, str], ...] = ()) -> None:
        status, content_type, body = response
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        headers = dict(SECURITY_HEADERS)
        if content_type == PNG_TYPE:
            headers["Cache-Control"] = PNG_CACHE
        for name, value in (*headers.items(), *extra):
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


def run(port: int, open_browser: bool, ask_open: Callable[[], bool] | None = None) -> int:
    try:
        server = make_server(port)
    except OSError as exc:
        reason = exc.strerror or str(exc)
        if exc.errno == errno.EADDRINUSE:
            hint = f", e.g. --port {port + 1}" if port < 65535 else ""
            reason = f"port {port} is busy. Choose another with --port{hint}"
        print(f"error: cannot listen on {HOST}:{port}: {reason}", file=sys.stderr)
        return 1
    url = f"http://{HOST}:{server.server_address[1]}/"
    print(f"AgentCellar is showing your agents at {url} (read-only, Ctrl+C to stop)", flush=True)
    if open_browser and (ask_open is None or ask_open()):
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
