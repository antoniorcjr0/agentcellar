"""`agentcellar replicate` and the pairs in `status`: plan, confirmation, write, never touching."""

import hashlib
import io
import json
import os
import sys
from pathlib import Path

import pytest

from conftest import cellar_path, cellar_versions, claude_text, codex_text, make_folder, snapshot

GOLDEN = Path(__file__).parent / "golden" / "replicate"

CLAUDE_FULL = (
    "---\nname: code-reviewer\ndescription: Reviews pull requests for bugs.\nmodel: opus\n"
    "effort: high\ntools: Read, Grep\npermissionMode: plan\n---\n"
    "Review the diff. Use Read and Grep.\nSee CLAUDE.md.\n"
)
CODEX_FULL = (
    'name = "doc-writer"\ndescription = "Writes documentation."\nmodel = "gpt-x"\n'
    'model_reasoning_effort = "high"\ndeveloper_instructions = "Write docs. Run apply_patch."\n'
    'sandbox_mode = "read-only"\n[features]\nshell_tool = false\n'
)
CLAUDE_NEIGHBOUR = claude_text("docs-helper", "Writes documentation for projects.")
CODEX_NEIGHBOUR = codex_text("review-helper", "Reviews pull requests for bugs.")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def outside_home(env) -> dict[str, str]:
    return {k: v for k, v in snapshot(env.root).items() if not k.startswith("cellar")}


class Replicator:
    def __init__(self, env, monkeypatch):
        self.env = env
        self.monkeypatch = monkeypatch

    def run(self, *args: str, stdin: str = "") -> tuple[int, str, str]:
        self.monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
        return self.env.run(*args)


@pytest.fixture
def rep(env, monkeypatch):
    return Replicator(env, monkeypatch)


def claude_source(env, files: dict[str, str] | None = None) -> Path:
    folder = make_folder(env.root / "claude", files or {"code-reviewer.md": CLAUDE_FULL})
    assert env.run("sources", "add", str(folder))[0] == 0
    return folder


def codex_source(env, files: dict[str, str] | None = None) -> Path:
    folder = make_folder(env.root / "codex", files or {"doc-writer.toml": CODEX_FULL})
    assert env.run("sources", "add", str(folder))[0] == 0
    return folder


def manifest(env) -> list[dict]:
    return json.loads((env.cellar / "manifest.json").read_text(encoding="utf-8"))["files"]


# -- R1 ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "args",
    [
        ("replicate", "x"),
        ("replicate", "x", "--to", "gemini"),
        ("replicate", "x", "--to", "codex", "--platform", "codex"),
    ],
)
def test_replicate_arguments(env, rep, args):
    assert rep.run(*args)[0] == 2


GOLDEN_CASES = {
    "claude-to-codex-full": ("claude", CLAUDE_FULL, "code-reviewer", CODEX_NEIGHBOUR, "codex"),
    "claude-to-codex-minimal": ("claude", claude_text("tiny"), "tiny", None, "codex"),
    "codex-to-claude-full": ("codex", CODEX_FULL, "doc-writer", CLAUDE_NEIGHBOUR, "claude"),
    "codex-to-claude-minimal": ("codex", codex_text("tiny"), "tiny", None, "claude"),
}


@pytest.mark.parametrize("case", GOLDEN_CASES)
def test_plan_golden(env, rep, case):
    platform, text, name, neighbour, to = GOLDEN_CASES[case]
    suffix = ".md" if platform == "claude" else ".toml"
    folder = make_folder(env.root / platform, {f"{name}{suffix}": text})
    env.run("sources", "add", str(folder))
    target = env.root / "target"
    if neighbour:
        make_folder(target, {f"neighbour{'.md' if to == 'claude' else '.toml'}": neighbour})
    code, out, err = rep.run(
        "replicate", name, "--to", to, "--target-dir", str(target), "--dry-run"
    )
    assert code == 0, err
    shown = out.replace(str(env.root), "<root>")
    expected = (GOLDEN / f"{case}.txt").read_text(encoding="utf-8")
    assert shown == expected


