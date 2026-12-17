"""The mapping tables between Claude Code and Codex agent files, and the scan term lists.

Data only. `translate.py` reads the rows; it holds no field rule that is not a row here.
A `verified` row cites the official page it was checked against and the date. An `inferred`
row is only reported: nothing is generated from it. See docs/decisions/0010.
"""

from dataclasses import dataclass
from typing import Literal

Action = Literal["carried", "approximated", "stored only", "dropped"]
Status = Literal["verified", "inferred"]

CLAUDE_PAGE = "https://code.claude.com/docs/en/sub-agents"
CODEX_PAGE = "https://developers.openai.com/codex/subagents"
CHECKED = "2026-12-15"
LAB = "lab test, Codex 0.171.0, 2026-12-17"  # a run of the real Codex (ADR 0015 D12)
LAB_CHECKED = "2026-12-17"
COMMON_EFFORT = ("low", "medium", "high", "xhigh", "max")
BODY = "(body)"
CATCH_ALL = "*"


@dataclass(frozen=True)
class Row:
    source_field: str  # a field, `prefix.*`, or `*` for any other field
    target_field: str | None
    action: Action
    status: Status
    reason: str
    how: str = ""  # for `approximated`: what the approximation is
    source: str | None = None  # URL of the page a `verified` row was checked against
    checked: str | None = None
    when: str = ""  # a named condition on the value; empty means always
    blocks: bool = False  # the plan cannot be written


def _verified(
    page: str,
    source_field: str,
    target_field: str | None,
    action: Action,
    reason: str,
    how: str = "",
    when: str = "",
    blocks: bool = False,
    checked: str = CHECKED,
) -> Row:
    return Row(
        source_field, target_field, action, "verified", reason, how, page, checked, when, blocks
    )


def _inferred(
    source_field: str, target_field: str | None, action: Action, reason: str, when: str = ""
) -> Row:
    return Row(source_field, target_field, action, "inferred", reason, when=when)


_NO_CODEX = "Codex has no equivalent setting"
_NO_OVERRIDE = "Codex agent files cannot override this setting of the session"
_STORED_FOR_CODEX = (
    "skills",
    "hooks",
    "memory",
    "background",
    "isolation",
    "maxTurns",
    "color",
    "initialPrompt",
)

CLAUDE_TO_CODEX: tuple[Row, ...] = (
    _verified(
        LAB,
        source_field="name",
        target_field="name",
        action="carried",
        reason="same meaning",
        checked=LAB_CHECKED,
    ),
    _verified(
        CODEX_PAGE,
        source_field="description",
        target_field="description",
        action="carried",
        reason="same meaning",
    ),
    _verified(
        CODEX_PAGE,
        source_field=BODY,
        target_field="developer_instructions",
        action="carried",
        reason="the Markdown body is the system prompt; copied unchanged",
    ),
    _verified(
        CODEX_PAGE,
        source_field="effort",
        target_field="model_reasoning_effort",
        action="carried",
        when="common-effort",
        reason="the value is in the set both platforms accept",
    ),
    _verified(
        CODEX_PAGE,
        source_field="effort",
        target_field=None,
        action="stored only",
        when="other-effort",
        reason="the value is not in the set both platforms accept",
    ),
    _verified(
        CODEX_PAGE,
        source_field="model",
        target_field="model",
        action="approximated",
        when="alias",
        how="mapped with the owner alias file",
        reason="model ids differ between platforms; the alias is the owner's choice",
    ),
    _verified(
        CODEX_PAGE,
        source_field="model",
        target_field=None,
        action="stored only",
        when="no-alias",
        reason="model ids differ between platforms; the agent inherits the session model",
    ),
    _verified(
        LAB,
        source_field="tools",
        target_field="developer_instructions",
        action="approximated",
        how="appended as an instruction block, enforced by instruction only, not by the platform",
        reason="Codex has no tool allowlist",
        checked=LAB_CHECKED,
    ),
    _verified(
        CODEX_PAGE,
        source_field="disallowedTools",
        target_field="developer_instructions",
        action="approximated",
        how="appended as an instruction block, enforced by instruction only, not by the platform",
        reason="Codex has no tool denylist",
    ),
    _inferred(
        source_field="tools",
        target_field="features.shell_tool",
        action="stored only",
        when="also:no-bash",
        reason="the list has no Bash; Codex may map this to features.shell_tool = false, "
        "which is not verified, so it is not generated",
    ),
    _verified(
        CODEX_PAGE,
        source_field="permissionMode",
        target_field=None,
        action="stored only",
        reason=_NO_OVERRIDE,
    ),
    _verified(
        CODEX_PAGE,
        source_field="mcpServers",
        target_field=None,
        action="stored only",
        reason=_NO_OVERRIDE,
    ),
    *(
        _verified(
            CODEX_PAGE,
            source_field=field,
            target_field=None,
            action="stored only",
            reason=_NO_CODEX,
        )
        for field in _STORED_FOR_CODEX
    ),
    _inferred(
        source_field=CATCH_ALL,
        target_field=None,
        action="stored only",
        reason="unknown field: no verified equivalent in Codex",
    ),
)

