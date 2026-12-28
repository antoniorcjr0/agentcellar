"""Basics first (ADR 0028): the short front door, `show`, `find` and the web nav."""

import io
import json
import re
import sys
from pathlib import Path

import pytest

from agentcellar import cli
from conftest import claude_text, codex_text, make_folder
from test_ui import get

OLD_COMMANDS = {
    "sources": ["sources", "list"],
    "list": ["list"],
    "find": ["find", "x"],
    "adopt": ["adopt", "x"],
    "history": ["history", "x"],
    "restore": ["restore", "x", "1"],
    "status": ["status"],
    "where": ["where"],
    "scan": ["scan"],
    "check": ["check"],
    "eval": ["eval", "init", "x"],
    "replicate": ["replicate", "x", "--to", "codex"],
    "promote": ["promote", "x"],
    "serve": ["serve"],
    "init": ["init"],
    "start": ["start"],
    "ui": ["ui"],
}


def register(env, folder: Path) -> None:
    assert env.run("sources", "add", str(folder))[0] == 0


def project(env, name: str, files: dict[str, str], tool: str = "claude") -> Path:
    folder = env.root / "work" / name / f".{tool}" / "agents"
    make_folder(folder, files)
    register(env, folder)
    return folder


def stdin(monkeypatch, text: str) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO(text))


# -- A1: the front door ------------------------------------------------------------------------


def listed(text: str) -> list[str]:
    return re.findall(r"^    (\w+)(?: |$)", text, re.M)


def test_default_help_lists_exactly_the_seven_main_commands(env):
    _, out, _ = env.run("--help")
    assert listed(out) == list(cli.MAIN_COMMANDS) and len(cli.MAIN_COMMANDS) == 7
    assert out.rstrip().endswith("More commands: agentcellar --help-all")


def test_help_all_groups_every_command_once(env):
    parser = cli.build_parser()
    names = set(cli.command_summaries(parser)) - {"help"}  # `help all` is an alias of --help-all
    groups = [*cli.MAIN_COMMANDS, *cli.ADVANCED_COMMANDS, *cli.EVALUATION_COMMANDS]
    assert sorted(groups) == sorted(names), "a new command must be put in one group"
    _, out, _ = env.run("--help-all")
    assert out.index("Main:") < out.index("Advanced:") < out.index("Evaluation (early, phase 2):")
    for name in groups:
        assert len(re.findall(rf"^  {name}\s", out, re.M)) == 1
    assert env.run("help", "all")[1] == out


@pytest.mark.parametrize("command", sorted(OLD_COMMANDS))
def test_every_old_command_still_parses(command):
    args = cli.build_parser().parse_args(OLD_COMMANDS[command])
    assert args.command == command


def test_replicate_and_promote_take_no_flags(env, monkeypatch):
    project(env, "app", {"w.md": claude_text("w", "Writes docs.")})
    stdin(monkeypatch, "")
    code, out, _ = env.run("replicate", "w")
    assert code == 1 and "codex" in out and "Write these files? Type y" in out
    assert not (env.home / ".codex" / "agents").exists()
    stdin(monkeypatch, "y\n")
    code, out, _ = env.run("replicate", "w")
    assert code == 0 and (env.home / ".codex" / "agents" / "w.toml").is_file()
    assert out.count("Type y to confirm") == 1
    stdin(monkeypatch, "y\n")
    code, out, _ = env.run("promote", "w")
    assert code == 0 and (env.home / ".claude" / "agents" / "w.md").is_file()
    assert out.count("Type y to confirm") == 1


def test_replicate_without_target_on_a_name_of_both_platforms_asks_for_to(env):
    project(env, "a", {"w.md": claude_text("w")})
    project(env, "a", {"w.toml": codex_text("w")}, "codex")
    code, _, err = env.run("replicate", "w", "--dry-run")
    assert code == 2 and "exists on both platforms: pass --to" in err


def test_the_main_commands_on_an_empty_cellar_point_to_start(env):
    for args in (["list"], ["show", "x"], ["replicate", "x"], ["promote", "x"]):
        _, _, err = env.run(*args)
        assert "agentcellar start" in err, args


def test_replicate_and_promote_say_what_they_do_in_two_lines(env):
    _, out, _ = env.run("replicate", "--help")
    assert "Copy this Claude agent to Codex" in out
    _, out, _ = env.run("promote", "--help")
    assert "available everywhere for the same tool" in out


# -- A2: show ----------------------------------------------------------------------------------


def test_show_an_agent_with_identical_copies(env):
    text = claude_text("w", "Writes docs.")
    one = project(env, "one", {"w.md": text})
    two = project(env, "two", {"w.md": text})
    code, out, err = env.run("show", "w")
    assert (code, err) == (0, "")
    assert "What it does: Writes docs." in out and "Scope: project" in out
    assert (
        "Files (2 identical files)" in out and str(one / "w.md") in out and str(two / "w.md") in out
    )
    assert "Translation: cannot tell (" in out and "more than one agent" in out
    assert "one source file" in out
    assert "agentcellar replicate" not in out and "Migrate to the other tool: none" in out
    assert "agentcellar promote w" in out


