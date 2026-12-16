"""Hostile names, crashes, concurrency and the own-folder-only rule for the cellar."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from agentcellar.cli import printable
from agentcellar.models import Agent
from agentcellar.cellar import (
    CellarError,
    adopt,
    locate,
    record,
    restore,
    sha256_hex,
    cellar_key,
)
from agentcellar.cellar_files import CellarFiles
from conftest import (
    claude_text,
    make_agent,
    make_folder,
    snapshot,
    cellar_path,
    cellar_versions,
)

HOSTILE_NAMES = [
    "../x",
    "/etc/passwd",
    "a/b",
    "a\\b",
    ".",
    "..",
    "a\x00b",
    "n" * 1000,
    "CON",
    "nul",
    "aux.txt",
    "COM1",
    "日本語の名前",
]


def toml_agent(name: str) -> str:
    return (
        f"name = {json.dumps(name, ensure_ascii=False)}\n"
        'description = "Hostile."\ndeveloper_instructions = "Body."\n'
    )


@pytest.mark.parametrize("name", HOSTILE_NAMES)
def test_hostile_names_stay_inside_the_cellar(env, name):
    folder = make_folder(env.root / "codex", {"agent.toml": toml_agent(name)})
    env.run("sources", "add", str(folder))
    outside = {k: v for k, v in snapshot(env.root).items() if not k.startswith("cellar")}
    code, out, err = env.run("adopt", name)
    assert code == 0, err
    home = env.cellar.resolve()
    created = list(env.cellar.rglob("*"))
    assert created
    for path in created:
        assert path.resolve().is_relative_to(home)
        assert len(path.name.encode("utf-8")) <= 255
    assert {k: v for k, v in snapshot(env.root).items() if not k.startswith("cellar")} == outside
    (version,) = cellar_versions(env, "codex", name)
    assert version.name == name
    code, out, err = env.run("history", name)
    assert code == 0
    assert out.splitlines()[0] == f"codex {printable(name)}"


def test_names_differing_by_case_or_punctuation_get_distinct_paths(env):
    names = ["Agent", "agent", "a b", "a-b"]
    folder = make_folder(
        env.root / "codex",
        {f"{i}.toml": toml_agent(name) for i, name in enumerate(names)},
    )
    env.run("sources", "add", str(folder))
    for name in names:
        assert env.run("adopt", name)[0] == 0
    paths = {cellar_path(env, "codex", name) for name in names}
    assert len(paths) == len(names)
    assert len({str(p).lower() for p in paths}) == len(names)
    assert all(p.is_file() for p in paths)


def folder_of(env, name):
    return env.cellar / "history" / "agents" / "claude" / cellar_key(name)


def fail_replace_at(monkeypatch, number):
    """Make the `number`-th os.replace call fail, as a crash would."""
    real = os.replace
    calls = []

    def replace(source, target):
        calls.append(target)
        if len(calls) == number:
            raise OSError("simulated crash")
        real(source, target)

    monkeypatch.setattr(os, "replace", replace)


def test_crash_between_temp_write_and_rename_keeps_old_state(env, monkeypatch):
    original = claude_text("helper")
    folder = make_folder(env.root / "claude", {"helper.md": original})
    env.run("sources", "add", str(folder))
    env.run("adopt", "helper")
    (cellar_path(env, "claude", "helper")).write_text(claude_text("helper", "Edit."))
    env.run("status")
    current = cellar_path(env, "claude", "helper").read_bytes()
    history = snapshot(env.cellar / "history")
    with monkeypatch.context() as patch:
        fail_replace_at(patch, 1)
        code, out, err = env.run("restore", "helper", "1")
    assert code == 1
    assert "simulated crash" in err
    assert cellar_path(env, "claude", "helper").read_bytes() == current
    after = snapshot(env.cellar / "history")
    leftovers = [k for k in after if "/.av-" in "/" + k]
    assert len(leftovers) == 1
    assert {k: v for k, v in after.items() if k not in leftovers} == history
    code, out, err = env.run("status")
    assert code == 0
    assert "note: removed the leftover temporary file" in err
    assert not [p for p in env.cellar.rglob(".av-*")]
    assert snapshot(env.cellar / "history") == history


@pytest.mark.parametrize(
    ("operation", "crash_at"),
    [("adopt", n) for n in (1, 2, 3, 4)]
    + [("restore", n) for n in (1, 2, 3, 4)]
    + [("edit", n) for n in (1, 2, 3)],
)
def test_crash_at_each_step_of_a_version_write(env, monkeypatch, operation, crash_at):
    """D6 steps: 1 version bytes, 2 pending record, 3 current file (not for an edit), 4 commit."""
    original = claude_text("helper")
    folder = make_folder(env.root / "claude", {"helper.md": original})
    env.run("sources", "add", str(folder))
    if operation != "adopt":
        env.run("adopt", "helper")
        cellar_path(env, "claude", "helper").write_text(claude_text("helper", "Edit."))
    if operation == "restore":
        env.run("status")
    command = {
        "adopt": ("adopt", "helper"),
        "restore": ("restore", "helper", "1"),
        "edit": ("status",),
    }[operation]
    with monkeypatch.context() as patch:
        fail_replace_at(patch, crash_at)
        assert env.run(*command)[0] == 1
    old = {"adopt": [], "restore": [(1, "adopt"), (2, "edit")], "edit": [(1, "adopt")]}[operation]
    new = {
        "adopt": [(1, "adopt")],
        "restore": [(1, "adopt"), (2, "edit"), (3, "restore")],
        "edit": [(1, "adopt"), (2, "edit")],
    }[operation]
    assert env.run("status")[0] == 0  # the next command repairs, and detects an edit again
    store = CellarFiles(env.cellar)
    key = cellar_key("helper")
    got = [(v.version, v.reason) for v in store.versions("claude", key)]
    expected = new if crash_at == 4 or operation == "edit" else old
    assert got == expected
    current = store.read_current("claude", key)
    if got:
        assert sha256_hex(current) == store.versions("claude", key)[-1].sha256
        assert store.read_version("claude", key, got[-1][0]) == current
    else:
        assert current is None
    leftovers = [p.name for p in env.cellar.rglob("*") if p.is_file()]
    assert not [n for n in leftovers if n.startswith(".av-") or "pending" in n]
    # No number is skipped or reused: the next write continues the sequence.
    edit_text = claude_text("helper", "Later.")
    if got:
        cellar_path(env, "claude", "helper").write_text(edit_text)
        env.run("status")
        numbers = [v.version for v in store.versions("claude", key)]
        assert numbers == list(range(1, len(got) + 2))
    else:
        assert env.run("adopt", "helper")[0] == 0
        assert [v.version for v in store.versions("claude", key)] == [1]


WORKER = """
import sys
from pathlib import Path
from agentcellar.cellar import record
from agentcellar.cellar_files import locked_cellar

