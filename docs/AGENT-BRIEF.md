# Agent brief

A short map for the agents that work on this repository. Read this first; open `ARCHITECTURE.md` or an ADR only for the part you touch. If this file and `ARCHITECTURE.md` disagree, `ARCHITECTURE.md` wins and this file is a bug to report.

## Layers (a new module must be listed in `tests/test_repo_rules.py` and in `ARCHITECTURE.md`)
- **Core** (pure logic, no filesystem backend, no `mcp`, no CLI): models, readers, listing, retrieval, find, cellar, mapping, translate, replicate, init_plan, locations, agent_map, show, onboarding.
- **Backends** (files): sources, cellar_files, replica_files.
- **Edge** (environment and subprocesses, no business rules): init_env, locations_fs, map_fs.
- **Front ends** (thin): cli, mcp_server, ui, ui_pages, ui_html.

## Rules that break most often
- Everything in the repo is English; no personal data or home paths; no product documents (PRD, roadmap, status, plans, epics).
- Nothing is written without a confirmed plan; nothing the tool did not create is overwritten or deleted; source folders are never edited.
- The web page is read-only, GET and HEAD only, loopback only, no outbound network, no program run.
- No language-model client, no new runtime dependency without an ADR.
- Every rule shown to the user is `verified (source, date)` or `inferred`; never present an inferred rule as certain.
- A new rule or a changed rule: ADR first, then `ARCHITECTURE.md`, then the test, in that order.

## Commands
- All tests: `uv run pytest -q`. One area while working: `uv run pytest tests/<file> -q`. Run the full suite once before you report, and print only the last lines.
- `uv run ruff check .` and `uv run mypy src`.
- Optional corpus tests need the network and `AGENTCELLAR_RUN_CORPUS=1`; the owner's PM runs them.
- Before you build a script around a paid or external tool, run its smallest case once by hand and read the output.

## Where things are
Decisions: `docs/decisions/` (index in its README; read only the ones you need). Reference: `docs/reference.md`. Project rules: `AGENTS.md`, `CONTRIBUTING.md`.
