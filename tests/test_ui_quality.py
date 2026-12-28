"""The Quality pages and panel (ADR 0023): every state over a temporary home, through `ui.route`."""

import hashlib
import os
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

import pytest

import agentcellar.ui as ui
import agentcellar.ui_quality as ui_quality
from agentcellar.eval_files import result_folder, write_result
from agentcellar.routing import LiveRun, PromptRun
from agentcellar.routing import result_record as routing_record
from agentcellar.tasks import Grader, Task, TaskRun, Trial, result_record
from agentcellar.ui_html import agent_url
from conftest import claude_text, make_folder, snapshot
from test_ui import HOSTILE_NAME, cells, crawl, fetch, get, live  # noqa: F401

BODY = "Review the diff and report each problem with its file and line. " * 4
WHEN = " Use when a change needs a second look."
DATE = "2026-12-01"


@dataclass
class QWorld:
    env: object
    agents: Path

    def sha(self, name: str) -> str:
        return hashlib.sha256((self.agents / f"{name}.md").read_bytes()).hexdigest()

    def routing(self, name: str, *, sha: str | None = None, date: str = DATE, good: int = 5):
        runs = tuple(
            PromptRun(
                f"p{n}", name, name if n < good else "none", "correct" if n < good else "wrong"
            )
            for n in range(5)
        ) + tuple(PromptRun(f"q{n}", "none", "none", "correct") for n in range(5))
        run = LiveRun("claude", "9.9.9", "haiku", (name,), runs, 10, "0" * 64, "a limit")
        record = routing_record(run, name, sha or self.sha(name), date)
        return write_result(self.env.cellar, "claude", name, date, record)

    def tasks(self, name: str, *, sha: str | None = None, date: str = DATE, text: str = "said hi"):
        runs = []
        for number in range(5):
            task = Task(f"t{number}", "p", "ws", (Grader("output_contains", "x"),), "")
            runs.append(TaskRun(task, tuple(Trial(True, transcript=text) for _ in range(3))))
        record = result_record(
            runs,
            tool="claude",
            version="9.9.9",
            model="haiku",
            trials=3,
            name=name,
            agent_sha256=sha or self.sha(name),
            tasks_sha256="0" * 64,
            date=date,
            read_only=True,
            limitation="a limit",
        )
        return write_result(self.env.cellar, "claude", name, date, record, "tasks")


@pytest.fixture
def qw(env) -> QWorld:
    agents = make_folder(
        env.root / "proj" / ".claude" / "agents",
        {
            "good.md": claude_text(
                "good", "Summarises meeting notes into short lists." + WHEN, BODY
            ),
            "measured.md": claude_text(
                "measured", "Audits database migrations for risky locks." + WHEN, BODY
            ),
            "stale.md": claude_text(
                "stale", "Writes release notes from merged changes." + WHEN, BODY
            ),
            "warned.md": claude_text("warned", "x", BODY),
        },
    )
    assert env.run("sources", "add", str(agents))[0] == 0
    world = QWorld(env, agents)
    world.routing("measured")
    world.tasks("measured")
    world.routing("stale", sha="e" * 64)
    return world


def body_of(target: str, env, status: int = 200) -> str:
    code, body = get(target, env.cellar)
    assert code == status, (target, code)
    return body


# -- R2 the panel ---------------------------------------------------------------------------


def test_panel_ladder_findings_and_footer(qw):
    body = body_of("/agent/claude/warned", qw.env)
    assert "<h2>Quality</h2>" in body and '<ol class="ladder">' in body
    assert "<strong>L1</strong>: not reached (2 warnings from L1 rules: Q01, Q02)" in body
    assert "Q01 description too short" in body and "heuristic (threshold chosen by us)" in body
    assert ui_quality.ONLY_STATIC in body
    assert 'href="/quality/about"' in body
    assert "this checks the structure of the agent file" in body
    assert "<code>agentcellar check warned</code>" in body
    assert (
        "AGENTCELLAR_RUN_LIVE=1 agentcellar eval run warned --tool claude</code> (uses plan quota)"
        in body
    )


def test_untested_panel_warns_about_quota_and_explains_set(qw):
    body = body_of("/agent/claude/warned", qw.env)
    assert "uses plan quota" in body and "SET is your routing set file" in body


