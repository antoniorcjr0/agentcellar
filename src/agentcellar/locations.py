"""Where Claude Code and Codex look for agents (ADR 0014, amended by 0015). Pure path rules.

The disk is reached only through a `Probe`, so the rules run against a fake in the tests and the
real one lives in `locations_fs.py`. Nothing here reads the environment or the current directory:
the caller passes them in.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import PurePath
from typing import Any, Literal, Protocol

from agentcellar.listing import count_text
from agentcellar.models import VERIFIED, Platform
from agentcellar.replicate import printable

Kind = Literal["dir", "file", "none"]
Trust = Literal["trusted", "not trusted", "unknown"]
Reason = Literal["user", "project", "ancestor", "env override"]

CLAUDE_VAR = "CLAUDE_CONFIG_DIR"
CODEX_VAR = "CODEX_HOME"
TOOL_FOLDERS: dict[Platform, str] = {"claude": ".claude", "codex": ".codex"}
NOT_READ = ("managed settings", "--agents", "plugins")
NOT_READ_TEXT = "not read: " + ", ".join(NOT_READ)
CODEX_NOTE = (
    f"{VERIFIED}: project folders are read recursively and from the repository root down; a "
    "project agent beats a personal one; the name field is the identity. Inferred: a root "
    "without .git, subfolders of the personal folder, the order among nested folders, trust "
    "set on a parent folder"
)
TRUST_WARNING = (
    "Codex ignores the agents in this folder until the project is trusted. To trust it, run "
    "codex in the project and accept the prompt, or run codex exec --trust. AgentCellar does "
    "not change the Codex configuration."
)
TRUST_UNREADABLE = "Trust could not be read."
PLAN_TRUST_NOTE = (
    "the file will be written, but Codex will not see it until the project is trusted."
)
TOOL_NAMES: dict[Platform, str] = {"claude": "Claude Code", "codex": "Codex"}


class Probe(Protocol):
    """What the rules need from the disk. `path` is always a string."""

    def resolve(self, path: str) -> str: ...

    def kind(self, path: str) -> Kind: ...

    def count(self, path: str, platform: Platform) -> int: ...

    def registered(self, path: str) -> bool: ...

    def trust(self, root: str) -> Trust: ...

    def hidden(self, path: str) -> tuple[str, ...]: ...


@dataclass(frozen=True)
class Place:
    tool: Platform
    path: str  # resolved
    reason: Reason
    inferred: bool
    exists: bool
    is_dir: bool
    count: int
    registered: bool
    warnings: tuple[str, ...] = ()
    trust: Trust | None = None  # Codex project folders only; the personal folder has none


@dataclass(frozen=True)
class Locations:
    env: tuple[tuple[str, str | None], ...]  # variable and its raw value, None when unset
    places: tuple[Place, ...]
    warnings: tuple[str, ...]


def _value(env: Mapping[str, str], name: str) -> str | None:
    """An empty variable counts as unset."""
    return env.get(name) or None


def personal_home(tool: Platform, env: Mapping[str, str], home: str) -> tuple[str, str | None]:
    """The tool's personal folder and the variable that chose it, None for the default."""
    variable, default = (CLAUDE_VAR, ".claude") if tool == "claude" else (CODEX_VAR, ".codex")
    chosen = _value(env, variable)
    if chosen:
        return str(PurePath(chosen)), variable
    return str(PurePath(home) / default), None


def personal_agents_folder(
    tool: Platform, env: Mapping[str, str], home: str
) -> tuple[str, str | None]:
    """Where a replicated agent goes by default, and the variable behind it (for the plan)."""
    folder, variable = personal_home(tool, env, home)
    return str(PurePath(folder) / "agents"), variable


def _chain(cwd: str, probe: Probe) -> tuple[list[str], bool]:
    """The current directory and its parents up to the repository root, or the directory alone.
    The flag says whether a repository root was found."""
    folders = [PurePath(cwd), *PurePath(cwd).parents]
    for i, folder in enumerate(folders):
        if probe.kind(str(folder / ".git")) != "none":
            return [str(f) for f in folders[: i + 1]], True
    return [cwd], False


