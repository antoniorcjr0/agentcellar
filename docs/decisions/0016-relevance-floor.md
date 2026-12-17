# 0016 — Relevance floor for search

- **Status:** Proposed (2026-12-17). Enforces invariant I12 ("no suitable agent is a valid answer"). Relies on [0008](0008-index-instructions-text.md); 0008 is not edited.
- **Context:** The first real test showed that `find` returned weak matches: BM25 scores every agent that shares one word with the query, and long instructions share common words such as "code" or "review" with almost any query. I12 said a no-match answer is valid but nothing enforced it.
- **Decision:**
  - **D1 Floor.** `retrieval.apply_floor` filters the hits of a retriever. A hit is *strong* when a non-generic query term is a whole token of the agent's name or description. If any hit is strong, all hits stay (weaker ones rank below, as before). If none is strong, a hit stays only when every non-generic query term occurs in its instructions within `len(terms) + 2` consecutive words (stop words dropped).
  - **D2 Generic terms.** `GENERIC_TERMS` (agent, assistant, help, task, use, work and their plurals or variants) never count. A query made only of them has no match. Words such as "code" or "review" are not generic: they name real jobs.
  - **D3 Explanation.** Unchanged. `explain` still lists the query words found per field; the floor only removes hits.
  - **D4 No score cut.** BM25 scores are not calibrated (see `find.py`), so no numeric threshold is used.
- **Alternatives:** A numeric score floor (rejected: not calibrated, depends on the library size). Dropping instruction-only matches (rejected: breaks 0008 and the tests `test_fixture_ranking`). Requiring every term everywhere (rejected: it removes the partial matches that `test_partial_match` keeps).
- **Consequences:** Queries that matched only through scattered words now return `NO_MATCH`. Only English-like word matching exists (no stemming), so a query word in another form of the word does not match. The terms list and the window are heuristics, not measured on a corpus; the opt-in smoke measurement was not run.
