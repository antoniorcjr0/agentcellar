"""What `agentcellar` (no arguments) and the end of `start` say about your agents (ADR 0029).

Pure: the caller reads the agents and the user folders. Every name comes from an agent file,
which is untrusted, so only names that are safe as a file name become an example command.
"""

import shlex
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePath

from agentcellar.find import find
from agentcellar.listing import count_text
from agentcellar.models import Agent, Platform
from agentcellar.replicate import unsafe_name

# Generic requests for the `find` example; the first one the cellar matches is printed (ADR 0031).
FIND_TASKS = (
    "review a pull request",
    "write release notes",
    "plan a feature",
    "fix a failing test",
    "design an API",
    "write unit tests",
    "refactor a function",
    "explain this code",
    "write documentation",
    "debug an error",
)
ALL_COMMANDS = "All commands: agentcellar --help-all"
WHAT_IT_DOES = (
    "AgentCellar lists your Claude Code and Codex agents, finds the right one for a task,\n"
    "and copies agents between the tools. It only reads your files until you confirm a plan."
)


@dataclass(frozen=True)
class Example:
    name: str
    platform: Platform
    both: bool  # the name exists on both platforms, so a command needs --platform


@dataclass(frozen=True)
class Overview:
    agents: int  # distinct (platform, name)
    files: int  # every agent file found, copies included
    folders: int
    everywhere: int  # with a copy in a user folder
    only_projects: int
    differing: int  # agents whose copies are not all identical
    show: Example | None = None
    task: str = FIND_TASKS[0]  # the request printed in the `find` example
    replicate: Example | None = None  # exists on one platform only
    promote: Example | None = None  # project-only


def pick_task(agents: Sequence[Agent]) -> str:
    """The first task with a result after the relevance floor (ADR 0016); else the first task."""
    for task in FIND_TASKS:
        if find(agents, task).candidates:
            return task
    return FIND_TASKS[0]


def cellar_line(home: Path, user_home: Path) -> str:
    """Where the cellar lives, with the user's home written as `~` (never creates the folder)."""
    try:
        path = f"~/{home.relative_to(user_home)}" if home != user_home else "~"
    except ValueError:
        path = str(home)
    return f"Your cellar is kept in {path} (change it with AGENTCELLAR_HOME)."


def _first(items: Iterable[Example]) -> Example | None:
    return next(iter(items), None)


def overview(agents: Sequence[Agent], user_folders: Sequence[str], folders: int) -> Overview:
    users = [PurePath(u) for u in user_folders]
    by_agent: dict[tuple[Platform, str], list[Agent]] = defaultdict(list)
    for agent in agents:
        by_agent[(agent.platform, agent.name)].append(agent)
    platforms: dict[str, set[Platform]] = defaultdict(set)
    for platform, name in by_agent:
        platforms[name].add(platform)

    def is_global(copies: list[Agent]) -> bool:
        return any(PurePath(a.source_path).is_relative_to(u) for a in copies for u in users)

    keys = sorted(by_agent, key=lambda k: (k[1], k[0]))
    usable = [k for k in keys if unsafe_name(k[1]) is None]

    def example(key: tuple[Platform, str]) -> Example:
        return Example(key[1], key[0], len(platforms[key[1]]) > 1)

    def single(keys_: list[tuple[Platform, str]]) -> list[tuple[Platform, str]]:
        # one file is the easiest to follow: `replicate` needs one source file
        return sorted(keys_, key=lambda k: len(by_agent[k]) > 1)

    glob = [k for k in keys if is_global(by_agent[k])]
    shown = next(iter(usable), None)
    return Overview(
        agents=len(keys),
        files=len(agents),
        folders=folders,
        everywhere=len(glob),
        only_projects=len(keys) - len(glob),
        differing=sum(len({a.content_hash for a in by_agent[k]}) > 1 for k in keys),
        show=example(shown) if shown else None,
        task=pick_task(agents),
        replicate=_first(example(k) for k in single([k for k in usable if not example(k).both])),
        promote=_first(
            example(k) for k in single([k for k in usable if not is_global(by_agent[k])])
        ),
    )


def _folders(count: int) -> str:
    return f"{count} folder" if count == 1 else f"{count} folders"


def _name(example: Example) -> str:
    return shlex.quote(example.name)


def _flag(example: Example) -> str:
    return f" --platform {example.platform}" if example.both else ""


def find_command(o: Overview) -> str:
    return f"agentcellar find {shlex.quote(o.task)}"


def next_commands(o: Overview) -> list[str]:
    """The three most useful commands, with the names of the user's own agents."""
    commands = []
    if o.show:
        commands.append(f"agentcellar show {_name(o.show)}{_flag(o.show)}")
    commands.append(find_command(o))
    commands.append("agentcellar ui")
    return commands


def counts_line(o: Overview) -> str:
    verb = "agent has" if o.differing == 1 else "agents have"
    differing = f"{o.differing} {verb} copies that differ"
    return (
        f"{count_text(o.agents, o.files)} in {_folders(o.folders)}: {o.everywhere} global, "
        f"{o.only_projects} only in projects, {differing}"
    )


def home_text(o: Overview, cellar: str) -> str:
    lines = [f"AgentCellar: {counts_line(o)}.", cellar, "Try:"]
    lines += [f"  {c}" for c in next_commands(o)]
    lines.append(ALL_COMMANDS)
    return "\n".join(lines) + "\n"


def howto_card(o: Overview) -> str:
    """At most eight lines, built from what was found."""
    lines = [f"How to use: you have {count_text(o.agents, o.files)} in {_folders(o.folders)}"]
    if o.show:
        lines.append(f"  See one:        agentcellar show {_name(o.show)}{_flag(o.show)}")
    lines.append(f"  Find by task:   {find_command(o)}")
    if r := o.replicate:
        lines.append(f"  Copy it over:   agentcellar replicate {_name(r)}")
    if p := o.promote:
        lines.append(f"  Make global:    agentcellar promote {_name(p)}{_flag(p)}")
    lines.append("  See them all:   agentcellar ui")
    lines.append("  " + ALL_COMMANDS.replace("All commands: ", "All commands:   "))
    return "\n".join(lines) + "\n"


def empty_home_text() -> str:
    return WHAT_IT_DOES + "\n"


def nothing_found_text(roots: Sequence[str]) -> str:
    where = ", ".join(roots) if roots else "no folder"
    return (
        f"No agents were found (looked in: {where}).\n"
        "Check that the folders hold agent files: Markdown for Claude Code, TOML for Codex.\n"
        "Look elsewhere with: agentcellar start --roots PATH, or register a folder with "
        "agentcellar sources add PATH"
    )
