"""The filesystem side of the locations model (ADR 0014, 0015). It only reads.

`load_sources` creates the AgentCellar home, so it is not called when the home does not exist:
`where` and `init --dry-run` must change nothing. The Codex `config.toml` is opened `rb` and
only `projects.<path>.trust_level` is used; nothing else from it is kept.
"""

import os
import tomllib
from collections.abc import Mapping
from pathlib import Path

from agentcellar.locations import (
    Kind,
    Locations,
    Trust,
    codex_target_trust,
    locate,
    personal_agents_folder,
    personal_home,
)
from agentcellar.models import Agent, Platform, Skipped
from agentcellar.sources import Source, load_sources, scan_source

CODEX_CONFIG = "config.toml"


def codex_config_path(user_home: Path, environ: Mapping[str, str]) -> Path:
    """`$CODEX_HOME/config.toml` when the variable is set and not empty, else `~/.codex`."""
    return Path(personal_home("codex", environ, str(user_home))[0]) / CODEX_CONFIG


class FsProbe:
    def __init__(self, registered: set[str], codex_config: Path | None = None) -> None:
        self._registered = registered
        self._codex_config = codex_config
        self._scans: dict[tuple[str, Platform], tuple[list[Agent], list[Skipped]]] = {}

    def resolve(self, path: str) -> str:
        try:
            return str(Path(path).resolve())
        except (OSError, RuntimeError):
            return path

    def kind(self, path: str) -> Kind:
        try:
            target = Path(path)
            return "dir" if target.is_dir() else "file" if target.exists() else "none"
        except OSError:
            return "none"

    def _scan(self, path: str, platform: Platform) -> tuple[list[Agent], list[Skipped]]:
        if (path, platform) not in self._scans:
            self._scans[(path, platform)] = scan_source(Source(path, platform))
        return self._scans[(path, platform)]

    def count(self, path: str, platform: Platform) -> int:
        return len(self._scan(path, platform)[0])

    def hidden(self, path: str) -> tuple[str, ...]:
        """The Codex files of a folder that Codex hides because a key is missing."""
        return tuple(
            f"{s.path}: {s.reason}"
            for s in self._scan(path, "codex")[1]
            if s.reason.startswith("missing required key")
        )

    def registered(self, path: str) -> bool:
        return path in self._registered

    def trust(self, root: str) -> Trust:
        """`trusted`, `not trusted` or `unknown`, from `projects.<root>.trust_level` (D5, D6)."""
        if self._codex_config is None:
            return "unknown"
        try:
            with open(self._codex_config, "rb") as handle:
                projects = tomllib.load(handle).get("projects", {})
        except FileNotFoundError:
            return "not trusted"
        except (OSError, ValueError, RecursionError):  # includes malformed TOML and bad UTF-8
            return "unknown"
        if not isinstance(projects, dict):
            return "unknown"
        wanted = {root.rstrip("/") or "/", self.resolve(root).rstrip("/") or "/"}
        for key, entry in projects.items():
            if (key.rstrip("/") or "/") not in wanted:
                continue
            if not isinstance(entry, dict):
                return "unknown"
            level = entry.get("trust_level")
            if level is not None and not isinstance(level, str):
                return "unknown"
            if level == "trusted":
                return "trusted"
        return "not trusted"


def default_target_folder(
    tool: Platform, user_home: Path, environ: Mapping[str, str] | None = None
) -> tuple[Path, str | None]:
    """The default replication folder of a tool and the variable that set it, if any."""
    env = os.environ if environ is None else environ
    folder, variable = personal_agents_folder(tool, env, str(user_home))
    return Path(folder), variable


def _probe(home: Path | None, user_home: Path, environ: Mapping[str, str]) -> FsProbe:
    sources = {s.path for s in load_sources(home)} if home is not None and home.exists() else set()
    return FsProbe(sources, codex_config_path(user_home, environ))


def read_locations(
    home: Path | None, user_home: Path, cwd: Path, environ: Mapping[str, str] | None = None
) -> Locations:
    """The places of both tools for this machine, this directory and these registered sources."""
    env = os.environ if environ is None else environ
    return locate(env, str(user_home), str(cwd), _probe(home, user_home, env))


def replication_trust(
    target: str, user_home: Path, environ: Mapping[str, str] | None = None
) -> Trust | None:
    """The trust state of a replication target folder, None when it is not a Codex project."""
    env = os.environ if environ is None else environ
    probe = FsProbe(set(), codex_config_path(user_home, env))
    return codex_target_trust(target, env, str(user_home), probe)
