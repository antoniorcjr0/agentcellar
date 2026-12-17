"""Opt-in: read two public agent collections at pinned commits. Nothing is copied into the repo."""

import dataclasses
import os
import subprocess
from collections import Counter
from pathlib import Path

import pytest

from agentcellar.cellar import CellarError, adopt
from agentcellar.cellar_files import locked_cellar
from agentcellar.claude_reader import read_claude_agent
from agentcellar.codex_reader import read_codex_agent
from agentcellar.models import AgentParseError, Skipped
from field_oracle import expected_fields

pytestmark = pytest.mark.skipif(
    os.environ.get("AGENTCELLAR_RUN_CORPUS") != "1", reason="set AGENTCELLAR_RUN_CORPUS=1 to run"
)

CORPORA = [
    (
        "https://github.com/VoltAgent/awesome-claude-code-subagents",
        "d58092ecba03def44ffe690bd7deeecef6f01a07",
        ".md",
        read_claude_agent,
    ),
    (
        "https://github.com/VoltAgent/awesome-codex-subagents",
        "5594ced824f284093e1f5ee0557d81d9ae2b861b",
        ".toml",
        read_codex_agent,
    ),
]


def git(*args: str, cwd: Path | None = None) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def corpus_files(tmp_path, url, commit, suffix):
    checkout = tmp_path / "corpus"
    git("clone", "--quiet", url, str(checkout))
    git("checkout", "--quiet", commit, cwd=checkout)
    files = sorted(
        p for p in (checkout / "categories").glob(f"*/*{suffix}") if p.name.lower() != "readme.md"
    )
    assert files, "no agent files found"
    return checkout, files


@pytest.mark.parametrize(("url", "commit", "suffix", "reader"), CORPORA)
def test_every_corpus_file_parses_or_is_reported(tmp_path, url, commit, suffix, reader):
    checkout, files = corpus_files(tmp_path, url, commit, suffix)
    parsed = 0
    reasons: Counter[str] = Counter()
    for file in files:
        try:
            reader(file.read_bytes(), str(file))
            parsed += 1
        except AgentParseError as exc:
            reasons[f"{file.relative_to(checkout)}: {exc}"] += 1
    print(f"\n{url} @ {commit}")
    print(f"files found: {len(files)}, parsed: {parsed}, reported: {sum(reasons.values())}")
    for reason in reasons:
        print(f"  reported {reason}")
    assert parsed + sum(reasons.values()) == len(files)


@pytest.mark.parametrize(("url", "commit", "suffix", "reader"), CORPORA)
def test_adopt_round_trip_is_lossless(tmp_path, url, commit, suffix, reader):
    _, files = corpus_files(tmp_path, url, commit, suffix)
    counts: Counter[str] = Counter()
    with locked_cellar(tmp_path / "cellar") as (store, _):
        for file in files:
            data = file.read_bytes()
            try:
                agent = reader(data, str(file))
            except AgentParseError:
                counts["not readable"] += 1
                continue
            try:
                result = adopt(store, agent, data)
            except CellarError:  # the same name with different bytes is refused
                counts["refused"] += 1
                continue
            counts["adopted" if result.created else "already identical"] += 1
            cellar_file = Path(result.path)
            assert cellar_file.read_bytes() == data
            back = reader(cellar_file.read_bytes(), str(cellar_file))
            assert dataclasses.replace(back, source_path="") == dataclasses.replace(
                agent, source_path=""
            )
    print(f"\n{url} @ {commit}")
    print(
        f"files: {len(files)}, adopted: {counts['adopted']}, "
        f"already identical: {counts['already identical']}, refused: {counts['refused']}, "
        f"not readable: {counts['not readable']}"
    )
    assert sum(counts.values()) == len(files)


@pytest.mark.parametrize(("url", "commit", "suffix", "reader"), CORPORA)
def test_field_table_covers_corpus(tmp_path, url, commit, suffix, reader):
    from agentcellar.translate import translate

    _, files = corpus_files(tmp_path, url, commit, suffix)
    checked = 0
    for file in files:
        try:
            raw = file.read_bytes()
            agent = reader(raw, str(file))
        except AgentParseError:
            continue
        to = "codex" if agent.platform == "claude" else "claude"
        result = translate(agent, to, {})
        assert {f.field for f in result.fields} == expected_fields(raw, agent.platform), file
        checked += 1
    print(f"\n{url}: field table checked for {checked} agents")


def corpus_report(tmp_path, url, commit, suffix, reader):
    from agentcellar.quality import build_report

    checkout, files = corpus_files(tmp_path, url, commit, suffix)
    agents, skipped = [], []
    for file in files:
        try:
            agents.append(reader(file.read_bytes(), str(file)))
        except AgentParseError as exc:
            skipped.append(Skipped(str(file), str(exc)))
    return agents, skipped, build_report(agents, skipped, None, [str(checkout)], False)


@pytest.mark.parametrize(("url", "commit", "suffix", "reader"), CORPORA)
def test_corpus_check_never_crashes(tmp_path, url, commit, suffix, reader):
    from agentcellar.quality import check_data, check_text

    agents, _, report = corpus_report(tmp_path, url, commit, suffix, reader)
    assert len(report.agents) == len(agents)
    assert check_text(report) and check_data(report)


@pytest.mark.parametrize(("url", "commit", "suffix", "reader"), CORPORA)
def test_corpus_rule_rates(tmp_path, url, commit, suffix, reader):
    """Q07 needs the map, so it is not measured here. Q06 counts every agent of a pair."""
    from agentcellar.quality import competing

    agents, skipped, report = corpus_report(tmp_path, url, commit, suffix, reader)
    ordered = sorted(agents, key=lambda a: (a.platform, a.name, a.source_path))
    involved = {k for i, j, _ in competing(ordered) for k in (i, j)}
    hits: Counter[str] = Counter()
    for result in report.agents:
        hits.update({f.rule.id for f in result.findings if f.rule.id != "Q06"})
    hits["Q06"] = len(involved)
    total = len(report.agents)
    print(f"\n{url}: {total} agents, {len(report.not_loaded)} not loaded (Q10)")
    for rule_id in sorted(hits):
        print(f"  {rule_id}: {hits[rule_id]} ({100 * hits[rule_id] / total:.0f}%)")
    for rule_id, count in hits.items():
        assert rule_id == "Q03" or count <= 0.8 * total, f"{rule_id} fires on {count} of {total}"
