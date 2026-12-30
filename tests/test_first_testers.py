# ruff: noqa: F811
"""First-run polish for the first testers (ADR 0031): counts, find example, cellar line, help."""

import re
import shlex
import sys
from pathlib import Path

import pytest
import yaml

from agentcellar import cli
from agentcellar.cli import INSTALL_LINE, MAIN_COMMANDS, build_parser
from agentcellar.listing import count_text
from agentcellar.models import Agent
from agentcellar.onboarding import FIND_TASKS, cellar_line, pick_task
from conftest import claude_text, codex_text, make_folder
from test_init import Input, World, world  # noqa: F401
from test_one_command import fixture, run
from test_ui import get

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "agentcellar"
AGENTS_AND_FILES = "6 agents (7 files)"  # the fixture of test_one_command: deployer has two copies


def agent(name: str, description: str) -> Agent:
    return Agent(
        platform="claude",
        name=name,
        description=description,
        instructions="Do the job.",
        source_path=f"/x/{name}.md",
        content_hash="h" + name,
        native={},
    )


# -- R1: one way of counting --------------------------------------------------------------------


def test_count_text_is_one_number_when_equal():
    assert count_text(3, 3) == "3 agents"
    assert count_text(1, 1) == "1 agent"
    assert count_text(76, 90) == "76 agents (90 files)"
    assert count_text(1, 3) == "1 agent (3 files)"


def test_counts_are_the_same_everywhere(world):
    fixture(world)
    root = str(world.env.root)
    _, home, _ = run(world)
    assert f"AgentCellar: {AGENTS_AND_FILES} in 5 folders" in home
    _, start, _ = run(world, "start", "--dry-run", "--roots", root)
    assert f"Found: {AGENTS_AND_FILES}" in start
    _, init, _ = run(world, "init", "--dry-run", "--skip-mcp", "--roots", root)
    assert f"found: {AGENTS_AND_FILES}" in init
    _, scan, _ = run(world, "scan", root)
    assert f"found: {AGENTS_AND_FILES}" in scan
    _, listed, _ = run(world, "list")
    assert AGENTS_AND_FILES in listed.splitlines()
    _, shown, _ = run(world, "show", "deployer")
    assert "Files (2 files," in shown and "1 agent (2 files)" not in shown
    _, page = get("/", world.env.cellar)
    assert f"{AGENTS_AND_FILES}: " in page


def test_no_module_formats_agent_counts_itself():
    pattern = re.compile(r"\}\s+agents?\b|_plural\(.*agent")
    names = (
        "cli.py onboarding.py init_plan.py agent_map.py ui_pages.py ui_map.py ui_quality.py "
        "quality_view.py mcp_server.py"
    )
    offenders = [
        f"{name}:{number}"
        for name in names.split()
        for number, line in enumerate((SRC / name).read_text(encoding="utf-8").splitlines(), 1)
        if pattern.search(line)
    ]
    assert offenders == []


# -- R2: a natural find example -----------------------------------------------------------------


def test_find_example_is_the_first_task_with_a_hit(world):
    fixture(world)
    _, out, _ = run(world)
    assert 'agentcellar find "review a pull request"' in out or (
        "agentcellar find 'review a pull request'" in out
    )


def test_find_example_without_a_hit_is_the_first_task_and_claims_nothing():
    assert pick_task([]) == FIND_TASKS[0]
    assert pick_task([agent("zzqx", "quux quuxbar")]) == FIND_TASKS[0]


def test_find_example_skips_a_task_the_cellar_does_not_match():
    agents = [agent("writer", "Write release notes from the merged changes.")]
    assert pick_task(agents) == "write release notes"


def test_find_example_parses_with_the_real_parser(world):
    fixture(world)
    _, out, _ = run(world)
    line = next(ln for ln in out.splitlines() if "agentcellar find" in ln)
    words = shlex.split(line.strip())
    assert build_parser().parse_args(words[1:]).command == "find"
    assert all(shlex.split(f"agentcellar find {shlex.quote(t)}")[2] == t for t in FIND_TASKS)


def test_find_example_never_uses_a_description(world):
    make_folder(
        world.env.home / ".claude" / "agents", {"odd.md": claude_text("odd", "zzqx quuxbar")}
    )
    assert world.env.run("sources", "add", str(world.env.home / ".claude" / "agents"))[0] == 0
    _, home, _ = run(world)
    assert "zzqx" not in home
    _, start, _ = run(world, "start", "--yes", "--roots", str(world.env.root))
    assert "zzqx" not in start[start.index("How to use") :]


# -- R3: where the cellar lives -----------------------------------------------------------------


