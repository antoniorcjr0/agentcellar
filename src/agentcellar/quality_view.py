"""What the web page shows of quality (ADR 0023), as data. Pure: no HTML, no file, no program.

It composes the engine of `check` (`quality.py`) with the stored L2 and L3 results the caller has
already read. It never claims a level that the engine withheld.
"""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from agentcellar.agent_map import AgentMap, shown, worktree_folds
from agentcellar.quality import (
    L0,
    L1,
    L2_LEVEL,
    L3_LEVEL,
    LEVELS,
    NOT_REACHED,
    AgentResult,
    Finding,
    Pair,
    Report,
)
from agentcellar.quality_rules import L3_MIN_TASKS, L3_MIN_TRIALS, status_text
from agentcellar.routing import (
    MIN_SIDE,
    NOT_MEASURED,
    TOO_SMALL,
    StoredResult,
    ToolL2,
    latest_per_tool,
)
from agentcellar.tasks import NEEDS_L1, NEEDS_L2, StoredTasks, ToolL3, latest_tasks_per_tool

RUNGS = ("L0", "L1", "L2", "L3", "L4", "L5")
REACHED = "reached"
NOT_REACHED_STATE = "not reached"
STALE = "stale"
UNMEASURED = "not measured"
NO_ROUTING = "no routing result stored"
NO_TASKS = "no task result stored"
BEYOND = "this version has no check for this level"
NEVER = "never"
TESTING_NONE, TESTING_SOME, TESTING_STALE = "none", "some", "stale"
NONE = "none"  # in a filter: the same as `L0 not reached`
LEVEL_FILTERS = (*LEVELS, NONE)
RANK = {NOT_REACHED: 0, L0: 1, L1: 2, L2_LEVEL: 3, L3_LEVEL: 4}
LABELS = {
    "L0": "inferred",
    "L1": "heuristic",
    "L2": "heuristic",
    "L3": "heuristic",
    "L4": UNMEASURED,
    "L5": UNMEASURED,
}
LIMITS = (
    (
        "L0 and L1",
        "the structure of the agent file: its name, description, tools and copies",
        "whether the agent works well",
    ),
    (
        "L2",
        "which agent a tool picks for the prompts of your routing set",
        "whether the chosen agent does the task well",
    ),
    (
        "L3",
        "the outcome of your own tasks, with deterministic graders",
        "reliability, safety, or tasks outside your set",
    ),
)


@dataclass(frozen=True)
class Rung:
    level: str
    state: str  # reached, not reached, stale or not measured
    reason: str  # why it is not reached; empty when reached
    detail: str  # the measurement a reached or stale rung rests on
    label: str  # the status of the claim: inferred, heuristic or not measured


@dataclass(frozen=True)
class Ladder:
    rungs: tuple[Rung, ...]
    current: str  # the highest level reached; empty when none
    next: str  # the first level above it that is not reached


@dataclass(frozen=True)
class FindingView:
    rule: str
    title: str
    severity: str
    evidence: tuple[str, ...]
    suggestion: str
    status: str


@dataclass(frozen=True)
class PromptView:
    prompt: str
    expect: str
    chosen: str
    outcome: str


@dataclass(frozen=True)
class L2Tool:
    tool: str
    version: str
    model: str
    date: str
    state: str
    positives: int
    negatives: int
    errors: int
    recall: str
    false_positives: int
    prompts: tuple[PromptView, ...]

    @property
    def stale(self) -> bool:
        return self.state == STALE


@dataclass(frozen=True)
class TaskView:
    id: str
    scored: bool
    passed: int
    trials: int
    rate: str
    at_k: bool  # at least one trial passed
    hat_k: bool  # every trial passed; level L4, information only
    excerpt: str


@dataclass(frozen=True)
class L3Tool:
    tool: str
    version: str
    model: str
    date: str
    state: str
    scored: int
    trials: int
    mean: str
    tasks: tuple[TaskView, ...]

    @property
    def stale(self) -> bool:
        return self.state == STALE


@dataclass(frozen=True)
class AgentQuality:
    platform: str
    name: str
    path: str
    level: str
    ladder: Ladder
    findings: tuple[FindingView, ...]
    l2: tuple[L2Tool, ...]
    l3: tuple[L3Tool, ...]
    stale: bool
    last: str  # the latest measurement date, or `never`
    problems: tuple[str, ...]  # result files of this agent that could not be read


