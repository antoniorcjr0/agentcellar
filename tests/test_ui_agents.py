"""The Agents page grouped by scope (POC-22, ADR 0025). Fixtures are temporary folders."""

import re
import subprocess
from pathlib import Path

import pytest

import agentcellar.ui_map as ui_map
from conftest import claude_text, codex_text, make_folder, snapshot
from test_ui import HOSTILE_NAME, cells, crawl, get
from test_ui_map import project, register, worktree

STATIC = Path(ui_map.__file__).parent / "static"
HEADLINE = (
    "7 distinct agents: 3 global, 4 only in projects, across 2 projects "
    "(global agents with a project copy: 1; 12 files counting worktree copies)"
)


@pytest.fixture
def scoped(env):
    """A1: a user folder, a project with a worktree of the same repo, a second project."""
    base = env.root / "work"
    shared = claude_text("shared", "Shared helper.")
    team = claude_text("team", "Team helper.")
    user = make_folder(
        env.home / ".claude" / "agents",
        {"shared.md": shared, "g-only.md": claude_text("g-only", "Audits database migrations.")},
    )
    make_folder(env.home / ".codex" / "agents", {"cx-global.toml": codex_text("cx-global")})
    alpha = project(
        base,
        "alpha",
        {
            "shared.md": shared,
            "only-alpha.md": claude_text("only-alpha", "Writes release notes."),
            "team.md": team,
        },
    )
    linked = worktree(
        base,
        "alpha",
        "alpha-wt",
        {
            "team.md": team,
            "only-alpha.md": claude_text("only-alpha", "Edited in the worktree."),
            "wt-only.md": claude_text("wt-only"),
        },
    )
    beta = project(base, "beta", {"team.md": team, "solo.md": claude_text("solo")})
    beta_codex = project(base, "beta", {"cx-proj.toml": codex_text("cx-proj")}, ".codex")
    register(env, user, alpha, linked, beta, beta_codex)
    return env


def home_body(env, query: str = "") -> str:
    status, body = get("/" + query, env.cellar)
    assert status == 200, query
    return body


def rows_of(body: str) -> list[str]:
    """The raw HTML of every row of the agent tables (not the Sources table)."""
    return [r for r in re.findall(r"<tr><td>.*?</tr>", body, re.S) if 'class="badge ' in r]


def names(body: str) -> set[tuple[str, str]]:
    return {(platform, name) for platform, name, _ in agent_rows(body)}


def agent_rows(body: str) -> list[tuple[str, str, str]]:
    found = []
    for row in rows_of(body):
        name = re.match(r"<tr><td>(?:<a [^>]*>|<span>)([^<]*)<", row)
        platform = re.search(r'<span class="badge (claude|codex)">', row)
        assert name and platform, row
        found.append((platform.group(1), name.group(1), row))
    return found


def block(body: str, name: str) -> str:
    found = re.search(
        rf"<details[^>]*><summary>{name} .*?</details>"
        rf"(?=<details|<h2|<p class=\"muted\">Level|<div class=\"scroll\"|$)",
        body,
        re.S,
    )
    assert found, name
    return found.group(0)


def test_blocks_order_and_open_rule(scoped):
    loose = make_folder(
        scoped.root / "loose", {"gone.md": claude_text("gone"), "stay.md": claude_text("stay")}
    )
    register(scoped, loose)
    assert scoped.run("adopt", "gone")[0] == 0
    (loose / "gone.md").unlink()
    body = home_body(scoped)
    order = [
        body.index(h)
        for h in (
            "<h2>Available everywhere (global)</h2>",
            "<h2>Only in a project</h2>",
            "<h2>Other registered folders</h2>",
            "<h2>In the cellar only</h2>",
        )
    ]
    assert order == sorted(order)
    assert (
        "Claude Code <code>" in body and "Codex <code>" in body
    )  # a block per tool folder, with path
    assert "(2)" in body.split("<h2>Only in a project</h2>")[0]  # the claude user folder count
    assert body.count("<details open=") == 2  # two projects: both open


@pytest.mark.parametrize(("count", "opened"), [(3, 3), (4, 0)])
def test_open_only_with_three_projects_or_fewer(env, count, opened):
    base = env.root / "work"
    register(
        env, *[project(base, f"p{i}", {f"a{i}.md": claude_text(f"a{i}")}) for i in range(count)]
    )
    body = home_body(env)
    assert body.count("<details open=") == opened
    assert body.count("<details") == count


def test_headline_numbers(scoped):
    assert f'<p class="counts">{HEADLINE}</p>' in home_body(scoped)