CODEX_TO_CLAUDE: tuple[Row, ...] = (
    _verified(
        CLAUDE_PAGE,
        source_field="name",
        target_field="name",
        action="carried",
        when="name-ok",
        reason="same meaning",
    ),
    _verified(
        CLAUDE_PAGE,
        source_field="name",
        target_field=None,
        action="stored only",
        when="name-bad",
        blocks=True,
        reason="Claude Code does not accept a name with ':' or longer than 256 characters",
    ),
    _verified(
        CLAUDE_PAGE,
        source_field="description",
        target_field="description",
        action="carried",
        reason="same meaning",
    ),
    _verified(
        CLAUDE_PAGE,
        source_field="developer_instructions",
        target_field=BODY,
        action="carried",
        reason="becomes the Markdown body, the system prompt; copied unchanged",
    ),
    _verified(
        CLAUDE_PAGE,
        source_field="model_reasoning_effort",
        target_field="effort",
        action="carried",
        when="common-effort",
        reason="the value is in the set both platforms accept",
    ),
    _verified(
        CLAUDE_PAGE,
        source_field="model_reasoning_effort",
        target_field=None,
        action="stored only",
        when="other-effort",
        reason="the value is not in the set both platforms accept",
    ),
    _verified(
        CLAUDE_PAGE,
        source_field="model",
        target_field="model",
        action="approximated",
        when="alias",
        how="mapped with the owner alias file",
        reason="model ids differ between platforms; the alias is the owner's choice",
    ),
    _verified(
        CLAUDE_PAGE,
        source_field="model",
        target_field=None,
        action="stored only",
        when="no-alias",
        reason="model ids differ between platforms; the agent inherits the session model",
    ),
    _verified(
        CLAUDE_PAGE,
        source_field="model_reasoning_summary",
        target_field=None,
        action="stored only",
        reason="Claude Code has no equivalent setting",
    ),
    _verified(
        CLAUDE_PAGE,
        source_field="model_verbosity",
        target_field=None,
        action="stored only",
        reason="Claude Code has no equivalent setting",
    ),
    _verified(
        CLAUDE_PAGE,
        source_field="features.*",
        target_field=None,
        action="stored only",
        reason="Claude Code has no equivalent setting",
    ),
    _verified(
        CLAUDE_PAGE,
        source_field="skills.*",
        target_field=None,
        action="stored only",
        reason="Claude Code has no equivalent setting",
    ),
    _inferred(
        source_field=CATCH_ALL,
        target_field=None,
        action="stored only",
        reason="no verified equivalent in Claude Code",
    ),
)

# Whole-word, case-sensitive terms that point at the other platform. They only warn.
CLAUDE_TERMS = (
    "Read",
    "Write",
    "Edit",
    "MultiEdit",
    "Bash",
    "Glob",
    "Grep",
    "WebFetch",
    "WebSearch",
    "Task",
    "NotebookEdit",
    "TodoWrite",
    "CLAUDE.md",
    ".claude/",
    "Claude Code",
)
CODEX_TERMS = ("apply_patch", ".codex/", "~/.codex", "Codex")