@dataclass(frozen=True)
class Row:
    platform: str
    name: str
    path: str
    scope: str
    level: str
    warnings: int
    last: str
    stale: bool
    rules: tuple[str, ...]
    copies: int = 1  # the files that hold this agent in worktrees of one project, itself included


@dataclass(frozen=True)
class Divergent:
    platform: str
    name: str
    paths: tuple[str, ...]


@dataclass(frozen=True)
class StaleResult:
    platform: str
    name: str
    kind: str  # L2 or L3
    tool: str
    date: str


@dataclass(frozen=True)
class RuleCount:
    rule: str
    title: str
    severity: str
    status: str
    count: int


@dataclass(frozen=True)
class Overview:
    total: int  # distinct agents
    files: int  # agent files, worktree copies included
    counts: tuple[tuple[str, int], ...]
    rows: tuple[Row, ...]
    ranking: tuple[RuleCount, ...]
    pairs: tuple[Pair, ...]
    divergent: tuple[Divergent, ...]
    stale: tuple[StaleResult, ...]


@dataclass(frozen=True)
class Testing:
    """What was ever tested in this cellar, over distinct agents (ADR 0026)."""

    state: str  # TESTING_NONE, TESTING_SOME or TESTING_STALE
    total: int
    with_l2: int
    with_l3: int
    stale: int
    last: str  # the date of the latest stored run, or `never`


# -- the ladder -------------------------------------------------------------------------------


def _who(tool: str, version: str, model: str, date: str) -> str:
    return shown(f"{tool} {version}, model {model}, {date}")


def _warnings(a: AgentResult) -> list[Finding]:
    return [f for f in a.findings if f.rule.severity == "warn"]


def _rung(level: str, state: str, reason: str = "", detail: str = "") -> Rung:
    return Rung(level, state, reason, detail, LABELS[level])


def _l0(a: AgentResult) -> Rung:
    if a.level == NOT_REACHED:
        return _rung(
            "L0", NOT_REACHED_STATE, "another file with this name in the same source folder"
        )
    return _rung("L0", REACHED)


def _l1(a: AgentResult) -> Rung:
    if a.level in (L1, L2_LEVEL, L3_LEVEL):
        return _rung("L1", REACHED)
    warns = _warnings(a)
    if warns:
        ids = ", ".join(sorted({f.rule.id for f in warns}))
        count = len(warns)
        return _rung(
            "L1",
            NOT_REACHED_STATE,
            f"{count} warning{'' if count == 1 else 's'} from L1 rules: {ids}",
        )
    return _rung("L1", NOT_REACHED_STATE, a.see or "needs L0")


def _tool_l2(a: AgentResult) -> ToolL2 | None:
    if a.l2 is None or not a.l2.tools:
        return None
    return next((t for t in a.l2.tools if t.state == a.l2.state), a.l2.tools[0])


def _l2(a: AgentResult) -> Rung:
    t = _tool_l2(a)
    if t is None:
        return _rung("L2", UNMEASURED, NO_ROUTING)
    who = _who(t.tool, t.version, t.model, t.date)
    c = t.counts
    if t.state == STALE:
        return _rung("L2", STALE, f"the agent file changed since the routing result of {who}")
    if t.state == TOO_SMALL:
        return _rung(
            "L2",
            NOT_REACHED_STATE,
            f"too small to rate ({who}): {c.positives} positive and {c.negatives} negative "
            f"prompts, at least {MIN_SIDE} of each",
        )
    numbers = f"recall {c.recall.text()}, false positives {c.false_positives} ({who})"
    if t.state != REACHED:
        return _rung("L2", NOT_REACHED_STATE, f"{numbers}; needs recall 0.80 and no false positive")
    if a.level not in (L2_LEVEL, L3_LEVEL):
        return _rung("L2", NOT_REACHED_STATE, f"needs L1 first; {numbers}")
    return _rung(
        "L2",
        REACHED,
        detail=f"{numbers}, {c.positives} positive and {c.negatives} negative prompts",
    )


def _tool_l3(a: AgentResult) -> ToolL3 | None:
    if a.l3 is None or not a.l3.tools:
        return None
    return next((t for t in a.l3.tools if t.state == a.l3.state), a.l3.tools[0])


def _mean(t: ToolL3) -> str:
    return "not rated" if t.rate is None else f"{float(t.rate):.2f}"


