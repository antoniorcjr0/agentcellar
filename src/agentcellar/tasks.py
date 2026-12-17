"""Level L3 (ADR 0022): task sets, deterministic graders, statistics and the L3 rule.

Pure: it starts no program and opens no file. The caller gives it the final message, a `Files`
view of the workspace and a function that runs a grader command and returns its exit code, and
gets data and text back. Rates are exact fractions, so no float decides a level.
"""

import hashlib
import re
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from fractions import Fraction
from pathlib import PurePosixPath
from typing import Any, Protocol

import yaml

from agentcellar.agent_map import shown
from agentcellar.quality_rules import L3_MIN_TASKS, L3_MIN_TRIALS, L3_RATE_DEN, L3_RATE_NUM
from agentcellar.routing import L2, NOT_MEASURED, TOO_SMALL, ResultError

MAX_BYTES = 256 * 1024
MAX_TASKS = 100
MAX_PROMPT = 4000
MAX_RUBRIC = 2000
MAX_GRADERS = 20
MAX_ARGS = 50
MAX_ARG = 1000
MAX_PATTERN = 500
MAX_TEXT = 20 * 1024  # what a grader looks at, and what a stored transcript keeps (ADR 0022 D2)
MAX_DEPTH = 6  # mapping, tasks, task, graders, grader, and the list or mapping inside it
MAX_RUNS = 60
EXCERPT = 500  # characters of a transcript kept for the web page
SCHEMA = 1
KIND = "tasks"
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
TASK_KEYS = frozenset({"id", "prompt", "workspace", "graders", "rubric"})
FILE_KEYS = {"file_contains": ("path", "text"), "file_matches": ("path", "pattern")}
GRADERS = (
    "output_contains",
    "output_matches",
    "file_exists",
    "file_contains",
    "file_matches",
    "command_exits_zero",
)
HEURISTIC_NOTE = (
    f"heuristic: at least {L3_MIN_TASKS} scored tasks, K of at least {L3_MIN_TRIALS}, "
    f"mean pass rate of at least {L3_RATE_NUM / L3_RATE_DEN:.1f}"
)

SKELETON = """\
# Tasks for one agent (ADR 0022). Run them with `agentcellar eval run <agent> --tool <tool>`.
# Every task: id, prompt, workspace, graders, and optionally a rubric.
#   workspace: a folder next to this file. Its files are copied to a fresh temporary folder for
#              each trial, and the agent works there. It must stay inside this folder.
#   graders:   deterministic checks; the trial passes only when all of them pass.
#     - output_contains: "text"                  the final message contains the text
#     - output_matches: "regex"                  the final message matches the regex (search)
#     - file_exists: "relative/path"             the file exists in the workspace afterwards
#     - file_contains: {path: "a.txt", text: "x"}
#     - file_matches: {path: "a.txt", pattern: "regex"}
#     - command_exits_zero: ["program", "arg"]   a list, never a string; needs --allow-commands
#   rubric:    text for a human to judge. It is stored and shown, never scored, and a task that
#              has only a rubric does not count toward level L3.
# Level L3 needs at least 5 scored tasks, 3 trials each and a mean pass rate of 0.8.
tasks:
  - id: report-the-colour
    prompt: "Read notes.txt and report the colour it mentions."
    workspace: workspace/example
    graders:
      - output_contains: "blue"
"""


class TaskSetError(ValueError):
    """The task set cannot be used; the message names the task."""


class Files(Protocol):
    def read(self, relative: str, limit: int) -> bytes | None:
        """The first `limit` bytes of a regular file inside the workspace; None when it is
        absent, not a regular file, or reached through a link that leaves the workspace."""


CommandRunner = Callable[[tuple[str, ...]], int | None]


@dataclass(frozen=True)
class Grader:
    kind: str
    value: str = ""  # the text, regex, or relative path of `file_exists`
    path: str = ""  # the file of `file_contains` and `file_matches`
    command: tuple[str, ...] = ()


@dataclass(frozen=True)
class Task:
    id: str
    prompt: str
    workspace: str
    graders: tuple[Grader, ...]
    rubric: str = ""

    @property
    def scored(self) -> bool:
        return bool(self.graders)

    @property
    def commands(self) -> list[tuple[str, ...]]:
        return [g.command for g in self.graders if g.kind == "command_exits_zero"]


