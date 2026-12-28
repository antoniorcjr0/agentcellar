"""The default target of `replicate` follows CODEX_HOME and CLAUDE_CONFIG_DIR (POC-11 R1, R2)."""

import ast
import re
import sys
from pathlib import Path

import pytest

from agentcellar.cellar_files import CellarFiles
from agentcellar.locations import TRUST_WARNING
from agentcellar.replica_files import gather
from agentcellar.replicate import Request, build_plan
from agentcellar.sources import agentcellar_home
from agentcellar.ui_pages import plan_sections
from conftest import claude_text, codex_text, make_folder
from test_mcp_server import call

SRC = Path(__file__).resolve().parent.parent / "src" / "agentcellar"
# to-platform: (variable, default folder under home, source platform, source file)
CASES = {
    "codex": ("CODEX_HOME", ".codex", "claude", "doc-writer.md", claude_text("doc-writer")),
    "claude": (
        "CLAUDE_CONFIG_DIR",
        ".claude",
        "codex",
        "doc-writer.toml",
        codex_text("doc-writer"),
    ),
}


def world(env, to: str, variable_set: bool, monkeypatch) -> Path:
    """One registered source agent; returns the folder the plan must name."""
    variable, default, _, file, text = CASES[to]
    folder = make_folder(env.root / "src", {file: text})
    assert env.run("sources", "add", str(folder))[0] == 0
    if variable_set:
        elsewhere = env.root / "elsewhere" / "tool-home"
        monkeypatch.setenv(variable, str(elsewhere))
        return elsewhere / "agents"
    return env.home / default / "agents"


def request(to: str) -> Request:
    return Request("doc-writer", to, CASES[to][2])  # type: ignore[arg-type]


@pytest.mark.parametrize("variable_set", [True, False])
@pytest.mark.parametrize("to", ["codex", "claude"])
def test_the_cli_plan_names_the_folder_and_why(env, monkeypatch, to, variable_set):
    target = world(env, to, variable_set, monkeypatch)
    code, out, err = env.run("replicate", "doc-writer", "--to", to, "--dry-run")
    assert code == 0, err
    suffix = ".toml" if to == "codex" else ".md"
    assert f"create {target / ('doc-writer' + suffix)}" in out
    assert (f"the target folder comes from {CASES[to][0]}" in out) == variable_set


@pytest.mark.parametrize("variable_set", [True, False])
@pytest.mark.parametrize("to", ["codex", "claude"])
def test_the_mcp_plan_uses_the_same_folder(env, monkeypatch, to, variable_set):
    target = world(env, to, variable_set, monkeypatch)
    result = call(env, "plan_replication", name="doc-writer", to=to)
    assert str(target) in result["plan"]


@pytest.mark.parametrize("variable_set", [True, False])
@pytest.mark.parametrize("to", ["codex", "claude"])
def test_the_web_preview_uses_the_same_folder(env, monkeypatch, to, variable_set):
    target = world(env, to, variable_set, monkeypatch)
    inputs = gather(agentcellar_home(), CellarFiles(agentcellar_home()), request(to)).inputs
    assert inputs.target_folder == str(target)
    assert str(target) in "".join(plan_sections(build_plan(inputs)))


def test_target_dir_still_overrides(env, monkeypatch):
    world(env, "codex", True, monkeypatch)
    chosen = env.root / "chosen"
    code, out, _ = env.run(
        "replicate", "doc-writer", "--to", "codex", "--target-dir", str(chosen), "--dry-run"
    )
    assert code == 0 and f"create {chosen / 'doc-writer.toml'}" in out
    assert "comes from" not in out


def test_an_empty_variable_counts_as_unset(env, monkeypatch):
    target = world(env, "codex", False, monkeypatch)
    monkeypatch.setenv("CODEX_HOME", "")
    assert str(target) in env.run("replicate", "doc-writer", "--to", "codex", "--dry-run")[1]


# -- R2: the trust warning is for project folders only ----------------------------------------


def trust_world(env, monkeypatch, variable_set: bool) -> Path:
    target = world(env, "codex", variable_set, monkeypatch)
    home = target.parent if variable_set else env.home / ".codex"
    make_folder(home, {"config.toml": ""})  # no trust entry at all: a project would be untrusted
    monkeypatch.chdir(env.root)
    monkeypatch.setattr(sys, "stdin", None)
    return target


@pytest.mark.parametrize("variable_set", [True, False])
def test_a_personal_target_never_gets_the_trust_warning(env, monkeypatch, variable_set):
    trust_world(env, monkeypatch, variable_set)
    _, out, _ = env.run("replicate", "doc-writer", "--to", "codex", "--dry-run")
    assert TRUST_WARNING not in out
    assert "trusted" not in out.replace("until the project is trusted", "")


@pytest.mark.parametrize("variable_set", [True, False])
def test_where_gives_the_personal_folder_no_trust_state(env, monkeypatch, variable_set):
    target = trust_world(env, monkeypatch, variable_set)
    make_folder(target, {"x.toml": codex_text("x")})
    code, out, _ = env.run("where")
    assert code == 0
    line = next(ln for ln in out.splitlines() if str(target) in ln or "$CODEX_HOME/agents" in ln)
    assert "trust" not in line and TRUST_WARNING not in out


def test_a_project_target_still_gets_the_warning(env, monkeypatch):
    world(env, "codex", True, monkeypatch)
    repo = make_folder(env.root / "repo" / ".git", {}).parent
    project = repo / ".codex" / "agents"
    code, out, _ = env.run(
        "replicate", "doc-writer", "--to", "codex", "--target-dir", str(project), "--dry-run"
    )
    assert code == 0 and TRUST_WARNING in out


# -- no fixed home path outside the locations model -------------------------------------------


FIXED_FOLDER = re.compile(r"(?<![A-Za-z0-9-])\.(claude|codex)(?![A-Za-z0-9_-])")


def test_no_fixed_tool_folder_outside_the_locations_model():
    """Any string with a `.claude` or `.codex` path part, alone or inside a longer path or an
    f-string, is a fixed tool folder. Docstrings and comments may name them."""
    # mapping.py lists words to look for in an agent body; it builds no path
    allowed = {"locations.py", "init_env.py", "mapping.py"}
    offenders = []
    for path in SRC.glob("*.py"):
        if path.name in allowed:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        docstrings = {
            id(node.body[0].value)
            for node in ast.walk(tree)
            if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
            and node.body
            and isinstance(node.body[0], ast.Expr)
        }
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if id(node) not in docstrings and FIXED_FOLDER.search(node.value):
                    offenders.append((path.name, node.lineno, node.value))
    assert offenders == []


@pytest.mark.parametrize(
    "text", [".codex", "~/.codex/agents", "{home}/.claude/agents", ".codex/agents", "x/.claude"]
)
def test_the_fixed_folder_pattern_catches_the_ways_to_build_a_path(text):
    assert FIXED_FOLDER.search(text)
    assert not FIXED_FOLDER.search("codex-home claude.md")
