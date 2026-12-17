"""The plan to replicate one agent to the other platform. Pure: every input is passed in.

A plan says what would be written and what would be lost, and carries a fingerprint so that
applying it can tell whether the cellar or the target changed since it was shown. The files
are read and written by `replica_files.py`. See docs/decisions/0010.
"""

import hashlib
import json
import re
import shlex
import unicodedata
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePath
from typing import Any

from agentcellar.cellar import CellarError
from agentcellar.find import Candidate, QueryError, find
from agentcellar.models import PLATFORMS, Agent, Platform
from agentcellar.translate import FieldRow, Translation, translate

SAFE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")
EXTENSIONS: dict[Platform, str] = {"claude": ".md", "codex": ".toml"}
SIMILAR_LIMIT = 3
COLUMNS = ("FIELD", "ACTION", "TARGET", "REASON")


class ReplicationError(CellarError):
    """A user-facing problem that stops a replication before any plan or write."""


@dataclass(frozen=True)
class Request:
    name: str
    to: Platform
    platform: Platform  # where the agent comes from
    target_dir: str | None = None  # None: the tool's user folder
    promote: bool = False  # `promote`: only the user folder, same platform copies the bytes


@dataclass(frozen=True)
class ManifestEntry:
    path: str
    sha256: str
    source_platform: str
    source_name: str
    cellar_version: int
    plan_id: str
    time: str

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass(frozen=True)
class Probe:
    """What is at a target path now, and what the manifest says about it."""

    exists: bool  # true for a symlink too, even a dangling one
    regular: bool
    sha256: str | None
    manifest_sha256: str | None


@dataclass(frozen=True)
class PlanInputs:
    request: Request
    agent: Agent  # the copy that is translated
    in_cellar: bool  # false: the plan adopts it first
    aliases: Mapping[str, str]
    target_folder: str
    target_agents: Sequence[Agent]
    target_warnings: Sequence[str]
    missing_dirs: Sequence[str]  # folders to create, outermost first
    folder_problem: str | None
    probe: Callable[[str], Probe]  # called only for a name that is safe to write
    adopt_files: Sequence[str] = ()  # what the adopt step creates in the cellar; () when in_cellar
    manifest_path: str = ""
    manifest_exists: bool = False
    original: bytes = b""  # the agent file as it is; read only for a same-platform promote
    project: Agent | None = None  # promote: the registered copy, when the cellar copy is promoted


@dataclass(frozen=True)
class Plan:
    request: Request
    source_path: str
    source_sha256: str
    in_cellar: bool
    steps: tuple[str, ...]
    fields: tuple[FieldRow, ...]
    inferred: tuple[FieldRow, ...]
    warnings: tuple[str, ...]
    candidates: tuple[Candidate, ...]
    target_path: str | None
    action: str | None  # create or update; None when blocked
    missing_dirs: tuple[str, ...]
    blocked: tuple[str, ...]
    output: bytes
    files: tuple[tuple[str, str], ...]  # (create or update, path) in the order apply writes them
    unchanged: bool = False  # promote only: the target already holds these bytes

    def canonical(self) -> dict[str, Any]:
        promote = {"promote": True} if self.request.promote else {}
        return {
            "request": {"name": self.request.name, "to": self.request.to, **promote},
            "platform": self.request.platform,
            "source_path": self.source_path,
            "source_sha256": self.source_sha256,
            "in_cellar": self.in_cellar,
            "steps": list(self.steps),
            "fields": [list(vars(f).values()) for f in self.fields],
            "inferred": [list(vars(f).values()) for f in self.inferred],
            "warnings": list(self.warnings),
            "candidates": [c.to_dict() for c in self.candidates],
            "target_path": self.target_path,
            "action": self.action,
            "missing_dirs": list(self.missing_dirs),
            "files": [list(f) for f in self.files],
            "blocked": list(self.blocked),
            "output_sha256": hashlib.sha256(self.output).hexdigest(),
            "unchanged": self.unchanged,
        }

    @property
    def fingerprint(self) -> str:
        text = json.dumps(self.canonical(), sort_keys=True)
        return hashlib.sha256(text.encode("ascii")).hexdigest()


def normalize_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-")


def source_platform(to: str, platform: str | None) -> Platform:
    if to not in PLATFORMS:
        raise ReplicationError(f"--to must be one of: {', '.join(PLATFORMS)}")
    if platform is not None and platform not in PLATFORMS:
        raise ReplicationError(f"platform must be one of: {', '.join(PLATFORMS)}")
    if platform == to:
        raise ReplicationError(f"the agent already is a {to} agent: choose the other platform")
    return next(p for p in PLATFORMS if p != to) if platform is None else platform  # type: ignore[return-value]


