"""Level L2 (ADR 0021): routing sets, the offline baseline, scoring and the L2 rule.

Pure: it reads no file and runs no program. The caller gives it bytes and agents, and gets data
and text back. The score is a heuristic, not a probability.
"""

import hashlib
import random
import unicodedata
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import yaml

from agentcellar.agent_map import shown
from agentcellar.find import find
from agentcellar.models import Agent

NONE = "none"
MAX_BYTES = 256 * 1024
MAX_ITEMS = 500
MAX_PROMPT = 2000
MIN_SIDE = 5
MAX_PROMPTS = {"claude": 40, "codex": 30}  # live runs per tool, one per prompt
RUN_LIVE_VARIABLE = "AGENTCELLAR_RUN_LIVE"  # kept here so the web page can name it (ADR 0026)
# Heuristic (ours): 4 of 5, as integers so no float decides a level.
RECALL_NUM, RECALL_DEN = 4, 5
SAMPLE_SEED = 17
SCHEMA = 1
CUT = 80
OUTCOMES = ("correct", "wrong", "other", "error")
TOO_SMALL = "too small to rate"
HEURISTIC_NOTE = "heuristic: recall at least 0.8 and no false positives, at least 5 of each side"
MATCH_NOTE = "Candidates are matched by name and the platform is ignored (heuristic)."
EXPECT_KEYS = frozenset({"prompt", "expect"})


class RoutingSetError(ValueError):
    """The routing set cannot be used; the message names the item."""


class ResultError(ValueError):
    """A stored result file is not a result this version understands."""


@dataclass(frozen=True)
class Item:
    prompt: str
    expect: str


@dataclass(frozen=True)
class RoutingSet:
    items: tuple[Item, ...]
    sha256: str


def _control(text: str) -> bool:
    return any(unicodedata.category(c) == "Cc" and c not in "\n\t" for c in text)


def _field(item: dict[Any, Any], key: str, number: int) -> str:
    value = item.get(key)
    if not isinstance(value, str) or not value.strip():
        raise RoutingSetError(f"item {number}: `{key}` must be a non-empty string")
    if _control(value):
        raise RoutingSetError(f"item {number}: `{key}` has a control character")
    return value.strip()


_OPENING = (
    yaml.BlockSequenceStartToken,
    yaml.BlockMappingStartToken,
    yaml.FlowSequenceStartToken,
    yaml.FlowMappingStartToken,
)
_CLOSING = (yaml.BlockEndToken, yaml.FlowSequenceEndToken, yaml.FlowMappingEndToken)
MAX_DEPTH = 3  # a list of mappings of text needs two


def _scan(text: str) -> None:
    """Stop what only a hostile file does, before it is loaded: an alias can expand a small file
    into gigabytes, and a deep nesting is very slow to load."""
    depth = 0
    for token in yaml.scan(text, Loader=yaml.SafeLoader):
        if isinstance(token, yaml.AliasToken | yaml.AnchorToken):
            raise RoutingSetError("the set uses a YAML anchor or alias, which is not allowed")
        depth += isinstance(token, _OPENING) - isinstance(token, _CLOSING)
        if depth > MAX_DEPTH:
            raise RoutingSetError("the set is nested too deeply")