@dataclass(frozen=True)
class TaskSet:
    tasks: tuple[Task, ...]
    sha256: str


# -- loading ----------------------------------------------------------------------------------


def _control(text: str) -> bool:
    return any(unicodedata.category(c) == "Cc" and c not in "\n\t" for c in text)


_OPENING = (
    yaml.BlockSequenceStartToken,
    yaml.BlockMappingStartToken,
    yaml.FlowSequenceStartToken,
    yaml.FlowMappingStartToken,
)
_CLOSING = (yaml.BlockEndToken, yaml.FlowSequenceEndToken, yaml.FlowMappingEndToken)


def _scan(text: str) -> None:
    """Stop what only a hostile file does, before it is loaded (ADR 0021 D2)."""
    depth = 0
    for token in yaml.scan(text, Loader=yaml.SafeLoader):
        if isinstance(token, yaml.AliasToken | yaml.AnchorToken):
            raise TaskSetError("the set uses a YAML anchor or alias, which is not allowed")
        depth += isinstance(token, _OPENING) - isinstance(token, _CLOSING)
        if depth > MAX_DEPTH:
            raise TaskSetError("the set is nested too deeply")


def _text(value: Any, where: str, key: str, limit: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise TaskSetError(f"{where}: `{key}` must be a non-empty string")
    if _control(value):
        raise TaskSetError(f"{where}: `{key}` has a control character")
    if len(value) > limit:
        raise TaskSetError(f"{where}: `{key}` is longer than {limit}")
    return value


def _regex(value: Any, where: str, key: str) -> str:
    pattern = _text(value, where, key, MAX_PATTERN)
    try:
        re.compile(pattern)
    except re.error as exc:
        raise TaskSetError(f"{where}: `{key}` is not a valid regular expression ({exc})") from exc
    return pattern


def _mapping(value: Any, where: str, keys: tuple[str, ...]) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != set(keys):
        raise TaskSetError(f"{where}: must be a mapping with exactly {', '.join(keys)}")
    return value


def _command(value: Any, where: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise TaskSetError(f"{where}: `command_exits_zero` must be a list of strings, not text")
    if not value or len(value) > MAX_ARGS:
        raise TaskSetError(f"{where}: `command_exits_zero` needs 1 to {MAX_ARGS} items")
    return tuple(_text(arg, where, "command_exits_zero", MAX_ARG) for arg in value)


def _grader(raw: Any, where: str) -> Grader:
    if not isinstance(raw, dict) or len(raw) != 1:
        raise TaskSetError(f"{where}: a grader is a mapping with one key")
    kind, value = next(iter(raw.items()))
    if kind not in GRADERS:
        raise TaskSetError(f"{where}: unknown grader {shown(str(kind))}")
    if kind == "command_exits_zero":
        return Grader(kind, command=_command(value, where))
    if kind in FILE_KEYS:
        first, second = FILE_KEYS[kind]
        data = _mapping(value, where, FILE_KEYS[kind])
        path = _text(data[first], where, first, MAX_ARG)
        if kind == "file_matches":
            return Grader(kind, _regex(data[second], where, second), path)
        return Grader(kind, _text(data[second], where, second, MAX_PATTERN), path)
    if kind == "output_matches":
        return Grader(kind, _regex(value, where, kind))
    limit = MAX_ARG if kind == "file_exists" else MAX_PATTERN
    return Grader(kind, _text(value, where, kind, limit))


def _inside(path: str) -> bool:
    """A relative path with no `..`, no backslash and no drive letter (a syntax check only)."""
    parsed = PurePosixPath(path)
    return not (
        parsed.is_absolute() or "\\" in path or ".." in parsed.parts or re.match(r"[A-Za-z]:", path)
    )


def _workspace(value: Any, where: str) -> str:
    text = _text(value, where, "workspace", MAX_ARG)
    if not _inside(text) or not [p for p in PurePosixPath(text).parts if p != "."]:
        raise TaskSetError(f"{where}: `workspace` must be a folder inside the folder of the set")
    return text


def _task(raw: Any, number: int) -> Task:
    where = f"task {number}"
    if not isinstance(raw, dict):
        raise TaskSetError(f"{where}: must be a mapping")
    identity = raw.get("id")
    if not isinstance(identity, str) or not ID.match(identity):
        raise TaskSetError(f"{where}: `id` must be letters, digits, `.`, `_` or `-`, up to 64")
    where = f"task {number} ({identity})"
    extra = sorted(str(k) for k in raw if k not in TASK_KEYS)
    if extra:
        raise TaskSetError(f"{where}: unknown key {shown(', '.join(extra))}")
    prompt = _text(raw.get("prompt"), where, "prompt", MAX_PROMPT).strip()
    workspace = _workspace(raw.get("workspace"), where)
    given = raw.get("graders") or []
    if not isinstance(given, list) or len(given) > MAX_GRADERS:
        raise TaskSetError(f"{where}: `graders` must be a list of at most {MAX_GRADERS}")
    graders = tuple(_grader(g, f"{where}, grader {n}") for n, g in enumerate(given, start=1))
    rubric = ""
    if raw.get("rubric") is not None:
        rubric = _text(raw["rubric"], where, "rubric", MAX_RUBRIC).strip()
    if not graders and not rubric:
        raise TaskSetError(f"{where}: needs `graders`, or a `rubric` for a task that is not scored")
    return Task(identity, prompt, workspace, graders, rubric)


def parse_tasks(data: bytes) -> TaskSet:
    if len(data) > MAX_BYTES:
        raise TaskSetError(f"the set is larger than {MAX_BYTES // 1024} KB")
    try:
        text = data.decode("utf-8")
        _scan(text)
        loaded = yaml.safe_load(text)
    except UnicodeDecodeError as exc:
        raise TaskSetError("the set is not UTF-8 text") from exc
    except (yaml.YAMLError, RecursionError) as exc:
        raise TaskSetError("the set is not valid YAML") from exc
    given = loaded.get("tasks") if isinstance(loaded, dict) and set(loaded) == {"tasks"} else None
    if not isinstance(given, list):
        raise TaskSetError("the set must be a mapping with one key, `tasks`, holding a list")
    if not given:
        raise TaskSetError("the set has no tasks")
    if len(given) > MAX_TASKS:
        raise TaskSetError(f"the set has more than {MAX_TASKS} tasks")
    tasks = [_task(raw, n) for n, raw in enumerate(given, start=1)]
    seen: set[str] = set()
    for number, task in enumerate(tasks, start=1):
        if task.id in seen:
            raise TaskSetError(f"task {number} ({task.id}): the id repeats an earlier one")
        seen.add(task.id)
    return TaskSet(tuple(tasks), hashlib.sha256(data).hexdigest())


def select(tasks: Sequence[Task], wanted: Sequence[str] | None) -> list[Task]:
    """The tasks named in `wanted`, in set order; all when `wanted` is None."""
    if wanted is None:
        return list(tasks)
    known = {t.id for t in tasks}
    missing = [w for w in wanted if w not in known]
    if missing:
        raise TaskSetError(f"no task with the id {shown(missing[0])!r} in the set")
    return [t for t in tasks if t.id in wanted]


# -- graders ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class GraderResult:
    kind: str
    passed: bool
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"type": self.kind, "passed": self.passed}
        return {**data, "detail": self.detail} if self.detail else data


def _file_text(path: str, files: Files) -> tuple[str | None, str]:
    """The start of a workspace file as text, or why it cannot be read. A path that leaves the
    workspace is never passed to `files`."""
    if not _inside(path):
        return None, "the path leaves the workspace"
    raw = files.read(path, MAX_TEXT)
    if raw is None:
        return None, "no such file in the workspace"
    return raw.decode("utf-8", errors="replace"), ""


def grade(grader: Grader, final: str, files: Files, run: CommandRunner) -> GraderResult:
    kind = grader.kind
    if kind == "command_exits_zero":
        code = run(grader.command)
        if code is None:
            return GraderResult(kind, False, "the command did not finish or did not start")
        return GraderResult(kind, code == 0, "" if code == 0 else f"exit code {code}")
    if kind.startswith("output_"):
        subject = final[:MAX_TEXT]
    else:
        path = grader.value if kind == "file_exists" else grader.path
        content, why = _file_text(path, files)
        if content is None:
            return GraderResult(kind, False, why)
        if kind == "file_exists":
            return GraderResult(kind, True)
        subject = content
    needle = grader.value
    if kind.endswith("contains"):
        found = needle in subject
    else:
        found = re.search(needle, subject) is not None
    return GraderResult(kind, found, "" if found else "not found")


def grade_all(
    graders: Sequence[Grader], final: str, files: Files, run: CommandRunner
) -> tuple[GraderResult, ...]:
    return tuple(grade(g, final, files, run) for g in graders)


# -- statistics -------------------------------------------------------------------------------


@dataclass(frozen=True)
class Trial:
    passed: bool
    graders: tuple[GraderResult, ...] = ()
    error: str = ""  # a timeout or a crash; the trial counts as failed and is not graded
    transcript: str = ""

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "passed": self.passed,
            "graders": [g.to_dict() for g in self.graders],
            "transcript": self.transcript[:MAX_TEXT],
        }
        return {**data, "error": self.error} if self.error else data


