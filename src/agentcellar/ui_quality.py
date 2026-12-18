"""The Quality pages and the Quality panel of an agent (ADR 0023). Read only.

The L0 and L1 findings are computed in memory, once per request. The L2 and L3 results are read
from the files that `eval` wrote; the page never starts a check or an evaluation and only prints
the command to copy.
"""

import re
import shlex
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from agentcellar.agent_map import AgentMap
from agentcellar.eval_files import read_results, read_task_results, result_folder
from agentcellar.mapping import CLAUDE_PAGE
from agentcellar.quality import Report, build_report
from agentcellar.quality_rules import RULES
from agentcellar.quality_view import (
    LEVEL_FILTERS,
    LIMITS,
    NEVER,
    NONE,
    REACHED,
    TESTING_NONE,
    TESTING_SOME,
    TESTING_STALE,
    AgentQuality,
    L2Tool,
    L3Tool,
    Ladder,
    Overview,
    Row,
    Testing,
    agent_quality,
    distinct_agents,
    last_date,
    matches,
    overview,
    testing_of,
)
from agentcellar.routing import MAX_PROMPTS, RUN_LIVE_VARIABLE, StoredResult
from agentcellar.tasks import MAX_RUNS, StoredTasks
from agentcellar.ui_html import (
    Html,
    Page,
    agent_link,
    badge,
    code,
    element,
    join,
    level_mark,
    link,
    mark,
    page,
    table,
    void,
)
from agentcellar.ui_map import map_of
from agentcellar.ui_pages import (
    HOWTO_TITLE,
    HOWTO_URL,
    Levels,
    Query,
    View,
    copies_marks,
    empty_state,
    select,
)

NEVER_CHECKED = (
    "This agent is not among the registered sources, so it was never checked. Register its "
    "folder with `agentcellar sources add PATH` and reload this page."
)
ONLY_STATIC = (
    "Only levels L0 and L1 are known: they come from structure rules computed just now. No "
    "routing result and no task result is stored for this agent."
)
STALE_NOTE = (
    "A stored result is stale: the agent file changed after it was measured, so the level it "
    "supported is not claimed."
)
NOTHING_FOUND = "Nothing found: no L1 rule fired for this agent."
NO_ROUTING_BOX = "No routing result is stored for this agent, so level L2 is not measured."
NO_TASKS_BOX = "No task result is stored for this agent, so level L3 is not measured."
BANNER = {
    TESTING_NONE: "No quality test has ever been run here",
    TESTING_SOME: "Some agents were tested",
    TESTING_STALE: "Results are stale",
}
SET_EXAMPLE = (
    '- {prompt: "Review the diff of my last commit", expect: code-reviewer}\n'
    '- {prompt: "Summarise this meeting", expect: note-taker}\n'
    '- {prompt: "What is the capital of France?", expect: none}'
)
UNREADABLE = "Unreadable result"
QUOTA = "uses plan quota"
SET_HINT = "; SET is your routing set file"
LIVE = f"{RUN_LIVE_VARIABLE}=1"

MAX_PAIRS = 100  # a page of every pair of a large cellar would be megabytes
PROBLEM = re.compile(r"result (.*) left out: (.*)\Z", re.DOTALL)
STALE_CLAIM = "stale: the agent file changed since this run; no level is claimed from it"
SOURCES = (
    ("Demystifying evals for AI agents", "Anthropic engineering blog", ""),
    ("Agent Skills best practices", "Anthropic documentation", ""),
    ("Writing effective tools for agents", "Anthropic engineering blog", ""),
    ("Create custom subagents (Claude Code)", "Anthropic documentation", CLAUDE_PAGE),
    ("Agent evals guide", "OpenAI documentation", ""),
    ("AI Risk Management Framework, function Measure", "NIST", ""),
    ("ISO/IEC 25010, product quality model", "ISO and IEC", ""),
    ("Levels of Autonomy for AI Agents", "research paper", ""),
)
LEVEL_ROWS = (
    (
        "L0",
        "Is the agent loaded by its tool, with a unique name in its folder?",
        "the agent file and its source folder",
        "`check`, reading the files",
        "free, no model",
        "inferred",
    ),
    (
        "L1",
        "Does it also have no warn finding?",
        "findings of rules Q01 to Q11, each with its source and date",
        "`check`, reading the files",
        "free, no model",
        "heuristic (some rules verified)",
    ),
    (
        "L2",
        "Is the right agent chosen from its description?",
        "a stored routing result: tool, model, date, positive and negative prompts",
        "`eval routing --live`, on your routing set",
        f"{QUOTA}, one run per prompt (at most {MAX_PROMPTS['claude']} for Claude Code, "
        f"{MAX_PROMPTS['codex']} for Codex)",
        "heuristic (recall at least 0.8, no false positive, 5 prompts of each kind)",
    ),
    (
        "L3",
        "Does the agent do its task well?",
        "a stored task result: tool, model, date, trials per task",
        "`eval run`, on your tasks and deterministic graders",
        f"{QUOTA}, tasks times trials (at most {MAX_RUNS} runs)",
        "heuristic (5 scored tasks, K of at least 3, mean pass rate 0.8)",
    ),
    (
        "L4",
        "Is it reliable and safe?",
        "nothing yet",
        "nothing yet",
        "not available",
        "not measured",
    ),
    (
        "L5",
        "Is it maintained over versions?",
        "nothing yet",
        "nothing yet",
        "not available",
        "not measured",
    ),
)
STATUSES = (
    (
        "verified (source, date)",
        "a public source says so, and we name the page and the date we read it.",
    ),
    ("inferred", "a draft of ours, not checked against a source."),
    ("heuristic", "a threshold chosen by us; the number is a signal, not a proof."),
)