def test_panel_nothing_found_is_a_plain_message(env):
    text = (
        f"---\nname: clean\ndescription: Summarises meeting notes.{WHEN}\ntools: Read\n---\n{BODY}"
    )
    folder = make_folder(env.root / "c" / ".claude" / "agents", {"clean.md": text})
    assert env.run("sources", "add", str(folder))[0] == 0
    assert ui_quality.NOTHING_FOUND in body_of("/agent/claude/clean", env)


def test_panel_l2_box_and_prompts_collapsed(qw):
    body = body_of("/agent/claude/measured", qw.env)
    assert (
        "<dd>claude 9.9.9</dd>" in body and "<dd>haiku</dd>" in body and f"<dd>{DATE}</dd>" in body
    )
    assert "<dd>5 positive, 5 negative</dd>" in body and "<dd>5/5 (1.00)</dd>" in body
    assert "<details><summary>Prompts (10)</summary>" in body
    assert ["p0", "measured", "measured", "correct"] in cells(body)
    assert "<dd>reached (heuristic)</dd>" in body


def test_panel_l3_box_and_excerpt_collapsed(qw):
    body = body_of("/agent/claude/measured", qw.env)
    assert "<dd>Scored tasks</dd>" not in body and "<dt>Scored tasks</dt><dd>5</dd>" in body
    assert "pass^k (reliability, level L4, information only)" in body
    assert "pass@k (at least one trial passed)" in body
    assert "<details><summary>Transcript excerpt: t0</summary><pre>said hi</pre></details>" in body
    assert ["t0", "yes", "1.00 (3 of 3 trials)", "yes", "yes"] in cells(body)


def test_panel_without_results_says_so(qw):
    body = body_of("/agent/claude/good", qw.env)
    assert ui_quality.NO_ROUTING_BOX in body and ui_quality.NO_TASKS_BOX in body


# -- R3 pages -------------------------------------------------------------------------------


def test_quality_page_sections(qw):
    body = body_of("/quality", qw.env)
    for heading in (
        "Agents by level",
        "Agents",
        "Most frequent rules",
        "Competing agents",
        "Divergent copies",
        "Results that are stale",
    ):
        assert f"<h2>{heading}</h2>" in body
    assert body.count("<meter") == 5 and 'value="2"' in body
    rows = cells(body)
    assert ["Name", "Platform", "Scope", "Level", "Warnings", "Last measurement"] in rows
    names = level_names(body)
    assert names == ["warned", "good", "stale", "measured"]  # lowest level first
    assert ["measured", "claude", "project", f"[L3] measured {DATE}", "0", DATE] in rows
    assert 'aria-current="page">Evaluation (early)</a>' in body
    assert "No stored result is stale." not in body
    assert ["stale", "claude", "L2", "claude", DATE] in rows
    assert "No agents compete (rule Q06)." in body


def test_quality_page_pairs_and_divergent(env):
    one = make_folder(
        env.root / "a" / ".claude" / "agents",
        {
            "alpha.md": claude_text(
                "alpha", "Reviews pull requests for style problems." + WHEN, BODY
            ),
            "beta.md": claude_text(
                "beta", "Reviews pull requests for style problems." + WHEN, BODY
            ),
            "twin.md": claude_text("twin", "Plans a weekly menu for the family." + WHEN, BODY),
        },
    )
    two = make_folder(
        env.root / "b" / ".claude" / "agents",
        {"twin.md": claude_text("twin", "Plans a weekly menu for guests." + WHEN, BODY)},
    )
    assert env.run("sources", "add", str(one))[0] == 0
    assert env.run("sources", "add", str(two))[0] == 0
    body = body_of("/quality", env)
    assert "No agents compete (rule Q06)." not in body
    assert [
        "alpha " + str(one / "alpha.md"),
        "beta " + str(one / "beta.md"),
        "claude",
        "1.00",
    ] in cells(body)
    assert 'href="/agent/claude/alpha"' in body and 'href="/agent/claude/beta"' in body
    assert "No agent has divergent copies (rule Q07)." not in body
    assert f"<code>{one / 'twin.md'}</code>" in body and f"<code>{two / 'twin.md'}</code>" in body


def level_names(body: str) -> list[str]:
    return [
        r[0] for r in cells(body) if len(r) == 6 and r[0] in ("good", "measured", "stale", "warned")
    ]


