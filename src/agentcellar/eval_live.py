"""The opt-in live runners of `eval routing` and `eval run` (ADR 0021 D4 to D6, ADR 0022).

It starts the owner's own `claude` or `codex`, one process per prompt or trial, in a temporary
folder, and reads which agent was chosen or what the agent answered. It is the only module that
starts those tools and the grader commands; the CLI calls it only after `AGENTCELLAR_RUN_LIVE=1`
and a confirmation (invariants I30 and I31). Programs start from an argument list, never through
a shell, with stdin closed.
"""

import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any

import tomli_w

from agentcellar.eval_files import WorkspaceFiles, copy_workspace, workspace_source
from agentcellar.locations import CODEX_VAR, TOOL_FOLDERS
from agentcellar.models import Agent
from agentcellar.routing import (
    MAX_PROMPTS,
    NONE,
    RUN_LIVE_VARIABLE,
    Item,
    PromptRun,
    outcome_of,
)
from agentcellar.tasks import MAX_RUNS, MAX_TEXT, Task, TaskRun, TaskSetError, Trial, grade_all
from agentcellar.translate import tool_names

VARIABLE = RUN_LIVE_VARIABLE
REFUSAL = f"not run: set {VARIABLE}=1 to run the real tools (a live run uses your plan quota)"
VERSION_TIMEOUT = 60
GIT_TIMEOUT = 60
MAX_AGENTS_JSON = 100_000
CUT = 80
# Claude names the delegation tool `Agent` in the stream and `Task` in its tool list.
DELEGATION_TOOLS = ("Agent", "Task")
MARKER = re.compile(r"ROUTED:(\S.*)\Z", re.DOTALL)
CLAUDE_ROUTER = (
    "You are a router. Never do the user's task yourself. If one of the available subagents fits "
    "the request by its description, call it with the Task tool and do nothing else. If none "
    "fits, reply exactly: NONE."
)
CODEX_FRAME = (
    "You are a router. Never do the request yourself, never read files and never run commands. "
    "If a subagent fits the request by its description, ask that subagent and answer with its "
    "reply only. If none fits, answer exactly: ROUTED:none. Request: {prompt}"
)
FRAMING = {
    "claude": f"Router instruction (system prompt, part of the measure): {CLAUDE_ROUTER}",
    "codex": f"Frame sent with every prompt (part of the measure): {CODEX_FRAME}",
}
LIMITATIONS = {
    "claude": (
        "the built-in subagents stay available and a delegation to one counts as `other`; the "
        "user agents and settings of the owner are not loaded (--setting-sources project, seen "
        "in the init event of a hand run), but managed or account-level settings may still "
        "apply; the router instruction in the system prompt makes delegation likelier than in "
        "everyday use"
    ),
    "codex": (
        "the user agents of the owner are left out by a temporary CODEX_HOME, and the mirrors "
        "cannot be limited to no tools; the result is the agent the model named in "
        "ROUTED:<name>, and no spawn event was seen, so a model can name an agent without "
        "running it"
    ),
}


class LiveError(Exception):
    """The run cannot start; nothing was run."""


@dataclass(frozen=True)
class Caps:
    """Caps are constants (ADR 0021 D4); a caller may only lower the prompt count."""

    model: str
    max_prompts: int
    timeout: int  # seconds, per prompt
    effort: str | None = None


CLAUDE = Caps("haiku", MAX_PROMPTS["claude"], 90)
CODEX = Caps("default", MAX_PROMPTS["codex"], 120, "low")
TOOLS = {"claude": CLAUDE, "codex": CODEX}


def find_program(tool: str) -> str | None:
    return shutil.which(tool)


def login_problem(tool: str) -> str | None:
    """Why the run cannot start, judged without opening any file: Codex needs a login to link."""
    if tool == "codex" and not os.path.exists(codex_auth_path()):  # a stat only
        return "no Codex login found; sign in with codex first"
    return None


def mirror_names(agents: Sequence[Agent]) -> list[str]:
    names = [a.name for a in agents]
    repeated = sorted({n for n in names if names.count(n) > 1})
    if repeated:
        raise LiveError(f"the name {repeated[0]!r} is defined more than once; a mirror needs one")
    return sorted(names)