@dataclass(frozen=True)
class Data:
    report: Report
    found: AgentMap
    results: Mapping[tuple[str, str], Sequence[StoredResult]]
    task_results: Mapping[tuple[str, str], Sequence[StoredTasks]]
    problems: Sequence[str]


def load(view: View, home: Path) -> Data:
    """The one read of a request: the map, the stored results, and the report over all agents."""
    found, _ = map_of(view)
    pairs = [(a.platform, a.name) for a in view.loaded]
    results, problems = read_results(home, pairs)
    task_results, task_problems = read_task_results(home, pairs)
    report = build_report(
        view.loaded,
        [],
        found,
        [s.path for s, _ in view.registered],
        view.nothing_registered,
        None,
        (),
        results,
        task_results,
    )
    return Data(report, found, results, task_results, [*problems, *task_problems])


def levels_of(data: Data) -> Levels:
    by_name: dict[tuple[str, str], str] = {}
    by_path: dict[tuple[str, str], str] = {}
    last_by_name: dict[tuple[str, str], str] = {}
    last_by_path: dict[tuple[str, str], str] = {}
    distinct, _ = distinct_agents(data.report, data.found)
    for a in data.report.agents:
        by_path[a.platform, a.path] = a.level
        last_by_path[a.platform, a.path] = last_date(a)
    for a in distinct:  # a worktree copy never sets the level of a name
        key = (a.platform, a.name)
        if key not in by_name:
            by_name[key] = a.level
            last_by_name[key] = last_date(a)
    return Levels(by_name, by_path, last_by_name, last_by_path)


def level_map(view: View, home: Path) -> Levels:
    return levels_of(load(view, home))


# -- pieces -----------------------------------------------------------------------------------


def _check_command(name: str = "") -> str:
    return f"agentcellar check {shlex.quote(name)}" if name else "agentcellar check"


def _l2_command(platform: str) -> str:
    return f"{LIVE} agentcellar eval routing SET --live {platform}"


def _l3_command(name: str, platform: str) -> str:
    return f"{LIVE} agentcellar eval run {shlex.quote(name)} --tool {platform}"


def commands(name: str, platform: str, l2: bool = True, l3: bool = True) -> Html:
    """Copyable commands for one agent; `l2`, `l3` are False when the panel shows them already."""
    items = [element("li", code(_check_command(name)), " (free, no model)")]
    if l2:
        items.append(
            element("li", code(_l2_command(platform)), f" ({QUOTA}{SET_HINT})")
        )
    if l3:
        items.append(element("li", code(_l3_command(name, platform)), f" ({QUOTA})"))
    return join(
        [
            element("h3", "Commands to copy"),
            element("p", "The page runs nothing. Copy a command into a terminal.", cls="muted"),
            element("ul", *items),
        ]
    )


def severity_mark(severity: str) -> Html:
    return element("span", severity, cls=f"mark sev sev-{severity} {severity}")


def _state_text(state: str, reason: str, detail: str) -> str:
    if state == REACHED:
        return f"reached ({detail})" if detail else "reached"
    return f"{state} ({reason})" if reason else state