def test_filters_platform_level_rule_stale(qw):
    assert level_names(body_of("/quality?platform=codex", qw.env)) == []
    assert level_names(body_of("/quality?platform=claude", qw.env)) == [
        "warned",
        "good",
        "stale",
        "measured",
    ]
    assert level_names(body_of("/quality?level=L3", qw.env)) == ["measured"]
    assert level_names(body_of("/quality?level=L0", qw.env)) == ["warned"]
    assert level_names(body_of("/quality?level=none", qw.env)) == []
    assert level_names(body_of("/quality?rule=Q01", qw.env)) == ["warned"]
    assert level_names(body_of("/quality?stale=only", qw.env)) == ["stale"]
    both = body_of("/quality?level=L1&stale=only", qw.env)
    assert level_names(both) == ["stale"]
    # the counts and the stale list keep using every agent
    assert body_of("/quality?level=L3", qw.env).count("<meter") == 5
    assert ["stale", "claude", "L2", "claude", DATE] in cells(body_of("/quality?level=L3", qw.env))


@pytest.mark.parametrize(
    "query",
    ["level=L9", "level=l3", "rule=Q99", "rule=q01", "stale=yes", "stale=ONLY", "platform=x"],
)
def test_filters_bad_value_is_400(qw, query):
    assert get("/quality?" + query, qw.env.cellar)[0] == 400


def test_filter_no_match_is_a_message(qw):
    body = body_of("/quality?level=L3&rule=Q01", qw.env)
    assert "No agent matches these filters." in body and level_names(body) == []


def test_about_lists_six_levels_and_sources(env):
    body = body_of("/quality/about", env)
    rows = cells(body)
    assert [r[0] for r in rows if re.fullmatch(r"L\d", r[0])] == [
        "L0",
        "L1",
        "L2",
        "L3",
        "L4",
        "L5",
    ]
    for status in ("verified (source, date)", "inferred", "heuristic"):
        assert f"<dt>{status}</dt>" in body
    assert (
        body.count("read from search excerpts; check the original") == len(ui_quality.SOURCES) == 8
    )
    assert "<code>https://code.claude.com/docs/en/sub-agents</code>" in body
    assert not re.search(r'href="https?:', body)
    assert "uses plan quota" in body


# -- R4 integration -------------------------------------------------------------------------


def test_list_has_level_column(qw):
    body = body_of("/", qw.env)
    rows = cells(body)
    assert rows[0][-1] == "Level"
    by_name = {r[0]: r[-1] for r in rows[1:] if r[0] in ("good", "measured", "stale", "warned")}
    assert by_name == {
        "good": "[L1]",
        "measured": f"[L3] measured {DATE}",
        "stale": "[L1]",
        "warned": "[L0]",
    }
    assert 'aria-current="page">Agents</a>' in body


def test_map_shows_level_badge(qw):
    body = body_of("/map", qw.env)
    assert (
        f'<span class="mark ok lvl lvl-l3">[L3]</span><span class="muted"> measured {DATE}' in body
    )
    assert '<span class="mark warn lvl lvl-l0">[L0]</span>' in body
    assert '<a href="/quality" class="secondary">Evaluation (early)</a>' in body


def test_map_shows_level_badge_on_global_agents(env):
    folder = make_folder(
        env.home / ".claude" / "agents",
        {"gmeas.md": claude_text("gmeas", "Audits database migrations." + WHEN, BODY)},
    )
    assert env.run("sources", "add", str(folder))[0] == 0
    world = QWorld(env, folder)
    world.routing("gmeas")
    body = body_of("/map", env)
    assert re.search(r"gmeas</a> <span class=\"mark ok lvl lvl-l2\">\[L2\]</span>", body)
    assert f"measured {DATE}" in body


def test_quality_pages_are_served_on_a_loopback_socket(qw, live):  # noqa: F811
    for target, text in (
        ("/quality", "Agents by level"),
        ("/quality/about", "Sources"),
        ("/agent/claude/measured", "Routing (level L2)"),
    ):
        status, headers, body = fetch(live, target)
        assert status == 200 and text in body.decode("utf-8"), target
        assert headers["Content-Type"].startswith("text/html")


# -- R5 designed states ---------------------------------------------------------------------


