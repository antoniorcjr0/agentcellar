"""Translate one agent to the other platform by reading the mapping tables.

Pure: bytes in the agent, bytes out. The rules are the rows of `mapping.py`; the only code
here is the named conditions a row can ask for, the two output formats and the text scan.
"""

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

import tomli_w
import yaml

from agentcellar.mapping import (
    BODY,
    CATCH_ALL,
    CLAUDE_TERMS,
    CLAUDE_TO_CODEX,
    CODEX_TERMS,
    CODEX_TO_CLAUDE,
    COMMON_EFFORT,
    Row,
)
from agentcellar.models import Agent, Platform

NAME_MAX_CLAUDE = 256
ALSO = "also:"
BLOCK_START = (
    "--- AgentCellar: tool restriction (enforced by instruction only, not by the platform) ---"
)
BLOCK_END = "--- end of AgentCellar tool restriction ---"
# Keys of the generated file, in the order they are written.
ORDER: dict[Platform, tuple[str, ...]] = {
    "claude": ("name", "description", "model", "effort"),
    "codex": ("name", "description", "model", "model_reasoning_effort", "developer_instructions"),
}


@dataclass(frozen=True)
class FieldRow:
    field: str
    action: str
    target: str  # "-" when nothing is generated
    status: str
    reason: str


@dataclass(frozen=True)
class Translation:
    output: bytes
    fields: tuple[FieldRow, ...]  # one per field of the source
    inferred: tuple[FieldRow, ...]  # reported only, nothing generated from them
    warnings: tuple[str, ...]  # instruction-text findings
    blocked: tuple[str, ...]  # reasons the plan cannot be written


def tables(to: Platform) -> tuple[Row, ...]:
    return CLAUDE_TO_CODEX if to == "codex" else CODEX_TO_CLAUDE


def claude_name_problem(name: str) -> str | None:
    if ":" in name or len(name) > NAME_MAX_CLAUDE:
        return f"Claude Code does not accept the name {name!r}: no ':' and at most 256 characters"
    return None


def tool_names(value: Any) -> list[str]:
    if isinstance(value, str):
        items = value.split(",")
    else:
        items = value if isinstance(value, list) else [value]
    return [str(item).strip() for item in items]


def tool_text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ", ".join(str(v) for v in tool_names(value))


def _common(value: Any, _aliases: Mapping[str, str]) -> bool:
    return isinstance(value, str) and value in COMMON_EFFORT


def _aliased(value: Any, aliases: Mapping[str, str]) -> bool:
    return isinstance(value, str) and value in aliases


def _name_ok(value: Any, _aliases: Mapping[str, str]) -> bool:
    return claude_name_problem(str(value)) is None


def _no_bash(value: Any, _aliases: Mapping[str, str]) -> bool:
    return not any(name.split("(")[0].strip() == "Bash" for name in tool_names(value))


CONDITIONS: dict[str, Callable[[Any, Mapping[str, str]], bool]] = {
    "": lambda value, aliases: True,
    "common-effort": _common,
    "other-effort": lambda value, aliases: not _common(value, aliases),
    "alias": _aliased,
    "no-alias": lambda value, aliases: not _aliased(value, aliases),
    "name-ok": _name_ok,
    "name-bad": lambda value, aliases: not _name_ok(value, aliases),
    ALSO + "no-bash": _no_bash,
}


def flatten(table: Mapping[str, Any], prefix: str = "") -> list[tuple[str, Any]]:
    """Dotted keys down to the values that are not tables. An array of tables is one field."""
    found: list[tuple[str, Any]] = []
    for key, value in table.items():
        if isinstance(value, dict) and value:
            found += flatten(value, f"{prefix}{key}.")
        else:
            found.append((f"{prefix}{key}", value))
    return found


def source_items(agent: Agent) -> list[tuple[str, Any]]:
    """Every field of the source file (D19), with the values the translation reads."""
    if agent.platform == "codex":
        items = flatten(agent.native)
    else:
        items = [(str(key), value) for key, value in agent.native.items()] + [
            (BODY, agent.instructions)
        ]
    texts = {"name": agent.name, "description": agent.description}  # as written, not as parsed
    return [(field, texts.get(field, value)) for field, value in items]


