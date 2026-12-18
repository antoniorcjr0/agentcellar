"""The read-only web page (POC-06, ADR 0011). Fixture agents only; nothing outside tmp_path."""

import ast
import errno
import html
import http.client
import inspect
import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path

import pytest

import agentcellar.ui as ui
import agentcellar.ui_html as ui_html
import agentcellar.ui_map as ui_map
import agentcellar.ui_pages as ui_pages
import agentcellar.ui_quality as ui_quality
from agentcellar.cellar import cellar_key
from agentcellar.cellar_files import CellarFiles
from agentcellar.cli import build_parser
from conftest import (
    cellar_path,
    cellar_versions,
    claude_text,
    codex_text,
    make_folder,
    snapshot,
)

HOSTILE_NAME = "<script>alert(1)"
HOSTILE_DESCRIPTION = "<script>alert(2) see http://evil.example/x"


@dataclass
class World:
    claude: Path
    codex: Path
    texts: list[str]  # the three versions of cellared-one, oldest first


@pytest.fixture
def world(env) -> World:
    claude = make_folder(
        env.root / "claude",
        {
            "cellared-one.md": claude_text("cellared-one", "Reviews database migrations."),
            "cellared-changed.md": claude_text("cellared-changed", "Handles beta work."),
            "plain-claude.md": claude_text("plain-claude", "Writes release notes."),
            "hostile.md": claude_text(HOSTILE_NAME, HOSTILE_DESCRIPTION, "<b>bold</b> body\n"),
        },
    )
    codex = make_folder(
        env.root / "codex", {"codex-only.toml": codex_text("codex-only", "Plans a trip.")}
    )
    assert env.run("sources", "add", str(claude))[0] == 0
    assert env.run("sources", "add", str(codex))[0] == 0
    assert env.run("adopt", "cellared-one")[0] == 0
    assert env.run("adopt", "cellared-changed")[0] == 0
    texts = [(claude / "cellared-one.md").read_text(encoding="utf-8")]
    for number in (2, 3):
        text = claude_text("cellared-one", f"Reviews database migrations, edit {number}.")
        cellar_path(env, "claude", "cellared-one").write_text(text, encoding="utf-8")
        assert env.run("status")[0] == 0  # records the hand edit as a new version
        texts.append(text)
    (claude / "cellared-changed.md").write_text(
        claude_text("cellared-changed", "Edited in the source."), encoding="utf-8"
    )
    assert len(cellar_versions(env, "claude", "cellared-one")) == 3
    return World(claude, codex, texts)


def get(target: str, home: Path) -> tuple[int, str]:
    status, _, body = ui.route(target, home)
    return status, body.decode("utf-8")


def hrefs(body: str) -> list[str]:
    return [html.unescape(h) for h in re.findall(r'href="([^"]*)"', body)]


@pytest.fixture
def live(env):
    server = ui.make_server(0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


def fetch(server, target: str, method: str = "GET") -> tuple[int, dict[str, str], bytes]:
    connection = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
    try:
        connection.request(method, target)
        response = connection.getresponse()
        return response.status, dict(response.getheaders()), response.read()
    finally:
        connection.close()


def crawl(home: Path) -> dict[str, str]:
    """Every page reachable from `/` by links, with its body."""
    pages: dict[str, str] = {}
    queue = ["/"]
    while queue:
        target = queue.pop()
        if target in pages or target.startswith("/static/"):
            continue
        status, body = get(target, home)
        assert status == 200, target
        pages[target] = body
        # a browser never sends the fragment of a link
        queue += [
            h.split("#")[0] for h in hrefs(body) if h.startswith("/") and not h.startswith("//")
        ]
    return pages


# -- R1 server ------------------------------------------------------------------------------


def test_every_route_answers(world, live):
    hostile = ui_html.agent_url("claude", HOSTILE_NAME)
    for target in [
        "/",
        "/pairs",
        "/agent/claude/cellared-one",
        "/agent/claude/cellared-one/v/1",
        "/agent/codex/codex-only",
        hostile,
        "/static/style.css",
        "/?platform=codex",
        "/?q=database+migrations",
    ]:
        status, headers, body = fetch(live, target)
        assert status == 200, target
        assert "charset=utf-8" in headers["Content-Type"]
        assert body


def test_source_added_after_start_appears(env, live):
    status, _, body = fetch(live, "/")
    assert status == 200
    assert "agentcellar sources add" in body.decode()
    folder = make_folder(env.root / "late", {"latecomer.md": claude_text("latecomer")})
    assert env.run("sources", "add", str(folder))[0] == 0
    assert "latecomer" in fetch(live, "/")[2].decode()


def test_server_address_is_loopback(live):
    assert live.server_address[0] == "127.0.0.1"
    assert inspect.signature(ui.make_server).parameters.keys() == {"port"}
    assert ui.HOST == "127.0.0.1"


def test_non_loopback_address_refused(live):
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("192.0.2.1", 9))  # a UDP connect sends nothing; it only picks a route
        address = probe.getsockname()[0]
    except OSError:
        pytest.skip("this host has no other address")
    finally:
        probe.close()
    if address.startswith("127."):
        pytest.skip("this host has no other address")
    with (
        pytest.raises(OSError),
        socket.create_connection((address, live.server_address[1]), timeout=3),
    ):
        pass


def test_port_in_use_message(live, capsys):
    assert ui.run(live.server_address[1], False) == 1
    lines = capsys.readouterr().err.strip().splitlines()
    assert len(lines) == 1 and lines[0].startswith("error: cannot listen on 127.0.0.1:")
    assert "busy" in lines[0] and "--port" in lines[0]


def test_ui_command_parses():
    parser = build_parser()
    assert parser.parse_args(["ui"]).port == 8765
    args = parser.parse_args(["ui", "--port", "0", "--no-open"])
    assert (args.port, args.no_open) == (0, True)
    for bad in ("70000", "-1", "x"):
        with pytest.raises(SystemExit) as raised:
            parser.parse_args(["ui", "--port", bad])
        assert raised.value.code == 2


# -- R2 list --------------------------------------------------------------------------------


def listed(body: str) -> set[str]:
    return {h for h in hrefs(body) if h.startswith("/agent/")}


def test_filter_platform(env, world):
    _, body = get("/?platform=codex", env.cellar)
    assert listed(body) == {"/agent/codex/codex-only"}
    _, body = get("/?platform=claude", env.cellar)
    assert "/agent/claude/plain-claude" in listed(body)
    assert "/agent/codex/codex-only" not in listed(body)


def test_filter_cellar_only(env, world):
    _, body = get("/?cellar=only", env.cellar)
    assert listed(body) == {"/agent/claude/cellared-one", "/agent/claude/cellared-changed"}


def test_filter_cellar_not(env, world):
    _, body = get("/?cellar=not&platform=claude", env.cellar)
    assert "/agent/claude/plain-claude" in listed(body)
    assert "/agent/claude/cellared-one" not in listed(body)


def test_search_ranked_with_score_note(env, world):
    status, body = get("/?q=database+migrations", env.cellar)
    assert status == 200
    assert ui_pages.SCORE_NOTE in body
    assert '<th scope="col">Rank</th>' in body
    assert "/agent/claude/cellared-one" in listed(body)
    _, narrowed = get("/?q=database+migrations&cellar=not", env.cellar)
    assert "/agent/claude/cellared-one" not in listed(narrowed)


