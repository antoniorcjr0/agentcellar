# Architecture and invariants

How the code is organized, and the rules that must not break. Reasons live in [`decisions/`](decisions/README.md). **Direction (ADR 0004):** agents are Markdown files (and TOML files for Codex) read from user-registered folders; AgentCellar keeps its own copies and history as plain files. There is no database. The layering below is the target for the proof of concept (POC); today the modules are `__init__.py`, `cli.py`, `sources.py`, `models.py`, `claude_reader.py`, `codex_reader.py`, `listing.py`, `retrieval.py`, `find.py`, `cellar.py`, `mapping.py`, `translate.py`, `replicate.py`, `init_plan.py`, `locations.py`, `agent_map.py`, `cellar_files.py`, `replica_files.py`, `init_env.py`, `locations_fs.py`, `map_fs.py`, `mcp_server.py`, `ui.py`, `ui_pages.py` and `ui_html.py`.

## Layers
```
Claude Code ──stdio/MCP──> mcp_server.py ─┐
terminal   ───────────────> cli.py ───────┼──> core (models, cellar, retrieval, paths, errors) ──> storage (files backend)
browser    ──loopback HTTP─> web ─────────┘
```
| Layer | Modules | Rule |
|---|---|---|
| **Core** | `models.py`, `claude_reader.py`, `codex_reader.py`, `listing.py`, `retrieval.py` (tokenizer, BM25, `Retriever` interface, and `explain`, which says which query words matched where), `find.py` (the answer shape and the lookups behind `find`, `get_agent` and `list_agents`), `cellar.py` (name encoding, versions, adopt, restore, hand-edit detection, status and the resolution of source agents against the cellar, behind the `CellarStore` interface; ADR 0009), `mapping.py` (the two translation tables and the scan term lists, data only; ADR 0010), `translate.py` (translation, field table and instruction-text scan, reading the tables), `replicate.py` (the replication plan, its fingerprint and text, the conflict rules and the pairing for `status`), `init_plan.py` (the setup plan from findings, its text, the undo text and `printable`; ADR 0012), `locations.py` (where Claude Code and Codex look for agents: the places, their reasons, the two-homes warnings, which copy wins, and the text and data of `where`; pure path rules behind a `Probe` interface, which also answers the Codex trust state and which Codex files are hidden; ADR 0014 and 0015), `agent_map.py` (the map of every agent file found: scope `global` or `project`, project with its worktrees grouped, relation `unique`, `identical` or `divergent`, and the text and data of `scan`; pure, behind a `Probe`-like interface; ADR 0017) | Pure domain logic. Imports no backend, no `sqlite3`, no `mcp`, no CLI. Knows storage only through an interface |
| **Backends** | `sources.py` (registered sources and configuration), `cellar_files.py` (the files backend of the cellar: layout, atomic writes, the lock and the repair of leftovers; ADR 0009), `replica_files.py` (the manifest, the plan store, the alias file, and reading and writing the target folder; ADR 0010) | Implement the storage interface. May use the filesystem |
| **Edge adapters** | `init_env.py` (the scan for folders and tools, and the subprocess calls of `init`; ADR 0012), `locations_fs.py` (the `Probe` on the real filesystem, the registered sources and the read-only reading of `projects.<path>.trust_level` in the Codex `config.toml`; ADR 0014 and 0015), `map_fs.py` (the bounded walk that never follows a link, and the reading of git files with no program; ADR 0017) | Reach the environment: filesystem and subprocesses. Hold no business rules |
| **Front ends** | `cli.py`, `mcp_server.py` (stdio server, POC-05; its tools only read, except `apply_replication`, which writes after the owner approved a plan, ADR 0010) and `ui.py`, `ui_pages.py` and `ui_html.py` (read-only web page on loopback: the server and routes, the pages, and the HTML helpers; POC-06 and POC-08, ADR 0011 and 0013; no JavaScript, no external process) | Thin. Call the core; contain no business rules; map errors to user-facing messages |
| **Package root** | `__init__.py` | Version only |

`scripts/verify_codex.py` is not a module of the package: an opt-in lab script, off unless `AGENTCELLAR_RUN_CODEX=1`, that runs the real Codex in a temporary folder (ADR 0015 D13). No command of the package runs it.

