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


def start(world: World, *args: str, stdin: str = "", tty: bool = True) -> tuple[int, str, str]:
    world.monkeypatch.setattr(sys, "stdin", Input(stdin, tty))
    return world.env.run("start", *args)


def repo(path):
    """A project in git with two agents of one tool."""
    make_folder(path / ".git", {})
    return agents(path, {"a.md": claude_text("a"), "b.md": claude_text("b")})


def project(world: World):
    return agents(make_folder(world.env.home / "Projects" / "app", {}), {"a.md": claude_text("a")})


def tools(world: World) -> None:
    world.tool("claude")
    world.tool("codex")


# -- A2: no flags, two roots, one question, one confirmation ---------------------------------


def test_start_finds_projects_and_work_asks_once_and_registers(world):
    first = repo(world.env.home / "Projects" / "app")
    second = repo(world.env.home / "work" / "api")
    code, out, _ = start(world, stdin=CONTINUE + CONTINUE)
    assert code == 0
    assert {s["path"] for s in registered(world)} == {str(first), str(second)}
    assert out.count("Scan these?") == 1 and out.count("Register 2 folders") == 1
    assert "How to use" in out and "agentcellar ui" in out


def test_start_finds_a_repository_two_levels_down_in_a_home_folder(world):
    folder = repo(world.env.home / "clients" / "acme" / "app")
    code, out, _ = start(world, stdin=CONTINUE + CONTINUE)
    assert code == 0 and str(world.env.home / "clients") in out
    assert [s["path"] for s in registered(world)] == [str(folder)]


def test_start_registers_nothing_without_a_yes(world):
    repo(world.env.home / "Projects" / "app")
    code, out, _ = start(world, stdin=CONTINUE + "n\n")
    assert code == 0 and registered(world) == [] and "How to use" not in out


def test_start_end_of_input_changes_nothing(world):
    repo(world.env.home / "Projects" / "app")
    code, out, _ = start(world, stdin="")
    assert code == 0 and "no answer" in out and not world.env.cellar.exists()
    code, out, _ = start(world, stdin=CONTINUE)
    assert code == 0 and "no answer" in out and not world.env.cellar.exists()


def test_start_n_then_typed_folders_replace_the_list(world):
    repo(world.env.home / "Projects" / "app")
    other = repo(world.env.root / "elsewhere" / "tool")
    code, _, _ = start(world, stdin=f"n\n{other.parent.parent}\n\n")
    assert code == 0 and [s["path"] for s in registered(world)] == [str(other)]


def test_start_add_keeps_the_detected_folders(world):
    first = repo(world.env.home / "Projects" / "app")
    other = repo(world.env.root / "elsewhere" / "tool")
    code, _, _ = start(world, stdin=f"add {other.parent.parent}\n\n")
    assert code == 0
    assert {s["path"] for s in registered(world)} == {str(first), str(other)}


def test_start_asks_again_for_a_folder_that_does_not_exist(world):
    repo(world.env.home / "Projects" / "app")
    code, out, _ = start(world, stdin="nowhere\n\n\n")
    assert code == 0 and "not a folder" in out and len(registered(world)) == 1


def test_start_with_nothing_found_says_what_to_check(world):
    code, out, _ = start(world, stdin="")
    assert code == 0 and "No project folders were found" in out


def test_start_without_agents_prints_no_card(world):
    make_folder(world.env.home / "Projects" / "empty" / ".git", {})
    code, out, _ = start(world, stdin=CONTINUE)
    assert code == 0 and "How to use" not in out and "no answer" not in out
    assert "No agents were found" in out and "Markdown for Claude Code" in out


def test_start_says_when_folders_were_cut_off(world):
    deep = make_folder(world.env.root / "scan" / "a" / "b" / "c", {})
    agents(deep, {"x.md": claude_text("x")})
    code, out, _ = start(world, "--roots", str(world.env.root / "scan"), "--max-depth", "1")
    assert code == 0 and "agentcellar start --max-depth 3" in out


def test_start_roots_flag_and_a_bad_root(world):
    code, _, err = start(world, "--roots", str(world.env.root / "missing"))
    assert code == 2 and "is not a folder" in err


def test_start_roots_flag_asks_no_folder_question(world):
    folder = repo(world.env.root / "elsewhere" / "tool")
    code, out, _ = start(world, "--roots", str(folder.parent.parent), stdin=CONTINUE)
    assert code == 0 and "Scan these?" not in out and len(registered(world)) == 1


def test_start_dry_run_creates_nothing_and_asks_nothing(world):
    repo(world.env.home / "Projects" / "app")
    tools(world)
    before = world.world_snapshot()
    code, out, _ = start(world, "--dry-run", tty=True, stdin="")
    assert code == 0 and "dry run: nothing changed" in out and "Proposed folders" in out
    assert not world.env.cellar.exists() and world.world_snapshot() == before
    assert world.calls() == []


def test_start_yes_never_touches_tool_config(world):
    folder = repo(world.env.home / "Projects" / "app")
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


# -- R4: MCP is one plain question, default No -----------------------------------------------


def test_mcp_commands_are_printed_before_the_question_and_enter_means_no(world):
    repo(world.env.home / "Projects" / "app")
    tools(world)
    code, out, _ = start(world, stdin=CONTINUE * 3)
    assert code == 0 and world.adds() == []
    assert out.index("claude mcp add") < out.index("Let Claude Code and Codex ask AgentCellar")
    assert "codex mcp add" in out and "undo:" in out


def test_mcp_registers_after_y_with_the_same_commands_as_init(world):
    repo(world.env.home / "Projects" / "app")
    tools(world)
    code, _, _ = start(world, stdin=CONTINUE * 2 + "y\n")
    assert code == 0
    assert [a.split(" mcp ")[0] for a in world.adds()] == ["claude", "codex"]


def test_skip_mcp_asks_nothing_about_it(world):
    repo(world.env.home / "Projects" / "app")
    tools(world)
    _, out, _ = start(world, "--skip-mcp", stdin=CONTINUE * 2)
    assert "Let Claude Code and Codex ask" not in out and world.calls() == []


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


def test_no_arguments_is_the_home_and_exits_0(env):
    code, out, err = env.run()
    assert code == 0 and err == ""
    assert "agentcellar start" in out and "usage:" not in out


@pytest.mark.parametrize("command", COMMANDS)
def test_hint_is_on_stderr_not_stdout(env, command):
    code, out, err = env.run(*command)
    assert HINT in err.splitlines()[-1] and HINT not in out
    assert code in (0, 2)


def test_hint_after_ui_on_an_empty_cellar(env, monkeypatch):
    monkeypatch.setattr("agentcellar.ui.run", lambda *args: 0)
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


def test_start_with_no_projects_still_registers_the_user_folder(world):
    make_folder(world.env.home / ".claude" / "agents", {"helper.md": claude_text("helper")})
    code, out, _ = start(world, stdin="\n\nn\n")
    assert code == 0 and "(user): 1 agent" in out
    assert len(registered(world)) == 1
