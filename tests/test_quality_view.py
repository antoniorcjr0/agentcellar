"""The view model of the Quality pages (ADR 0023): ladder, reasons, summaries, counts, order."""

from dataclasses import replace

from agentcellar.agent_map import AgentMap, Occurrence
from agentcellar.quality import NOT_REACHED, build_report
from agentcellar.quality_view import (
    BEYOND,
    NEVER,
    NO_ROUTING,
    NO_TASKS,
    agent_quality,
    matches,
    overview,
)
from agentcellar.routing import PromptRun, StoredResult
from agentcellar.tasks import StoredTask, StoredTasks
from conftest import make_agent

GOOD = "Reviews code changes for style problems. Use proactively after code changes."
BODY = "Review the diff and report each problem with its file and line. " * 6
SHA = "a" * 64


def agent(name="reviewer", description=GOOD, path=None, sha=SHA):
    base = make_agent(name, description, BODY, "claude", path)
    return replace(
        base, content_hash=sha, native={"name": name, "description": description, "tools": "Read"}
    )


def routing(name="reviewer", sha=SHA, date="2026-12-01", good=5, tool="claude"):
    runs = tuple(PromptRun(f"p{n}", name, name if n < good else "none", "x") for n in range(5))
    runs = tuple(replace(r, outcome="correct" if r.got == r.expect else "wrong") for r in runs)
    runs += tuple(PromptRun(f"q{n}", "none", "none", "correct") for n in range(5))
    return StoredResult(tool, "1.0", "haiku", date, 1, sha, runs)


def tasks(counts, sha=SHA, date="2026-12-02", tool="claude"):
    stored = tuple(
        StoredTask(f"t{i}", True, passed, trials, "first words" if i == 0 else "")
        for i, (passed, trials) in enumerate(counts)
    )
    return StoredTasks(tool, "1.0", "haiku", date, 1, sha, stored)


GOOD_TASKS = [(3, 3)] * 5


def quality(agents, results=None, task_results=None, which=0):
    report = build_report(agents, [], None, [], False, None, (), results or {}, task_results or {})
    return report, agent_quality(
        report,
        report.agents[which],
        (),
        (results or {}).get(("claude", report.agents[which].name), ()),
        (task_results or {}).get(("claude", report.agents[which].name), ()),
    )


def states(q):
    return {r.level: r.state for r in q.ladder.rungs}


def test_only_l1_known_and_never_measured():
    _, q = quality([agent()])
    assert q.level == "L1" and q.last == NEVER and not q.stale
    assert states(q) == {
        "L0": "reached",
        "L1": "reached",
        "L2": "not measured",
        "L3": "not measured",
        "L4": "not measured",
        "L5": "not measured",
    }
    assert (q.ladder.current, q.ladder.next) == ("L1", "L2")
    reasons = {r.level: r.reason for r in q.ladder.rungs}
    assert reasons["L2"] == NO_ROUTING
    assert reasons["L3"] == ""  # beyond the next level: only "not measured"


def test_l0_not_reached_for_a_repeated_name_in_one_folder():
    one = agent(path="/src/a/reviewer.md")
    two = agent(path="/src/a/sub/reviewer.md")
    report = build_report([one, two], [], None, ["/src/a"], False)
    assert {a.level for a in report.agents} == {NOT_REACHED}
    q = agent_quality(report, report.agents[0])
    assert q.ladder.rungs[0].state == "not reached"
    assert q.ladder.rungs[0].reason == "another file with this name in the same source folder"
    assert (q.ladder.current, q.ladder.next) == ("", "L0")


def test_l1_reason_counts_warnings_and_names_rules():
    _, q = quality([agent(description="x")])
    assert q.level == "L0"
    assert q.ladder.rungs[1].reason == "2 warnings from L1 rules: Q01, Q02"
    assert (q.ladder.current, q.ladder.next) == ("L0", "L1")
    assert [f.rule for f in q.findings] == ["Q01", "Q02"]


def test_l1_reason_names_the_competing_agent_for_the_second_of_a_pair():
    one = agent("alpha")
    two = agent("beta")
    report = build_report([one, two], [], None, [], False)
    second = next(a for a in report.agents if a.see)
    q = agent_quality(report, second)
    assert q.ladder.rungs[1].reason.startswith("see Q06 under ")


