"""Stored task results and the L3 line of `check` (ADR 0022)."""

import hashlib
import json
import os
import shutil
from pathlib import Path

import pytest

from agentcellar.eval_files import read_results, read_task_results, result_folder, write_result
from agentcellar.routing import LiveRun, PromptRun
from agentcellar.routing import result_record as routing_record
from agentcellar.tasks import Grader, Task, TaskRun, Trial, result_record
from conftest import make_folder, snapshot

FIXTURE = Path(__file__).parent / "fixtures" / "tasks"
NAME = "fact-reporter"
DATE = "2026-12-17"


@pytest.fixture(autouse=True)
def back_to_cwd():
    here = Path.cwd()
    yield
    os.chdir(here)


@pytest.fixture
def world(env):
    """The demo agent, registered, with its real hash; the working folder holds no agent."""
    folder = make_folder(env.root / "src", {})
    shutil.copy(FIXTURE / "fact-reporter.md", folder / "fact-reporter.md")
    assert env.run("sources", "add", str(folder))[0] == 0
    os.chdir(make_folder(env.root / "work", {}))
    env.file = folder / "fact-reporter.md"
    env.sha = hashlib.sha256(env.file.read_bytes()).hexdigest()
    return env


def runs_of(counts: list[tuple[int, int] | None]) -> list[TaskRun]:
    """One task per entry: (passed, trials), or None for a task that has only a rubric."""
    made = []
    for number, entry in enumerate(counts):
        graders = () if entry is None else (Grader("output_contains", "x"),)
        task = Task(f"t{number}", "p", "ws", graders, "judge it" if entry is None else "")
        c, n = entry or (0, 3)
        trials = tuple(Trial(i < c) for i in range(n))
        made.append(TaskRun(task, trials))
    return made


def put(
    env,
    counts: list[tuple[int, int] | None],
    *,
    sha: str | None = None,
    date: str = DATE,
    tool: str = "claude",
) -> Path:
    record = result_record(
        runs_of(counts),
        tool=tool,
        version="9.9.9",
        model="haiku",
        trials=max((e[1] for e in counts if e), default=3),
        name=NAME,
        agent_sha256=sha or env.sha,
        tasks_sha256="0" * 64,
        date=date,
        read_only=True,
        limitation="a limit",
    )
    return write_result(env.cellar, tool, NAME, date, record, "tasks")


def put_routing(env, correct: bool) -> None:
    got = NAME if correct else "none"
    runs = tuple(PromptRun(f"p{n}", NAME, got, "correct" if correct else "wrong") for n in range(5))
    runs += tuple(PromptRun(f"q{n}", "none", "none", "correct") for n in range(5))
    live = LiveRun("claude", "9.9.9", "haiku", (NAME,), runs, 10, "0" * 64, "a limit")
    write_result(env.cellar, "claude", NAME, DATE, routing_record(live, NAME, env.sha, DATE))


def agent_of(env, *args: str) -> dict:
    code, out, err = env.run("check", *args, "--json")
    assert (code, err) == (0, "")
    return json.loads(out)["agents"][0]


FIVE_GOOD = [(3, 3), (3, 3), (3, 3), (3, 3), (2, 3)]


def test_tasks_result_written_once_and_read_back(world):
    first = put(world, FIVE_GOOD)
    before = first.read_bytes()
    second = put(world, FIVE_GOOD)
    third = put(world, [(0, 3)], date="2026-12-18")
    assert [p.name for p in (first, second, third)] == [
        "tasks-2026-12-17.json",
        "tasks-2026-12-17-2.json",
        "tasks-2026-12-18.json",
    ]
    assert first.read_bytes() == before
    found, problems = read_task_results(world.cellar, [("claude", NAME)])
    assert problems == []
    stored = found[("claude", NAME)]
    assert sorted((r.date, r.suffix) for r in stored) == [
        ("2026-12-17", 1),
        ("2026-12-17", 2),
        ("2026-12-18", 1),
    ]
    one = next(r for r in stored if r.suffix == 2)
    assert (one.tool, one.version, one.model, one.agent_sha256) == (
        "claude",
        "9.9.9",
        "haiku",
        world.sha,
    )
    assert [(t.id, t.passed, t.trials) for t in one.tasks][-1] == ("t4", 2, 3)
    assert read_results(world.cellar, [("claude", NAME)]) == ({}, [])  # the kinds do not mix


