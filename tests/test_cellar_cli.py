"""adopt, history, restore and status, and the recording of hand edits."""

import hashlib
import re

import pytest

from conftest import (
    cellar_path,
    cellar_versions,
    claude_text,
    codex_text,
    make_folder,
    snapshot,
)

BOM_CRLF = b"\xef\xbb\xbf---\r\nname: crlf\r\ndescription: Has CRLF.\r\n---\r\nBody\r\n"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def helper(env, text=None):
    """One registered Claude agent called `helper`. Returns its source file."""
    folder = make_folder(env.root / "claude", {"helper.md": text or claude_text("helper")})
    env.run("sources", "add", str(folder))
    return folder / "helper.md"


def adopted(env, text=None):
    source = helper(env, text)
    assert env.run("adopt", "helper")[0] == 0
    return source


def edit_cellar(env, text, name="helper", platform="claude"):
    cellar_path(env, platform, name).write_text(text, encoding="utf-8")


def summary(env, name="helper", platform="claude"):
    return [(v.version, v.reason) for v in cellar_versions(env, platform, name)]


# -- R1 adopt --------------------------------------------------------------------------------


def test_adopt_copies_exact_bytes_as_version_1(env):
    claude = make_folder(env.root / "claude", {"crlf.md": BOM_CRLF})
    codex_bytes = codex_text("planner").encode("utf-8")
    codex = make_folder(env.root / "codex", {"planner.toml": codex_bytes})
    env.run("sources", "add", str(claude))
    env.run("sources", "add", str(codex))
    assert env.run("adopt", "crlf")[0] == 0
    assert env.run("adopt", "planner")[0] == 0
    cases = [
        ("claude", "crlf", BOM_CRLF, claude / "crlf.md"),
        ("codex", "planner", codex_bytes, codex / "planner.toml"),
    ]
    for platform, name, data, origin in cases:
        assert cellar_path(env, platform, name).read_bytes() == data
        (version,) = cellar_versions(env, platform, name)
        assert version.version == 1
        assert version.reason == "adopt"
        assert version.origin == str(origin)
        assert version.sha256 == sha(data)
        assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", version.timestamp)


def test_adopt_prints_what_it_did(env):
    source = helper(env)
    code, out, err = env.run("adopt", "helper")
    assert code == 0
    assert err == ""
    line = out.strip()
    assert out.count("\n") == 1
    for part in ("claude", "helper", str(source), str(cellar_path(env, "claude", "helper"))):
        assert part in line
    assert "version 1" in line


def test_adopt_ambiguous_name_lists_options(env):
    claude = make_folder(env.root / "claude", {"s.md": claude_text("shared")})
    claude2 = make_folder(env.root / "claude2", {"s.md": claude_text("shared", "Another.")})
    codex = make_folder(env.root / "codex", {"s.toml": codex_text("shared")})
    for folder in (claude, claude2, codex):
        env.run("sources", "add", str(folder))
    env.run("status")  # the first command that opens the cellar creates the lock file
    before = snapshot(env.cellar)
    code, out, err = env.run("adopt", "shared")
    assert code == 1
    for line in (
        f"claude {claude / 's.md'}",
        f"claude {claude2 / 's.md'}",
        f"codex {codex / 's.toml'}",
    ):
        assert line in err
    assert "--platform" in err and "--source" in err
    assert snapshot(env.cellar) == before
    # Two sources of one platform: the platform alone does not decide.
    code, _, err = env.run("adopt", "shared", "--platform", "claude")
    assert code == 1 and f"claude {claude2 / 's.md'}" in err
    assert snapshot(env.cellar) == before
    assert env.run("adopt", "shared", "--source", str(claude2))[0] == 0
    assert cellar_path(env, "claude", "shared").read_bytes() == (claude2 / "s.md").read_bytes()
    assert env.run("adopt", "shared", "--platform", "codex")[0] == 0


def test_adopt_unknown_name_fails(env):
    helper(env)
    env.run("status")
    before = snapshot(env.cellar)
    code, out, err = env.run("adopt", "nobody")
    assert code == 1
    assert "nobody" in err
    assert snapshot(env.cellar) == before


def test_adopt_again_identical_changes_nothing(env):
    adopted(env)
    before = snapshot(env.cellar)
    code, out, err = env.run("adopt", "helper")
    assert code == 0
    assert "identical" in out
    assert snapshot(env.cellar) == before


def test_adopt_again_different_refuses_and_points_to_status(env):
    source = adopted(env)
    source.write_text(claude_text("helper", "Changed in the source."), encoding="utf-8")
    before = snapshot(env.cellar)
    code, out, err = env.run("adopt", "helper")
    assert code == 1
    assert "agentcellar status" in err
    assert snapshot(env.cellar) == before


