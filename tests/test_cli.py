import json
from pathlib import Path

import pytest

from agentcellar.cli import main
from conftest import claude_text, codex_text, make_folder


def test_version_flag_prints_the_version(capsys):
    with pytest.raises(SystemExit) as exit_:
        main(["--version"])
    assert exit_.value.code == 0
    assert capsys.readouterr().out.strip() == "agentcellar 0.1.0.dev0"


# -- find --------------------------------------------------------------------------------------

GOLDEN_FIND = Path(__file__).parent / "golden" / "find.json"


def find_world(env):
    claude = make_folder(
        env.root / "claude",
        {
            "reviewer.md": claude_text(
                "code-reviewer", "Reviews pull requests.", "Check the diff.\n"
            ),
            "writer.md": claude_text("test-writer", "Writes unit tests.", "Cover edge cases.\n"),
            "broken.md": "no frontmatter",
        },
    )
    codex = make_folder(
        env.root / "codex",
        {"writer.toml": codex_text("test-writer", "Writes unit tests for Codex.")},
    )
    env.run("sources", "add", str(claude))
    env.run("sources", "add", str(codex))
    return claude, codex


def test_find_table_verdict_first(env):
    find_world(env)
    code, out, err = env.run("find", "unit tests")
    assert code == 0
    lines = out.splitlines()
    assert lines[0] == "1 candidate"
    assert lines[1].split()[:3] == ["RANK", "NAME", "PLATFORMS"]
    assert lines[2].split()[:3] == ["1", "test-writer", "claude,"]
    assert "2 copies (" in lines[2] and "writer.md" not in lines[2]
    assert err.count("warning:") == 1
    assert all(len(line) <= 100 for line in lines)
    full = env.run("find", "unit tests", "--verbose")[1].splitlines()[2]
    assert "writer.md" in full and "writer.toml" in full


def test_find_two_candidates_verdict(env):
    find_world(env)
    assert env.run("find", "pull requests unit tests")[1].splitlines()[0] == "2 candidates"


def test_find_no_match_says_no_agent_matches(env):
    find_world(env)
    code, out, _ = env.run("find", "kubernetes")
    assert (code, out) == (0, "no agent matches\n")


def test_find_json_matches_golden(env):
    find_world(env)
    code, out, err = env.run("find", "unit tests", "--json")
    assert code == 0
    assert out.replace(str(env.root), "<root>") == GOLDEN_FIND.read_text(encoding="utf-8")
    assert json.loads(out)["status"] == "MATCH"
    assert err.startswith("warning:")


def test_find_without_sources_explains_sources_add(env):
    for extra in ((), ("--json",)):
        code, out, err = env.run("find", "anything", *extra)
        assert code == 2
        assert out == ""
        assert err.startswith("error:") and "sources add" in err


def test_find_empty_query_exits_2(env):
    find_world(env)
    code, out, err = env.run("find", "  ")
    assert (code, out) == (2, "")
    assert err.startswith("error:")


def test_find_limit_is_checked_by_argparse(env):
    find_world(env)
    for bad in ("0", "21", "x"):
        assert env.run("find", "tests", "--limit", bad)[0] == 2
    assert env.run("find", "tests", "--limit", "1")[0] == 0


def test_find_platform_and_source_filters(env):
    claude, codex = find_world(env)
    only_codex = json.loads(env.run("find", "unit tests", "--platform", "codex", "--json")[1])
    assert only_codex["candidates"][0]["platforms"] == ["codex"]
    only_claude = json.loads(env.run("find", "unit tests", "--source", str(claude), "--json")[1])
    assert only_claude["candidates"][0]["platforms"] == ["claude"]
    code, _, err = env.run("find", "unit tests", "--source", str(env.root / "elsewhere"))
    assert code == 1
    assert "not a registered source" in err