def test_worktree_copies_fold(scoped):
    alpha = block(home_body(scoped), "alpha")
    assert alpha.count("+1 worktree copies") == 1
    assert re.search(
        r"<details><summary>\+1 worktree copies</summary><ul><li><code>[^<]*alpha-wt/"
        r"\.claude/agents/team\.md",
        alpha,
    )
    assert alpha.count(">team</a>") == 1  # one row; the copy is inside it
    assert "worktree copy, differs" in alpha and alpha.count("worktree copy, differs") == 1
    assert "only in a worktree" in alpha
    assert "1 other worktree(s)" in alpha


def test_also_global_markers_both_sides(scoped):
    body = home_body(scoped)
    global_part = body.split("<h2>Only in a project</h2>")[0]
    assert re.search(r">shared</a>.*?also in 1 project\(s\): 1 identical", global_part, re.S)
    assert "also in" not in re.search(r">g-only</a>.*?</tr>", global_part, re.S).group(0)
    assert re.search(r">shared</a>.*?identical to global", block(body, "alpha"), re.S)


def test_drifted_marked_both_sides(env):
    base = env.root / "work"
    user = make_folder(
        env.home / ".claude" / "agents", {"drift.md": claude_text("drift", "Global version.")}
    )
    copy = claude_text("drift", "Project version.")
    one = project(base, "one", {"drift.md": copy})
    two = project(base, "two", {"drift.md": copy})
    register(env, user, one, two)
    body = home_body(env)
    global_part = body.split("<h2>Only in a project</h2>")[0]
    assert re.search(r">drift</a>.*?also in 2 project\(s\): 2 differs", global_part, re.S)
    for name in ("one", "two"):
        assert "identical in 2 projects, differs from global" in block(body, name)


def test_headline_no_agent_on_map(env):
    register(env, make_folder(env.root / "loose", {"stay.md": claude_text("stay")}))
    body = home_body(env)
    assert '<p class="counts">No agents placed on the map: 0 global, 0 only in projects' in body
    assert "0 distinct" not in body
    assert "Other registered folders" in body


def test_every_row_has_a_scope_badge(scoped):
    body = home_body(scoped)
    rows = rows_of(body)
    assert len(rows) == 3 + 6 + 2  # global, project, and the two worktree rows that are not folded
    badges = body.count('<span class="badge global">') + body.count('<span class="badge project">')
    assert badges == len(rows)
    assert body.count('<span class="badge global">') == 3


def test_scope_filter_global(scoped):
    body = home_body(scoped, "?scope=global")
    assert "Available everywhere" in body and "Only in a project" not in body
    assert names(body) == {("claude", "shared"), ("claude", "g-only"), ("codex", "cx-global")}
    assert '<option value="global" selected="selected">' in body


def test_scope_filter_project(scoped):
    body = home_body(scoped, "?scope=project")
    assert "Only in a project" in body and "Available everywhere" not in body
    assert ("claude", "g-only") not in names(body) and ("claude", "only-alpha") in names(body)


def test_scope_filter_combines_with_platform_and_cellar(scoped):
    assert names(home_body(scoped, "?scope=project&platform=codex")) == {("codex", "cx-proj")}
    assert names(home_body(scoped, "?scope=global&platform=codex")) == {("codex", "cx-global")}
    assert scoped.run("adopt", "g-only")[0] == 0
    assert names(home_body(scoped, "?scope=global&cellar=only")) == {("claude", "g-only")}
    assert "No agent matches these filters." in home_body(scoped, "?scope=project&cellar=only")


def test_scope_hides_blocks_without_a_scope(scoped):
    register(scoped, make_folder(scoped.root / "loose", {"stay.md": claude_text("stay")}))
    assert "Other registered folders" in home_body(scoped)
    for scope in ("global", "project"):
        assert "Other registered folders" not in home_body(scoped, f"?scope={scope}")


@pytest.mark.parametrize("scope", ["everywhere", "GLOBAL", "global,project"])
def test_scope_invalid_is_400(scoped, scope):
    status, body = get(f"/?scope={scope}", scoped.cellar)
    assert status == 400
    assert "scope must be global or project" in body and "Traceback" not in body


def test_query_with_scope(scoped):
    body = home_body(scoped, "?q=database+migrations")
    assert '<th scope="col">Scope</th>' in body
    assert names_in_ranked(body) == ["g-only"]
    assert re.search(r"g-only.*?<td>global</td>", body, re.S)
    assert "No agent matches this task." in home_body(
        scoped, "?q=database+migrations&scope=project"
    )
    assert names_in_ranked(home_body(scoped, "?q=database+migrations&scope=global")) == ["g-only"]
    body = home_body(scoped, "?q=release+notes&scope=project&platform=claude")
    assert names_in_ranked(body) == ["only-alpha"]


def names_in_ranked(body: str) -> list[str]:
    return [r[1] for r in cells(body) if r and re.fullmatch(r"\d+", r[0])]


