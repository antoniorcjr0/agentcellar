import json

import pytest

from conftest import claude_text, codex_text, make_folder, snapshot


def registered(env) -> list[dict[str, str]]:
    return json.loads(env.config.read_text())["sources"]


def assert_error(env, *args, message=None):
    before = env.config.read_bytes() if env.config.exists() else None
    code, out, err = env.run(*args)
    assert code == 1
    assert err.startswith("error:")
    if message:
        assert message in err
    after = env.config.read_bytes() if env.config.exists() else None
    assert after == before
    return err


def test_sources_add_registers_a_claude_folder(env):
    folder = make_folder(env.root / "claude", {"a.md": claude_text("a")})
    code, out, err = env.run("sources", "add", str(folder))
    assert code == 0
    assert registered(env) == [{"path": str(folder), "platform": "claude"}]


def test_sources_add_registers_a_codex_folder(env):
    folder = make_folder(env.root / "codex", {"a.toml": codex_text("a")})
    assert env.run("sources", "add", str(folder))[0] == 0
    assert registered(env) == [{"path": str(folder), "platform": "codex"}]


def test_first_run_creates_the_home(env):
    assert not env.cellar.exists()
    assert env.run("sources", "list")[0] == 0
    assert env.cellar.is_dir()


def test_version_creates_nothing(env):
    env.run("--version")
    assert not env.cellar.exists()


def test_sources_add_rejects_a_missing_path(env):
    assert_error(env, "sources", "add", str(env.root / "nope"), message="does not exist")


def test_sources_add_rejects_a_file_path(env):
    file = make_folder(env.root / "f", {"a.md": claude_text("a")}) / "a.md"
    assert_error(env, "sources", "add", str(file), message="not a directory")


def test_sources_add_rejects_a_mixed_folder_without_platform(env):
    folder = make_folder(env.root / "m", {"a.md": claude_text("a"), "b.toml": codex_text("b")})
    assert_error(env, "sources", "add", str(folder), message="--platform")


def test_sources_add_accepts_a_mixed_folder_with_platform(env):
    folder = make_folder(env.root / "m", {"a.md": claude_text("a"), "b.toml": codex_text("b")})
    assert env.run("sources", "add", str(folder), "--platform", "codex")[0] == 0
    assert registered(env)[0]["platform"] == "codex"


def test_sources_add_rejects_a_folder_without_agent_files_and_no_platform(env):
    folder = make_folder(env.root / "empty", {"notes.txt": "x"})
    assert_error(env, "sources", "add", str(folder), message="--platform")


def test_sources_add_accepts_an_empty_folder_with_platform(env):
    folder = make_folder(env.root / "empty", {})
    assert env.run("sources", "add", str(folder), "--platform", "claude")[0] == 0


def test_sources_add_rejects_a_path_already_registered(env):
    folder = make_folder(env.root / "c", {"a.md": claude_text("a")})
    env.run("sources", "add", str(folder))
    assert_error(env, "sources", "add", str(folder), message="already registered")


def test_sources_add_resolves_symlinks_and_relative_forms(env):
    folder = make_folder(env.root / "c", {"a.md": claude_text("a")})
    link = env.root / "link"
    link.symlink_to(folder)
    env.run("sources", "add", str(link))
    assert registered(env)[0]["path"] == str(folder)
    assert_error(env, "sources", "add", str(folder / ".." / "c"), message="already registered")


def test_sources_list_shows_registered_sources(env):
    c = make_folder(env.root / "c", {"a.md": claude_text("a")})
    x = make_folder(env.root / "x", {"a.toml": codex_text("a")})
    env.run("sources", "add", str(c))
    env.run("sources", "add", str(x))
    code, out, err = env.run("sources", "list")
    assert code == 0
    assert out.splitlines() == [f"claude  {c}", f"codex  {x}"]


def test_sources_list_when_empty(env):
    code, out, err = env.run("sources", "list")
    assert code == 0
    assert out.strip() == "no sources registered"


def test_sources_remove_unregisters_a_source(env):
    folder = make_folder(env.root / "c", {"a.md": claude_text("a")})
    env.run("sources", "add", str(folder))
    assert env.run("sources", "remove", str(folder))[0] == 0
    assert registered(env) == []


def test_sources_remove_rejects_an_unregistered_path(env):
    env.run("sources", "list")
    assert_error(env, "sources", "remove", str(env.root / "other"), message="not a registered")


def test_sources_remove_works_when_the_folder_no_longer_exists(env):
    folder = make_folder(env.root / "c", {"a.md": claude_text("a")})
    env.run("sources", "add", str(folder))
    (folder / "a.md").unlink()
    folder.rmdir()
    assert env.run("sources", "remove", str(folder))[0] == 0
    assert registered(env) == []


@pytest.mark.parametrize("content", ["{not json", '{"sources": 3}', '{"sources": [{"path": "x"}]}'])
def test_corrupt_config_is_reported_and_left_unchanged(env, content):
    env.cellar.mkdir()
    env.config.write_text(content)
    folder = make_folder(env.root / "c", {"a.md": claude_text("a")})
    for args in (("sources", "list"), ("list",), ("sources", "add", str(folder))):
        err = assert_error(env, *args)
        assert "sources.json" in err
    assert env.config.read_text() == content


def test_no_source_is_added_without_the_user_asking(env):
    make_folder(env.home / ".claude" / "agents", {"a.md": claude_text("a")})
    make_folder(env.home / ".codex" / "agents", {"a.toml": codex_text("a")})
    env.run("list")
    env.run("sources", "list")
    assert not env.config.exists() or registered(env) == []


def test_commands_touch_nothing_outside_agentcellar_home(env):
    make_folder(env.home / ".claude" / "agents", {"a.md": claude_text("a")})
    folder = make_folder(env.root / "c", {"a.md": claude_text("a")})
    before_home = snapshot(env.home)
    outside = {p for p in snapshot(env.root) if not p.startswith("cellar")}
    commands = [
        ("sources", "list"),
        ("sources", "add", str(folder)),
        ("list",),
        ("list", "--json"),
        ("sources", "remove", str(folder)),
    ]
    for args in commands:
        env.run(*args)
        assert snapshot(env.home) == before_home
        assert {p for p in snapshot(env.root) if not p.startswith("cellar")} == outside
    assert env.cellar.is_dir()
