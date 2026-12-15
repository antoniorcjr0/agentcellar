# 0007 — Writing into other tools' folders

- **Status:** Proposed (2026-12-15). Amends the write rule of [0004](0004-agents-as-files-from-sources.md); 0004 is not edited.
- **Context:** ADR 0004 says the own folder is the only place AgentCellar writes and that other sources are read-only. The proof of concept replicates an agent between tools: a Claude Code agent file is translated for Codex and the other way round. That needs files in the other tool's agent folder (for example `~/.claude/agents` or `~/.codex/agents`). Those folders belong to another tool and may hold files AgentCellar did not create.
- **Decision:**
  - AgentCellar writes only into its own folder, with one exception.
  - The exception: translated agent files may be written into the other tool's agent folders, and only after the owner explicitly confirms a plan.
  - Every plan is shown before anything is written. It lists each file to create and where. No confirmation, no write.
  - AgentCellar records every file it created in a manifest (path and content hash).
  - AgentCellar never overwrites or deletes a file it did not create. A target that already exists and is not in the manifest is reported and left untouched.
  - A registered source is never edited: AgentCellar does not modify or delete any file in a source folder that it did not create itself, including when that folder is also a replication target. Adding a source is still only done when the user asks (0004).
- **Alternatives:**
  - Keep 0004 unchanged and never write into other tools' folders (rejected: replication between tools is a stated feature and would need a manual copy step).
  - Write after a one-time global opt-in instead of a plan per run (rejected: the owner would not see what changes).
- **Consequences:**
  - Invariants I24 (nothing is written without permission) and I25 (nothing the tool did not create is overwritten or deleted) in `docs/ARCHITECTURE.md` and rule 8 in `CONTRIBUTING.md` follow this ADR. Their tests land with POC-04 and POC-02.
  - A manifest file and its location are an implementation detail of POC-04; the safe-create mechanism is in section 6 of [0006](0006-stack.md).
  - If this ADR is accepted, 0004's "only place AgentCellar writes" is read together with it. If it is rejected, the invariants must go back to 0004's rule.
