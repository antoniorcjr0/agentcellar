"""`agentcellar promote`: plan, confirmation, write, conflicts, never touching (ADR 0019)."""

import io
import json
import re
import sys
from pathlib import Path

import pytest

from conftest import claude_text, codex_text, make_folder, snapshot

CLAUDE = claude_text("team-lead", "Leads the team.", "Lead.\r\nKeep this exact.\n")
CODEX = codex_text("doc-writer", "Writes documentation.")


class Promoter:
    def __init__(self, env, monkeypatch):
        self.env = env
        self.monkeypatch = monkeypatch

    def run(self, *args: str, stdin: str = "") -> tuple[int, str, str]:
        self.monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
        return self.env.run(*args)


@pytest.fixture
def pro(env, monkeypatch):
    return Promoter(env, monkeypatch)


def project(env, platform: str, name: str, text: str) -> Path:
    folder = env.root / "work" / f"proj-{platform}" / f".{platform}" / "agents"
    suffix = ".md" if platform == "claude" else ".toml"
    make_folder(folder, {f"{name}{suffix}": text})
    assert env.run("sources", "add", str(folder))[0] == 0
    return folder / f"{name}{suffix}"


def manifest(env) -> list[dict]:
    return json.loads((env.cellar / "manifest.json").read_text(encoding="utf-8"))["files"]


def outside_cellar(env) -> dict[str, str]:
    return {k: v for k, v in snapshot(env.root).items() if not k.startswith("cellar")}


def user_folder(env, tool: str, variable: bool) -> Path:
    if not variable:
        return env.home / f".{tool}" / "agents"
    return env.root / f"{tool}-elsewhere" / "agents"


@pytest.fixture(params=[False, True], ids=["default-folder", "variable-folder"])
def variable(request, env, monkeypatch) -> bool:
    if request.param:
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(env.root / "claude-elsewhere"))
        monkeypatch.setenv("CODEX_HOME", str(env.root / "codex-elsewhere"))
    return request.param


CASES = {
    "claude-to-claude": ("claude", CLAUDE, "team-lead", "claude", ".md"),
    "codex-to-codex": ("codex", CODEX, "doc-writer", "codex", ".toml"),
    "claude-to-codex": ("claude", CLAUDE, "team-lead", "codex", ".toml"),
    "codex-to-claude": ("codex", CODEX, "doc-writer", "claude", ".md"),
}


# -- R1 ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("case", CASES)
def test_promote_plans_applies_and_is_idempotent(env, pro, variable, case):
    platform, text, name, to, suffix = CASES[case]
    source = project(env, platform, name, text)
    target = user_folder(env, to, variable) / f"{name}{suffix}"
    before = outside_cellar(env)

    code, out, err = pro.run("promote", name, "--to", to, "--dry-run")
    assert code == 0, err
    assert f"create {target}" in out
    assert outside_cellar(env) == before  # dry run writes nothing
    assert "trust" not in out.lower()

    code, out, err = pro.run("promote", name, "--to", to, "--yes")
    assert code == 0, err
    assert target.is_file()
    if platform == to:
        assert target.read_bytes() == source.read_bytes()  # byte for byte
    assert [e["path"] for e in manifest(env)] == [str(target)]
    assert source.exists()  # the project copy stays

    code, out, _ = pro.run("promote", name, "--to", to, "--yes")
    assert code == 0
    assert "nothing to do" in out
    assert len(manifest(env)) == 1


def test_to_defaults_to_the_platform_of_the_agent(env, pro):
    source = project(env, "claude", "team-lead", CLAUDE)
    code, out, err = pro.run("promote", "team-lead", "--yes")
    assert code == 0, err
    copy = env.home / ".claude" / "agents" / "team-lead.md"
    assert copy.read_bytes() == source.read_bytes()
    assert not (env.home / ".codex").exists()


def test_the_plan_lists_exactly_the_files(env, pro):
    project(env, "claude", "team-lead", CLAUDE)
    _, out, _ = pro.run("promote", "team-lead", "--dry-run")
    files = out.split("files:\n")[1].splitlines()
    created = [line.split(maxsplit=1)[1] for line in files if line.startswith("  ")]
    cellar = re.escape(str(env.cellar))
    key = r"team-lead--[0-9a-f]{64}"
    patterns = [
        rf"{cellar}/history/agents/claude/{key}/v1\.json",
        rf"{cellar}/history/agents/claude/{key}/v1\.md",
        rf"{cellar}/agents/claude/{key}\.md",
        re.escape(str(env.home / ".claude")),
        re.escape(str(env.home / ".claude" / "agents")),
        re.escape(str(env.home / ".claude" / "agents" / "team-lead.md")),
        re.escape(str(env.cellar / "manifest.json")),
    ]
    assert len(created) == len(patterns)
    for path, pattern in zip(created, patterns, strict=True):
        assert re.fullmatch(pattern, path), path
    assert "the project copy stays where it is" in out
    assert "still wins over the user copy" in out
    assert "verified, Claude Code docs, 2026-12-17" in out


