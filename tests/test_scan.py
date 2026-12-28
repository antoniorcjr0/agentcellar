"""`agentcellar scan`: golden output, JSON twin, and that it writes and runs nothing (ADR 0017)."""

import json
import os
import subprocess
from pathlib import Path

from conftest import claude_text, codex_text, make_folder, snapshot, without_hint

GOLDEN = Path(__file__).parent / "golden"
NOT_READ_LINE = "not read: managed settings, --agents, plugins\n"


def agents(holder: Path, files: dict[str, str], tool: str = ".claude") -> Path:
    return make_folder(holder / tool / "agents", files)


def typical(env) -> Path:
    """Two user agents, one project in git, one without git, one agent shared with the user."""
    agents(env.home, {"a.md": claude_text("a"), "b.md": claude_text("b")})
    agents(env.home, {"c.toml": codex_text("c")}, ".codex")
    work = env.root / "work"
    make_folder(work / "app" / ".git", {})
    agents(work / "app", {"a.md": claude_text("a"), "p.md": claude_text("p")})
    agents(work / "app", {"c.toml": codex_text("c", "Changed.")}, ".codex")
    agents(work / "plain", {"q.md": claude_text("q")})
    return work


def link_worktree(main: Path, linked: Path) -> None:
    """The files `git worktree add` leaves: a `.git` file, and a `commondir` in the main repo."""
    admin = main / ".git" / "worktrees" / linked.name
    make_folder(admin, {"commondir": "../..\n"})
    make_folder(linked, {".git": f"gitdir: {admin}\n"})


def worktrees(env) -> Path:
    root = env.root / "work"
    make_folder(root / "team" / ".git", {})
    link_worktree(root / "team", root / "team-wt")
    agents(root / "team", {"x.md": claude_text("x"), "y.md": claude_text("y")})
    agents(root / "team-wt", {"x.md": claude_text("x"), "y.md": claude_text("y", "Edited.")})
    agents(root / "team-wt", {"z.md": claude_text("z")})
    make_folder(root / "orphan" / ".git", {})
    for name in ("w2", "w1"):
        link_worktree(root / "orphan", root / name)
        agents(root / name, {"o.md": claude_text("o")})
    return root


def empty(env) -> Path:
    return make_folder(env.root / "work", {})


CASES = {"typical": typical, "worktrees": worktrees, "empty": empty}


def normalized(env, text: str) -> str:
    return text.replace(str(env.home), "<HOME>").replace(str(env.root), "<ROOT>")


def check_case(env, case):
    root = CASES[case](env)
    code, out, err = env.run("scan", str(root))
    assert (code, without_hint(err)) == (0, "")
    if os.environ.get("UPDATE_GOLDEN") == "1":
        (GOLDEN / f"scan_{case}.txt").write_text(normalized(env, out), encoding="utf-8")
    assert (GOLDEN / f"scan_{case}.txt").read_text(encoding="utf-8") == normalized(env, out)
    code, out, err = env.run("scan", str(root), "--json")
    assert (code, without_hint(err)) == (0, "")
    assert set(json.loads(out)) == {
        "roots",
        "global",
        "projects",
        "relations",
        "warnings",
        "not_read",
    }
    assert (GOLDEN / f"scan_{case}.json").read_text(encoding="utf-8") == normalized(env, out)


def test_scan_golden_typical(env):
    check_case(env, "typical")


def test_scan_golden_empty(env):
    check_case(env, "empty")


def test_scan_golden_worktrees(env):
    check_case(env, "worktrees")


def test_scan_text_ends_with_the_not_read_line(env):
    _, out, _ = env.run("scan", str(typical(env)))
    assert out.endswith(NOT_READ_LINE)
    sections = [line for line in out.splitlines() if not line.startswith(" ")]
    assert sections == [
        "Summary",
        "Roots",
        "Global",
        "Projects",
        "Relations",
        "Warnings",
        NOT_READ_LINE.strip(),
    ]


def test_scan_json_matches_text_counts(env):
    root = worktrees(env)
    _, text, _ = env.run("scan", str(root))
    _, raw, _ = env.run("scan", str(root), "--json")
    data = json.loads(raw)
    assert len(data["projects"]) == 2
    assert text.count("worktree copies") == len(data["projects"])
    for project in data["projects"]:
        assert f"worktree copies {len(project['worktree_copies'])}" in text
    for entry in data["global"]:
        n = entry["count"]
        assert f"{entry['path']}: {n} agent{'' if n == 1 else 's'}" in text
    for key in ("worktree_divergent", "worktree_only"):
        assert len(data["relations"][key]) == 1
    assert len(data["relations"]["identical"]) == 0 and len(data["relations"]["divergent"]) == 0
    assert "claude y: 1 worktree copy differs" in text and "claude z: worktree only" in text
    assert data["warnings"] == [] and data["not_read"] == [
        "managed settings",
        "--agents",
        "plugins",
    ]


def test_scan_counts_user_folders_even_without_a_root_that_holds_them(env):
    agents(env.home, {"a.md": claude_text("a")})
    _, out, _ = env.run("scan", str(empty(env)))
    assert f"Claude Code {env.home}/.claude/agents: 1 agent\n" in out