def test_show_an_agent_with_divergent_copies(env):
    project(env, "one", {"w.md": claude_text("w", "First.")})
    project(env, "two", {"w.md": claude_text("w", "Second.")})
    _, out, _ = env.run("show", "w")
    assert "2 different versions" in out and "version 1" in out and "version 2" in out


def test_show_a_global_agent_with_tools_and_model(env):
    folder = env.home / ".claude" / "agents"
    text = "---\nname: g\ndescription: Global one.\ntools: Read, Grep\nmodel: sonnet\n---\nBody.\n"
    make_folder(folder, {"g.md": text})
    register(env, folder)
    _, out, _ = env.run("show", "g")
    assert "Scope: global" in out and "Tools: Read, Grep" in out and "Model: sonnet" in out
    assert "agentcellar promote" not in out


def test_show_a_codex_only_agent(env):
    project(env, "x", {"c.toml": codex_text("c", "Codex job.")}, "codex")
    _, out, _ = env.run("show", "c")
    assert "c (Codex)" in out and "no Claude Code version yet" in out
    assert "not applicable" in out and "replicate c --to claude" in out


def test_show_an_unknown_name_exits_2(env):
    project(env, "x", {"c.md": claude_text("c")})
    code, out, err = env.run("show", "nope")
    assert code == 2 and out == "" and "no agent named 'nope'" in err


def test_show_writes_nothing(env):
    project(env, "x", {"c.md": claude_text("c")})
    before = sorted(p for p in env.root.rglob("*"))
    env.run("show", "c")
    assert sorted(p for p in env.root.rglob("*")) == before


# -- A4: find ----------------------------------------------------------------------------------


def hits(env, query: str) -> list[dict]:
    code, out, _ = env.run("find", query, "--json")
    assert code == 0
    return json.loads(out)["candidates"]


def test_find_returns_only_strong_hits_when_there_are_three(env):
    files = {f"s{i}.md": claude_text(f"sec-{i}", "Security review of code.") for i in range(3)}
    files["w.md"] = claude_text("w", "Other work.", "We also do a security review sometimes.\n")
    project(env, "p", files)
    names = [c["name"] for c in hits(env, "security review")]
    assert sorted(names) == ["sec-0", "sec-1", "sec-2"]


def test_find_marks_weak_hits_when_fewer_than_three_are_strong(env):
    project(
        env,
        "p",
        {
            "a.md": claude_text("sec-a", "Security review of code."),
            "w.md": claude_text("w", "Other work.", "We also do a security review sometimes.\n"),
        },
    )
    found = {c["name"]: c for c in hits(env, "security review")}
    assert "weak" not in found["sec-a"] and found["w"]["weak"] is True
    _, out, _ = env.run("find", "security review")
    assert "w (weak)" in out and "sec-a (weak)" not in out


def test_find_sources_are_compact_and_the_table_fits(env):
    text = claude_text("sec", "Security review of a long description " + "word " * 30)
    for name in ("agent-vault", "agentcellar", "third-project"):
        project(env, name, {"sec.md": text})
    code, out, _ = env.run("find", "security review")
    assert code == 0
    line = out.splitlines()[2]
    assert "3 copies (" in line and "..." in line and ".claude" not in line
    assert all(len(row) <= 100 for row in out.splitlines())
    assert ".claude/agents/sec.md" in env.run("find", "security review", "--verbose")[1]
    assert len(hits(env, "security review")[0]["source_paths"]) == 3


def test_find_still_says_no_agent_matches(env):
    project(env, "p", {"a.md": claude_text("sec-a", "Security review of code.")})
    code, out, _ = env.run("find", "rename a variable")
    assert code == 0 and out.strip() == "no agent matches"


# -- A5: the web page --------------------------------------------------------------------------


def test_nav_puts_evaluation_last_and_quiet(env):
    project(env, "p", {"a.md": claude_text("a")})
    body = get("/", env.cellar)[1]
    nav = body[body.index("<nav") : body.index("</nav>")]
    labels = re.findall(r">([^<]+)</a>", nav)
    assert labels[:2] == ["Agents", "Map"] and labels[-1] == "Evaluation (early)"
    assert '<a href="/quality" class="secondary">Evaluation (early)</a>' in nav
    assert ">Quality<" not in nav


def test_agent_panel_prints_no_failing_command_for_identical_copies(env):
    text = claude_text("w", "Writes docs.")
    project(env, "one", {"w.md": text})
    project(env, "two", {"w.md": text})
    body = get("/agent/claude/w", env.cellar)[1]
    assert "At a glance" in body and "agentcellar replicate w" not in body
    assert "more than one copy" in body


def test_agent_panel_shows_what_it_does_and_the_translate_command(env):
    folder = env.home / ".claude" / "agents"
    text = "---\nname: g\ndescription: Global one.\ntools: Read, Grep\nmodel: sonnet\n---\nBody.\n"
    make_folder(folder, {"g.md": text})
    register(env, folder)
    body = get("/agent/claude/g", env.cellar)[1]
    for fragment in (
        "At a glance",
        "Global one.",
        "<dd>global</dd>",
        "Read, Grep",
        "sonnet",
        "1 file, identical",
        "Translate to Codex",
        "<code>agentcellar replicate g --to codex</code>",
    ):
        assert fragment in body, fragment
    assert "<script" not in body