def test_the_codex_plan_has_no_precedence_claim(env, pro):
    project(env, "codex", "doc-writer", CODEX)
    _, out, _ = pro.run("promote", "doc-writer", "--dry-run")
    assert "still wins" not in out
    assert "trust" not in out.lower()


def test_name_on_both_platforms_needs_a_platform_or_to(env, pro):
    project(env, "claude", "both", claude_text("both"))
    project(env, "codex", "both", codex_text("both"))
    code, _, err = pro.run("promote", "both", "--dry-run")
    assert code == 1
    assert "--platform" in err
    code, out, _ = pro.run("promote", "both", "--to", "codex", "--dry-run")
    assert code == 0
    assert "promote claude 'both' to codex" in out


def test_unknown_name_is_an_error(env, pro):
    code, _, err = pro.run("promote", "ghost")
    assert code == 1
    assert "no agent named 'ghost'" in err


def test_promote_does_not_pair_the_agent_on_the_other_platform(env, pro):
    project(env, "claude", "team-lead", CLAUDE)
    assert pro.run("promote", "team-lead", "--yes")[0] == 0
    _, out, _ = pro.run("status")
    assert "replicate team-lead --to codex" in out


# -- R2 ---------------------------------------------------------------------------------------


def test_same_name_different_content_is_refused_with_the_diff_command(env, pro):
    source = project(env, "claude", "team-lead", CLAUDE)
    other = make_folder(
        env.home / ".claude" / "agents", {"team-lead.md": claude_text("team-lead", "Other.")}
    )
    before = outside_cellar(env)
    code, out, _ = pro.run("promote", "team-lead", "--yes")
    assert code == 1
    assert f"diff -u {source} {other / 'team-lead.md'}" in out
    assert "Rename the agent" in out
    assert outside_cellar(env) == before
    assert not (env.cellar / "manifest.json").exists()


def test_same_content_already_there_is_nothing_to_do(env, pro):
    source = project(env, "claude", "team-lead", CLAUDE)
    make_folder(env.home / ".claude" / "agents", {"team-lead.md": CLAUDE})
    before = outside_cellar(env)
    code, out, _ = pro.run("promote", "team-lead", "--yes")
    assert code == 0
    assert "nothing to do" in out
    assert outside_cellar(env) == before
    assert source.exists()
    assert not (env.cellar / "manifest.json").exists()


def test_same_content_under_another_file_name_is_nothing_to_do(env, pro):
    project(env, "claude", "team-lead", CLAUDE)
    make_folder(env.home / ".claude" / "agents", {"renamed.md": CLAUDE})
    code, out, _ = pro.run("promote", "team-lead", "--yes")
    assert code == 0
    assert "nothing to do" in out
    assert not (env.home / ".claude" / "agents" / "team-lead.md").exists()


def test_a_same_name_agent_in_a_claude_subfolder_is_a_conflict(env, pro):
    project(env, "claude", "team-lead", CLAUDE)
    other = make_folder(
        env.home / ".claude" / "agents" / "team", {"lead.md": claude_text("team-lead", "Other.")}
    )
    before = outside_cellar(env)
    code, out, _ = pro.run("promote", "team-lead", "--yes")
    assert code == 1
    assert f"{other / 'lead.md'} holds the same name" in out
    assert outside_cellar(env) == before
    assert not (env.home / ".claude" / "agents" / "team-lead.md").exists()


def test_a_different_file_at_the_name_wins_over_an_identical_twin(env, pro):
    project(env, "claude", "team-lead", CLAUDE)
    agents = make_folder(
        env.home / ".claude" / "agents",
        {"renamed.md": CLAUDE, "team-lead.md": claude_text("team-lead", "Other.")},
    )
    before = outside_cellar(env)
    code, out, _ = pro.run("promote", "team-lead", "--yes")
    assert code == 1
    assert "nothing to do" not in out
    assert f"{agents / 'team-lead.md'} already exists with different content" in out
    assert outside_cellar(env) == before


def test_an_edited_project_file_is_not_promoted_from_the_old_cellar_copy(env, pro):
    source = project(env, "claude", "team-lead", CLAUDE)
    assert pro.run("promote", "team-lead", "--yes")[0] == 0
    source.write_text(CLAUDE + "edited in the project\n", encoding="utf-8")
    before = outside_cellar(env)
    code, out, _ = pro.run("promote", "team-lead", "--yes")
    assert code == 1
    assert "nothing to do" not in out
    assert f"{source} differs from the cellar copy" in out
    assert "agentcellar adopt" in out
    assert outside_cellar(env) == before


def test_the_diff_hint_points_at_the_project_file(env, pro):
    source = project(env, "claude", "team-lead", CLAUDE)
    assert pro.run("adopt", "team-lead", "--platform", "claude")[0] == 0
    other = make_folder(env.home / ".claude" / "agents", {"team-lead.md": "---\nname: x\n---\n"})
    _, out, _ = pro.run("promote", "team-lead", "--dry-run")
    assert f"diff -u {source} {other / 'team-lead.md'}" in out