home, label, count = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3])
for i in range(count):
    with locked_cellar(home) as (store, _):
        record(store, "claude", "shared", f"{label}-{i}\\n".encode(), "restore", None)
"""


def test_four_processes_record_versions_concurrently(tmp_path):
    """I20: one lock, so every version is recorded once and the numbers have no gap."""
    home = tmp_path / "home"
    count = 8
    processes = [
        subprocess.Popen([sys.executable, "-c", WORKER, str(home), f"p{n}", str(count)])
        for n in range(4)
    ]
    assert [p.wait(timeout=120) for p in processes] == [0, 0, 0, 0]
    store = CellarFiles(home)
    key = cellar_key("shared")
    versions = store.versions("claude", key)
    assert [v.version for v in versions] == list(range(1, 4 * count + 1))
    contents = set()
    for v in versions:
        data = store.read_version("claude", key, v.version)
        assert sha256_hex(data) == v.sha256
        contents.add(data)
    assert len(contents) == 4 * count
    assert store.read_current("claude", key) == store.read_version("claude", key, 4 * count)
    assert store.repair() == []


def test_cellar_commands_write_only_in_the_home(env):
    """I25: the rest of the temporary root is unchanged by every cellar command."""
    claude = make_folder(env.root / "claude", {"helper.md": claude_text("helper")})
    env.run("sources", "add", str(claude))

    def outside():
        return {k: v for k, v in snapshot(env.root).items() if not k.startswith("cellar")}

    before = outside()
    assert env.run("adopt", "helper")[0] == 0
    cellar_path(env, "claude", "helper").write_text(claude_text("helper", "Edited."))
    for command in (
        ("history", "helper"),
        ("restore", "helper", "1"),
        ("status",),
        ("list",),
        ("find", "helper"),
    ):
        assert env.run(*command)[0] == 0
        assert outside() == before
    assert (env.cellar / "history").is_dir()


class RecordingStore:
    """Fails the test if the core reaches storage."""

    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        def call(*args, **kwargs):
            self.calls.append(name)
            raise AssertionError(f"storage was reached through {name}")

        return call


def test_invalid_platform_never_reaches_storage(tmp_path):
    """I16: the platform is checked before any path or storage call."""
    store = RecordingStore()
    agent = make_agent("x", platform="gemini")
    attempts = [
        lambda: adopt(store, agent, b""),
        lambda: record(store, "gemini", "x", b"", "adopt", None),
        lambda: locate(store, "x", "gemini"),
        lambda: restore(store, "x", 1, "gemini"),
    ]
    for attempt in attempts:
        with pytest.raises(CellarError, match="platform must be one of"):
            attempt()
    assert store.calls == []
    files = CellarFiles(tmp_path / "home")
    for platform in ("gemini", "../claude", ""):
        with pytest.raises(CellarError):
            files.current_path(platform, "k")
        with pytest.raises(CellarError):
            files.versions(platform, "k")
    assert not (tmp_path / "home").exists()


def test_adopt_checks_the_bytes_it_was_given(tmp_path):
    store = CellarFiles(tmp_path / "home")
    agent = Agent("claude", "x", "d", "", "/s/x.md", sha256_hex(b"one"), {})
    with pytest.raises(CellarError, match="changed while it was read"):
        adopt(store, agent, b"two")
    assert not (tmp_path / "home").exists()


def test_a_broken_version_record_is_reported_not_crashed_on(env):
    claude = make_folder(env.root / "claude", {"helper.md": claude_text("helper")})
    env.run("sources", "add", str(claude))
    env.run("adopt", "helper")
    record_file = folder_of(env, "helper") / "v1.json"
    record_file.write_text("{not json", encoding="utf-8")
    code, out, err = env.run("history", "helper")
    assert code == 1
    assert str(record_file) in err
    code, out, err = env.run("status")
    assert code == 0
    assert f"damaged: {record_file}" in out
    assert Path(record_file).read_text(encoding="utf-8") == "{not json"


def damaged_world(env):
    """One agent whose v1.json is invalid JSON and one healthy agent."""
    claude = make_folder(
        env.root / "claude",
        {"broken.md": claude_text("broken"), "healthy.md": claude_text("healthy", "Healthy one.")},
    )
    env.run("sources", "add", str(claude))
    assert env.run("adopt", "broken")[0] == 0
    assert env.run("adopt", "healthy")[0] == 0
    damaged = folder_of(env, "broken") / "v1.json"
    damaged.write_text("{not json", encoding="utf-8")
    return damaged


ISOLATION_ON_THE_DAMAGED_AGENT = {
    "history": ("history", "broken"),
    "restore": ("restore", "broken", "1"),
    "adopt": ("adopt", "broken"),
    "replicate": ("replicate", "broken", "--to", "codex", "--yes"),
}
ISOLATION_ON_THE_REST = {
    "list": ("list",),
    "find": ("find", "healthy"),
    "status": ("status",),
}


@pytest.mark.parametrize("command", [*ISOLATION_ON_THE_DAMAGED_AGENT, *ISOLATION_ON_THE_REST])
def test_damaged_record_blocks_only_its_agent(env, command):
    damaged = damaged_world(env)
    if command in ISOLATION_ON_THE_DAMAGED_AGENT:
        code, out, err = env.run(*ISOLATION_ON_THE_DAMAGED_AGENT[command])
        assert code == 1
        assert str(damaged) in err
    else:
        code, out, err = env.run(*ISOLATION_ON_THE_REST[command])
        assert code == 0
        assert "healthy" in out
    # The healthy agent keeps working, whatever was run before.
    assert env.run("history", "healthy")[0] == 0
    assert damaged.read_text(encoding="utf-8") == "{not json"


def test_cellar_and_source_readers_cover_the_same_platforms():
    from agentcellar import sources, cellar

    assert cellar.READ_AGENT.keys() == sources.READERS.keys()
