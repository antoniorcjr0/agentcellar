"""The setup plan of `agentcellar init`: findings in, numbered steps and text out. Pure.

Finding folders and tools and running commands is `init_env.py`; the prompt loop is `cli.py`.
Everything shown here comes from paths and tool output, which are untrusted (ADR 0012).
"""

import os
import shlex
from collections.abc import Collection
from dataclasses import dataclass
from typing import Literal

from agentcellar.agent_map import AgentMap, shown
from agentcellar.listing import agent_counts, count_text
from agentcellar.locations import TOOL_NAMES, Trust, label, trust_warning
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
    skipped: int | None  # None when the map did not count the unreadable files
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
    mapped: bool = False  # the folders came from the map, which was already shown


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
            f"register {printable(folder.path)} as a {folder.platform} source ({_counts(folder)})"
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
    elif findings.mapped:
        if notice := trust_warning(findings.codex_trust):
            lines.append(f"  warning: {printable(notice)}")
    else:
        for folder in findings.folders:
            lines.append(
                f"  folder {printable(folder.path)} {label(folder.reason, folder.inferred)}: "
                f"{folder.platform}, {_counts(folder)}"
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
    if lines == ["Found"]:
        lines = []  # nothing to say about folders (the numbered proposal came first) or tools
    elif lines:
        lines.append("")
    # after the map the folders are the numbered proposal above: do not list them a second time
    listed = [s for s in steps if s.kind == "mcp"] if findings.mapped else steps
    if listed:
        lines.append("Steps")
        lines += [f"  {s.number}. {s.text}" for s in listed]
    elif not steps:
        lines.append("nothing to do")
    return "\n".join(lines) + "\n"


def _counts(folder: Folder) -> str:
    text = count_text(folder.agents, folder.agents)
    return text if folder.skipped is None else f"{text}, {folder.skipped} skipped"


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


def render_summary(outcomes: list[Outcome], verbose: bool = True) -> str:
    """With `verbose` False the registered folders are left to `render_totals`."""
    anything = any(o.status == "done" for o in outcomes)
    done = [o for o in outcomes if o.status == "done" and (verbose or o.step.kind != "source")]
    failed = [o for o in outcomes if o.status == "failed"]
    lines: list[str] = []
    if done:
        lines.append("Changed")
        for o in done:
            what = "registered " + (
                printable(o.step.target) if o.step.kind == "source" else f"with {o.step.target}"
            )
            lines += [f"  {what}", f"    undo: {o.step.undo}"]
    elif not anything:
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


# -- the proposal of `init` after the map (ADR 0017 D10) ----------------------------------------


@dataclass(frozen=True)
class Proposed:
    number: int  # 0 when the folder is not proposed
    path: str
    platform: Platform
    agents: int
    project: str | None  # the canonical folder of the project; None for a user folder
    keys: tuple[tuple[str, str], ...] = ()  # (platform, name) of each file; empty when unknown


@dataclass(frozen=True)
class Proposal:
    items: tuple[Proposed, ...] = ()
    registered: tuple[Proposed, ...] = ()
    not_offered: tuple[NotOffered, ...] = ()


def proposed_text(items: Collection[Proposed]) -> str:
    """Agents and files of folders, as everywhere else; a name in two folders counts once."""
    files = sum(i.agents for i in items)
    if not all(i.keys for i in items):
        return count_text(files, files)
    return count_text(agent_counts(k for i in items for k in i.keys)[0], files)


def propose(found: AgentMap, registered: Collection[str]) -> Proposal:
    """The user folders and one folder per project (the canonical copy, never a worktree copy)
    that hold agents. Empty folders and folders already registered are not proposed."""
    in_folder: dict[str, list[tuple[str, str]]] = {}
    for o in found.occurrences:
        in_folder.setdefault(os.path.dirname(o.path), []).append((o.platform, o.name))
    candidates: list[tuple[Platform, str, int, str | None]] = [
        (g.platform, g.path, g.count, None) for g in found.globals
    ]
    for entry in found.projects:
        candidates += [(pl, path, n, entry.canonical) for pl, path, n in entry.folders]
    items: list[Proposed] = []
    known: list[Proposed] = []
    refused: list[NotOffered] = []
    for platform, path, count, project in candidates:
        if count == 0:
            continue
        if path in registered:
            known.append(Proposed(0, path, platform, count, project))
        elif any(ord(c) < 32 or 127 <= ord(c) < 160 for c in path):
            refused.append(NotOffered(path, control_character_reason()))
        else:
            keys = tuple(in_folder.get(path, ()))
            items.append(
                Proposed(
                    len(items) + 1, path, platform, count, project, keys * (len(keys) == count)
                )
            )
    return Proposal(tuple(items), tuple(known), tuple(refused))


def render_proposal(proposal: Proposal, worktree_copies: int = 0) -> str:
    lines = ["Proposed folders (nothing is registered until you confirm)"]
    for item in proposal.items:
        lines.append(f"  {item.number}. {_proposed_line(item)}")
    lines += [f"     {_proposed_line(i)}: already registered" for i in proposal.registered]
    lines += [
        f"     {shown(n.path)}: not offered, {printable(n.reason)}" for n in proposal.not_offered
    ]
    if not (proposal.items or proposal.registered or proposal.not_offered):
        lines.append("  none")
    if worktree_copies:
        word = "copy" if worktree_copies == 1 else "copies"
        lines.append(f"{worktree_copies} worktree {word} not proposed (see scan)")
    return "\n".join(lines) + "\n"


def _proposed_line(item: Proposed) -> str:
    where = "user" if item.project is None else "project"
    return f"{TOOL_NAMES[item.platform]} {shown(item.path)} ({where}): {proposed_text([item])}"


SELECTION_HELP = "all, global, none, or numbers such as 1 3 5; Enter = none"


def parse_selection(text: str, proposal: Proposal) -> tuple[Proposed, ...] | None:
    """The folders an answer picks, or None when the answer is not understood."""
    answer = text.strip().lower()
    if answer == "all":
        return proposal.items
    if answer in ("", "none"):
        return ()
    if answer == "global":
        return tuple(i for i in proposal.items if i.project is None)
    words = answer.replace(",", " ").split()
    if not all(w.isascii() and w.isdigit() for w in words):
        return None
    numbers = {int(w) for w in words}
    if not numbers <= {i.number for i in proposal.items}:
        return None
    return tuple(i for i in proposal.items if i.number in numbers)


def folders_of(items: Collection[Proposed]) -> tuple[Folder, ...]:
    return tuple(
        Folder(
            i.path, i.platform, i.agents, None, "user" if i.project is None else "project", False
        )
        for i in items
    )


def render_totals(done: Collection[Proposed], *, next_step: bool = True) -> str:
    projects = len({i.project for i in done if i.project is not None})
    folders = f"{len(done)} {'folder' if len(done) == 1 else 'folders'}"
    text = (
        f"Registered {folders} ({projects} {'project' if projects == 1 else 'projects'}), "
        f"{proposed_text(done)}. Undo all: run "
        "agentcellar sources remove PATH once per folder (--verbose prints each command)."
    )
    return text + "\nNext: agentcellar list, agentcellar ui" if next_step else text
