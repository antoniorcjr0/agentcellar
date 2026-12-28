"""`agentcellar check`: golden files, JSON twin, `--report`, and that it writes and runs nothing."""

import json
import os
import subprocess
from pathlib import Path

import pytest

from conftest import claude_text, make_folder, snapshot, without_hint

GOLDEN = Path(__file__).parent / "golden"
GOOD = "Reviews code changes for style problems. Use proactively after code changes."
SHARED = "Summarizes release notes from merged changes. Use before a release."
WIDE = "Formats source files with the project style guide. Use after edits."
TWIN = "Audits database migrations for unsafe locks. Use when schema changes."
DUP = "Cleans up stale branches in the repository. Use when branches pile up."
FINE = "Triages incoming bug reports by severity. Use when reports arrive."
RENAMED = "Plans staged rollouts of new features. Use for launch work."
BODY = "Review the diff and report each problem with its file and line. " * 6


def claude_file(name: str, description: str = GOOD, extra: str = "", body: str = BODY) -> str:
    return f"---\nname: {name}\ndescription: {description}\n{extra}---\n{body}"


def codex_file(name: str, instructions: str | None = BODY, description: str = GOOD) -> str:
    text = f'name = "{name}"\ndescription = "{description}"\n'
    return text + (f'developer_instructions = "{instructions}"\n' if instructions else "")


def fixture_home(env) -> None:
    """One well-formed agent and one of each kind of finding, with a divergent copy in a project."""
    work = make_folder(env.root / "work", {})
    app = make_folder(env.root / "work" / "app" / ".claude" / "agents", {})
    other = make_folder(env.root / "work" / "other" / ".claude" / "agents", {})
    make_folder(env.root / "work" / "app" / ".git", {})
    make_folder(env.root / "work" / "other" / ".git", {})
    make_folder(
        app,
        {
            "good.md": claude_file("good", extra="tools: Read, Grep\n"),
            "shared.md": claude_file("shared", SHARED, "tools: Read\n"),
        },
    )
    make_folder(other, {"shared.md": claude_file("shared", SHARED, "tools: Grep\n")})
    make_folder(env.root / "claude-src" / "sub", {})
    claude = make_folder(
        env.root / "claude-src",
        {
            "vague.md": claude_file("vague", "Helps.", "colour: red\n", "Short.\n"),
            "wide.md": claude_file("wide", WIDE, "tools: Bash, Write\n"),
            "twin-a.md": claude_file("twin-a", TWIN, "tools: Read\n"),
            "dup.md": claude_file("dup", DUP, "tools: Read\n"),
            "sub/dup.md": claude_file("dup", DUP, "tools: Read\n"),
            "twin-b.md": claude_file("twin-b", TWIN, "tools: Read\n"),
            "nodesc.md": "---\nname: nodesc\n---\nbody\n",
        },
    )
    codex = make_folder(
        env.root / "codex-src",
        {
            "fine.toml": codex_file("fine", description=FINE),
            "renamed.toml": codex_file("other-name", description=RENAMED),
            "broken.toml": codex_file("broken", None),
        },
    )
    for folder in (app, claude, codex):
        assert env.run("sources", "add", str(folder))[0] == 0
    os.chdir(work)


def nothing_found(env) -> None:
    folder = make_folder(
        env.root / "tidy", {"good.md": claude_file("good", extra="tools: Read, Grep\n")}
    )
    assert env.run("sources", "add", str(folder))[0] == 0
    os.chdir(make_folder(env.root / "work", {}))


def no_agents(env) -> None:
    os.chdir(make_folder(env.root / "work", {}))


CASES = {"typical": fixture_home, "nothing_found": nothing_found, "no_agents": no_agents}


@pytest.fixture(autouse=True)
def back_to_cwd():
    here = Path.cwd()
    yield
    os.chdir(here)


def normalized(env, text: str) -> str:
    return text.replace(str(env.home), "<HOME>").replace(str(env.root), "<ROOT>")


def test_check_copies_of_one_name_outside_the_map_are_not_rivals(env):
    first = make_folder(
        env.root / "one", {"helper.md": claude_file("helper", extra="tools: Read\n")}
    )
    body = BODY + "Also check the tests."
    second = make_folder(env.root / "two", {"helper.md": claude_file("helper", body=body)})
    for folder in (first, second):
        assert env.run("sources", "add", str(folder))[0] == 0
    os.chdir(make_folder(env.root / "work", {}))
    code, out, err = env.run("check", "--json")
    assert (code, without_hint(err)) == (0, "")
    assert "Q06" not in out  # copies of one name are never rivals


@pytest.mark.parametrize("case", CASES)
def test_check_golden(env, case):
    CASES[case](env)
    code, out, err = env.run("check")
    assert (code, without_hint(err)) == (0, "")
    assert (GOLDEN / f"check_{case}.txt").read_text(encoding="utf-8") == normalized(env, out)
    code, out, err = env.run("check", "--json")
    assert (code, without_hint(err)) == (0, "")
    assert set(json.loads(out)) == {
        "limit",
        "levels_note",
        "summary",
        "agents",
        "not_loaded",
        "notes",
    }
    assert (GOLDEN / f"check_{case}.json").read_text(encoding="utf-8") == normalized(env, out)


