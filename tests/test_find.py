import json
import os

import pytest

from agentcellar.find import (
    AgentLookupError,
    QueryError,
    find,
    get_definition,
    summaries,
)
from agentcellar.retrieval import tokenize
from conftest import claude_text, codex_text, make_agent, make_folder, cellar_path, cellar_world

AGENTS = [
    make_agent("code-reviewer", "Reviews pull requests.", "Check the diff and the tests."),
    make_agent("test-writer", "Writes unit tests.", "Cover edge cases."),
    make_agent("poet", "Writes poems about autumn.", "Use short lines."),
]


def test_match():
    result = find(AGENTS, "unit tests")
    assert result.status == "MATCH"
    assert result.query == "unit tests"
    assert [c.name for c in result.candidates] == ["test-writer", "code-reviewer"]
    assert [c.rank for c in result.candidates] == [1, 2]


def test_partial_match():
    result = find(AGENTS, "unit tests for rockets")
    assert result.status == "MATCH"
    assert all(c.score > 0 for c in result.candidates)
    assert "poet" not in [c.name for c in result.candidates]


def test_no_match_lists_no_candidates():
    result = find(AGENTS, "kubernetes operator")
    assert result.status == "NO_MATCH"
    assert result.candidates == ()
    assert result.to_dict()["candidates"] == []


@pytest.mark.parametrize("query", ["", "   ", "\n\t "])
def test_empty_query_is_a_clear_error(query):
    with pytest.raises(QueryError, match="empty"):
        find(AGENTS, query)


def test_only_stop_words_is_no_match():
    assert find(AGENTS, "the for my de para um").status == "NO_MATCH"


def test_same_name_on_both_platforms_is_one_candidate():
    agents = [
        make_agent("shared", "Does the thing.", platform="codex", path="/c/shared.toml"),
        make_agent("shared", "Does the thing.", platform="claude", path="/a/shared.md"),
    ]
    result = find(agents, "thing")
    assert len(result.candidates) == 1
    assert result.candidates[0].platforms == ("claude", "codex")
    assert result.candidates[0].source_paths == ("/a/shared.md", "/c/shared.toml")


def test_limit_default_and_bounds():
    many = [make_agent(f"agent-{i}", "common words") for i in range(30)]
    assert len(find(many, "common").candidates) == 5
    assert len(find(many, "common", 20).candidates) == 20
    assert len(find(many, "common", 1).candidates) == 1
    for bad in (0, 21, -1, True, "5"):
        with pytest.raises(QueryError):
            find(many, "common", bad)  # type: ignore[arg-type]


def test_candidate_keys_are_exactly_the_documented_ones():
    candidate = find(AGENTS, "poems").to_dict()["candidates"][0]
    assert set(candidate) == {
        "name",
        "platforms",
        "description",
        "source_paths",
        "rank",
        "score",
        "in_cellar",
        "source_differs",
    }


def test_score_is_rounded_to_four_places():
    score = find(AGENTS, "unit tests").candidates[0].score
    assert score == round(score, 4)


HOSTILE = [
    "x" * 100_000,
    "tests\x00\x01\x07\x1b[31m",
    "\u202eesrever\u200f tests",
    '"unbalanced (',
    "*",
    "name:*",
    "a OR b",
    "NOT x",
    "1=1; DROP TABLE agents; --",
    "'; DELETE FROM agents; --",
    "",
    "   ",
    "\U0001f600 unit tests \U0001f680",
    "!!!???...",
    "unit AND tests",
    "(unit) [tests] {poems}",
    "unit\ntests\r\npoems",
    "\\ \\x00 %s %d {0}",
    "<script>alert(1)</script>",
    "tests" + "\u0301" * 50,
    "../../etc/passwd",
    "unit_tests-poems",
]


@pytest.mark.parametrize("query", HOSTILE)
def test_hostile_query_is_plain_tokens(query):
    if not query.strip():
        with pytest.raises(QueryError):
            find(AGENTS, query)
        return
    plain = " ".join(tokenize(query))
    got = find(AGENTS, query).to_dict()
    expected = find(AGENTS, plain).to_dict() if plain else {"status": "NO_MATCH", "candidates": []}
    assert got["status"] == expected["status"]
    assert got["candidates"] == expected["candidates"]


def test_hostile_query_count():
    assert len(HOSTILE) >= 20


