"""Golden `where`, `init` and `replicate` outputs for every trust case (POC-11 R2, F1, F2).

Cases: a personal folder, a trusted project, an untrusted project, an unreadable configuration,
and the home folder as the current directory while CODEX_HOME points elsewhere.
"""

from pathlib import Path

import pytest

from agentcellar.locations import TRUST_WARNING
from conftest import claude_text, codex_text, make_folder
from test_codex_trust import STATES, config_text, project

GOLDEN = Path(__file__).parent / "golden" / "trust"


def check(env, name: str, text: str) -> None:
    shown = text.replace(str(env.home), "<home>").replace(str(env.root), "<root>")
    assert shown == (GOLDEN / name).read_text(encoding="utf-8")


def personal(env, monkeypatch, variable_set: bool) -> Path:
    """A personal Codex folder with one agent and a configuration that trusts nothing."""
    home = env.root / "codexhome" if variable_set else env.home / ".codex"
    if variable_set:
        monkeypatch.setenv("CODEX_HOME", str(home))
    make_folder(home, {"config.toml": ""})
    make_folder(home / "agents", {"p.toml": codex_text("p")})
    monkeypatch.chdir(make_folder(env.root / "work", {}))
    return home / "agents"


def home_elsewhere(env, monkeypatch) -> Path:
    """The current directory is the home folder; CODEX_HOME is another folder; ~/.codex exists."""
    elsewhere = env.root / "codexhome"
    monkeypatch.setenv("CODEX_HOME", str(elsewhere))
    make_folder(elsewhere, {"config.toml": config_text(env.home, "not trusted")})
    make_folder(env.home / ".codex" / "agents", {"c.toml": codex_text("c")})
    monkeypatch.chdir(env.home)
    return env.home / ".codex" / "agents"


@pytest.mark.parametrize("state", STATES)
def test_where_golden_for_a_project(env, monkeypatch, state):
    project(env, monkeypatch, state)
    code, out, _ = env.run("where")
    assert code == 0
    check(env, f"where_{state.replace(' ', '_')}.txt", out)
    assert (TRUST_WARNING in out) == (state != "trusted")


@pytest.mark.parametrize("variable_set", [True, False])
def test_where_and_init_golden_for_a_personal_folder(env, monkeypatch, variable_set):
    personal(env, monkeypatch, variable_set)
    suffix = "set" if variable_set else "unset"
    _, where, _ = env.run("where")
    _, init, _ = env.run("init", "--dry-run", "--skip-mcp", "--skip-scan")
    check(env, f"where_personal_{suffix}.txt", where)
    check(env, f"init_personal_{suffix}.txt", init)
    assert TRUST_WARNING not in where + init
    assert "trust:" not in where


def test_where_and_init_golden_when_home_is_the_current_directory(env, monkeypatch):
    folder = home_elsewhere(env, monkeypatch)
    _, where, _ = env.run("where")
    _, init, _ = env.run("init", "--dry-run", "--skip-mcp", "--skip-scan")
    check(env, "where_home_elsewhere.txt", where)
    check(env, "init_home_elsewhere.txt", init)
    for out in (where, init):
        assert TRUST_WARNING not in out and "trust:" not in out
        assert f"{folder} (project" not in out and f"{folder} (ancestor" not in out
    assert f"register {folder}" not in init


def test_replicate_golden_for_a_personal_target(env, monkeypatch):
    personal(env, monkeypatch, True)
    source = make_folder(env.root / "claude", {"code-reviewer.md": claude_text("code-reviewer")})
    assert env.run("sources", "add", str(source))[0] == 0
    code, out, err = env.run("replicate", "code-reviewer", "--to", "codex", "--dry-run")
    assert code == 0, err
    check(env, "plan_personal.txt", out)
    assert TRUST_WARNING not in out and "trusted" not in out.replace("project is trusted", "")
