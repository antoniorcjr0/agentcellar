"""Stored routing results, the L2 line of `check`, and the fixture set of the epic."""

import hashlib
import json
import os
import re
from pathlib import Path

import pytest

from agentcellar.cellar import CellarError
from agentcellar.eval_files import read_results, result_folder, write_result
from agentcellar.routing import (
    LiveRun,
    PromptRun,
    StoredResult,
    l2_for,
    l2_lines,
    latest_per_tool,
    parse_set,
    result_record,
)
from conftest import make_folder, snapshot

FIXTURE = Path(__file__).parent / "fixtures" / "routing"
GOLDEN = Path(__file__).parent / "golden"
DATE = "2026-12-17"
BODY = "Review the diff and report each problem with its file and line. " * 6
AGENTS = {
    "st-reached": "Audits database migrations for unsafe locks. Use when schema changes.",
    "st-notreached": "Formats source files with the project style guide. Use when files change.",
    "st-small": "Summarizes release notes from merged changes. Use when a release is near.",
    "st-stale": "Triages incoming bug reports by severity. Use when reports arrive.",
    "st-none": "Plans staged rollouts of new features. Use for launch work.",
}


def agent_file(name: str, body: str = BODY) -> str:
    return f"---\nname: {name}\ndescription: {AGENTS[name]}\ntools: Read\n---\n{body}"


def run_of(expect: str, got: str, number: int) -> PromptRun:
    outcome = "correct" if expect == got else "wrong"
    return PromptRun(f"{expect} {number}", expect, got, outcome)


def the_runs() -> tuple[PromptRun, ...]:
    runs = []
    for name, wrong in (("st-reached", 0), ("st-notreached", 2), ("st-stale", 0)):
        runs += [run_of(name, "none" if n < wrong else name, n) for n in range(5)]
    runs += [run_of("st-small", "st-small", n) for n in range(3)]
    runs += [run_of("none", "none", n) for n in range(6)]
    return tuple(runs)


def live_run(tool: str = "claude", runs: tuple[PromptRun, ...] | None = None) -> LiveRun:
    names = tuple(sorted(n for n in AGENTS if n != "st-none"))
    return LiveRun(tool, "9.9.9", "haiku", names, runs or the_runs(), 24, "0" * 64, "a limit")


def l2_world(env) -> Path:
    """Five agents, one in each state of L2, results written by the real writer."""
    folder = make_folder(env.root / "claude-src", {f"{n}.md": agent_file(n) for n in AGENTS})
    assert env.run("sources", "add", str(folder))[0] == 0
    live = live_run()
    for name in live.names:
        digest = (
            "f" * 64
            if name == "st-stale"
            else hashlib.sha256(folder.joinpath(f"{name}.md").read_bytes()).hexdigest()
        )
        write_result(env.cellar, "claude", name, DATE, result_record(live, name, digest, DATE))
    os.chdir(make_folder(env.root / "work", {}))
    return folder


@pytest.fixture(autouse=True)
def back_to_cwd():
    here = Path.cwd()
    yield
    os.chdir(here)


def normalized(env, text: str) -> str:
    return text.replace(str(env.home), "<HOME>").replace(str(env.root), "<ROOT>")


def levels(out: str) -> dict[str, str]:
    return {a["name"]: a["level"] for a in json.loads(out)["agents"]}


def test_check_l2_golden_text(env):
    l2_world(env)
    code, out, err = env.run("check")
    assert (code, err) == (0, "")
    assert (GOLDEN / "check_l2.txt").read_text(encoding="utf-8") == normalized(env, out)


def test_check_l2_golden_json(env):
    l2_world(env)
    code, out, err = env.run("check", "--json")
    assert (code, err) == (0, "")
    assert (GOLDEN / "check_l2.json").read_text(encoding="utf-8") == normalized(env, out)
    data = json.loads(out)
    states = {a["name"]: a["l2"]["state"] for a in data["agents"]}
    assert states == {
        "st-none": "not measured",
        "st-notreached": "not reached",
        "st-reached": "reached",
        "st-small": "too small to rate",
        "st-stale": "stale",
    }
    assert levels(out)["st-reached"] == "L2" and levels(out)["st-stale"] == "L1"
    assert data["summary"]["by_level"]["L2"] == 1


