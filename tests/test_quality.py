"""The rules and the engine of `agentcellar check` (ADR 0020): one test that fires and one quiet."""

from dataclasses import replace

import pytest

from agentcellar import quality_rules
from agentcellar.agent_map import AgentMap, Occurrence
from agentcellar.claude_reader import read_claude_agent
from agentcellar.codex_reader import read_codex_agent
from agentcellar.models import VERIFIED, Agent, AgentParseError, Skipped
from agentcellar.quality import CLAUDE_NO_DESCRIPTION, build_report, check_data, check_text
from agentcellar.quality_rules import (
    COMPETE_JACCARD,
    MAX_INSTRUCTIONS,
    MIN_DESCRIPTION,
    MIN_INSTRUCTIONS,
    MISSING_KEY_PREFIX,
    RULE_BY_ID,
    RULES,
)
from conftest import make_agent

GOOD = "Reviews code changes for style problems. Use proactively after code changes."
BODY = "Review the diff and report each problem with its file and line. " * 6


def agent(
    name="reviewer", description=GOOD, instructions=BODY, platform="claude", path=None, **native
):
    base = make_agent(name, description, instructions, platform, path)
    fields = {"name": name, "description": description}
    if platform == "claude":
        fields["tools"] = "Read, Grep"
    return replace(base, native={**fields, **native})


def result(*agents: Agent, found=None, skipped=(), name=None):
    return build_report(list(agents), list(skipped), found, [], False, name)


def ids(*agents: Agent, found=None, which=0):
    return [f.rule.id for f in result(*agents, found=found).agents[which].findings]


def divergent_map(*paths: str, name: str = "reviewer") -> AgentMap:
    copies = tuple(
        Occurrence("claude", name, p, "project", f"p{i}", "canonical", "divergent", False, "")
        for i, p in enumerate(paths)
    )
    return AgentMap((), (), (), copies, ())


def test_baseline_has_no_finding():
    assert ids(agent()) == []
    assert ids(agent(platform="codex")) == []


def test_q01_fires():
    assert ids(agent(description="x" * (MIN_DESCRIPTION - 1))).count("Q01") == 1


def test_q01_quiet():
    assert "Q01" not in ids(agent(description="x" * MIN_DESCRIPTION))


def test_q02_fires():
    assert "Q02" in ids(agent(description="Reviews code changes for style problems."))


@pytest.mark.parametrize(
    "text",
    [
        "Use when code changes",
        "use for review",
        "Use proactively.",
        "Use this agent",
        "Call it when needed",
    ],
)
def test_q02_quiet(text):
    assert "Q02" not in ids(agent(description=text))


@pytest.mark.parametrize("text", ["Helps with things.", "Ajuda com coisas.", "Does stuff for you"])
def test_q02_fires_on_vague_descriptions(text):
    assert "Q02" in ids(agent(description=text))


@pytest.mark.parametrize(
    "text",
    [
        "Use quando o codigo mudar",
        "Usar quando houver revisao",
        "Use proativamente apos mudancas",
        "Revisa mudancas quando houver pull request",
    ],
)
def test_q02_quiet_for_portuguese_wording(text):
    assert "Q02" not in ids(agent(description=text))


def test_q02_quiet_for_a_specific_description_without_a_when_phrase():
    text = "Owns visual identity: style guides, art bible, asset standards and palettes."
    assert "Q02" not in ids(agent(description=text))
    assert "Q02" in ids(agent(description="Owns visual identity and style guides."))


def test_q02_does_not_count_the_name_or_generic_words():
    text = "reviewer agent assistant helps tasks work reviewer"
    assert "Q02" in ids(agent(description=text))


def test_q03_fires():
    a = make_agent("reviewer", GOOD, BODY)
    assert "Q03" in ids(replace(a, native={"name": "reviewer", "description": GOOD}))


def test_q03_quiet():
    assert "Q03" not in ids(agent())
    assert "Q03" not in ids(agent(platform="codex"))


def test_q04_fires():
    assert "Q04" in ids(agent(tools="Bash, Edit"))
    assert "Q04" in ids(agent(tools=["Bash(git *)", "Write"]))


def test_q04_quiet():
    assert "Q04" not in ids(agent(tools="Bash, Write", disallowedTools="WebFetch"))
    assert "Q04" not in ids(agent(tools="Bash, Read"))
    assert "Q04" not in ids(agent(tools="Write, Edit"))


def test_q05_fires():
    assert "Q05" in ids(agent(instructions="x" * (MIN_INSTRUCTIONS - 1)))
    assert "Q05" in ids(agent(instructions="x" * (MAX_INSTRUCTIONS + 1)))


def test_q05_quiet():
    assert "Q05" not in ids(agent(instructions="x" * MIN_INSTRUCTIONS))
    assert "Q05" not in ids(agent(instructions="x" * MAX_INSTRUCTIONS))