def test_state_no_agents(env):
    body = body_of("/quality", env)
    assert "No sources are registered." in body and "agentcellar sources add PATH" in body
    assert "<meter" not in body


def test_state_no_agents_shows_the_none_banner_and_the_open_howto(env):
    body = body_of("/quality", env)
    assert '<section class="testing testing-none">' in body
    assert '<details id="how-to" open="open">' in body
    assert "No sources are registered." in body


def test_state_no_agents_found_in_a_source(env):
    folder = make_folder(
        env.root / "empty" / ".claude" / "agents", {"broken.md": "---\n: [unclosed\n---\nbody\n"}
    )
    assert env.run("sources", "add", str(folder))[0] == 0
    assert "No agents were found in the registered sources." in body_of("/quality", env)


def test_state_never_checked_is_an_agent_with_no_source_copy(env):
    folder = make_folder(
        env.root / "src", {"gone.md": claude_text("gone", "Does a job." + WHEN, BODY)}
    )
    assert env.run("sources", "add", str(folder))[0] == 0
    assert env.run("adopt", "gone")[0] == 0
    (folder / "gone.md").unlink()
    body = body_of("/agent/claude/gone", env)
    assert ui_quality.NEVER_CHECKED in body and "<h2>Quality</h2>" in body


def test_state_only_l1_known(qw):
    body = body_of("/agent/claude/good", qw.env)
    assert ui_quality.ONLY_STATIC in body
    assert "Last measurement: never." in body
    assert "<strong>L2</strong>: not measured (no routing result stored)" in body


def test_state_stale(qw):
    body = body_of("/agent/claude/stale", qw.env)
    assert ui_quality.STALE_NOTE in body
    assert ui_quality.STALE_CLAIM in body
    assert "<strong>L2</strong>: stale (the agent file changed since the routing result of" in body
    assert "<dd>stale (heuristic)</dd>" in body


def test_state_unreadable_result_shows_the_path_and_the_page_survives(qw):
    folder = result_folder(qw.env.cellar, "claude", "good")
    folder.mkdir(parents=True)
    (folder / "routing-2026-12-02.json").write_bytes(b" " * 2_000_000)
    (folder / "routing-2026-12-03.json").write_text("{not json", encoding="utf-8")
    real = folder / "elsewhere.json"
    real.write_text("{}", encoding="utf-8")
    (folder / "tasks-2026-12-04.json").symlink_to(real)
    body = body_of("/agent/claude/good", qw.env)
    for name in ("routing-2026-12-02.json", "routing-2026-12-03.json", "tasks-2026-12-04.json"):
        assert str(folder / name) in body
    assert "Unreadable result" in body and "the file is too large" in body
    assert "not a regular file" in body
    assert "<strong>L2</strong>: not measured" in body  # no level rests on them
    overview_body = body_of("/quality", qw.env)
    assert str(folder / "routing-2026-12-03.json") in overview_body
    other = body_of("/agent/claude/warned", qw.env)
    assert str(folder) not in other  # a page shows only the lines of its own folder


def test_unreadable_result_of_another_agent_is_not_on_this_page(qw):
    folder = result_folder(qw.env.cellar, "claude", "good")
    folder.mkdir(parents=True)
    (folder / "routing-2026-12-03.json").write_text("[", encoding="utf-8")
    assert "Unreadable result" not in body_of("/agent/claude/measured", qw.env)


# -- R6 narrow window (structure only) -------------------------------------------------------


def test_new_tables_are_in_the_scroll_wrapper_and_ladder_is_a_list(qw):
    for target in ("/quality", "/quality/about", "/agent/claude/measured"):
        body = body_of(target, qw.env)
        assert body.count("<table>") == body.count('<div class="scroll" tabindex="0"><table>')
    assert '<ol class="ladder">' in body_of("/agent/claude/measured", qw.env)


def test_new_css_has_no_fixed_width():
    css = (Path(ui.__file__).parent / "static" / "style.css").read_text(encoding="utf-8")
    block = css[css.index("/* Quality pages") :]
    assert not re.search(r"(?<![-\w])(?:min-|max-)?width\s*:\s*[\d.]+(?:px|rem|em)", block)
    assert "@media" not in block
    assert not re.findall(r"#[0-9a-fA-F]{3,8}\b", re.sub(r"/\*.*?\*/", "", block, flags=re.S))