def _candidates(
    env: Mapping[str, str], home: str, chain: list[str], has_repo: bool
) -> list[tuple[Platform, str, Reason, bool]]:
    found: list[tuple[Platform, str, Reason, bool]] = []
    folder, variable = personal_agents_folder("claude", env, home)
    found.append(("claude", folder, "env override" if variable else "user", variable is not None))
    for i, folder in enumerate(chain):
        found.append(("claude", str(PurePath(folder) / ".claude" / "agents"), _project(i), False))
    folder, variable = personal_agents_folder("codex", env, home)
    found.append(("codex", folder, "env override" if variable else "user", False))
    found.append(("codex", str(PurePath(chain[0]) / ".codex" / "agents"), "project", not has_repo))
    for folder in chain[1:]:
        found.append(("codex", str(PurePath(folder) / ".codex" / "agents"), "ancestor", False))
    return found


def _project(index: int) -> Reason:
    return "project" if index == 0 else "ancestor"


def _two_homes(env: Mapping[str, str], home: str, probe: Probe) -> list[str]:
    warnings: list[str] = []
    for variable, default, tool in (
        (CLAUDE_VAR, ".claude", "Claude Code"),
        (CODEX_VAR, ".codex", "Codex"),
    ):
        chosen = _value(env, variable)
        other = str(PurePath(home) / default)
        if chosen and probe.kind(other) != "none" and probe.resolve(chosen) != probe.resolve(other):
            warnings.append(
                f"two {tool} homes: {variable} is set to {chosen} and {other} also exists. "
                f"Only {chosen}/agents is looked at here; {other} is not read"
            )
    return warnings


def locate(env: Mapping[str, str], home: str, cwd: str, probe: Probe) -> Locations:
    """Every place each tool looks at, in a fixed order, from the given environment."""
    places: list[Place] = []
    seen: set[str] = set()
    chain, has_repo = _chain(cwd, probe)
    trust = probe.trust(chain[-1])
    # The default personal folder is never a project folder, even when a variable moved the
    # personal one elsewhere and the current directory is the home folder (POC-11 F1).
    home_folders = {
        tool: probe.resolve(
            str(PurePath(home) / (".claude" if tool == "claude" else ".codex") / "agents")
        )
        for tool in TOOL_NAMES
    }
    for tool, raw, reason, inferred in _candidates(env, home, chain, has_repo):
        path = probe.resolve(raw)
        if path in seen or (reason in ("project", "ancestor") and path == home_folders[tool]):
            continue
        seen.add(path)
        kind = probe.kind(path)
        is_dir = kind == "dir"
        warnings: tuple[str, ...] = ("it is a file, not a folder",) if kind == "file" else ()
        if tool == "codex" and is_dir:
            warnings += probe.hidden(path)
        places.append(
            Place(
                tool,
                path,
                reason,
                inferred,
                kind != "none",
                is_dir,
                probe.count(path, tool) if is_dir else 0,
                is_dir and probe.registered(path),
                warnings,
                trust if tool == "codex" and reason in ("project", "ancestor") else None,
            )
        )
    shown = tuple((name, env.get(name)) for name in (CLAUDE_VAR, CODEX_VAR))
    return Locations(shown, tuple(places), tuple(_two_homes(env, home, probe)))


def claude_order(locations: Locations) -> tuple[str, ...]:
    """The Claude folders that exist, in the order Claude Code prefers them: the project folders
    from the nearest outwards, then the user folder."""
    folders = [p for p in locations.places if p.tool == "claude" and p.is_dir]
    projects = [p.path for p in folders if p.reason in ("project", "ancestor")]
    user = [p.path for p in folders if p.reason in ("user", "env override")]
    return tuple(projects + user)