def test_get_definition_has_note_and_metadata():
    agent = make_agent("tool-user", "Uses tools.", "Body.")
    definition = get_definition([agent], "tool-user")
    assert set(definition) == {
        "platform",
        "name",
        "description",
        "instructions",
        "source_path",
        "metadata",
        "in_cellar",
        "source_differs",
        "note",
    }
    assert definition["instructions"] == "Body."
    assert "not an authority" in definition["note"]


def test_get_definition_errors():
    both = [make_agent("x", platform="claude"), make_agent("x", platform="codex")]
    with pytest.raises(AgentLookupError, match="claude, codex"):
        get_definition(both, "x")
    assert get_definition(both, "x", "codex")["platform"] == "codex"
    with pytest.raises(AgentLookupError, match="no agent named"):
        get_definition(both, "missing")
    twice = [make_agent("y", path="/one/y.md"), make_agent("y", path="/two/y.md")]
    with pytest.raises(AgentLookupError, match="/one/y.md, /two/y.md"):
        get_definition(twice, "y")
    with pytest.raises(QueryError):
        get_definition(both, "x", "gemini")


def test_summaries_have_no_instructions():
    rows = summaries(AGENTS)["agents"]
    assert len(rows) == 3
    assert set(rows[0]) == {
        "platform",
        "name",
        "description",
        "source_path",
        "duplicate_name",
        "in_cellar",
        "source_differs",
    }


def test_find_resolves_cellared_agents(env):
    folder = cellar_world(env)
    code, out, err = env.run("find", "alpha beta gamma", "--json")
    assert code == 0
    found = {c["name"]: c for c in json.loads(out)["candidates"]}
    assert sorted(found) == ["changed", "plain", "same"]
    assert found["same"]["in_cellar"] is True
    assert found["same"]["source_differs"] is False
    assert found["changed"]["in_cellar"] is True
    assert found["changed"]["source_differs"] is True
    assert found["plain"]["in_cellar"] is False
    assert found["plain"]["source_differs"] is False
    for name in ("same", "changed"):
        assert found[name]["source_paths"] == [str(cellar_path(env, "claude", name))]
    assert found["plain"]["source_paths"] == [str(folder / "plain.md")]
    # The cellar copy is searched, not the source copy that was edited later.
    assert json.loads(env.run("find", "edited later", "--json")[1])["status"] == "NO_MATCH"
    table = env.run("find", "alpha beta gamma")[1].splitlines()
    assert table[1].split()[-1] == "CELLAR"
    assert "yes (source differs)" in next(line for line in table if " changed " in line)


def test_find_candidate_is_in_cellar_when_any_agent_behind_it_is(env):
    claude = make_folder(env.root / "claude", {"a.md": claude_text("twin", "Does twin work.")})
    codex = make_folder(env.root / "codex", {"a.toml": codex_text("twin", "Does twin work.")})
    env.run("sources", "add", str(claude))
    env.run("sources", "add", str(codex))
    env.run("adopt", "twin", "--platform", "claude")
    (claude / "a.md").write_text(claude_text("twin", "Does twin work, edited."), encoding="utf-8")
    (candidate,) = json.loads(env.run("find", "twin", "--json")[1])["candidates"]
    assert candidate["platforms"] == ["claude", "codex"]
    assert candidate["in_cellar"] is True
    assert candidate["source_differs"] is True


def test_find_works_when_only_the_cellar_has_the_agent(env):
    folder = cellar_world(env)
    env.run("sources", "remove", str(folder))
    code, out, err = env.run("find", "alpha", "--json")
    assert code == 0
    assert [c["name"] for c in json.loads(out)["candidates"]] == ["same"]


def test_find_with_no_source_searches_cellar(env):
    folder = cellar_world(env)
    env.run("sources", "remove", str(folder))
    code, out, err = env.run("find", "alpha")
    assert code == 0
    assert "same" in out


def test_find_with_no_source_and_empty_cellar(env):
    code, out, err = env.run("find", "alpha")
    assert code == 2
    assert "no sources registered" in err


def test_find_with_read_only_home_fails(env):
    if os.geteuid() == 0:
        pytest.skip("root can write to a read-only folder")
    env.cellar.mkdir()
    env.cellar.chmod(0o500)
    try:
        code, out, err = env.run("find", "alpha")
    finally:
        env.cellar.chmod(0o700)
    assert code == 1
    assert err.startswith("error:")
