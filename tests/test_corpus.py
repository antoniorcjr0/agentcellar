"""Opt-in: read two public agent collections at pinned commits. Nothing is copied into the repo."""

import os
import subprocess
from collections import Counter
from pathlib import Path

import pytest

from agentcellar.claude_reader import read_claude_agent
from agentcellar.codex_reader import read_codex_agent
from agentcellar.models import AgentParseError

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


@pytest.mark.parametrize(("url", "commit", "suffix", "reader"), CORPORA)
def test_every_corpus_file_parses_or_is_reported(tmp_path, url, commit, suffix, reader):
    checkout = tmp_path / "corpus"
    git("clone", "--quiet", url, str(checkout))
    git("checkout", "--quiet", commit, cwd=checkout)
    files = sorted(
        p for p in (checkout / "categories").glob(f"*/*{suffix}") if p.name.lower() != "readme.md"
    )
    assert files, "no agent files found"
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
