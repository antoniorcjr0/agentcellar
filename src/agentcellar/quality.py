"""The engine of `agentcellar check` (ADR 0020): findings and levels from agents already read.

Pure: it reads no file and runs no program. Rules and thresholds are in `quality_rules.py`.
"""

import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePath
from typing import Any

from agentcellar.agent_map import AgentMap, shown
from agentcellar.locations import TOOL_FOLDERS
from agentcellar.mapping import BODY, CATCH_ALL, CLAUDE_TO_CODEX
from agentcellar.models import Agent, Platform, Skipped
from agentcellar.quality_rules import (
    COMPETE_JACCARD,
    MAX_INSTRUCTIONS,
    MIN_CONTENT_WORDS,
    MIN_DESCRIPTION,
    MIN_INSTRUCTIONS,
    MISSING_KEY_PREFIX,
    RULE_BY_ID,
    RULES,
    Rule,
    status_text,
)
from agentcellar.retrieval import GENERIC_TERMS, tokenize
from agentcellar.routing import L2, StoredResult, l2_data, l2_for, l2_lines
from agentcellar.tasks import L3, StoredTasks, l3_data, l3_for, l3_lines
from agentcellar.translate import scan_instructions, tool_names

LIMIT = (
    "This checks structure, not whether the agent works well; that needs running it. "
    "You run those tests yourself: see `agentcellar eval --help` for L2 and L3."
)
LEVELS_NOTE = "L4 and above are not measured by this version"
L3_LEVEL = "L3"
L2_LEVEL = "L2"
L1 = "L1"
L0 = "L0"
NOT_REACHED = "L0 not reached"
LEVELS = (L3_LEVEL, L2_LEVEL, L1, L0, NOT_REACHED)
CODEX_SUFFIX = ".toml"
CLAUDE_SUFFIX = ".md"
# What the Claude reader says when `description` is absent; a test pins it.
CLAUDE_NO_DESCRIPTION = "missing required key 'description'"

KNOWN_CLAUDE_KEYS = frozenset(
    {"name", "description"}
    | {row.source_field for row in CLAUDE_TO_CODEX if row.source_field not in (BODY, CATCH_ALL)}
)
_WHEN_TO_USE = re.compile(
    r"\buse\s+(?:when|for|proactively|this)\b|\bwhen\s+[a-z]{3,}"
    r"|\b(?:use|usar)\s+(?:quando|proativamente)\b|\bquando\s+[a-z]{3,}"
)
_SHELL = "Bash"
_WRITERS = ("Write", "Edit")


@dataclass(frozen=True)
class Finding:
    rule: Rule
    evidence: tuple[str, ...]


@dataclass(frozen=True)
class AgentResult:
    platform: Platform
    name: str
    path: str
    level: str
    findings: tuple[Finding, ...]
    see: str | None = None
    l2: L2 | None = None
    l3: L3 | None = None


@dataclass(frozen=True)
class NotLoaded:
    path: str
    reason: str
    finding: Finding | None


@dataclass(frozen=True)
class Pair:
    """Two agents of one platform that rule Q06 reports as competing."""

    platform: Platform
    first_name: str
    first_path: str
    second_name: str
    second_path: str
    score: float


@dataclass(frozen=True)
class Report:
    agents: tuple[AgentResult, ...]
    not_loaded: tuple[NotLoaded, ...]
    notes: tuple[str, ...]
    nothing_registered: bool
    pairs: tuple[Pair, ...] = ()


def _finding(rule_id: str, *evidence: str) -> Finding:
    return Finding(RULE_BY_ID[rule_id], tuple(shown(e) for e in evidence))


def _bare(tool: str) -> str:
    return tool.split("(")[0].strip()


def jaccard(left: set[str], right: set[str]) -> float:
    union = left | right
    return len(left & right) / len(union) if union else 0.0


def _content_words(agent: Agent) -> set[str]:
    """Description words that are neither generic nor part of the agent's own name."""
    return set(tokenize(agent.description)) - GENERIC_TERMS - set(tokenize(agent.name))


