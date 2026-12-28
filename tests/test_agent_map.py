"""The pure map model, against a fake probe (ADR 0017)."""

from dataclasses import replace

from agentcellar.agent_map import Folder, ProjectRef, UserFolder, build_map, scan_text
from agentcellar.models import Agent, Platform, Skipped

HOME_CLAUDE = "/u/.claude/agents"


class FakeProbe:
    """Agents per folder path; projects per holder folder (the parent of `.claude`)."""

    def __init__(self, agents=None, projects=None):
        self.by_path: dict[str, list[Agent]] = agents or {}
        self.projects: dict[str, ProjectRef] = projects or {}

    def resolve(self, path):
        return path

    def agents(self, path, platform):
        found = [replace(a, source_path=f"{path}/{a.name}") for a in self.by_path.get(path, [])]
        return found, []

    def project(self, folder):
        holder = folder.path.rsplit("/", 2)[0]
        return self.projects.get(holder, ProjectRef(holder, holder, False, False))


def agent(name, digest="a", platform: Platform = "claude", path=None) -> Agent:
    return Agent(
        platform, name, "d", "i", path or f"/x/{platform}/{name}", digest * 64, {"name": name}
    )


def git(holder, common, linked):
    return ProjectRef(common, holder, linked, True)


def folder(holder, platform: Platform = "claude"):
    sub = ".claude" if platform == "claude" else ".codex"
    return Folder(platform, f"{holder}/{sub}/agents", holder)


def occurrences(found, name):
    return [o for o in found.occurrences if o.name == name]


def test_global_only():
    probe = FakeProbe({HOME_CLAUDE: [agent("a"), agent("b")]})
    found = build_map(
        ["/r"], [folder("/u", "claude")], [UserFolder("claude", HOME_CLAUDE, None)], probe
    )
    assert found.projects == ()
    assert [(g.path, g.count) for g in found.globals] == [(HOME_CLAUDE, 2)]
    assert {o.scope for o in found.occurrences} == {"global"}
    assert {o.project for o in found.occurrences} == {None}


def test_one_project():
    probe = FakeProbe({"/r/app/.claude/agents": [agent("a"), agent("b")]})
    found = build_map(["/r"], [folder("/r/app")], [], probe)
    (project,) = found.projects
    assert project.canonical == "/r/app"
    assert dict(project.counts) == {"claude": 2, "codex": 0}
    assert project.copies == ()
    assert {o.relation for o in found.occurrences} == {"unique"}
    assert {o.scope for o in found.occurrences} == {"project"}


def test_two_worktrees_one_project():
    projects = {
        "/r/main": git("/r/main", "/r/main/.git", False),
        "/r/wt": git("/r/wt", "/r/main/.git", True),
    }
    probe = FakeProbe(
        {"/r/main/.claude/agents": [agent("a")], "/r/wt/.claude/agents": [agent("a")]}, projects
    )
    found = build_map(["/r"], [folder("/r/wt"), folder("/r/main")], [], probe)
    (project,) = found.projects
    assert (project.canonical, project.canonical_inferred) == ("/r/main", False)
    assert project.copies == ("/r/wt",)
    roles = {o.path: o.role for o in found.occurrences}
    assert sorted(roles.values()) == ["canonical", "worktree_copy"]
    assert {o.relation for o in found.occurrences} == {"unique", "identical"}


def test_non_git_project():
    probe = FakeProbe({"/r/a/.claude/agents": [agent("x")], "/r/b/.claude/agents": [agent("y")]})
    found = build_map(["/r"], [folder("/r/a"), folder("/r/b")], [], probe)
    assert [p.id for p in found.projects] == ["/r/a", "/r/b"]
    assert not any(p.git for p in found.projects)


def test_identical_copies():
    probe = FakeProbe(
        {"/r/a/.claude/agents": [agent("x", "1")], "/r/b/.claude/agents": [agent("x", "1")]}
    )
    found = build_map(["/r"], [folder("/r/a"), folder("/r/b")], [], probe)
    assert {o.relation for o in found.occurrences} == {"identical"}


def test_divergent_copies():
    probe = FakeProbe(
        {
            HOME_CLAUDE: [agent("x", "1")],
            "/r/a/.claude/agents": [agent("x", "2")],
            "/r/b/.claude/agents": [agent("x", "2")],
        }
    )
    user = [UserFolder("claude", HOME_CLAUDE, None)]
    found = build_map(["/r"], [folder("/r/a"), folder("/r/b")], user, probe)
    assert {o.relation for o in found.occurrences} == {"divergent"}
    assert "divergent: claude x (3 copies)" in scan_text(found)


def test_same_name_on_both_platforms_is_not_a_relation():
    probe = FakeProbe(
        {
            "/r/a/.claude/agents": [agent("x", "1")],
            "/r/a/.codex/agents": [agent("x", "2", "codex")],
        }
    )
    found = build_map(["/r"], [folder("/r/a"), folder("/r/a", "codex")], [], probe)
    assert {o.relation for o in found.occurrences} == {"unique"}


def test_worktree_copy_does_not_inflate_groups():
    projects = {
        "/r/main": git("/r/main", "/r/main/.git", False),
        "/r/w1": git("/r/w1", "/r/main/.git", True),
        "/r/w2": git("/r/w2", "/r/main/.git", True),
    }
    probe = FakeProbe(
        {
            "/r/main/.claude/agents": [agent("x", "1"), agent("only_main", "1")],
            "/r/w1/.claude/agents": [agent("x", "1"), agent("only_wt", "3")],
            "/r/w2/.claude/agents": [agent("x", "2")],
        },
        projects,
    )
    found = build_map(["/r"], [folder(f"/r/{n}") for n in ("main", "w1", "w2")], [], probe)
    (main,) = (o for o in found.occurrences if o.role == "canonical" and o.name == "x")
    assert main.relation == "unique"
    relations = {o.path: o for o in occurrences(found, "x") if o.role == "worktree_copy"}
    assert sorted(o.relation for o in relations.values()) == ["divergent", "identical"]
    (extra,) = occurrences(found, "only_wt")
    assert (extra.relation, extra.worktree_only) == ("unique", True)
    text = scan_text(found)
    assert "  claude x: 1 worktree copy differs\n" in text
    assert "  claude only_wt: worktree only (1 copy)\n" in text
    assert "worktree only: the agent is in a linked worktree" in text
    assert "/r/w1/.claude/agents" not in text  # paths only under --verbose
    assert "/r/w1/.claude/agents" in scan_text(found, verbose=True)


def test_canonical_inferred_when_main_has_no_agents():
    projects = {
        "/r/w2": git("/r/w2", "/r/main/.git", True),
        "/r/w1": git("/r/w1", "/r/main/.git", True),
    }
    probe = FakeProbe(
        {"/r/w1/.claude/agents": [agent("x")], "/r/w2/.claude/agents": [agent("x")]}, projects
    )
    found = build_map(["/r"], [folder("/r/w2"), folder("/r/w1")], [], probe)
    (project,) = found.projects
    assert (project.canonical, project.canonical_inferred) == ("/r/w1", True)
    assert project.copies == ("/r/w2",)
    assert "(canonical inferred)" in scan_text(found)


def test_a_folder_with_only_unreadable_files_is_a_warning():
    class Bad(FakeProbe):
        def agents(self, path, platform):
            return [], [Skipped(f"{path}/z.md", "no frontmatter")]

    found = build_map(["/r"], [folder("/r/a")], [], Bad())
    assert found.projects == ()
    assert found.warnings == ("/r/a/.claude/agents: 1 file not read (no frontmatter)",)