def test_cellar_only_block(env):
    folder = make_folder(env.root / "loose", {"gone.md": claude_text("gone", "Was adopted.")})
    register(env, folder)
    assert "In the cellar only" not in home_body(env)  # absent when empty
    assert env.run("adopt", "gone")[0] == 0
    assert "In the cellar only" not in home_body(env)  # still has a source copy
    (folder / "gone.md").unlink()
    body = home_body(env)
    section = body.split("<h2>In the cellar only</h2>")[1]
    assert ">gone</a>" in section and "in cellar" in section
    assert "Also listed: 0 in other registered folders, 1 only in the cellar" in body


def test_unplaced_registered_folder_agents_still_listed(env):
    register(env, make_folder(env.root / "loose", {"a.md": claude_text("loose-one")}))
    body = home_body(env)
    assert "<h2>Other registered folders</h2>" in body
    assert ">loose-one</a>" in body and "not on the map" in body


def test_notice_present_and_no_scan(scoped, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("the page ran a program")

    monkeypatch.setattr(subprocess, "run", refuse)
    monkeypatch.setattr(subprocess, "Popen", refuse)
    body = home_body(scoped)
    assert "A project folder that is not registered is not shown" in body
    assert "<code>agentcellar scan</code>" in body and "<code>agentcellar init</code>" in body
    assert not re.search(r"\d+ (unregistered|project folders)", body)  # a static hint, no count


def test_agents_links_to_map(scoped):
    assert '<a href="/map">see relations</a>' in home_body(scoped)


def test_home_and_map_agree(scoped):
    home = home_body(scoped)
    _, map_page = get("/map", scoped.cellar)
    found = re.search(r"(\d+) global agents, (\d+) project agents in (\d+) projects", map_page)
    assert found
    x, y, p = (int(g) for g in found.groups())
    assert f"{x} global," in home and f"across {p} projects" in home
    for project_name in ("alpha", "beta"):
        on_map = block_of_map(map_page, project_name)
        on_home = block(home, project_name)
        map_rows = set(
            re.findall(
                r'<li>(?:<a [^>]*>|<span>)([^<]*)</[as][^>]*> <span class="badge (\w+)">', on_map
            )
        )
        home_rows = {
            (n, pl)
            for pl, n, row in agent_rows(on_home)
            if "worktree copy, differs" not in row and "only in a worktree" not in row
        }
        assert {(n, pl) for n, pl in map_rows} == home_rows
        assert len(map_rows) == len(home_rows)


def block_of_map(body: str, name: str) -> str:
    found = re.search(rf"<details[^>]*><summary>{name} .*?</details>", body, re.S)
    assert found, name
    return found.group(0)


def test_long_names_wrap_on_home(env):
    long_agent = "a" * 70
    long_project = "p" * 70
    register(
        env, project(env.root / "work", long_project, {f"{long_agent}.md": claude_text(long_agent)})
    )
    body = home_body(env)
    assert long_agent in body and f"<summary>{long_project} " in body
    css = re.sub(r"/\*.*?\*/", "", (STATIC / "style.css").read_text(encoding="utf-8"), flags=re.S)
    assert re.search(r"(?<![\w.-])summary\s*\{[^}]*overflow-wrap:\s*anywhere", css)
    assert re.search(r"(?<![\w.-])td\s*\{[^}]*overflow-wrap:\s*break-word", css)
    assert re.search(r"(?<![\w.-])code\s*\{[^}]*overflow-wrap:\s*anywhere", css)


def test_tables_of_home_are_in_the_scroll_wrapper(scoped):
    body = home_body(scoped)
    assert body.count("<table") >= 4
    assert body.count("<table") == body.count('<div class="scroll" tabindex="0"><table')
    assert body.count('<th scope="col">Name</th>') == 4  # two global blocks, two projects


def test_hostile_names_are_text_on_home(env):
    folder = project(
        env.root / "work", "<i>evil</i>", {"h.md": claude_text(HOSTILE_NAME, "<b>x</b>")}
    )
    register(env, folder)
    body = home_body(env)
    assert "<script" not in body and "<i>evil" not in body and "<b>x" not in body
    assert "&lt;script&gt;alert(1)" in body and "&lt;i&gt;evil&lt;/i&gt;" in body


def test_empty_home_creates_nothing(env):
    status, body = get("/", env.cellar)
    assert status == 200 and "agentcellar sources add PATH" in body
    assert get("/?scope=global", env.cellar)[0] == 200
    assert not env.cellar.exists()


def test_home_crawl_writes_nothing(scoped):
    before = snapshot(scoped.root)
    pages = crawl(scoped.cellar)
    assert "/" in pages and "/?scope=global" not in pages  # the form is GET, not a link
    assert snapshot(scoped.root) == before
