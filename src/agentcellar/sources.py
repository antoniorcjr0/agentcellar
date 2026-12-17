"""Registered sources: the configuration file in the AgentCellar home and the folder scan.

Source folders are only ever read. The only thing written here is the configuration file.
"""

import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from agentcellar.claude_reader import read_claude_agent
from agentcellar.codex_reader import read_codex_agent
from agentcellar.models import PLATFORMS, Agent, AgentParseError, Platform, Skipped

CONFIG_NAME = "sources.json"
MISSING_FOLDER_REASON = "source folder not found"

# One entry per platform: the file extension it uses and the reader for it.
READERS: dict[Platform, tuple[str, Callable[[bytes, str], Agent]]] = {
    "claude": (".md", read_claude_agent),
    "codex": (".toml", read_codex_agent),
}


class SourceError(Exception):
    """A user-facing problem with a source or the configuration."""


@dataclass(frozen=True)
class Source:
    path: str
    platform: Platform


def agentcellar_home() -> Path:
    override = os.environ.get("AGENTCELLAR_HOME")
    return Path(override) if override else Path.home() / ".agentcellar"


def normalize(path: str | Path) -> Path:
    return Path(path).expanduser().resolve()


def load_sources(home: Path) -> list[Source]:
    """Create the home if needed and read the configuration. A corrupt file is never replaced."""
    home.mkdir(parents=True, exist_ok=True)
    config = home / CONFIG_NAME
    if not config.exists():
        return []
    try:
        entries = json.loads(config.read_text(encoding="utf-8"))["sources"]
        sources = [Source(str(e["path"]), e["platform"]) for e in entries]
        if any(s.platform not in PLATFORMS for s in sources):
            raise ValueError("unknown platform")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise SourceError(f"cannot read the configuration file {config}: {exc}") from exc
    return sources


def _save(home: Path, sources: list[Source]) -> None:
    entries = [{"path": s.path, "platform": s.platform} for s in sources]
    text = json.dumps({"sources": entries}, indent=2, ensure_ascii=False) + "\n"
    (home / CONFIG_NAME).write_text(text, encoding="utf-8")


def detect_platform(directory: Path) -> Platform:
    found = [
        platform
        for platform, (suffix, _) in READERS.items()
        if any(p.suffix == suffix and p.is_file() for p in directory.iterdir())
    ]
    if not found:
        raise SourceError(
            f"{directory} has no .md or .toml files, so its platform cannot be detected: "
            "pass --platform"
        )
    if len(found) > 1:
        raise SourceError(
            f"{directory} holds both .md and .toml files: add them separately or pass --platform"
        )
    return found[0]


def add_source(home: Path, path: str, platform: Platform | None) -> Source:
    sources = load_sources(home)
    directory = normalize(path)
    if not directory.exists():
        raise SourceError(f"{directory} does not exist")
    if not directory.is_dir():
        raise SourceError(f"{directory} is not a directory")
    if any(s.path == str(directory) for s in sources):
        raise SourceError(f"{directory} is already registered")
    source = Source(str(directory), platform or detect_platform(directory))
    _save(home, [*sources, source])
    return source


def remove_source(home: Path, path: str) -> None:
    sources = load_sources(home)
    target = str(normalize(path))
    kept = [s for s in sources if s.path != target]
    if len(kept) == len(sources):
        raise SourceError(f"{target} is not a registered source")
    _save(home, kept)


@dataclass(frozen=True)
class Loaded:
    nothing_registered: bool  # true before the filters are applied
    agents: list[Agent]
    skipped: list[Skipped]
    claude_sources: tuple[str, ...] = ()  # the registered Claude folders that were read


def load_agents(home: Path, platform: Platform | None = None, source: str | None = None) -> Loaded:
    """Read the agents of the registered sources, limited by platform or by one source path."""
    sources = load_sources(home)
    nothing_registered = not sources
    if source is not None:
        wanted = str(normalize(source))
        sources = [s for s in sources if s.path == wanted]
        if not sources:
            raise SourceError(f"{wanted} is not a registered source")
    if platform is not None:
        sources = [s for s in sources if s.platform == platform]
    agents: list[Agent] = []
    skipped: list[Skipped] = []
    for entry in sources:
        found, bad = scan_source(entry)
        agents += found
        skipped += bad
    claude = tuple(s.path for s in sources if s.platform == "claude")
    return Loaded(nothing_registered, agents, skipped, claude)


MAX_DEPTH = 32  # ADR 0014 D6: deeper subtrees are skipped with a reason


def _inside(target: Path, root: Path) -> bool:
    return target == root or root in target.parents


def _claude_files(root: Path, skipped: list[Skipped]) -> list[Path]:
    """The `.md` files below `root`, recursively. A link is followed only when its target stays
    inside `root`; loops, outside links and a tree deeper than MAX_DEPTH become skip records."""
    real_root = root.resolve()
    seen = {real_root}
    files: list[Path] = []
    pending = [(root, 0)]
    while pending:
        folder, depth = pending.pop()
        try:
            entries = sorted(folder.iterdir())
        except OSError as exc:
            skipped.append(Skipped(str(folder), f"cannot read the folder: {exc.strerror or exc}"))
            continue
        for entry in entries:
            try:
                target = entry.resolve()
            except (OSError, RuntimeError):
                skipped.append(Skipped(str(entry), "loop"))
                continue
            if entry.is_symlink() and not _inside(target, real_root):
                skipped.append(Skipped(str(entry), "outside the folder"))
            elif entry.is_dir():
                if target in seen:
                    skipped.append(Skipped(str(entry), "already read"))
                elif depth + 1 > MAX_DEPTH:
                    skipped.append(Skipped(str(entry), "too deep"))
                else:
                    seen.add(target)
                    pending.append((entry, depth + 1))
            elif entry.suffix == ".md" and entry.is_file():
                files.append(entry)
    return sorted(files, key=lambda p: p.relative_to(root).as_posix())


def scan_source(source: Source) -> tuple[list[Agent], list[Skipped]]:
    """Read the agent files of one source. Bad files become skip records.

    A Claude folder is read recursively, like Claude Code does. A Codex folder is read at its top
    level only: the Codex documentation does not say, so that rule is inferred (ADR 0014).
    """
    suffix, reader = READERS[source.platform]
    directory = Path(source.path)
    if not directory.is_dir():
        return [], [Skipped(source.path, MISSING_FOLDER_REASON)]
    agents: list[Agent] = []
    skipped: list[Skipped] = []
    try:
        if source.platform == "claude":
            files = _claude_files(directory, skipped)
        else:
            files = sorted(p for p in directory.iterdir() if p.suffix == suffix and p.is_file())
    except OSError as exc:
        return [], [Skipped(source.path, f"cannot read the folder: {exc.strerror or exc}")]
    for file in files:
        try:
            agents.append(reader(file.read_bytes(), str(file)))
        except AgentParseError as exc:
            skipped.append(Skipped(str(file), str(exc)))
        except OSError as exc:
            skipped.append(Skipped(str(file), f"cannot read the file: {exc.strerror or exc}"))
    return agents, skipped
