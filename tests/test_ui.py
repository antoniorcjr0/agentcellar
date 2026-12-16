"""The read-only web page (POC-06, ADR 0011). Fixture agents only; nothing outside tmp_path."""

import ast
import html
import http.client
import inspect
import json
import re
import socket
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import pytest

import agentcellar.ui as ui
from agentcellar.cli import build_parser
from agentcellar.cellar import cellar_key
from agentcellar.cellar_files import CellarFiles
from conftest import (
    claude_text,
    codex_text,
    make_folder,
    snapshot,
    cellar_path,
    cellar_versions,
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
        queue += [h for h in hrefs(body) if h.startswith("/") and not h.startswith("//")]
    return pages


# -- R1 server ------------------------------------------------------------------------------


def test_every_route_answers(world, live):
    hostile = ui.agent_url("claude", HOSTILE_NAME)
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
    assert ui.SCORE_NOTE in body
    assert '<th scope="col">Rank</th>' in body
    assert "/agent/claude/cellared-one" in listed(body)
    _, narrowed = get("/?q=database+migrations&cellar=not", env.cellar)
    assert "/agent/claude/cellared-one" not in listed(narrowed)


def test_search_no_match(env, world):
    status, body = get("/?q=zzzqqq", env.cellar)
    assert status == 200
    assert "No agent matches this task." in body
    assert listed(body) == set()


def test_summary_numbers(env, world):
    _, body = get("/", env.cellar)
    assert "5 agents: 4 Claude, 1 Codex; 2 in cellar" in body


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
    for target in ("/", ui.agent_url("claude", HOSTILE_NAME)):
        status, body = get(target, env.cellar)
        assert status == 200
        assert "<script" not in body and "<b>" not in body
        assert "&lt;script&gt;alert(1)" in body
    _, detail = get(ui.agent_url("claude", HOSTILE_NAME), env.cellar)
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
        if target == "/":
            assert forms == ['<form method="get" action="/" class="search">']
        else:
            assert forms == [], target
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
            assert str(env.root).encode() not in body
    assert "ZeroDivisionError" in capsys.readouterr().err


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH", "OPTIONS"])
def test_other_methods_405(env, world, live, method):
    for target in ("/", "/pairs", "/agent/claude/cellared-one", "/static/style.css", "/nope"):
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


def test_every_route_is_get():
    tree = ast.parse(Path(ui.__file__).read_text(encoding="utf-8"))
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
        for value in re.findall(r'(?:src|href|action)="([^"]*)"', body):
            assert not re.match(r"(?:https?:|//)", value), value
    for value in re.findall(r"url\(\s*['\"]?([^'\")]*)", css) + re.findall(r"@import\s+(\S+)", css):
        assert not re.match(r"['\"]?(?:https?:|//)", value), value
    assert "http://evil.example/x" in "".join(pages)  # agent text stays text


def test_ui_has_no_outbound_client():
    tree = ast.parse(Path(ui.__file__).read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
    forbidden = {"urllib.request", "http.client", "ftplib", "smtplib", "socket", "requests"}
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
    assert status == 200 and b"500 agents" in body
    assert elapsed < 2
