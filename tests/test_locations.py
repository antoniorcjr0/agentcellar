"""The locations model (ADR 0014) against a fake disk: no file is touched."""

from dataclasses import dataclass, field

from agentcellar.locations import (
    PLAN_TRUST_NOTE,
    TRUST_WARNING,
    VERIFIED,
    Locations,
    Place,
    claude_order,
    codex_order,
    codex_target_trust,
    locate,
    trust_notice,
    trust_warning,
    where_data,
    where_text,
)
from agentcellar.models import Platform

HOME = "/h"


@dataclass
class FakeProbe:
    dirs: set[str] = field(default_factory=set)
    files: set[str] = field(default_factory=set)
    counts: dict[str, int] = field(default_factory=dict)
    sources: set[str] = field(default_factory=set)
    links: dict[str, str] = field(default_factory=dict)
    trusts: dict[str, str] = field(default_factory=dict)  # by root; the default is "not trusted"
    hidden_files: dict[str, tuple[str, ...]] = field(default_factory=dict)

    def resolve(self, path: str) -> str:
        return self.links.get(path, path)

    def kind(self, path: str):
        return "dir" if path in self.dirs else "file" if path in self.files else "none"

    def count(self, path: str, platform: Platform) -> int:
        return self.counts.get(path, 0)

    def registered(self, path: str) -> bool:
        return path in self.sources

    def trust(self, root: str):
        return self.trusts.get(root, "not trusted")

    def hidden(self, path: str) -> tuple[str, ...]:
        return self.hidden_files.get(path, ())


def places(found: Locations) -> list[tuple[str, str, str, bool]]:
    return [(p.tool, p.path, p.reason, p.inferred) for p in found.places]


def test_default_homes_and_current_directory_without_a_repository():
    found = locate({}, HOME, "/w/app", FakeProbe())
    assert places(found) == [
        ("claude", "/h/.claude/agents", "user", False),
        ("claude", "/w/app/.claude/agents", "project", False),
        ("codex", "/h/.codex/agents", "user", False),
        ("codex", "/w/app/.codex/agents", "project", True),
    ]


def test_codex_home_overrides_the_default_and_is_not_inferred():
    found = locate({"CODEX_HOME": "/x/codex"}, HOME, "/w", FakeProbe())
    assert ("codex", "/x/codex/agents", "env override", False) in places(found)
    assert all(p.path != "/h/.codex/agents" for p in found.places)


def test_claude_config_dir_overrides_the_default_and_is_inferred():
    found = locate({"CLAUDE_CONFIG_DIR": "/x/claude"}, HOME, "/w", FakeProbe())
    assert places(found)[0] == ("claude", "/x/claude/agents", "env override", True)


def test_both_variables_set():
    env = {"CLAUDE_CONFIG_DIR": "/x/c", "CODEX_HOME": "/x/x"}
    found = locate(env, HOME, "/w", FakeProbe())
    assert [p.reason for p in found.places if p.reason == "env override"] == ["env override"] * 2


def test_an_empty_variable_counts_as_unset():
    found = locate({"CODEX_HOME": "", "CLAUDE_CONFIG_DIR": ""}, HOME, "/w", FakeProbe())
    assert places(found)[0] == ("claude", "/h/.claude/agents", "user", False)
    assert ("codex", "/h/.codex/agents", "user", False) in places(found)
    assert found.warnings == ()


def test_nested_directory_walks_up_to_the_repository_root_and_no_further():
    probe = FakeProbe(dirs={"/w/.git"})
    found = locate({}, HOME, "/w/a/b", probe)
    assert places(found) == [
        ("claude", "/h/.claude/agents", "user", False),
        ("claude", "/w/a/b/.claude/agents", "project", False),
        ("claude", "/w/a/.claude/agents", "ancestor", False),
        ("claude", "/w/.claude/agents", "ancestor", False),
        ("codex", "/h/.codex/agents", "user", False),
        ("codex", "/w/a/b/.codex/agents", "project", False),
        ("codex", "/w/a/.codex/agents", "ancestor", False),
        ("codex", "/w/.codex/agents", "ancestor", False),
    ]


def test_a_git_file_marks_the_root_too():
    found = locate({}, HOME, "/w/a", FakeProbe(files={"/w/.git"}))
    assert "/w/.claude/agents" in [p.path for p in found.places]


def test_claude_order_is_nearest_project_first_then_user():
    probe = FakeProbe(
        dirs={"/w/.git", "/w/a/.claude/agents", "/w/.claude/agents", "/h/.claude/agents"}
    )
    found = locate({}, HOME, "/w/a", probe)
    assert claude_order(found) == ("/w/a/.claude/agents", "/w/.claude/agents", "/h/.claude/agents")


def test_a_path_that_is_a_file():
    probe = FakeProbe(files={"/h/.claude/agents"})
    place = locate({}, HOME, "/w", probe).places[0]
    assert (place.exists, place.is_dir, place.count) == (True, False, 0)
    assert place.warnings and not place.registered


def test_count_and_registered_come_from_the_probe():
    probe = FakeProbe(
        dirs={"/h/.claude/agents"}, counts={"/h/.claude/agents": 3}, sources={"/h/.claude/agents"}
    )
    place = locate({}, HOME, "/w", probe).places[0]
    assert (place.exists, place.is_dir, place.count, place.registered) == (True, True, 3, True)