def plan_text(
    tool: str, caps: Caps, chosen: Sequence[Item], total: int, names: Sequence[str], home: Path
) -> str:
    model = caps.model + (f", reasoning effort {caps.effort}" if caps.effort else "")
    lines = [
        f"Live routing run with {tool}: {len(chosen)} runs, one after the other.",
        f"Model: {model}. Caps: at most {caps.max_prompts} prompts, {caps.timeout} s per run.",
        f"Prompts: {len(chosen)} of {total}"
        + (" (a fixed-seed sample)" if len(chosen) < total else ""),
        f"Agents under test: {len(names)}, as mirrors with the same name and description; "
        "the real agent files are not run.",
        f"This uses your {tool} plan quota. Nothing in your real {tool} configuration is changed.",
        f"Limitation: {LIMITATIONS[tool]}.",
        FRAMING[tool],
        f"Results are written under {home / 'evals'} when the run ends.",
        "Prompts chosen:",
    ]
    for number, item in enumerate(chosen, start=1):
        text = " ".join(item.prompt.split())[:CUT]
        lines.append(f"  {number}. expect {item.expect}: {text}")
    return "\n".join(lines)


# -- reading the answer of each tool ----------------------------------------------------------


def claude_choice(lines: Iterable[str]) -> str | None:
    """The agent of the first delegation in a `stream-json` run, `none` when the run ended with
    no delegation, and None when the stream gives no answer (an error or a cut stream)."""
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        if event.get("type") == "result":
            return None if event.get("is_error") else NONE
        if event.get("type") != "assistant" or event.get("parent_tool_use_id") is not None:
            continue
        message = event.get("message")
        blocks = message.get("content") if isinstance(message, dict) else None
        for block in blocks if isinstance(blocks, list) else []:
            if isinstance(block, dict) and block.get("name") in DELEGATION_TOOLS:
                given = block.get("input")
                chosen = given.get("subagent_type") if isinstance(given, dict) else None
                return chosen if isinstance(chosen, str) and chosen else "general-purpose"
    return None


def codex_choice(lines: Iterable[str]) -> str | None:
    """The name in the last message when it is `ROUTED:<name>`, else None (no marker)."""
    last = None
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        item = event.get("item") if isinstance(event, dict) else None
        if (
            isinstance(item, dict)
            and event.get("type") == "item.completed"
            and item.get("type") == "agent_message"
            and isinstance(item.get("text"), str)
        ):
            last = item["text"]
    found = MARKER.fullmatch(last.strip()) if last else None
    return found.group(1).strip() if found else None


# -- running one prompt -----------------------------------------------------------------------


def _kill(proc: "subprocess.Popen[Any]") -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        proc.kill()


def run_one(
    command: Sequence[str],
    cwd: Path,
    env: dict[str, str],
    timeout: int,
    choose: Callable[[Iterable[str]], str | None],
) -> tuple[str | None, str]:
    """Start one process, let `choose` read its output lines, and always stop it. Returns the
    choice and, when there is none, why."""
    proc = subprocess.Popen(
        list(command),
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        errors="replace",
        start_new_session=True,
    )
    expired = threading.Event()

    def expire() -> None:
        expired.set()
        _kill(proc)

    timer = threading.Timer(timeout, expire)
    timer.start()
    try:
        assert proc.stdout is not None
        choice = choose(proc.stdout)
    finally:
        timer.cancel()
        _kill(proc)
        proc.wait()
        if proc.stdout is not None:
            proc.stdout.close()
    if choice is not None:
        return choice, ""
    return None, "timeout" if expired.is_set() else f"no answer (exit {proc.returncode})"