def parse_set(data: bytes) -> RoutingSet:
    if len(data) > MAX_BYTES:
        raise RoutingSetError(f"the set is larger than {MAX_BYTES // 1024} KB")
    try:
        text = data.decode("utf-8")
        _scan(text)
        loaded = yaml.safe_load(text)
    except UnicodeDecodeError as exc:
        raise RoutingSetError("the set is not UTF-8 text") from exc
    except (yaml.YAMLError, RecursionError) as exc:
        raise RoutingSetError("the set is not valid YAML") from exc
    if not isinstance(loaded, list):
        raise RoutingSetError("the set must be a YAML list of {prompt, expect}")
    if not loaded:
        raise RoutingSetError("the set has no items")
    if len(loaded) > MAX_ITEMS:
        raise RoutingSetError(f"the set has more than {MAX_ITEMS} items")
    items: list[Item] = []
    seen: set[str] = set()
    for number, raw in enumerate(loaded, start=1):
        if not isinstance(raw, dict):
            raise RoutingSetError(f"item {number}: must be a mapping with `prompt` and `expect`")
        extra = sorted(str(k) for k in raw if k not in EXPECT_KEYS)
        if extra:
            raise RoutingSetError(f"item {number}: unknown key {shown(', '.join(extra))}")
        prompt, expect = _field(raw, "prompt", number), _field(raw, "expect", number)
        if len(prompt) > MAX_PROMPT:
            raise RoutingSetError(f"item {number}: the prompt is longer than {MAX_PROMPT}")
        if prompt in seen:
            raise RoutingSetError(f"item {number}: the prompt repeats an earlier one")
        seen.add(prompt)
        items.append(Item(prompt, expect))
    return RoutingSet(tuple(items), hashlib.sha256(data).hexdigest())


def check_expectations(items: Sequence[Item], names: set[str]) -> None:
    for number, item in enumerate(items, start=1):
        if item.expect != NONE and item.expect not in names:
            raise RoutingSetError(
                f"item {number}: `expect` names {shown(item.expect)!r}, "
                "which is not an agent under test"
            )


def sample(items: Sequence[Item], limit: int) -> list[int]:
    """Indexes of at most `limit` items, in set order, the same on every run (ADR 0021 D9).

    First up to MIN_SIDE prompts of `none`, then of each agent in name order, so rated agents keep
    their positives; the rest is taken round-robin over the groups."""
    if len(items) <= limit:
        return list(range(len(items)))
    rng = random.Random(SAMPLE_SEED)
    groups: dict[str, list[int]] = defaultdict(list)
    for index, item in enumerate(items):
        groups[item.expect].append(index)
    for key in sorted(groups):
        rng.shuffle(groups[key])
    order = ([NONE] if NONE in groups else []) + sorted(k for k in groups if k != NONE)
    taken: dict[str, int] = {}
    for key in order:
        taken[key] = min(MIN_SIDE, len(groups[key]), limit - sum(taken.values()))
    while sum(taken.values()) < limit:
        for key in order:
            if taken[key] < len(groups[key]) and sum(taken.values()) < limit:
                taken[key] += 1
    return sorted(i for key in order for i in groups[key][: taken[key]])


# -- scoring ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Rate:
    hits: int
    total: int

    @property
    def value(self) -> float | None:
        return self.hits / self.total if self.total else None

    def text(self) -> str:
        return (
            "n/a" if not self.total else f"{self.hits}/{self.total} ({self.hits / self.total:.2f})"
        )

    def data(self) -> dict[str, Any]:
        value = self.value
        return {
            "hits": self.hits,
            "total": self.total,
            "rate": None if value is None else round(value, 4),
        }


@dataclass(frozen=True)
class PromptRun:
    prompt: str
    expect: str
    got: str  # an agent name, `none`, or empty after an error
    outcome: str  # one of OUTCOMES
    detail: str = ""  # why an error happened

    def to_dict(self) -> dict[str, str]:
        data = {
            "prompt": self.prompt,
            "expect": self.expect,
            "got": self.got,
            "outcome": self.outcome,
        }
        return {**data, "detail": self.detail} if self.detail else data


@dataclass(frozen=True)
class Counts:
    positives: int
    negatives: int
    correct: int
    false_positives: int
    errors: int

    @property
    def recall(self) -> Rate:
        return Rate(self.correct, self.positives)

    @property
    def too_small(self) -> bool:
        return self.positives < MIN_SIDE or self.negatives < MIN_SIDE

    def data(self) -> dict[str, int]:
        return {
            "positives": self.positives,
            "negatives": self.negatives,
            "correct": self.correct,
            "false_positives": self.false_positives,
            "errors": self.errors,
        }