def test_dry_run_writes_nothing(env, rep):
    claude_source(env)
    before = outside_home(env)
    cellar_before = snapshot(env.cellar)
    code, out, err = rep.run(
        "replicate", "code-reviewer", "--to", "codex", "--target-dir", str(env.root / "t"),
        "--dry-run", "--yes",
    )  # fmt: skip
    assert code == 0, err
    assert "create" in out
    assert outside_home(env) == before
    after = {k: v for k, v in snapshot(env.cellar).items() if k != "cellar.lock"}
    assert after == {k: v for k, v in cellar_before.items() if k != "cellar.lock"}
    assert not (env.cellar / "manifest.json").exists()
    assert not (env.cellar / "plans").exists()


@pytest.mark.parametrize("where", ["target-folder", "registered-source", "cellar"])
def test_same_normalized_name_on_target_blocks(env, rep, where):
    claude_source(env)
    target = env.root / "target"
    clash = codex_text("Code_Reviewer", "Another one.")
    if where == "target-folder":
        make_folder(target, {"clash.toml": clash})
    else:
        other = make_folder(env.root / "codex", {"clash.toml": clash})
        env.run("sources", "add", str(other))
        if where == "cellar":
            assert env.run("adopt", "Code_Reviewer")[0] == 0
            (other / "clash.toml").unlink()
            env.run("sources", "remove", str(other))
    before = outside_home(env)
    code, out, err = rep.run(
        "replicate", "code-reviewer", "--to", "codex", "--target-dir", str(target)
    )
    assert code == 1
    assert "already exists on codex" in out
    assert "Write these files" not in out
    assert not (target / "code-reviewer.toml").exists()
    assert not (env.cellar / "manifest.json").exists()
    assert outside_home(env).keys() == before.keys()


def test_blocked_dry_run_exits_1(env, rep):
    claude_source(env)
    target = make_folder(env.root / "target", {"code-reviewer.toml": codex_text("zzz")})
    code, out, _ = rep.run(
        "replicate", "code-reviewer", "--to", "codex", "--target-dir", str(target), "--dry-run"
    )
    assert code == 1
    assert "was not created by AgentCellar" in out


def test_source_choice_rules(env, rep):
    code, _, err = rep.run("replicate", "nothing", "--to", "codex")
    assert code == 1 and "no claude agent named" in err
    claude_source(env, {"a.md": claude_text("dup"), "b.md": claude_text("dup")})
    code, _, err = rep.run("replicate", "dup", "--to", "codex")
    assert code == 1 and "more than one" in err and "a.md" in err


# -- R2 ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("answer", ["", "\n", "n\n", "Y\n", "yes\n"])
def test_replicate_without_confirmation_writes_nothing(env, rep, answer):
    claude_source(env)
    before = outside_home(env)
    code, out, _ = rep.run(
        "replicate", "code-reviewer", "--to", "codex", "--target-dir", str(env.root / "t"),
        stdin=answer,
    )  # fmt: skip
    assert code == 1
    assert "nothing written" in out
    assert outside_home(env) == before
    assert not (env.cellar / "manifest.json").exists()
    assert not (env.cellar / "agents").exists()


def test_replicate_writes_file_and_manifest(env, rep):
    claude_source(env)
    target = env.root / "t"
    code, out, err = rep.run(
        "replicate", "code-reviewer", "--to", "codex", "--target-dir", str(target), stdin="y\n"
    )
    assert code == 0, err
    written = target / "code-reviewer.toml"
    (entry,) = manifest(env)
    assert entry["path"] == str(written.resolve())
    assert entry["sha256"] == sha(written)
    assert {"source_platform", "source_name", "cellar_version", "plan_id", "time"} <= entry.keys()
    assert (entry["source_platform"], entry["source_name"]) == ("claude", "code-reviewer")
    assert "Write these files? Type y to confirm: " in out
    assert [p.name for p in target.iterdir()] == ["code-reviewer.toml"]


def test_yes_skips_the_prompt(env, rep):
    claude_source(env)
    code, out, _ = rep.run(
        "replicate", "code-reviewer", "--to", "codex", "--target-dir", str(env.root / "t"), "--yes"
    )
    assert code == 0 and "Write these files" not in out
    assert (env.root / "t" / "code-reviewer.toml").is_file()


