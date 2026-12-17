"""Codex trust state and the hidden-file notes (ADR 0015): reading, warnings, and read-only."""

import builtins
import html
import io
import json
import os
import re
import sys
from pathlib import Path

import pytest

from agentcellar import ui
from agentcellar.cellar_files import CellarFiles
from agentcellar.locations import PLAN_TRUST_NOTE, TRUST_WARNING
from agentcellar.locations_fs import FsProbe, read_locations
from agentcellar.replica_files import gather
from agentcellar.replicate import Request, build_plan
from agentcellar.sources import agentcellar_home
from agentcellar.ui_pages import plan_sections
from conftest import claude_text, codex_text, make_folder, snapshot

GOLDEN = Path(__file__).parent / "golden" / "trust"
STATES = ("trusted", "not trusted", "unknown")
UNKNOWN_WARNING = "Trust could not be read. " + TRUST_WARNING


def config_text(root: Path, state: str) -> str:
    if state == "trusted":
        return f'[projects."{root}"]\ntrust_level = "trusted"\n'
    if state == "not trusted":
        return f'[projects."{root}"]\ntrust_level = "untrusted"\n'
    return "projects = [[[\n"  # malformed


def project(env, monkeypatch, state: str) -> Path:
    """A repository with one Codex project agent, the current directory, and a Codex config."""
    repo = env.root / "repo"
    make_folder(repo / ".git", {})
    make_folder(repo / ".codex" / "agents", {"c.toml": codex_text("c")})
    make_folder(env.home / ".codex", {"config.toml": config_text(repo, state)})
    monkeypatch.chdir(repo)
    return repo


def check_golden(env, name: str, text: str) -> None:
    shown = text.replace(str(env.root), "<root>")
    path = GOLDEN / name
    if os.environ.get("REGENERATE_GOLDEN"):  # a maintainer's switch, never set in CI
        path.parent.mkdir(exist_ok=True)
        path.write_text(shown, encoding="utf-8")
    assert shown == path.read_text(encoding="utf-8")


# -- reading the configuration -----------------------------------------------------------------


def trust_of(tmp_path: Path, config: str | bytes | None, root: str = "/w/app") -> str:
    path = tmp_path / "config.toml"
    if config is not None:
        path.write_bytes(config.encode() if isinstance(config, str) else config)
    return FsProbe(set(), path).trust(root)


@pytest.mark.parametrize(
    ("config", "expected"),
    [
        ('[projects."/w/app"]\ntrust_level = "trusted"\n', "trusted"),
        ('[projects."/w/app/"]\ntrust_level = "trusted"\n', "trusted"),
        ('[projects."/w/app"]\ntrust_level = "untrusted"\n', "not trusted"),
        ('[projects."/w/app"]\nother = 1\n', "not trusted"),
        ('[projects."/w/other"]\ntrust_level = "trusted"\n', "not trusted"),
        ('[projects."/w"]\ntrust_level = "trusted"\n', "not trusted"),  # no parent match
        ("model = 'x'\n", "not trusted"),
        (None, "not trusted"),  # no file
        ("projects = [[[\n", "unknown"),
        (b"\xff\xfe\x00bad", "unknown"),
        ('projects = "yes"\n', "unknown"),
        ('[projects]\n"/w/app" = "trusted"\n', "unknown"),
        ('[projects."/w/app"]\ntrust_level = 1\n', "unknown"),
    ],
)
def test_the_trust_state_from_the_configuration(tmp_path, config, expected):
    assert trust_of(tmp_path, config) == expected


def test_an_unreadable_configuration_is_unknown(tmp_path):
    (tmp_path / "config.toml").mkdir()  # reading a folder fails with an OS error
    assert FsProbe(set(), tmp_path / "config.toml").trust("/w/app") == "unknown"


def test_the_resolved_root_matches_too(tmp_path):
    real = make_folder(tmp_path / "real", {})
    (tmp_path / "link").symlink_to(real, target_is_directory=True)
    (tmp_path / "config.toml").write_text(
        f'[projects."{real}"]\ntrust_level = "trusted"\n', encoding="utf-8"
    )
    assert FsProbe(set(), tmp_path / "config.toml").trust(str(tmp_path / "link")) == "trusted"


def test_codex_home_chooses_the_configuration_and_an_empty_one_does_not(env, monkeypatch):
    repo = project(env, monkeypatch, "trusted")
    orca = make_folder(env.root / "orca", {"config.toml": config_text(repo, "not trusted")})
    here = read_locations(None, env.home, repo, {"CODEX_HOME": str(orca)})
    assert {p.trust for p in here.places if p.trust} == {"not trusted"}
    empty = read_locations(None, env.home, repo, {"CODEX_HOME": ""})
    assert {p.trust for p in empty.places if p.trust} == {"trusted"}