def _own_findings(agent: Agent) -> list[Finding]:
    found: list[Finding] = []
    description = agent.description.strip()
    if len(description) < MIN_DESCRIPTION:
        found.append(_finding("Q01", f"the description has {len(description)} characters"))
    content = len(_content_words(agent))
    if not _WHEN_TO_USE.search(description.lower()) and content < MIN_CONTENT_WORDS:
        found.append(
            _finding(
                "Q02",
                "no usual wording of when to use the agent, and the content words besides its "
                f"name number {content} (a specific description has {MIN_CONTENT_WORDS} or more)",
            )
        )
    size = len(agent.instructions.strip())
    if size < MIN_INSTRUCTIONS or size > MAX_INSTRUCTIONS:
        found.append(_finding("Q05", f"the instructions have {size} characters"))
    if PurePath(agent.source_path).stem != agent.name:
        found.append(_finding("Q08", f"file {PurePath(agent.source_path).name}, name {agent.name}"))
    if agent.platform == "claude":
        found += _claude_findings(agent)
    # The scan lists the terms of the platform that is not the target, so the target is this one.
    mentions = scan_instructions(agent.instructions, agent.platform)
    if mentions:
        found.append(_finding("Q11", *mentions))
    return found


def _claude_findings(agent: Agent) -> list[Finding]:
    found: list[Finding] = []
    native = agent.native
    if "tools" not in native:
        found.append(_finding("Q03", "no `tools` field"))
    else:
        tools = {_bare(t) for t in tool_names(native["tools"])}
        if _SHELL in tools and tools & set(_WRITERS) and "disallowedTools" not in native:
            found.append(_finding("Q04", f"tools: {', '.join(sorted(tools))}"))
    unknown = sorted(str(key) for key in native if key not in KNOWN_CLAUDE_KEYS)
    if unknown:
        found.append(_finding("Q09", "unknown key: " + ", ".join(unknown)))
    return found


def _source_root(path: str, roots: Sequence[str]) -> str:
    parents = PurePath(path).parents
    inside = [r for r in roots if PurePath(r) in parents]
    return max(inside, key=len) if inside else str(PurePath(path).parent)


def competing(agents: Sequence[Agent]) -> list[tuple[int, int, float]]:
    """Index pairs `(first, second)` of one platform whose description words overlap (Q06).
    Copies of one name are never rivals: identical ones are one agent, different ones are Q07."""
    words = [set(tokenize(a.description)) for a in agents]
    pairs = []
    for i, first in enumerate(agents):
        for j in range(i + 1, len(agents)):
            second = agents[j]
            if first.platform != second.platform or first.name == second.name:
                continue
            if not words[i] or not words[j]:
                continue
            score = jaccard(words[i], words[j])
            if score >= COMPETE_JACCARD:
                pairs.append((i, j, score))
    return pairs


def _not_loaded(skipped: Sequence[Skipped]) -> list[NotLoaded]:
    """Every file a reader skipped. Q01 and Q10 name the two missing-key cases; the rest show the
    reader's reason only."""
    entries = []
    for s in sorted(skipped, key=lambda s: s.path):
        rule = None
        if s.path.endswith(CODEX_SUFFIX) and s.reason.startswith(MISSING_KEY_PREFIX):
            rule = "Q10"
        elif s.path.endswith(CLAUDE_SUFFIX) and s.reason == CLAUDE_NO_DESCRIPTION:
            rule = "Q01"
        entries.append(
            NotLoaded(shown(s.path), shown(s.reason), _finding(rule, s.reason) if rule else None)
        )
    return entries