def test_current_directory_equal_to_home_does_not_repeat_the_user_folder():
    found = locate({}, HOME, HOME, FakeProbe())
    claude = [p for p in found.places if p.tool == "claude"]
    assert [(p.path, p.reason) for p in claude] == [("/h/.claude/agents", "user")]


def test_symlinked_duplicates_are_listed_once():
    probe = FakeProbe(links={"/x/codex/agents": "/h/.codex/agents"})
    found = locate({"CODEX_HOME": "/x/codex"}, HOME, "/w", probe)
    assert [p.path for p in found.places].count("/h/.codex/agents") == 1


def test_two_homes_warning_for_both_variables():
    probe = FakeProbe(dirs={"/h/.codex", "/h/.claude"})
    found = locate({"CODEX_HOME": "/x/c", "CLAUDE_CONFIG_DIR": "/x/l"}, HOME, "/w", probe)
    assert len(found.warnings) == 2
    assert "CODEX_HOME" in found.warnings[1] and "CLAUDE_CONFIG_DIR" in found.warnings[0]
    assert all(p.path != "/h/.codex/agents" for p in found.places)


def test_no_two_homes_warning_when_the_default_is_absent_or_the_same():
    assert locate({"CODEX_HOME": "/x/c"}, HOME, "/w", FakeProbe()).warnings == ()
    same = FakeProbe(dirs={"/h/.codex"}, links={"/x/c": "/h/.codex"})
    assert locate({"CODEX_HOME": "/x/c"}, HOME, "/w", same).warnings == ()


def test_text_and_data_say_the_same_things():
    probe = FakeProbe(dirs={"/h/.claude/agents"}, counts={"/h/.claude/agents": 1})
    found = locate({"CODEX_HOME": ""}, HOME, "/w", probe)
    text = where_text(found)
    assert "/h/.claude/agents (user): 1 agent, not registered" in text
    assert "CODEX_HOME: empty, treated as not set" in text
    assert "not read: managed settings, --agents, plugins" in text
    assert text.count("not read:") == 1
    data = where_data(found)
    assert set(data) == {"env", "places", "warnings", "not_read"}
    assert data["places"][0]["trust"] is None
    assert isinstance(found.places[0], Place) and data["places"][0]["count"] == 1


def test_a_codex_folder_without_a_repository_is_inferred_and_walk_up_is_verified():
    without = where_text(locate({}, HOME, "/w/a", FakeProbe()))
    assert "/w/a/.codex/agents (project, current directory) (inferred): not found" in without
    within = where_text(locate({}, HOME, "/w/a", FakeProbe(dirs={"/w/.git"})))
    assert "/w/.codex/agents (ancestor): not found" in within
    assert VERIFIED in within and "Inferred: a root without .git" in within


def codex_world(trust: str, count: int = 1) -> Locations:
    probe = FakeProbe(
        dirs={"/w/.git", "/w/a/.codex/agents", "/w/.codex/agents"},
        counts={"/w/a/.codex/agents": count},
        trusts={"/w": trust},
    )
    return locate({}, HOME, "/w/a", probe)


def test_every_codex_project_folder_shares_the_trust_of_the_repository_root():
    found = codex_world("trusted")
    project = [p for p in found.places if p.tool == "codex" and p.reason != "user"]
    assert [p.trust for p in project] == ["trusted", "trusted"]
    assert [p.trust for p in found.places if p.reason == "user"] == [None, None]
    assert codex_order(found) == (("/w/a/.codex/agents", "/w/.codex/agents"), ())


def test_the_trust_state_and_the_warning_follow_the_probe():
    for state, warned in (("trusted", False), ("not trusted", True), ("unknown", True)):
        found = codex_world(state)
        text = where_text(found)
        assert f"1 agent, not registered, trust: {state}" in text
        assert (TRUST_WARNING in text) is warned
        assert text.count(TRUST_WARNING) == (1 if warned else 0)
        assert (trust_notice(found) is not None) is warned
    assert "Trust could not be read. " + TRUST_WARNING in where_text(codex_world("unknown"))


def test_no_trust_warning_when_the_project_folder_holds_no_agents():
    assert trust_notice(codex_world("not trusted", count=0)) is None
    assert trust_warning("trusted") is None and trust_warning(None) is None


def test_the_trust_state_is_in_the_json():
    data = where_data(codex_world("not trusted"))
    assert [p["trust"] for p in data["places"] if p["path"].endswith("/w/a/.codex/agents")] == [
        "not trusted"
    ]


def test_a_file_codex_hides_is_a_warning_on_its_folder():
    line = "/w/.codex/agents/x.toml: missing required key 'developer_instructions'"
    probe = FakeProbe(dirs={"/w/.codex/agents"}, hidden_files={"/w/.codex/agents": (line,)})
    found = locate({}, HOME, "/w", probe)
    assert f"warning: {line}" in where_text(found)


def test_target_trust_of_a_codex_project_and_not_of_the_personal_folder():
    probe = FakeProbe(dirs={"/w/.git"}, trusts={"/w": "trusted"})
    assert codex_target_trust("/w/a/.codex/agents", {}, HOME, probe) == "trusted"
    assert codex_target_trust("/h/.codex/agents", {}, HOME, probe) is None
    assert codex_target_trust("/w/other", {}, HOME, probe) is None
    assert codex_target_trust("/x/.codex/agents", {"CODEX_HOME": "/x/.codex"}, HOME, probe) is None
    assert PLAN_TRUST_NOTE.startswith("the file will be written")