def test_reaching_l2_needs_l1_first(env):
    vague = make_folder(
        env.root / "vague",
        {"st-vague.md": "---\nname: st-vague\ndescription: Helps.\ntools: Read\n---\n" + BODY},
    )
    assert env.run("sources", "add", str(vague))[0] == 0
    runs = tuple(run_of("st-vague", "st-vague", n) for n in range(5))
    runs += tuple(run_of("none", "none", n) for n in range(5))
    live = LiveRun("claude", "9.9.9", "haiku", ("st-vague",), runs, 10, "0" * 64, "a limit")
    digest = hashlib.sha256((vague / "st-vague.md").read_bytes()).hexdigest()
    write_result(
        env.cellar, "claude", "st-vague", DATE, result_record(live, "st-vague", digest, DATE)
    )
    os.chdir(make_folder(env.root / "work", {}))
    data = json.loads(env.run("check", "--json")[1])
    mine = data["agents"][0]
    assert (mine["level"], mine["l2"]["state"]) == ("L0", "reached")


def test_changed_file_makes_result_stale(env):
    folder = l2_world(env)
    assert levels(env.run("check", "--json")[1])["st-reached"] == "L2"
    changed = folder / "st-reached.md"
    changed.write_text(agent_file("st-reached", BODY + "Also check the locks."), encoding="utf-8")
    code, out, _ = env.run("check", "--json")
    assert code == 0
    mine = next(a for a in json.loads(out)["agents"] if a["name"] == "st-reached")
    assert (mine["level"], mine["l2"]["state"]) == ("L1", "stale")
    assert "L2 claude haiku 2026-12-17: stale" in env.run("check", "st-reached")[1]


def test_check_without_evals_creates_nothing(env):
    folder = make_folder(env.root / "tidy", {"st-none.md": agent_file("st-none")})
    assert env.run("sources", "add", str(folder))[0] == 0
    os.chdir(make_folder(env.root / "work", {}))
    watched = (env.home, env.cellar, folder, env.root / "work")
    before = [snapshot(p) for p in watched]
    code, out, _ = env.run("check")
    assert code == 0 and "    L2: not measured\n" in out
    assert env.run("check", "--json")[0] == 0
    assert [snapshot(p) for p in watched] == before
    assert not (env.cellar / "evals").exists()


def test_check_never_writes_when_results_exist(env):
    l2_world(env)
    watched = (env.home, env.cellar, env.root / "claude-src", env.root / "work")
    before = [snapshot(p) for p in watched]
    assert env.run("check")[0] == 0
    assert [snapshot(p) for p in watched] == before


def test_an_unreadable_result_is_left_out_with_a_note(env):
    folder = l2_world(env)
    mine = result_folder(env.cellar, "claude", "st-reached")
    (mine / "routing-2026-12-20.json").write_text("{not json", encoding="utf-8")
    (mine / "routing-2026-12-21.json").symlink_to(mine / "routing-2026-12-17.json")
    (mine / "notes.txt").write_text("ignored", encoding="utf-8")
    code, out, err = env.run("check", "--json")
    assert (code, err) == (0, "")
    data = json.loads(out)
    assert sum("left out" in n for n in data["notes"]) == 2
    assert levels(out)["st-reached"] == "L2"
    assert folder.is_dir()


def test_a_result_with_a_wrong_schema_or_date_is_left_out(env):
    l2_world(env)
    mine = result_folder(env.cellar, "claude", "st-reached")
    good = json.loads((mine / "routing-2026-12-17.json").read_text(encoding="utf-8"))
    (mine / "routing-2026-12-18.json").write_text(
        json.dumps({**good, "schema": 99}), encoding="utf-8"
    )
    (mine / "routing-2026-12-19.json").write_text(json.dumps(good), encoding="utf-8")
    found, problems = read_results(env.cellar, [("claude", "st-reached")])
    assert len(found[("claude", "st-reached")]) == 1 and len(problems) == 2


def test_a_second_result_on_one_day_wins_and_nothing_is_overwritten(env, tmp_path):
    record = {"k": "first"}
    first = write_result(tmp_path, "claude", "a", DATE, record)
    second = write_result(tmp_path, "claude", "a", DATE, {"k": "second"})
    third = write_result(tmp_path, "claude", "a", DATE, {"k": "third"})
    assert [p.name for p in (first, second, third)] == [
        "routing-2026-12-17.json",
        "routing-2026-12-17-2.json",
        "routing-2026-12-17-3.json",
    ]
    assert json.loads(first.read_text(encoding="utf-8")) == {"k": "first"}
    dangling = first.parent / "routing-2026-12-18.json"
    dangling.symlink_to(tmp_path / "nowhere")
    assert write_result(tmp_path, "claude", "a", "2026-12-18", {}).name.endswith("-2.json")
    assert not (tmp_path / "nowhere").exists()


