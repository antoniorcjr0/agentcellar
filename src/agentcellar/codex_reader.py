"""Read a Codex agent: a TOML file. The `name` key is the identity, not the filename."""

import hashlib
import tomllib

from agentcellar.models import Agent, AgentParseError

_REQUIRED = ("name", "description", "developer_instructions")
# Codex hides a file that lacks a key, without any message (ADR 0015 D11).
HIDDEN_NOTES = {
    "developer_instructions": "Codex 0.171.0 hides this file without any message",
    "name": "Codex may hide it too (inferred)",
    "description": "Codex may hide it too (inferred)",
}


def read_codex_agent(data: bytes, path: str) -> Agent:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise AgentParseError(f"not valid UTF-8: {exc.reason}") from exc
    try:
        native = tomllib.loads(text.removeprefix("﻿"))
    except tomllib.TOMLDecodeError as exc:
        raise AgentParseError(f"invalid TOML: {exc}") from exc
    except RecursionError as exc:  # valid but hostile nesting; the parser is recursive
        raise AgentParseError("invalid TOML: too deeply nested") from exc
    for key in _REQUIRED:
        if key not in native:
            raise AgentParseError(f"missing required key '{key}' ({HIDDEN_NOTES[key]})")
        if not isinstance(native[key], str):
            raise AgentParseError(f"required key '{key}' must be a string")
    return Agent(
        platform="codex",
        name=native["name"],
        description=native["description"],
        instructions=native["developer_instructions"],
        source_path=path,
        content_hash=hashlib.sha256(data).hexdigest(),
        native=native,
    )
