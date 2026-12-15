# 0001 — Local-first MVP, cloud later

- **Status:** accepted (2026-12-10, product owner)
- **Context:** the original PRD assumed a cloud-hosted service (Postgres, Supabase Auth, remote MCP). The owner wants the simplest possible setup: download, install, connect Claude Code, manage agents; a simple read-only web page; cloud only eventually.
- **Decision:** the MVP runs locally for one user (SQLite file, stdio MCP, localhost web page). No Docker or external services. Core logic stays independent of storage so a cloud adapter can be added later.
- **Alternatives:** cloud-first (rejected: more infrastructure, auth, hosting before proving the loop); local daemon with sync (rejected: sync is a separate product).
- **Consequences:** no auth/isolation in the MVP; single device (export/import as the workaround); semantic search needs a local embedding model; SPIKE-01 validated the approach.