def test_a_hostile_platform_or_date_never_reaches_a_path(tmp_path):
    with pytest.raises(CellarError):
        write_result(tmp_path, "../x", "a", DATE, {})
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        write_result(tmp_path, "claude", "a", "../2026-12-17", {})
    assert not any(tmp_path.iterdir())


def test_latest_result_is_newest_date_then_highest_suffix(env):
    live = live_run()
    old = result_record(live, "st-reached", "a" * 64, "2026-12-01")
    worse = live_run(runs=tuple(PromptRun(r.prompt, r.expect, "none", "wrong") for r in the_runs()))
    for date, record_live in (("2026-12-01", live), (DATE, live), (DATE, worse)):
        write_result(
            env.cellar,
            "claude",
            "st-reached",
            date,
            result_record(record_live, "st-reached", "a" * 64, date),
        )
    found, _ = read_results(env.cellar, [("claude", "st-reached")])
    latest = latest_per_tool(found[("claude", "st-reached")])
    assert len(latest) == 1 and (latest[0].date, latest[0].suffix) == (DATE, 2)
    assert l2_for("st-reached", "a" * 64, found[("claude", "st-reached")]).state == "not reached"
    assert old["date"] == "2026-12-01"


def stored(tool: str, runs: tuple[PromptRun, ...], digest: str = "a" * 64) -> StoredResult:
    return StoredResult(tool, "1.0", "m", DATE, 1, digest, runs)


def test_one_tool_that_reached_is_enough_and_each_tool_is_shown():
    good, bad = (
        the_runs(),
        tuple(PromptRun(r.prompt, r.expect, "none", "wrong") for r in the_runs()),
    )
    result = l2_for("st-reached", "a" * 64, [stored("codex", bad), stored("claude", good)])
    assert result.reached and result.state == "reached"
    assert [t.tool for t in result.tools] == ["claude", "codex"]
    lines = l2_lines(result)
    assert lines[0].startswith("L2 claude m 2026-12-17: reached, recall 5/5 (1.00)")
    assert "false positives 0, heuristic" in lines[0]
    assert lines[1].startswith("L2 codex m 2026-12-17: not reached, recall 0/5 (0.00)")


def test_errors_are_shown_in_the_l2_line():
    runs = the_runs() + (PromptRun("boom", "st-reached", "", "error", "timeout"),)
    line = l2_lines(l2_for("st-reached", "a" * 64, [stored("claude", runs)]))[0]
    assert line.endswith(", errors 1 (left out)")


def test_hostile_text_in_a_result_cannot_drive_the_terminal():
    result = StoredResult("cl\x1b[2Jaude", "1\x07", "m\n", "2026-12-17", 1, "a" * 64, the_runs())
    line = l2_lines(l2_for("st-reached", "a" * 64, [result]))[0]
    assert "\x1b" not in line and "\x07" not in line and "\n" not in line


# -- the fixture set ---------------------------------------------------------------------------


def test_fixture_set_loads_and_is_rateable():
    items = parse_set((FIXTURE / "set.yaml").read_bytes()).items
    assert 45 <= len(items) <= 55
    agents = sorted(p.stem for p in (FIXTURE / "agents").glob("*.md"))
    assert len(agents) == 8
    expects = [i.expect for i in items]
    positives = {a: expects.count(a) for a in agents}
    assert set(expects) <= set(agents) | {"none"}
    assert sum(n >= 5 for n in positives.values()) >= 6
    assert expects.count("none") >= 5
    accented = re.compile("[\u00c0-\u00ff]")
    portuguese = [i for i in items if i.expect == "none" and accented.search(i.prompt)]
    assert len(portuguese) >= 3
    both = {
        "Write tests for the checkout code.": "unit-test-writer",
        "Describe the merged changes in a form we can publish with the release.": (
            "release-notes-writer"
        ),
    }
    assert all(next(i.expect for i in items if i.prompt == p) == e for p, e in both.items())
    for name in agents:  # every agent leaves at least five negatives
        assert len(items) - positives[name] >= 5


def test_fixture_gives_eight_agents_for_each_platform(env):
    for folder in ("agents", "codex-agents"):
        assert env.run("sources", "add", str(FIXTURE / folder))[0] == 0
    code, out, _ = env.run("list", "--json")
    assert code == 0
    platforms = [a["platform"] for a in json.loads(out)["agents"]]
    assert (platforms.count("claude"), platforms.count("codex")) == (8, 8)
