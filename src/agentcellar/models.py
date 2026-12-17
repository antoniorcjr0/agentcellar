"""The neutral agent model and the errors shared by the readers."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

Platform = Literal["claude", "codex"]
PLATFORMS: tuple[Platform, ...] = ("claude", "codex")
# (platform, name) of every agent in the cellar, mapped to "a source copy differs".
CellarState = Mapping[tuple[str, str], bool]
# The status text of a Codex rule that a run of the real Codex confirmed (ADR 0015 D1). It lives
# here, below `listing.py` and `locations.py`, so both can use it; `locations` re-exports it.
VERIFIED = "verified (Codex 0.171.0, 2026-12-17)"


class AgentParseError(Exception):
    """A file could not be read as an agent. The message is the human-readable reason."""


@dataclass(frozen=True)
class Agent:
    platform: Platform
    name: str
    description: str
    instructions: str
    source_path: str
    content_hash: str  # SHA-256 hex of the file bytes
    native: Mapping[str, Any]  # every field read from the file, as the parser returned it


@dataclass(frozen=True)
class Skipped:
    path: str
    reason: str