def test_q06_fires_once_under_the_first_agent_and_names_the_other():
    first = agent("alpha", "Reviews python code for style problems. Use when code changes.")
    second = agent("beta", "Reviews python code for style problems. Use when code changes.")
    report = result(first, second)
    assert [f.rule.id for f in report.agents[0].findings] == ["Q06"]
    assert "beta" in report.agents[0].findings[0].evidence[0]
    assert report.agents[1].findings == ()
    assert [a.level for a in report.agents] == ["L0", "L0"]
    assert [a.see for a in report.agents] == [None, "see Q06 under alpha"]
    assert "beta: L0 (see Q06 under alpha)" in check_text(report)
    assert check_data(report)["agents"][1]["see"] == "see Q06 under alpha"
    assert check_data(report)["agents"][0]["see"] is None


def test_q06_shows_under_the_selected_side_when_only_the_second_is_named():
    text = "Reviews python code for style problems. Use when code changes."
    report = result(agent("alpha", text), agent("beta", text), name="beta")
    assert [a.name for a in report.agents] == ["beta"]
    assert "alpha" in report.agents[0].findings[0].evidence[0]
    assert report.agents[0].level == "L0"


def test_q06_quiet():
    other = agent("beta", "Writes release notes from merged changes. Use before a release.")
    assert "Q06" not in ids(agent("alpha"), other)
    assert "Q06" not in ids(agent("alpha"), agent("beta", platform="codex"))
    stop = "the a an"
    assert "Q06" not in ids(agent("c", stop), agent("d", stop))


def test_q06_never_compares_copies_of_one_name():
    copies = (agent("alpha", path="/a/alpha.md"), agent("alpha", path="/b/alpha.md"))
    assert ids(*copies, found=None) == []
    assert ids(*copies, found=divergent_map()) == []
    assert ids(*copies, found=divergent_map("/a/alpha.md", name="alpha")) == ["Q07"]


def test_q07_fires_and_loses_l1():
    found = divergent_map("/a/reviewer.md", "/b/reviewer.md")
    report = result(agent(), found=found)
    finding = report.agents[0].findings[0]
    assert (finding.rule.id, finding.evidence) == ("Q07", ("/a/reviewer.md", "/b/reviewer.md"))
    assert report.agents[0].level == "L0"


def test_q07_quiet():
    same = replace(divergent_map("/a/reviewer.md"), occurrences=())
    assert "Q07" not in ids(agent(), found=same)
    assert result(agent(), found=same).agents[0].level == "L1"
    assert "Q07" not in ids(agent(), found=None)


def test_unbuildable_map_is_said_in_the_notes():
    assert "Q07 was not checked" in result(agent()).notes[0]


def test_q08_fires():
    assert "Q08" in ids(agent(path="/x/other.md"))


def test_q08_quiet():
    assert "Q08" not in ids(agent(path="/x/reviewer.md"))
    assert "Q08" in ids(agent(path="/x/Reviewer.md"))


def test_q09_fires():
    assert ids(agent(colour="red", effort="high")).count("Q09") == 1
    found = result(agent(colour="red")).agents[0].findings
    assert found[0].evidence == ("unknown key: colour",)


def test_q09_quiet():
    assert "Q09" not in ids(agent(model="sonnet", memory="user", hooks={}))
    assert "Q09" not in ids(agent(platform="codex", anything="x"))


def test_q10_fires():
    skipped = [Skipped("/c/a.toml", "missing required key 'developer_instructions' (hidden)")]
    report = result(agent(), skipped=skipped)
    assert [(n.path, n.finding.rule.id) for n in report.not_loaded if n.finding] == [
        ("/c/a.toml", "Q10")
    ]


def test_q10_quiet():
    skipped = [
        Skipped("/c/a.toml", "invalid TOML: x"),
        Skipped("/c/b.md", "missing required key 'name'"),
    ]
    assert [n.finding for n in result(agent(), skipped=skipped).not_loaded] == [None, None]
    named = [Skipped("/c/a.toml", f"{MISSING_KEY_PREFIX} 'name'")]
    assert result(agent(), skipped=named, name="reviewer").not_loaded == ()


def test_claude_skipped_is_not_loaded():
    skipped = [
        Skipped("/c/nodesc.md", CLAUDE_NO_DESCRIPTION),
        Skipped("/c/noname.md", "missing required key 'name'"),
        Skipped("/c/bad.md", "empty frontmatter"),
    ]
    report = result(agent(), skipped=skipped)
    rules = {n.path: n.finding.rule.id if n.finding else None for n in report.not_loaded}
    assert rules == {"/c/bad.md": None, "/c/noname.md": None, "/c/nodesc.md": "Q01"}
    assert check_data(report)["summary"]["by_rule"] == {"Q01": 1}
    entry = check_data(report)["not_loaded"][0]
    assert (entry["reason"], entry["level"]) == ("empty frontmatter", "L0 not reached")
    text = check_text(report)
    assert "/c/nodesc.md: L0 not reached" in text and "reason: empty frontmatter" in text
    assert result(agent(), skipped=skipped, name="reviewer").not_loaded == ()
    with pytest.raises(AgentParseError) as caught:  # pins the reader's wording
        read_claude_agent(b"---\nname: a\n---\nx", "/c/nodesc.md")
    assert str(caught.value) == CLAUDE_NO_DESCRIPTION


