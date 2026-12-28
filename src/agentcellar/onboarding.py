"""What `agentcellar` (no arguments) and the end of `start` say about your agents (ADR 0029).

Pure: the caller reads the agents and the user folders. Every name comes from an agent file,
which is untrusted, so only names that are safe as a file name become an example command.
"""

import re
import shlex
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import PurePath

from agentcellar.models import Agent, Platform
from agentcellar.replicate import unsafe_name

STOP = frozenset({"the", "and", "for", "with", "that", "this", "from", "into", "your", "are"})
FIND_WORDS = 4  # heuristic: the first words of a description make a query that finds its agent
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
    folders: int
    everywhere: int  # with a copy in a user folder
    only_projects: int
    differing: int  # agents whose copies are not all identical
    show: Example | None = None
    query: str = ""  # a task phrase taken from the description of `show`
    replicate: Example | None = None  # exists on one platform only
    promote: Example | None = None  # project-only


def _query(description: str) -> str:
    words = [w for w in re.findall(r"[A-Za-z][A-Za-z-]{2,}", description) if w.lower() not in STOP]
    words = words[:FIND_WORDS]
    return " ".join(words) if len(words) >= 2 else ""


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
        folders=folders,
        everywhere=len(glob),
        only_projects=len(keys) - len(glob),
        differing=sum(len({a.content_hash for a in by_agent[k]}) > 1 for k in keys),
        show=example(shown) if shown else None,
        query=_query(by_agent[shown][0].description) if shown else "",
        replicate=_first(example(k) for k in single([k for k in usable if not example(k).both])),
        promote=_first(
            example(k) for k in single([k for k in usable if not is_global(by_agent[k])])
        ),
    )


def _plural(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def _name(example: Example) -> str:
    return shlex.quote(example.name)


def _flag(example: Example) -> str:
    return f" --platform {example.platform}" if example.both else ""


def find_command(o: Overview) -> str | None:
    return f"agentcellar find {shlex.quote(o.query)}" if o.query else None


def next_commands(o: Overview) -> list[str]:
    """The three most useful commands, with the names of the user's own agents."""
    commands = []
    if o.show:
        commands.append(f"agentcellar show {_name(o.show)}{_flag(o.show)}")
    if found := find_command(o):
        commands.append(found)
    commands.append("agentcellar ui")
    return commands


def counts_line(o: Overview) -> str:
    verb = "agent has" if o.differing == 1 else "agents have"
    differing = f"{o.differing} {verb} copies that differ"
    return (
        f"{_plural(o.agents, 'agent')} in {_plural(o.folders, 'folder')}: {o.everywhere} global, "
        f"{o.only_projects} only in projects, {differing}"
    )


def home_text(o: Overview) -> str:
    lines = [f"AgentCellar: {counts_line(o)}.", "Try:"]
    lines += [f"  {c}" for c in next_commands(o)]
    lines.append(ALL_COMMANDS)
    return "\n".join(lines) + "\n"


def howto_card(o: Overview) -> str:
    """At most eight lines, built from what was found."""
    lines = [f"How to use: you have {_plural(o.agents, 'agent')} in {_plural(o.folders, 'folder')}"]
    if o.show:
        lines.append(f"  See one:        agentcellar show {_name(o.show)}{_flag(o.show)}")
    if found := find_command(o):
        lines.append(f"  Find by task:   {found}")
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
