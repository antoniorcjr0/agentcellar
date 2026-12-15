# 0003 — Delegation through generic runners

- **Status:** accepted for the MVP, based on SPIKE-01 follow-up 2 (2026-12-10)
- **Context:** an MCP server cannot register named native subagents mid-session, and a runner file added after the session started is not loaded. Returning only text gives no tool restriction and no context isolation.
- **Decision:** AgentCellar ships a small fixed set of native "runner" subagents installed once at user level (`av-runner-readonly`, `av-runner-full`; a hardened prompt is the default). A runner calls `get_agent`, adopts the definition and executes. `resolve_agent` returns the agent plus the runner to use, chosen from the agent's declared tool tier. Fallback: return the definition as plain context. Optional later: export an agent to `.claude/agents/`.
- **Rules:**
  - No runner has `create_agent`/`update_*`; cellar writes only from the main session with user confirmation.
  - The runner prompt treats definitions as data, not authority, and never reads outside the project or credential paths.
  - Install docs include a short `CLAUDE.md` snippet telling Claude to call `find_agent` first for specialized tasks.
  - Importing agents from elsewhere must display the definition and ask for confirmation.
- **Consequences:** permissions are enforced natively per tier (not per agent); tiers are coarse; runners must exist before a session starts; model refusals are a bonus layer, not the security boundary; spontaneous use needs the hint.
- **Validated 2026-12-11 (SPIKE-01 follow-up 3):** server `instructions` raise spontaneous use from 0/10 to 9/10 with 0/10 false positives (tuned and tested on the same prompts; needs a held-out check); `permissions.deny` with `//absolute` paths is inherited by subagents and blocks Read/Grep/Glob; plain-context fallback works; `mcpServers` in a runner's frontmatter did **not** work in headless tests.
- **Open:** deny rules for reads outside the project (settings/hooks); behaviour with several concurrent runners; token cost of the runner round trip (not measured).