def agent_counts(runs: Sequence[PromptRun], name: str) -> Counts:
    """Errors are shown and left out of the rest."""
    measured = [r for r in runs if r.outcome != "error"]
    positives = [r for r in measured if r.expect == name]
    negatives = [r for r in measured if r.expect != name]
    return Counts(
        len(positives),
        len(negatives),
        sum(r.outcome == "correct" for r in positives),
        sum(r.got == name for r in negatives),
        len(runs) - len(measured),
    )


def state_of(counts: Counts) -> str:
    if counts.too_small:
        return TOO_SMALL
    enough = counts.correct * RECALL_DEN >= counts.positives * RECALL_NUM
    return "reached" if enough and counts.false_positives == 0 else "not reached"


def outcome_of(expect: str, got: str, names: set[str]) -> str:
    if got == expect:
        return "correct"
    return "other" if got != NONE and got not in names else "wrong"


def _cut(text: str) -> str:
    return shown(" ".join(text.split()))[:CUT]


# -- offline baseline -------------------------------------------------------------------------


@dataclass(frozen=True)
class OfflineRow:
    prompt: str
    expect: str
    got: str
    top3: tuple[str, ...]


def offline_rows(items: Sequence[Item], agents: Sequence[Agent]) -> list[OfflineRow]:
    rows = []
    for item in items:
        names = [c.name for c in find(agents, item.prompt).candidates]
        rows.append(
            OfflineRow(item.prompt, item.expect, names[0] if names else NONE, tuple(names[:3]))
        )
    return rows


def _offline_agent(rows: Sequence[OfflineRow], name: str) -> dict[str, Any]:
    own = [r for r in rows if r.expect == name]
    others = [r for r in rows if r.expect != name]
    return {
        "name": name,
        "positives": len(own),
        "negatives": len(others),
        "top1": Rate(sum(r.got == name for r in own), len(own)),
        "top3": Rate(sum(name in r.top3 for r in own), len(own)),
        "false_positives": sum(r.got == name for r in others),
        "too_small": len(own) < MIN_SIDE or len(others) < MIN_SIDE,
    }


def offline_summary(rows: Sequence[OfflineRow], names: Sequence[str]) -> dict[str, Any]:
    named = [r for r in rows if r.expect != NONE]
    nones = [r for r in rows if r.expect == NONE]
    return {
        "top1": Rate(sum(r.got == r.expect for r in named), len(named)),
        "top3": Rate(sum(r.expect in r.top3 for r in named), len(named)),
        "no_match": Rate(sum(r.got == NONE for r in nones), len(nones)),
        "agents": [
            _offline_agent(rows, n) for n in sorted(names) if any(r.expect == n for r in rows)
        ],
        "wrong": [(i, r) for i, r in enumerate(rows, start=1) if r.got != r.expect],
    }


def offline_text(rows: Sequence[OfflineRow], names: Sequence[str], routing: RoutingSet) -> str:
    s = offline_summary(rows, names)
    lines = [
        "Routing, offline baseline: the search behind `find`, no model",
        f"Set: {len(rows)} prompts, sha256 {routing.sha256[:12]}",
        f"Agents: {len(names)}",
        f"Top-1, prompts expecting an agent: {s['top1'].text()}",
        f"Top-3, prompts expecting an agent: {s['top3'].text()}",
        f"Correct no-match, prompts expecting none: {s['no_match'].text()}",
        "Per agent",
    ]
    for a in s["agents"]:
        small = f", {TOO_SMALL}" if a["too_small"] else ""
        lines.append(
            f"  {shown(a['name'])}: positives {a['positives']}, negatives {a['negatives']}, "
            f"top-1 {a['top1'].text()}, top-3 {a['top3'].text()}, "
            f"false positives {a['false_positives']}{small}"
        )
    lines.append(f"Confusion, {len(s['wrong'])} wrong")
    for number, row in s["wrong"]:
        lines.append(
            f"  item {number}: expected {shown(row.expect)}, got {shown(row.got)}: "
            f"{_cut(row.prompt)}"
        )
    lines += [MATCH_NOTE, "This is the free baseline of the search, not the choice a model makes."]
    return "\n".join(lines) + "\n"