def test_search_open_on_links_are_separated(env, world):
    (world.codex / "plain-claude.toml").write_text(
        codex_text("plain-claude", "Writes release notes."), encoding="utf-8"
    )
    status, body = get("/?q=release+notes", env.cellar)
    assert status == 200
    assert "claude</a> <a" in body


def test_search_no_match(env, world):
    status, body = get("/?q=zzzqqq", env.cellar)
    assert status == 200
    assert "No agent matches this task." in body
    assert listed(body) == set()


def test_summary_numbers(env, world):
    _, body = get("/", env.cellar)
    assert (
        "No agents placed on the map: 0 global, 0 only in projects, across 0 projects "
        "(global agents with a project copy: 0; 0 files counting worktree copies)"
    ) in body
    assert "Also listed: 5 in other registered folders, 0 only in the cellar" in body
    assert "(2 in the cellar in all)" in body


def test_empty_state_names_sources_add(env):
    assert get("/", env.cellar)[0] == 200  # a missing home
    assert not env.cellar.exists()  # nothing is created
    env.cellar.mkdir()
    status, body = get("/", env.cellar)
    assert status == 200 and "agentcellar sources add PATH" in body
    assert get("/pairs", env.cellar)[0] == 200
    assert snapshot(env.cellar) == {}


@pytest.mark.parametrize(
    "query",
    [
        "platform=amiga",
        "cellar=maybe",
        "q=a&q=b",
        "platform=claude&platform=codex",
        "q=" + "x" * 501,
        "q=%20%20",
    ],
)
def test_bad_query_parameter_400(env, world, query):
    assert get("/?" + query, env.cellar)[0] == 400


def test_empty_filter_means_any(env, world):
    _, everything = get("/", env.cellar)
    status, body = get("/?platform=&cellar=&q=", env.cellar)
    assert status == 200
    assert listed(body) == listed(everything)
    assert "/agent/codex/codex-only" in listed(body)


def test_unknown_parameter_ignored(env, world):
    _, everything = get("/", env.cellar)
    status, body = get("/?colour=red&platform=codex", env.cellar)
    assert status == 200
    assert listed(body) == {"/agent/codex/codex-only"}
    assert listed(get("/?colour=red", env.cellar)[1]) == listed(everything)


def test_differs_mark(env, world):
    _, body = get("/?cellar=only", env.cellar)
    assert "source differs" in body
    _, plain = get("/?cellar=not&platform=claude", env.cellar)
    assert "source differs" not in plain


def test_long_description_is_shortened_in_list_only(env):
    long = "word " * 60
    make_folder(env.root / "long", {"long.md": claude_text("long-one", long.strip())})
    assert env.run("sources", "add", str(env.root / "long"))[0] == 0
    _, body = get("/", env.cellar)
    assert "…" in body and long.strip() not in body
    assert long.strip() in get("/agent/claude/long-one", env.cellar)[1]


# -- R3 detail ------------------------------------------------------------------------------


def pre_text(body: str) -> list[str]:
    return [html.unescape(t) for t in re.findall(r"<pre>(.*?)</pre>", body, re.DOTALL)]


def test_detail_source_only(env, world):
    status, body = get("/agent/claude/plain-claude", env.cellar)
    assert status == 200
    assert "Writes release notes." in body
    assert "Not in the cellar." in body
    assert str(world.claude / "plain-claude.md") in body
    assert "<h2>Versions</h2>" not in body
    assert "Instructions." in pre_text(body)[0]


def test_detail_cellared_three_versions(env, world):
    _, body = get("/agent/claude/cellared-one", env.cellar)
    positions = [body.index(f"/agent/claude/cellared-one/v/{n}") for n in (3, 2, 1)]
    assert positions == sorted(positions)
    for number, text in enumerate(world.texts, start=1):
        status, page = get(f"/agent/claude/cellared-one/v/{number}", env.cellar)
        assert status == 200
        assert pre_text(page) == [text]
    assert get("/agent/claude/cellared-one/v/4", env.cellar)[0] == 404
    assert get("/agent/claude/plain-claude/v/1", env.cellar)[0] == 404


def test_detail_name_with_slash(env, world):
    text = claude_text("team/reviewer", "Reviews team work.")
    make_folder(env.root / "slashed", {"team-reviewer.md": text})
    assert env.run("sources", "add", str(env.root / "slashed"))[0] == 0
    assert env.run("adopt", "team/reviewer")[0] == 0
    _, body = get("/", env.cellar)
    link = "/agent/claude/team%2Freviewer"
    assert link in listed(body)
    status, page = get(link, env.cellar)
    assert status == 200 and "Reviews team work." in page
    status, version = get(link + "/v/1", env.cellar)
    assert status == 200 and pre_text(version) == [text]
    assert get("/agent/claude/x%2Fy", env.cellar)[0] == 404
    assert get("/agent/claude/x%2Fy/v/1", env.cellar)[0] == 404


def test_detail_differs_side_by_side(env, world):
    _, body = get("/agent/claude/cellared-changed", env.cellar)
    assert "Cellar, version 1" in body
    assert f"Source: {world.claude / 'cellared-changed.md'}" in body
    cellar_side, source_side = pre_text(body)[-2:]
    assert "Handles beta work." in cellar_side
    assert "Edited in the source." in source_side


def test_detail_hostile_name_and_description(env, world):
    for target in ("/", ui_html.agent_url("claude", HOSTILE_NAME)):
        status, body = get(target, env.cellar)
        assert status == 200
        assert "<script" not in body and "<b>" not in body
        assert "&lt;script&gt;alert(1)" in body
    _, detail = get(ui_html.agent_url("claude", HOSTILE_NAME), env.cellar)
    assert "&lt;script&gt;alert(2)" in detail
    assert pre_text(detail)[0] == "<b>bold</b> body\n"


def test_detail_damaged_record_isolated(env, world):
    key = cellar_key("cellared-changed")
    record = next((env.cellar / "history/agents/claude" / key).glob("v1.json"))
    record.write_text("{", encoding="utf-8")
    status, body = get("/agent/claude/cellared-changed", env.cellar)
    assert status == 200 and "cannot read the version record" in body
    assert get("/agent/claude/cellared-one", env.cellar)[0] == 200
    status, listing = get("/", env.cellar)
    assert status == 200 and "Problems" in listing
    assert get("/pairs", env.cellar)[0] == 200


def test_detail_missing_cellar_file_shows_reason(env, world):
    cellar_path(env, "claude", "cellared-one").unlink()
    status, body = get("/agent/claude/cellared-one", env.cellar)
    assert status == 200 and "the cellar file is missing" in body
    assert "/agent/claude/cellared-one/v/3" in body


def test_detail_same_name_in_two_folders(env, world):
    other = make_folder(env.root / "other", {"p.md": claude_text("plain-claude", "Second.")})
    assert env.run("sources", "add", str(other))[0] == 0
    _, body = get("/agent/claude/plain-claude", env.cellar)
    assert f"Also defined in: {other / 'p.md'}" in body


# -- R4 pairs -------------------------------------------------------------------------------


def test_pairs_unpaired_with_command_text(env, world):
    _, body = get("/pairs", env.cellar)
    assert "<code>agentcellar replicate plain-claude --to codex</code>" in body
    assert "<code>agentcellar replicate codex-only --to claude</code>" in body
    assert (
        "agentcellar replicate &#x27;&lt;script&gt;alert(1)&#x27; --to codex" in body
    )  # quoted, escaped
    assert "<script" not in body


def test_pairs_paired_not_listed(env, world):
    make_folder(env.root / "pair", {"plain-claude.toml": codex_text("plain-claude")})
    assert env.run("sources", "add", str(env.root / "pair"))[0] == 0
    _, body = get("/pairs", env.cellar)
    assert "replicate plain-claude" not in body


