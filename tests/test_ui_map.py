"""The Map page and the scope of an agent (ADR 0018). Fixtures are temporary folders."""

import html
import re
from pathlib import Path

import pytest

import agentcellar.cli as cli
import agentcellar.ui_map as ui_map
from conftest import claude_text, codex_text, make_folder, snapshot
from test_ui import HOSTILE_NAME, crawl, get

STATIC = Path(ui_map.__file__).parent / "static"


def project(root: Path, name: str, files: dict[str, str], tool: str = ".claude") -> Path:
    """A project with a `.git` folder and the agent files given."""
    (root / name / ".git").mkdir(parents=True, exist_ok=True)
    return make_folder(root / name / tool / "agents", files)


def worktree(root: Path, main: str, name: str, files: dict[str, str]) -> Path:
    gitdir = root / main / ".git" / "worktrees" / name
    make_folder(gitdir, {"commondir": "../.."})
    make_folder(root / name, {".git": f"gitdir: {gitdir}\n"})
    return make_folder(root / name / ".claude" / "agents", files)


def register(env, *folders: Path) -> None:
    for folder in folders:
        assert env.run("sources", "add", str(folder))[0] == 0


@pytest.fixture
def mapped(env):
    base = env.root / "work"
    shared = claude_text("shared", "Shared helper.")
    team = claude_text("team", "Team helper.")
    make_folder(
        env.home / ".claude" / "agents", {"shared.md": shared, "g-only.md": claude_text("g-only")}
    )
    alpha = project(
        base,
        "alpha",
        {
            "shared.md": shared,
            "only-alpha.md": claude_text("only-alpha"),
            "team.md": team,
            "diverge.md": claude_text("diverge", "Alpha version."),
        },
    )
    linked = worktree(
        base, "alpha", "alpha-wt", {"team.md": team, "wt-only.md": claude_text("wt-only")}
    )
    beta = project(
        base, "beta", {"team.md": team, "diverge.md": claude_text("diverge", "Beta version.")}
    )
    beta_codex = project(base, "beta", {"cx.toml": codex_text("cx")}, ".codex")
    register(env, alpha, linked, beta, beta_codex)
    return env


def map_body(env, query: str = "") -> str:
    status, body = get("/map" + query, env.cellar)
    assert status == 200
    return body


def block(body: str, name: str) -> str:
    found = re.search(rf"<details[^>]*><summary>{name} .*?</details>", body, re.S)
    assert found, name
    return found.group(0)


def test_empty_cellar_says_what_is_missing(env):
    body = map_body(env)
    assert "<h1>Map</h1>" in body
    assert "0 global agents, 0 project agents in 0 projects" in body
    assert "<code>agentcellar scan</code>" in body and "<code>agentcellar init</code>" in body
    assert "No projects found." in body and "None." in body
    assert not env.cellar.exists()  # reading the page creates nothing


def test_global_only(env):
    make_folder(env.home / ".claude" / "agents", {"g-one.md": claude_text("g-one")})
    make_folder(env.home / ".codex" / "agents", {"g-two.toml": codex_text("g-two")})
    register(env, env.home / ".claude" / "agents")
    body = map_body(env)
    assert "2 global agents, 0 project agents in 0 projects" in body
    assert ">g-one<" in body and ">g-two<" in body  # the codex one is a user folder, not registered
    assert "No projects found." in body


def test_projects_worktrees_and_badges(mapped):
    body = map_body(mapped)
    assert (
        "2 global agents, 7 project agents in 2 projects; 2 identical groups, 1 divergent" in body
    )
    alpha = block(body, "alpha")
    assert "1 other worktree(s)" in alpha
    assert "wt-only" not in body  # a worktree copy is not listed as a project agent
    assert re.search(r"shared.*?identical to global", alpha, re.S)
    assert re.search(r"only-alpha.*?only here", alpha, re.S)
    assert re.search(r"team.*?identical in 2 projects", alpha, re.S)
    assert re.search(
        r"diverge.*?differs from <a href=\"/agent/claude/diverge\">beta</a>", alpha, re.S
    )
    beta = block(body, "beta")
    assert re.search(
        r"diverge.*?differs from <a href=\"/agent/claude/diverge\">alpha</a>", beta, re.S
    )
    assert re.search(r"cx.*?only here", beta, re.S)


def test_candidates_show_the_command_and_coming_soon(mapped):
    body = map_body(mapped)
    section = body.split("Candidates to make global")[1]
    assert "<code>agentcellar promote team</code>" in section
    assert "agentcellar promote shared" not in section  # already global
    assert "agentcellar promote diverge" not in section  # the copies differ
    assert ui_map.PROMOTE_AVAILABLE is False
    assert "coming soon" in section


def test_name_in_two_projects_with_a_global_copy_is_not_a_candidate(env):
    text = claude_text("both", "Same everywhere.")
    make_folder(env.home / ".claude" / "agents", {"both.md": text})
    base = env.root / "work"
    register(env, project(base, "one", {"both.md": text}), project(base, "two", {"both.md": text}))
    section = map_body(env).split("Candidates to make global")[1]
    assert "agentcellar promote both" not in section


def test_promote_switch_follows_the_cli():
    exists = "promote" in cli.build_parser().format_help()
    assert exists == ui_map.PROMOTE_AVAILABLE


