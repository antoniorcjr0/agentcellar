"""The files side of replication: the manifest, the plan store, the alias file, the target folder.

Gathers what `replicate.build_plan` needs, and writes a plan after the owner approved it.
Nothing is written to a path the tool did not create. See docs/decisions/0010.
"""

import json
import os
import re
import stat
import tempfile
import tomllib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from agentcellar.cellar import (
    CellarEntry,
    adopt,
    cellar_key,
    check_platform,
    read_cellar,
    sha256_hex,
    utc_now,
)
from agentcellar.cellar_files import TEMP_PREFIX, TEMP_SUFFIX, CellarFiles, atomic_write
from agentcellar.locations import PLAN_TRUST_NOTE, trust_warning
from agentcellar.locations_fs import default_target_folder, replication_trust
from agentcellar.models import PLATFORMS, Agent, Platform
from agentcellar.replicate import (
    ManifestEntry,
    Plan,
    PlanInputs,
    Probe,
    ReplicationError,
    Request,
    build_plan,
)
from agentcellar.sources import Source, load_agents, scan_source

MANIFEST_NAME = "manifest.json"
ALIASES_NAME = "model-aliases.toml"
PLANS_DIR = "plans"
PLAN_ID = re.compile(r"[0-9a-f]{32}")
PLAN_LIFETIME = timedelta(minutes=15)
ALIAS_TABLES = {"codex": "to_codex", "claude": "to_claude"}
CHANGED = "the cellar or the target changed since the plan was made; make a new plan"


def read_manifest(home: Path) -> list[ManifestEntry]:
    """A missing manifest is empty. An unreadable or invalid one is an error: nothing is written."""
    path = home / MANIFEST_NAME
    if not path.exists():
        return []
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
        return [
            ManifestEntry(
                str(e["path"]),
                str(e["sha256"]),
                str(e["source_platform"]),
                str(e["source_name"]),
                int(e["cellar_version"]),
                str(e["plan_id"]),
                str(e["time"]),
            )
            for e in document["files"]
        ]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ReplicationError(f"cannot read the manifest {path}: {exc}") from exc


def write_manifest(home: Path, entries: list[ManifestEntry]) -> None:
    text = json.dumps({"files": [e.to_dict() for e in entries]}, indent=2) + "\n"
    atomic_write(home / MANIFEST_NAME, text.encode("utf-8"))


def read_aliases(home: Path, to: Platform) -> dict[str, str]:
    """The owner's model aliases for this direction. See `model-aliases.toml` in the README."""
    path = home / ALIASES_NAME
    if not path.exists():
        return {}
    try:
        document = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:  # includes bad UTF-8 and bad TOML
        raise ReplicationError(f"cannot read the alias file {path}: {exc}") from exc
    tables = set(ALIAS_TABLES.values())
    if not set(document) <= tables:
        raise ReplicationError(f"{path}: only the tables {', '.join(sorted(tables))} are allowed")
    wanted = document.get(ALIAS_TABLES[to], {})
    for table in document.values():
        for key, value in table.items():
            ok = all(isinstance(t, str) and t.strip() and "\n" not in t for t in (key, value))
            if not ok:
                raise ReplicationError(
                    f"{path}: names and values must be non-empty single-line text"
                )
    return {str(k): str(v) for k, v in wanted.items()}


def target_folder(request: Request) -> tuple[Path, str | None]:
    """The folder the file goes to, with symlinks resolved so the manifest paths are stable, and
    the environment variable that chose it (None for `--target-dir` or the default)."""
    if request.target_dir is not None:
        return Path(os.path.realpath(Path(request.target_dir).expanduser())), None
    folder, variable = default_target_folder(request.to, Path.home())
    return Path(os.path.realpath(folder)), variable


def _missing_dirs(folder: Path) -> tuple[list[str], str | None]:
    missing: list[str] = []
    for path in (folder, *folder.parents):
        if path.exists():
            problem = None if path.is_dir() else f"{path} exists and is not a folder"
            return list(reversed(missing)), problem
        missing.append(str(path))
    return list(reversed(missing)), None


def _cellar_agent(entries: list[CellarEntry], request: Request) -> tuple[Agent, int] | None:
    key = cellar_key(request.name)
    for entry in entries:
        if (entry.platform, entry.key) != (request.platform, key):
            continue
        if entry.damaged or entry.agent is None:
            raise ReplicationError(f"{entry.path}: {entry.problem}")
        if entry.name == request.name:
            return entry.agent, entry.version
    return None