def _l3(a: AgentResult) -> Rung:
    t = _tool_l3(a)
    if a.l3 is None or t is None or a.l3.state == NOT_MEASURED:
        return _rung("L3", UNMEASURED, NO_TASKS)
    who = _who(t.tool, t.version, t.model, t.date)
    numbers = f"mean pass rate {_mean(t)} over {t.scored} scored tasks, K {t.trials} ({who})"
    state = a.l3.state
    if state == STALE:
        return _rung("L3", STALE, f"the agent file changed since the task result of {who}")
    if state == TOO_SMALL:
        return _rung(
            "L3",
            NOT_REACHED_STATE,
            f"too small to rate ({who}): {t.scored} scored tasks and K {t.trials}, at least "
            f"{L3_MIN_TASKS} and {L3_MIN_TRIALS}",
        )
    if state in (NEEDS_L1, NEEDS_L2):
        first = "L1" if state == NEEDS_L1 else f"L2 ({a.l3.basis})"
        return _rung(
            "L3", NOT_REACHED_STATE, f"needs {first} first; the task bar is met: {numbers}"
        )
    if state != REACHED:
        return _rung("L3", NOT_REACHED_STATE, f"{numbers}; needs a mean pass rate of 0.80")
    return _rung("L3", REACHED, detail=f"{numbers}; {a.l3.basis}")


def ladder_of(a: AgentResult) -> Ladder:
    rungs = [
        _l0(a),
        _l1(a),
        _l2(a),
        _l3(a),
        _rung("L4", UNMEASURED, BEYOND),
        _rung("L5", UNMEASURED, BEYOND),
    ]
    reached = [i for i, r in enumerate(rungs) if r.state == REACHED]
    top = reached[-1] if reached else -1
    following = next((i for i in range(top + 1, len(rungs)) if rungs[i].state != REACHED), None)
    shown_rungs = [
        r
        if following is None or i <= following or r.state == REACHED
        else _rung(r.level, UNMEASURED, r.reason if r.level in ("L4", "L5") else "")
        for i, r in enumerate(rungs)
    ]
    return Ladder(
        tuple(shown_rungs),
        rungs[top].level if top >= 0 else "",
        rungs[following].level if following is not None else "",
    )


# -- one agent --------------------------------------------------------------------------------


def _finding_view(f: Finding) -> FindingView:
    r = f.rule
    return FindingView(r.id, r.title, r.severity, f.evidence, r.suggestion, status_text(r))


def _l2_tools(a: AgentResult, stored: Sequence[StoredResult]) -> tuple[L2Tool, ...]:
    if a.l2 is None:
        return ()
    by_tool = {r.tool: r for r in latest_per_tool(stored)}
    tools = []
    for t in a.l2.tools:
        result = by_tool.get(t.tool)
        runs = result.runs if result else ()
        tools.append(
            L2Tool(
                shown(t.tool),
                shown(t.version),
                shown(t.model),
                shown(t.date),
                t.state,
                t.counts.positives,
                t.counts.negatives,
                t.counts.errors,
                t.counts.recall.text(),
                t.counts.false_positives,
                tuple(PromptView(r.prompt, r.expect, r.got, r.outcome) for r in runs),
            )
        )
    return tuple(tools)


def _l3_tools(a: AgentResult, stored: Sequence[StoredTasks]) -> tuple[L3Tool, ...]:
    if a.l3 is None:
        return ()
    by_tool = {r.tool: r for r in latest_tasks_per_tool(stored)}
    tools = []
    for t in a.l3.tools:
        result = by_tool.get(t.tool)
        tasks = result.tasks if result else ()
        tools.append(
            L3Tool(
                shown(t.tool),
                shown(t.version),
                shown(t.model),
                shown(t.date),
                t.state,
                t.scored,
                t.trials,
                _mean(t),
                tuple(
                    TaskView(
                        s.id,
                        s.scored,
                        s.passed,
                        s.trials,
                        f"{s.passed / s.trials:.2f}",
                        s.passed >= 1,
                        s.passed == s.trials,
                        s.excerpt,
                    )
                    for s in tasks
                ),
            )
        )
    return tuple(tools)


def _dates(a: AgentResult) -> list[str]:
    return [t.date for t in (a.l2.tools if a.l2 else ())] + [
        t.date for t in (a.l3.tools if a.l3 else ())
    ]


def last_date(a: AgentResult) -> str:
    """The date of the latest stored measurement of `a`, or `never`."""
    dates = _dates(a)
    return max(dates) if dates else NEVER


def _is_stale(a: AgentResult) -> bool:
    return any(t.state == STALE for t in (a.l2.tools if a.l2 else ())) or any(
        t.state == STALE for t in (a.l3.tools if a.l3 else ())
    )