def test_tasks_result_keeps_every_trial_and_cuts_the_transcript(world):
    long = Trial(True, (), "", "x" * 50_000)
    runs = [TaskRun(Task("t", "p", "ws", (Grader("output_contains", "x"),), "r"), (long,))]
    record = result_record(
        runs,
        tool="codex",
        version="v",
        model="m",
        trials=1,
        name=NAME,
        agent_sha256="a" * 64,
        tasks_sha256="b" * 64,
        date=DATE,
        read_only=False,
        limitation="l",
    )
    saved = record["tasks"][0]
    assert len(saved["runs"][0]["transcript"]) == 20 * 1024
    assert saved["rubric"] == "r" and saved["runs"][0]["passed"] is True
    assert record["agent_sha256"] == "a" * 64 and record["tasks_sha256"] == "b" * 64


def test_l3_reached_without_a_routing_set(world):
    put(world, FIVE_GOOD)
    mine = agent_of(world)
    assert (mine["level"], mine["l3"]["state"], mine["l3"]["basis"]) == (
        "L3",
        "reached",
        "no routing set",
    )
    out = world.run("check")[1]
    line = "    L3 claude haiku 2026-12-17: reached, mean pass rate 0.93 over 5 tasks, K 3, "
    assert line + "heuristic (no routing set)\n" in out
    assert "agents by level: L3 1, L1 0, L0 0, L0 not reached 0" in out


def test_l3_exactly_at_the_bar(world):
    put(world, [(3, 3), (3, 3), (3, 3), (3, 3), (0, 3)])  # mean 0.8
    assert agent_of(world)["l3"]["state"] == "reached"


@pytest.mark.parametrize(
    ("counts", "state", "words"),
    [
        (FIVE_GOOD[:4], "too small to rate", "scored tasks 4, K 3"),
        ([(2, 2)] * 5, "too small to rate", "scored tasks 5, K 2"),
        ([(2, 3)] * 5, "not reached", "mean pass rate 0.67"),
        ([(3, 3), (3, 3), (3, 3), (3, 3), (0, 3), (0, 3)], "not reached", "mean pass rate 0.67"),
        ([(3, 3)] * 4 + [None], "too small to rate", "scored tasks 4"),
    ],
)
def test_l3_not_reached(world, counts, state, words):
    put(world, counts)
    mine = agent_of(world)
    assert mine["l3"]["state"] == state and mine["level"] == "L1"
    assert words in world.run("check")[1]


def test_l3_a_task_with_only_a_rubric_is_not_counted(world):
    put(world, [(3, 3)] * 4 + [None, None])
    mine = agent_of(world)
    assert mine["l3"]["tools"][0]["scored_tasks"] == 4 and mine["level"] == "L1"


def test_l3_stale_after_an_edit(world):
    put(world, FIVE_GOOD)
    assert agent_of(world)["level"] == "L3"
    world.file.write_text(
        world.file.read_text(encoding="utf-8") + "\nAlso be brief.\n", encoding="utf-8"
    )
    mine = agent_of(world)
    assert (mine["level"], mine["l3"]["state"]) == ("L1", "stale")
    out = world.run("check", NAME)[1]
    assert "L3 claude haiku 2026-12-17: stale, the agent file changed since this run" in out


def test_l3_needs_l2_when_a_routing_set_exists(world):
    put(world, FIVE_GOOD)
    put_routing(world, correct=False)
    mine = agent_of(world)
    assert (mine["level"], mine["l3"]["state"]) == ("L1", "needs L2")
    assert mine["l3"]["basis"] == "L2 not reached"
    assert "needs L2 first (L2 not reached); the task bar is met: reached" in world.run("check")[1]


