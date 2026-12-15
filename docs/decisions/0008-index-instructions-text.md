# 0008 — Search indexes the instructions text

- **Status:** Proposed (2026-12-15). Amends invariant I11 in `docs/ARCHITECTURE.md`.
- **Context:** I11 said "Only name, description, capabilities and tags are indexed". The agent model has no `capabilities` or `tags` fields. The POC-05 requirement R1 indexes the instructions as well, because a description is often too short to say what an agent does.
- **Decision:**
  - Search indexes three fields: name, description and instructions.
  - Name and description are weighted higher than instructions.
  - Search and list results still return summaries, never the instructions (I10).
- **Alternatives:** keep I11 and index only name and description (rejected: R1 is a taken decision, and short descriptions would miss agents whose instructions state the task).
- **Consequences:**
  - The I11 row in `docs/ARCHITECTURE.md` follows this ADR.
  - More text is indexed, so common words match more agents. The stop word list and the field weights limit that.
  - A later embeddings retriever should embed the same three fields.
