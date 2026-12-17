"""The cellar: the agents the owner adopted, with a numbered, immutable version per change.

Pure domain logic. Storage is reached only through `CellarStore`; the files backend is
`cellar_files.py`. The identity of an agent is (platform, name).
"""

import hashlib
import re
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, Protocol, cast

from agentcellar.claude_reader import read_claude_agent
from agentcellar.codex_reader import read_codex_agent
from agentcellar.models import PLATFORMS, Agent, AgentParseError, CellarState, Platform, Skipped

Reason = Literal["adopt", "edit", "restore"]
REASONS: tuple[Reason, ...] = ("adopt", "edit", "restore")
SLUG_LENGTH = 64
# The same two platforms as `sources.READERS`, which is a backend and so not imported here.
READ_AGENT: dict[Platform, Callable[[bytes, str], Agent]] = {
    "claude": read_claude_agent,
    "codex": read_codex_agent,
}


class CellarError(Exception):
    """A user-facing problem with the cellar."""


class DamagedRecord(CellarError):
    """A version record of one agent cannot be read. It disables that agent only."""

    def __init__(self, path: str, reason: object):
        super().__init__(f"cannot read the version record {path}: {reason}")
        self.path = path
        self.reason = str(reason)


def check_platform(value: object) -> Platform:
    """The one validation point: nothing but a known platform may become part of a path."""
    if value not in PLATFORMS:
        raise CellarError(f"platform must be one of: {', '.join(PLATFORMS)}")
    return cast(Platform, value)


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def cellar_key(name: str) -> str:
    """Name used in file names: a readable slug and the hash of the exact name."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:SLUG_LENGTH] or "agent"
    return f"{slug}--{sha256_hex(name.encode('utf-8', 'surrogatepass'))}"


@dataclass(frozen=True)
class Version:
    version: int
    platform: Platform
    name: str
    timestamp: str
    sha256: str
    reason: Reason
    origin: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "platform": self.platform,
            "name": self.name,
            "timestamp": self.timestamp,
            "sha256": self.sha256,
            "reason": self.reason,
            "origin": self.origin,
        }

    @classmethod
    def from_dict(cls, data: object) -> "Version":
        invalid = CellarError("a version record is not valid")
        if not isinstance(data, dict):
            raise invalid
        try:
            version, name, timestamp = data["version"], data["name"], data["timestamp"]
            digest, reason, origin = data["sha256"], data["reason"], data["origin"]
        except KeyError as exc:
            raise invalid from exc
        if (
            not isinstance(version, int)
            or isinstance(version, bool)
            or not all(isinstance(v, str) for v in (name, timestamp, digest))
            or reason not in REASONS
            or not (origin is None or isinstance(origin, str))
        ):
            raise invalid
        return cls(
            version, check_platform(data.get("platform")), name, timestamp, digest, reason, origin
        )


class CellarStore(Protocol):
    """What the core needs from storage. Every method takes a platform and a `cellar_key`."""

    def slots(self) -> list[tuple[Platform, str]]: ...

    def versions(self, platform: Platform, key: str) -> list[Version]:
        """Committed versions, oldest first."""
        ...

    def read_version(self, platform: Platform, key: str, number: int) -> bytes: ...

    def read_current(self, platform: Platform, key: str) -> bytes | None: ...

    def current_path(self, platform: Platform, key: str) -> str: ...

    def write_version(
        self, key: str, version: Version, data: bytes, replace_current: bool
    ) -> None: ...


def record(
    store: CellarStore,
    platform: Platform,
    name: str,
    data: bytes,
    reason: Reason,
    origin: str | None,
) -> Version:
    """Make `data` the next version. An `edit` record leaves the current file alone."""
    platform = check_platform(platform)
    key = cellar_key(name)
    existing = store.versions(platform, key)
    number = existing[-1].version + 1 if existing else 1
    version = Version(number, platform, name, utc_now(), sha256_hex(data), reason, origin)
    store.write_version(key, version, data, replace_current=reason != "edit")
    return version


@dataclass(frozen=True)
class AdoptResult:
    version: Version
    created: bool  # false when the cellar already held these exact bytes
    path: str


def adopt(store: CellarStore, agent: Agent, data: bytes) -> AdoptResult:
    platform = check_platform(agent.platform)
    if sha256_hex(data) != agent.content_hash:
        raise CellarError(f"{agent.source_path} changed while it was read: run the command again")
    key = cellar_key(agent.name)
    path = store.current_path(platform, key)
    versions = store.versions(platform, key)
    if versions:
        if versions[-1].sha256 == agent.content_hash:
            return AdoptResult(versions[-1], False, path)
        raise CellarError(
            f"{platform} {agent.name!r} is already in the cellar with different content: "
            "run `agentcellar status` to compare it with the source"
        )
    if store.read_current(platform, key) is not None:
        raise CellarError(f"{path} exists and is not part of the cellar history: not replacing it")
    return AdoptResult(
        record(store, platform, agent.name, data, "adopt", agent.source_path), True, path
    )


@dataclass(frozen=True)
class Located:
    platform: Platform
    key: str
    versions: list[Version]  # oldest first, never empty

    @property
    def name(self) -> str:
        return self.versions[-1].name


def locate(store: CellarStore, name: str, platform: str | None = None) -> Located:
    if platform is not None:
        check_platform(platform)
    key = cellar_key(name)
    found = [
        Located(p, key, versions)
        for p in PLATFORMS
        if platform in (None, p) and (versions := store.versions(p, key))
    ]
    if not found:
        where = f" on {platform}" if platform else ""
        raise CellarError(f"no agent named {name!r} in the cellar{where}")
    if len(found) > 1:
        names = ", ".join(f.platform for f in found)
        raise CellarError(f"{name!r} is in the cellar on: {names}. Pass --platform")
    return found[0]


def parse_version(text: str) -> int:
    match = re.fullmatch(r"v?(\d+)", text)
    if not match:
        raise CellarError(f"{text!r} is not a version: use a number such as 2 or v2")
    return int(match.group(1))


def restore(
    store: CellarStore, name: str, number: int, platform: str | None = None
) -> Version | None:
    """Record the bytes of version `number` as a new version. None when they are current."""
    found = locate(store, name, platform)
    if not any(v.version == number for v in found.versions):
        raise CellarError(f"{found.platform} {name!r} has no version {number}")
    try:
        data = store.read_version(found.platform, found.key, number)
    except OSError as exc:
        raise CellarError(f"cannot read the bytes of version {number}: {exc}") from exc
    if store.read_current(found.platform, found.key) == data:
        return None
    return record(store, found.platform, found.name, data, "restore", None)


@dataclass(frozen=True)
class Detection:
    recorded: tuple[Version, ...]  # the new `edit` versions
    missing: tuple[Version, ...]  # latest version of each agent whose cellar file is gone
    damaged: tuple[str, ...] = ()  # what is wrong with each agent whose records cannot be read


def detect_edits(store: CellarStore) -> Detection:
    recorded: list[Version] = []
    missing: list[Version] = []
    damaged: list[str] = []
    for platform, key in store.slots():
        try:
            versions = store.versions(platform, key)
        except DamagedRecord as exc:
            damaged.append(str(exc))
            continue
        if not versions:
            continue
        latest = versions[-1]
        current = store.read_current(platform, key)
        if current is None:
            missing.append(latest)
        elif sha256_hex(current) != latest.sha256:
            recorded.append(record(store, platform, latest.name, current, "edit", None))
    return Detection(tuple(recorded), tuple(missing), tuple(damaged))


@dataclass(frozen=True)
class CellarEntry:
    platform: Platform
    name: str  # the identity, from the latest record; the key when the records are damaged
    path: str  # the cellar file; the damaged record when `damaged`
    version: int  # latest committed version
    sha256: str  # of the cellar file now, or of the latest version when the file is gone
    agent: Agent | None  # None when the file cannot be used
    problem: str | None
    key: str = ""
    damaged: bool = False  # a version record cannot be read: only this agent is disabled


def read_cellar(store: CellarStore) -> list[CellarEntry]:
    entries: list[CellarEntry] = []
    for platform, key in store.slots():
        try:
            versions = store.versions(platform, key)
        except DamagedRecord as exc:
            entries.append(
                CellarEntry(
                    platform,
                    key,
                    exc.path,
                    0,
                    "",
                    None,
                    f"cannot read the version record: {exc.reason}",
                    key,
                    True,
                )
            )
            continue
        if not versions:
            continue
        latest = versions[-1]
        path = store.current_path(platform, key)
        data = store.read_current(platform, key)
        if data is None:
            missing = "the cellar file is missing: use restore"
            entries.append(
                CellarEntry(
                    platform, latest.name, path, latest.version, latest.sha256, None, missing, key
                )
            )
            continue
        agent: Agent | None = None
        problem: str | None = None
        try:
            agent = READ_AGENT[platform](data, path)
            if agent.name != latest.name:
                problem = f"the name in the file is {agent.name!r}, not {latest.name!r}"
                agent = None
        except AgentParseError as exc:
            problem = str(exc)
        entries.append(
            CellarEntry(
                platform, latest.name, path, latest.version, sha256_hex(data), agent, problem, key
            )
        )
    return sorted(entries, key=lambda e: (e.platform, e.name))


def _by_identity(agents: Iterable[Agent]) -> defaultdict[tuple[str, str], list[Agent]]:
    grouped: defaultdict[tuple[str, str], list[Agent]] = defaultdict(list)
    for agent in agents:
        grouped[(agent.platform, agent.name)].append(agent)
    return grouped


@dataclass(frozen=True)
class Resolution:
    agents: list[Agent]
    state: CellarState
    skipped: list[Skipped]


def resolve(
    sources: Iterable[Agent],
    cellar: Iterable[CellarEntry],
    platform: str | None = None,
    only_found_in_sources: bool = False,
) -> Resolution:
    """The cellar copy replaces every source copy with the same (platform, name).

    `platform` limits the cellar entries like it limits the sources. With
    `only_found_in_sources`, only the cellared agents that the given sources also hold are kept.
    """
    sources = list(sources)
    found = _by_identity(sources)
    entries = [e for e in cellar if platform in (None, e.platform)]
    if only_found_in_sources:
        held = {(a.platform, cellar_key(a.name)) for a in sources}
        entries = [
            e
            for e in entries
            if ((e.platform, e.key) in held if e.damaged else (e.platform, e.name) in found)
        ]
    broken = [e for e in entries if e.damaged]
    damaged = {(e.platform, e.key) for e in broken}
    entries = [e for e in entries if not e.damaged]
    found = _by_identity(a for a in sources if (a.platform, cellar_key(a.name)) not in damaged)
    cellared = {(e.platform, e.name) for e in entries}
    agents = [e.agent for e in entries if e.agent is not None]
    agents += [a for pair, copies in found.items() if pair not in cellared for a in copies]
    state: dict[tuple[str, str], bool] = {
        (e.platform, e.name): any(
            a.content_hash != e.sha256 for a in found.get((e.platform, e.name), [])
        )
        for e in entries
    }
    skipped = [Skipped(e.path, e.problem) for e in (*entries, *broken) if e.problem]
    return Resolution(agents, state, skipped)


@dataclass(frozen=True)
class StatusRow:
    platform: Platform
    name: str
    version: int
    state: str  # missing, same or differs
    differing: tuple[str, ...]  # paths of the source copies that differ
    copies: tuple[str, ...] = ()  # paths of every source copy


@dataclass(frozen=True)
class Status:
    rows: tuple[StatusRow, ...]
    not_in_cellar: tuple[Agent, ...]


def build_status(cellar: list[CellarEntry], sources: Iterable[Agent]) -> Status:
    damaged = {(e.platform, e.key) for e in cellar if e.damaged}
    found = _by_identity(a for a in sources if (a.platform, cellar_key(a.name)) not in damaged)
    rows = []
    for entry in cellar:
        if entry.damaged:
            rows.append(StatusRow(entry.platform, entry.name, 0, f"damaged: {entry.path}", ()))
            continue
        copies = found.get((entry.platform, entry.name), [])
        differing = tuple(sorted(a.source_path for a in copies if a.content_hash != entry.sha256))
        state = "missing" if not copies else "differs" if differing else "same"
        rows.append(
            StatusRow(
                entry.platform,
                entry.name,
                entry.version,
                state,
                differing,
                tuple(sorted(a.source_path for a in copies)),
            )
        )
    cellared = {(e.platform, e.name) for e in cellar}
    others = sorted(
        (a for pair, copies in found.items() if pair not in cellared for a in copies),
        key=lambda a: (a.platform, a.name, a.source_path),
    )
    return Status(tuple(rows), tuple(others))
