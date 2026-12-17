import json
import unicodedata
from pathlib import Path

import pytest

from agentcellar import sources
from agentcellar.models import Skipped
from conftest import (
    cellar_path,
    cellar_world,
    claude_text,
    codex_text,
    make_folder,
    unsafe_claude_text,
)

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
    assert out.splitlines()[0].split() == [
        "PLATFORM",
        "NAME",
        "DESCRIPTION",
        "SOURCE",
        "CELLAR",
        "NOTE",
    ]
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


NESTED = "[" * 5000 + "]" * 5000


@pytest.mark.parametrize(
    ("file", "content"),
    [
        ("deep.toml", "x = " + NESTED),
        ("deep.md", "---\nname: a\ndescription: b\nx: " + NESTED + "\n---\n"),
        ("bad.md", b"---\nname: \xff\n---\n"),
        ("bad.toml", b'name = "\xff"'),
    ],
)
def test_content_failures_never_stop_list(env, file, content):
    suffix = Path(file).suffix
    good = claude_text("good") if suffix == ".md" else codex_text("good")
    folder = make_folder(env.root / "src", {"good" + suffix: good, file: content})
    env.run("sources", "add", str(folder))
    code, out, err = env.run("list")
    assert code == 0
    assert err == ""
    assert " good " in out
    assert f"warning: {folder / file}: " in out
    assert "skipped: 1" in out


def test_unsafe_yaml_tag_file_is_skipped(env):
    marker = env.root / "src" / "marker"
    folder = make_folder(
        env.root / "src", {"good.md": claude_text("good"), "evil.md": unsafe_claude_text(marker)}
    )
    env.run("sources", "add", str(folder))
    code, out, err = env.run("list")
    assert code == 0
    assert f"warning: {folder / 'evil.md'}: " in out
    assert "skipped: 1" in out
    assert not marker.exists()


def test_control_characters_are_replaced_in_table_and_warnings(env, monkeypatch):
    name = "evil\nname\x1b[31mRED"
    folder = make_folder(
        env.root / "src",
        {"a.md": claude_text(json.dumps(name), r'"one\rtwo\tthree\x7ffour"')},
    )
    env.run("sources", "add", str(folder))
    real_scan = sources.scan_source

    def scan_with_hostile_skip(source):
        agents, skipped = real_scan(source)
        return agents, [*skipped, Skipped("bad\npath\x1b[0m", "line one\nline two\x9b")]

    monkeypatch.setattr(sources, "scan_source", scan_with_hostile_skip)
    code, out, err = env.run("list")
    assert code == 0
    lines = out.splitlines()
    assert sum("evil" in line for line in lines) == 1
    assert not [c for c in out.replace("\n", "") if unicodedata.category(c) == "Cc"]
    warnings = [line for line in lines if line.startswith("warning:")]
    assert warnings == ["warning: bad path [0m: line one line two "]
    data = json.loads(env.run("list", "--json")[1])
    assert data["agents"][0]["name"] == name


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
    assert out == (
        "no sources registered\nclaude: 0, codex: 0, skipped: 0\n"
        "not read: managed settings, --agents, plugins\n"
    )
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


def test_list_resolves_cellared_agents(env):
    folder = cellar_world(env)
    data = json.loads(env.run("list", "--json")[1])
    rows = {a["name"]: a for a in data["agents"]}
    assert sorted(rows) == ["changed", "plain", "same"]
    assert len(data["agents"]) == 3
    for name in ("same", "changed"):
        assert rows[name]["in_cellar"] is True
        assert rows[name]["source_path"] == str(cellar_path(env, "claude", name))
    assert rows["same"]["source_differs"] is False
    assert rows["changed"]["source_differs"] is True
    assert rows["changed"]["description"] == "Handles beta work."
    assert rows["plain"]["in_cellar"] is False
    assert rows["plain"]["source_differs"] is False
    assert rows["plain"]["source_path"] == str(folder / "plain.md")
    table = env.run("list")[1].splitlines()
    assert next(line for line in table if " same " in line).split()[-1] == "yes"
    assert "yes (source differs)" in next(line for line in table if " changed " in line)
    assert next(line for line in table if " plain " in line).split()[-1] == "no"
    # The filters apply to the cellar agents too.
    assert len(json.loads(env.run("list", "--platform", "codex", "--json")[1])["agents"]) == 0
    by_source = json.loads(env.run("list", "--source", str(folder), "--json")[1])["agents"]
    assert {a["name"]: a["in_cellar"] for a in by_source} == {
        "same": True,
        "changed": True,
        "plain": False,
    }


def test_list_source_filter_leaves_out_cellared_agents_the_source_does_not_hold(env):
    cellar_world(env)
    other = make_folder(env.root / "other", {"o.md": claude_text("other")})
    env.run("sources", "add", str(other))
    data = json.loads(env.run("list", "--source", str(other), "--json")[1])
    assert [a["name"] for a in data["agents"]] == ["other"]


@pytest.mark.parametrize(
    ("text", "reason"),
    [("no frontmatter at all\n", "no frontmatter"), (claude_text("renamed"), "'renamed'")],
)
def test_unreadable_cellar_file_is_skipped_and_masks_source(env, text, reason):
    folder = cellar_world(env)
    cellar_path(env, "claude", "same").write_text(text, encoding="utf-8")
    code, out, err = env.run("list", "--json")
    assert code == 0
    assert "recorded a hand edit of claude same" in err
    data = json.loads(out)
    assert sorted(a["name"] for a in data["agents"]) == ["changed", "plain"]
    (skipped,) = data["skipped"]
    assert skipped["path"] == str(cellar_path(env, "claude", "same"))
    assert reason in skipped["reason"]
    assert str(folder / "same.md") not in out
    assert data["summary"]["skipped"] == 1


def test_list_with_no_source_shows_cellar_agents(env):
    folder = cellar_world(env)
    env.run("sources", "remove", str(folder))
    code, out, err = env.run("list")
    assert code == 0
    assert "no sources registered" not in out
    assert "same" in out and "changed" in out and "plain" not in out
    data = json.loads(env.run("list", "--json")[1])
    assert sorted(a["name"] for a in data["agents"]) == ["changed", "same"]
    assert all(a["in_cellar"] and not a["source_differs"] for a in data["agents"])


def test_list_with_no_source_and_empty_cellar(env):
    code, out, err = env.run("list")
    assert code == 0
    assert out.startswith("no sources registered\n")


def test_list_on_a_new_home_creates_only_home_and_lock(env):
    assert not env.cellar.exists()
    code, out, err = env.run("list")
    assert code == 0
    assert out.startswith("no sources registered\n")
    assert [p.name for p in env.cellar.iterdir()] == ["cellar.lock"]


def test_columns_stay_apart_when_a_source_path_is_long(env):
    deep = env.root.joinpath(*["a-long-folder-name"] * 8)
    make_folder(deep, {"alpha.md": claude_text("alpha", "Does a job.")})
    env.run("sources", "add", str(deep))
    code, out, _ = env.run("list")
    assert code == 0
    table = out.split("\n\n")[0].splitlines()
    start = table[0].index("CELLAR")
    assert table[0].index("SOURCE") < start
    for line in table:
        assert line[start - 2 : start] == "  "
    assert str(deep) in table[1]
    assert table[1][start:].split()[0] == "no"
