"""End to end: the SDK's stdio client against a subprocess running `agentcellar serve`."""

import asyncio
import json
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from conftest import (
    claude_text,
    codex_text,
    make_folder,
    cellar_path,
    cellar_versions,
    cellar_world,
)

ENTRY = str(Path(sys.executable).parent / "agentcellar")


def parameters(home: Path) -> StdioServerParameters:
    return StdioServerParameters(
        command=ENTRY, args=["serve"], env={**os.environ, "AGENTCELLAR_HOME": str(home)}
    )


@asynccontextmanager
async def open_session(home: Path):
    async with stdio_client(parameters(home)) as (read, write):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            yield session, init


def payload(result) -> dict:
    assert result.structuredContent is not None
    return result.structuredContent


def call(env, tool: str, **arguments) -> dict:
    async def run():
        async with open_session(env.cellar) as (session, _):
            return payload(await session.call_tool(tool, arguments))

    return asyncio.run(run())


def register(env):
    claude = make_folder(
        env.root / "claude",
        {
            "reviewer.md": claude_text("code-reviewer", "Reviews pull requests.", "Check diffs.\n"),
            "both.md": claude_text("both", "Does both things.", "Claude body.\n"),
        },
    )
    codex = make_folder(
        env.root / "codex", {"both.toml": codex_text("both", "Does both things too.")}
    )
    env.run("sources", "add", str(claude))
    env.run("sources", "add", str(codex))
    return claude, codex


def test_initialize_and_list_tools(env):
    register(env)

    async def run():
        async with open_session(env.cellar) as (session, _):
            return {t.name for t in (await session.list_tools()).tools}

    assert asyncio.run(run()) == {"find_agent", "get_agent", "list_agents"}


def test_find_agent(env):
    register(env)
    result = call(env, "find_agent", task="review pull requests")
    assert result["status"] == "MATCH"
    assert result["candidates"][0]["name"] == "code-reviewer"
    assert set(result["candidates"][0]) == {
        "name",
        "platforms",
        "description",
        "source_paths",
        "rank",
        "score",
        "in_cellar",
        "source_differs",
    }
    assert call(env, "find_agent", task="kubernetes")["status"] == "NO_MATCH"


def test_get_agent_returns_definition_and_note(env):
    register(env)
    result = call(env, "get_agent", name="code-reviewer")
    assert result["instructions"] == "Check diffs.\n"
    assert result["platform"] == "claude"
    assert "not an authority" in result["note"]


def test_list_agents(env):
    register(env)
    rows = call(env, "list_agents")["agents"]
    assert [(r["platform"], r["name"]) for r in rows] == [
        ("claude", "both"),
        ("claude", "code-reviewer"),
        ("codex", "both"),
    ]
    assert rows[0]["duplicate_name"] is True
    assert "instructions" not in rows[0]


def test_find_agent_error(env):
    register(env)
    assert "empty" in call(env, "find_agent", task="  ")["error"]
    assert "limit" in call(env, "find_agent", task="x", limit=21)["error"]


def test_get_agent_errors(env):
    register(env)
    assert "no agent named" in call(env, "get_agent", name="missing")["error"]
    both = call(env, "get_agent", name="both")["error"]
    assert "claude" in both and "codex" in both
    assert call(env, "get_agent", name="both", platform="codex")["platform"] == "codex"


def test_list_agents_error(env):
    register(env)
    assert "platform" in call(env, "list_agents", platform="gemini")["error"]


def test_server_sees_source_added_after_start(env):
    claude, _ = register(env)
    extra = make_folder(env.root / "extra", {"late.md": claude_text("late-agent", "Arrives late.")})

    async def run():
        async with open_session(env.cellar) as (session, _):
            before = payload(await session.call_tool("list_agents", {}))
            env.run("sources", "add", str(extra))
            after = payload(await session.call_tool("find_agent", {"task": "arrives late"}))
            return before, after

    before, after = asyncio.run(run())
    assert "late-agent" not in {r["name"] for r in before["agents"]}
    assert after["candidates"][0]["name"] == "late-agent"


def test_two_servers_at_once(env):
    register(env)

    async def run():
        async with open_session(env.cellar) as (first, _):
            async with open_session(env.cellar) as (second, _):
                return [
                    payload(await s.call_tool("find_agent", {"task": "pull requests"}))
                    for s in (first, second)
                ]

    answers = asyncio.run(run())
    assert [a["status"] for a in answers] == ["MATCH", "MATCH"]