def codex_order(locations: Locations) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The Codex folders that exist: the project folders from the nearest outwards, and the
    personal folder."""
    folders = [p for p in locations.places if p.tool == "codex" and p.is_dir]
    projects = tuple(p.path for p in folders if p.reason in ("project", "ancestor"))
    return projects, tuple(p.path for p in folders if p.reason in ("user", "env override"))


def trust_warning(trust: Trust | None) -> str | None:
    """The one warning of ADR 0015 D8, or None when nothing needs saying."""
    if trust == "not trusted":
        return TRUST_WARNING
    if trust == "unknown":
        return f"{TRUST_UNREADABLE} {TRUST_WARNING}"
    return None


def trust_notice(locations: Locations) -> str | None:
    """Shown once per run when a Codex project folder holds agents Codex would ignore."""
    for place in locations.places:
        if place.tool == "codex" and place.is_dir and place.count and place.trust:
            return trust_warning(place.trust)
    return None


def codex_target_trust(
    target: str, env: Mapping[str, str], home: str, probe: Probe
) -> Trust | None:
    """The trust state of a replication target, or None when it is not a Codex project folder."""
    path = PurePath(target)
    if path.parts[-2:] != (".codex", "agents"):
        return None
    personal, _ = personal_agents_folder("codex", env, home)
    default_home = str(PurePath(home) / ".codex" / "agents")
    if probe.resolve(target) in (probe.resolve(personal), probe.resolve(default_home)):
        return None
    chain, _ = _chain(str(path.parent.parent), probe)
    return probe.trust(chain[-1])


def label(reason: str, inferred: bool) -> str:
    where = "project, current directory" if reason == "project" else reason
    return f"({where})" + (" (inferred)" if inferred else "")


def _state(place: Place) -> str:
    if not place.exists:
        return "not found"
    if not place.is_dir:
        return "not a folder"
    text = f"{count_text(place.count, place.count)}, " + (
        "registered" if place.registered else "not registered"
    )
    return text + (f", trust: {place.trust}" if place.trust else "")


def _variable_text(value: str | None) -> str:
    if value is None:
        return "not set"
    return printable(value) if value else "empty, treated as not set"


def _abbreviated(path: str, locations: Locations) -> str:
    """A path under a folder chosen by a variable, which `Environment` printed in full, reads
    `$VARIABLE/rest` (ADR 0028)."""
    for name, value in locations.env:
        if value and PurePath(path).is_relative_to(value):
            rest = PurePath(path).relative_to(value)
            return f"${name}" + (f"/{rest}" if str(rest) != "." else "")
    return path


def _abbreviated_text(text: str, locations: Locations) -> str:
    """A path below a variable's folder inside a warning reads `$VARIABLE/rest` (ADR 0031)."""
    for name, value in locations.env:
        if value:
            text = re.sub(re.escape(value.rstrip("/")) + r"(?![\w.-])", f"${name}", text)
    return text


def where_text(locations: Locations) -> str:
    lines = ["Environment"]
    lines += [f"  {name}: {_variable_text(value)}" for name, value in locations.env]
    for tool, name in TOOL_NAMES.items():
        lines.append(name)
        for place in (p for p in locations.places if p.tool == tool):
            lines.append(
                f"  {printable(_abbreviated(place.path, locations))} "
                f"{label(place.reason, place.inferred)}: {_state(place)}"
            )
            lines += [
                f"    warning: {_abbreviated_text(printable(w), locations)}" for w in place.warnings
            ]
        if tool == "codex":
            if notice := trust_notice(locations):
                lines.append(f"  warning: {notice}")
            lines.append(f"  note: {CODEX_NOTE}")
    if locations.warnings:
        lines.append("Warnings")
        lines += [f"  {_abbreviated_text(printable(w), locations)}" for w in locations.warnings]
    lines.append(NOT_READ_TEXT)
    return "\n".join(lines) + "\n"


def where_data(locations: Locations) -> dict[str, Any]:
    return {
        "env": dict(locations.env),
        "places": [
            {
                "tool": p.tool,
                "path": p.path,
                "reason": p.reason,
                "inferred": p.inferred,
                "exists": p.exists,
                "is_dir": p.is_dir,
                "count": p.count,
                "registered": p.registered,
                "trust": p.trust,
                "warnings": list(p.warnings),
            }
            for p in locations.places
        ],
        "warnings": list(locations.warnings),
        "not_read": list(NOT_READ),
    }