def test_replicate_creates_target_dir_only_when_planned(env, rep):
    claude_source(env)
    target = env.root / "a" / "b"
    code, out, _ = rep.run(
        "replicate", "code-reviewer", "--to", "codex", "--target-dir", str(target), "--dry-run"
    )
    assert f"create directory {target.parent}" in out and f"create directory {target}" in out
    assert not (env.root / "a").exists()
    assert (
        rep.run(
            "replicate", "code-reviewer", "--to", "codex", "--target-dir", str(target), "--yes"
        )[0]
        == 0
    )
    assert (target / "code-reviewer.toml").is_file()
    code, out, _ = rep.run(
        "replicate", "code-reviewer", "--to", "codex", "--target-dir", str(target), "--dry-run"
    )
    assert "create directory" not in out
    assert "update" in out


def test_replicate_never_touches_a_foreign_file(env, rep):
    claude_source(env)
    target = make_folder(env.root / "t", {"code-reviewer.toml": "mine = 1\n"})
    foreign = target / "code-reviewer.toml"
    os.utime(foreign, (1_000_000, 1_000_000))
    before = (foreign.read_bytes(), foreign.stat().st_mtime)
    code, out, _ = rep.run(
        "replicate", "code-reviewer", "--to", "codex", "--target-dir", str(target), "--yes"
    )
    assert code == 1
    assert str(foreign) in out and "not created by AgentCellar" in out
    assert (foreign.read_bytes(), foreign.stat().st_mtime) == before
    assert not (env.cellar / "manifest.json").exists()


def test_replicate_never_touches_a_symlink(env, rep):
    claude_source(env)
    target = make_folder(env.root / "t", {})
    (target / "code-reviewer.toml").symlink_to(env.root / "dangling")
    code, out, _ = rep.run(
        "replicate", "code-reviewer", "--to", "codex", "--target-dir", str(target), "--yes"
    )
    assert code == 1
    assert not (env.root / "dangling").exists()


def replicate_once(rep, target, *extra):
    return rep.run(
        "replicate", "code-reviewer", "--to", "codex", "--target-dir", str(target), "--yes", *extra
    )


def test_replicate_never_touches_an_owner_edited_file(env, rep):
    claude_source(env)
    target = env.root / "t"
    assert replicate_once(rep, target)[0] == 0
    created = target / "code-reviewer.toml"
    created.write_text(created.read_text() + "# mine\n", encoding="utf-8")
    edited = created.read_bytes()
    code, out, _ = replicate_once(rep, target)
    assert code == 1
    assert "edited since" in out
    assert created.read_bytes() == edited


def test_replicate_updates_its_own_unedited_file(env, rep):
    folder = claude_source(env)
    target = env.root / "t"
    assert replicate_once(rep, target)[0] == 0
    code, out, _ = rep.run(
        "replicate", "code-reviewer", "--to", "codex", "--target-dir", str(target), "--dry-run"
    )
    assert code == 0 and "update " in out
    (folder / "code-reviewer.md").write_text(
        CLAUDE_FULL.replace("Review the diff", "Review the whole diff"), encoding="utf-8"
    )
    # The cellar copy wins: the source edit does not change what is translated.
    assert replicate_once(rep, target)[0] == 0
    (entry,) = manifest(env)
    assert entry["sha256"] == sha(target / "code-reviewer.toml")


def boom(*args, **kwargs):
    raise OSError("simulated crash")


def test_crash_between_temp_write_and_link_leaves_nothing(env, rep, monkeypatch):
    claude_source(env)
    target = env.root / "t"
    target.mkdir()
    monkeypatch.setattr(os, "link", boom)
    code, _, err = replicate_once(rep, target)
    assert code == 1
    assert list(target.iterdir()) == []
    assert not (env.cellar / "manifest.json").exists()


def test_crash_between_temp_write_and_replace_leaves_the_old_file(env, rep, monkeypatch):
    claude_source(env)
    target = env.root / "t"
    assert replicate_once(rep, target)[0] == 0
    created = target / "code-reviewer.toml"
    old, entries = created.read_bytes(), manifest(env)
    env.cellar.joinpath("model-aliases.toml").write_text(
        '[to_codex]\nopus = "x"\n', encoding="utf-8"
    )
    monkeypatch.setattr(os, "replace", boom)
    code, _, err = replicate_once(rep, target)
    assert code == 1
    assert created.read_bytes() == old
    assert [p.name for p in target.iterdir()] == ["code-reviewer.toml"]
    assert manifest(env) == entries