def test_l2_reached_shows_tool_model_date_and_counts():
    _, q = quality([agent()], {("claude", "reviewer"): [routing()]})
    assert q.level == "L2" and q.last == "2026-12-01"
    rung = q.ladder.rungs[2]
    assert rung.state == "reached" and "claude 1.0, model haiku, 2026-12-01" in rung.detail
    assert "5 positive and 5 negative prompts" in rung.detail
    assert (q.ladder.current, q.ladder.next) == ("L2", "L3")
    assert q.ladder.rungs[3].reason == NO_TASKS
    tool = q.l2[0]
    assert (tool.positives, tool.negatives, tool.recall) == (5, 5, "5/5 (1.00)")
    assert len(tool.prompts) == 10


def test_l2_stale_is_not_claimed():
    old = routing(sha="b" * 64)
    _, q = quality([agent()], {("claude", "reviewer"): [old]})
    assert q.level == "L1" and q.stale and q.last == "2026-12-01"
    assert q.ladder.rungs[2].state == "stale"
    assert (
        "changed since the routing result of claude 1.0, model haiku, 2026-12-01"
        in q.ladder.rungs[2].reason
    )
    assert q.ladder.next == "L2" and q.l2[0].stale


def test_l2_not_reached_carries_its_numbers():
    _, q = quality([agent()], {("claude", "reviewer"): [routing(good=2)]})
    rung = q.ladder.rungs[2]
    assert rung.state == "not reached"
    assert "recall 2/5 (0.40), false positives 0" in rung.reason


def test_l2_too_small_carries_its_numbers():
    small = replace(routing(), runs=routing().runs[:3])
    _, q = quality([agent()], {("claude", "reviewer"): [small]})
    assert q.ladder.rungs[2].state == "not reached"
    assert "too small to rate" in q.ladder.rungs[2].reason
    assert "at least 5 of each" in q.ladder.rungs[2].reason


def test_l3_reached_while_l2_is_not_measured():
    _, q = quality([agent()], {}, {("claude", "reviewer"): [tasks(GOOD_TASKS)]})
    assert q.level == "L3"
    assert states(q)["L2"] == "not measured" and states(q)["L3"] == "reached"
    assert (q.ladder.current, q.ladder.next) == ("L3", "L4")
    assert q.ladder.rungs[4].reason == BEYOND
    task = q.l3[0].tasks[0]
    assert (task.rate, task.at_k, task.hat_k, task.excerpt) == ("1.00", True, True, "first words")


def test_l3_needs_l2_when_a_routing_result_is_not_reached():
    _, q = quality(
        [agent()],
        {("claude", "reviewer"): [routing(good=2)]},
        {("claude", "reviewer"): [tasks(GOOD_TASKS)]},
    )
    assert q.level == "L1"
    assert states(q)["L2"] == "not reached"
    assert q.ladder.next == "L2"
    assert q.ladder.rungs[3].state == "not measured"  # above the next level


def test_l3_stale_not_reached_and_too_small():
    _, stale = quality(
        [agent()],
        {("claude", "reviewer"): [routing()]},
        {("claude", "reviewer"): [tasks(GOOD_TASKS, sha="c" * 64)]},
    )
    assert stale.level == "L2" and stale.stale
    assert stale.ladder.rungs[3].state == "stale"
    _, low = quality(
        [agent()],
        {("claude", "reviewer"): [routing()]},
        {("claude", "reviewer"): [tasks([(1, 3)] * 5)]},
    )
    assert low.ladder.rungs[3].state == "not reached"
    assert "mean pass rate 0.33 over 5 scored tasks, K 3" in low.ladder.rungs[3].reason
    _, small = quality(
        [agent()],
        {("claude", "reviewer"): [routing()]},
        {("claude", "reviewer"): [tasks([(3, 3)] * 2)]},
    )
    assert "at least 5 and 3" in small.ladder.rungs[3].reason


def test_l3_reason_when_l1_is_missing_and_next_is_l1():
    # L3 numbers are shown on the rung only when it is the next one; here L1 is next
    _, q = quality([agent(description="x")], {}, {("claude", "reviewer"): [tasks(GOOD_TASKS)]})
    assert q.ladder.next == "L1"
    assert q.ladder.rungs[3].state == "not measured"


def test_last_measurement_is_the_latest_date_over_all_tools():
    both = {("claude", "reviewer"): [routing(date="2026-12-01")]}
    other = {("claude", "reviewer"): [tasks(GOOD_TASKS, date="2026-12-09")]}
    _, q = quality([agent()], both, other)
    assert q.last == "2026-12-09"