def test_l3_with_l2_reached(world):
    put(world, FIVE_GOOD)
    put_routing(world, correct=True)
    mine = agent_of(world)
    assert (mine["level"], mine["l3"]["basis"]) == ("L3", "L2 reached")
    assert "heuristic (L2 reached)" in world.run("check")[1]


def test_l3_an_agent_below_l1_needs_l1_and_never_shows_reached(world):
    world.file.write_text(
        "---\nname: fact-reporter\ndescription: Helps.\n---\nShort.\n", encoding="utf-8"
    )
    world.sha = hashlib.sha256(world.file.read_bytes()).hexdigest()
    put(world, FIVE_GOOD)
    mine = agent_of(world)
    assert (mine["l3"]["state"], mine["level"]) == ("needs L1", "L0")
    out = world.run("check")[1]
    assert "needs L1 first (the agent is below L1); the task bar is met" in out
    assert "heuristic (no routing set)" not in out


def test_l3_the_latest_result_of_a_tool_counts(world):
    put(world, FIVE_GOOD, date="2026-12-17")
    put(world, [(0, 3)] * 5, date="2026-12-18")
    mine = agent_of(world)
    assert mine["l3"]["state"] == "not reached" and mine["l3"]["tools"][0]["date"] == "2026-12-18"


def test_check_without_task_results_prints_no_l3_line(world):
    code, out, _ = world.run("check")
    assert code == 0 and "L3 " not in out.replace("L3 and", "")
    assert agent_of(world)["l3"] is None


def test_check_never_writes_when_task_results_exist(world):
    put(world, FIVE_GOOD)
    watched = (world.home, world.cellar, world.root / "src", world.root / "work")
    before = [snapshot(p) for p in watched]
    assert world.run("check")[0] == 0 and world.run("check", "--json")[0] == 0
    assert [snapshot(p) for p in watched] == before


def test_an_unreadable_task_result_is_left_out_with_a_note(world):
    put(world, FIVE_GOOD)
    mine = result_folder(world.cellar, "claude", NAME)
    (mine / "tasks-2026-12-20.json").write_text("{not json", encoding="utf-8")
    (mine / "tasks-2026-12-21.json").write_text(
        '{"schema": 1, "kind": "routing"}', encoding="utf-8"
    )
    (mine / "tasks-2026-12-22.json").symlink_to(mine / "tasks-2026-12-17.json")
    (mine / "tasks-2026-12-23.json").write_text(
        (mine / "tasks-2026-12-17.json").read_text(encoding="utf-8"), encoding="utf-8"
    )
    code, out, _ = world.run("check")
    assert code == 0 and out.count("left out") == 4
    assert (
        "tasks-2026-12-17.json left out" not in out and "L3 claude haiku 2026-12-17: reached" in out
    )


def test_a_hostile_task_result_cannot_break_check(world):
    put(world, FIVE_GOOD)
    path = result_folder(world.cellar, "claude", NAME) / "tasks-2026-12-19.json"
    data = json.loads(
        (result_folder(world.cellar, "claude", NAME) / "tasks-2026-12-17.json").read_text()
    )
    data["date"] = "2026-12-19"
    data["tasks"][0]["passed"] = 99
    path.write_text(json.dumps(data), encoding="utf-8")
    data["tasks"][0].update(passed=1, trials=True)
    (path.parent / "tasks-2026-12-20.json").write_text(json.dumps({**data, "date": "2026-12-20"}))
    code, out, _ = world.run("check")
    assert code == 0 and out.count("left out") == 2


def test_tasks_core_starts_no_program():
    src = Path(__file__).parent.parent / "src" / "agentcellar"
    text = (src / "tasks.py").read_text(encoding="utf-8")
    assert "subprocess" not in text and "os.system" not in text and "Popen" not in text