# -- R7 speed -------------------------------------------------------------------------------


def test_quality_500_agents_under_two_seconds(env, monkeypatch):
    files = {
        f"agent-{i}.md": claude_text(
            f"agent-{i}", f"Handles zq{i}a zq{i}b zq{i}c reports.{WHEN}", BODY
        )
        for i in range(500)
    }
    folder = make_folder(env.root / "many" / ".claude" / "agents", files)
    assert env.run("sources", "add", str(folder))[0] == 0
    calls = []
    real = ui_quality.build_report

    def counted(*args, **kwargs):
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(ui_quality, "build_report", counted)
    start = time.perf_counter()
    status, _, body = ui.route("/quality", env.cellar)
    elapsed = time.perf_counter() - start
    print(f"\n500 agents: /quality in {elapsed:.3f} s, {len(body)} bytes")
    assert status == 200 and b"500 agents" in body
    assert len(calls) == 1
    assert elapsed < 2


# -- R8 safety ------------------------------------------------------------------------------


def test_quality_hostile_text_is_escaped(env):
    hostile = '<script>alert("x")</script>\x07'
    folder = make_folder(
        env.root / "h" / ".claude" / "agents",
        {
            "evil.md": claude_text(
                "evil", "<i>short</i>", BODY + "Use the Codex apply_patch tool.\n"
            ),
            "named.md": claude_text(HOSTILE_NAME, "<i>short</i>", BODY),
        },
    )
    assert env.run("sources", "add", str(folder))[0] == 0
    world = QWorld(env, folder)
    runs = (
        tuple(PromptRun(hostile, "evil", "evil", "correct") for _ in range(1))
        + tuple(PromptRun(f"p{n}", "evil", "evil", "correct") for n in range(4))
        + tuple(PromptRun(f"q{n}", "none", hostile, "wrong") for n in range(5))
    )
    run = LiveRun(hostile, hostile, hostile, ("evil",), runs, 10, "0" * 64, hostile)
    write_result(
        env.cellar, "claude", "evil", DATE, routing_record(run, "evil", world.sha("evil"), DATE)
    )
    world.tasks("evil", text=hostile + "<b>x</b>")
    page_text = ""
    for target in (
        "/agent/claude/evil",
        agent_url("claude", HOSTILE_NAME),
        "/quality",
        "/",
        "/map",
        "/quality/about",
    ):
        body = body_of(target, env)
        page_text += body
        assert "<script" not in body and " style=" not in body
    assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;" in page_text
    assert "&lt;script&gt;alert(1)" in page_text  # the agent name
    assert "&lt;i&gt;short&lt;/i&gt;" in page_text  # evidence of a rule that quotes the description
    assert "\x07" not in page_text


def test_quality_pages_run_no_program(qw, monkeypatch, tmp_path):
    def refuse(*args, **kwargs):
        raise AssertionError("a Quality page started a program")

    for name in ("Popen", "run", "call", "check_call", "check_output"):
        monkeypatch.setattr(subprocess, name, refuse)
    for name in ("system", "execv", "execvp", "posix_spawn", "fork"):
        monkeypatch.setattr(os, name, refuse)
    pages = crawl(qw.env.cellar)
    assert "/quality" in pages and "/quality/about" in pages
    for target in ("/quality?level=L2", "/quality?stale=only", "/agent/claude/measured"):
        get(target, qw.env.cellar)
    source = Path(ui_quality.__file__).read_text(encoding="utf-8")
    assert "subprocess" not in source and "eval_live" not in source


def test_quality_crawl_changes_no_file(qw):
    before = snapshot(qw.env.root)
    pages = crawl(qw.env.cellar)
    assert "/quality" in pages and "/quality/about" in pages
    for target in ("/quality?level=L0", "/quality?rule=Q01&stale=only", "/agent/claude/stale"):
        get(target, qw.env.cellar)
    assert snapshot(qw.env.root) == before