def _matches(row: Row, field: str) -> bool:
    if row.source_field == CATCH_ALL or row.source_field == field:
        return True
    base = row.source_field.removesuffix(".*")
    return row.source_field.endswith(".*") and (field == base or field.startswith(base + "."))


def select(table: tuple[Row, ...], field: str, value: Any, aliases: Mapping[str, str]) -> Row:
    for row in table:
        if (
            not row.when.startswith(ALSO)
            and _matches(row, field)
            and CONDITIONS[row.when](value, aliases)
        ):
            return row
    raise LookupError(f"the mapping table has no row for {field!r}")


def _field_row(field: str, row: Row) -> FieldRow:
    reason = f"{row.reason}; {row.how}" if row.how else row.reason
    return FieldRow(field, row.action, row.target_field or "-", row.status, reason)


def restriction_block(items: Mapping[str, Any]) -> str:
    lines = [BLOCK_START]
    if "tools" in items:
        lines.append(f"Use only these tools: {tool_text(items['tools'])}.")
    if "disallowedTools" in items:
        lines.append(f"Never use these tools: {tool_text(items['disallowedTools'])}.")
    return "\n".join([*lines, BLOCK_END]) + "\n"


def with_block(text: str, block: str) -> str:
    if not text:
        return block
    return text + ("\n" if text.endswith("\n") else "\n\n") + block


def scan_instructions(text: str, to: Platform) -> list[str]:
    """Warn about words that point at the other platform. The text is never edited."""
    terms, other = (CLAUDE_TERMS, "Claude Code") if to == "codex" else (CODEX_TERMS, "Codex")
    lines = text.splitlines()
    warnings = []
    for term in terms:
        before = r"(?<!\w)" if re.match(r"\w", term) else ""
        after = r"(?!\w)" if re.search(r"\w$", term) else ""
        pattern = re.compile(before + re.escape(term) + after)
        found = [str(n) for n, line in enumerate(lines, start=1) if pattern.search(line)]
        if found:
            warnings.append(
                f"the instructions mention {term!r} (a {other} term) on line {', '.join(found)}"
            )
    return warnings


def _claude_file(values: Mapping[str, str], body: str) -> bytes:
    head = yaml.safe_dump(dict(values), sort_keys=False, allow_unicode=True)
    return f"---\n{head}---\n{body}".encode()


def translate(agent: Agent, to: Platform, aliases: Mapping[str, str]) -> Translation:
    table = tables(to)
    items = source_items(agent)
    values = dict(items)
    fields: list[FieldRow] = []
    blocked: list[str] = []
    generated: dict[str, str] = {}
    restricted: dict[str, Any] = {}
    for field, value in items:
        row = select(table, field, value, aliases)
        fields.append(_field_row(field, row))
        if row.blocks:
            blocked.append(f"{field}: {row.reason}")
        if row.target_field is None:
            continue
        if row.action == "carried":
            generated[row.target_field] = value
        elif row.when == "alias":
            generated[row.target_field] = aliases[value]
        else:  # approximated into the instructions
            restricted[field] = value
    inferred = [
        _field_row(field, row)
        for row in table
        if row.when.startswith(ALSO)
        for field, value in items
        if field == row.source_field and CONDITIONS[row.when](value, aliases)
    ]
    body = generated.pop(BODY, "") if to == "claude" else ""
    instructions = generated.get("developer_instructions", "")
    if restricted:
        instructions = with_block(instructions, restriction_block(restricted))
    ordered = {key: generated[key] for key in ORDER[to] if key in generated}
    if to == "codex":
        ordered["developer_instructions"] = instructions
        # A TOML parser turns CRLF inside a multi-line string into LF, so a text with a CR
        # is written as a one-line string with escapes to keep the exact bytes.
        output = tomli_w.dumps(ordered, multiline_strings="\r" not in instructions).encode()
    else:
        output = _claude_file(ordered, body)
    text = str(values.get("developer_instructions" if agent.platform == "codex" else BODY, ""))
    return Translation(
        output, tuple(fields), tuple(inferred), tuple(scan_instructions(text, to)), tuple(blocked)
    )