def ladder_list(ladder: Ladder) -> Html:
    items = []
    for r in ladder.rungs:
        marks = [mark("current level", "ok")] if r.level == ladder.current else []
        marks += [mark("next level", "info")] if r.level == ladder.next else []
        css = "-".join(r.state.split())
        items.append(
            element(
                "li",
                element("strong", r.level),
                ": ",
                _state_text(r.state, r.reason, r.detail),
                " ",
                *marks,
                element("span", r.label, cls="muted"),
                cls=f"rung {css}",
            )
        )
    return element("ol", *items, cls="ladder")


def findings_table(q: AgentQuality) -> Html:
    if not q.findings:
        return element("p", NOTHING_FOUND)
    rows: list[list[object]] = [
        [
            f"{f.rule} {f.title}",
            severity_mark(f.severity),
            join([element("div", e) for e in f.evidence]),
            f.suggestion,
            f.status,
        ]
        for f in q.findings
    ]
    return table(("Rule", "Severity", "Evidence", "Suggestion", "Status"), rows)


def _facts(*pairs: tuple[str, object]) -> Html:
    return element("dl", *[part for k, v in pairs for part in (element("dt", k), element("dd", v))])


def _stale_line(stale: bool) -> Html:
    return element("p", mark(STALE_CLAIM, "warn")) if stale else Html("")


def l2_box(t: L2Tool) -> Html:
    rows: list[list[object]] = [[p.prompt, p.expect, p.chosen, p.outcome] for p in t.prompts]
    errors = f", {t.errors} error(s) left out" if t.errors else ""
    return element(
        "section",
        _stale_line(t.stale),
        _facts(
            ("Tool and version", f"{t.tool} {t.version}"),
            ("Model", t.model),
            ("Date", t.date),
            ("Prompts", f"{t.positives} positive, {t.negatives} negative{errors}"),
            ("Recall", t.recall),
            ("False positives", t.false_positives),
            ("State", f"{t.state} (heuristic)"),
        ),
        element(
            "details",
            element("summary", f"Prompts ({len(t.prompts)})"),
            table(("Prompt", "Expected", "Chosen", "Outcome"), rows)
            if rows
            else element("p", "The result file lists no prompt."),
        ),
        cls="box",
    )


def l3_box(t: L3Tool) -> Html:
    rows: list[list[object]] = [
        [
            s.id,
            "yes" if s.scored else "no (rubric only)",
            f"{s.rate} ({s.passed} of {s.trials} trials)",
            "yes" if s.at_k else "no",
            "yes" if s.hat_k else "no",
        ]
        for s in t.tasks
    ]
    excerpts = [
        element(
            "details",
            element("summary", f"Transcript excerpt: {s.id}"),
            element("pre", s.excerpt),
        )
        for s in t.tasks
        if s.excerpt
    ]
    return element(
        "section",
        _stale_line(t.stale),
        _facts(
            ("Tool and version", f"{t.tool} {t.version}"),
            ("Model", t.model),
            ("Date", t.date),
            ("Scored tasks", t.scored),
            ("Trials per task (K)", t.trials),
            ("Mean pass rate", t.mean),
            ("State", f"{t.state} (heuristic)"),
        ),
        table(
            (
                "Task",
                "Scored",
                "Pass rate",
                "pass@k (at least one trial passed)",
                "pass^k (reliability, level L4, information only)",
            ),
            rows,
        )
        if rows
        else element("p", "The result file lists no task."),
        *excerpts,
        cls="box",
    )


def limits_list() -> Html:
    return element(
        "ul",
        *[
            element("li", f"{level}: this checks {does}; it does not check {not_does}.")
            for level, does, not_does in LIMITS
        ],
    )


def problem_lines(problems: Sequence[str]) -> Html:
    if not problems:
        return Html("")
    rows: list[list[object]] = []
    for line in problems:
        found = PROBLEM.match(line)
        rows.append(list(found.groups()) if found else [line, ""])
    return join(
        [
            element(
                "p", f"{UNREADABLE}: these files were left out and no level uses them.", cls="error"
            ),
            table(("Path", "Reason"), rows),
        ]
    )


# -- the panel on the agent page --------------------------------------------------------------


def _untested(reason: str, command: str, hint: str = "") -> Html:
    return element(
        "p",
        reason,
        " To measure it, copy this command: ",
        code(command),
        f" ({QUOTA}{hint}). ",
        link(HOWTO_URL, HOWTO_TITLE),
        ".",
    )