def build_report(
    agents: Sequence[Agent],
    skipped: Sequence[Skipped],
    found: AgentMap | None,
    source_roots: Sequence[str],
    nothing_registered: bool,
    name: str | None = None,
    notes: Sequence[str] = (),
    results: Mapping[tuple[str, str], Sequence[StoredResult]] | None = None,
    task_results: Mapping[tuple[str, str], Sequence[StoredTasks]] | None = None,
) -> Report:
    """Check every agent; show those named `name`, or all. Pairs and levels use all agents.
    `results`: stored routing results by `(platform, name)`; level L2 needs L1 and a fresh one.
    `task_results`: stored task results; level L3 needs L1, a fresh one, and L2 if a set exists."""
    ordered = sorted(agents, key=lambda a: (a.platform, a.name, a.source_path))
    divergent: dict[tuple[str, str], list[str]] = {}
    if found is not None:
        for o in found.occurrences:
            if o.relation == "divergent":
                divergent.setdefault((o.platform, o.name), []).append(o.path)
    chosen = [name is None or a.name == name for a in ordered]
    findings = [_own_findings(a) for a in ordered]
    blocked = [any(f.rule.severity == "warn" for f in own) for own in findings]
    seen_by: dict[int, int] = {}
    pairs: list[Pair] = []
    for i, j, score in competing(ordered):
        blocked[i] = blocked[j] = True
        a, b = ordered[i], ordered[j]
        pairs.append(
            Pair(
                a.platform,
                shown(a.name),
                shown(a.source_path),
                shown(b.name),
                shown(b.source_path),
                score,
            )
        )
        owner, other = (i, j) if chosen[i] or not chosen[j] else (j, i)
        rival = ordered[other]
        seen_by.setdefault(other, owner)
        findings[owner].append(
            _finding(
                "Q06",
                f"description words overlap {score:.2f} with {rival.name} ({rival.source_path})",
            )
        )
    for index, agent in enumerate(ordered):
        paths = divergent.get((agent.platform, agent.name))
        if paths:
            findings[index].append(_finding("Q07", *sorted(paths)))
            blocked[index] = True
    copies = Counter(
        (_source_root(a.source_path, source_roots), a.platform, a.name) for a in ordered
    )
    checked = []
    stored = results or {}
    stored_tasks = task_results or {}
    for index, agent in enumerate(ordered):
        if not chosen[index]:
            continue
        same = copies[(_source_root(agent.source_path, source_roots), agent.platform, agent.name)]
        level = NOT_REACHED if same > 1 else L0 if blocked[index] else L1
        own = tuple(sorted(findings[index], key=lambda f: f.rule.id))
        first = seen_by.get(index)
        see = None
        if level == L0 and first is not None and not any(f.rule.id == "Q06" for f in own):
            see = f"see Q06 under {shown(ordered[first].name)}"
        l2 = l2_for(agent.name, agent.content_hash, stored.get((agent.platform, agent.name), ()))
        if level == L1 and l2.reached:
            level = L2_LEVEL
        here = stored_tasks.get((agent.platform, agent.name), ())
        at_l1 = level in (L1, L2_LEVEL)
        l3 = l3_for(agent.content_hash, here, l2, at_l1) if here else None
        if l3 is not None and l3.reached:
            level = L3_LEVEL
        checked.append(
            AgentResult(
                agent.platform,
                shown(agent.name),
                shown(agent.source_path),
                level,
                own,
                see,
                l2,
                l3,
            )
        )
    skipped_notes = [] if found is not None else ["the map could not be built: Q07 was not checked"]
    return Report(
        tuple(checked),
        tuple(_not_loaded(skipped)) if name is None else (),
        tuple(shown(n) for n in (*notes, *skipped_notes)),
        nothing_registered,
        tuple(pairs),
    )


def agent_folders(found: AgentMap) -> list[str]:
    """Every `.claude/agents` or `.codex/agents` folder the map knows, empty or not."""
    folders = {g.path for g in found.globals}
    folders.update(path for p in found.projects for _, path, _ in p.folders)
    for o in found.occurrences:
        for parent in PurePath(o.path).parents:
            if parent.name == "agents" and parent.parent.name in TOOL_FOLDERS.values():
                folders.add(str(parent))
                break
    return sorted(folders)


# -- text and data ----------------------------------------------------------------------------


def _all_findings(report: Report) -> list[Finding]:
    return [f for a in report.agents for f in a.findings] + [
        n.finding for n in report.not_loaded if n.finding
    ]