def test_trust_read_never_writes(env, monkeypatch):
    repo = project(env, monkeypatch, "trusted")
    config = env.home / ".codex" / "config.toml"
    before = (config.read_bytes(), config.stat().st_mtime_ns, snapshot(env.root))
    opened: list[tuple[str, str]] = []
    real_open = builtins.open

    def recording(file, mode="r", *args, **kwargs):
        if str(file) == str(config):
            opened.append((str(file), mode))
        return real_open(file, mode, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", recording)
    assert env.run("where")[0] == 0
    assert env.run("where", "--json")[0] == 0
    assert env.run("list")[0] == 0
    monkeypatch.undo()
    assert opened and {mode for _, mode in opened} == {"rb"}
    assert (config.read_bytes(), config.stat().st_mtime_ns) == before[:2]
    assert not [p for p in env.root.rglob("config.toml*") if p != config]
    assert repo.exists()


def test_only_trust_values_used(env, monkeypatch):
    repo = project(env, monkeypatch, "trusted")
    secret = "SECRET-VALUE-1"
    (env.home / ".codex" / "config.toml").write_text(
        f'model = "{secret}"\n[mcp_servers.s]\ncommand = "x"\nenv = {{ TOKEN = "{secret}" }}\n'
        f'[projects."x"]\nother = "{secret}"\n'
        f'[projects."{repo}"]\ntrust_level = "trusted"\nnote = "{secret}"\n',
        encoding="utf-8",
    )
    assert env.run("sources", "add", str(repo / ".codex" / "agents"))[0] == 0
    _, text, _ = env.run("where")
    _, data, _ = env.run("where", "--json")
    _, listed, _ = env.run("list")
    _, listed_json, _ = env.run("list", "--json")
    status, page = (
        ui.route("/setup", agentcellar_home())[0],
        ui.route("/setup", agentcellar_home())[2].decode("utf-8"),
    )
    assert status == 200 and "trusted" in page
    for output in (text, data, listed, listed_json, page):
        assert secret not in output
    assert json.loads(data)["places"]  # still a normal answer


# -- where and list ------------------------------------------------------------------------------


@pytest.mark.parametrize("state", STATES)
def test_where_and_list_warn_once_unless_trusted(env, monkeypatch, state):
    project(env, monkeypatch, state)
    wanted = {"trusted": "", "not trusted": TRUST_WARNING, "unknown": UNKNOWN_WARNING}[state]
    for command in (["where"], ["list"]):
        _, out, err = env.run(*command)
        assert err == ""
        assert out.count(TRUST_WARNING) == (0 if state == "trusted" else 1)
        assert (wanted in out) if wanted else True
    assert f"trust: {state}" in env.run("where")[1]
    places = json.loads(env.run("where", "--json")[1])["places"]
    assert [p["trust"] for p in places if p["tool"] == "codex" and p["reason"] == "project"] == [
        state
    ]


def test_where_names_no_trust_for_the_personal_folder(env, monkeypatch):
    project(env, monkeypatch, "trusted")
    make_folder(env.home / ".codex" / "agents", {"p.toml": codex_text("p")})
    places = json.loads(env.run("where", "--json")[1])["places"]
    assert [p["trust"] for p in places if p["reason"] == "user" and p["tool"] == "codex"] == [None]


# -- replicate, init and the page ----------------------------------------------------------------


def replication_world(env, monkeypatch, state: str) -> Path:
    repo = project(env, monkeypatch, state)
    source = make_folder(env.root / "claude", {"code-reviewer.md": claude_text("code-reviewer")})
    assert env.run("sources", "add", str(source))[0] == 0
    return repo / ".codex" / "agents"


def plan_text(env, target: Path) -> str:
    code, out, err = env.run(
        "replicate", "code-reviewer", "--to", "codex", "--target-dir", str(target), "--dry-run"
    )
    assert code == 0, err
    return out


@pytest.mark.parametrize("state", STATES)
def test_plan_golden(env, monkeypatch, state):
    target = replication_world(env, monkeypatch, state)
    text = plan_text(env, target)
    check_golden(env, f"plan_{state.replace(' ', '_')}.txt", text)
    assert (TRUST_WARNING in text) == (state != "trusted")
    assert (PLAN_TRUST_NOTE in text) == (state != "trusted")


def test_the_plan_says_so_before_the_confirmation(env, monkeypatch):
    target = replication_world(env, monkeypatch, "not trusted")
    monkeypatch.setattr(sys, "stdin", io.StringIO("n\n"))
    code, out, _ = env.run(
        "replicate", "code-reviewer", "--to", "codex", "--target-dir", str(target)
    )
    assert code == 1 and "nothing written" in out
    assert 0 <= out.index(TRUST_WARNING) < out.index("Write these files?")


def test_a_personal_target_has_no_trust_warning(env, monkeypatch):
    replication_world(env, monkeypatch, "not trusted")
    personal = make_folder(env.home / ".codex" / "agents", {})
    assert TRUST_WARNING not in plan_text(env, personal)


@pytest.mark.parametrize("state", STATES)
def test_the_page_shows_the_same_warning(env, monkeypatch, state):
    target = replication_world(env, monkeypatch, state)
    inputs = gather(agentcellar_home(), CellarFiles(agentcellar_home()), request(target)).inputs
    body = "".join(plan_sections(build_plan(inputs)))
    section = re.search(r"<h2>Warnings</h2>.*?</ul>", body, re.S)
    text = section.group(0) if section else ""
    check_golden(env, f"preview_{state.replace(' ', '_')}.html", text)
    assert (TRUST_WARNING in text) == (state != "trusted")


def request(target: Path) -> Request:
    return Request("code-reviewer", "codex", "claude", str(target))


def test_the_preview_of_the_default_target_has_no_trust_warning(env, monkeypatch):
    replication_world(env, monkeypatch, "not trusted")
    env.run("adopt", "code-reviewer")
    body = ui.route("/agent/claude/code-reviewer/to/codex", agentcellar_home())[2].decode()
    assert "Preview only" in body and TRUST_WARNING not in body


@pytest.mark.parametrize("state", STATES)
def test_init_mentions_it_and_asks_nothing_new(env, monkeypatch, state):
    project(env, monkeypatch, state)
    code, out, _ = env.run("init", "--dry-run", "--skip-mcp")
    assert code == 0
    check_golden(env, f"init_{state.replace(' ', '_')}.txt", out)
    assert (TRUST_WARNING in out) == (state != "trusted")
    assert out.count("register ") == 1  # the one folder step, no step for the trust


def test_init_does_not_mention_trust_without_a_codex_project_folder(env, monkeypatch):
    monkeypatch.chdir(make_folder(env.root / "work", {}))
    assert TRUST_WARNING not in env.run("init", "--dry-run", "--skip-mcp")[1]


# -- hidden files --------------------------------------------------------------------------------

HIDDEN = {
    "developer_instructions": (
        'name = "h"\ndescription = "d"\n',
        "Codex 0.171.0 hides this file without any message",
    ),
    "name": (
        'description = "d"\ndeveloper_instructions = "i"\n',
        "Codex may hide it too (inferred)",
    ),
    "description": (
        'name = "h"\ndeveloper_instructions = "i"\n',
        "Codex may hide it too (inferred)",
    ),
}


@pytest.mark.parametrize("key", HIDDEN)
def test_a_file_missing_a_key_is_skipped_and_said_so_everywhere(env, monkeypatch, key):
    text, note = HIDDEN[key]
    repo = project(env, monkeypatch, "trusted")
    make_folder(repo / ".codex" / "agents", {"hidden.toml": text})
    assert env.run("sources", "add", str(repo / ".codex" / "agents"))[0] == 0
    reason = f"missing required key '{key}'"
    _, where, _ = env.run("where")
    _, listed, _ = env.run("list")
    page = ui.route("/setup", agentcellar_home())[2].decode("utf-8")
    for output in (where, listed, html.unescape(page)):
        assert reason in output
        assert note in output
    assert "hidden.toml" in where and "hidden.toml" in listed


# -- which copy wins, subfolders --------------------------------------------------------------


def test_list_marks_the_codex_copy_in_use_and_the_shadowed_one(env, monkeypatch):
    repo = project(env, monkeypatch, "trusted")
    personal = make_folder(env.home / ".codex" / "agents", {"c.toml": codex_text("c")})
    for folder in (repo / ".codex" / "agents", personal):
        assert env.run("sources", "add", str(folder))[0] == 0
    out = env.run("list")[1]
    assert "used by Codex, verified (Codex 0.171.0, 2026-12-17)" in out
    assert f"shadowed by {repo / '.codex' / 'agents' / 'c.toml'}, verified" in out
    assert "used by Claude Code" not in out


def test_where_counts_a_personal_subfolder_and_says_it_is_inferred(env, monkeypatch):
    make_folder(env.home / ".codex" / "agents" / "team", {"t.toml": codex_text("t")})
    monkeypatch.chdir(make_folder(env.root / "work", {}))
    out = env.run("where")[1]
    assert f"{env.home}/.codex/agents (user): 1 agent, not registered" in out
    assert "Inferred: a root without .git, subfolders of the personal folder" in out


def test_the_hyphen_warning_is_gone_from_the_plan(env, monkeypatch):
    target = replication_world(env, monkeypatch, "trusted")
    assert "acceptance of hyphens" not in plan_text(env, target)