def write_manifest(env, created: Path) -> None:
    entry = {
        "path": str(created),
        "sha256": "0" * 64,
        "source_platform": "claude",
        "source_name": "plain-claude",
        "cellar_version": 1,
        "plan_id": "a" * 32,
        "time": "2026-12-15T10:00:00Z",
    }
    (env.cellar / "manifest.json").write_text(json.dumps({"files": [entry]}), encoding="utf-8")


def test_pairs_manifest_link_listed(env, world):
    created = make_folder(env.root / "tool", {"plain-claude.toml": "x = 1\n"}) / "plain-claude.toml"
    write_manifest(env, created)
    _, body = get("/pairs", env.cellar)
    assert "replicate plain-claude" not in body  # linked by the manifest
    assert str(created) in body and "2026-12-15T10:00:00Z" in body


def test_pairs_damaged_manifest_is_an_error_on_that_page(env, world):
    (env.cellar / "manifest.json").write_text("{", encoding="utf-8")
    status, body = get("/pairs", env.cellar)
    assert status == 200 and "cannot read the manifest" in body
    assert get("/", env.cellar)[0] == 200


def test_no_form_or_button_except_get_search(env, world):
    write_manifest(env, env.root / "missing.toml")
    pages = crawl(env.cellar)
    assert len(pages) > 5
    for target, body in pages.items():
        assert "<button" not in body, target
        forms = re.findall(r"<form[^>]*>", body)
        assert all('method="get"' in f for f in forms), target
        if target == "/":
            assert forms == ['<form method="get" action="/" class="search">']
        assert not re.search(r"<input[^>]*type=\"(?!search|submit)", body), target


# -- R5 safety ------------------------------------------------------------------------------

HOSTILE_PATHS = [
    "/agent/claude/..",
    "/agent/claude/../../etc/passwd",
    "/agent/claude/%2e%2e",
    "/agent/claude/%2e%2e%2f%2e%2e%2fsecret.txt",
    "/agent/claude/a%2fb",
    "/agent/claude/a%2Fb/v/1",
    "/agent%2fclaude/a",
    "/agent/claude%2fx/a",
    "/agent/claude/cellared-one/v%2f1",
    "/agent/claude/%00",
    "/agent/claude/cellared-one%00",
    "/agent/claude/cellared-one/v/%00",
    "/agent/claude/%0d%0aX-Injected:1",
    "/agent/claude/a%5cb",
    "/agent/claude/..%5c..%5csecret.txt",
    "/agent/claude/" + "a" * 5000,
    "/agent/claude/" + "a" * 300,
    "/" + "a" * 5000,
    "/agent/amiga/cellared-one",
    "/agent/claude/unknown-agent",
    "/agent/claude/cellared-one/v/abc",
    "/agent/claude/cellared-one/v/-1",
    "/agent/claude/cellared-one/v/99",
    "/agent/claude/cellared-one/v/1x",
    "/agent/claude/cellared-one/v/" + "9" * 40,
    "/agent/claude/cellared-one/w/1",
    "/agent/claude/cellared-one/v/1/extra",
    "//",
    "//etc/passwd",
    "///",
    "/pairs/",
    "/agent/",
    "/agent/claude",
    "/agent/claude/cellared-one/",
    "/static/",
    "/static/../style.css",
    "/static/%2e%2e/ui.py",
    "/static/style.css/x",
    "/static/other.css",
    "/pairs%2f",
    "no-slash",
    "/agent/claude/%ff%fe",
]


@pytest.mark.parametrize("target", HOSTILE_PATHS)
def test_hostile_paths(env, world, target):
    (env.root / "secret.txt").write_text("CANARY-SECRET", encoding="utf-8")
    status, body = get(target, env.cellar)
    assert status in (400, 404), target
    for outside in ("CANARY-SECRET", "root:", "import "):
        assert outside not in body


def test_hostile_paths_over_the_socket(env, world, live):
    for target in ("/agent/claude/%2e%2e%2fsecret.txt", "/agent/claude/" + "a" * 5000):
        assert fetch(live, target)[0] in (400, 404)


def test_security_headers_on_every_route(env, world, live, monkeypatch, capsys):
    monkeypatch.setattr(ui, "pairs_page", lambda view: 1 / 0)
    cases = [
        ("GET", "/", 200),
        ("GET", "/agent/claude/%00", 400),
        ("GET", "/nope", 404),
        ("POST", "/", 405),
        ("GET", "/pairs", 500),
        ("GET", "/static/style.css", 200),
        ("HEAD", "/", 200),
    ]
    for method, target, expected in cases:
        status, headers, body = fetch(live, target, method)
        assert status == expected, (method, target)
        assert headers["Content-Security-Policy"] == "default-src 'self'"
        assert headers["X-Content-Type-Options"] == "nosniff"
        assert headers["Referrer-Policy"] == "no-referrer"
        assert "charset=utf-8" in headers["Content-Type"]
        if status == 500:
            assert b"ZeroDivisionError" not in body and b"Traceback" not in body
            assert b'File "' not in body  # the footer shows the home path, never a trace
    assert "ZeroDivisionError" in capsys.readouterr().err


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH", "OPTIONS"])
def test_other_methods_405(env, world, live, method):
    for target in (
        "/",
        "/pairs",
        "/map",
        "/agent/claude/cellared-one",
        "/static/style.css",
        "/nope",
    ):
        status, headers, _ = fetch(live, target, method)
        assert status == 405, target
        assert headers["Allow"] == "GET, HEAD"
    connection = http.client.HTTPConnection("127.0.0.1", live.server_address[1], timeout=10)
    connection.request(method, "/", body=b"x=1", headers={"Content-Type": "text/plain"})
    assert connection.getresponse().status == 405
    connection.close()


def test_head_has_no_body(env, world, live):
    get_status, get_headers, get_body = fetch(live, "/")
    status, headers, body = fetch(live, "/", "HEAD")
    assert (status, body) == (get_status, b"")
    assert headers["Content-Length"] == get_headers["Content-Length"] == str(len(get_body))


WRITING_NAMES = {
    "locked_session",
    "locked_cellar",
    "atomic_write",
    "write_manifest",
    "save_plan",
    "load_plan",
    "apply_plan",
    "make_plan",
    "adopt",
    "restore",
    "record",
    "detect_edits",
    "add_source",
    "remove_source",
}
WRITING_CALLS = {"write_text", "write_bytes", "unlink", "mkdir", "replace", "rename", "rmtree"}


UI_MODULES = (ui, ui_html, ui_map, ui_pages, ui_quality)


def ui_trees() -> list[ast.Module]:
    return [ast.parse(Path(m.__file__).read_text(encoding="utf-8")) for m in UI_MODULES]


def test_every_route_is_get():
    for tree in ui_trees():
        check_no_writes(tree)
    handlers = {n for n in dir(ui.Handler) if n.startswith("do_")}
    assert handlers == {
        "do_GET",
        "do_HEAD",
        "do_POST",
        "do_PUT",
        "do_DELETE",
        "do_PATCH",
        "do_OPTIONS",
    }
    assert ui.Handler.do_POST is ui.Handler._refuse and ui.Handler.do_HEAD is ui.Handler.do_GET


def check_no_writes(tree: ast.Module) -> None:
    imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
    assert imported & WRITING_NAMES == set()
    called = {
        n.func.attr
        for n in ast.walk(tree)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
    }
    assert called & WRITING_CALLS == set()
    opened = [
        n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "open"
    ]
    assert opened == []