@dataclass(frozen=True)
class TaskStats:
    passed: int  # c
    trials: int  # n

    @property
    def rate(self) -> Fraction:
        return Fraction(self.passed, self.trials)

    @property
    def at_k(self) -> bool:
        return self.passed >= 1

    @property
    def hat_k(self) -> bool:
        return self.passed == self.trials


def task_stats(outcomes: Sequence[bool]) -> TaskStats:
    return TaskStats(sum(outcomes), len(outcomes))


def mean_rate(stats: Sequence[TaskStats]) -> Fraction | None:
    """The mean pass rate over scored tasks; None when there is none ("not rated")."""
    return sum((s.rate for s in stats), Fraction(0)) / len(stats) if stats else None


def rate_text(value: Fraction | None) -> str:
    return "not rated" if value is None else f"{float(value):.2f}"


def _meets(rate: Fraction | None) -> bool:
    return rate is not None and rate * L3_RATE_DEN >= L3_RATE_NUM


@dataclass(frozen=True)
class TaskRun:
    task: Task
    trials: tuple[Trial, ...]

    @property
    def stats(self) -> TaskStats:
        return task_stats([t.passed for t in self.trials])


def run_summary(runs: Sequence[TaskRun]) -> dict[str, Any]:
    scored = [r.stats for r in runs if r.task.scored]
    return {
        "scored": len(scored),
        "not_scored": len(runs) - len(scored),
        "mean_rate": mean_rate(scored),
        "pass_at_k": sum(s.at_k for s in scored),
        "pass_hat_k": sum(s.hat_k for s in scored),
    }