def test_cellar_line_uses_tilde_inside_home_and_full_path_outside():
    assert (
        cellar_line(Path("/u/me/.agentcellar"), Path("/u/me"))
        == "Your cellar is kept in ~/.agentcellar (change it with AGENTCELLAR_HOME)."
    )
    assert "kept in /elsewhere/cellar (" in cellar_line(Path("/elsewhere/cellar"), Path("/u/me"))


def test_cellar_line_in_start_home_and_where_with_the_variable_set(world):
    fixture(world)
    line = f"Your cellar is kept in {world.env.cellar} (change it with AGENTCELLAR_HOME)."
    for args in (("start", "--dry-run", "--roots", str(world.env.root)), (), ("where",)):
        _, out, _ = run(world, *args)
        assert out.count(line) == 1, args


def test_cellar_line_with_the_variable_unset_and_the_home_not_created(world, monkeypatch):
    monkeypatch.delenv("AGENTCELLAR_HOME")
    line = "Your cellar is kept in ~/.agentcellar (change it with AGENTCELLAR_HOME)."
    for args in (("start", "--dry-run", "--roots", str(world.env.root)), ("where",)):
        _, out, _ = run(world, *args)
        assert out.count(line) == 1, args
    assert not (world.env.home / ".agentcellar").exists()


# -- R4: the Codex home is printed in full once -------------------------------------------------


def test_where_prints_the_codex_home_in_full_once(world, monkeypatch):
    orca = make_folder(world.env.root / "orca" / "agents", {"o.toml": codex_text("o")}).parent
    make_folder(world.env.home / ".codex" / "agents", {"c.toml": codex_text("c")})
    monkeypatch.setenv("CODEX_HOME", str(orca))
    _, out, _ = run(world, "where")
    assert out.count(str(orca)) == 1
    assert "two Codex homes" in out and out.count("$CODEX_HOME/agents") >= 1


def test_scan_prints_the_codex_home_in_full_once(world, monkeypatch):
    orca = make_folder(world.env.root / "orca" / "agents", {"o.toml": codex_text("o")}).parent
    monkeypatch.setenv("CODEX_HOME", str(orca))
    _, out, _ = run(world, "scan", str(world.env.root))
    assert out.count(str(orca)) == 1 and "(CODEX_HOME)" in out


def test_home_counts_an_agent_under_codex_home_as_global(world, monkeypatch):
    orca = make_folder(world.env.root / "orca" / "agents", {"o.toml": codex_text("o")}).parent
    monkeypatch.setenv("CODEX_HOME", str(orca))
    assert world.env.run("sources", "add", str(orca / "agents"), "--platform", "codex")[0] == 0
    _, out, _ = run(world)
    assert "1 global" in out


# -- R5: --help fits ----------------------------------------------------------------------------


@pytest.mark.parametrize("columns", ["60", "80", "200"])
@pytest.mark.parametrize("flag", ["--help", "--help-all"])
def test_help_names_do_not_wrap(monkeypatch, capsys, columns, flag):
    monkeypatch.setenv("COLUMNS", columns)
    try:
        cli.main([flag])
    except SystemExit:  # --help exits
        pass
    lines = capsys.readouterr().out.splitlines()
    for name, summary in MAIN_COMMANDS.items():
        line = next(ln for ln in lines if ln.strip().startswith(name + " "))
        assert summary.split()[0] in line, (columns, flag, name)


# -- R6: the MCP question says what it changes --------------------------------------------------


def test_start_mcp_question_says_what_changes(world, monkeypatch):
    fixture(world)
    answers = []
    monkeypatch.setattr(cli, "ask", lambda q: answers.append(q) or "")
    steps = [
        type("S", (), {"target": t, "command": ["tool", "mcp", "add"], "undo": "tool mcp remove"})()
        for t in ("claude", "codex")
    ]
    cli.print_mcp_offer(steps)
    out = world.env.capsys.readouterr().out
    assert "settings" in out and "Claude Code" in out and "Codex" in out
    cli.print_mcp_offer(steps[1:])
    assert "settings of Codex," in world.env.capsys.readouterr().out
    assert "undo: tool mcp remove" in out
    assert cli.MCP_QUESTION.endswith("[y/N] ")


def test_start_mcp_empty_answer_registers_nothing(world, monkeypatch):
    fixture(world)
    executed = []
    monkeypatch.setattr(cli, "execute", lambda *a, **k: executed.append(a) or None)
    monkeypatch.setattr(sys, "stdin", Input("\n\n\n\n", True))
    cli.main(["start", "--roots", str(world.env.root)])
    assert not [a for a in executed if getattr(a[0], "kind", "") == "mcp"]