def test_invalid_argument_type_is_a_tool_error(env):
    register(env)

    async def run():
        async with open_session(env.cellar) as (session, _):
            bad = await session.call_tool("find_agent", {"task": "x", "limit": "abc"})
            good = await session.call_tool("find_agent", {"task": "review pull requests"})
            return bad, good

    bad, good = asyncio.run(run())
    assert bad.isError is True
    assert good.isError is False
    assert payload(good)["status"] == "MATCH"


def test_instructions_under_2048_characters(env):
    async def run():
        async with open_session(env.cellar) as (_, init):
            return init.instructions

    instructions = asyncio.run(run())
    assert instructions and len(instructions) < 2048


def test_find_agent_resolves_cellar(env):
    folder = cellar_world(env)
    found = {c["name"]: c for c in call(env, "find_agent", task="alpha beta gamma")["candidates"]}
    assert sorted(found) == ["changed", "plain", "same"]
    assert (found["same"]["in_cellar"], found["same"]["source_differs"]) == (True, False)
    assert (found["changed"]["in_cellar"], found["changed"]["source_differs"]) == (True, True)
    assert (found["plain"]["in_cellar"], found["plain"]["source_differs"]) == (False, False)
    for name in ("same", "changed"):
        assert found[name]["source_paths"] == [str(cellar_path(env, "claude", name))]
    assert found["plain"]["source_paths"] == [str(folder / "plain.md")]


def test_get_agent_resolves_cellar(env):
    folder = cellar_world(env)
    same = call(env, "get_agent", name="same")
    changed = call(env, "get_agent", name="changed")
    plain = call(env, "get_agent", name="plain")
    assert (same["in_cellar"], same["source_differs"]) == (True, False)
    assert (changed["in_cellar"], changed["source_differs"]) == (True, True)
    assert (plain["in_cellar"], plain["source_differs"]) == (False, False)
    assert same["source_path"] == str(cellar_path(env, "claude", "same"))
    assert changed["source_path"] == str(cellar_path(env, "claude", "changed"))
    assert changed["description"] == "Handles beta work."
    assert plain["source_path"] == str(folder / "plain.md")
    assert "not an authority" in changed["note"]


def test_list_agents_resolves_cellar(env):
    folder = cellar_world(env)
    rows = {r["name"]: r for r in call(env, "list_agents")["agents"]}
    assert len(call(env, "list_agents")["agents"]) == 3
    assert (rows["same"]["in_cellar"], rows["same"]["source_differs"]) == (True, False)
    assert (rows["changed"]["in_cellar"], rows["changed"]["source_differs"]) == (True, True)
    assert (rows["plain"]["in_cellar"], rows["plain"]["source_differs"]) == (False, False)
    assert rows["same"]["source_path"] == str(cellar_path(env, "claude", "same"))
    assert rows["plain"]["source_path"] == str(folder / "plain.md")


def test_server_serves_an_unrecorded_hand_edit(env):
    cellar_world(env)
    cellar_path(env, "claude", "same").write_text(
        claude_text("same", "Edited by hand.", "Hand body.\n"), encoding="utf-8"
    )
    result = call(env, "get_agent", name="same")
    assert result["instructions"] == "Hand body.\n"
    assert len(cellar_versions(env, "claude", "same")) == 1


DAMAGED_CALLS = {
    "find_agent": {"task": "healthy"},
    "get_agent": {"name": "healthy"},
    "list_agents": {},
}


@pytest.mark.parametrize("tool", DAMAGED_CALLS)
def test_damaged_record_blocks_only_its_agent_mcp(env, tool):
    claude = make_folder(
        env.root / "claude",
        {"broken.md": claude_text("broken"), "healthy.md": claude_text("healthy", "Healthy one.")},
    )
    env.run("sources", "add", str(claude))
    assert env.run("adopt", "broken")[0] == 0
    assert env.run("adopt", "healthy")[0] == 0
    (cellar_path(env, "claude", "broken").parent / "v1.json").write_text("{x", encoding="utf-8")
    result = call(env, tool, **DAMAGED_CALLS[tool])
    assert "error" not in result
    assert "healthy" in json.dumps(result)