def test_q10_matches_reader_reason():
    with pytest.raises(AgentParseError) as caught:
        read_codex_agent(b'name = "a"\ndescription = "b"\n', "/c/a.toml")
    assert str(caught.value).startswith(MISSING_KEY_PREFIX)


def test_q11_fires():
    assert "Q11" in ids(agent(instructions=BODY + "Then run apply_patch."))
    assert "Q11" in ids(agent(platform="codex", instructions=BODY + "Use the Bash tool."))


def test_q11_quiet():
    assert "Q11" not in ids(agent(instructions=BODY + "Then run Bash."))
    assert "Q11" not in ids(agent(platform="codex", instructions=BODY + "Run apply_patch."))


def test_levels():
    plain = result(agent())
    assert plain.agents[0].level == "L1"
    assert result(agent(description="x")).agents[0].level == "L0"
    assert result(agent(colour="red")).agents[0].level == "L1"  # an `info` finding keeps L1


def test_level_not_reached_for_a_name_used_twice_in_one_source_folder():
    one = agent(path="/s/a/reviewer.md")
    two = agent(
        description="Writes release notes from merges. Use when releases are cut.",
        path="/s/b/reviewer.md",
    )
    report = build_report([one, two], [], None, ["/s"], False)
    assert [a.level for a in report.agents] == ["L0 not reached"] * 2
    apart = build_report([one, two], [], None, ["/s/a", "/s/b"], False)
    assert [a.level for a in apart.agents] == ["L1", "L1"]


def test_every_rule_has_one_status_and_the_verified_ones_cite_a_source():
    assert [r.id for r in RULES] == [f"Q{n:02d}" for n in range(1, 12)]
    for rule in RULES:
        assert rule.status in ("verified", "heuristic", "inferred")
        assert rule.status != "verified" or (rule.source and rule.date)
    assert quality_rules.status_text(RULE_BY_ID["Q10"]) == VERIFIED
    assert {r.id for r in RULES if r.severity == "warn"} == {"Q01", "Q02", "Q06", "Q07", "Q10"}


def test_empty_and_hostile_inputs():
    empty = agent(name="", description="", instructions="", path="")
    assert {"Q01", "Q02", "Q05"} <= set(ids(empty))
    huge = "word " * 200_001
    assert len(huge) > 1_000_000
    report = result(agent(description=huge, instructions=huge), agent("b", huge, huge))
    assert [a.level for a in report.agents] == ["L0", "L0"]
    nasty = agent(name="a\x1b[31m\x00b", description="d\x07", path="/p/\x1b]0;x\x07.md")
    text = check_text(result(nasty))
    assert "\x1b" not in text and "\x00" not in text and "\x07" not in text
    skipped = []
    try:
        read_codex_agent(b"x = 1\n", "/c/none.toml")
    except AgentParseError as exc:
        skipped.append(Skipped("/c/none.toml", str(exc)))
    assert [
        n.finding.rule.id for n in result(agent(), skipped=skipped).not_loaded if n.finding
    ] == ["Q10"]
    assert check_data(result())["summary"]["by_level"] == {"L1": 0, "L0": 0, "L0 not reached": 0}


def test_thresholds_are_named_constants():
    assert (MIN_DESCRIPTION, MIN_INSTRUCTIONS, MAX_INSTRUCTIONS) == (30, 200, 20_000)
    assert COMPETE_JACCARD == 0.6
    assert "Q01" in ids(agent(description="x" * 29)) and "Q01" not in ids(
        agent(description="x" * 30)
    )
    assert "Q05" in ids(agent(instructions="x" * 199))
    assert "Q05" not in ids(agent(instructions="x" * 200))
    assert "Q05" not in ids(agent(instructions="x" * 20_000))
    assert "Q05" in ids(agent(instructions="x" * 20_001))


def words(*tokens: str) -> str:
    return " ".join(tokens)


def test_jaccard_boundary_0_59_and_0_6():
    from agentcellar.quality import jaccard

    assert jaccard({"a", "b", "c"}, {"a", "b", "c", "d", "e"}) == COMPETE_JACCARD
    base = {f"w{i}" for i in range(13)}
    assert (
        jaccard(base, {f"w{i}" for i in range(13)} | {f"x{i}" for i in range(9)}) < COMPETE_JACCARD
    )
    # Through the engine: 3 shared of 5 fires, 13 shared of 22 (0.59) does not.
    fires = [
        agent("a", words("alpha", "beta", "gamma", "delta")),
        agent("b", words("alpha", "beta", "gamma", "omega")),
    ]
    assert "Q06" in ids(*fires)
    left = [f"t{i}" for i in range(13)]
    right = [*left, *[f"u{i}" for i in range(9)]]
    assert "Q06" not in ids(agent("a", words(*left)), agent("b", words(*right)))