# -- R7, R8, R9, R10, R11: the tester package ----------------------------------------------------


def fenced_lines(text: str) -> list[str]:
    blocks = re.findall(r"```[a-z]*\n(.*?)```", text, re.S)
    stripped = [ln.strip() for b in blocks for ln in b.splitlines()]
    return [ln for ln in stripped if ln.startswith("agentcellar ")]


def test_testing_guide_commands_parse():
    text = (ROOT / "docs" / "TESTING.md").read_text(encoding="utf-8")
    parser = build_parser()
    lines = fenced_lines(text)
    assert lines
    for line in lines:
        try:
            parser.parse_args(shlex.split(line)[1:])
        except SystemExit as exit_:  # `--version` prints and exits with 0
            assert exit_.code == 0, line
    headings = re.findall(r"^## (.*)$", text, re.M)
    for wanted in (
        "Who this is for",
        "Prerequisites",
        "Install",
        "First run",
        "Five things to try",
        "What it never does without your yes",
        "Remove it completely",
        "What to tell us",
    ):
        assert wanted in headings, wanted
    verbs = {shlex.split(ln)[1] for ln in lines}
    assert {"list", "show", "find", "replicate", "ui"} <= verbs
    assert INSTALL_LINE in text
    assert "uv tool uninstall agentcellar" in text and "rm -rf ~/.agentcellar" in text
    assert "Windows is not supported yet" in text


def test_issue_template_is_valid():
    folder = ROOT / ".github" / "ISSUE_TEMPLATE"
    form = yaml.safe_load((folder / "tester-feedback.yml").read_text(encoding="utf-8"))
    assert {"name", "description", "body"} <= set(form)
    body = form["body"]
    kinds = [item["type"] for item in body]
    assert kinds.count("textarea") == 3 and kinds.count("input") == 3
    labels = " ".join(item["attributes"].get("label", "") for item in body)
    assert "Operating system" in labels and "Python version" in labels
    assert "agentcellar --version" in labels
    boxes = next(item for item in body if item["type"] == "checkboxes")
    assert "I removed personal paths from anything I pasted" in str(boxes)
    note = next(item for item in body if item["type"] == "markdown")
    assert "secrets" in note["attributes"]["value"]
    config = yaml.safe_load((folder / "config.yml").read_text(encoding="utf-8"))
    assert config["blank_issues_enabled"] is False and "contact_links" not in config


def test_ci_has_macos_job():
    ci = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    job = ci["jobs"]["test"]
    matrix = job["strategy"]["matrix"]
    assert {"os": "macos-latest", "python": "3.12"} in matrix["include"]
    assert matrix["python"] == ["3.11", "3.14"]
    assert "matrix.os" in job["runs-on"] and "ubuntu-latest" in job["runs-on"]
    steps = [s.get("name") for s in job["steps"]]
    assert {"Lint", "Type check", "Test"} <= set(steps)


def test_readme_has_a_try_it_section_near_the_top():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert text.index("## Try it") < text.index("## Why")
    section = text[text.index("## Try it") : text.index("## Why")]
    assert INSTALL_LINE in section and "\nagentcellar\n" in section
    assert "docs/TESTING.md" in section and "tester-feedback.yml" in section
    assert (
        "Proof of concept: expect rough edges. Linux and macOS; Windows is not supported yet."
        in section
    )
    assert "status-proof%20of%20concept" in text


PERSONAL = re.compile(r"(/home|/Users)/[^/\s]+/")
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def personal_data(text: str) -> list[str]:
    from test_repo_rules import EMAIL_ALLOWED

    found = [m.group(0) for m in PERSONAL.finditer(text)]
    return found + [m for m in EMAIL.findall(text) if m not in EMAIL_ALLOWED]


def test_shipped_text_has_no_personal_paths():
    files = [
        ROOT / "README.md",
        ROOT / "docs" / "TESTING.md",
        *(ROOT / ".github" / "ISSUE_TEMPLATE").glob("*.yml"),
    ]
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    alts = re.findall(r'alt="([^"]*)"', readme) + re.findall(r"!\[([^\]]*)\]", readme)
    offenders = [(f.name, personal_data(f.read_text(encoding="utf-8"))) for f in files]
    offenders = [o for o in offenders if o[1]] + [("alt", personal_data(a)) for a in alts]
    assert [o for o in offenders if o[1]] == []


def test_personal_path_check_has_a_positive_control():
    assert personal_data("see /" + "home/someone/x for it")
    assert personal_data("write to someone" + "@example.com")
    assert not personal_data("use ~/.agentcellar or <folder>")