def _source_agent(home: Path, request: Request) -> Agent:
    matches = [a for a in load_agents(home, request.platform).agents if a.name == request.name]
    if not matches:
        raise ReplicationError(
            f"no {request.platform} agent named {request.name!r} in the cellar or the "
            "registered sources"
        )
    if len(matches) > 1:
        listed = "\n".join(f"  {a.source_path}" for a in sorted(matches, key=_path_of))
        raise ReplicationError(f"{request.name!r} matches more than one agent:\n{listed}")
    return matches[0]


def _path_of(agent: Agent) -> str:
    return agent.source_path


def _holds(home: Path, store: CellarFiles, name: str, platform: Platform) -> bool:
    if any(e.platform == platform and e.name == name for e in read_cellar(store)):
        return True
    return any(a.name == name for a in load_agents(home, platform).agents)


def replicate_target(home: Path, store: CellarFiles, name: str, platform: str | None) -> Platform:
    """`--to` for `replicate` when it is not given: the other platform of the agent."""
    if platform is not None:
        return "codex" if check_platform(platform) == "claude" else "claude"
    found = [p for p in PLATFORMS if _holds(home, store, name, p)]
    if not found:
        raise ReplicationError(f"no agent named {name!r} in the cellar or the registered sources")
    if len(found) > 1:
        raise ReplicationError(f"{name!r} exists on both platforms: pass --to claude or --to codex")
    return "codex" if found[0] == "claude" else "claude"


def promote_request(
    home: Path, store: CellarFiles, name: str, to: str | None, platform: str | None
) -> Request:
    """The request of `promote`: the user folder, the agent's own platform unless `--to` says."""
    target = check_platform(to) if to is not None else None
    source = check_platform(platform) if platform is not None else None
    if source is None:
        found = [p for p in PLATFORMS if _holds(home, store, name, p)]
        if len(found) > 1 and target is not None:
            found = [p for p in found if p != target]
        if not found:
            raise ReplicationError(
                f"no agent named {name!r} in the cellar or the registered sources"
            )
        if len(found) > 1:
            raise ReplicationError(f"{name!r} exists on both platforms: pass --platform")
        source = found[0]
    return Request(name, target or source, source, None, True)


def _target_agents(
    home: Path, store: CellarFiles, request: Request, folder: Path
) -> tuple[list[Agent], list[str]]:
    loaded = load_agents(home, request.to)
    own, skipped = scan_source(Source(str(folder), request.to)) if folder.is_dir() else ([], [])
    agents = {a.source_path: a for a in [*loaded.agents, *own]}
    for entry in read_cellar(store):
        if entry.platform == request.to and entry.agent is not None:
            agents.setdefault(entry.agent.source_path, entry.agent)
    # A missing registered folder is not a target agent problem; unreadable files are.
    warnings = [f"{s.path}: {s.reason}" for s in [*loaded.skipped, *skipped]]
    return list(agents.values()), sorted(set(warnings))


@dataclass(frozen=True)
class Gathered:
    inputs: PlanInputs
    cellar_version: int | None  # None: the agent is not in the cellar yet


def gather(home: Path, store: CellarFiles, request: Request) -> Gathered:
    """Everything a plan needs, read now. Raises `ReplicationError` when there is no source."""
    entries = read_cellar(store)
    found = _cellar_agent(entries, request)
    agent, version = found if found else (_source_agent(home, request), None)
    folder, variable = target_folder(request)
    missing, problem = _missing_dirs(folder)
    manifest = {e.path: e.sha256 for e in read_manifest(home)}
    agents, warnings = _target_agents(home, store, request, folder)
    trust = replication_trust(str(folder), Path.home()) if request.to == "codex" else None
    if variable:
        warnings = [*warnings, f"note: the target folder comes from {variable}"]
    if notice := trust_warning(trust):
        warnings = [*warnings, notice, PLAN_TRUST_NOTE]  # shown before the confirmation (ADR 0015)

    def probe(path: str) -> Probe:
        try:
            mode = os.lstat(path).st_mode
        except FileNotFoundError:
            return Probe(False, False, None, None)
        regular = stat.S_ISREG(mode)
        digest = sha256_hex(Path(path).read_bytes()) if regular else None
        return Probe(True, regular, digest, manifest.get(path))

    adopt = [] if found else store.adopt_paths(request.platform, cellar_key(agent.name))
    original = _original(agent) if request.promote and request.platform == request.to else b""
    project = _registered_copy(home, request, agent) if request.promote and found else None
    manifest_path = home / MANIFEST_NAME
    inputs = PlanInputs(
        request, agent, found is not None, read_aliases(home, request.to), str(folder),
        agents, warnings, missing, problem, probe,
        adopt, str(manifest_path), manifest_path.exists(), original, project,
    )  # fmt: skip
    return Gathered(inputs, version)