# -- the plan and the report of a run ---------------------------------------------------------


def plan_text(
    *,
    tool: str,
    agent: str,
    agent_path: str,
    tasks: Sequence[Task],
    trials: int,
    model: str,
    timeout: int,
    effort: str | None,
    tools: str,
    allow_tools: bool,
    result_folder: str,
) -> str:
    runs = len(tasks) * trials
    commands = [(t.id, c) for t in tasks for c in t.commands]
    lines = [
        f"Task run with {tool}: {len(tasks)} tasks x {trials} trials = {runs} runs, one after "
        "the other.",
        f"Model: {model}. Caps: at most {MAX_RUNS} runs, {timeout} s per run"
        + (f", reasoning effort {effort}." if effort else "."),
        f"Agent: {shown(agent)}, the real file {shown(agent_path)} copied unchanged into a "
        "temporary project. The prompt asks for that subagent.",
        f"Tools: {shown(tools)}"
        + (" (--allow-tools: the tools of the agent file)." if allow_tools else " (the default)."),
        "Limit: a tool that is allowed can run any action it is able to, in the temporary "
        "folder and beyond it; the folder is only where the files start.",
        f"This uses your {tool} plan quota. Nothing in your real {tool} configuration is changed.",
        "Grader commands (run after each trial, in the workspace, no shell)"
        + (": none." if not commands else ":"),
    ]
    lines += [f"  {t}: {shown(' '.join(c))}" for t, c in commands]
    lines += [
        f"Results are written under {shown(result_folder)} when the run ends.",
        "Tasks:",
    ]
    for number, task in enumerate(tasks, start=1):
        mark = "" if task.scored else " (a rubric only: run and stored, not scored)"
        lines.append(f"  {number}. {task.id}: {len(task.graders)} graders{mark}")
    return "\n".join(lines)


