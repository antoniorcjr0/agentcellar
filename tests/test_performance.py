"""Opt-in: listing 500 agents in a fresh process stays under two seconds."""

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from conftest import claude_text, codex_text, make_folder

pytestmark = pytest.mark.skipif(
    os.environ.get("AGENTCELLAR_RUN_PERF") != "1", reason="set AGENTCELLAR_RUN_PERF=1 to run"
)


def test_list_500_agents_under_two_seconds(tmp_path):
    claude = make_folder(
        tmp_path / "claude", {f"agent-{i}.md": claude_text(f"agent-{i}") for i in range(250)}
    )
    codex = make_folder(
        tmp_path / "codex", {f"agent-{i}.toml": codex_text(f"agent-{i}") for i in range(250)}
    )
    env = {**os.environ, "AGENTCELLAR_HOME": str(tmp_path / "cellar")}
    entry = [str(Path(sys.executable).parent / "agentcellar")]
    for folder in (claude, codex):
        subprocess.run([*entry, "sources", "add", str(folder)], env=env, check=True)

    start = time.perf_counter()
    result = subprocess.run([*entry, "list"], env=env, check=True, capture_output=True, text=True)
    elapsed = time.perf_counter() - start

    print(f"\nlist of 500 agents took {elapsed:.3f} s")
    assert "claude: 250, codex: 250, skipped: 0" in result.stdout
    assert elapsed < 2.0


def test_find_500_agents_under_one_second(tmp_path):
    claude = make_folder(
        tmp_path / "claude",
        {
            f"agent-{i}.md": claude_text(f"agent-{i}", f"Handles task {i} for reviews.")
            for i in range(250)
        },
    )
    codex = make_folder(
        tmp_path / "codex",
        {
            f"agent-{i}.toml": codex_text(f"agent-{i}", f"Handles task {i} for audits.")
            for i in range(250)
        },
    )
    env = {**os.environ, "AGENTCELLAR_HOME": str(tmp_path / "cellar")}
    entry = [str(Path(sys.executable).parent / "agentcellar")]
    for folder in (claude, codex):
        subprocess.run([*entry, "sources", "add", str(folder)], env=env, check=True)

    start = time.perf_counter()
    result = subprocess.run(
        [*entry, "find", "reviews audits", "--json"],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    elapsed = time.perf_counter() - start

    print(f"\nfind over 500 agents took {elapsed:.3f} s")
    assert '"status": "MATCH"' in result.stdout
    assert elapsed < 1.0
