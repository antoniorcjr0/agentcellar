"""Opt-in: compare the human-written pairs of the two pinned public collections (R7).

The two collections are not translations of each other by construction, so the report only
measures how far apart hand-written versions are. It sets no threshold and is not ground truth
for the translation. Nothing is copied into the repo.
"""

import os
import statistics
from pathlib import Path

import pytest

from agentcellar.models import Agent, AgentParseError
from agentcellar.replicate import normalize_name
from agentcellar.retrieval import tokenize
from test_corpus import CORPORA, corpus_files

pytestmark = pytest.mark.skipif(
    os.environ.get("AGENTCELLAR_RUN_CORPUS") != "1", reason="set AGENTCELLAR_RUN_CORPUS=1 to run"
)

REQUIRED = {"name", "description", "developer_instructions"}


def jaccard(a: str, b: str) -> float:
    left, right = set(tokenize(a)), set(tokenize(b))
    return len(left & right) / len(left | right) if left | right else 1.0


def distribution(values: list[float]) -> str:
    if len(values) < 2:
        return str(values)
    q = statistics.quantiles(values, n=4)
    return (
        f"min {min(values):.2f}, q1 {q[0]:.2f}, median {q[1]:.2f}, q3 {q[2]:.2f}, "
        f"max {max(values):.2f}"
    )


def read_all(tmp_path: Path, index: int) -> dict[str, list[Agent]]:
    url, commit, suffix, reader = CORPORA[index]
    _, files = corpus_files(tmp_path / str(index), url, commit, suffix)
    by_name: dict[str, list[Agent]] = {}
    for file in files:
        try:
            agent = reader(file.read_bytes(), str(file))
        except AgentParseError:
            continue
        by_name.setdefault(normalize_name(agent.name), []).append(agent)
    return by_name


def test_human_written_pairs_report(tmp_path):
    claude, codex = read_all(tmp_path, 0), read_all(tmp_path, 1)
    shared = sorted(k for k in claude.keys() & codex.keys() if k)
    pairs = [(c, x) for key in shared for c in claude[key] for x in codex[key]]
    descriptions = [jaccard(c.description, x.description) for c, x in pairs]
    instructions = [jaccard(c.instructions, x.instructions) for c, x in pairs]
    only_one, different = [], []
    for c, x in pairs:
        left = {k: v for k, v in c.native.items() if k not in REQUIRED}
        right = {k: v for k, v in x.native.items() if k not in REQUIRED}
        only_one.append(float(len(left.keys() ^ right.keys())))
        different.append(float(sum(1 for k in left.keys() & right.keys() if left[k] != right[k])))
    counts = (sum(map(len, claude.values())), sum(map(len, codex.values())))
    print(f"\nclaude agents: {counts[0]}, codex agents: {counts[1]}")
    print(f"pairs with the same normalized name: {len(pairs)}")
    print(f"description overlap (Jaccard): {distribution(descriptions)}")
    print(f"instructions overlap (Jaccard): {distribution(instructions)}")
    print(f"settings in one file only, per pair: {distribution(only_one)}")
    print(f"settings in both with different values, per pair: {distribution(different)}")
    print("The human-written versions are not ground truth for the translation.")
    assert len(descriptions) == len(pairs)