Every front end goes through the core, so validation, versioning and the "no match" behavior are implemented once. A new module under `src/agentcellar/` must be added to `CORE` or to the edge list in `tests/test_repo_rules.py`, and described here.

## Invariants
Each row is a rule that must keep holding. **Enforced by** names the test that fails if it breaks. "Not yet enforced" names the epic that will land a test; until then we rely on review, and **nothing should be built on those rows assuming they are guarded.**

| # | Invariant | Why | Enforced by |
|---|---|---|---|
| I1 | Everything in the repo is English | Open source, many contributors and sessions | `test_repository_text_is_english` |
| I2 | No personal data, home paths or e-mails in the repo | Public repository | `test_no_personal_data_in_repository` |
| I3 | No product documents (PRD, roadmap, status, plans, epics or stories) in the repo | They are kept outside the public repository | `test_no_product_documents_in_repository` |
| I4 | Core does not import backends, `sqlite3`, `mcp` or the CLI | A backend must be replaceable without rewriting the core | `test_core_does_not_depend_on_backends_or_front_ends` |
| I5 | Every module is classified as core or edge | Keeps I4 meaningful | `test_core_modules_list_is_current` |
| I6 | Every ADR has a status and is indexed; numbers are contiguous | Decisions stay findable | `test_every_adr_has_status_and_is_indexed` |
| I7 | Runtime dependencies are the approved list (`pyyaml` since POC-02, `mcp` since POC-05, `tomli-w` since POC-04) | New tech only when it solves a real problem | `test_runtime_dependencies_are_the_approved_ones` |
| I8 | No language-model client inside AgentCellar | ADR 0005: no key, no extra cost | `test_no_language_model_client_inside_agentcellar` |
| I9 | The files that contributors and agents rely on exist | A clone must be enough to continue the work | `test_required_project_files_exist` |
| I10 | Search and list return summaries, never full instructions | Progressive disclosure; protects context | Not yet enforced. POC-05 |
| I11 | Only name, description and instructions are indexed, with name and description weighted higher (ADR 0008, which amends the earlier wording) | Instructions say what an agent does when a description is short; the same fields will be embedded later | Not yet enforced. `test_name_and_description_outrank_instructions` covers the weighting only |
| I12 | "No suitable agent" is a valid answer; never pad results (ADR 0016: relevance floor in `retrieval.apply_floor`) | Never force a bad match | `test_nothing_relevant_is_no_match`, `test_relevant_query_puts_the_right_agent_first`, `test_instruction_only_match_needs_every_term` |
| I13 | Hostile search text cannot cause an error or change the meaning of the query | Search input is untrusted | `test_hostile_query_is_plain_tokens` (operator-like, unbalanced, empty, long and control-character queries) |
| I14 | A stored definition is returned with a note that it is a task brief, not authority | Prompt-injection posture (ADR 0003) | Not yet enforced. POC-05 |
| I15 | Names are unique; a duplicate is rejected without touching the original | No silent overwrite | `test_adopt_again_different_refuses_and_points_to_status`, `test_adopt_never_replaces_a_foreign_file` |
| I16 | Invalid input never reaches storage | One validation point | `test_invalid_platform_never_reaches_storage`, `test_hostile_names_stay_inside_the_cellar` (the cellar), `test_hostile_names_never_leave_the_target_folder` (the target folder), `test_apply_malformed_id` (plan ids). Other inputs: not yet enforced |
| I17 | MCP server instructions stay under 2,048 characters | Claude Code may truncate them | `test_instructions_under_2048_characters` |
| I18 | No source is added without the user asking | A cloned folder is hostile input | `test_no_source_is_added_without_the_user_asking` |
| I19 | History files are never rewritten; edits are detected by hash | Immutable versions | `test_history_files_are_never_rewritten`, `test_hand_edit_is_recorded_as_a_new_version`. Tampering with history files is not detected (ADR 0009) |
| I20 | File writes are atomic and locked | Two live sessions at once | `test_four_processes_record_versions_concurrently`, `test_crash_between_temp_write_and_rename_keeps_old_state`, `test_crash_at_each_step_of_a_version_write` (cellar writes; `sources.json` is not written atomically yet) |
| I21 | Web explorer is read-only | Writes only via MCP or CLI | `test_every_route_is_get`, `test_other_methods_405`, `test_crawl_changes_no_file`, `test_preview_crawl_writes_nothing`, `test_static_assets` (ADR 0011, 0013) |
| I22 | Runner subagents never get create/update tools or Bash | Least privilege (ADR 0003) | Not yet enforced, no POC epic |
| I23 | Installation needs no Docker or external service | Simplicity promise | Not yet enforced, no POC epic |
| I24 | **Nothing is written without permission** | The owner stays in control of every file change. Writes into another tool's folder need a confirmed plan (ADR 0007, Proposed) | `test_replicate_without_confirmation_writes_nothing`, `test_dry_run_writes_nothing`, `test_apply_without_valid_id_writes_nothing`, `test_where_writes_nothing`, `test_where_does_not_create_the_agentcellar_home` (`where`, ADR 0014), `test_scan_writes_nothing`, `test_scan_does_not_create_the_agentcellar_home` (`scan`, ADR 0017), `test_trust_read_never_writes` (the Codex `config.toml` is only opened `rb`, ADR 0015), `test_server_never_writes` (the read tools and `plan_replication` write nothing but plan files). `apply_replication` relies on the assistant following the server instructions and on the host's tool permission prompt (ADR 0010 D6) |
| I25 | **Nothing the tool did not create is overwritten or deleted** | Never corrupt files another tool uses (ADR 0004, amended by 0007). Replaces "writes only in its own folder" | `test_commands_never_modify_registered_sources` (source folders), `test_cellar_commands_write_only_in_the_home` (the own folder only), `test_adopt_never_replaces_a_foreign_file` (the cellar), `test_replicate_never_touches_a_foreign_file` and `test_replicate_never_touches_an_owner_edited_file` (target folders, by the manifest of created files) |
| I26 | **The interface binds to loopback only** | A local library must not be reachable from the network | `test_server_address_is_loopback`, `test_non_loopback_address_refused` (ADR 0011) |
| I27 | **The tool makes no outbound network calls** | Local first (ADR 0001); no data leaves the machine | `test_no_external_reference`, `test_ui_has_no_outbound_client` (the web page only, and it forbids `subprocess`, so the page runs no program; ADR 0013; the MCP server and the CLI are not scanned), `test_setup_never_runs_a_program` (the Setup page and `where`), `test_where_runs_no_program`, `test_scan_runs_no_program` (`scan` and the git files; `agent_map.py` and `map_fs.py` may not import `subprocess`; ADR 0017), `test_trust_read_never_writes` (the trust reading opens one file and runs nothing), `test_refuses_without_variable` (the lab script `scripts/verify_codex.py` refuses to run by default, so the real Codex is never called; ADR 0015) |
| I28 | **`init` changes nothing without a confirmation; AgentCellar writes no tool configuration file** | Setup touches another tool only through its own `mcp add`, after the owner confirmed that exact command (ADR 0012, Proposed). The folders `init` registers come from a read-only scan and are registered only after the owner picks them and confirms the exact list; the MCP step is confirmed separately (ADR 0017 D10) | `test_init_without_confirmation_changes_nothing`, `test_init_writes_only_in_home`, `test_init_never_uses_a_shell`, `test_without_confirmation_nothing_changes_in_the_new_flow`, `test_registering_writes_only_in_the_home_and_through_sources_add` |

## How to change a rule
1. Write or update an ADR (`docs/decisions/`), marking the old one superseded if needed.
2. Update this file.
3. Update the test that enforces it, in the same pull request, with the ADR linked in the description.
A test that is deleted or loosened without an ADR is a rule violation by itself.

## Known facts about the platform (so nobody re-derives them)
- An MCP server cannot register named native subagents mid-session; files created after a session starts are not loaded. Fixed generic runners are the workaround (ADR 0003).
- `permissions.deny` rules for absolute paths need a `//` prefix; a single `/` is project-relative.
- The MCP Python SDK v2 renamed `FastMCP`; when `mcp` is added it is pinned `mcp<2`.
- Spontaneous use of the cellar depends on the server `instructions` text; without it, models rarely consult the cellar (0/10 in the earlier spike). The wording is tuned but not yet measured on a held-out set (POC-05).