def test_crawl_changes_no_file(env, world):
    (env.home / ".claude").mkdir()
    (env.home / ".claude" / "agents.md").write_text("tool file", encoding="utf-8")
    write_manifest(env, env.root / "missing.toml")
    before = snapshot(env.root)
    pages = crawl(env.cellar)
    assert any("/v/" in target for target in pages) and "/pairs" in pages
    for target in ("/static/style.css", "/nope", "/?q=database", "/?cellar=only"):
        get(target, env.cellar)
    assert snapshot(env.root) == before


# -- R6 usability ---------------------------------------------------------------------------


def test_every_page_has_title_lang_viewport(env, world):
    bodies = list(crawl(env.cellar).values())
    bodies += [get(t, env.cellar)[1] for t in ("/nope", "/?platform=x", "/agent/claude/%00")]
    for body in bodies:
        assert re.search(r"<title>[^<]+ - AgentCellar</title>", body)
        assert '<html lang="en">' in body
        assert '<meta name="viewport" content="width=device-width, initial-scale=1">' in body
        assert "<style" not in body and " style=" not in body and "<script" not in body


def test_no_external_reference(env, world):
    pages = list(crawl(env.cellar).values())
    css = ui.route("/static/style.css", env.cellar)[2].decode()
    for body in pages:
        for value in re.findall(r'(?:src|srcset|href|action)="([^"]*)"', body):
            assert not re.match(r"(?:https?:|//)", value), value
    for value in re.findall(r"url\(\s*['\"]?([^'\")]*)", css) + re.findall(r"@import\s+(\S+)", css):
        assert not re.match(r"['\"]?(?:https?:|//)", value), value
    assert "http://evil.example/x" in "".join(pages)  # agent text stays text


