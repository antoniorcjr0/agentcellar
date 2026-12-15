import json
from pathlib import Path

import pytest

from conftest import claude_text, codex_text, make_folder

GOLDEN = Path(__file__).parent / "golden" / "list.json"
LONG_TEXT = ("word " * 30).strip() + "\nsecond line"


def world(env):
    """Two sources with a duplicate name, a long description, and one broken file of each kind."""
    claude = make_folder(
        env.root / "claude",
        {
            "zeta.md": claude_text("zeta", "Last one."),
            "alpha.md": claude_text("alpha", json.dumps(LONG_TEXT)),
            "shared.md": claude_text("shared", "Same name, claude side."),
            "notes.txt": "ignored",
            "no-frontmatter.md": "Just text.\n",
            "empty-frontmatter.md": "---\n---\nBody\n",
            "unclosed.md": "---\nname: a\n",
            "not-a-mapping.md": "---\n- a\n---\n",
            "no-name.md": "---\ndescription: d\n---\n",
            "bad-yaml.md": "---\nname: [x\n---\n",
            "bad-utf8.md": b"---\nname: \xff\n---\n",
        },
    )
    codex = make_folder(
        env.root / "codex",
        {
            "planner.toml": codex_text("planner", "Plans."),
            "other-file-name.toml": codex_text("shared", "Same name, codex side."),
            "no-instructions.toml": 'name = "a"\ndescription = "b"\n',
            "bad-toml.toml": "name = ",
            "wrong-type.toml": 'name = 1\ndescription = "b"\ndeveloper_instructions = "c"\n',
        },
    )
    env.run("sources", "add", str(claude))
    env.run("sources", "add", str(codex))
    return claude, codex


def test_lists_both_platforms_in_one_table(env):
    world(env)
    code, out, err = env.run("list")
    assert code == 0
    assert out.splitlines()[0].split() == ["PLATFORM", "NAME", "DESCRIPTION", "SOURCE", "NOTE"]
    rows = [line.split()[:2] for line in out.splitlines()[1:6]]
    assert ["claude", "alpha"] in rows
    assert ["codex", "planner"] in rows


def test_sorted_by_platform_then_name(env):
    world(env)
    data = json.loads(env.run("list", "--json")[1])
    keys = [(a["platform"], a["name"]) for a in data["agents"]]
    assert keys == [
        ("claude", "alpha"),
        ("claude", "shared"),
        ("claude", "zeta"),
        ("codex", "planner"),
        ("codex", "shared"),
    ]


def test_filter_by_platform(env):
    world(env)
    data = json.loads(env.run("list", "--platform", "codex", "--json")[1])
    assert {a["platform"] for a in data["agents"]} == {"codex"}
    assert data["summary"] == {"claude": 0, "codex": 2, "skipped": 3}
    assert not data["skipped"][0]["path"].endswith(".md")


def test_filter_by_source(env):
    claude, _ = world(env)
    data = json.loads(env.run("list", "--source", str(claude), "--json")[1])
    assert {a["platform"] for a in data["agents"]} == {"claude"}
    assert data["summary"]["codex"] == 0
    assert not any(a["duplicate_name"] for a in data["agents"])


def test_filter_by_unregistered_source_is_an_error(env):
    world(env)
    code, out, err = env.run("list", "--source", str(env.root / "other"))
    assert code == 1
    assert "not a registered source" in err
    assert out == ""


def test_description_is_shortened_in_table_and_complete_in_json(env):
    world(env)
    table = env.run("list")[1]
    row = next(line for line in table.splitlines() if " alpha " in line)
    assert "..." in row
    assert "second line" not in row
    data = json.loads(env.run("list", "--json")[1])
    alpha = next(a for a in data["agents"] if a["name"] == "alpha")
    assert alpha["description"] == LONG_TEXT


def test_summary_counts_per_platform_and_skipped(env):
    world(env)
    out = env.run("list")[1]
    assert "claude: 3, codex: 2, skipped: 10" in out.splitlines()


@pytest.mark.parametrize(
    ("file", "reason"),
    [
        ("no-frontmatter.md", "no frontmatter"),
        ("empty-frontmatter.md", "empty frontmatter"),
        ("unclosed.md", "unclosed frontmatter"),
        ("not-a-mapping.md", "not a mapping"),
        ("no-name.md", "'name'"),
        ("bad-yaml.md", "invalid YAML"),
        ("bad-utf8.md", "UTF-8"),
        ("no-instructions.toml", "'developer_instructions'"),
        ("bad-toml.toml", "invalid TOML"),
        ("wrong-type.toml", "'name' must be a string"),
    ],
)
def test_broken_file_is_skipped_with_warning_after_table(env, file, reason):
    world(env)
    code, out, err = env.run("list")
    assert code == 0
    lines = out.splitlines()
    warning = next(line for line in lines if line.startswith("warning:") and file in line)
    assert reason in warning
    assert lines.index(warning) > max(i for i, line in enumerate(lines) if "alpha" in line)
    assert err == ""


def test_missing_source_folder_is_a_warning(env):
    folder = make_folder(env.root / "gone", {"a.md": claude_text("a")})
    env.run("sources", "add", str(folder))
    (folder / "a.md").unlink()
    folder.rmdir()
    code, out, err = env.run("list")
    assert code == 0
    assert f"warning: {folder}: source folder not found" in out
    assert "skipped: 1" in out


def test_duplicate_names_are_listed_and_flagged(env):
    world(env)
    out = env.run("list")[1]
    flagged = [line for line in out.splitlines() if line.endswith("duplicate name")]
    assert len(flagged) == 2
    data = json.loads(env.run("list", "--json")[1])
    assert [a["name"] for a in data["agents"] if a["duplicate_name"]] == ["shared", "shared"]


def test_no_sources_registered(env):
    code, out, err = env.run("list")
    assert code == 0
    assert out.strip() == "no sources registered"
    assert json.loads(env.run("list", "--json")[1])["agents"] == []


def normalized(text: str, env) -> str:
    return text.replace(str(env.root), "<root>")


def test_json_output_matches_golden_file(env):
    world(env)
    out = normalized(env.run("list", "--json")[1], env)
    assert out == GOLDEN.read_text(encoding="utf-8")


def test_json_output_is_identical_across_runs(env):
    world(env)
    assert env.run("list", "--json")[1] == env.run("list", "--json")[1]
