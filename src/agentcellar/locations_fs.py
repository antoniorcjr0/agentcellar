"""The filesystem side of the locations model (ADR 0014). It only reads.

`load_sources` creates the AgentCellar home, so it is not called when the home does not exist:
`where` and `init --dry-run` must change nothing.
"""

import os
from collections.abc import Mapping
from pathlib import Path

from agentcellar.locations import Kind, Locations, locate
from agentcellar.models import Platform
from agentcellar.sources import Source, load_sources, scan_source


class FsProbe:
    def __init__(self, registered: set[str]) -> None:
        self._registered = registered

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

    def count(self, path: str, platform: Platform) -> int:
        return len(scan_source(Source(path, platform))[0])

    def registered(self, path: str) -> bool:
        return path in self._registered


def read_locations(
    home: Path | None, user_home: Path, cwd: Path, environ: Mapping[str, str] | None = None
) -> Locations:
    """The places of both tools for this machine, this directory and these registered sources."""
    sources = {s.path for s in load_sources(home)} if home is not None and home.exists() else set()
    env = os.environ if environ is None else environ
    return locate(env, str(user_home), str(cwd), FsProbe(sources))