def test_quality_pages_have_frame_and_heading_order(qw):
    for target in ("/quality", "/quality/about", "/agent/claude/measured", "/agent/claude/stale"):
        body = body_of(target, qw.env)
        for tag in ("<header>", '<nav aria-label="Main">', '<main id="main">', "<footer>"):
            assert tag in body, (target, tag)
        assert body.count("<h1") == 1
        levels = [int(n) for n in re.findall(r"<h([1-6])[ >]", body)]
        assert levels[0] == 1
        assert all(b - a <= 1 for a, b in zip(levels, levels[1:], strict=False)), (target, levels)
        assert all('scope="col"' in t for t in re.findall(r"<th[ >][^>]*>?", body))
        assert not re.search(r'(?:src|srcset|href|action)="(?:https?:|//)', body)
        assert body.count('aria-current="page"') == 1


# -- R9 golden ------------------------------------------------------------------------------


def test_golden_ladder(qw):
    body = body_of("/agent/claude/measured", qw.env)
    expected = (
        '<ol class="ladder">'
        '<li class="rung reached"><strong>L0</strong>: reached '
        '<span class="muted">inferred</span></li>'
        '<li class="rung reached"><strong>L1</strong>: reached '
        '<span class="muted">heuristic</span></li>'
    )
    assert expected in body
    assert (
        '<li class="rung reached"><strong>L2</strong>: reached '
        "(recall 5/5 (1.00), false positives 0 "
        "(claude 9.9.9, model haiku, 2026-12-01), 5 positive and 5 negative prompts) "
    ) in body
    assert (
        '<li class="rung reached"><strong>L3</strong>: reached (mean pass rate 1.00 over 5 scored '
        "tasks, K 3 (claude 9.9.9, model haiku, 2026-12-01); L2 reached) "
        '<span class="mark ok">current level</span><span class="muted">heuristic</span></li>'
    ) in body
    assert (
        '<li class="rung not-measured"><strong>L4</strong>: not measured '
        '(this version has no check for this level) <span class="mark info">next level</span>'
        '<span class="muted">not measured</span></li>'
    ) in body


def test_golden_stale(qw):
    body = body_of("/agent/claude/stale", qw.env)
    assert (
        '<li class="rung stale"><strong>L2</strong>: stale (the agent file changed since the '
        "routing result of claude 9.9.9, model haiku, 2026-12-01) "
        '<span class="mark info">next level</span><span class="muted">heuristic</span></li>'
    ) in body
    assert (
        '<li class="rung not-measured"><strong>L3</strong>: not measured '
        '<span class="muted">heuristic</span></li>'
    ) in body
    assert '<p class="warning">' + ui_quality.STALE_NOTE + "</p>" in body


def test_pairs_list_is_capped_with_a_note(env):
    files = {
        f"twin-{i:02d}.md": claude_text(
            f"twin-{i:02d}", f"Reviews pull requests for style problems.{WHEN}", BODY
        )
        for i in range(30)
    }
    folder = make_folder(env.root / "t" / ".claude" / "agents", files)
    assert env.run("sources", "add", str(folder))[0] == 0
    body = body_of("/quality", env)
    pair_rows = [r for r in cells(body) if len(r) == 4 and re.fullmatch(r"\d\.\d\d", r[3])]
    assert len(pair_rows) == ui_quality.MAX_PAIRS
    assert f"{435 - ui_quality.MAX_PAIRS} more pairs are not shown" in body


def test_worktree_copies_of_one_repo_count_once(env):
    from test_ui_map import project, register, worktree

    text = claude_text("shared", "Summarises meeting notes into short lists." + WHEN, BODY)
    base = env.root / "work"
    main = project(base, "alpha", {"shared.md": text})
    first = worktree(base, "alpha", "alpha-wt1", {"shared.md": text})
    second = worktree(base, "alpha", "alpha-wt2", {"shared.md": text})
    register(env, main, first, second)
    body = body_of("/quality", env)
    assert "1 agent, 3 files." in body
    rows = [r for r in cells(body) if r and r[0].startswith("shared")]
    assert len(rows) == 1 and "3 copies" in rows[0][0]
    home = [r for r in cells(body_of("/", env)) if r[0].startswith("shared")]
    assert len(home) == 1 and "+2 worktree copies" in home[0][0]


def test_the_list_counts_only_worktree_copies_not_other_projects(env):
    from test_ui_map import project, register, worktree

    text = claude_text("shared", "Summarises meeting notes into short lists." + WHEN, BODY)
    base = env.root / "work"
    alpha = project(base, "alpha", {"shared.md": text})
    wt = worktree(base, "alpha", "alpha-wt", {"shared.md": text})
    beta = project(base, "beta", {"shared.md": text})
    register(env, alpha, wt, beta)
    names = [r[0] for r in cells(body_of("/", env)) if r[0].startswith("shared")]
    assert sorted("+1 worktree copies" in n for n in names) == [False, True]
    assert not any("+2 worktree copies" in n for n in names)


