# ruff: noqa: F811
"""`agentcellar` alone, the how-to card and the browser question (ADR 0029). Fake tools only."""

import json
import shlex
import sys

import pytest

from agentcellar import cli, ui
from agentcellar.cli import build_parser
from conftest import claude_text, codex_text, make_folder
from test_init import Input, World, registered, world  # noqa: F401
from test_scan import agents


def run(world: World, *args: str, stdin: str = "", tty: bool = False) -> tuple[int, str, str]:
    world.monkeypatch.setattr(sys, "stdin", Input(stdin, tty))
    return world.env.run(*args)


def fixture(world: World) -> None:
    """Global reviewer on both tools, project-only deployer (Claude) and planner (Codex), and
    builder, project-only on both tools; one agent whose two copies differ."""
    home, root = world.env.home, world.env.root
    review = "Review a pull request for bugs and style problems."
    agents(home, {"reviewer.md": claude_text("reviewer", review)})
    agents(home, {"reviewer.toml": codex_text("reviewer", review)}, ".codex")
    project = root / "proj"
    agents(
        project,
        {
            "builder.md": claude_text("builder", "Build the project and report failures."),
            "deployer.md": claude_text("deployer", "Deploy the service to staging safely."),
        },
    )
    agents(
        project,
        {
            "builder.toml": codex_text("builder", "Build the project and report failures."),
            "planner.toml": codex_text("planner", "Plan the work in small steps."),
        },
        ".codex",
    )
    other = root / "other"
    agents(other, {"deployer.md": claude_text("deployer", "Deploy it a different way.")})
    for folder in (
        home / ".claude" / "agents",
        home / ".codex" / "agents",
        project / ".claude" / "agents",
        project / ".codex" / "agents",
        other / ".claude" / "agents",
    ):
        assert world.env.run("sources", "add", str(folder))[0] == 0


def commands_in(text: str) -> list[list[str]]:
    lines = [ln.strip() for ln in text.splitlines() if "agentcellar " in ln]
    found = []
    for line in lines:
        words = shlex.split(line[line.index("agentcellar ") :])
        if words[0] == "agentcellar" and not words[1].startswith("-") and words[1] != "start":
            found.append(words[1:])
    return found


# -- A1: the home -----------------------------------------------------------------------------


def test_empty_cellar_in_a_terminal_offers_setup_and_enter_starts_it(world, monkeypatch):
    started = []
    monkeypatch.setattr(cli, "run_start", lambda args: started.append(args) or 0)
    code, out, _ = run(world, stdin="\n", tty=True)
    assert code == 0 and len(started) == 1 and "Set up now? [Y/n]" in out
    assert len(empty := out.split("Set up now?")[0].strip().splitlines()) == 2, empty
    assert not world.env.cellar.exists()


def test_empty_cellar_enter_runs_the_real_start(world):
    agents(world.env.home / "Projects" / "app", {"a.md": claude_text("a")})
    code, out, _ = run(world, stdin="\n\n\n", tty=True)
    assert code == 0 and "How to use" in out and len(registered(world)) == 1


@pytest.mark.parametrize("answer", ["n\n", "", "what\n"])
def test_empty_cellar_no_or_end_of_input_starts_nothing(world, monkeypatch, answer):
    monkeypatch.setattr(cli, "run_start", lambda args: pytest.fail("start must not run"))
    code, out, _ = run(world, stdin=answer, tty=True)
    assert code == 0 and "agentcellar start" in out and not world.env.cellar.exists()


def test_empty_cellar_without_a_terminal_prints_and_never_prompts(world, monkeypatch):
    monkeypatch.setattr(cli, "ask", lambda q: pytest.fail("no prompt without a terminal"))
    code, out, err = run(world, stdin="\n", tty=False)
    assert code == 0 and "Set up now?" not in out and "agentcellar start" in out
    assert "reads your files" not in err and not world.env.cellar.exists()


def test_home_with_agents_prints_counts_and_three_commands_with_real_names(world):
    fixture(world)
    code, out, _ = run(world, tty=True)
    assert code == 0
    # reviewer (both tools) is global; builder (both), deployer and planner are project-only
    assert "6 agents (7 files) in 5 folders: 2 global, 4 only in projects" in out
    assert "1 agent has copies that differ" in out
    assert "All commands: agentcellar --help-all" in out
    found = commands_in(out)
    assert [c[0] for c in found] == ["show", "find", "ui"]
    assert found[0][1] in {"builder", "deployer", "planner", "reviewer"}
    parser = build_parser()
    for words in found:
        assert parser.parse_args(words).command == words[0]


def test_home_find_command_finds_an_agent_of_the_cellar(world, capsys):
    fixture(world)
    _, out, _ = run(world)
    _show, find, _ui = commands_in(out)
    code, found, _ = run(world, "find", *find[1:])
    assert code == 0 and "reviewer" in found


