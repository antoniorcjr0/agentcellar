"""The walk and the git files of the map (ADR 0017). `git` runs only in the real fixture."""

import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from agentcellar.map_fs import read_git, walk


def agents_folder(holder: Path, tool: str = ".claude") -> Path:
    folder = holder / tool / "agents"
    folder.mkdir(parents=True)
    return folder


def found_paths(result, root: Path) -> list[str]:
    return [Path(f.path).relative_to(root).as_posix() for f in result.folders]


@pytest.mark.skipif(shutil.which("git") is None, reason="git is needed to build the fixture")
def test_real_worktree_fixture(tmp_path):
    root = tmp_path.resolve()
    main, linked = root / "main", root / "linked"
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}

    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=main, env=env, check=True, capture_output=True)

    main.mkdir()
    git("init", "-q")
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "x")
    git("worktree", "add", "-q", str(linked))
    assert (linked / ".git").is_file() and (main / ".git").is_dir()
    sub = linked / "pkg"
    sub.mkdir()
    for holder in (main, linked, sub):
        agents_folder(holder)
    result = walk([root])
    assert result.warnings == []
    assert found_paths(result, root) == [
        "linked/.claude/agents",
        "linked/pkg/.claude/agents",
        "main/.claude/agents",
    ]
    projects = {f.path: read_git(str(Path(f.path).parent.parent), f.root) for f in result.folders}
    main_ref = projects[str(main / ".claude" / "agents")]
    linked_ref = projects[str(linked / ".claude" / "agents")]
    nested_ref = projects[str(sub / ".claude" / "agents")]
    assert (main_ref.id, main_ref.linked) == (str(main / ".git"), False)
    assert (linked_ref.id, linked_ref.linked) == (str(main / ".git"), True)
    assert (nested_ref.id, nested_ref.checkout) == (str(main / ".git"), str(linked))


def test_symlink_loop_terminates(tmp_path):
    root = tmp_path.resolve()
    (root / "a" / "b").mkdir(parents=True)
    (root / "a" / "b" / "back").symlink_to(root / "a")
    agents_folder(root / "a")
    result = walk([root])
    assert found_paths(result, root) == ["a/.claude/agents"]
    assert result.visited < 10


def test_symlink_to_outside_not_followed(tmp_path):
    root = (tmp_path / "root").resolve()
    outside = (tmp_path / "outside").resolve()
    root.mkdir()
    agents_folder(outside)
    (root / "link").symlink_to(outside)
    (root / "hidden").mkdir()
    (root / "hidden" / ".claude").symlink_to(outside / ".claude")
    assert walk([root]).folders == []


def test_a_root_that_is_a_link_is_resolved_once(tmp_path):
    real = (tmp_path / "real").resolve()
    agents_folder(real)
    (tmp_path / "alias").symlink_to(real)
    assert found_paths(walk([tmp_path / "alias"]), real) == [".claude/agents"]


def test_node_modules_agents_skipped(tmp_path):
    root = tmp_path.resolve()
    for name in ("node_modules", ".venv", ".local", ".git"):
        agents_folder(root / name / "pkg")
    agents_folder(root / "app", ".codex")
    assert found_paths(walk([root]), root) == ["app/.codex/agents"]


def test_hostile_folder_names(tmp_path):
    root = tmp_path.resolve()
    names = [b"with space", b"line\nbreak", b"-dash", b"bad\xffbyte"]
    for name in names:
        os.makedirs(os.path.join(os.fsencode(root), name, b".claude", b"agents"))
    result = walk([root])
    assert len(result.folders) == 4 and result.warnings == []
    for folder in result.folders:
        assert read_git(str(Path(folder.path).parent.parent), folder.root).git is False


def test_depth_limit_reports_stop(tmp_path):
    root = tmp_path.resolve()
    agents_folder(root / "a" / "b" / "c" / "d")
    shallow = walk([root], max_depth=2)
    assert shallow.folders == []
    assert any(w.startswith("stopped at depth 2") for w in shallow.warnings)
    deep = walk([root], max_depth=6)
    assert len(deep.folders) == 1 and deep.warnings == []
    agents_folder(root / "repo")  # depth counts to the .claude folder: repo/.claude is depth 2
    assert not any(f.path.startswith(str(root / "repo")) for f in walk([root], max_depth=1).folders)
    assert any(f.path.startswith(str(root / "repo")) for f in walk([root], max_depth=2).folders)


def test_directory_cap_reports_stop(tmp_path):
    root = tmp_path.resolve()
    for i in range(10):
        (root / f"d{i}").mkdir()
    result = walk([root], cap=5)
    assert result.visited == 5
    assert any(w.startswith("stopped early") for w in result.warnings)


def test_twenty_thousand_dirs_under_five_seconds(tmp_path):
    root = tmp_path.resolve()
    for i in range(200):
        for j in range(100):
            os.makedirs(root / f"g{i}" / f"p{j}")
    agents_folder(root / "g7" / "p7")
    start = time.monotonic()
    result = walk([root])
    assert time.monotonic() - start < 5
    assert result.visited > 20000 and len(result.folders) == 1


def test_a_malformed_git_file_is_a_warning_and_a_non_git_project(tmp_path):
    root = tmp_path.resolve()
    for name, content in (("junk", "not a link\n"), ("empty", ""), ("gone", "gitdir: nowhere\n")):
        (root / name).mkdir()
        (root / name / ".git").write_text(content)
        ref = read_git(str(root / name), str(root))
        assert (ref.git, ref.id) == (False, str(root / name))
        assert ref.warning and "treated as no git" in ref.warning


def test_a_git_link_that_is_a_symlink_is_not_followed(tmp_path):
    root = tmp_path.resolve()
    (root / "real").mkdir()
    (root / "real" / "target").write_text("gitdir: " + str(root / "real") + "\n")
    (root / "app").mkdir()
    (root / "app" / ".git").symlink_to(root / "real" / "target")
    ref = read_git(str(root / "app"), str(root))
    assert ref.git is False and ref.warning


def test_git_is_looked_for_up_to_the_root_and_not_above(tmp_path):
    root = tmp_path.resolve()
    (root / ".git").mkdir()  # above the given root: must not count
    inside = root / "sub"
    (inside / "pkg").mkdir(parents=True)
    assert read_git(str(inside / "pkg"), str(inside)).git is False
    (inside / ".git").mkdir()
    ref = read_git(str(inside / "pkg"), str(inside))
    assert (ref.git, ref.checkout) == (True, str(inside))