# -- ADR 0026: state of testing and the how-to ----------------------------------------------


@pytest.fixture
def solo(env) -> QWorld:
    agents = make_folder(
        env.root / "proj" / ".claude" / "agents",
        {"solo.md": claude_text("solo", "Summarises meeting notes into short lists." + WHEN, BODY)},
    )
    assert env.run("sources", "add", str(agents))[0] == 0
    return QWorld(env, agents)


def test_banner_none_when_no_result_is_stored(solo):
    body = body_of("/quality", solo.env)
    assert '<section class="testing testing-none">' in body
    assert "<strong>No quality test has ever been run here</strong>" in body
    assert '<details id="how-to" open="open">' in body


def test_banner_some_counts_agents_and_date(solo):
    solo.routing("solo")
    body = body_of("/quality", solo.env)
    assert '<section class="testing testing-some">' in body
    assert "<strong>Some agents were tested</strong>" in body
    assert (
        "1 of 1 agents have a routing result (L2) and 0 have a task result (L3). "
        f"The latest run was on {DATE}." in body
    )
    assert '<details id="how-to">' in body  # closed


def test_banner_stale_when_a_result_no_longer_matches(solo):
    solo.routing("solo", sha="e" * 64)
    body = body_of("/quality", solo.env)
    assert '<section class="testing testing-stale">' in body
    assert "<strong>Results are stale</strong>" in body
    assert "testing-none" not in body and '<details id="how-to">' in body


def test_banner_counts_a_distinct_agent_once(qw):
    body = body_of("/quality", qw.env)
    assert "2 of 4 agents have a routing result (L2) and 1 have a task result (L3)" in body
    assert "testing-stale" in body  # the `stale` agent


def test_howto_commands_are_valid_for_the_real_parser(solo):
    from agentcellar.cli import build_parser

    body = body_of("/quality", solo.env)
    section = body.split('<details id="how-to"', 1)[1].split("</details>", 1)[0]
    commands = re.findall(r"<code>(.*?)</code>", section)
    assert len(commands) == 5
    parser = build_parser()
    for text in commands:
        words = text.split()
        if words[0].startswith("AGENTCELLAR_RUN_LIVE="):
            assert words[0] == "AGENTCELLAR_RUN_LIVE=1"
            words = words[1:]
        assert words[0] == "agentcellar"
        parser.parse_args(words[1:])  # exits with an error if the CLI would refuse it
    assert f"at most {ui_quality.MAX_PROMPTS['claude']} prompts" in section
    assert f"at most {ui_quality.MAX_RUNS} runs" in section


def test_untested_panel_has_the_command_for_that_agent_and_a_link(qw):
    body = body_of("/agent/claude/good", qw.env)
    assert "<code>AGENTCELLAR_RUN_LIVE=1 agentcellar eval run good --tool claude</code>" in body
    assert "<code>AGENTCELLAR_RUN_LIVE=1 agentcellar eval routing SET --live claude</code>" in body
    assert 'href="/quality#how-to"' in body


def test_panel_does_not_print_an_untested_command_twice(qw):
    body = body_of("/agent/claude/good", qw.env)
    assert body.count("agentcellar eval run good --tool claude") == 1
    assert body.count("agentcellar eval routing SET --live claude") == 1
    assert "<code>agentcellar check good</code>" in body


def test_untested_command_quotes_a_name_that_needs_it():
    assert ui_quality._l3_command("my agent", "codex") == (
        "AGENTCELLAR_RUN_LIVE=1 agentcellar eval run 'my agent' --tool codex"
    )


def test_level_legend_on_home_and_map_and_about_paragraph(qw):
    for target in ("/", "/map"):
        body = body_of(target, qw.env)
        assert "Level = what was checked, not a score." in body, target
        assert 'href="/quality#how-to"' in body
    about = body_of("/quality/about", qw.env)
    assert "<h2>Why most agents show no L2 or L3</h2>" in about
    assert 'href="/quality#how-to"' in about
