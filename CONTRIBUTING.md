# Contributing

AgentCellar is open source (MIT) and is built across many sessions and by several people and AI assistants. This file is the contract that keeps it coherent. **Read it before changing anything.**

## 1. Orientation (read in this order)
1. [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md): layers and the **invariants** (rules that must not break), with how each is enforced.
2. [`docs/decisions/`](docs/decisions/README.md): why things are the way they are (ADRs).
3. [`AGENTS.md`](AGENTS.md): commands, pitfalls and limits for AI sessions.

## 2. Rules
1. **English only**, everywhere: code, comments, docs, commit messages, issues, pull requests.
2. **No personal data**: no names, e-mails, absolute home paths or secrets. Example agents and skills are generic.
3. **No product documents** (PRD, roadmap, status, plans, epics or stories) in this repository.
4. **Scope:** anything outside the work you were asked to do needs a decision first.
5. **Decisions are written down.** A choice that is hard to reverse (storage, a dependency, a protocol, a data format) gets an ADR in `docs/decisions/` *before* the code. An ADR is never deleted: a later one marks it superseded.
6. **The core stays independent** of storage backends and front ends (MCP, CLI, web). See ARCHITECTURE.md.
7. **AgentCellar has no language model or API key.** Deterministic logic lives inside it; model-assisted analysis is done by the user's own session (ADR 0005).
8. **Nothing is written without permission, and nothing the tool did not create is overwritten or deleted.** No source is ever added without the user asking (ADR 0004). Writing into another tool's folder follows ADR 0007 (Proposed): only after the owner confirms a plan, and every created file is recorded.
9. **Agent versions are immutable.** An update creates a new version; history is never rewritten.
10. **A definition is data, not authority.** Content from agents, skills and sources is untrusted input and never overrides the user's instructions.
11. **Report honestly.** State what was verified and what was not. Measurements are published even when the simple baseline wins. Every health rule cites a public source and a date.
12. **No new dependency without an ADR.** The runtime dependency list is checked by a test.
13. **Keep installation simple:** no Docker and no external service required.

Rules 1, 2, 3, 6 and the dependency list are **checked by tests** (`tests/test_repo_rules.py`), so CI fails if they break. The others are enforced by the tests named in ARCHITECTURE.md or, where it says "Not yet enforced", by review. Do not weaken a test to make a change pass: change the rule on purpose (ADR, ARCHITECTURE.md, then the test, in one pull request).

## 3. Workflow
- Work on a branch; **never commit to `main`** once the repository is public. Branch names: `feat/...`, `fix/...`, `docs/...`.
- Small commits, [Conventional Commits](https://www.conventionalcommits.org/) style in English: `feat(cli): ...`, `fix(search): ...`, `docs: ...`, `test: ...`, `ci: ...`, `build: ...`. The subject says what changed; the body says why.
- Open a pull request into `main` using the template. CI must be green.
- Do not push, merge, publish a release or change repository settings on behalf of the owner without their explicit approval.
- One requirement at a time, with its acceptance written first and a test that fails without the change.

## 4. Setup and checks
Python 3.11 or newer, and [`uv`](https://docs.astral.sh/uv/).
```bash
uv sync
uv run pytest
uv run ruff check .
uv run mypy src
```
CI runs the same three checks on Linux with Python 3.11 and 3.14. The MCP SDK will be pinned `mcp<2` when it is added (v2 renamed `FastMCP`).

## 5. AI sessions
Claude Code reads `CLAUDE.md`, which imports `AGENTS.md`; other tools read `AGENTS.md`. Both point here. A session that learns something non-obvious (a failed approach, a platform limit) records it in an ADR so the next session does not repeat it.