def offline_data(
    rows: Sequence[OfflineRow], names: Sequence[str], routing: RoutingSet
) -> dict[str, Any]:
    s = offline_summary(rows, names)
    return {
        "mode": "offline",
        "set": {"prompts": len(rows), "sha256": routing.sha256},
        "agents_count": len(names),
        "top1": s["top1"].data(),
        "top3": s["top3"].data(),
        "no_match": s["no_match"].data(),
        "agents": [
            {
                **{k: v for k, v in a.items() if k not in ("top1", "top3")},
                "top1": a["top1"].data(),
                "top3": a["top3"].data(),
            }
            for a in s["agents"]
        ],
        "confusion": [
            {"item": n, "expect": r.expect, "got": r.got, "prompt": _cut(r.prompt)}
            for n, r in s["wrong"]
        ],
        "note": MATCH_NOTE,
    }


# -- live results -----------------------------------------------------------------------------


@dataclass(frozen=True)
class LiveRun:
    tool: str
    version: str
    model: str
    names: tuple[str, ...]  # the agents under test, sorted
    runs: tuple[PromptRun, ...]
    set_prompts: int  # items in the whole set
    set_sha256: str
    limitation: str


def live_summary(live: LiveRun) -> list[dict[str, Any]]:
    rows = []
    for name in live.names:
        c = agent_counts(live.runs, name)
        rows.append({"name": name, "counts": c, "state": state_of(c)})
    return rows


def live_text(live: LiveRun, written: str) -> str:
    errors = sum(r.outcome == "error" for r in live.runs)
    lines = [
        f"Routing, live run: {live.tool} {shown(live.version)}, model {shown(live.model)}, "
        f"{len(live.runs)} of {live.set_prompts} prompts",
        f"Agents under test: {len(live.names)} (mirrors of name and description only)",
        f"Errors: {errors} (shown below, left out of recall and false positives)",
        f"Level L2 is {HEURISTIC_NOTE}",
        "Per agent",
    ]
    for row in live_summary(live):
        c = row["counts"]
        if row["state"] == TOO_SMALL:
            tail = f"{TOO_SMALL} (positives {c.positives}, negatives {c.negatives})"
        else:
            tail = f"{row['state']}, recall {c.recall.text()}, false positives {c.false_positives}"
        lines.append(f"  {shown(row['name'])}: {tail}")
    lines.append("Not as expected")
    for number, run in enumerate(live.runs, start=1):
        if run.outcome != "correct":
            more = f" ({shown(run.detail)})" if run.detail else ""
            lines.append(
                f"  {number}. {run.outcome}: expected {shown(run.expect)}, "
                f"got {shown(run.got) or '-'}{more}: {_cut(run.prompt)}"
            )
    lines += [f"Limitation: {live.limitation}", written]
    return "\n".join(lines) + "\n"


def live_data(live: LiveRun, written: Sequence[str]) -> dict[str, Any]:
    return {
        "mode": "live",
        "tool": live.tool,
        "tool_version": live.version,
        "model": live.model,
        "set": {"prompts": live.set_prompts, "run": len(live.runs), "sha256": live.set_sha256},
        "agents": [
            {"name": r["name"], "state": r["state"], **r["counts"].data()}
            for r in live_summary(live)
        ],
        "prompts": [r.to_dict() for r in live.runs],
        "limitation": live.limitation,
        "written": list(written),
    }


def result_record(live: LiveRun, name: str, agent_sha256: str, date: str) -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "kind": "routing",
        "date": date,
        "platform": live.tool,
        "agent": name,
        "agent_sha256": agent_sha256,
        "tool": live.tool,
        "tool_version": live.version,
        "model": live.model,
        "set_sha256": live.set_sha256,
        "agents_under_test": list(live.names),
        "prompts": [r.to_dict() for r in live.runs],
        "counts": agent_counts(live.runs, name).data(),
        "limitation": live.limitation,
    }


