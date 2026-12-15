"""Read a Claude Code agent: a Markdown file with YAML frontmatter."""

import hashlib
from typing import Any

import yaml

from agentcellar.models import Agent, AgentParseError

_FENCE = "---"
_REQUIRED = ("name", "description")


def _split_frontmatter(text: str) -> tuple[str, str]:
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].rstrip("\r\n") != _FENCE:
        raise AgentParseError("no frontmatter: the file does not start with '---'")
    for index in range(1, len(lines)):
        if lines[index].rstrip("\r\n") == _FENCE:
            return "".join(lines[1:index]), "".join(lines[index + 1 :])
    raise AgentParseError("unclosed frontmatter: no closing '---' line")


def _original_text(frontmatter: str, key: str) -> str:
    """Text of a scalar as written in the file, for values YAML 1.1 turns into non-strings.

    Composing builds a node tree and no Python objects, so tags stay inert.
    """
    root = yaml.compose(frontmatter, Loader=yaml.SafeLoader)
    found: yaml.Node | None = None
    if isinstance(root, yaml.MappingNode):
        for key_node, value_node in root.value:
            if isinstance(key_node, yaml.ScalarNode) and key_node.value == key:
                found = value_node
    if not isinstance(found, yaml.ScalarNode):
        raise AgentParseError(f"'{key}' must be a text value")
    return str(found.value)


def read_claude_agent(data: bytes, path: str) -> Agent:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise AgentParseError(f"not valid UTF-8: {exc.reason}") from exc
    text = text.removeprefix("﻿")
    frontmatter, body = _split_frontmatter(text)
    try:
        native: Any = yaml.safe_load(frontmatter)
    except RecursionError as exc:  # the parser is recursive
        raise AgentParseError("invalid YAML frontmatter: too deeply nested") from exc
    except Exception as exc:  # PyYAML raises YAMLError, but also ValueError and others on odd input
        problem = getattr(exc, "problem", None) or str(exc)
        raise AgentParseError(f"invalid YAML frontmatter: {problem}") from exc
    if native is None:
        raise AgentParseError("empty frontmatter")
    if not isinstance(native, dict):
        raise AgentParseError("frontmatter is not a mapping of keys to values")

    values: dict[str, str] = {}
    for key in _REQUIRED:
        value = native.get(key)
        if value is None:
            raise AgentParseError(f"missing required key '{key}'")
        values[key] = value if isinstance(value, str) else _original_text(frontmatter, key)
    return Agent(
        platform="claude",
        name=values["name"],
        description=values["description"],
        instructions=body,
        source_path=path,
        content_hash=hashlib.sha256(data).hexdigest(),
        native=native,
    )
