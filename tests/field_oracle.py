"""The fields of an agent file, read straight from its bytes and not through the product code."""

import tomllib
from typing import Any

import yaml


def _dotted(table: dict[str, Any], prefix: str = "") -> set[str]:
    found: set[str] = set()
    for key, value in table.items():
        if isinstance(value, dict) and value:
            found |= _dotted(value, f"{prefix}{key}.")
        else:
            found.add(f"{prefix}{key}")
    return found


def expected_fields(raw: bytes, platform: str) -> set[str]:
    if platform == "codex":
        return _dotted(tomllib.loads(raw.decode()))
    head = raw.decode().split("---\n", 2)[1]
    return {str(key) for key in yaml.safe_load(head)} | {"(body)"}
