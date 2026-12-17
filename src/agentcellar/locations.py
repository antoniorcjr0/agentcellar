"""Where Claude Code and Codex look for agents (ADR 0014). Pure path rules.

The disk is reached only through a `Probe`, so the rules run against a fake in the tests and the
real one lives in `locations_fs.py`. Nothing here reads the environment or the current directory:
the caller passes them in.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import PurePath
from typing import Any, Literal, Protocol

from agentcellar.models import Platform
from agentcellar.replicate import printable

Kind = Literal["dir", "file", "none"]
Reason = Literal["user", "project", "ancestor", "env override"]

CLAUDE_VAR = "CLAUDE_CONFIG_DIR"
CODEX_VAR = "CODEX_HOME"
NOT_READ = ("managed settings", "--agents", "plugins")
NOT_READ_TEXT = "not read: " + ", ".join(NOT_READ)
CODEX_NOTE = (
    "whether Codex reads folders above the current directory or subfolders of an agents folder, "
    "and which copy wins, is not documented: those rules are shown as inferred"
)
TOOL_NAMES: dict[Platform, str] = {"claude": "Claude Code", "codex": "Codex"}


class Probe(Protocol):
    """What the rules need from the disk. `path` is always a string."""

    def resolve(self, path: str) -> str: ...

    def kind(self, path: str) -> Kind: ...

    def count(self, path: str, platform: Platform) -> int: ...

    def registered(self, path: str) -> bool: ...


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


@dataclass(frozen=True)
class Locations:
    env: tuple[tuple[str, str | None], ...]  # variable and its raw value, None when unset
    places: tuple[Place, ...]
    warnings: tuple[str, ...]


def _value(env: Mapping[str, str], name: str) -> str | None:
    """An empty variable counts as unset."""
    return env.get(name) or None


def _chain(cwd: str, probe: Probe) -> list[str]:
    """The current directory and its parents up to the repository root, or the directory alone."""
    folders = [PurePath(cwd), *PurePath(cwd).parents]
    for i, folder in enumerate(folders):
        if probe.kind(str(folder / ".git")) != "none":
            return [str(f) for f in folders[: i + 1]]
    return [cwd]


def _candidates(
    env: Mapping[str, str], home: str, cwd: str, probe: Probe
) -> list[tuple[Platform, str, Reason, bool]]:
    chain = _chain(cwd, probe)
    claude_var, codex_var = _value(env, CLAUDE_VAR), _value(env, CODEX_VAR)
    found: list[tuple[Platform, str, Reason, bool]] = []
    if claude_var:
        found.append(("claude", str(PurePath(claude_var) / "agents"), "env override", True))
    else:
        found.append(("claude", str(PurePath(home) / ".claude" / "agents"), "user", False))
    for i, folder in enumerate(chain):
        found.append(("claude", str(PurePath(folder) / ".claude" / "agents"), _project(i), False))
    if codex_var:
        found.append(("codex", str(PurePath(codex_var) / "agents"), "env override", False))
    else:
        found.append(("codex", str(PurePath(home) / ".codex" / "agents"), "user", False))
    found.append(("codex", str(PurePath(chain[0]) / ".codex" / "agents"), "project", False))
    for folder in chain[1:]:
        found.append(("codex", str(PurePath(folder) / ".codex" / "agents"), "ancestor", True))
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
    for tool, raw, reason, inferred in _candidates(env, home, cwd, probe):
        path = probe.resolve(raw)
        if path in seen:
            continue
        seen.add(path)
        kind = probe.kind(path)
        is_dir = kind == "dir"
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
                ("it is a file, not a folder",) if kind == "file" else (),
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


def label(reason: str, inferred: bool) -> str:
    where = "project, current directory" if reason == "project" else reason
    return f"({where})" + (" (inferred)" if inferred else "")


def _state(place: Place) -> str:
    if not place.exists:
        return "not found"
    if not place.is_dir:
        return "not a folder"
    agents = f"{place.count} agent" + ("" if place.count == 1 else "s")
    return f"{agents}, " + ("registered" if place.registered else "not registered")


def _variable_text(value: str | None) -> str:
    if value is None:
        return "not set"
    return printable(value) if value else "empty, treated as not set"


def where_text(locations: Locations) -> str:
    lines = ["Environment"]
    lines += [f"  {name}: {_variable_text(value)}" for name, value in locations.env]
    for tool, name in TOOL_NAMES.items():
        lines.append(name)
        for place in (p for p in locations.places if p.tool == tool):
            lines.append(
                f"  {printable(place.path)} {label(place.reason, place.inferred)}: {_state(place)}"
            )
            lines += [f"    warning: {w}" for w in place.warnings]
        if tool == "codex":
            lines.append(f"  note: {CODEX_NOTE}")
    if locations.warnings:
        lines.append("Warnings")
        lines += [f"  {printable(w)}" for w in locations.warnings]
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
                "warnings": list(p.warnings),
            }
            for p in locations.places
        ],
        "warnings": list(locations.warnings),
        "not_read": list(NOT_READ),
    }
