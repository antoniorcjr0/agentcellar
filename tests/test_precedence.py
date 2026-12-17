"""Which copy wins (ADR 0014 D7), and what `list` and `status` print about it."""

from agentcellar.listing import build_listing, copy_notes
from agentcellar.models import VERIFIED
from conftest import claude_text, make_agent, make_folder


def agent(name, path, platform="claude"):
    return make_agent(name, platform=platform, path=path)


def test_project_over_user():
    folders = ["/w/.claude/agents", "/h/.claude/agents"]
    notes = copy_notes(
        [agent("a", "/h/.claude/agents/a.md"), agent("a", "/w/.claude/agents/a.md")], folders
    )
    assert notes["/w/.claude/agents/a.md"] == ("used by Claude Code",)
    assert notes["/h/.claude/agents/a.md"] == ("shadowed by /w/.claude/agents/a.md",)


def test_nested_project_nearest_wins():
    folders = ["/w/a/.claude/agents", "/w/.claude/agents", "/h/.claude/agents"]
    copies = [agent("a", f"{f}/a.md") for f in folders]
    notes = copy_notes(copies, folders)
    assert notes["/w/a/.claude/agents/a.md"] == ("used by Claude Code",)
    assert notes["/w/.claude/agents/a.md"] == ("shadowed by /w/a/.claude/agents/a.md",)
    assert notes["/h/.claude/agents/a.md"] == ("shadowed by /w/a/.claude/agents/a.md",)


def test_same_name_two_platforms_no_conflict():
    folders = ["/w/.claude/agents"]
    notes = copy_notes(
        [agent("a", "/w/.claude/agents/a.md"), agent("a", "/w/.codex/agents/a.toml", "codex")],
        folders,
    )
    assert notes == {}


def test_codex_no_winner():
    copies = [
        agent("a", "/w/.codex/agents/a.toml", "codex"),
        agent("a", "/h/.codex/agents/a.toml", "codex"),
    ]
    notes = copy_notes(copies, [])
    assert set(notes.values()) == {("duplicate name (which one loads: inferred)",)}
    listing = build_listing(copies, [])
    assert all(r.duplicate_name for r in listing.rows)
    assert not any("shadowed" in n for r in listing.rows for n in r.notes)


def test_codex_project_over_personal():
    copies = [
        agent("a", "/w/.codex/agents/a.toml", "codex"),
        agent("a", "/h/.codex/agents/a.toml", "codex"),
    ]
    notes = copy_notes(copies, [], (), ["/w/.codex/agents"], ["/h/.codex/agents"])
    assert notes["/w/.codex/agents/a.toml"] == ("used by Codex, " + VERIFIED,)
    assert notes["/h/.codex/agents/a.toml"] == ("shadowed by /w/.codex/agents/a.toml, " + VERIFIED,)


def test_codex_nested_nearest_wins_inferred():
    projects = ["/w/a/.codex/agents", "/w/.codex/agents"]
    copies = [
        agent("a", "/w/.codex/agents/a.toml", "codex"),
        agent("a", "/w/a/.codex/agents/a.toml", "codex"),
    ]
    notes = copy_notes(copies, [], (), projects, [])
    assert notes["/w/a/.codex/agents/a.toml"] == ("used by Codex (inferred)",)
    assert notes["/w/.codex/agents/a.toml"] == ("shadowed by /w/a/.codex/agents/a.toml (inferred)",)


def test_codex_same_name_twice_in_one_tree_reports_both():
    folders = ["/w/.codex/agents"]
    copies = [
        agent("a", "/w/.codex/agents/x/a.toml", "codex"),
        agent("a", "/w/.codex/agents/y/a.toml", "codex"),
    ]
    notes = copy_notes(copies, [], (), folders, [])
    assert set(notes.values()) == {("duplicate name (which one loads: inferred)",)}
    assert len(notes) == 2


def test_same_name_on_both_platforms_is_no_conflict():
    copies = [
        agent("a", "/w/.codex/agents/a.toml", "codex"),
        agent("a", "/w/.claude/agents/a.md"),
    ]
    assert copy_notes(copies, ["/w/.claude/agents"], (), ["/w/.codex/agents"], []) == {}


def test_a_folder_outside_the_model_is_neither_winner_nor_shadowed():
    folders = ["/w/.claude/agents"]
    copies = [agent("a", "/w/.claude/agents/a.md"), agent("a", "/elsewhere/a.md")]
    assert copy_notes(copies, folders) == {}


def test_two_files_in_one_folder_are_both_warned_and_a_farther_copy_points_at_the_folder():
    folders = ["/w/.claude/agents", "/h/.claude/agents"]
    copies = [
        agent("a", "/w/.claude/agents/x/a.md"),
        agent("a", "/w/.claude/agents/y/a.md"),
        agent("a", "/h/.claude/agents/a.md"),
    ]
    notes = copy_notes(copies, folders)
    assert notes["/w/.claude/agents/x/a.md"] == (
        "Claude Code loads only one",
        "used by Claude Code",
    )
    assert notes["/h/.claude/agents/a.md"] == ("shadowed by /w/.claude/agents",)


def test_list_and_status_print_the_marks_and_the_not_read_line_once(env, monkeypatch):
    project = make_folder(env.root / "work" / ".claude" / "agents", {"a.md": claude_text("a")})
    user = make_folder(env.home / ".claude" / "agents", {"a.md": claude_text("a")})
    work = project.parent.parent
    (work / ".git").mkdir()
    monkeypatch.chdir(work)
    assert env.run("sources", "add", str(project))[0] == 0
    assert env.run("sources", "add", str(user))[0] == 0
    shadow = f"shadowed by {project / 'a.md'}"
    for command in ("list", "status"):
        code, out, _ = env.run(command)
        assert code == 0 and out.count("not read: managed settings, --agents, plugins") == 1
        assert command == "status" or shadow in out
    assert shadow in env.run("status")[1]
    assert shadow in env.run("list", "--json")[1]


def test_status_marks_the_source_copy_of_a_cellared_agent(env, monkeypatch):
    project = make_folder(env.root / "work" / ".claude" / "agents", {"a.md": claude_text("a")})
    user = make_folder(env.home / ".claude" / "agents", {"a.md": claude_text("a")})
    work = project.parent.parent
    (work / ".git").mkdir()
    monkeypatch.chdir(work)
    assert env.run("sources", "add", str(project))[0] == 0
    assert env.run("sources", "add", str(user))[0] == 0
    assert env.run("adopt", "a", "--source", str(user))[0] == 0
    out = env.run("status")[1]
    assert f"{user / 'a.md'}: shadowed by {project / 'a.md'}" in out
    assert f"{project / 'a.md'}: used by Claude Code" in out