def version_of(exe: str) -> str:
    try:
        done = subprocess.run(
            [exe, "--version"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=VERSION_TIMEOUT,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    lines = (done.stdout or done.stderr).strip().splitlines()
    return lines[0].strip()[:80] if lines else "unknown"


def _score(item: Item, choice: str | None, why: str, names: set[str]) -> PromptRun:
    if choice is None:
        return PromptRun(item.prompt, item.expect, "", "error", why)
    return PromptRun(item.prompt, item.expect, choice, outcome_of(item.expect, choice, names))


# -- the two labs -----------------------------------------------------------------------------


def claude_agents_json(agents: Sequence[Agent]) -> str:
    mirrors = {
        a.name: {
            "description": a.description,
            "prompt": f"Reply exactly ROUTED:{a.name} and nothing else.",
            "tools": [],
        }
        for a in agents
    }
    text = json.dumps(mirrors, ensure_ascii=False)
    if len(text.encode("utf-8")) > MAX_AGENTS_JSON:
        raise LiveError("the agents under test are too large to pass to Claude Code on one line")
    return text


def _claude_runs(
    exe: str, agents: Sequence[Agent], items: Sequence[Item], caps: Caps, root: Path
) -> list[PromptRun]:
    agents_json = claude_agents_json(agents)
    work = root / "work"
    work.mkdir()
    names = {a.name for a in agents}
    runs = []
    for item in items:
        command = [
            exe,
            "-p",
            "--setting-sources",
            "project",
            "--tools",
            "Task",
            "--model",
            caps.model,
            "--append-system-prompt",
            CLAUDE_ROUTER,
            "--output-format",
            "stream-json",
            "--verbose",
            "--no-session-persistence",
            "--agents",
            agents_json,
            "--",
            item.prompt,
        ]
        choice, why = run_one(command, work, dict(os.environ), caps.timeout, claude_choice)
        runs.append(_score(item, choice, why, names))
    return runs


def _git_init(repo: Path) -> None:
    """Codex does not take an empty `.git` as a project root. Git reads no configuration here."""
    env = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    try:
        done = subprocess.run(
            ["git", "init", "-q"],
            cwd=repo,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=GIT_TIMEOUT,
        )
        if done.returncode == 0:
            return
    except (OSError, subprocess.TimeoutExpired):
        pass
    shutil.rmtree(repo / ".git", ignore_errors=True)
    (repo / ".git").mkdir()


def codex_auth_path() -> Path:
    return Path(os.environ.get(CODEX_VAR) or Path.home() / TOOL_FOLDERS["codex"]) / "auth.json"


def _codex_home(home: Path, work: Path, auth: Path) -> None:
    """Make `work` a trusted git project for a temporary `home`, with the login linked."""
    _git_init(work)
    trust = {"projects": {str(work): {"trust_level": "trusted"}}}
    (home / "config.toml").write_text(tomli_w.dumps(trust), encoding="utf-8")
    os.symlink(auth, home / "auth.json")  # never opened, read or copied


def _codex_lab(root: Path, agents: Sequence[Agent], auth: Path) -> tuple[Path, Path]:
    home, work = root / "codex_home", root / "work"
    folder = work / TOOL_FOLDERS["codex"] / "agents"
    folder.mkdir(parents=True)
    home.mkdir()
    for number, agent in enumerate(agents, start=1):
        mirror = {
            "name": agent.name,
            "description": agent.description,
            "developer_instructions": f"Reply exactly ROUTED:{agent.name} and nothing else.",
        }
        (folder / f"mirror-{number}.toml").write_text(tomli_w.dumps(mirror), encoding="utf-8")
    _codex_home(home, work, auth)
    return home, work


def _codex_runs(
    exe: str, agents: Sequence[Agent], items: Sequence[Item], caps: Caps, root: Path
) -> list[PromptRun]:
    auth = codex_auth_path()
    if not os.path.exists(auth):  # a stat only, the file is not opened
        raise LiveError("no Codex login found; sign in with codex first")
    home, work = _codex_lab(root, agents, auth)
    env = {**os.environ, CODEX_VAR: str(home)}
    names = {a.name for a in agents}
    runs = []
    for item in items:
        command = [
            exe,
            "exec",
            "--json",
            "--skip-git-repo-check",
            "-s",
            "read-only",
            "-c",
            f"model_reasoning_effort={caps.effort}",
            CODEX_FRAME.format(prompt=item.prompt),
        ]
        choice, why = run_one(command, work, env, caps.timeout, codex_choice)
        runs.append(_score(item, choice, why, names))
    return runs


def run_live(
    tool: str, exe: str, agents: Sequence[Agent], items: Sequence[Item], caps: Caps
) -> tuple[str, list[PromptRun]]:
    """The version of the tool and one outcome per item. The lab folder is always removed."""
    version = version_of(exe)
    root = Path(tempfile.mkdtemp(prefix="agentcellar-eval-")).resolve()
    try:
        runner = _claude_runs if tool == "claude" else _codex_runs
        return version, runner(exe, agents, items, caps, root)
    finally:
        shutil.rmtree(root, ignore_errors=True)  # removes the link itself, never its target


# -- `eval run`: the real agent on tasks (ADR 0022) -------------------------------------------

TASK_CLAUDE = Caps("haiku", MAX_RUNS, 300)
TASK_CODEX = Caps("default", MAX_RUNS, 300, "low")
TASK_TOOLS = {"claude": TASK_CLAUDE, "codex": TASK_CODEX}
COMMAND_TIMEOUT = 60
CLAUDE_BG_WAIT = "CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS"
CLAUDE_READ_ONLY = "Read,Grep,Glob"
AGENT_SUFFIX = {"claude": ".md", "codex": ".toml"}
TASK_LIMITATIONS = {
    "claude": (
        "the real agent file runs in a temporary project with --setting-sources project; "
        "managed or account-level settings may still apply, and a tool that is allowed can run "
        "any action it is able to"
    ),
    "codex": (
        "the real agent file runs in a trusted temporary project with a temporary CODEX_HOME "
        "in the cache folder; no spawn event is read, so the answer is the last message of the "
        "session; a tool that is allowed can run any action it is able to"
    ),
}


@dataclass
class Seen:
    """What a run showed: the transcript kept so far (cut at 20 KB)."""

    transcript: str = ""

    def add(self, text: str) -> None:
        room = MAX_TEXT - len(self.transcript)
        if room > 0 and text:
            self.transcript += text[:room] + "\n"


def claude_final(seen: Seen, lines: Iterable[str]) -> str | None:
    """The last `result` of a `stream-json` run, None when it is an error or the stream has none.
    A background subagent makes the first `result` a "still running" note; the answer is last."""
    final = None
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        if event.get("type") == "result":
            result = event.get("result")
            final = None if event.get("is_error") or not isinstance(result, str) else result
            if final is not None:
                seen.add(f"result: {final}")
            continue
        message = event.get("message")
        blocks = message.get("content") if isinstance(message, dict) else None
        for block in blocks if isinstance(blocks, list) else []:
            if not isinstance(block, dict):
                continue
            if isinstance(block.get("text"), str):
                seen.add(f"{event.get('type')}: {block['text']}")
            elif block.get("type") == "tool_use":
                seen.add(f"tool: {block.get('name')}")
    return final


def codex_final(seen: Seen, lines: Iterable[str]) -> str | None:
    """The text of the last `agent_message`, None when there was none."""
    last = None
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        item = event.get("item") if isinstance(event, dict) else None
        if not isinstance(item, dict) or event.get("type") != "item.completed":
            continue
        if item.get("type") == "agent_message" and isinstance(item.get("text"), str):
            last = item["text"]
            seen.add(f"agent: {last}")
        else:
            seen.add(f"item: {item.get('type')}")
    return last


def tool_grant(tool: str, agent: Agent, allow_tools: bool) -> tuple[tuple[str, ...], str]:
    """The arguments that limit the tools of the run, and the words for the plan."""
    if tool == "codex":
        if allow_tools:
            return ("-s", "workspace-write"), "workspace-write sandbox (the file's tools)"
        return ("-s", "read-only"), "read-only sandbox"
    if not allow_tools:
        return ("--allowedTools", CLAUDE_READ_ONLY), "read-only: Read, Grep, Glob"
    declared = [t for t in tool_names(agent.native.get("tools", "")) if t]
    if not declared:
        raise LiveError(
            "--allow-tools needs a `tools` list in the agent file; without one it would allow "
            "every tool"
        )
    return ("--allowedTools", *declared), "the tools of the agent file: " + ", ".join(declared)


def run_command(args: Sequence[str], cwd: Path) -> int | None:
    """A grader command: an argument list, no shell, no stdin, a timeout. None when it did not
    start or did not finish."""
    try:
        proc = subprocess.Popen(
            list(args),
            cwd=cwd,
            env=dict(os.environ),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        return None
    try:
        return proc.wait(timeout=COMMAND_TIMEOUT)
    except subprocess.TimeoutExpired:
        return None
    finally:
        _kill(proc)
        proc.wait()


def _task_command(
    tool: str, exe: str, caps: Caps, model: str | None, grant: Sequence[str], prompt: str
) -> list[str]:
    if tool == "claude":
        return [
            exe,
            "-p",
            "--setting-sources",
            "project",
            "--model",
            model or caps.model,
            *grant,
            "--output-format",
            "stream-json",
            "--verbose",
            "--no-session-persistence",
            "--",
            prompt,
        ]
    return [
        exe,
        "exec",
        "--json",
        "--skip-git-repo-check",
        *grant,
        "-c",
        f"model_reasoning_effort={caps.effort}",
        *(["-m", model] if model else []),
        prompt,
    ]


def _ask(agent: Agent, task: Task) -> str:
    return (
        f"Use the {agent.name} subagent for the task below and answer with its result.\n\n"
        f"Task: {task.prompt}"
    )


def _place_agent(tool: str, agent: Agent, data: bytes, work: Path) -> None:
    name = Path(agent.source_path).name
    if not name.endswith(AGENT_SUFFIX[tool]):
        name += AGENT_SUFFIX[tool]
    folder = work / TOOL_FOLDERS[agent.platform] / "agents"
    folder.mkdir(parents=True, exist_ok=True)
    try:
        with open(folder / name, "xb") as handle:
            handle.write(data)
    except FileExistsError as exc:
        raise LiveError(f"the workspace already has {folder.name}/{name}") from exc


@dataclass(frozen=True)
class TaskJob:
    tool: str
    exe: str
    agent: Agent
    data: bytes  # the bytes of the real agent file
    base: Path  # the folder of tasks.yml
    caps: Caps
    model: str | None
    grant: tuple[str, ...]
    root: Path
    auth: Path | None
    homes: Path | None  # Codex only: outside the temporary folder, see `codex_homes_parent`


def codex_homes_parent() -> Path:
    # Codex refuses to create its sandbox helper under a temporary folder, and then a read-only
    # run cannot read any file (seen with 0.171.0), so the temporary CODEX_HOME lives in the cache.
    base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "agentcellar"
    base.mkdir(parents=True, exist_ok=True)
    return base


def _trial(job: TaskJob, task: Task, number: int) -> Trial:
    work = job.root / f"work-{number}"
    home = (job.homes or job.root) / f"home-{number}"
    try:
        copy_workspace(workspace_source(job.base, task.workspace), work)
        _place_agent(job.tool, job.agent, job.data, work)
        env = dict(os.environ)
        if job.tool == "claude":
            env[CLAUDE_BG_WAIT] = "0"  # wait for background subagents instead of stopping them
        if job.tool == "codex":
            assert job.auth is not None
            home.mkdir()
            _codex_home(home, work, job.auth)
            env[CODEX_VAR] = str(home)
        seen = Seen()
        read = claude_final if job.tool == "claude" else codex_final
        command = _task_command(
            job.tool, job.exe, job.caps, job.model, job.grant, _ask(job.agent, task)
        )
        final, why = run_one(command, work, env, job.caps.timeout, partial(read, seen))
        if final is None:
            return Trial(False, error=why, transcript=seen.transcript)
        results = grade_all(
            task.graders, final, WorkspaceFiles(work), lambda argv: run_command(argv, work)
        )
        return Trial(task.scored and all(r.passed for r in results), results, "", seen.transcript)
    except (OSError, TaskSetError) as exc:
        raise LiveError(f"task {task.id}: {exc}") from exc
    finally:
        shutil.rmtree(work, ignore_errors=True)
        shutil.rmtree(home, ignore_errors=True)  # removes the link itself, never its target


def run_tasks(
    tool: str,
    exe: str,
    agent: Agent,
    data: bytes,
    tasks: Sequence[Task],
    base: Path,
    trials: int,
    caps: Caps,
    model: str | None,
    allow_tools: bool,
) -> tuple[str, list[TaskRun]]:
    """The version of the tool and every task with its trials. The temporary folders are always
    removed."""
    grant, _ = tool_grant(tool, agent, allow_tools)
    auth = codex_auth_path() if tool == "codex" else None
    if auth is not None and not os.path.exists(auth):  # a stat only
        raise LiveError("no Codex login found; sign in with codex first")
    version = version_of(exe)
    root = Path(tempfile.mkdtemp(prefix="agentcellar-eval-")).resolve()
    homes = None
    try:
        if tool == "codex":
            homes = Path(tempfile.mkdtemp(prefix="eval-", dir=codex_homes_parent()))
        job = TaskJob(tool, exe, agent, data, base, caps, model, grant, root, auth, homes)
        done = []
        number = 0
        for task in tasks:
            outcomes = []
            for _ in range(trials):
                number += 1
                outcomes.append(_trial(job, task, number))
            done.append(TaskRun(task, tuple(outcomes)))
        return version, done
    finally:
        shutil.rmtree(root, ignore_errors=True)
        if homes is not None:
            shutil.rmtree(homes, ignore_errors=True)