# -- stored results and the L2 line of `check` -----------------------------------------------


@dataclass(frozen=True)
class StoredResult:
    tool: str
    version: str
    model: str
    date: str
    suffix: int
    agent_sha256: str
    runs: tuple[PromptRun, ...]


def _string(data: dict[str, Any], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str):
        raise ResultError(f"`{key}` is missing or not text")
    return value


def stored_from_dict(data: Any, suffix: int) -> StoredResult:
    if not isinstance(data, dict) or data.get("schema") != SCHEMA or data.get("kind") != "routing":
        raise ResultError("not a routing result of this version")
    prompts = data.get("prompts")
    if not isinstance(prompts, list) or len(prompts) > MAX_ITEMS:
        raise ResultError("`prompts` is missing or too long")
    runs = []
    for entry in prompts:
        if not isinstance(entry, dict) or entry.get("outcome") not in OUTCOMES:
            raise ResultError("a prompt entry has no valid outcome")
        runs.append(
            PromptRun(
                _string(entry, "prompt"),
                _string(entry, "expect"),
                _string(entry, "got"),
                entry["outcome"],
            )
        )
    return StoredResult(
        _string(data, "tool"),
        _string(data, "tool_version"),
        _string(data, "model"),
        _string(data, "date"),
        suffix,
        _string(data, "agent_sha256"),
        tuple(runs),
    )


def latest_per_tool(results: Sequence[StoredResult]) -> list[StoredResult]:
    best: dict[str, StoredResult] = {}
    for r in results:
        if r.tool not in best or (r.date, r.suffix) > (best[r.tool].date, best[r.tool].suffix):
            best[r.tool] = r
    return [best[t] for t in sorted(best)]


@dataclass(frozen=True)
class ToolL2:
    tool: str
    version: str
    model: str
    date: str
    state: str  # stale, too small to rate, reached or not reached
    counts: Counts


@dataclass(frozen=True)
class L2:
    state: str  # not measured, or the best state of the tools
    tools: tuple[ToolL2, ...]

    @property
    def reached(self) -> bool:
        return self.state == "reached"


_PRIORITY = ("reached", "not reached", TOO_SMALL, "stale")
NOT_MEASURED = "not measured"


def l2_for(name: str, current_sha256: str, results: Sequence[StoredResult]) -> L2:
    tools = []
    for r in latest_per_tool(results):
        counts = agent_counts(r.runs, name)
        state = "stale" if r.agent_sha256 != current_sha256 else state_of(counts)
        tools.append(ToolL2(r.tool, r.version, r.model, r.date, state, counts))
    if not tools:
        return L2(NOT_MEASURED, ())
    return L2(min((t.state for t in tools), key=_PRIORITY.index), tuple(tools))


def _tool_text(t: ToolL2) -> str:
    c = t.counts
    if t.state == "stale":
        body = "stale, the agent file changed since this run"
    elif t.state == TOO_SMALL:
        body = f"{TOO_SMALL} (positives {c.positives}, negatives {c.negatives})"
    else:
        body = f"{t.state}, recall {c.recall.text()}, false positives {c.false_positives}"
        body += ", heuristic" if t.state == "reached" else ""
    errors = f", errors {c.errors} (left out)" if c.errors else ""
    return f"L2 {t.tool} {t.model} {t.date}: {body}{errors}"


def l2_lines(l2: L2) -> list[str]:
    if not l2.tools:
        return [f"L2: {NOT_MEASURED}"]
    return [shown(_tool_text(t)) for t in l2.tools]


def l2_data(l2: L2) -> dict[str, Any]:
    return {
        "state": l2.state,
        "label": "heuristic",
        "tools": [
            {
                "tool": shown(t.tool),
                "version": shown(t.version),
                "model": shown(t.model),
                "date": shown(t.date),
                "state": t.state,
                "recall": None
                if t.counts.recall.value is None
                else round(t.counts.recall.value, 4),
                **t.counts.data(),
            }
            for t in l2.tools
        ],
    }