def test_filters(mapped):
    body = map_body(mapped, "?platform=codex")
    assert ">cx<" in body and ">only-alpha<" not in body
    body = map_body(mapped, "?q=only-")
    assert ">only-alpha<" in body and ">team<" not in body
    assert "<details open=" in body
    body = map_body(mapped, "?q=beta")  # a project name matches too
    assert ">cx<" in body and ">only-alpha<" not in body
    assert 'href="/map?platform=claude&amp;q=beta"' in body
    assert get("/map?platform=other", mapped.cellar)[0] == 400


def test_hostile_names_are_text(env):
    base = env.root / "work"
    folder = project(base, "<i>evil</i>", {"h.md": claude_text(HOSTILE_NAME, "<b>x</b>")})
    register(env, folder)
    body = map_body(env)
    assert "<script" not in body and "<i>evil" not in body
    assert "&lt;script&gt;alert(1)" in body and "&lt;i&gt;evil&lt;/i&gt;" in body


def test_unplaced_registered_folder_is_counted(env):
    register(env, make_folder(env.root / "loose", {"a.md": claude_text("loose-one")}))
    assert (
        "1 registered folder(s) are not the agents folder of a Claude or Codex project"
        in map_body(env)
    )


def test_map_is_in_the_navigation(mapped):
    _, body = get("/map", mapped.cellar)
    assert '<a href="/map" aria-current="page">Map</a>' in body
    assert '<a href="/map">Map</a>' in get("/", mapped.cellar)[1]


def test_map_crawl_writes_nothing(mapped):
    before = snapshot(mapped.root)
    pages = crawl(mapped.cellar)
    assert "/map" in pages
    assert snapshot(mapped.root) == before


# -- R2 scope on the agent page ---------------------------------------------------------------


def test_agent_page_shows_scope_and_other_copies(mapped):
    _, body = get("/agent/claude/team", mapped.cellar)
    assert "<h2>Scope</h2>" in body and "Found in: alpha, beta." in body
    rows = [
        html.unescape(re.sub(r"<[^>]+>", "|", r)) for r in re.findall(r"<tr>.*?</tr>", body, re.S)
    ]
    assert any("worktree copy" in r and "alpha" in r for r in rows)
    _, body = get("/agent/claude/shared", mapped.cellar)
    assert "Found in: alpha, global." in body
    _, body = get("/agent/claude/only-alpha", mapped.cellar)
    assert "Found in: alpha." in body and "only copy" in body


def test_agent_page_outside_the_map_says_so(env):
    register(env, make_folder(env.root / "loose", {"a.md": claude_text("loose-one")}))
    _, body = get("/agent/claude/loose-one", env.cellar)
    assert "Not on the map" in body


# -- R3 narrow window -------------------------------------------------------------------------

NARROW_REM = 360 / 16


def test_css_has_no_fixed_width_wider_than_a_narrow_window_outside_tables():
    css = re.sub(r"/\*.*?\*/", "", (STATIC / "style.css").read_text(encoding="utf-8"), flags=re.S)
    offenders = []
    for selector, rules in re.findall(r"([^{}@]+)\{([^{}]*)\}", css):
        for prop, number, unit in re.findall(
            r"(?<![\w-])((?:min-)?width)\s*:\s*([\d.]+)(rem|px)", rules
        ):
            width = float(number) / (16 if unit == "px" else 1)
            if width >= NARROW_REM and not selector.strip().startswith("table"):
                offenders.append((selector.strip(), prop, width))
    assert offenders == []


def test_every_table_is_inside_a_scroll_wrapper(mapped):
    bodies = list(crawl(mapped.cellar).values())
    assert any("<table" in b for b in bodies)
    for body in bodies:
        assert body.count("<table") == body.count('<div class="scroll" tabindex="0"><table')
    assert re.search(r"\.scroll\s*\{[^}]*overflow-x:\s*auto", (STATIC / "style.css").read_text())


def rule(css: str, selector: str) -> str:
    found = re.search(rf"(?<![\w.-]){re.escape(selector)}\s*\{{([^{{}}]*)\}}", css)
    assert found, selector
    return found.group(1)


def test_long_project_name_in_the_differs_badge_can_wrap(env):
    long = "p" * 70
    base = env.root / "work"
    register(
        env,
        project(base, long, {"d.md": claude_text("d", "One.")}),
        project(base, "short", {"d.md": claude_text("d", "Two.")}),
    )
    body = map_body(env)
    assert re.search(r'<span class="mark warn wrap">differs from <a [^>]*>' + long, body)
    css = re.sub(r"/\*.*?\*/", "", (STATIC / "style.css").read_text(encoding="utf-8"), flags=re.S)
    wrap = rule(css, ".mark.wrap")
    assert "white-space: normal" in wrap and "overflow-wrap: anywhere" in wrap


def test_agent_page_other_path_wraps(mapped):
    css = re.sub(r"/\*.*?\*/", "", (STATIC / "style.css").read_text(encoding="utf-8"), flags=re.S)
    assert "overflow-wrap: anywhere" in rule(css, "p")
    body = get("/agent/claude/team", mapped.cellar)[1]
    assert "<p>Also defined in: " in body