def test_adopt_never_replaces_a_foreign_file(env):
    helper(env)
    target = cellar_path(env, "claude", "helper")
    target.parent.mkdir(parents=True)
    target.write_bytes(b"not made by the cellar")
    code, out, err = env.run("adopt", "helper")
    assert code == 1
    assert str(target) in err
    assert target.read_bytes() == b"not made by the cellar"
    assert not (env.cellar / "history").exists()


# -- R2 versions and hand edits ----------------------------------------------------------------

OPENERS = {
    "history": ("history", "helper"),
    "status": ("status",),
    "list": ("list",),
    "find": ("find", "helper"),
    "adopt": ("adopt", "helper"),
    "restore": ("restore", "helper", "1"),
}


@pytest.mark.parametrize("command", OPENERS)
def test_hand_edit_is_recorded_as_a_new_version(env, command):
    adopted(env)
    new = claude_text("helper", "Edited by hand.")
    edit_cellar(env, new)
    code, out, err = env.run(*OPENERS[command])
    assert "note: recorded a hand edit of claude helper as version 2" in err.splitlines()
    versions = cellar_versions(env, "claude", "helper")
    assert [(v.version, v.reason) for v in versions][:2] == [(1, "adopt"), (2, "edit")]
    assert versions[1].sha256 == sha(new.encode("utf-8"))
    assert versions[1].origin is None


def test_two_hand_edits_make_two_versions(env):
    adopted(env)
    edit_cellar(env, claude_text("helper", "First edit."))
    assert "as version 2" in env.run("history", "helper")[2]
    edit_cellar(env, claude_text("helper", "Second edit."))
    assert "as version 3" in env.run("history", "helper")[2]
    assert summary(env) == [(1, "adopt"), (2, "edit"), (3, "edit")]


def test_edit_back_to_earlier_content_is_a_new_version(env):
    original = claude_text("helper")
    adopted(env, original)
    edit_cellar(env, claude_text("helper", "Other."))
    env.run("status")
    edit_cellar(env, original)
    env.run("status")
    versions = cellar_versions(env, "claude", "helper")
    assert [v.version for v in versions] == [1, 2, 3]
    assert versions[2].sha256 == versions[0].sha256
    assert versions[2].reason == "edit"


def test_history_lists_newest_first(env):
    adopted(env)
    edit_cellar(env, claude_text("helper", "Edited."))
    code, out, err = env.run("history", "helper")
    assert code == 0
    lines = out.splitlines()
    assert lines[0] == "claude helper"
    assert lines[1].split() == ["VERSION", "TIME", "REASON", "SHA256"]
    rows = [line.split() for line in lines[2:]]
    assert [r[0] for r in rows] == ["2", "1"]
    assert [r[2] for r in rows] == ["edit", "adopt"]
    assert rows[1][3] == cellar_versions(env, "claude", "helper")[0].sha256


def test_history_unknown_name_fails(env):
    adopted(env)
    code, out, err = env.run("history", "nobody")
    assert code == 1
    assert "nobody" in err


def test_history_needs_platform_when_ambiguous(env):
    claude = make_folder(env.root / "claude", {"s.md": claude_text("shared")})
    codex = make_folder(env.root / "codex", {"s.toml": codex_text("shared")})
    env.run("sources", "add", str(claude))
    env.run("sources", "add", str(codex))
    env.run("adopt", "shared", "--platform", "claude")
    env.run("adopt", "shared", "--platform", "codex")
    code, out, err = env.run("history", "shared")
    assert code == 1
    assert "claude" in err and "codex" in err
    code, out, err = env.run("history", "shared", "--platform", "codex")
    assert code == 0
    assert out.splitlines()[0] == "codex shared"


# -- R3 restore --------------------------------------------------------------------------------


def test_restore_first_version_after_three_edits(env):
    original = claude_text("helper")
    adopted(env, original)
    for n in (1, 2, 3):
        edit_cellar(env, claude_text("helper", f"Edit {n}."))
        env.run("status")
    assert summary(env) == [(1, "adopt"), (2, "edit"), (3, "edit"), (4, "edit")]
    before = snapshot(env.cellar / "history")
    code, out, err = env.run("restore", "helper", "1")
    assert code == 0
    assert cellar_path(env, "claude", "helper").read_bytes() == original.encode("utf-8")
    versions = cellar_versions(env, "claude", "helper")
    assert [(v.version, v.reason) for v in versions][-1] == (5, "restore")
    after = snapshot(env.cellar / "history")
    assert {k: v for k, v in after.items() if k in before} == before
    assert len(after) > len(before)


def test_restore_current_content_is_nothing_to_do(env):
    adopted(env)
    before = snapshot(env.cellar)
    code, out, err = env.run("restore", "helper", "1")
    assert code == 0
    assert "nothing to do" in out
    assert snapshot(env.cellar) == before