def test_check_says_the_limit_and_that_findings_are_not_a_gate(env):
    fixture_home(env)
    code, out, _ = env.run("check")
    assert code == 0
    assert out.endswith(
        "that needs running it. You run those tests yourself: "
        "see `agentcellar eval --help` for L2 and L3.\n"
        "L4 and above are not measured by this version\n"
    )


def test_check_a_name_and_a_platform_narrow_the_answer(env):
    fixture_home(env)
    data = json.loads(env.run("check", "good", "--json")[1])
    assert [(a["platform"], a["name"]) for a in data["agents"]] == [("claude", "good")]
    assert data["not_loaded"] == []
    codex = json.loads(env.run("check", "--platform", "codex", "--json")[1])
    assert {a["platform"] for a in codex["agents"]} == {"codex"}
    assert len(codex["not_loaded"]) == 1


def test_check_unknown_name(env):
    fixture_home(env)
    code, out, err = env.run("check", "nobody")
    assert (code, out) == (2, "")
    assert err.startswith("error: no agent named 'nobody'")
    assert env.run("check", "good", "--platform", "codex")[0] == 2


def test_check_order_is_stable(env):
    fixture_home(env)
    first = env.run("check", "--json")[1]
    assert env.run("check", "--json")[1] == first
    data = json.loads(first)
    keys = [(a["platform"], a["name"], a["path"]) for a in data["agents"]]
    assert keys == sorted(keys)
    for agent in data["agents"]:
        rules = [f["rule"] for f in agent["findings"]]
        assert rules == sorted(rules)


def test_check_report_is_the_same_as_stdout_and_never_overwritten(env):
    fixture_home(env)
    target = env.root / "report.json"
    code, out, err = env.run("check", "--json", "--report", str(target))
    assert (code, without_hint(err)) == (0, "")
    assert out == target.read_text(encoding="utf-8") + f"written to {target}\n"
    code, out, err = env.run("check", "--report", str(target))
    assert (code, out) == (2, "")
    assert "already exists" in err


def test_check_report_refuses_existing_file(env):
    fixture_home(env)
    existing = env.root / "mine.txt"
    existing.write_text("keep", encoding="utf-8")
    assert env.run("check", "--report", str(existing))[0] == 2
    assert existing.read_text(encoding="utf-8") == "keep"
    dangling = env.root / "dangling"
    dangling.symlink_to(env.root / "nowhere")
    assert env.run("check", "--report", str(dangling))[0] == 2
    assert not (env.root / "nowhere").exists()
    code, _, err = env.run("check", "--report", str(env.root / "missing" / "r.txt"))
    assert (code, "does not exist" in err) == (2, True)


def test_check_report_refuses_source_folder(env):
    fixture_home(env)
    for folder in (env.root / "claude-src", env.root / "claude-src" / "new"):
        folder.mkdir(exist_ok=True)
        target = folder / "report.txt"
        code, _, err = env.run("check", "--report", str(target))
        assert code == 2 and "agent folder" in err
        assert not target.exists()
    link = env.root / "via-link"
    link.symlink_to(env.root / "claude-src")
    assert env.run("check", "--report", str(link / "r.txt"))[0] == 2


def test_check_report_refuses_agent_folder(env):
    fixture_home(env)
    other = env.root / "work" / "other" / ".claude" / "agents"
    user = make_folder(env.home / ".claude" / "agents", {})
    for folder in (other, user):
        code, _, err = env.run("check", "--report", str(folder / "report.txt"))
        assert code == 2 and "agent folder" in err
        assert not (folder / "report.txt").exists()


def test_check_writes_nothing(env):
    fixture_home(env)
    watched = (
        env.home,
        env.cellar,
        env.root / "work",
        env.root / "claude-src",
        env.root / "codex-src",
    )
    before = [snapshot(p) for p in watched]
    assert env.run("check")[0] == 0
    assert env.run("check", "--json")[0] == 0
    assert [snapshot(p) for p in watched] == before


def test_check_does_not_create_the_agentcellar_home(env):
    no_agents(env)
    assert not env.cellar.exists()
    code, out, _ = env.run("check")
    assert code == 0 and "No agents are registered" in out
    assert not env.cellar.exists()
    assert env.run("check", "--report", str(env.root / "r.txt"))[0] == 0
    assert not env.cellar.exists()


def test_check_runs_no_program(env, monkeypatch):
    fixture_home(env)

    def refuse(*args, **kwargs):
        raise AssertionError("check started a program")

    for name in ("Popen", "run", "call", "check_call", "check_output"):
        monkeypatch.setattr(subprocess, name, refuse)
    monkeypatch.setattr(os, "system", refuse)
    assert env.run("check")[0] == 0
    src = Path(__file__).parent.parent / "src" / "agentcellar"
    for name in ("quality.py", "quality_rules.py"):
        text = (src / name).read_text(encoding="utf-8")
        assert "subprocess" not in text and "os.system" not in text and "Popen" not in text


def test_check_hostile_names_exit_0(env):
    folder = make_folder(env.root / "odd", {"x.md": claude_text("a\\u001b[31mb", "d")})
    make_folder(folder, {"y.md": '---\nname: "v\\x1b[2Jz"\ndescription: "q\\x07"\n---\nbody\n'})
    assert env.run("sources", "add", str(folder))[0] == 0
    os.chdir(make_folder(env.root / "work", {}))
    for args in (["check"], ["check", "--json"]):
        code, out, _ = env.run(*args)
        assert code == 0 and "\x1b" not in out and "\x07" not in out