def unsafe_name(name: str) -> str | None:
    if SAFE_NAME.fullmatch(name):
        return None
    return (
        f"the name {printable(name)!r} cannot be written as a file name: it must start with a "
        "letter or digit and use only letters, digits, '_' and '-' (at most 128 characters)"
    )


def printable(text: str) -> str:
    """Agent text is untrusted: a control character must not add a line or drive the terminal."""
    return "".join(" " if unicodedata.category(c) == "Cc" else c for c in text)


def target_state(probe: Probe) -> str:
    if not probe.exists:
        return "absent"
    if not probe.regular:
        return "not-a-file"
    if probe.manifest_sha256 is None:
        return "foreign"
    return "own" if probe.sha256 == probe.manifest_sha256 else "edited"


def _quoted(path: str) -> str:
    return shlex.quote(printable(path))


def _conflict(path: str, source: str, same_platform: bool, why: str) -> str:
    """A promote conflict: how to see the difference and what to do. Never a merge."""
    show = f"diff -u {_quoted(source)} {_quoted(path)}" if same_platform else f"cat {_quoted(path)}"
    return (
        f"{path} {why} and is not touched. See the difference: {show}. Rename the agent (its "
        "name and its file) in the project and promote again, or remove that file yourself."
    )


def _in_folder(agent: Agent, folder: str, platform: Platform) -> bool:
    """Claude reads the subfolders of its user folder (ADR 0014); Codex is compared flat."""
    path = PurePath(agent.source_path)
    return PurePath(folder) in path.parents if platform == "claude" else str(path.parent) == folder


def promote_notes(request: Request) -> list[str]:
    notes = ["the project copy stays where it is: promote does not move or delete it"]
    if request.to == "claude":
        notes.append(
            "inside its own project a Claude project agent still wins over the user copy; the "
            "user copy applies everywhere else (verified, Claude Code docs, 2026-12-17)"
        )
    return notes


def build_plan(inputs: PlanInputs) -> Plan:
    request, agent = inputs.request, inputs.agent
    promote = request.promote
    same_platform = promote and request.platform == request.to
    if same_platform:
        translation = Translation(inputs.original, (), (), (), ())
    else:
        translation = translate(agent, request.to, inputs.aliases)
    digest = hashlib.sha256(translation.output).hexdigest()
    blocked = list(translation.blocked)
    warnings = promote_notes(request) if promote else []
    warnings += translation.warnings
    problem = unsafe_name(request.name)
    project = inputs.project
    shown = project.source_path if project else agent.source_path
    if project and project.content_hash != agent.content_hash:
        blocked.append(
            f"{project.source_path} differs from the cellar copy, which is what would be "
            "promoted: run `agentcellar adopt` first, then promote again"
        )
    # A user folder is only compared with what is in it: the project copy is the source.
    pool = [a for a in inputs.target_agents if _in_folder(a, inputs.target_folder, request.to)]
    pool = pool if promote else list(inputs.target_agents)
    path = action = None
    unchanged = False
    if problem is None:
        path = str(PurePath(inputs.target_folder) / (request.name + EXTENSIONS[request.to]))
        probe = inputs.probe(path)
        state = target_state(probe)
        twin = any(a.content_hash == digest for a in pool)
        if promote and probe.sha256 == digest:
            unchanged = True
        elif state in ("foreign", "edited") and promote:
            why = (
                "already exists with different content"
                if state == "foreign"
                else ("was created by AgentCellar and edited since")
            )
            blocked.append(_conflict(path, shown, same_platform, why))
        elif promote and twin and state in ("absent", "own"):
            unchanged = True  # the same bytes under another file name
        elif state == "foreign":
            blocked.append(f"{path} exists and was not created by AgentCellar: it is not touched")
        elif state == "edited":
            blocked.append(f"{path} was created by AgentCellar and edited since: it is not touched")
        elif state == "not-a-file":
            blocked.append(f"{path} exists and is not a regular file: it is not touched")
        else:
            action = "create" if state == "absent" else "update"
    elif not blocked:  # the Claude name rule has its own message
        blocked.append(problem)
    if inputs.folder_problem:
        blocked.append(inputs.folder_problem)
    wanted = normalize_name(agent.name)
    others = [a for a in pool if not (action == "update" and a.source_path == path)]
    for a in others:
        if not (wanted and normalize_name(a.name) == wanted) or unchanged:
            continue
        if promote and a.source_path == path:  # already reported with the file itself
            continue
        if promote:
            blocked.append(_conflict(a.source_path, shown, same_platform, "holds the same name"))
        else:
            blocked.append(
                f"an agent named {printable(a.name)!r} already exists on {request.to}: "
                f"{printable(a.source_path)}"
            )
    unchanged = unchanged and not blocked
    try:
        candidates = find(others, f"{agent.name} {agent.description}", SIMILAR_LIMIT).candidates
    except QueryError:  # a name and a description that are both blank
        candidates = ()
    steps: list[str] = []
    files: list[tuple[str, str]] = []
    if not blocked and not unchanged:
        if not inputs.in_cellar:
            steps.append(
                f"adopt {agent.platform} {printable(agent.name)!r} from "
                f"{printable(agent.source_path)} into the cellar"
            )
        steps += [f"create directory {d}" for d in inputs.missing_dirs]
        steps.append(f"{action} {path}")
        files = [("create", p) for p in inputs.adopt_files]
        files += [("create", d) for d in inputs.missing_dirs]
        files.append((str(action), str(path)))
        files.append(("update" if inputs.manifest_exists else "create", inputs.manifest_path))
    writes = not blocked and not unchanged
    return Plan(
        request,
        agent.source_path,
        agent.content_hash,
        inputs.in_cellar,
        tuple(steps),
        translation.fields,
        translation.inferred,
        tuple(warnings) + tuple(inputs.target_warnings),
        () if unchanged else candidates,
        path,
        action if writes else None,
        tuple(inputs.missing_dirs) if writes else (),
        tuple(blocked),
        translation.output,
        tuple(files),
        unchanged,
    )