def test_change_after_plan_is_refused(env, rep):
    claude_source(env)
    target = env.root / "t"
    target.mkdir()

    class Racing(io.StringIO):
        def readline(self, *a):
            (target / "code-reviewer.toml").write_text("appeared\n", encoding="utf-8")
            return "y\n"

    rep.monkeypatch.setattr(sys, "stdin", Racing())
    code, out, err = rep.env.run(
        "replicate", "code-reviewer", "--to", "codex", "--target-dir", str(target)
    )
    assert code == 1
    assert "changed since the plan was made" in err
    assert (target / "code-reviewer.toml").read_text(encoding="utf-8") == "appeared\n"
    assert not (env.cellar / "manifest.json").exists()


def test_cellar_change_after_plan_is_refused(env, rep):
    claude_source(env)
    assert env.run("adopt", "code-reviewer")[0] == 0
    target = env.root / "t"
    target.mkdir()

    class Racing(io.StringIO):
        def readline(self, *a):
            current = cellar_path(env, "claude", "code-reviewer")
            current.write_text(
                current.read_text(encoding="utf-8") + "\nEdited.\n", encoding="utf-8"
            )
            return "y\n"

    rep.monkeypatch.setattr(sys, "stdin", Racing())
    code, _, err = rep.env.run(
        "replicate", "code-reviewer", "--to", "codex", "--target-dir", str(target)
    )
    assert code == 1 and "changed since the plan was made" in err
    assert not (target / "code-reviewer.toml").exists()
    assert not (env.cellar / "manifest.json").exists()


@pytest.mark.parametrize("adopted", [False, True])
def test_plan_files_match_written_files(env, rep, adopted):
    claude_source(env)
    if adopted:
        assert env.run("adopt", "code-reviewer")[0] == 0
    target = env.root / "a" / "t"
    args = ("replicate", "code-reviewer", "--to", "codex", "--target-dir", str(target))
    code, out, _ = rep.run(*args, "--dry-run")
    assert code == 0
    listed = out.split("files:\n", 1)[1].split("\n\n")[0].splitlines()
    before = snapshot(env.root)
    assert rep.run(*args, "--yes")[0] == 0
    after = snapshot(env.root)
    # Cellar folders are not listed (ADR 0009 D6 names files); target folders are (R1).
    changed = {
        str(env.root / k)
        for k, v in after.items()
        if before.get(k) != v
        and k != "cellar/cellar.lock"
        and not (v == "<dir>" and k.startswith("cellar/"))
    }
    assert {line.split(" ", 3)[3] for line in listed} == changed
    assert all(line.startswith("  create ") for line in listed)
    # A second run updates the target and the manifest and lists nothing else.
    _, again, _ = rep.run(*args, "--dry-run")
    assert again.split("files:\n", 1)[1].split("\n\n")[0].splitlines() == [
        f"  update {target / 'code-reviewer.toml'}",
        f"  update {env.cellar / 'manifest.json'}",
    ]


def test_replicate_adopts_when_needed(env, rep):
    claude_source(env)
    code, out, _ = rep.run(
        "replicate", "code-reviewer", "--to", "codex", "--target-dir", str(env.root / "t"),
        "--dry-run",
    )  # fmt: skip
    assert "adopt claude 'code-reviewer'" in out
    assert not (env.cellar / "history").exists()
    assert replicate_once(rep, env.root / "t")[0] == 0
    (version,) = cellar_versions(env, "claude", "code-reviewer")
    assert version.version == 1
    assert manifest(env)[0]["cellar_version"] == 1


def test_cellar_copy_unchanged_by_replication(env, rep):
    claude_source(env)
    assert env.run("adopt", "code-reviewer")[0] == 0
    assert cellar_path(env, "claude", "code-reviewer").is_file()
    before = {p: p.read_bytes() for p in env.cellar.rglob("*") if p.is_file()}
    assert replicate_once(rep, env.root / "t")[0] == 0
    after = {p: p.read_bytes() for p in before}
    assert after == before


# -- R3.6, R3.8 --------------------------------------------------------------------------------

HOSTILE = ["../x", "a/b", "a\\b", ".hidden", "a\x00b", "n" * 300, "!!!", "_x"]


