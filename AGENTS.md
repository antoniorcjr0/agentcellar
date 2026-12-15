# AGENTS.md

This repository is worked on by people and by AI coding sessions, in different sessions and tools. This file is the single source for agents. `CLAUDE.md` imports it.
**Start with [`CONTRIBUTING.md`](CONTRIBUTING.md)** (rules and workflow), then [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) (the invariants that must not break) and [`docs/decisions/`](docs/decisions/README.md) (the ADRs).

AgentCellar is a local-first library of agents and skills for Claude Code and Codex. Agents are plain files. There is no database, no language model and no API key inside AgentCellar. Everything runs locally.

## Commands
Python 3.11 or newer, and `uv`. Run these after each change and fix failures before moving on:
```bash
uv sync                  # create the environment and install dev tools
uv run pytest            # tests, including the repository rule tests
uv run ruff check .      # lint
uv run mypy src          # types
uv run agentcellar --version
```

## Layering
Defined in [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) and guarded by `tests/test_repo_rules.py`.
- **Core** modules are pure domain logic. They import no backend, no `sqlite3`, no `mcp` and no CLI.
- **Backends** implement the storage interface and may use the filesystem.
- **Front ends** (`cli.py`, later the MCP server and a read-only web page) are thin and call the core.
- A new module under `src/agentcellar/` must be listed in `CORE` or in the edge list in `tests/test_repo_rules.py`.

## Pitfalls found so far
- Pin the MCP SDK as `mcp<2` when it is added: v2 renamed `FastMCP`.
- Codex agent files cannot override the sandbox or MCP settings of a session.
- A Claude `tools` list has no Codex equivalent. Say so in any translation, do not drop it silently.
- `claude -p` stops background subagents after 10 minutes unless `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0` is set.
- An MCP server cannot register named subagents mid-session (ADR 0003).
- `permissions.deny` rules for absolute paths need a `//` prefix.

## Limits
- Never commit to `main` once the repository is public. Work on a branch.
- Do not push, add a remote, open issues or pull requests unless the owner asks.
- No new dependency without an ADR (`docs/decisions/`). The approved list is checked by `uv run pytest`.
- Do not weaken a rule test to make a change pass. Change the rule on purpose: ADR, then `docs/ARCHITECTURE.md`, then the test.
- Everything written is English. No personal data, home paths or secrets.
- Do not add product documents (PRD, roadmap, status, plans, epics or stories) to the repository.

## Running the development team
Agent definitions are in `.claude/agents/`: orchestrator, spec-engineer, implementer and reviewer. Start the team with:
```bash
claude --agent orchestrator
```
The agents hand work to each other through files in `.work/<slug>/` (brief, spec, build log, review). `.work/` is git-ignored. For unattended runs with `claude -p`, set `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0`, or background subagents are stopped after 10 minutes.