def test_home_never_creates_or_writes_anything(world):
    fixture(world)
    before = world.world_snapshot()
    run(world, tty=True)
    assert world.world_snapshot() == before


# -- A3: the how-to card -----------------------------------------------------------------------


def test_card_examples_come_from_the_fixture(world):
    fixture(world)
    _, out, _ = run(world, "start", "--yes", "--roots", str(world.env.root / "proj"))
    card = out[out.index("How to use") :]
    assert len(card.strip().splitlines()) <= 8
    by_verb = {c[0]: c for c in commands_in(card)}
    # one platform only and one file: not builder (both tools), not deployer (two copies)
    assert by_verb["replicate"][1] == "planner"
    assert by_verb["promote"][1:] == ["builder", "--platform", "claude"]  # project-only
    assert by_verb["show"][1] == "builder" and "ui" in by_verb
    parser = build_parser()
    for words in commands_in(card):
        parser.parse_args(words)


def test_card_commands_run_for_real(world):
    fixture(world)
    _, out, _ = run(world, "start", "--yes", "--roots", str(world.env.root / "proj"))
    by_verb = {c[0]: c for c in commands_in(out[out.index("How to use") :])}
    for verb in ("show", "find"):
        assert run(world, *by_verb[verb])[0] == 0
    for verb in ("replicate", "promote"):
        assert run(world, *by_verb[verb], "--dry-run")[0] == 0


def test_card_ends_start_once_and_home_repeats_three_commands(world):
    fixture(world)
    _, out, _ = run(world, "start", "--yes", "--roots", str(world.env.root / "proj"))
    assert out.count("How to use") == 1 and "Next: agentcellar" not in out
    assert out.rstrip().endswith("agentcellar --help-all")
    _, home, _ = run(world, tty=True)
    assert [c[0] for c in commands_in(home)] == ["show", "find", "ui"]


def test_no_card_when_nothing_was_found(world):
    folder = make_folder(world.env.root / "empty", {})
    code, out, _ = run(world, "start", "--yes", "--roots", str(folder))
    assert code == 0 and "How to use" not in out
    assert "No agents were found" in out and "start --roots PATH" in out


# -- A4: the browser question ------------------------------------------------------------------


class FakeServer:
    server_address = ("127.0.0.1", 4321)

    def serve_forever(self) -> None:
        raise KeyboardInterrupt

    def server_close(self) -> None:
        pass


@pytest.fixture
def opened(monkeypatch):
    seen: list[str] = []
    monkeypatch.setattr(ui, "make_server", lambda port: FakeServer())
    monkeypatch.setattr(ui.webbrowser, "open", lambda url: seen.append(url) or True)
    return seen


def test_ui_asks_on_a_terminal_and_enter_opens(world, opened):
    code, out, _ = run(world, "ui", stdin="\n", tty=True)
    assert code == 0 and "http://127.0.0.1:4321/" in out and "Open in your browser? [Y/n]" in out
    assert opened == ["http://127.0.0.1:4321/"]


def test_ui_no_opens_nothing(world, opened):
    run(world, "ui", stdin="n\n", tty=True)
    assert opened == []


def test_ui_no_open_flag_neither_asks_nor_opens(world, opened):
    _, out, _ = run(world, "ui", "--no-open", stdin="\n", tty=True)
    assert opened == [] and "Open in your browser?" not in out


def test_ui_without_a_terminal_never_asks_or_opens(world, opened):
    _, out, _ = run(world, "ui", stdin="\n", tty=False)
    assert opened == [] and "Open in your browser?" not in out and "4321" in out


def test_ui_end_of_input_does_not_open(world, opened):
    run(world, "ui", stdin="", tty=True)
    assert opened == []


# -- A5, R6: no refresh step -------------------------------------------------------------------


def test_a_new_agent_in_a_registered_folder_shows_up_with_no_refresh(world):
    folder = agents(world.env.root / "proj", {"first.md": claude_text("first")})
    assert world.env.run("sources", "add", str(folder))[0] == 0

    def names() -> set[str]:
        code, out, _ = world.env.run("list", "--json")
        assert code == 0
        return {row["name"] for row in json.loads(out)["agents"]}

    assert names() == {"first"}
    (folder / "second.md").write_text(claude_text("second", "Checks the docs."), encoding="utf-8")
    assert names() == {"first", "second"}
    assert "second" in world.env.run("find", "docs")[1]
    assert world.env.run("show", "second")[0] == 0
    (folder / "second.md").write_text(claude_text("second", "Now checks tests."), encoding="utf-8")
    assert "Now checks tests." in world.env.run("show", "second")[1]
