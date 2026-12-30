"""The card of one agent for `agentcellar show` (ADR 0028). Pure: the caller reads the files.

Everything comes from agent files, which are untrusted: every string is passed through `printable`.
"""

import shlex
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import PurePath

from agentcellar.listing import count_text
from agentcellar.locations import TOOL_NAMES
from agentcellar.models import Agent, Platform
from agentcellar.replicate import Plan, printable

NO_TOOLS_CODEX = "not applicable (Codex agent files have no tools list)"


@dataclass(frozen=True)
class Version:
    sha256: str
    paths: tuple[str, ...]


@dataclass(frozen=True)
class Card:
    name: str
    platform: Platform
    description: str
    scope: str  # global, project, or global and project
    tools: str
    model: str
    versions: tuple[Version, ...]  # one per distinct file content


def _text(value: object) -> str:
    if isinstance(value, list | tuple):
        return ", ".join(str(v) for v in value)
    return str(value)


def build_card(copies: Sequence[Agent], user_folders: Sequence[str]) -> Card:
    """One card for the copies of one agent on one platform."""
    first = sorted(copies, key=lambda a: a.source_path)[0]
    users = [PurePath(u) for u in user_folders]
    kinds = {
        "global" if any(PurePath(a.source_path).is_relative_to(u) for u in users) else "project"
        for a in copies
    }
    by_hash: dict[str, list[str]] = defaultdict(list)
    for agent in sorted(copies, key=lambda a: a.source_path):
        by_hash[agent.content_hash].append(agent.source_path)
    tools = first.native.get("tools")
    model = first.native.get("model")
    return Card(
        first.name,
        first.platform,
        first.description,
        " and ".join(sorted(kinds)),
        _text(tools) if tools else (NO_TOOLS_CODEX if first.platform == "codex" else "not set"),
        _text(model) if model else "not set",
        tuple(Version(h, tuple(p)) for h, p in by_hash.items()),
    )


def other_platform(platform: Platform) -> Platform:
    return "codex" if platform == "claude" else "claude"


def translation_line(card: Card, plan: Plan | None, reason: str = "") -> str:
    """One line: does the other tool have this agent, or what `replicate` would do."""
    other = TOOL_NAMES[other_platform(card.platform)]
    if plan is None:
        why = printable(reason.splitlines()[0]).rstrip(":") if reason else "no plan"
        return f"cannot tell ({why}); `replicate` needs one source file"
    if plan.blocked:
        return f"cannot be translated yet: {printable(plan.blocked[0])}"
    target = printable(plan.target_path or "")
    if plan.action == "create":
        return f"no {other} version yet; replicate would create {target}"
    return f"a {other} version exists at {target}; replicate would update it"


def replicate_command(card: Card) -> str | None:
    """The command to run, or None when several copies make `replicate` ambiguous."""
    if sum(len(v.paths) for v in card.versions) > 1:
        return None
    return f"agentcellar replicate {shlex.quote(card.name)} --to {other_platform(card.platform)}"


NO_COMMAND = "none, there is more than one copy and `replicate` needs one source file"


def render_card(card: Card, translation: str) -> str:
    lines = [
        f"{printable(card.name)} ({TOOL_NAMES[card.platform]})",
        f"  What it does: {printable(card.description) or 'no description'}",
        f"  Scope: {card.scope}",
        f"  Tools: {printable(card.tools)}",
        f"  Model: {printable(card.model)}",
    ]
    total = sum(len(v.paths) for v in card.versions)
    if total > 1:
        lines.append(f"  {count_text(1, total)}")
    if len(card.versions) == 1:
        label = "1 file" if total == 1 else f"{total} identical files"
        lines.append(f"  Files ({label}):")
        lines += [f"    {printable(p)}" for p in card.versions[0].paths]
    else:
        lines.append(f"  Files ({total} files, {len(card.versions)} different versions):")
        for number, version in enumerate(card.versions, 1):
            count = len(version.paths)
            lines.append(
                f"    version {number} (sha256:{version.sha256[:12]}, "
                f"{count} identical {'file' if count == 1 else 'files'})"
            )
            lines += [f"      {printable(p)}" for p in version.paths]
    lines.append(f"  Translation: {translation}")
    lines.append(f"  Migrate to the other tool: {replicate_command(card) or NO_COMMAND}")
    if card.scope == "project":
        command = f"agentcellar promote {shlex.quote(card.name)}"
        lines.append(f"  Make it available everywhere in {TOOL_NAMES[card.platform]}: {command}")
    return "\n".join(lines) + "\n"
