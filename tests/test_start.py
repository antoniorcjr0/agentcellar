# ruff: noqa: F811
"""`agentcellar start` and the first-use hint (ADR 0027). Fake tools only; no real tool is run."""

import os
import subprocess
import sys

import pytest

from agentcellar import cli
from conftest import claude_text, make_folder, snapshot
from test_init import Input, World, registered, world  # noqa: F401
from test_scan import agents

CONTINUE = "\n"
SKIP = "skip\n"


def start(world: World, *args: str, stdin: str = "", tty: bool = True) -> tuple[int, str, str]:
    world.monkeypatch.setattr(sys, "stdin", Input(stdin, tty))
    return world.env.run("start", *args)


def project(world: World):
    return agents(make_folder(world.env.home / "Projects" / "app", {}), {"a.md": claude_text("a")})


def tools(world: World) -> None:
    world.tool("claude")
    world.tool("codex")


# -- A1: scripted answers ------------------------------------------------------------------


def test_start_all_steps_continue_and_register_after_y(world):
    folder = project(world)
    tools(world)
    # where, scan + roots, init + selection + register + two MCP prompts, check, ui + no
    script = [CONTINUE, CONTINUE, CONTINUE, CONTINUE, CONTINUE, "y\n", "n\n", "n\n", CONTINUE]
    code, out, _ = start(world, stdin="".join(script) + CONTINUE + "n\n")
    assert code == 0
    assert [s["path"] for s in registered(world)] == [str(folder)]
    assert world.adds() == []
    for word in ("Step 1 of 5", "Step 5 of 5", "agentcellar ui", "127.0.0.1:8765", "1 agent(s)"):
        assert word in out


def test_start_skip_init_writes_nothing(world):
    project(world)
    script = [CONTINUE, CONTINUE, CONTINUE, SKIP, CONTINUE, SKIP]
    code, out, _ = start(world, stdin="".join(script))
    assert code == 0 and not world.env.config.exists()
    assert "No agents are registered yet" in out


def test_start_n_stops_the_tour(world):
    project(world)
    code, out, _ = start(world, stdin="n\n")
    assert code == 0 and "Stopped" in out and "Step 2" not in out
    assert not world.env.cellar.exists()


def test_start_declining_the_write_prompt_registers_nothing(world):
    project(world)
    script = [CONTINUE, CONTINUE, CONTINUE, CONTINUE, CONTINUE, "n\n", CONTINUE, "n\n"]
    code, _, _ = start(world, stdin="".join(script))
    assert code == 0 and registered(world) == []


def test_start_asks_again_on_an_unknown_answer(world):
    project(world)
    code, out, _ = start(world, stdin="maybe\nn\n")
    assert code == 0 and out.count("Continue? [Y/n/skip]") == 2


def test_start_ends_input_without_hanging(world):
    project(world)
    code, out, _ = start(world, stdin="")
    assert code == 0 and "Stopped" in out and not world.env.cellar.exists()


def test_start_roots_flag_and_a_bad_root(world):
    code, _, err = start(world, "--roots", str(world.env.root / "missing"))
    assert code == 2 and "is not a folder" in err


# -- A2, A3, A4 ---------------------------------------------------------------------------


def test_start_dry_run_creates_nothing(world):
    project(world)
    tools(world)
    before = world.world_snapshot()
    code, out, _ = start(world, "--dry-run", tty=False)
    assert code == 0 and "dry run: nothing changed" in out
    assert not world.env.cellar.exists() and world.world_snapshot() == before
    assert world.calls() == []


def test_start_dry_run_in_a_terminal_still_creates_nothing(world):
    project(world)
    code, _, _ = start(world, "--dry-run", stdin="".join([CONTINUE] * 5 + ["n\n"]))
    assert code == 0 and not world.env.cellar.exists()


def test_start_yes_never_touches_tool_config(world):
    folder = project(world)
    tools(world)
    claude_json = world.env.home / ".claude.json"
    claude_json.write_text('{"mcpServers": {}}', encoding="utf-8")
    make_folder(world.env.home / ".codex", {"config.toml": "model = 'x'\n"})
    before = {k: v for k, v in snapshot(world.env.home).items() if "Projects" not in k}
    code, out, _ = start(world, "--yes", tty=False)
    after = {k: v for k, v in snapshot(world.env.home).items() if "Projects" not in k}
    assert code == 0 and before == after
    assert world.adds() == [] and "does not register the MCP server" in out
    assert [s["path"] for s in registered(world)] == [str(folder)]


def test_start_without_terminal_returns(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    env = {**os.environ, "HOME": str(home), "AGENTCELLAR_HOME": str(tmp_path / "cellar")}
    done = subprocess.run(
        [sys.executable, "-m", "agentcellar.cli", "start"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
        cwd=tmp_path,
    )
    assert done.returncode == 0
    assert "It would do this" in done.stdout and "nothing was run" in done.stderr
    assert not (tmp_path / "cellar").exists()


# -- R3, A5: the first-use hint ------------------------------------------------------------

HINT = "First time here? Run: agentcellar start"
COMMANDS = [["list"], ["find", "review"], ["scan"], ["status"], ["check"], ["where"]]


def test_no_arguments_prints_help_and_exits_0(env):
    code, out, err = env.run()
    assert code == 0 and err == ""
    assert "usage:" in out and "First time? Run: agentcellar start" in out


@pytest.mark.parametrize("command", COMMANDS)
def test_hint_is_on_stderr_not_stdout(env, command):
    code, out, err = env.run(*command)
    assert HINT in err.splitlines()[-1] and HINT not in out
    assert code in (0, 2)


def test_hint_after_ui_on_an_empty_cellar(env, monkeypatch):
    monkeypatch.setattr("agentcellar.ui.run", lambda port, open_browser: 0)
    _, out, err = env.run("ui")
    assert err.strip() == HINT and HINT not in out


@pytest.mark.parametrize("command", COMMANDS)
def test_hint_absent_when_the_cellar_has_a_source(env, command):
    folder = agents(make_folder(env.root / "p", {}), {"a.md": claude_text("a")})
    assert env.run("sources", "add", str(folder))[0] == 0
    _, _, err = env.run(*command)
    assert HINT not in err


@pytest.mark.parametrize("command", [["list", "--json"], ["where", "--json"], ["scan", "--json"]])
def test_hint_absent_with_json(env, command):
    _, _, err = env.run(*command)
    assert HINT not in err


def test_hint_never_creates_the_home(env):
    env.run("where")
    assert not env.cellar.exists()


def test_serve_never_prints_the_hint(env, monkeypatch):
    monkeypatch.setattr(cli, "run_serve", lambda: 0)
    code, out, err = env.run("serve")
    assert (code, out, err) == (0, "", "")


def test_where_note_has_a_space_after_the_comma(env):
    _, out, _ = env.run("where")
    assert "nested folders, trust set" in out and ",trust" not in out