def panel(q: AgentQuality, copies: int) -> Html:
    parts = [
        element("h2", "Quality"),
        element(
            "p",
            "Level ",
            level_mark(q.level),
            f". Last measurement: {q.last}.",
            cls="counts",
        ),
        element("p", STALE_NOTE, cls="warning") if q.stale else Html(""),
        element("p", ONLY_STATIC, cls="muted") if q.last == NEVER else Html(""),
        element(
            "p", f"{copies - 1} other copy or copies of this agent exist; see Scope.", cls="muted"
        )
        if copies > 1
        else Html(""),
        ladder_list(q.ladder),
        problem_lines(q.problems),
        element("h3", "Findings"),
        findings_table(q),
        element("h3", "Routing (level L2)"),
        *(
            [l2_box(t) for t in q.l2]
            or [_untested(NO_ROUTING_BOX, _l2_command(q.platform), SET_HINT)]
        ),
        element("h3", "Tasks (level L3)"),
        *([l3_box(t) for t in q.l3] or [_untested(NO_TASKS_BOX, _l3_command(q.name, q.platform))]),
        element("h3", "What this checks"),
        limits_list(),
        element("p", link("/quality/about", "About the levels, the claims and the sources")),
        commands(q.name, q.platform, l2=bool(q.l2), l3=bool(q.l3)),
    ]
    return element("section", *parts, cls="quality")


def quality_section(view: View, home: Path, platform: str, name: str) -> Html:
    data = load(view, home)
    mine = [a for a in data.report.agents if (a.platform, a.name) == (platform, name)]
    if not mine:
        return join(
            [element("h2", "Quality"), element("p", NEVER_CHECKED), commands(name, platform)]
        )
    folder = str(result_folder(home, platform, name))
    own = [
        line
        for line in data.problems
        if (found := PROBLEM.match(line)) and Path(found.group(1)).is_relative_to(folder)
    ]
    key = (platform, name)
    q = agent_quality(
        data.report,
        mine[0],
        own,
        data.results.get(key, ()),
        data.task_results.get(key, ()),
    )
    return panel(q, len(mine))


# -- /quality ---------------------------------------------------------------------------------


def _bars(counts: Sequence[tuple[str, int]], total: int) -> Html:
    items = [
        element(
            "li",
            level_mark(level),
            " ",
            element("meter", n, value=n, max=max(total, 1), min=0, title=f"{level}: {n}"),
            " ",
            element("strong", n),
        )
        for level, n in counts
    ]
    return element("ul", *items, cls="bars")


def _filter_form(query: Query) -> Html:
    levels = tuple((v, v if v != NONE else "L0 not reached (none)") for v in LEVEL_FILTERS)
    rules = tuple((r.id, f"{r.id} {r.title}") for r in RULES)
    return element(
        "form",
        select(
            "platform",
            "Platform",
            (("", "any"), ("claude", "Claude"), ("codex", "Codex")),
            query.platform,
        ),
        select("level", "Level", (("", "any"), *levels), query.level),
        select("rule", "Rule", (("", "any"), *rules), query.rule),
        select("stale", "Results", (("", "any"), ("only", "only stale")), query.stale),
        void("input", type="submit", value="Show"),
        link("/quality", "Clear"),
        method="get",
        action="/quality",
        cls="search",
    )


def files_text(o: Overview) -> str:
    return f", {o.files} files" if o.files != o.total else ""


def _agents_table(rows: Sequence[Row]) -> Html:
    cells: list[list[object]] = [
        [
            join([agent_link(r.platform, r.name)] + copies_marks(r.copies)),
            badge(r.platform),
            r.scope,
            level_mark(r.level, r.last),
            r.warnings,
            join([element("span", r.last)] + ([mark("stale", "warn")] if r.stale else [])),
        ]
        for r in rows
    ]
    return table(("Name", "Platform", "Scope", "Level", "Warnings", "Last measurement"), cells)


def _ranking(o: Overview) -> Html:
    if not o.ranking:
        return element("p", "No rule fired.")
    rows: list[list[object]] = [
        [f"{r.rule} {r.title}", severity_mark(r.severity), r.status, r.count] for r in o.ranking
    ]
    return table(("Rule", "Severity", "Status", "Agents"), rows)


