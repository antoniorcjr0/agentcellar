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
from agentcellar.models import AgentParseError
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
