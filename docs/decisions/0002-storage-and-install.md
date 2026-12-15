# 0002 — Storage, MCP SDK and install path

- **Status:** accepted (2026-12-10), based on SPIKE-01. **Storage part superseded by [0004](0004-agents-as-files-from-sources.md) (2026-12-14)**; MCP SDK pin, install path and delegation model still stand.
- **Decision:**
  - Storage: SQLite in WAL mode with FTS5, behind a storage interface. Default path `~/.agentcellar/cellar.db`, overridable by environment variable.
  - MCP: official Python SDK over stdio, pinned to `mcp<2` until v2 is adopted on purpose (`FastMCP` became `MCPServer`).
  - Install: `uv`/`pipx`; Python >= 3.10, `uv` provides a newer interpreter if needed.
  - Delegation model: return an execution context (instructions + skills) to Claude Code; do **not** rely on registering named subagents at runtime.
- **Evidence:** SPIKE-01 (concurrent WAL writes OK; cross-project reuse OK; named subagent lookup failed).
- **Open:** verify concurrency through two live MCP sessions during E1-12.