def _pairs(o: Overview) -> Html:
    if not o.pairs:
        return element("p", "No agents compete (rule Q06).")
    rows: list[list[object]] = [
        [
            join([agent_link(p.platform, p.first_name), Html(" "), code(p.first_path)]),
            join([agent_link(p.platform, p.second_name), Html(" "), code(p.second_path)]),
            badge(p.platform),
            f"{p.score:.2f}",
        ]
        for p in o.pairs[:MAX_PAIRS]
    ]
    more = len(o.pairs) - MAX_PAIRS
    note = (
        element("p", f"{more} more pairs are not shown; run `agentcellar check` to list them all.")
        if more > 0
        else Html("")
    )
    return join([table(("First", "Second", "Platform", "Description word overlap"), rows), note])


def _divergent(o: Overview) -> Html:
    if not o.divergent:
        return element("p", "No agent has divergent copies (rule Q07).")
    items = [
        element(
            "li",
            agent_link(d.platform, d.name),
            " ",
            badge(d.platform),
            element("ul", *[element("li", code(p)) for p in d.paths]),
        )
        for d in o.divergent
    ]
    return element("ul", *items)


def _stale(o: Overview) -> Html:
    if not o.stale:
        return element("p", "No stored result is stale.")
    rows: list[list[object]] = [
        [agent_link(s.platform, s.name), badge(s.platform), s.kind, s.tool, s.date] for s in o.stale
    ]
    return join(
        [
            element("p", STALE_NOTE, cls="muted"),
            table(("Agent", "Platform", "Level", "Tool", "Measured on"), rows),
        ]
    )


def testing_banner(t: Testing) -> Html:
    counts = (
        f"{t.with_l2} of {t.total} agents have a routing result (L2) and {t.with_l3} have a task "
        f"result (L3). The latest run was on {t.last}."
    )
    details = {
        "none": (
            "No agent has a stored routing result (L2) or task result (L3), so every level you "
            "see here is only about the structure of the agent files. "
            "Steps to run a test are below."
        ),
        "some": counts,
        "stale": (
            f"{t.stale} of {t.total} agents have a stored result that no longer matches the agent "
            f"file, because the file changed after the run. Run the test again. {counts}"
        ),
    }[t.state]
    return element(
        "section",
        element("p", element("strong", BANNER[t.state]), ". ", details),
        cls=f"testing testing-{t.state}",
    )


def _step(title: str, commands_: Sequence[str], facts: Sequence[str], *extra: Html) -> Html:
    return element(
        "li",
        element("strong", title),
        *[element("p", code(c)) for c in commands_],
        element("ul", *[element("li", f) for f in facts]),
        *extra,
    )


def howto_section(t: Testing) -> Html:
    claude, codex = MAX_PROMPTS["claude"], MAX_PROMPTS["codex"]
    steps = element(
        "ol",
        _step(
            "Check the structure of your agents",
            [_check_command()],
            [
                "Level: L0 and L1.",
                "Measures: whether each agent file loads and follows the structure rules.",
                "Cost: free, no model.",
                "On this page: these levels are computed again each time you load the page, so "
                "reload it after you edit an agent file.",
            ],
        ),
        _step(
            "Try your routing set without a model (baseline)",
            ["agentcellar eval routing SET --offline"],
            [
                "Level: L2, baseline only.",
                "Measures: which agent AgentCellar's own search would pick for each prompt.",
                "Cost: free, no model.",
                "SET is a YAML file with a list of items, each with a prompt and the agent "
                "expected for it. Use none when no agent should be chosen.",
                "On this page: nothing. The answer is printed in the terminal and is not stored.",
            ],
            element("pre", SET_EXAMPLE),
        ),
        _step(
            "Run the routing test with the real tool",
            [_l2_command("claude")],
            [
                "Level: L2. Use codex instead of claude to test Codex.",
                "Measures: whether the tool picks the right agent from its description.",
                f"Cost: {QUOTA}, one run per prompt, at most {claude} prompts for Claude Code "
                f"and {codex} for Codex.",
                f"The variable {RUN_LIVE_VARIABLE}=1 is required, and the command asks you to "
                "type y before it runs anything.",
                "On this page: the result is stored; reload this page to see it.",
            ],
        ),
        _step(
            "Run tasks on one agent",
            ["agentcellar eval init NAME", _l3_command("NAME", "claude")],
            [
                "Level: L3. First edit the tasks.yml file that eval init creates.",
                "Measures: whether the agent does your tasks well, judged by deterministic "
                "graders (fixed checks on the output, no model judge).",
                f"Cost: {QUOTA}, tasks times trials, at most {MAX_RUNS} runs; the command asks "
                "you to type y before it runs anything.",
                f"The variable {RUN_LIVE_VARIABLE}=1 is required.",
                "On this page: the result is stored; reload this page and open the agent.",
            ],
        ),
    )
    gloss = element(
        "p",
        "Words used here: a level (L0 to L5) says what was checked, not how good an agent is. "
        "L2 asks whether the right agent is chosen. Routing is that choice of an agent for a "
        "prompt. L3 asks whether the agent does its task. A grader is a fixed rule that marks "
        "the output as pass or fail. This page never runs anything; copy a command into a "
        "terminal.",
    )
    return element(
        "details",
        element("summary", HOWTO_TITLE),
        gloss,
        steps,
        **{"id": "how-to", **({"open": "open"} if t.state == TESTING_NONE else {})},
    )