def test_restore_accepts_n_and_vn(env):
    adopted(env)
    edit_cellar(env, claude_text("helper", "Edited."))
    assert env.run("restore", "helper", "v1")[0] == 0
    edit_cellar(env, claude_text("helper", "Edited again."))
    assert env.run("restore", "helper", "1")[0] == 0
    reasons = [r for _, r in summary(env)]
    assert reasons == ["adopt", "edit", "restore", "edit", "restore"]


@pytest.mark.parametrize("version", ["7", "0", "v9", "latest", "1.5"])
def test_restore_unknown_version_fails(env, version):
    adopted(env)
    before = snapshot(env.cellar)
    code, out, err = env.run("restore", "helper", version)
    assert code == 1
    assert err.startswith("error:")
    assert snapshot(env.cellar) == before


def test_restore_after_the_cellar_file_was_deleted(env):
    original = claude_text("helper")
    adopted(env, original)
    cellar_path(env, "claude", "helper").unlink()
    code, out, err = env.run("status")
    assert "missing" in err and "restore" in err
    assert env.run("restore", "helper", "1")[0] == 0
    assert cellar_path(env, "claude", "helper").read_bytes() == original.encode("utf-8")
    assert summary(env) == [(1, "adopt"), (2, "restore")]


def test_history_files_are_never_rewritten(env):
    """I19: every path of an earlier snapshot of history/ keeps its hash."""
    snapshots = []
    helper(env)
    snapshots.append(snapshot(env.cellar / "history"))
    env.run("adopt", "helper")
    snapshots.append(snapshot(env.cellar / "history"))
    edit_cellar(env, claude_text("helper", "Edited."))
    env.run("status")
    snapshots.append(snapshot(env.cellar / "history"))
    env.run("restore", "helper", "1")
    snapshots.append(snapshot(env.cellar / "history"))
    edit_cellar(env, claude_text("helper", "Edited twice."))
    env.run("list")
    env.run("status")
    snapshots.append(snapshot(env.cellar / "history"))
    for earlier, later in zip(snapshots, snapshots[1:], strict=False):
        assert {k: v for k, v in later.items() if k in earlier} == earlier
    assert len(snapshots[-1]) > len(snapshots[1])


# -- R4 status ---------------------------------------------------------------------------------


def test_status_same(env):
    adopted(env)
    code, out, err = env.run("status")
    assert code == 0
    lines = out.splitlines()
    assert lines[0].split() == ["PLATFORM", "NAME", "VERSION", "SOURCE"]
    assert lines[1].split() == ["claude", "helper", "1", "same"]


def test_status_differs(env):
    source = adopted(env)
    source.write_text(claude_text("helper", "Changed in the source."), encoding="utf-8")
    source_before = source.read_bytes()
    cellar_before = cellar_path(env, "claude", "helper").read_bytes()
    code, out, err = env.run("status")
    assert code == 0
    assert f"differs: {source}" in out
    assert source.read_bytes() == source_before
    assert cellar_path(env, "claude", "helper").read_bytes() == cellar_before
    assert summary(env) == [(1, "adopt")]


def test_status_missing(env):
    source = adopted(env)
    source.unlink()
    code, out, err = env.run("status")
    assert code == 0
    assert out.splitlines()[1].split() == ["claude", "helper", "1", "missing"]
    env.run("sources", "remove", str(source.parent))
    assert env.run("status")[1].splitlines()[1].split()[-1] == "missing"


def test_status_lists_agents_not_in_cellar(env):
    folder = make_folder(
        env.root / "claude",
        {"a.md": claude_text("in-cellar"), "b.md": claude_text("outside")},
    )
    env.run("sources", "add", str(folder))
    env.run("adopt", "in-cellar")
    code, out, err = env.run("status")
    assert code == 0
    section = out.split("not in the cellar:\n")[1].split("\n\nonly on one platform:")[0]
    tail = section.splitlines()
    assert tail[0].split() == ["PLATFORM", "NAME", "PATH"]
    assert tail[1].split() == ["claude", "outside", str(folder / "b.md")]
    assert len(tail) == 2


def test_status_with_an_empty_cellar(env):
    helper(env)
    code, out, err = env.run("status")
    assert code == 0
    assert out.startswith("no agents in the cellar")
    assert "outside" not in out and "helper" in out


def test_status_reports_a_cellar_edit_and_leaves_source_alone(env):
    source = adopted(env)
    source_before = source.read_bytes()
    edit_cellar(env, claude_text("helper", "Cellar edit."))
    code, out, err = env.run("status")
    assert code == 0
    assert "recorded a hand edit of claude helper as version 2" in err
    assert out.splitlines()[1].split()[2] == "2"
    assert "differs" in out
    assert source.read_bytes() == source_before


def test_status_unreadable_source_copy_is_missing_with_warning(env):
    source = adopted(env)
    source.write_text("no frontmatter at all\n", encoding="utf-8")
    code, out, err = env.run("status")
    assert code == 0
    assert out.splitlines()[1].split()[-1] == "missing"
    assert f"warning: {source}:" in err
    assert "no frontmatter" in err