def test_ui_has_no_outbound_client():
    names = set()
    for tree in ui_trees():
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names.update(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                names.add(node.module)
    forbidden = {
        "urllib.request",
        "http.client",
        "ftplib",
        "smtplib",
        "socket",
        "requests",
        "subprocess",  # ADR 0013 D2: the page runs no program
        "agentcellar.init_env",  # it runs the tools' `mcp` commands
    }
    assert names & forbidden == set()


def test_list_500_agents_under_two_seconds(env, live):
    files = {
        f"agent-{i}.md": claude_text(f"agent-{i}", f"Does task {i} with widgets")
        for i in range(500)
    }
    make_folder(env.root / "many", files)
    assert env.run("sources", "add", str(env.root / "many"))[0] == 0
    CellarFiles(env.cellar)  # reading must not need the lock
    start = time.perf_counter()
    status, _, body = fetch(live, "/")
    elapsed = time.perf_counter() - start
    print(f"\n500 agents: list page in {elapsed:.3f} s, {len(body)} bytes")
    assert status == 200 and b"Also listed: 500 in other registered folders" in body
    assert elapsed < 2


# -- stage A (ADR 0013) ---------------------------------------------------------------------

STATIC = Path(ui.__file__).parent / "static"
REPO = Path(__file__).resolve().parent.parent
RICH = (
    "---\nname: rich-one\ndescription: Needs many settings.\nmodel: sonnet\n"
    "effort: high\ntools: Read, Grep\npermissionMode: plan\n---\nBody text.\n"
)


def cells(body: str) -> list[list[str]]:
    """The text of every table row, one list of cell texts per row."""
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", body, re.DOTALL)
    return [
        [
            html.unescape(re.sub(r"<[^>]+>", "", c))
            for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", r, re.DOTALL)
        ]
        for r in rows
    ]


def all_targets(env) -> list[str]:
    return [t for t in crawl(env.cellar) if t != "/"]


def stage_a_routes(world) -> list[str]:
    return [
        "/",
        "/pairs",
        "/map",
        "/status",
        "/setup",
        "/agent/claude/cellared-one",
        "/agent/claude/cellared-one/v/2",
        "/agent/claude/cellared-one/to/codex",
        "/agent/claude/cellared-one/diff?from=1&to=3",
        "/agent/claude/cellared-changed/diff?from=cellar&to=source",
        "/agent/codex/codex-only/to/claude",
        ui_html.agent_url("claude", HOSTILE_NAME) + "/to/codex",
    ]


# -- R1 design system -----------------------------------------------------------------------


def css_text() -> str:
    return re.sub(r"/\*.*?\*/", "", (STATIC / "style.css").read_text(encoding="utf-8"), flags=re.S)


def declarations(block: str) -> dict[str, str]:
    return {k: v.strip() for k, v in re.findall(r"(--[\w-]+)\s*:\s*([^;]+);", block)}


def themes() -> dict[str, dict[str, str]]:
    css = css_text()
    light = declarations(re.search(r":root\s*\{(.*?)\}", css, re.S).group(1))
    dark_block = re.search(
        r"@media\s*\(prefers-color-scheme:\s*dark\)\s*\{\s*:root\s*\{(.*?)\}", css, re.S
    ).group(1)
    return {"light": light, "dark": {**light, **declarations(dark_block)}}


def luminance(color: str) -> float:
    channels = [int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(a: str, b: str) -> float:
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_contrast_pairs():
    for theme, values in themes().items():
        colors = {k: v for k, v in values.items() if re.fullmatch(r"#[0-9a-fA-F]{6}", v)}
        texts = [k for k in colors if k.startswith(("--text", "--link"))]
        backgrounds = [k for k in colors if k.startswith("--bg")]
        strokes = [k for k in colors if k.startswith(("--line", "--fill"))]
        assert texts and backgrounds and strokes
        for text in texts:
            for background in backgrounds:
                ratio = contrast(colors[text], colors[background])
                assert ratio >= 4.5, f"{theme}: {text} on {background} is {ratio:.2f}:1"
        for stroke in strokes:
            for background in backgrounds:
                ratio = contrast(colors[stroke], colors[background])
                assert ratio >= 3, f"{theme}: {stroke} on {background} is {ratio:.2f}:1"


def test_stylesheet_follows_the_color_convention():
    css = css_text()
    light = themes()["light"]
    dark_only = {k for k in themes()["dark"] if k not in light}
    assert dark_only == set()  # the dark block overrides, it does not invent
    color_keys = {k for k, v in light.items() if v.startswith("#")}
    dark_block = re.search(r"prefers-color-scheme:\s*dark\)\s*\{\s*:root\s*\{(.*?)\}", css, re.S)
    assert color_keys <= set(declarations(dark_block.group(1)))  # every color has a dark value
    outside = re.sub(r":root\s*\{.*?\}", "", css, flags=re.S)
    assert re.findall(r"#[0-9a-fA-F]{3,8}\b", outside) == []  # no literal in a rule
    brand = [k for k, v in light.items() if v.lower() == "#079773"]
    assert brand and all(k.startswith("--fill") for k in brand)  # never small text
    assert ":focus-visible" in css and "@media (max-width" in css


def test_every_route_has_frame(env, world):
    for target in stage_a_routes(world) + ["/nope", "/?platform=x", "/agent/claude/%00"]:
        status, body = get(target, env.cellar)
        assert status in (200, 400, 404), target
        assert '<html lang="en">' in body
        assert re.search(r"<title>[^<]+ - AgentCellar</title>", body), target
        for tag in ("<header>", '<nav aria-label="Main">', '<main id="main">', "<footer>"):
            assert tag in body, (target, tag)
        assert body.count("<h1") == 1, target
        assert body.index('href="#main"') < body.index("<header>"), target  # skip link first
        assert all('scope="col"' in t for t in re.findall(r"<th[ >][^>]*>?", body)), target
        assert body.count('aria-current="page"') <= 1
        assert 'rel="icon"' in body and "/static/icon.png" in body


def test_header_has_both_logos_and_the_version(env, world):
    _, body = get("/status", env.cellar)
    assert '<source srcset="/static/logo-dark.png" media="(prefers-color-scheme: dark)">' in body
    assert 'src="/static/logo-light.png" alt="AgentCellar"' in body
    assert "AgentCellar home: <code>" in body
    from agentcellar import __version__

    assert f"v{__version__}" in body
    assert '<a href="/status" aria-current="page">Status</a>' in body


# -- R2 agents page -------------------------------------------------------------------------


def test_agents_page_marks_platforms_and_cellar(env, world):
    _, body = get("/", env.cellar)
    assert '<span class="badge claude">claude</span>' in body
    assert '<span class="mark ok">in cellar</span>' in body
    assert '<span class="mark warn">source differs</span>' in body
    assert "<script" not in body


def test_empty_states(env):
    env.cellar.mkdir()
    # no sources
    _, body = get("/", env.cellar)
    assert "<code>agentcellar sources add PATH</code>" in body and "agentcellar init" in body
    # sources, but no agent after the filters
    make_folder(env.root / "c", {"a.md": claude_text("alpha", "Does alpha work.")})
    assert env.run("sources", "add", str(env.root / "c"))[0] == 0
    _, body = get("/?platform=codex", env.cellar)
    assert "No agent matches these filters." in body
    assert "<code>agentcellar sources add PATH</code>" in body
    # a search with no match
    _, body = get("/?q=zzzqqq", env.cellar)
    assert "<code>agentcellar sources add PATH</code>" in body
    # an empty cellar
    _, body = get("/status", env.cellar)
    assert "The cellar is empty." in body and "<code>agentcellar adopt NAME</code>" in body
    # nothing on one platform only
    make_folder(env.root / "d", {"a.toml": codex_text("alpha", "Does alpha work.")})
    assert env.run("sources", "add", str(env.root / "d"))[0] == 0
    _, body = get("/pairs", env.cellar)
    assert "<code>agentcellar replicate NAME --to codex</code>" in body
    _, body = get("/status", env.cellar)
    assert "Every agent exists on both platforms" in body
    # no folder holds an agent
    (env.root / "c" / "a.md").unlink()
    (env.root / "d" / "a.toml").unlink()
    _, body = get("/", env.cellar)
    assert "<code>agentcellar sources list</code>" in body


# -- R3 why it matched ----------------------------------------------------------------------


def test_search_page_shows_why(env, world):
    _, body = get("/?q=database+migrations", env.cellar)
    assert '<th scope="col">Why it matched</th>' in body
    assert "matched: description (database, migrations)" in body
    _, body = get("/?q=the+DATABASE", env.cellar)  # a stop word is not a matched word
    assert "matched: description (database)" in body and "(the" not in body
    _, body = get("/?q=plain-claude", env.cellar)  # name, accent-free, repeated word once
    assert "matched: name (plain, claude)" in body


# -- R4 translation preview -----------------------------------------------------------------


def preview(env, platform: str, name: str) -> tuple[int, str]:
    return get(f"{ui_html.agent_url(platform, name)}/to/{ui_pages.OTHER[platform]}", env.cellar)


def test_preview_carried_only_agent(env, world):
    status, body = preview(env, "claude", "plain-claude")
    assert status == 200
    assert "Preview only. Nothing was written." in body
    command = "agentcellar replicate plain-claude --to codex --platform claude"
    assert f"<code>{command}</code>" in body and f"<code>{command} --dry-run</code>" in body
    fields = {row[0]: row[1:] for row in cells(body)}
    assert fields["name"][0] == fields["description"][0] == "carried"
    assert "stored only" not in body and "approximated" not in body
    assert "Blocked" not in body and "Steps" in body and "Files that would be written" in body
    assert "plain-claude.toml" in body


def test_preview_approximated_and_stored_only_fields(env, world):
    make_folder(env.root / "rich", {"rich-one.md": RICH})
    assert env.run("sources", "add", str(env.root / "rich"))[0] == 0
    _, body = preview(env, "claude", "rich-one")
    assert '<span class="mark warn">approximated</span>' in body
    assert '<span class="mark info">stored only</span>' in body
    assert "Why" in body and "Steps" in body


def test_preview_similar_agents_are_at_most_three(env, world):
    files = {f"t{i}.toml": codex_text(f"trip-{i}", "Plans a trip to the sea.") for i in range(6)}
    make_folder(env.root / "trips", files)
    make_folder(env.root / "src", {"trip.md": claude_text("trip-planner", "Plans a trip.")})
    assert env.run("sources", "add", str(env.root / "trips"))[0] == 0
    assert env.run("sources", "add", str(env.root / "src"))[0] == 0
    _, body = preview(env, "claude", "trip-planner")
    assert "Similar agents on Codex" in body
    assert len([c for c in cells(body) if c and c[0] in "123456" and "trip-" in "".join(c)]) <= 3


def test_preview_blocked_shows_every_reason(env, world):
    make_folder(env.root / "target", {"plain-claude.toml": codex_text("plain-claude")})
    assert env.run("sources", "add", str(env.root / "target"))[0] == 0
    status, body = preview(env, "claude", "plain-claude")
    assert status == 200
    assert "Blocked: nothing would be written" in body
    assert "an agent named &#x27;plain-claude&#x27; already exists on codex" in body
    assert "Steps" not in body and "Files that would be written" not in body
    status, body = preview(env, "claude", HOSTILE_NAME)  # unsafe file name, second reason kind
    assert status == 200 and "cannot be written as a file name" in body


def test_preview_damaged_cellar_record_is_a_blocked_page(env, world):
    path = cellar_path(env, "claude", "cellared-one")
    next(
        (env.cellar / "history/agents/claude" / cellar_key("cellared-one")).glob("v1.json")
    ).write_text("{")
    assert path.exists()
    status, body = preview(env, "claude", "cellared-one")
    assert status == 200 and "Blocked: nothing would be written" in body
    assert get("/agent/claude/plain-claude/to/codex", env.cellar)[0] == 200  # only that agent


def test_preview_hostile_agent_is_text(env, world):
    status, body = preview(env, "claude", HOSTILE_NAME)
    assert status == 200
    assert "<script" not in body
    assert "&lt;script&gt;alert(1)" in body
    assert "&#x27;&lt;script&gt;alert(1)&#x27;" in body  # shell-quoted in the command, escaped
    for value in re.findall(r'(?:href|src|srcset|action)="([^"]*)"', body):
        assert "evil.example" not in value and "script" not in value.replace("%3Cscript", "")
    assert "http://evil.example" not in "".join(hrefs(body))


@pytest.mark.parametrize(
    "target",
    [
        "/agent/claude/plain-claude/to/claude",
        "/agent/claude/plain-claude/to/amiga",
        "/agent/claude/unknown-agent/to/codex",
        "/agent/codex/plain-claude/to/claude",
        "/agent/claude/plain-claude/to",
        "/agent/claude/plain-claude/to/codex/x",
        "/agent/claude/plain-claude/to/%2e%2e",
    ],
)
def test_preview_bad_routes_are_404(env, world, target):
    assert get(target, env.cellar)[0] == 404


def test_preview_crawl_writes_nothing(env, world):
    (env.home / ".codex").mkdir()
    (env.home / ".codex" / "agents").mkdir()
    (env.home / ".codex" / "agents" / "mine.toml").write_text('name = "mine"\n', encoding="utf-8")
    before = snapshot(env.root)
    targets = []
    for platform, name in (
        ("claude", "plain-claude"),
        ("claude", "cellared-one"),
        ("claude", "cellared-changed"),
        ("claude", HOSTILE_NAME),
        ("codex", "codex-only"),
    ):
        targets.append(f"{ui_html.agent_url(platform, name)}/to/{ui_pages.OTHER[platform]}")
    for target in targets:
        assert get(target, env.cellar)[0] == 200, target
    assert snapshot(env.root) == before
    assert [p for p in env.root.rglob("*") if "plan" in p.name.lower()] == []
    assert not (env.home / ".claude").exists()  # the target folder was not created


# -- R5 status page -------------------------------------------------------------------------


def status_states(body: str) -> dict[str, list[str]]:
    return {row[1]: row for row in cells(body) if len(row) == 5 and row[0] in ("claude", "codex")}


def test_status_page_same_differs_missing_and_not_in_cellar(env, world):
    assert env.run("adopt", "plain-claude")[0] == 0
    (world.claude / "cellared-changed.md").unlink()
    _, body = get("/status", env.cellar)
    rows = status_states(body)
    assert rows["plain-claude"][3] == "same"
    assert rows["cellared-one"][3] == "differs"
    assert str(world.claude / "cellared-one.md") in rows["cellared-one"][4]
    assert rows["cellared-changed"][3] == "missing"
    assert rows["cellared-one"][2] == "3"
    status, body = get("/status", env.cellar)
    assert "Not in the cellar" in body and "codex-only" in body
    assert str(world.codex / "codex-only.toml") in body


def test_status_page_damaged_record_disables_only_its_agent(env, world):
    record = next(
        (env.cellar / "history/agents/claude" / cellar_key("cellared-changed")).glob("v1.json")
    )
    record.write_text("{", encoding="utf-8")
    status, body = get("/status", env.cellar)
    assert status == 200
    rows = status_states(body)
    assert [r[3] for r in rows.values() if r[3].startswith("damaged")] != []
    assert "cellared-changed" not in rows  # the row carries the key, and no link to a 404
    assert rows["cellared-one"][3] == "differs"


def test_status_page_one_platform_only_with_the_command(env, world):
    _, body = get("/status", env.cellar)
    assert "<code>agentcellar replicate plain-claude --to codex</code>" in body
    assert "<code>agentcellar replicate codex-only --to claude</code>" in body
    assert "<script" not in body


def test_status_page_damaged_manifest_is_a_warning(env, world):
    (env.cellar / "manifest.json").write_text("{", encoding="utf-8")
    status, body = get("/status", env.cellar)
    assert status == 200 and "cannot read the manifest" in body


# -- R6 version diff ------------------------------------------------------------------------


def adopt_with_body(env, name: str, body: str) -> Path:
    folder = make_folder(env.root / f"src-{name}", {f"{name}.md": claude_text(name, "Desc.", body)})
    assert env.run("sources", "add", str(folder))[0] == 0
    assert env.run("adopt", name)[0] == 0
    return folder / f"{name}.md"


def diff_url(name: str, a: str, b: str) -> str:
    return f"/agent/claude/{name}/diff?from={a}&to={b}"


def test_diff_rows_added_removed_changed():
    rows, truncated = ui_pages.diff_rows("a\nb\nc\n", "a\nB\nc\nd\n")
    assert not truncated
    assert [(r.sign, r.old, r.new) for r in rows] == [
        (" ", "a", "a"),
        ("~", "b", "B"),
        (" ", "c", "c"),
        ("+", None, "d"),
    ]
    rows, _ = ui_pages.diff_rows("a\nb\nc\n", "a\nc\n")
    assert [(r.sign, r.old, r.new) for r in rows] == [
        (" ", "a", "a"),
        ("-", "b", None),
        (" ", "c", "c"),
    ]


def test_diff_page_marks_changes_by_word_and_class(env):
    source = adopt_with_body(env, "grow", "one\ntwo\nthree\nfour\n")
    source.write_text(
        claude_text("grow", "Desc.", "one\nTWO\nthree\nfive\nsix\n"), encoding="utf-8"
    )
    status, body = get(diff_url("grow", "cellar", "source"), env.cellar)
    assert status == 200
    for sign_class, word in (("changed", "changed"), ("added", "added")):
        assert f'<tr class="{sign_class}">' in body
        assert f'<span class="sr">{word}</span>' in body
    assert (
        '<span aria-hidden="true">~</span>' in body and '<span aria-hidden="true">+</span>' in body
    )
    assert "cellar, version 1" in body and f"source: {source}" in body
    assert [c for c in cells(body) if c[1:] == ["two", "TWO"]]  # aligned: old and new side by side
    source.write_text(claude_text("grow", "Desc.", "one\nthree\n"), encoding="utf-8")
    _, body = get(diff_url("grow", "cellar", "source"), env.cellar)
    assert '<tr class="removed">' in body and '<span class="sr">removed</span>' in body


def test_diff_between_two_versions_and_links(env, world):
    status, body = get(diff_url("cellared-one", "1", "3"), env.cellar)
    assert status == 200 and "version 1" in body and "edit 3" in body
    assert '<tr class="changed">' in body
    _, detail = get("/agent/claude/cellared-one", env.cellar)
    assert "/agent/claude/cellared-one/diff?from=2&amp;to=3" in detail
    assert "/agent/claude/cellared-one/diff?from=1&amp;to=2" in detail
    assert detail.count("first version") == 1
    assert '<form method="get" action="/agent/claude/cellared-one/diff" class="search">' in detail
    assert '<select name="from">' in detail and '<select name="to">' in detail
    _, changed = get("/agent/claude/cellared-changed", env.cellar)
    assert "first version" in changed and "<form" not in changed.split("Versions")[1]
    assert "diff?from=cellar&amp;to=source" in changed  # source differs: the same diff


def test_diff_identical_versions(env, world):
    _, body = get(diff_url("cellared-one", "2", "2"), env.cellar)
    assert "No differences." in body and '<table class="diff"' not in body


def test_diff_only_line_endings_differ(env):
    source = adopt_with_body(env, "crlf", "one\ntwo\n")
    source.write_bytes(source.read_bytes().replace(b"\n", b"\r\n"))
    _, body = get(diff_url("crlf", "cellar", "source"), env.cellar)
    assert "Only line endings differ." in body
    assert ui_pages.diff_section(b"a\nb\n", b"a\r\nb\r\n", "x", "y") == ui_html.element(
        "p", "Only line endings differ."
    )


def test_diff_truncated_with_a_note(env):
    source = adopt_with_body(env, "long", "start\n")
    source.write_text(
        claude_text("long", "Desc.", "".join(f"line {i}\n" for i in range(3000))), encoding="utf-8"
    )
    status, body = get(diff_url("long", "cellar", "source"), env.cellar)
    assert status == 200
    assert "Truncated: only the first 2,000 lines of each side are compared." in body
    assert body.count('<tr class="') <= 2000 + 8


def test_diff_hostile_text_is_escaped(env):
    source = adopt_with_body(env, "evil", "<script>alert(1)</script>\n")
    source.write_text(
        claude_text("evil", "Desc.", "<img src=x onerror=alert(2)>\n"), encoding="utf-8"
    )
    _, body = get(diff_url("evil", "cellar", "source"), env.cellar)
    assert "<script" not in body and "<img src=x" not in body
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in body and "&lt;img src=x" in body
    status, body = get(ui_html.agent_url("claude", HOSTILE_NAME) + "/diff?from=1&to=1", env.cellar)
    assert status == 404  # not in the cellar


@pytest.mark.parametrize(
    "query",
    ["from=1&to=99", "from=0&to=1", "from=cellar&to=99", "from=source&to=1"],
)
def test_diff_unknown_version_is_404(env, world, query):
    status, _ = get(f"/agent/claude/plain-claude/diff?{query}", env.cellar)
    assert status == 404  # plain-claude is not in the cellar at all
    status, _ = get(f"/agent/claude/cellared-one/diff?{query}", env.cellar)
    assert status == 404 or query == "from=source&to=1"


def test_diff_source_missing_is_404(env, world):
    (world.claude / "cellared-one.md").unlink()
    assert get(diff_url("cellared-one", "cellar", "source"), env.cellar)[0] == 404
    assert get(diff_url("cellared-one", "cellar", "1"), env.cellar)[0] == 200


@pytest.mark.parametrize(
    "query",
    [
        "",
        "from=1",
        "to=1",
        "from=abc&to=1",
        "from=1&to=1x",
        "from=-1&to=1",
        "from=%2e%2e&to=1",
        "from=1&to=" + "9" * 10,
        "from=1&to=1&to=2",
        "from=1%2f2&to=1",
        "from=Cellar&to=1",
        "from=&to=",
    ],
)
def test_diff_bad_shape_is_400(env, world, query):
    assert get(f"/agent/claude/cellared-one/diff?{query}", env.cellar)[0] == 400


def test_diff_route_shapes(env, world):
    for target in (
        "/agent/claude/cellared-one/diff/x?from=1&to=2",
        "/agent/claude/cellared-one/diff/?from=1&to=2",
        "/agent/amiga/cellared-one/diff?from=1&to=2",
        "/agent/claude/cellared-one/differ?from=1&to=2",
    ):
        assert get(target, env.cellar)[0] == 404, target


# -- R7 setup page --------------------------------------------------------------------------


def fake_tools(tmp_path: Path) -> tuple[Path, Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    marker = tmp_path / "ran"
    for tool in ("claude", "codex"):
        script = bin_dir / tool
        script.write_text(f"#!/bin/sh\necho {tool} >> {marker}\n", encoding="utf-8")
        script.chmod(0o755)
    return bin_dir, marker


def test_setup_without_sources(env, monkeypatch, tmp_path):
    empty = tmp_path / "nothing"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    status, body = get("/setup", env.cellar)
    from agentcellar import __version__

    assert status == 200 and f"<dd>{__version__}</dd>" in body
    assert f"{env.cellar} (does not exist yet)" in body
    assert "No sources are registered." in body
    assert (
        "<code>agentcellar init --dry-run</code>" in body
        and "<code>agentcellar init</code>" in body
    )
    assert {tuple(r) for r in cells(body) if r[0] in ("claude", "codex") and len(r) == 2} == {
        ("claude", "not found on the PATH"),
        ("codex", "not found on the PATH"),
    }
    assert "does not check whether the MCP server is registered" in body
    assert "connect to the servers" in body and "never runs another program" in body
    assert not env.cellar.exists()


def test_setup_with_sources_counts_and_skipped(env, world):
    make_folder(world.claude, {"broken.md": "---\n: [unclosed\n---\nbody\n"})
    _, body = get("/setup", env.cellar)
    rows = [r for r in cells(body) if r and r[0] in (str(world.claude), str(world.codex))]
    assert [str(world.claude), "claude", "4"] in rows
    assert [str(world.codex), "codex", "1"] in rows
    assert "Skipped files" in body and str(world.claude / "broken.md") in body


def test_setup_never_runs_a_program(env, world, monkeypatch, tmp_path):
    bin_dir, marker = fake_tools(tmp_path)
    monkeypatch.setenv("PATH", str(bin_dir))
    _, body = get("/setup", env.cellar)
    assert f"found at {bin_dir / 'claude'}" in body and f"found at {bin_dir / 'codex'}" in body
    for target in all_targets(env):
        get(target, env.cellar)
    assert env.run("where")[0] == 0 and env.run("where", "--json")[0] == 0
    assert not marker.exists()


def test_no_subprocess_in_any_route(env, world, monkeypatch, tmp_path):
    def refuse(*args, **kwargs):
        raise AssertionError("a route started a program")

    for name in ("Popen", "run", "call", "check_call", "check_output"):
        monkeypatch.setattr(subprocess, name, refuse)
    for name in ("system", "execv", "execvp", "posix_spawn", "fork"):
        monkeypatch.setattr(os, name, refuse)
    bin_dir, marker = fake_tools(tmp_path)
    monkeypatch.setenv("PATH", str(bin_dir))
    pages = crawl(env.cellar)
    assert "/setup" in pages and "/status" in pages
    assert any("/to/" in t for t in pages) and any("/diff?" in t for t in pages)
    assert not marker.exists()


# -- R8 brand assets ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "kind", "cache"),
    [
        ("style.css", "text/css; charset=utf-8", "no-store"),
        ("logo-light.png", "image/png", "public, max-age=3600"),
        ("logo-dark.png", "image/png", "public, max-age=3600"),
        ("icon.png", "image/png", "public, max-age=3600"),
    ],
)
def test_static_assets(env, live, name, kind, cache):
    status, headers, body = fetch(live, f"/static/{name}")
    assert status == 200 and headers["Content-Type"] == kind
    assert headers["Cache-Control"] == cache
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["Content-Security-Policy"] == "default-src 'self'"
    assert body == (STATIC / name).read_bytes()
    if kind == "image/png":
        assert body.startswith(b"\x89PNG\r\n\x1a\n")
        assert body == (REPO / "assets" / name).read_bytes()  # the copy has not drifted
    head_status, head_headers, head_body = fetch(live, f"/static/{name}", "HEAD")
    assert (head_status, head_body) == (200, b"")
    assert head_headers["Content-Length"] == str(len(body))


@pytest.mark.parametrize(
    "target",
    [
        "/static/../style.css",
        "/static/%2e%2e/style.css",
        "/static/%2e%2e%2fstyle.css",
        "/static/..%2fstyle.css",
        "/static/",
        "/static",
        "/static/other.png",
        "/static/STYLE.CSS",
        "/static/style.css/",
        "/static/style.css%00",
        "/static/style.css%00.png",
        "/static/logo-light.png/x",
        "/static/logo-original.png",
        "/static/__init__.py",
        "/static/" + "a" * 300,
    ],
)
def test_static_other_names_are_refused(env, world, target):
    status, _ = get(target, env.cellar)
    assert status in (400, 404), target


def test_wheel_contains_assets(tmp_path):
    uv = shutil.which("uv")
    if uv is None:
        pytest.skip("uv is not installed: the wheel was not built or checked")
    out = tmp_path / "wheel"
    result = subprocess.run(
        [uv, "build", "--wheel", "--out-dir", str(out)],
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert result.returncode == 0, result.stderr[-800:]
    wheel = next(out.glob("*.whl"))
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
    for name in ("style.css", "logo-light.png", "logo-dark.png", "icon.png"):
        assert f"agentcellar/static/{name}" in names, name


# -- R9 safety and speed on the new routes --------------------------------------------------


def test_security_headers_on_new_routes(env, world, live):
    for target in stage_a_routes(world) + ["/agent/claude/cellared-one/diff?from=x&to=1"]:
        status, headers, body = fetch(live, target)
        assert status in (200, 400), target
        assert headers["Content-Security-Policy"] == "default-src 'self'"
        assert headers["X-Content-Type-Options"] == "nosniff"
        assert headers["Referrer-Policy"] == "no-referrer"
        assert headers["Cache-Control"] == "no-store"
        assert "charset=utf-8" in headers["Content-Type"]


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH", "OPTIONS"])
def test_other_methods_405_on_new_routes(env, world, live, method):
    for target in stage_a_routes(world)[2:] + ["/static/icon.png"]:
        status, headers, _ = fetch(live, target, method)
        assert status == 405 and headers["Allow"] == "GET, HEAD", target


def test_crawl_of_new_routes_changes_no_file(env, world):
    (env.home / ".codex").mkdir()
    write_manifest(env, env.root / "missing.toml")
    before = snapshot(env.root)
    for target in stage_a_routes(world) + [t for t in crawl(env.cellar)]:
        get(target, env.cellar)
    for name in ("style.css", "icon.png", "logo-dark.png", "logo-light.png"):
        assert ui.route(f"/static/{name}", env.cellar)[0] == 200
    assert snapshot(env.root) == before


def test_new_routes_have_no_external_reference(env, world):
    for target in stage_a_routes(world):
        _, body = get(target, env.cellar)
        for value in re.findall(r'(?:src|srcset|href|action)="([^"]*)"', body):
            assert not re.match(r"(?:https?:|//)", value), (target, value)
        assert "<style" not in body and " style=" not in body and "<script" not in body


def test_500_agents_list_status_and_preview_under_one_second(env, live):
    files = {
        f"agent-{i}.md": claude_text(f"agent-{i}", f"Does task {i} with widgets")
        for i in range(500)
    }
    make_folder(env.root / "many", files)
    assert env.run("sources", "add", str(env.root / "many"))[0] == 0
    for i in range(0, 500, 10):  # 50 agents in the cellar, so status has versions to read
        assert env.run("adopt", f"agent-{i}")[0] == 0
    timings = {}
    for label, target in (
        ("list", "/"),
        ("search", "/?q=widgets+task"),
        ("status", "/status"),
        ("preview", "/agent/claude/agent-7/to/codex"),
        ("diff", "/agent/claude/agent-10/diff?from=1&to=1"),
    ):
        start = time.perf_counter()
        status, _, body = fetch(live, target)
        timings[label] = time.perf_counter() - start
        assert status == 200 and body, target
    print("\n500 agents: " + ", ".join(f"{k} {v:.3f} s" for k, v in timings.items()))
    assert all(timings[k] < 1 for k in ("list", "status", "preview")), timings


# -- where the tools look (ADR 0014) --------------------------------------------------------


def places_rows(body: str) -> list[list[str]]:
    return [r for r in cells(body) if len(r) == 8 and r[0] in ("claude", "codex")]


def test_setup_shows_the_places_of_a_typical_machine(env, monkeypatch):
    make_folder(env.home / ".claude" / "agents", {"a.md": claude_text("a")})
    work = make_folder(env.root / "work", {})
    monkeypatch.chdir(work)
    _, body = get("/setup", env.cellar)
    rows = places_rows(body)
    assert [
        "claude",
        str(env.home / ".claude" / "agents"),
        "(user)",
        "yes",
        "1",
        "no",
        "",
        "",
    ] in rows
    assert [r[2] for r in rows if r[0] == "codex"] == [
        "(user)",
        "(project, current directory) (inferred)",
    ]
    assert str(work) in body and "not read: managed settings, --agents, plugins" in body
    assert "Inferred: a root without .git" in body


def test_setup_shows_an_override_with_the_two_homes_warning(env, monkeypatch):
    make_folder(env.home / ".codex", {})
    orca = make_folder(env.root / "orca" / "agents", {"c.toml": codex_text("c")})
    monkeypatch.setenv("CODEX_HOME", str(orca.parent))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "")
    monkeypatch.chdir(make_folder(env.root / "work", {}))
    _, body = get("/setup", env.cellar)
    assert [r[2] for r in places_rows(body) if r[1] == str(orca)] == ["(env override)"]
    assert "two Codex homes" in body and "empty, ignored" in body


def test_setup_shows_a_codex_ancestor_as_verified_walk_up(env, monkeypatch):
    make_folder(env.root / "repo" / ".git", {})
    monkeypatch.chdir(make_folder(env.root / "repo" / "pkg", {}))
    _, body = get("/setup", env.cellar)
    assert any(r[2] == "(ancestor)" and r[3] == "not found" for r in places_rows(body))


def shadow_world(env, monkeypatch):
    project = make_folder(env.root / "work" / ".claude" / "agents", {"dup.md": claude_text("dup")})
    user = make_folder(env.home / ".claude" / "agents", {"dup.md": claude_text("dup")})
    monkeypatch.chdir(env.root / "work")
    assert env.run("sources", "add", str(project))[0] == 0
    assert env.run("sources", "add", str(user))[0] == 0
    return project, user


def test_list_and_agent_page_show_which_copy_wins(env, monkeypatch):
    project, user = shadow_world(env, monkeypatch)
    _, body = get("/", env.cellar)
    assert f"shadowed by {project / 'dup.md'}" in body and "used by Claude Code" in body
    _, page = get("/agent/claude/dup", env.cellar)
    copy_rows = [
        r for r in cells(page) if r and r[0] in (str(project / "dup.md"), str(user / "dup.md"))
    ]
    assert [str(project / "dup.md"), "used by Claude Code"] in copy_rows
    assert [str(user / "dup.md"), f"shadowed by {project / 'dup.md'}"] in copy_rows


def test_status_page_marks_the_source_copy_of_a_cellared_agent(env, monkeypatch):
    project, user = shadow_world(env, monkeypatch)
    assert env.run("adopt", "dup", "--source", str(user))[0] == 0
    _, page = get("/status", env.cellar)
    text = " ".join(" ".join(r) for r in cells(page))
    assert f"{user / 'dup.md'}: shadowed by {project / 'dup.md'}" in text
    assert f"{project / 'dup.md'}: used by Claude Code" in text


def test_the_pages_with_shadowed_copies_write_nothing(env, monkeypatch):
    shadow_world(env, monkeypatch)
    before = snapshot(env.root)
    for target in all_targets(env) + ["/setup", "/agent/claude/dup"]:
        assert get(target, env.cellar)[0] == 200
    assert snapshot(env.root) == before


def test_a_codex_duplicate_outside_the_model_claims_no_winner_on_the_page(env, monkeypatch):
    one = make_folder(env.root / "c1", {"x.toml": codex_text("twin")})
    two = make_folder(env.root / "c2", {"x.toml": codex_text("twin")})
    assert env.run("sources", "add", str(one))[0] == 0
    assert env.run("sources", "add", str(two))[0] == 0
    _, body = get("/", env.cellar)
    assert "duplicate name (which one loads: inferred)" in body and "shadowed" not in body


def test_port_hint_never_passes_65535(monkeypatch, capsys):
    def busy(port):
        raise OSError(errno.EADDRINUSE, "in use")

    monkeypatch.setattr(ui, "make_server", busy)
    assert ui.run(65535, False) == 1
    err = capsys.readouterr().err
    assert "port 65535 is busy" in err and "65536" not in err
    assert ui.run(8765, False) == 1
    assert "--port 8766" in capsys.readouterr().err