def _registered_copy(home: Path, request: Request, cellar: Agent) -> Agent | None:
    """The registered file of the promoted agent; one that differs from the cellar copy wins."""
    matches = [a for a in load_agents(home, request.platform).agents if a.name == request.name]
    matches.sort(key=lambda a: (a.content_hash == cellar.content_hash, a.source_path))
    return matches[0] if matches else None


def _original(agent: Agent) -> bytes:
    try:
        data = Path(agent.source_path).read_bytes()
    except OSError as exc:
        raise ReplicationError(f"cannot read {agent.source_path}: {exc}") from exc
    if sha256_hex(data) != agent.content_hash:
        raise ReplicationError(f"{agent.source_path} changed while it was read: run it again")
    return data


def make_plan(home: Path, store: CellarFiles, request: Request) -> Plan:
    return build_plan(gather(home, store, request).inputs)


def _write_file(path: str, data: bytes, update: bool, expected: str | None) -> None:
    """Temporary file next to the target, then `os.link` (create) or `os.replace` (update)."""
    folder = os.path.dirname(path)
    descriptor, temporary = tempfile.mkstemp(dir=folder, prefix=TEMP_PREFIX, suffix=TEMP_SUFFIX)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if not update:
            try:
                os.link(temporary, path)
            except FileExistsError as exc:
                raise ReplicationError(CHANGED) from exc
            except OSError as exc:
                raise ReplicationError(f"cannot create {path}: {exc}") from exc
        else:
            current = Path(path)
            if current.is_symlink() or sha256_hex(current.read_bytes()) != expected:
                raise ReplicationError(CHANGED)
            os.replace(temporary, path)
    finally:
        if os.path.lexists(temporary):
            os.unlink(temporary)


def apply_plan(
    home: Path, store: CellarFiles, request: Request, fingerprint: str, plan_id: str
) -> Plan:
    """Under the cellar lock: plan again, compare, then write. Raises when anything differs."""
    gathered = gather(home, store, request)
    plan = build_plan(gathered.inputs)
    if plan.fingerprint != fingerprint:
        raise ReplicationError(CHANGED)
    if plan.blocked or plan.target_path is None:
        raise ReplicationError("the plan is blocked: " + "; ".join(plan.blocked))
    if plan.unchanged:
        return plan
    manifest = read_manifest(home)  # an invalid manifest stops everything before any write
    version = gathered.cellar_version
    if not gathered.inputs.in_cellar:
        agent = gathered.inputs.agent
        version = adopt(store, agent, Path(agent.source_path).read_bytes()).version.version
    for folder in plan.missing_dirs:
        os.mkdir(folder)
    expected = gathered.inputs.probe(plan.target_path).manifest_sha256
    _write_file(plan.target_path, plan.output, plan.action == "update", expected)
    agent = gathered.inputs.agent
    entry = ManifestEntry(
        plan.target_path,
        sha256_hex(plan.output),
        agent.platform,
        agent.name,
        version or 0,
        plan_id,
        utc_now(),
    )
    write_manifest(home, [e for e in manifest if e.path != entry.path] + [entry])
    return plan


# -- the MCP plan store -------------------------------------------------------------------


def save_plan(home: Path, plan_id: str, request: Request, plan: Plan, text: str) -> None:
    document = {
        "id": plan_id,
        "created": utc_now(),
        "fingerprint": plan.fingerprint,
        "request": {"name": request.name, "to": request.to, "platform": request.platform},
        "text": text,
    }
    atomic_write(home / PLANS_DIR / f"{plan_id}.json", json.dumps(document).encode("utf-8"))


def load_plan(home: Path, plan_id: str) -> tuple[Request, str]:
    """The request and the fingerprint of a stored plan that may still be applied."""
    if not PLAN_ID.fullmatch(plan_id):  # before the id touches a path
        raise ReplicationError("plan_id must be the 32-character id returned by plan_replication")
    path = home / PLANS_DIR / f"{plan_id}.json"
    try:
        document: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        created = datetime.strptime(document["created"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        request = Request(
            str(document["request"]["name"]),
            document["request"]["to"],
            document["request"]["platform"],
        )
        fingerprint = str(document["fingerprint"])
    except FileNotFoundError as exc:
        raise ReplicationError(f"unknown plan_id {plan_id}: make a new plan") from exc
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ReplicationError(f"cannot read the plan {path}: {exc}") from exc
    if datetime.now(UTC) - created > PLAN_LIFETIME:
        raise ReplicationError("the plan expired (more than 15 minutes old): make a new plan")
    if any(e.plan_id == plan_id for e in read_manifest(home)):
        raise ReplicationError("the plan was already applied")
    return request, fingerprint