def agent_quality(
    report: Report,
    agent: AgentResult,
    problems: Sequence[str] = (),
    results: Sequence[StoredResult] = (),
    task_results: Sequence[StoredTasks] = (),
) -> AgentQuality:
    """The quality of one agent of `report`. `results` and `task_results` are the stored files of
    this agent, already read; the per-prompt and per-task tables come from them."""
    return AgentQuality(
        agent.platform,
        agent.name,
        agent.path,
        agent.level,
        ladder_of(agent),
        tuple(_finding_view(f) for f in agent.findings),
        _l2_tools(agent, results),
        _l3_tools(agent, task_results),
        _is_stale(agent),
        last_date(agent),
        tuple(problems),
    )


# -- all agents -------------------------------------------------------------------------------


def _row(a: AgentResult, scope: str, copies: int = 1) -> Row:
    return Row(
        a.platform,
        a.name,
        a.path,
        scope,
        a.level,
        len(_warnings(a)),
        last_date(a),
        _is_stale(a),
        tuple(sorted({f.rule.id for f in a.findings})),
        copies,
    )


def _ranking(agents: Sequence[AgentResult], report: Report) -> tuple[RuleCount, ...]:
    findings = [f for a in agents for f in a.findings] + [
        n.finding for n in report.not_loaded if n.finding
    ]
    counts = Counter(f.rule.id for f in findings)
    rules = {f.rule.id: f.rule for f in findings}
    ordered = sorted(counts, key=lambda rule: (-counts[rule], rule))
    return tuple(
        RuleCount(r, rules[r].title, rules[r].severity, status_text(rules[r]), counts[r])
        for r in ordered
    )


def _divergent(found: AgentMap) -> tuple[Divergent, ...]:
    groups: dict[tuple[str, str], set[str]] = {}
    for o in found.occurrences:
        if o.relation == "divergent":
            groups.setdefault((o.platform, o.name), set()).add(o.path)
    return tuple(
        Divergent(platform, shown(name), tuple(shown(p) for p in sorted(paths)))
        for (platform, name), paths in sorted(groups.items())
    )


def distinct_agents(report: Report, found: AgentMap) -> tuple[list[AgentResult], Counter[str]]:
    """The agents of `report` without their identical worktree copies, and the files per path."""
    folds = worktree_folds(found)
    files: Counter[str] = Counter(folds.get(a.path, a.path) for a in report.agents)
    return [a for a in report.agents if a.path not in folds], files


def overview(report: Report, found: AgentMap) -> Overview:
    scopes = {o.path: o.scope for o in found.occurrences}
    agents, files = distinct_agents(report, found)
    rows = sorted(
        (_row(a, scopes.get(a.path, "not on the map"), files[a.path]) for a in agents),
        key=lambda r: (RANK[r.level], -r.warnings, r.platform, r.name, r.path),
    )
    by_level = Counter(a.level for a in agents)
    stale = [
        StaleResult(a.platform, a.name, kind, t.tool, t.date)
        for a in agents
        for kind, tools in (("L2", a.l2.tools if a.l2 else ()), ("L3", a.l3.tools if a.l3 else ()))
        for t in tools
        if t.state == STALE
    ]
    return Overview(
        len(agents),
        len(report.agents),
        tuple((level, by_level[level]) for level in LEVELS),
        tuple(rows),
        _ranking(agents, report),
        report.pairs,
        _divergent(found),
        tuple(stale),
    )


def testing_of(report: Report, found: AgentMap) -> Testing:
    """Whether any L2 or L3 result is stored for the distinct agents of `report`."""
    agents, _ = distinct_agents(report, found)
    with_l2 = sum(1 for a in agents if a.l2 is not None and a.l2.tools)
    with_l3 = sum(1 for a in agents if a.l3 is not None and a.l3.tools)
    stale = sum(1 for a in agents if _is_stale(a))
    dates = [d for d in (last_date(a) for a in agents) if d != NEVER]
    state = TESTING_STALE if stale else TESTING_SOME if with_l2 or with_l3 else TESTING_NONE
    return Testing(state, len(agents), with_l2, with_l3, stale, max(dates) if dates else NEVER)


def matches(row: Row, platform: str = "", level: str = "", rule: str = "", stale: str = "") -> bool:
    """The filters of `/quality`, which change the table only."""
    wanted = NOT_REACHED if level == NONE else level
    return (
        (not platform or row.platform == platform)
        and (not wanted or row.level == wanted)
        and (not rule or rule in row.rules)
        and (stale != "only" or row.stale)
    )