@pytest.mark.parametrize("name", HOSTILE)
def test_hostile_names_never_leave_the_target_folder(env, rep, name):
    toml = f'name = {json.dumps(name)}\ndescription = "d"\ndeveloper_instructions = "b"\n'
    folder = make_folder(env.root / "codex", {"x.toml": toml})
    env.run("sources", "add", str(folder))
    before = outside_home(env)
    target = env.root / "target"
    code, out, err = rep.run(
        "replicate", name, "--to", "claude", "--target-dir", str(target), "--yes"
    )
    assert code == 1
    assert "cannot be written as a file name" in out or "Claude Code does not accept" in out
    assert outside_home(env) == before


def test_colon_name_has_its_own_message(env, rep):
    folder = make_folder(env.root / "codex", {"x.toml": codex_text("a:b")})
    env.run("sources", "add", str(folder))
    code, out, _ = rep.run(
        "replicate", "a:b", "--to", "claude", "--target-dir", str(env.root / "t")
    )
    assert code == 1 and "Claude Code does not accept" in out


def test_model_alias_is_applied_and_listed(env, rep):
    claude_source(env)
    (env.cellar).mkdir(parents=True, exist_ok=True)
    (env.cellar / "model-aliases.toml").write_text('[to_codex]\nopus = "gpt-x"\n', encoding="utf-8")
    assert replicate_once(rep, env.root / "t")[0] == 0
    assert 'model = "gpt-x"' in (env.root / "t" / "code-reviewer.toml").read_text(encoding="utf-8")


def test_invalid_alias_file_is_an_error(env, rep):
    claude_source(env)
    env.cellar.mkdir(parents=True, exist_ok=True)
    alias_file = env.cellar / "model-aliases.toml"
    for bad in ("not toml [", '[other]\na = "b"\n', "[to_codex]\nopus = 3\n"):
        alias_file.write_text(bad, encoding="utf-8")
        code, _, err = replicate_once(rep, env.root / "t")
        assert code == 1 and str(alias_file) in err
    assert not (env.root / "t").exists()


def test_invalid_manifest_is_an_error(env, rep):
    claude_source(env)
    env.cellar.mkdir(parents=True, exist_ok=True)
    (env.cellar / "manifest.json").write_text("{", encoding="utf-8")
    code, _, err = replicate_once(rep, env.root / "t")
    assert code == 1 and "manifest.json" in err
    assert not (env.root / "t").exists()


# -- R4 ----------------------------------------------------------------------------------------


def test_plan_lists_every_field_and_the_losses(env, rep):
    claude_source(env)
    code, out, _ = rep.run(
        "replicate", "code-reviewer", "--to", "codex", "--target-dir", str(env.root / "t"),
        "--dry-run",
    )  # fmt: skip
    for field in ("name", "description", "model", "effort", "tools", "permissionMode", "(body)"):
        assert any(line.split()[:1] == [field] for line in out.splitlines()), field
    assert "features.shell_tool" in out and "inferred" in out
    assert "enforced by instruction only" in out or "instruction" in out


# -- R5 ----------------------------------------------------------------------------------------


def test_status_unpaired_shows_hint(env):
    claude_source(env, {"code-reviewer.md": CLAUDE_FULL, "odd name.md": claude_text("odd name")})
    assert env.run("adopt", "code-reviewer")[0] == 0
    code, out, _ = env.run("status")
    assert "only on one platform:" in out
    assert "agentcellar replicate code-reviewer --to codex" in out
    assert "agentcellar replicate 'odd name' --to codex" in out


def test_status_paired_by_name(env):
    claude_source(env)
    codex_source(env, {"x.toml": codex_text("Code_Reviewer")})
    assert env.run("adopt", "code-reviewer")[0] == 0
    code, out, _ = env.run("status")
    assert "code-reviewer --to" not in out


def test_status_paired_by_manifest(env, rep):
    claude_source(env)
    target = env.root / "codex"
    assert replicate_once(rep, target)[0] == 0
    # The created file is in a folder that is not a registered source: it is not listed, but the
    # manifest pairs the source with it.
    code, out, _ = env.run("status")
    assert "replicate code-reviewer" not in out
    (target / "code-reviewer.toml").unlink()
    code, out, _ = env.run("status")
    assert "agentcellar replicate code-reviewer --to codex" in out


def test_status_never_replicates(env):
    claude_source(env)
    before = outside_home(env)
    env.run("status")
    assert outside_home(env) == before
    assert not (env.cellar / "manifest.json").exists()
