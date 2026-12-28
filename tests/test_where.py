"""`agentcellar where`: golden output, JSON twin, two homes, and that it writes nothing."""

import json
import subprocess
from pathlib import Path

import pytest

from conftest import claude_text, codex_text, make_folder, snapshot, without_hint

GOLDEN = Path(__file__).parent / "golden"


def typical(env, monkeypatch) -> None:
    make_folder(
        env.home / ".claude" / "agents", {"a.md": claude_text("a"), "b.md": claude_text("b")}
    )
    make_folder(env.home / ".codex" / "agents", {"c.toml": codex_text("c")})
    work = env.root / "work"
    make_folder(work / ".git", {})
    project = make_folder(work / "app" / ".claude" / "agents", {"p.md": claude_text("p")})
    make_folder(work / ".claude" / "agents" / "sub", {"q.md": claude_text("q")})
    assert env.run("sources", "add", str(project))[0] == 0
    monkeypatch.chdir(work / "app")


def override(env, monkeypatch) -> None:
    make_folder(env.home / ".claude" / "agents", {"a.md": claude_text("a")})
    make_folder(env.home / ".codex" / "agents", {"c.toml": codex_text("c")})
    other = make_folder(env.root / "accounts" / "second" / "agents", {"z.md": claude_text("z")})
    make_folder(env.root / "orca" / "agents", {"o.toml": codex_text("o")})
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(other.parent))
    monkeypatch.setenv("CODEX_HOME", str(env.root / "orca"))
    monkeypatch.chdir(make_folder(env.root / "work", {}))


def empty(env, monkeypatch) -> None:
    monkeypatch.chdir(make_folder(env.root / "work", {}))


CASES = {"typical": typical, "override": override, "empty": empty}


def normalized(env, text: str) -> str:
    return text.replace(str(env.home), "<HOME>").replace(str(env.root), "<ROOT>")


def check_golden(path: Path, text: str) -> None:
    assert text == path.read_text(encoding="utf-8")


@pytest.mark.parametrize("case", CASES)
def test_where_matches_the_golden_text_and_json(env, monkeypatch, case):
    CASES[case](env, monkeypatch)
    code, out, err = env.run("where")
    assert (code, without_hint(err)) == (0, "")
    check_golden(GOLDEN / f"where_{case}.txt", normalized(env, out))
    code, out, err = env.run("where", "--json")
    assert (code, without_hint(err)) == (0, "")
    document = json.loads(out)
    assert set(document) == {"env", "places", "warnings", "not_read"}
    check_golden(GOLDEN / f"where_{case}.json", normalized(env, out))


def test_where_writes_nothing(env, monkeypatch):
    typical(env, monkeypatch)
    watched = (env.home, env.cellar, env.root / "work")
    before = [snapshot(p) for p in watched]
    mtimes = [{p: p.stat().st_mtime_ns for p in w.rglob("*")} for w in watched]
    config = env.config.read_bytes()
    for args in (["where"], ["where", "--json"]):
        assert env.run(*args)[0] == 0
    assert [snapshot(p) for p in watched] == before
    assert [{p: p.stat().st_mtime_ns for p in w.rglob("*")} for w in watched] == mtimes
    assert env.config.read_bytes() == config


def test_where_does_not_create_the_agentcellar_home(env, monkeypatch):
    empty(env, monkeypatch)
    assert env.run("where")[0] == 0
    assert not env.cellar.exists()


def test_where_warns_about_two_codex_homes(env, monkeypatch):
    make_folder(env.home / ".codex", {})
    monkeypatch.setenv("CODEX_HOME", str(make_folder(env.root / "orca", {})))
    _, out, _ = env.run("where")
    assert "two Codex homes" in out and "CODEX_HOME" in out


def test_where_warns_about_two_claude_homes(env, monkeypatch):
    make_folder(env.home / ".claude", {})
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(make_folder(env.root / "second", {})))
    _, out, _ = env.run("where")
    assert "two Claude Code homes" in out and "CLAUDE_CONFIG_DIR" in out


def test_where_marks_a_codex_ancestor_as_inferred(env, monkeypatch):
    make_folder(env.root / "repo" / ".git", {})
    make_folder(env.root / "repo" / ".codex" / "agents", {"c.toml": codex_text("c")})
    monkeypatch.chdir(make_folder(env.root / "repo" / "sub", {}))
    _, out, _ = env.run("where")
    assert "repo/.codex/agents (ancestor): 1 agent, not registered, trust: not trusted" in out


def test_where_runs_no_program(env, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("where started a program")

    for name in ("Popen", "run", "call", "check_call", "check_output"):
        monkeypatch.setattr(subprocess, name, refuse)
    empty(env, monkeypatch)
    assert env.run("where")[0] == 0