def summary(report: Report) -> dict[str, dict[str, int]]:
    findings = _all_findings(report)
    by_rule = Counter(f.rule.id for f in findings)
    by_severity = Counter(f.rule.severity for f in findings)
    by_level = Counter(a.level for a in report.agents)
    return {
        "by_rule": {r.id: by_rule[r.id] for r in RULES if by_rule[r.id]},
        "by_severity": {s: by_severity[s] for s in ("warn", "info")},
        "by_level": {
            level: by_level[level]
            for level in LEVELS
            if by_level[level] or level not in (L3_LEVEL, L2_LEVEL)
        },
    }


def _finding_data(finding: Finding) -> dict[str, Any]:
    rule = finding.rule
    return {
        "rule": rule.id,
        "severity": rule.severity,
        "claim": rule.claim,
        "source": rule.source,
        "date": rule.date,
        "status": status_text(rule),
        "evidence": list(finding.evidence),
        "suggestion": rule.suggestion,
    }


def check_data(report: Report) -> dict[str, Any]:
    return {
        "limit": LIMIT,
        "levels_note": LEVELS_NOTE,
        "summary": summary(report),
        "agents": [
            {
                "platform": a.platform,
                "name": a.name,
                "path": a.path,
                "level": a.level,
                "see": a.see,
                "l2": l2_data(a.l2) if a.l2 else None,
                "l3": l3_data(a.l3) if a.l3 else None,
                "findings": [_finding_data(f) for f in a.findings],
            }
            for a in report.agents
        ],
        "not_loaded": [
            {
                "path": n.path,
                "reason": n.reason,
                "level": NOT_REACHED,
                "findings": [_finding_data(n.finding)] if n.finding else [],
            }
            for n in report.not_loaded
        ],
        "notes": list(report.notes),
    }


def _finding_lines(finding: Finding, indent: str) -> list[str]:
    rule = finding.rule
    lines = [f"{indent}{rule.id} {rule.severity}: {rule.title}", f"{indent}  {rule.claim}"]
    lines.append(f"{indent}  status: {status_text(rule)}")
    lines += [f"{indent}  evidence: {e}" for e in finding.evidence]
    lines.append(f"{indent}  suggestion: {rule.suggestion}")
    return lines


def _counts(counts: dict[str, int]) -> str:
    return ", ".join(f"{key} {n}" for key, n in counts.items()) or "none"


def check_text(report: Report) -> str:
    lines: list[str] = []
    if not report.agents and not report.not_loaded:
        if report.nothing_registered:
            lines.append("No agents are registered: run `agentcellar init` or `sources add`.")
        else:
            lines.append("No agents were read from the registered folders.")
    else:
        if report.agents:
            lines.append("Agents")
        for a in report.agents:
            level = f"{a.level} ({a.see})" if a.see else a.level
            lines += [f"  {a.platform} {a.name}: {level}", f"    {a.path}"]
            lines += [f"    {line}" for line in l2_lines(a.l2)] if a.l2 else []
            lines += [f"    {line}" for line in l3_lines(a.l3)] if a.l3 else []
            for f in a.findings:
                lines += _finding_lines(f, "    ")
        if report.not_loaded:
            lines.append("Not loaded")
            for n in report.not_loaded:
                lines += [f"  {n.path}: {NOT_REACHED}", f"    reason: {n.reason}"]
                if n.finding:
                    lines += _finding_lines(n.finding, "    ")
        counts = summary(report)
        if not _all_findings(report):
            count = len(report.agents)
            lines.append(f"Nothing found in {count} agent{'' if count == 1 else 's'}.")
        lines += [
            "Summary",
            f"  findings by rule: {_counts(counts['by_rule'])}",
            f"  findings by severity: {_counts(counts['by_severity'])}",
            f"  agents by level: {_counts(counts['by_level'])}",
        ]
    if report.notes:
        lines.append("Notes")
        lines += [f"  {n}" for n in report.notes]
    lines += [LIMIT, LEVELS_NOTE]
    return "\n".join(lines) + "\n"
