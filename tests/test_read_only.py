import asyncio
import json

import pytest

from conftest import (
    cellar_path,
    claude_text,
    codex_text,
    make_folder,
    snapshot,
    unsafe_claude_text,
)
from test_mcp_server import open_session, payload, register


def make_sources(root):
    # The marker is inside the source, so a payload that ran would change the snapshot.
    claude = make_folder(
        root / "claude",
        {
            "good.md": claude_text("good"),
            "solo.md": claude_text("solo"),
            "broken.md": "no frontmatter",
            "unsafe.md": unsafe_claude_text(root / "claude" / "marker"),
        },
    )
    codex = make_folder(
        root / "codex",
        {"good.toml": codex_text("good"), "broken.toml": "name = "},
    )
    nested = make_folder(root / "claude" / "nested", {"deep.md": claude_text("deep")})
    assert nested.is_dir()
    return claude, codex


COMMANDS = {
    "sources add": lambda c, x: ("sources", "add", str(c)),
    "sources add --platform": lambda c, x: ("sources", "add", str(x), "--platform", "codex"),
    "sources list": lambda c, x: ("sources", "list"),
    "list": lambda c, x: ("list",),
    "list --json": lambda c, x: ("list", "--json"),
    "list --platform": lambda c, x: ("list", "--platform", "claude"),
    "list --source": lambda c, x: ("list", "--source", str(c)),
    "find": lambda c, x: ("find", "good"),
    "find --json": lambda c, x: ("find", "good", "--json"),
    "find --platform": lambda c, x: ("find", "good", "--platform", "claude"),
    "find --source": lambda c, x: ("find", "good", "--source", str(c)),
    "adopt": lambda c, x: ("adopt", "solo"),
    "adopt --platform": lambda c, x: ("adopt", "good", "--platform", "codex"),
    "adopt --source": lambda c, x: ("adopt", "good", "--source", str(c)),
    "history": lambda c, x: ("history", "solo"),
    "restore": lambda c, x: ("restore", "solo", "1"),
    "status": lambda c, x: ("status",),
    "sources remove": lambda c, x: ("sources", "remove", str(c)),
}
NEEDS_CELLARED_SOLO = {"history", "restore"}


@pytest.mark.parametrize("name", COMMANDS)
def test_commands_never_modify_registered_sources(env, name):
    claude, codex = make_sources(env.root)
    # The commands that read sources need them registered first.
    env.run("sources", "add", str(claude))
    env.run("sources", "add", str(codex))
    if name == "sources add":
        env.run("sources", "remove", str(claude))
    if name == "sources add --platform":
        env.run("sources", "remove", str(codex))
    if name in NEEDS_CELLARED_SOLO:
        assert env.run("adopt", "solo")[0] == 0
    before = {d: snapshot(d) for d in (claude, codex)}
    code, _, _ = env.run(*COMMANDS[name](claude, codex))
    assert code == 0
    assert {d: snapshot(d) for d in (claude, codex)} == before


def test_server_never_writes(env):
    claude, codex = register(env)
    assert env.run("adopt", "code-reviewer")[0] == 0
    cellar_path(env, "claude", "code-reviewer").write_text(
        claude_text("code-reviewer", "Edited by hand.", "Hand body.\n"), encoding="utf-8"
    )  # a hand edit that no command has recorded yet
    before = {d: snapshot(d) for d in (claude, codex, env.cellar)}

    async def run():
        async with open_session(env.cellar) as (session, _):
            for tool, arguments in [
                ("find_agent", {"task": "pull requests"}),
                ("find_agent", {"task": ""}),
                ("get_agent", {"name": "code-reviewer"}),
                ("find_agent", {"task": "edited by hand"}),
                ("get_agent", {"name": "missing"}),
                ("get_agent", {"name": "both"}),
                ("list_agents", {}),
                ("list_agents", {"platform": "gemini"}),
                ("plan_replication", {"name": "code-reviewer", "to": "codex"}),
                ("plan_replication", {"name": "missing", "to": "codex"}),
            ]:
                json.dumps(payload(await session.call_tool(tool, arguments)))

    asyncio.run(run())
    assert {d: snapshot(d) for d in (claude, codex)} == {d: before[d] for d in (claude, codex)}
    after = snapshot(env.cellar)
    added = {k for k in after if k not in before[env.cellar]}
    assert added and all(k == "plans" or k.startswith("plans/") for k in added)
    assert {k: v for k, v in after.items() if k not in added} == before[env.cellar]