def quality_page(view: View, home: Path, query: Query) -> Page:
    data = load(view, home)
    testing = testing_of(data.report, data.found)
    if not data.report.agents:
        return page(
            "Quality",
            "/quality",
            element("h1", "Quality"),
            testing_banner(testing),
            howto_section(testing),
            empty_state(view),
        )
    o = overview(data.report, data.found)
    rows = [r for r in o.rows if matches(r, query.platform, query.level, query.rule, query.stale)]
    table_part = (
        _agents_table(rows)
        if rows
        else element("p", "No agent matches these filters. ", link("/quality", "Clear the filters"))
    )
    return page(
        "Quality",
        "/quality",
        element("h1", "Quality"),
        testing_banner(testing),
        howto_section(testing),
        element(
            "p",
            f"{o.total} {'agent' if o.total == 1 else 'agents'}{files_text(o)}. ",
            "A level is a statement about evidence, not a score. ",
            link("/quality/about", "About the levels, the claims and the sources"),
            cls="counts",
        ),
        element("p", "To refresh the structure findings, run ", code("agentcellar check"), "."),
        element("h2", "Agents by level"),
        _bars(o.counts, o.total),
        element("h2", "Agents"),
        _filter_form(query),
        table_part,
        element("h2", "Most frequent rules"),
        _ranking(o),
        element("h2", "Competing agents"),
        _pairs(o),
        element("h2", "Divergent copies"),
        _divergent(o),
        element("h2", "Results that are stale"),
        _stale(o),
        problem_lines(data.problems),
        element("h2", "What this checks"),
        limits_list(),
    )


# -- /quality/about ---------------------------------------------------------------------------


def about_page() -> Page:
    levels: list[list[object]] = [
        [lvl, ask, evidence, how, cost, status]
        for lvl, ask, evidence, how, cost, status in LEVEL_ROWS
    ]
    sources = [
        element(
            "li",
            f"{title}, {publisher}. ",
            mark("read from search excerpts; check the original", "none"),
            " ",
            code(address) if address else "address not recorded here; search for the title",
        )
        for title, publisher, address in SOURCES
    ]
    return page(
        "About quality",
        "/quality",
        element("h1", "About quality"),
        element(
            "p",
            "Six levels, L0 to L5. A level is reached only on evidence, and the page says which "
            "evidence, when it was taken and with which tool and model. There is no numeric score.",
        ),
        element("h2", "The levels"),
        table(("Level", "It asks", "Evidence", "Measured by", "Cost", "Status"), levels),
        element("h2", "Claim statuses"),
        element(
            "dl",
            *[part for k, v in STATUSES for part in (element("dt", k), element("dd", v))],
        ),
        element("h2", "Limits"),
        limits_list(),
        element(
            "p",
            "A result belongs to one version of the agent file: after an edit it is stale and the "
            "level falls back. Every number is a heuristic and is shown even when it is low. "
            "This version does not measure L4 and L5.",
        ),
        element("h2", "Why most agents show no L2 or L3"),
        element(
            "p",
            "L2 and L3 come from tests that you run yourself, with your own prompts and tasks, "
            "and they spend your plan. Nothing runs by itself, so until you run one an agent "
            "shows only L0 or L1, which are about its file. ",
            link(HOWTO_URL, HOWTO_TITLE),
            ".",
        ),
        element("h2", "Sources"),
        element("ul", *sources),
        element("p", link("/quality", "Back to Quality")),
    )