def run_text(
    runs: Sequence[TaskRun], tool: str, version: str, model: str, trials: int, written: str
) -> str:
    summary = run_summary(runs)
    lines = [
        f"Task run: {tool} {shown(version)}, model {shown(model)}, {len(runs)} tasks, K {trials}",
        f"Level L3 is {HEURISTIC_NOTE}",
        "Per task (c of n trials passed; pass@k: some trial passed; pass^k: all passed, "
        "information only)",
    ]
    for run in runs:
        if not run.task.scored:
            lines.append(f"  {run.task.id}: not scored (a rubric only)")
            continue
        s = run.stats
        errors = sum(bool(t.error) for t in run.trials)
        lines.append(
            f"  {run.task.id}: {s.passed} of {s.trials}, rate {rate_text(s.rate)}, "
            f"pass@k {'yes' if s.at_k else 'no'}, pass^k {'yes' if s.hat_k else 'no'}"
            + (f", {errors} not finished" if errors else "")
        )
    lines += [
        f"Scored tasks: {summary['scored']}. Mean pass rate: {rate_text(summary['mean_rate'])}. "
        f"pass@k on {summary['pass_at_k']}, pass^k on {summary['pass_hat_k']} of them.",
        written,
    ]
    for run in runs:
        if run.task.rubric:
            note = shown(run.task.rubric)
            lines.append(f"Rubric of {run.task.id} (for a human, not scored): {note}")
    return "\n".join(lines) + "\n"


def result_record(
    runs: Sequence[TaskRun],
    *,
    tool: str,
    version: str,
    model: str,
    trials: int,
    name: str,
    agent_sha256: str,
    tasks_sha256: str,
    date: str,
    read_only: bool,
    limitation: str,
    effort: str | None = None,
) -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "kind": KIND,
        "date": date,
        "platform": tool,
        "agent": name,
        "agent_sha256": agent_sha256,
        "tool": tool,
        "tool_version": version,
        "model": model,
        **({"reasoning_effort": effort} if effort else {}),
        "trials": trials,
        "tasks_sha256": tasks_sha256,
        "read_only": read_only,
        "limitation": limitation,
        "tasks": [
            {
                "id": r.task.id,
                "scored": r.task.scored,
                "rubric": r.task.rubric,
                "passed": r.stats.passed,
                "trials": r.stats.trials,
                "runs": [t.to_dict() for t in r.trials],
            }
            for r in runs
        ],
    }


# -- stored results and the L3 line of `check` ------------------------------------------------


@dataclass(frozen=True)
class StoredTask:
    id: str
    scored: bool
    passed: int
    trials: int
    excerpt: str = ""  # the start of the first trial's transcript, for the web page


@dataclass(frozen=True)
class StoredTasks:
    tool: str
    version: str
    model: str
    date: str
    suffix: int
    agent_sha256: str
    tasks: tuple[StoredTask, ...]


def _string(data: dict[str, Any], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str):
        raise ResultError(f"`{key}` is missing or not text")
    return value


def _count(data: dict[str, Any], key: str, low: int) -> int:
    value = data.get(key)
    if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= MAX_RUNS:
        raise ResultError(f"`{key}` is missing or out of range")
    return value


def _excerpt(entry: dict[str, Any]) -> str:
    runs = entry.get("runs")
    first = runs[0] if isinstance(runs, list) and runs else None
    text = first.get("transcript") if isinstance(first, dict) else None
    return text[:EXCERPT] if isinstance(text, str) else ""


def stored_tasks_from_dict(data: Any, suffix: int) -> StoredTasks:
    if not isinstance(data, dict) or data.get("schema") != SCHEMA or data.get("kind") != KIND:
        raise ResultError("not a task result of this version")
    given = data.get("tasks")
    if not isinstance(given, list) or len(given) > MAX_TASKS:
        raise ResultError("`tasks` is missing or too long")
    tasks = []
    for entry in given:
        if not isinstance(entry, dict) or not isinstance(entry.get("scored"), bool):
            raise ResultError("a task entry has no valid `scored`")
        trials = _count(entry, "trials", 1)
        passed = _count(entry, "passed", 0)
        if passed > trials:
            raise ResultError("a task entry passed more trials than it ran")
        tasks.append(
            StoredTask(_string(entry, "id"), entry["scored"], passed, trials, _excerpt(entry))
        )
    return StoredTasks(
        _string(data, "tool"),
        _string(data, "tool_version"),
        _string(data, "model"),
        _string(data, "date"),
        suffix,
        _string(data, "agent_sha256"),
        tuple(tasks),
    )


