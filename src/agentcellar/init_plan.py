"""The setup plan of `agentcellar init`: findings in, numbered steps and text out. Pure.

Finding folders and tools and running commands is `init_env.py`; the prompt loop is `cli.py`.
Everything shown here comes from paths and tool output, which are untrusted (ADR 0012).
"""

import shlex
from dataclasses import dataclass
from typing import Literal

from agentcellar.locations import Trust, label, trust_warning
from agentcellar.models import Platform
from agentcellar.replicate import printable

ToolState = Literal["registered", "not registered", "unknown"]
Status = Literal["done", "failed", "declined"]

INSTALL_LINE = "uv tool install git+https://github.com/antoniorcjr0/agentcellar"
NO_TERMINAL = "run with --yes or in a terminal"


@dataclass(frozen=True)
class Folder:
    path: str
    platform: Platform
    agents: int
    skipped: int
    reason: str  # why the place is considered: user, project, ancestor, env override
    inferred: bool


@dataclass(frozen=True)
class NotOffered:
    path: str
    reason: str


@dataclass(frozen=True)
class Tool:
    name: str
    executable: str | None  # the file `which` found; None when the tool is not installed
    state: ToolState
    detail: str  # why the state is unknown
    add: tuple[str, ...]  # shown and run as an argument list, never through a shell
    remove: tuple[str, ...]


@dataclass(frozen=True)
class Findings:
    folders: tuple[Folder, ...] = ()
    registered: tuple[tuple[str, str, bool], ...] = ()  # path, reason, inferred
    not_offered: tuple[NotOffered, ...] = ()
    tools: tuple[Tool, ...] = ()
    can_register: bool = True  # false when the running program is not the one on the PATH
    sources_skipped: bool = False
    mcp_skipped: bool = False
    codex_trust: Trust | None = None  # of the Codex project folders found, shared by all (0015)


@dataclass(frozen=True)
class Step:
    number: int
    text: str
    kind: Literal["source", "mcp"]
    target: str  # a folder path, or a tool name
    platform: Platform | None = None
    command: tuple[str, ...] = ()
    executable: str = ""
    undo: str = ""


@dataclass(frozen=True)
class Outcome:
    step: Step
    status: Status
    text: str = ""


def build_plan(findings: Findings) -> list[Step]:
    steps: list[Step] = []
    for folder in findings.folders:
        text = (
            f"register {printable(folder.path)} as a {folder.platform} source "
            f"({_agents(folder.agents)}, {folder.skipped} skipped)"
        )
        undo = f"agentcellar sources remove {shlex.quote(folder.path)}"
        steps.append(Step(len(steps) + 1, text, "source", folder.path, folder.platform, undo=undo))
    if findings.can_register:
        for tool in findings.tools:
            if tool.executable is None or tool.state == "registered":
                continue
            command = shlex.join(tool.add)
            steps.append(
                Step(
                    len(steps) + 1,
                    f"register agentcellar with {tool.name}: {command}",
                    "mcp",
                    tool.name,
                    command=tool.add,
                    executable=tool.executable,
                    undo=shlex.join(tool.remove),
                )
            )
    return steps


def render_plan(findings: Findings, steps: list[Step]) -> str:
    lines = ["Found"]
    if findings.sources_skipped:
        lines.append("  folders: skipped (--skip-sources)")
    else:
        for folder in findings.folders:
            lines.append(
                f"  folder {printable(folder.path)} {label(folder.reason, folder.inferred)}: "
                f"{folder.platform}, "
                f"{_agents(folder.agents)}, {folder.skipped} skipped"
            )
        lines += [
            f"  folder {printable(p)} {label(reason, inferred)}: already registered"
            for p, reason, inferred in findings.registered
        ]
        lines += [
            f"  folder {printable(n.path)}: not offered, {printable(n.reason)}"
            for n in findings.not_offered
        ]
        if not (findings.folders or findings.registered or findings.not_offered):
            lines.append("  no agent folders")
        if notice := trust_warning(findings.codex_trust):
            lines.append(f"  warning: {printable(notice)}")
    if findings.mcp_skipped:
        lines.append("  tools: skipped (--skip-mcp)")
    else:
        for tool in findings.tools:
            lines.append(f"  tool {tool.name}: {_tool_text(tool)}")
        if not findings.can_register and any(t.executable for t in findings.tools):
            lines += [
                "  warning: this agentcellar is not the one on your PATH (for example it was "
                "started with uvx). A registration would break when this temporary "
                "environment is removed.",
                f"  Install it first, then run init again: {INSTALL_LINE}",
            ]
    lines.append("")
    if steps:
        lines.append("Steps")
        lines += [f"  {s.number}. {s.text}" for s in steps]
    else:
        lines.append("nothing to do")
    return "\n".join(lines) + "\n"


def _agents(count: int) -> str:
    return f"{count} agent" if count == 1 else f"{count} agents"


def _tool_text(tool: Tool) -> str:
    if tool.executable is None:
        return "not found"
    where = printable(tool.executable)
    if tool.state == "unknown":
        why = printable(tool.detail)
        return f"found at {where}, cannot tell if agentcellar is registered ({why})"
    return f"found at {where}, agentcellar is {tool.state}"


def prompt(step: Step, total: int) -> str:
    return f"[{step.number}/{total}] {step.text}  Proceed? [y/N] "


def render_outcome(outcome: Outcome) -> str:
    text = printable(outcome.text).strip()
    detail = f"\n  {text}" if text else ""
    if outcome.status == "done":
        return f"done: {outcome.step.text}{detail}"
    if outcome.status == "failed":
        return f"failed: {outcome.step.text}{detail}"
    return f"skipped: {outcome.step.text}"


def render_summary(outcomes: list[Outcome]) -> str:
    done = [o for o in outcomes if o.status == "done"]
    failed = [o for o in outcomes if o.status == "failed"]
    lines: list[str] = []
    if done:
        lines.append("Changed")
        for o in done:
            what = "registered " + (
                printable(o.step.target) if o.step.kind == "source" else f"with {o.step.target}"
            )
            lines += [f"  {what}", f"    undo: {o.step.undo}"]
    else:
        lines.append("nothing changed")
    if failed:
        lines.append("Failed (nothing to undo)")
        lines += [f"  {o.step.text}" for o in failed]
    return "\n".join(lines)


def _add_hint(path: str) -> str:
    command = f"agentcellar sources add {shlex.quote(path)} --platform"
    return f"{command} claude, or {command} codex"


def both_kinds_reason(path: str) -> str:
    return f"it holds both .md and .toml files; add it yourself: {_add_hint(path)}"


def control_character_reason() -> str:
    return "its path has a control character, so the undo command could not be shown exactly"