def _table(rows: Sequence[tuple[str, ...]]) -> list[str]:
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    lines = ("  ".join(c.ljust(w) for c, w in zip(row, widths, strict=True)) for row in rows)
    return ["  " + line.rstrip() for line in lines]


def render(plan: Plan) -> str:
    request = plan.request
    where = "the cellar copy" if plan.in_cellar else "a registered source, adopted first"
    verb = "promote" if request.promote else "replicate"
    lines = [
        f"{verb} {request.platform} {printable(request.name)!r} to {request.to}",
        f"source: {printable(plan.source_path)} ({where})",
    ]
    if request.promote and plan.target_path:
        lines.append(f"target: {printable(plan.target_path)} (the {request.to} user folder)")
    if plan.unchanged:
        lines.append("nothing to do: the user folder already holds this content")
    if plan.steps:
        lines += ["", "steps:"] + [f"  {n}. {s}" for n, s in enumerate(plan.steps, start=1)]
    same_platform = request.promote and request.platform == request.to
    rows = [COLUMNS] + [
        (
            printable(f.field),
            f.action,
            f.target,
            f.reason if f.status == "verified" else f"inferred: {f.reason}",
        )
        for f in plan.fields
    ]
    if same_platform:
        lines += ["", "fields: none, the file is copied as it is"]
    else:
        lines += ["", "fields:"] + _table(rows)
    if plan.inferred:
        lines += ["", "reported, not generated (inferred, not verified):"]
        lines += [f"  {f.field} -> {f.target}: {f.reason}" for f in plan.inferred]
    if plan.warnings:
        lines += ["", "warnings:"] + [f"  {printable(w)}" for w in plan.warnings]
    if plan.candidates:
        lines += ["", f"similar agents on {request.to} (the score only orders candidates):"]
        lines += _table(
            [("RANK", "SCORE", "PLATFORM", "PATH")]
            + [
                (str(c.rank), f"{c.score:.4f}", request.to, printable(", ".join(c.source_paths)))
                for c in plan.candidates
            ]
        )
    if plan.files:
        lines += ["", "files:"] + [f"  {how} {printable(path)}" for how, path in plan.files]
    if plan.blocked:
        lines += ["", "blocked, nothing will be written:"] + [
            f"  {printable(b)}" for b in plan.blocked
        ]
    return "\n".join(lines) + "\n"


def unpaired(
    agents: Iterable[Agent], manifest: Sequence[ManifestEntry], exists: Callable[[str], bool]
) -> list[tuple[Platform, str]]:
    """(platform, name) of the agents that exist on one platform only (D26)."""
    agents = list(agents)
    names = {p: {normalize_name(a.name) for a in agents if a.platform == p} for p in PLATFORMS}
    # A copy with the extension of its own platform (promote) is not a pair on the other one.
    suffixes: dict[str, str] = {p: EXTENSIONS[p] for p in PLATFORMS}
    pairs = [e for e in manifest if PurePath(e.path).suffix != suffixes.get(e.source_platform)]
    linked = {(e.source_platform, e.source_name) for e in pairs if exists(e.path)}
    created = {e.path for e in pairs}
    result: set[tuple[Platform, str]] = set()
    for agent in agents:
        other = next(p for p in PLATFORMS if p != agent.platform)
        normalized = normalize_name(agent.name)
        paired = (
            (normalized and normalized in names[other])
            or (agent.platform, agent.name) in linked
            or agent.source_path in created
        )
        if not paired:
            result.add((agent.platform, agent.name))
    return sorted(result)