def test_scan_labels_claude_config_dir_as_inferred(env, monkeypatch):
    second = make_folder(env.root / "second", {})
    agents(second, {"z.md": claude_text("z")}, "")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(second))
    _, out, _ = env.run("scan", str(empty(env)))
    assert "(CLAUDE_CONFIG_DIR, inferred): 1 agent" in out


def test_a_user_folder_met_in_a_walk_is_global_not_a_project(env):
    agents(env.home, {"a.md": claude_text("a")})
    _, out, _ = env.run("scan", str(env.root))
    section = out.split("Projects\n")[1].split("Relations")[0]
    assert section == "  none\n"
    assert ": 1 agent\n" in out


def test_scan_writes_nothing(env):
    root = typical(env)
    env.run("sources", "add", str(root / "app" / ".claude" / "agents"))
    watched = (env.home, env.cellar, root)
    before = [snapshot(p) for p in watched]
    mtimes = [{p: p.stat().st_mtime_ns for p in w.rglob("*")} for w in watched]
    config = env.config.read_bytes()
    for args in (["scan", str(root)], ["scan", str(root), "--json"], ["scan", "--max-depth", "1"]):
        assert env.run(*args)[0] == 0
    assert [snapshot(p) for p in watched] == before
    assert [{p: p.stat().st_mtime_ns for p in w.rglob("*")} for w in watched] == mtimes
    assert env.config.read_bytes() == config


def test_scan_does_not_create_the_agentcellar_home(env):
    assert env.run("scan", str(empty(env)))[0] == 0
    assert not env.cellar.exists()


def test_scan_missing_root_exit_2(env):
    code, out, err = env.run("scan", str(env.root / "nowhere"))
    assert (code, out) == (2, "")
    assert "is not a folder" in err
    file = env.root / "file"
    file.write_text("x")
    assert env.run("scan", str(file))[0] == 2


def test_scan_bad_depth_exit_2(env):
    assert env.run("scan", "--max-depth", "-1")[0] == 2
    assert env.run("scan", "--max-depth", "x")[0] == 2


def test_scan_without_roots_uses_the_current_directory(env, monkeypatch):
    work = typical(env)
    monkeypatch.chdir(work)
    _, out, _ = env.run("scan")
    assert out.startswith("Summary\n") and f"Roots\n  {work}\n" in out


def test_scan_default_roots_are_the_existing_ones(env, monkeypatch):
    make_folder(env.home / "Projects", {})
    make_folder(env.home / "src", {})
    monkeypatch.chdir(env.root)
    _, out, _ = env.run("scan")
    assert f"Roots\n  {env.home}/Projects\n  {env.home}/src\nGlobal" in out


def test_scan_runs_no_program(env, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("scan started a program")

    for name in ("Popen", "run", "call", "check_call", "check_output"):
        monkeypatch.setattr(subprocess, name, refuse)
    monkeypatch.setattr(os, "system", refuse)
    assert env.run("scan", str(worktrees(env)))[0] == 0


def test_the_map_modules_do_not_import_subprocess():
    src = Path(__file__).parent.parent / "src" / "agentcellar"
    for name in ("agent_map.py", "map_fs.py"):
        text = (src / name).read_text(encoding="utf-8")
        assert "subprocess" not in text and "os.system" not in text and "Popen" not in text


def test_scan_hostile_folder_names_exit_0_in_text_and_json(env):
    root = env.root / "work"
    names = (b"with space", b"line\nbreak", b"-dash", b"bad\xffbyte")
    for index, name in enumerate(names):
        folder = os.path.join(os.fsencode(root), name, b".claude", b"agents")
        os.makedirs(folder)
        for file_name, description in (("a.md", "Same."), ("b.md", f"Differs {index}.")):
            text = claude_text(file_name[0], description)
            Path(os.fsdecode(folder), file_name).write_text(text, encoding="utf-8")
    code, out, err = env.run("scan", str(root))
    assert (code, without_hint(err)) == (0, "")
    assert "bad\\xffbyte" in out and "\\udc" not in out and "line break" in out
    assert "identical: claude a (4 copies)" in out and "divergent: claude b (4 copies)" in out
    code, raw, err = env.run("scan", str(root), "--json")
    assert (code, without_hint(err)) == (0, "")
    assert "udc" not in raw  # the JSON itself escapes a backslash, so look at the parsed value
    for key in ("identical", "divergent"):
        copies = json.loads(raw)["relations"][key][0]["copies"]
        assert any("bad\\xffbyte" in c["path"] and "bad\\xffbyte" in c["project"] for c in copies)


def test_scan_ignores_the_default_folder_a_variable_moved_away_from(env, monkeypatch):
    agents(env.home, {"old.toml": codex_text("old")}, ".codex")
    moved = make_folder(env.root / "moved", {})
    monkeypatch.setenv("CODEX_HOME", str(moved))
    _, out, _ = env.run("scan", str(empty(env)))
    assert f"Codex {moved}/agents (CODEX_HOME): 0 agents\n" in out
    assert ".codex/agents" not in out


def test_scan_prints_the_paths_only_with_verbose(env):
    root = worktrees(env)
    _, plain, _ = env.run("scan", str(root))
    _, verbose, _ = env.run("scan", str(root), "--verbose")
    wanted = str(root / "team-wt" / ".claude" / "agents" / "y.md")
    assert wanted not in plain and wanted in verbose
    assert plain.startswith("Summary\n")
