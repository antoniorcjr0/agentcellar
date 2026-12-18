"""The rules of `agentcellar check` as data (ADR 0020). The engine is `quality.py`.

Each rule says what it claims and how sure we are: `verified` rules name the page or the lab
test and the date, `heuristic` ones rest on a threshold chosen by us, `inferred` ones are a guess.
"""

from dataclasses import dataclass
from typing import Literal

from agentcellar.mapping import CLAUDE_PAGE

Severity = Literal["warn", "info"]
Status = Literal["verified", "inferred", "heuristic"]

# Thresholds chosen by us (`heuristic`).
MIN_DESCRIPTION = 30
MIN_INSTRUCTIONS = 200
MAX_INSTRUCTIONS = 20_000
COMPETE_JACCARD = 0.6
MIN_CONTENT_WORDS = 6
# Level L3 (ADR 0022), `heuristic`: the rate is 4 of 5, as integers so no float decides a level.
L3_MIN_TASKS = 5
L3_MIN_TRIALS = 3
L3_RATE_NUM, L3_RATE_DEN = 4, 5

# What the Codex reader says first when a required key is absent; a test pins it.
MISSING_KEY_PREFIX = "missing required key"

CHECKED = "2026-12-17"
CODEX_LAB = "Codex 0.171.0"


@dataclass(frozen=True)
class Rule:
    id: str
    title: str
    severity: Severity
    status: Status
    claim: str
    suggestion: str
    source: str | None = None
    date: str | None = None


def status_text(rule: Rule) -> str:
    if rule.status == "verified":
        return f"verified ({rule.source}, {rule.date})"
    if rule.status == "heuristic":
        basis = (
            f"; the claim behind it is verified ({rule.source}, {rule.date})" if rule.source else ""
        )
        return f"heuristic (threshold chosen by us){basis}"
    return "inferred"


RULES: tuple[Rule, ...] = (
    Rule(
        "Q01",
        "description too short",
        "warn",
        "heuristic",
        f"The description has fewer than {MIN_DESCRIPTION} characters, too little to say what the "
        "agent is for.",
        "Say what the agent does and when to use it.",
    ),
    Rule(
        "Q02",
        "description does not say when to use the agent or what it is for",
        "warn",
        "heuristic",
        "Claude Code uses the description to decide when to delegate. This one has no wording "
        f"of when to use the agent (`use when`, `use proactively`, `quando` and similar) and "
        f"fewer than {MIN_CONTENT_WORDS} content words besides the name, so it does not say "
        "what the agent is for either.",
        'Say what the agent is for, or add a sentence such as "Use proactively after code '
        'changes".',
        CLAUDE_PAGE,
        CHECKED,
    ),
    Rule(
        "Q03",
        "no tools field",
        "info",
        "verified",
        "With no `tools` field the agent inherits every tool available.",
        "List the tools it needs in `tools`, or remove some with `disallowedTools`. Keep it if "
        "the agent is broad by design.",
        CLAUDE_PAGE,
        CHECKED,
    ),
    Rule(
        "Q04",
        "shell and write tools with no limit",
        "info",
        "heuristic",
        "The agent lists a shell tool (Bash) and a write tool (Write or Edit) and removes none "
        "with `disallowedTools`. Broad by design?",
        "Drop a tool it does not need, or add `disallowedTools`.",
    ),
    Rule(
        "Q05",
        "instructions very short or very long",
        "info",
        "heuristic",
        f"The instructions have fewer than {MIN_INSTRUCTIONS} or more than {MAX_INSTRUCTIONS} "
        "characters, which often means a stub or an unfocused agent.",
        "Check that the instructions say what the agent must do, and split a very long one.",
    ),
    Rule(
        "Q06",
        "may compete with another agent",
        "warn",
        "heuristic",
        "Two differently named agents on one platform have descriptions that share most of their "
        "words, so they may compete for the same tasks. Copies of one name are not compared "
        "(identical ones are one agent; different ones are Q07).",
        "Say in each description what is different about it, or merge the two.",
    ),
    Rule(
        "Q07",
        "divergent copies",
        "warn",
        "verified",
        "Several files with different content define this agent; the tool loads only one, and "
        "which one depends on the scope rules.",
        "Run `agentcellar where` to see which copy wins, then keep one or rename the others.",
        f"{CLAUDE_PAGE}; {CODEX_LAB}",
        CHECKED,
    ),
    Rule(
        "Q08",
        "file name differs from name",
        "info",
        "verified",
        "The `name` field is the identity of the agent, and the file name is different.",
        "Make the file name and the `name` field agree.",
        f"{CLAUDE_PAGE}; {CODEX_LAB}",
        CHECKED,
    ),
    Rule(
        "Q09",
        "unknown frontmatter key",
        "info",
        "inferred",
        "This key is not one AgentCellar knows for a Claude agent; it may be a typo.",
        "Check the spelling against the Claude Code documentation.",
    ),
    Rule(
        "Q10",
        "Codex file not loaded",
        "warn",
        "verified",
        "Codex hides a file that lacks a required key, without any message.",
        "Add the missing key.",
        CODEX_LAB,
        CHECKED,
    ),
    Rule(
        "Q11",
        "mentions the other tool",
        "info",
        "heuristic",
        "The instructions mention terms of the other tool, which may not work here.",
        "Check that each mention is meant.",
    ),
)
RULE_BY_ID = {rule.id: rule for rule in RULES}