def latest_tasks_per_tool(results: Sequence[StoredTasks]) -> list[StoredTasks]:
    best: dict[str, StoredTasks] = {}
    for r in results:
        if r.tool not in best or (r.date, r.suffix) > (best[r.tool].date, best[r.tool].suffix):
            best[r.tool] = r
    return [best[t] for t in sorted(best)]


@dataclass(frozen=True)
class ToolL3:
    tool: str
    version: str
    model: str
    date: str
    state: str  # stale, too small to rate, not reached or reached
    scored: int
    trials: int  # K: the fewest trials of a scored task
    rate: Fraction | None


@dataclass(frozen=True)
class L3:
    state: str  # not measured, needs L1, needs L2, or the best state of the tools
    tools: tuple[ToolL3, ...]
    basis: str  # how L2 stands: "L2 reached", "no routing set" or "L2 <state>"

    @property
    def reached(self) -> bool:
        return self.state == "reached"


NEEDS_L1 = "needs L1"
NEEDS_L2 = "needs L2"
_PRIORITY = ("reached", NEEDS_L1, NEEDS_L2, "not reached", TOO_SMALL, "stale")


def _tool_l3(r: StoredTasks, current_sha256: str) -> ToolL3:
    scored = [t for t in r.tasks if t.scored]
    stats = [task_stats([True] * t.passed + [False] * (t.trials - t.passed)) for t in scored]
    k = min((t.trials for t in scored), default=0)
    rate = mean_rate(stats)
    if r.agent_sha256 != current_sha256:
        state = "stale"
    elif len(scored) < L3_MIN_TASKS or k < L3_MIN_TRIALS:
        state = TOO_SMALL
    else:
        state = "reached" if _meets(rate) else "not reached"
    return ToolL3(r.tool, r.version, r.model, r.date, state, len(scored), k, rate)


def l3_for(current_sha256: str, results: Sequence[StoredTasks], l2: L2, at_l1: bool = True) -> L3:
    """L3 needs a fresh result that meets the bar, L1, and L2 when a routing result exists."""
    tools = tuple(_tool_l3(r, current_sha256) for r in latest_tasks_per_tool(results))
    basis = "L2 reached" if l2.reached else "no routing set" if not l2.tools else f"L2 {l2.state}"
    if not tools:
        return L3(NOT_MEASURED, (), basis)
    state = min((t.state for t in tools), key=_PRIORITY.index)
    if state == "reached" and not at_l1:
        state = NEEDS_L1
    elif state == "reached" and l2.tools and not l2.reached:
        state = NEEDS_L2
    return L3(state, tools, basis)


def _l3_tool_text(t: ToolL3, l3: L3) -> str:
    if t.state == "stale":
        body = "stale, the agent file changed since this run"
    elif t.state == TOO_SMALL:
        body = f"{TOO_SMALL} (scored tasks {t.scored}, K {t.trials})"
    else:
        body = f"{t.state}, mean pass rate {rate_text(t.rate)} over {t.scored} tasks, K {t.trials}"
        if t.state == "reached" and l3.state == NEEDS_L1:
            body = f"{NEEDS_L1} first (the agent is below L1); the task bar is met: {body}"
        elif t.state == "reached" and l3.state == NEEDS_L2:
            body = f"{NEEDS_L2} first ({l3.basis}); the task bar is met: {body}"
        elif t.state == "reached":
            body += f", heuristic ({l3.basis})"
    return f"L3 {t.tool} {t.model} {t.date}: {body}"


def l3_lines(l3: L3) -> list[str]:
    return [shown(_l3_tool_text(t, l3)) for t in l3.tools]


def l3_data(l3: L3) -> dict[str, Any]:
    return {
        "state": l3.state,
        "label": "heuristic",
        "basis": l3.basis,
        "tools": [
            {
                "tool": shown(t.tool),
                "version": shown(t.version),
                "model": shown(t.model),
                "date": shown(t.date),
                "state": t.state,
                "scored_tasks": t.scored,
                "trials": t.trials,
                "mean_rate": None if t.rate is None else round(float(t.rate), 4),
            }
            for t in l3.tools
        ],
    }