def test_promote_never_touches_a_foreign_file(env, pro):
    project(env, "claude", "team-lead", CLAUDE)
    foreign = env.home / ".claude" / "agents" / "team-lead.md"
    make_folder(foreign.parent, {"team-lead.md": "---\nname: x\ndescription: y\n---\nMine.\n"})
    before = outside_cellar(env)
    code, out, _ = pro.run("promote", "team-lead", "--yes")
    assert code == 1
    assert "blocked, nothing will be written" in out
    assert foreign.read_text(encoding="utf-8").endswith("Mine.\n")
    assert outside_cellar(env) == before


def test_promote_never_touches_an_owner_edited_file(env, pro):
    source = project(env, "claude", "team-lead", CLAUDE)
    assert pro.run("promote", "team-lead", "--yes")[0] == 0
    copy = env.home / ".claude" / "agents" / "team-lead.md"
    copy.write_text(CLAUDE + "edited by hand\n", encoding="utf-8")
    code, out, _ = pro.run("promote", "team-lead", "--yes")
    assert code == 1
    assert "edited since" in out
    assert copy.read_text(encoding="utf-8").endswith("edited by hand\n")
    assert source.read_bytes() == CLAUDE.encode()


def test_promote_never_touches_a_symlink(env, pro):
    project(env, "claude", "team-lead", CLAUDE)
    target = env.home / ".claude" / "agents" / "team-lead.md"
    target.parent.mkdir(parents=True)
    keep = env.root / "keep.md"
    keep.write_text("keep\n", encoding="utf-8")
    target.symlink_to(keep)
    code, _, _ = pro.run("promote", "team-lead", "--yes")
    assert code == 1
    assert keep.read_text(encoding="utf-8") == "keep\n"
    assert target.is_symlink()


@pytest.mark.parametrize("name", ["has space", "dotted.name", "a:b", "x" * 200])
def test_a_name_that_needs_encoding_is_blocked(env, pro, name):
    project(env, "claude", "odd", claude_text(name))
    code, out, _ = pro.run("promote", name, "--platform", "claude", "--yes")
    assert code == 1
    assert "cannot be written as a file name" in out
    assert not (env.home / ".claude").exists()


@pytest.mark.parametrize("name", ["../escape", "a/b", "..", "/abs"])
def test_hostile_names_never_leave_the_user_folder(env, pro, name):
    folder = env.root / "work" / ".claude" / "agents"
    make_folder(folder, {"hostile.md": f'---\nname: "{name}"\ndescription: d\n---\nBody.\n'})
    assert env.run("sources", "add", str(folder))[0] == 0
    before = outside_cellar(env)
    code, out, _ = pro.run("promote", name, "--platform", "claude", "--yes")
    assert code == 1
    assert "cannot be written as a file name" in out
    assert outside_cellar(env) == before
    assert not (env.root / "escape.md").exists()


# -- R3 ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("answer", ["", "n\n", "yes please\n"])
def test_promote_without_confirmation_writes_nothing(env, pro, answer):
    project(env, "claude", "team-lead", CLAUDE)
    before = outside_cellar(env)
    cellar_before = {k: v for k, v in snapshot(env.cellar).items() if k != "cellar.lock"}
    code, out, _ = pro.run("promote", "team-lead", stdin=answer)  # no terminal, no --yes
    assert code == 1
    assert "nothing written" in out
    assert outside_cellar(env) == before
    after = {k: v for k, v in snapshot(env.cellar).items() if k != "cellar.lock"}
    assert after == cellar_before
    assert not (env.cellar / "manifest.json").exists()


def test_promote_dry_run_with_yes_writes_nothing(env, pro):
    project(env, "codex", "doc-writer", CODEX)
    before = outside_cellar(env)
    cellar_before = {k: v for k, v in snapshot(env.cellar).items() if k != "cellar.lock"}
    code, out, _ = pro.run("promote", "doc-writer", "--to", "claude", "--dry-run", "--yes")
    assert code == 0
    assert "create" in out
    assert outside_cellar(env) == before
    assert {k: v for k, v in snapshot(env.cellar).items() if k != "cellar.lock"} == cellar_before
    assert not (env.cellar / "plans").exists()


def test_promote_with_a_typed_confirmation_writes(env, pro):
    project(env, "claude", "team-lead", CLAUDE)
    code, _, _ = pro.run("promote", "team-lead", stdin="y\n")
    assert code == 0
    assert (env.home / ".claude" / "agents" / "team-lead.md").is_file()


def test_the_change_after_the_plan_is_refused(env, pro):
    from agentcellar.cellar_files import CellarFiles
    from agentcellar.replica_files import apply_plan, make_plan, promote_request

    project(env, "claude", "team-lead", CLAUDE)
    store = CellarFiles(env.cellar)
    request = promote_request(env.cellar, store, "team-lead", None, None)
    plan = make_plan(env.cellar, store, request)
    make_folder(env.home / ".claude" / "agents", {"team-lead.md": "---\nname: z\n---\n"})
    with pytest.raises(Exception, match="changed since the plan|blocked"):
        apply_plan(env.cellar, store, request, plan.fingerprint, "0" * 32)
    assert (env.home / ".claude" / "agents" / "team-lead.md").read_text(
        encoding="utf-8"
    ) == "---\nname: z\n---\n"
