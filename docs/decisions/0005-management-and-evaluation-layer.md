# 0005 — AgentCellar is a management and evaluation layer, with no model of its own

- **Status:** accepted (2026-12-14)
- **Order (2026-12-28):** management comes first (list, manage, migrate, see what agents do); evaluation is phase 2, in several levels. See [0028](0028-basics-first-evaluation-phase-2.md).
- **Context:** the owner wants AgentCellar to know agent architecture and patterns, evaluate agents, understand what each one does, and help people manage their agents better. AgentCellar is an MCP server and has no language model.
- **Decision:**
  - Work splits in two. **Deterministic checks** run inside AgentCellar at no cost (format, missing or vague description, oversized instructions, no tool restriction, secrets in text, overlap with another agent, an agent that searches never find). **Model-assisted analysis** (summarize what an agent does, compare with a pattern, suggest improvements, judge redundancy) is done by the user's own Claude session: AgentCellar returns the definition, the rubric and the expected answer format.
  - No API key and no extra cost to the user. If an optional API mode is ever added, it needs its own ADR.
  - Three kinds of evaluation: agent **health** (deterministic, first), **retrieval quality** on the user's real library (EPIC-05), and **behavior** (run an agent on tasks and judge the result: an experiment, published with the judge's measured error rate).
  - Every rule in the pattern knowledge base cites a public source and a date, and every report names the rule that fired. No opinion without a source.
- **Order:** deterministic health (M2), web view with health per agent (M3), model-assisted review and the first behavior experiment (M4).
- **Consequences:** a new epic (EPIC-06). Risk of scope growth: the library and search must be solid first; analysis over badly read agents is worthless. Pattern rules age quickly, so each carries its date.