def test_overview_counts_order_ranking_pairs_and_stale():
    good = agent("good")
    measured = agent(
        "measured", "Audits database migrations for risky locks. Use when a migration is added."
    )
    warned = agent("warned", description="x")
    stale = agent(
        "stale", "Writes release notes from merged changes. Use when preparing a release."
    )
    results = {
        ("claude", "measured"): [routing("measured")],
        ("claude", "stale"): [routing("stale", sha="d" * 64)],
    }
    report = build_report([good, measured, warned, stale], [], None, [], False, None, (), results)
    found = AgentMap((), (), (), (), ())
    o = overview(report, found)
    assert dict(o.counts) == {"L3": 0, "L2": 1, "L1": 2, "L0": 1, "L0 not reached": 0}
    assert [r.name for r in o.rows] == ["warned", "good", "stale", "measured"]
    assert o.total == 4
    assert [(s.name, s.kind, s.date) for s in o.stale] == [("stale", "L2", "2026-12-01")]
    assert o.ranking[0].rule in ("Q01", "Q02") and o.ranking[0].count == 1
    assert [r.count for r in o.ranking] == sorted((r.count for r in o.ranking), reverse=True)
    assert o.rows[0].scope == "not on the map"
    assert o.pairs == ()


def test_overview_order_puts_more_warnings_first_then_names():
    a = agent("a-agent", description="x")
    b = agent("b-agent", description="y" * 10 + " use when asked")
    c = agent("c-agent")
    report = build_report([c, b, a], [], None, [], False)
    names = [r.name for r in overview(report, AgentMap((), (), (), (), ())).rows]
    assert names == ["a-agent", "b-agent", "c-agent"]


def test_overview_pairs_and_divergent_groups():
    one = agent("first", "Reviews pull requests for style problems and gives feedback quickly.")
    two = agent("second", "Reviews pull requests for style problems and gives feedback quickly.")
    copies = tuple(
        Occurrence("claude", "first", p, "project", f"p{i}", "canonical", "divergent", False, "")
        for i, p in enumerate(("/b/first.md", "/a/first.md"))
    )
    found = AgentMap((), (), (), copies, ())
    report = build_report([one, two], [], found, [], False)
    o = overview(report, found)
    assert len(o.pairs) == 1 and {o.pairs[0].first_name, o.pairs[0].second_name} == {
        "first",
        "second",
    }
    assert [(d.name, d.paths) for d in o.divergent] == [("first", ("/a/first.md", "/b/first.md"))]


def test_filters_change_only_the_rows():
    warned = agent("warned", description="x")
    good = agent("good")
    report = build_report([warned, good], [], None, [], False)
    o = overview(report, AgentMap((), (), (), (), ()))
    assert [r.name for r in o.rows if matches(r, level="L0")] == ["warned"]
    assert [r.name for r in o.rows if matches(r, rule="Q01")] == ["warned"]
    assert [r.name for r in o.rows if matches(r, platform="codex")] == []
    assert [r.name for r in o.rows if matches(r, stale="only")] == []
    assert [r.name for r in o.rows if matches(r, level="none")] == []
    assert o.total == 2


def test_report_keeps_the_competing_pairs_with_both_paths():
    one = agent("first", "Reviews pull requests for style problems and gives feedback quickly.")
    two = agent("second", "Reviews pull requests for style problems and gives feedback quickly.")
    report = build_report([one, two], [], None, [], False)
    (pair,) = report.pairs
    assert (pair.first_name, pair.second_name, pair.score) == ("first", "second", 1.0)
    assert pair.first_path.endswith("first") and pair.second_path.endswith("second")


def test_stored_task_excerpt_is_the_first_transcript_cut_and_may_be_absent():
    from agentcellar.tasks import EXCERPT, stored_tasks_from_dict

    def stored(runs):
        task = {"id": "t", "scored": True, "passed": 1, "trials": 1}
        if runs is not None:
            task["runs"] = runs
        data = {
            "schema": 1,
            "kind": "tasks",
            "date": "2026-12-01",
            "tool": "claude",
            "tool_version": "1",
            "model": "m",
            "agent_sha256": SHA,
            "tasks": [task],
        }
        return stored_tasks_from_dict(data, 1).tasks[0].excerpt

    assert stored([{"transcript": "x" * 900}, {"transcript": "second"}]) == "x" * EXCERPT
    assert stored(None) == "" and stored([]) == "" and stored(["no"]) == ""
    assert stored([{"transcript": 5}]) == ""
