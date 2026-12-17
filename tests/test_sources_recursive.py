"""Claude folders are read recursively; Codex folders are not (ADR 0014 D6)."""

from pathlib import Path

from agentcellar.listing import build_listing
from agentcellar.sources import MAX_DEPTH, Source, scan_source
from conftest import claude_text, codex_text, make_folder


def names(agents) -> list[str]:
    return [a.name for a in agents]


def test_nested_folders_are_read_and_keep_their_file_path(tmp_path):
    root = make_folder(tmp_path / "agents", {"top.md": claude_text("top")})
    make_folder(root / "team" / "deep", {"inner.md": claude_text("inner")})
    agents, skipped = scan_source(Source(str(root), "claude"))
    assert names(agents) == ["inner", "top"] and skipped == []  # sorted by relative path
    assert agents[0].source_path == str(root / "team" / "deep" / "inner.md")


def test_the_same_name_in_sibling_subfolders_is_kept_and_warned_about(tmp_path):
    root = tmp_path / "agents"
    make_folder(root / "a", {"x.md": claude_text("same")})
    make_folder(root / "b", {"x.md": claude_text("same")})
    agents, skipped = scan_source(Source(str(root), "claude"))
    assert names(agents) == ["same", "same"] and skipped == []
    listing = build_listing(agents, skipped, claude_folders=[str(root)])
    assert [r.notes for r in listing.rows] == [("Claude Code loads only one",)] * 2


def test_the_same_name_in_a_source_outside_the_model_is_warned_about(tmp_path):
    root = tmp_path / "lib"
    make_folder(root / "a", {"x.md": claude_text("dup")})
    make_folder(root / "b", {"x.md": claude_text("dup")})
    other = make_folder(tmp_path / "other", {"x.md": claude_text("dup")})
    agents = [
        *scan_source(Source(str(root), "claude"))[0],
        *scan_source(Source(str(other), "claude"))[0],
    ]
    listing = build_listing(agents, [], claude_sources=[str(root), str(other)])
    notes = {r.agent.source_path: r.notes for r in listing.rows}
    assert notes[str(other / "x.md")] == ()  # another tree: nothing to choose between
    assert [n for p, n in notes.items() if p.startswith(str(root))] == [
        ("Claude Code loads only one",)
    ] * 2


def test_a_link_back_to_a_parent_is_skipped_as_already_read(tmp_path):
    root = make_folder(tmp_path / "agents" / "a", {"x.md": claude_text("x")}).parent
    (root / "a" / "b").symlink_to(root / "a", target_is_directory=True)
    agents, skipped = scan_source(Source(str(root), "claude"))
    assert names(agents) == ["x"]
    assert [(Path(s.path).name, s.reason) for s in skipped] == [("b", "already read")]


def test_a_link_that_leaves_the_folder_is_not_followed(tmp_path):
    outside = make_folder(tmp_path / "outside", {"o.md": claude_text("o")})
    root = make_folder(tmp_path / "agents", {"x.md": claude_text("x")})
    (root / "out").symlink_to(outside, target_is_directory=True)
    (root / "file.md").symlink_to(outside / "o.md")
    agents, skipped = scan_source(Source(str(root), "claude"))
    assert names(agents) == ["x"]
    assert sorted((Path(s.path).name, s.reason) for s in skipped) == [
        ("file.md", "outside the folder"),
        ("out", "outside the folder"),
    ]


def test_a_link_inside_the_folder_is_followed(tmp_path):
    root = make_folder(tmp_path / "agents" / "real", {"x.md": claude_text("x")}).parent
    (root / "alias").symlink_to(root / "real", target_is_directory=True)
    agents, skipped = scan_source(Source(str(root), "claude"))
    assert names(agents) == ["x"]  # read once; the second path is not read again
    assert len(skipped) == 1


def test_a_very_deep_tree_is_cut_with_a_reason(tmp_path):
    root = tmp_path / "agents"
    deep = root
    for i in range(MAX_DEPTH + 8):
        deep = deep / f"d{i}"
    make_folder(deep, {"far.md": claude_text("far")})
    make_folder(root / "d0", {"near.md": claude_text("near")})
    agents, skipped = scan_source(Source(str(root), "claude"))
    assert names(agents) == ["near"]
    assert [s.reason for s in skipped] == ["too deep"]


def test_hostile_folder_names_are_read_and_never_raise(tmp_path):
    root = tmp_path / "agents"
    for odd in ("new\nline", "..x", "a..b", "esc\x1b[2J", "tab\there"):
        make_folder(root / odd, {"x.md": claude_text(f"n{len(odd)}")})
    agents, skipped = scan_source(Source(str(root), "claude"))
    assert len(agents) == 5 and skipped == []
    assert all(str(root) in a.source_path for a in agents)


def test_a_codex_subfolder_is_read(tmp_path):
    root = make_folder(tmp_path / "agents", {"top.toml": codex_text("top")})
    make_folder(root / "sub", {"inner.toml": codex_text("inner")})
    agents, skipped = scan_source(Source(str(root), "codex"))
    assert names(agents) == ["inner", "top"] and skipped == []


def test_codex_symlink_loop_and_deep_tree_are_skipped_with_a_reason(tmp_path):
    root = make_folder(tmp_path / "agents" / "a", {"x.toml": codex_text("x")}).parent
    (root / "a" / "b").symlink_to(root / "a", target_is_directory=True)
    deep = root
    for i in range(MAX_DEPTH + 8):
        deep = deep / f"d{i}"
    make_folder(deep, {"far.toml": codex_text("far")})
    agents, skipped = scan_source(Source(str(root), "codex"))
    assert names(agents) == ["x"]
    assert sorted(s.reason for s in skipped) == ["already read", "too deep"]


def test_the_same_codex_name_twice_in_a_tree_is_reported_twice(tmp_path):
    root = tmp_path / "agents"
    make_folder(root / "a", {"x.toml": codex_text("same")})
    make_folder(root / "b", {"x.toml": codex_text("same")})
    agents, _ = scan_source(Source(str(root), "codex"))
    assert names(agents) == ["same", "same"]
    listing = build_listing(agents, [], codex_projects=[str(root)])
    assert [r.notes for r in listing.rows] == [("duplicate name (which one loads: inferred)",)] * 2


def test_a_bad_file_in_a_subfolder_is_skipped_with_its_path(tmp_path):
    root = make_folder(tmp_path / "agents" / "sub", {"bad.md": "nope"}).parent
    agents, skipped = scan_source(Source(str(root), "claude"))
    assert agents == [] and [s.path for s in skipped] == [str(root / "sub" / "bad.md")]
