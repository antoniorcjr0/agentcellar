"""End to end: the SDK's stdio client against a subprocess running `agentcellar serve`."""

import asyncio
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from conftest import claude_text, codex_text, make_folder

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

