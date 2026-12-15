# 0006 — V1 technology stack

- **Status:** Proposed (2026-12-15)
- **Context:** the V1 epics (V1-01 to V1-08) need a stack that stays small for one maintainer. The brief fixes some items (plain files, no model, loopback only, Python, UI served by the package, approved dependencies `mcp>=1.2,<2` and `pydantic>=2.5,<3`). This ADR answers the eleven stack questions on top of them. It reopens none of the fixed items. Four places where this ADR meets an existing decision are listed under "Conflicts with existing decisions" and are not resolved here.
- **Decision:** Proposed, not accepted. The recommended stack table below and sections 1-11 are the recommendation, updated for the owner decisions listed next. Choices that still depend on the owner are held by OQ1-OQ3, OQ5, OQ6 and OQ8 and are not decided here.
- **Evidence labels:** `ran it` (a command or script was executed), `read it` (a page or file was read), `inferred` (reasoned, not executed). Every check was made on 2026-12-15. E-numbers refer to the verification log in [`evidence/0006-stack.md`](evidence/0006-stack.md). The log holds the commands, URLs and results.

## Owner decisions applied (2026-12-15)

These replace the corresponding recommendations in the sections below. Where a section still names `ruamel.yaml` or `tomlkit`, read it as the alternative that was not chosen.

- **Python:** `>=3.11` (OQ7 answered (a)). `tomllib` is the standard library for reading TOML.
- **YAML and TOML for the POC:** `PyYAML` and `tomli-w` (OQ4 answered (b), a documented limitation). `ruamel.yaml` and `tomlkit` are no longer the recommendation for the POC. Editing through AgentCellar rewrites frontmatter or TOML and drops comments inside it; the Markdown body is kept byte for byte.
- **Dependency timing:** zero runtime dependencies at POC-01. `PyYAML` arrives with POC-02, `tomli-w` with the first epic that writes TOML (POC-04), `mcp` (`<2`) with POC-05. Each addition needs an ADR and an update of `APPROVED_DEPENDENCIES` in `tests/test_repo_rules.py`.
- **`Origin` check:** there is no `Origin` or `Host` check until the interface can edit. The POC interface does not write, so OQ8 (a) is deferred until editing exists.
- **CI:** Linux only, `ubuntu-latest`, Python 3.11 and 3.14. macOS and Windows are best effort and not in the matrix (OQ3 answered (b)).
- **Name:** `agentcellar` is the package name during development and is provisional. The public name is the owner's decision; nothing is registered or published. The command stays `agentcellar`.
- **Evidence:** the stack evidence log is `docs/decisions/evidence/0006-stack.md`.
- **Criteria, in order:** (1) simplicity and few dependencies; (2) delivers V1-01 to V1-08 and nothing more; (3) one-command install, small maintenance burden; (4) room to grow without a rewrite; (5) evidence.

## Recommended stack (one table)

| Area | Recommendation | Main alternative | Decided by |
| --- | --- | --- | --- |
| Python | `requires-python >=3.11` | keep `>=3.10` and add `tomli` | section 1 |
| YAML frontmatter, read and write | `PyYAML` (added in POC-02) | `ruamel.yaml`, keeps comments on edit | section 2, owner decision |
| TOML read | `tomllib` (standard library) | `tomli` | section 2 |
| TOML write | `tomli-w` (added in POC-04) | `tomlkit`, keeps comments on edit | section 2, owner decision |
| Web server | `http.server.ThreadingHTTPServer` | Starlette + uvicorn (already installed through `mcp`) | section 3 |
| Page building | `string.Template` / `html.escape` helpers, a few static files with light JavaScript, all served by the package | Jinja2 (not installed today) | section 3 |
| CLI | `argparse` (keep) | typer or click | section 4 |
| Search | own BM25 behind the existing `Retriever` interface | `rank-bm25` or `bm25s` (both pull numpy) | section 5 |
| Atomic write | temp file in the same folder, `fsync`, `os.replace` | direct overwrite | section 6 |
| File lock | standard library (`fcntl` on POSIX, `msvcrt` on Windows) in one small module | `filelock` | section 6, OQ3 |
| Content hash | SHA-256 (`hashlib`) | none considered | section 6 |
| Build and publish | hatchling, PyPI, `uv tool install` or `pipx install` | none considered | section 7, OQ9 |
| Tests, lint | pytest, ruff (keep) | none | section 8 |
| Type checker | mypy, default strictness, as a dev dependency and a CI step | `ty`; or none | section 8 |
| CI matrix | Linux only (`ubuntu-latest`) x Python 3.11 and 3.14 | add macOS; keep 3.10 and 3.12 | sections 1, 8, 9, owner decision |

Runtime dependencies at POC-01: none. Later epics add `PyYAML` in POC-02, `tomli-w` in POC-04 and `mcp` in POC-05. Nothing else is added.

## 1. Minimum Python version (R1)

- **Choice:** `requires-python = ">=3.11"`.
- **Alternative:** keep `>=3.10` (ADR 0002) and add `tomli` for reading TOML. It lost because 3.10 is already end of life and the only gain is a machine that cannot upgrade (OQ7). Criteria 1 and 3.
- **Evidence:**
  - `read it` (E01, python.org developer guide): 3.10 reached end of life on 2026-10-01. 3.11 is in security support until 2027-10, 3.12 until 2028-10, 3.13 until 2029-10, 3.14 is in bugfix support. A second source agrees on 3.10, 3.11 and 3.12 (E02, `read it`).
  - 3.11 is the first version with `tomllib` in the standard library. `ran it` (E05): `import tomllib` fails on 3.10.12. A wheel built from the current tree imported `agentcellar.cli` and `tomllib` on 3.11.16 (E17, `ran it`).
  - 3.11 EOL is 2027-10, about ten months away. Raising the floor again to 3.12 is a later, cheap change and is not needed now (`inferred`).
- **Effect on O3 (epics):** `tomli` is not needed. Reading TOML uses the standard library.
- **Effect on CI:** the matrix moves from 3.10 and 3.12 to 3.11 (the floor) and 3.14 (newest tested interpreter in E17), on Linux only. The whole suite ran only on 3.12 (E06); 3.11 and 3.14 only imported the package (E17). The new matrix is `inferred` to pass.
- **Today's 3.10 CI cell:** `test_runtime_dependencies_are_the_approved_ones` imports `tomllib`; `tomllib` is missing on 3.10 (E05). The 3.10 cell therefore fails today. This is `inferred`: running the test on 3.10 was refused by the permission layer (E07). Under this ADR the cell disappears.
- **ADR 0002:** its line "Python >= 3.10" would be superseded when this ADR is accepted (OQ6).

## 2. YAML frontmatter and TOML (R2)

Four parts, each with a choice. Neither format can be written by the standard library: it has `tomllib` for reading only (`ran it`, E10: `['TOMLDecodeError', 'load', 'loads']`) and no YAML at all (`inferred`, well known).

| Part | Choice | Alternative | Why the standard library is not enough |
| --- | --- | --- | --- |
| (a) read YAML frontmatter | `PyYAML` `safe_load` | `ruamel.yaml` | no YAML parser in the standard library |
| (b) write YAML frontmatter | `PyYAML` `safe_dump`, or keep the raw text and replace only the body | `ruamel.yaml` round-trip mode | same |
| (c) read TOML | `tomllib` | `tomli` | enough on 3.11 and newer |
| (d) write TOML | `tomli-w` 1.2.0 | `tomlkit` | no TOML writer in the standard library |

- **Comments on edit (`ran it`, E10, E11):**
  - `ruamel.yaml` 0.19.1 kept both comments, the `>-` folded style and the flow list after editing one field. `tomlkit` 0.15.3 kept `# keep me` and `# inline keep`.
  - PyYAML 6.0.5 `safe_dump` dropped both comments and rewrote the folded scalar and the flow list. `tomli-w` writes from a plain dict, so comments cannot survive an edit of an existing file.
  - Documented limitation, now chosen by the owner (PyYAML and `tomli-w`): "Editing an agent through AgentCellar rewrites its frontmatter or TOML and removes comments inside it. The Markdown body is kept byte for byte." Body preservation was checked for YAML only: keeping the raw frontmatter text and replacing only the body left the frontmatter bytes identical (E11, `ran it` on one sample).
- **Choice reason (criterion 1, then 3):** the owner accepted the comment-loss limitation, so the POC uses the smaller and more widely used pair, `PyYAML` and `tomli-w`. The `ruamel.yaml` and `tomlkit` pair would keep comments at the same dependency count and stays the upgrade path if comment loss becomes a problem. The evidence below that compares the two libraries is kept as the record of that trade.
- **Scalar typing with `PyYAML`:** the YAML 1.1 traps listed below apply. Validate or quote fields such as `name`, `model` and `version` when POC-02 reads frontmatter.
- **Scalar typing, beyond comments:**
  - Observed for PyYAML 6.0.5 (`ran it`, E11): `name: on` becomes `True`, `model: no` becomes `False`, `version: 3.10` becomes `3.1`, `id: 0123` becomes `83`.
  - Observed for `ruamel.yaml` 0.19.1 (`ran it`, E11): in safe mode `on` and `no` stay strings. E11 did not test `3.10` or `0123` with `ruamel.yaml`. That it avoids those two is `inferred` and unverified. YAML 1.2 also reads `3.10` as a number, so quoting or schema validation of fields such as `version` is needed with either library.
  - An agent called `on` or a model called `no` is plausible, so the `on`/`no` case is a real class of bug. It is the only scalar advantage this ADR claims on evidence.
- **Unsafe tags (`ran it`, E11):** PyYAML `safe_load` raised `ConstructorError` for `!!python/object/apply:os.system`. `ruamel.yaml` was tested in round-trip mode only, where the tag was accepted as a tagged node and not executed (the command never printed). `ruamel.yaml` safe mode with that tag was not tested (`not verified`). Content from agents is untrusted (CONTRIBUTING rule 9), so the code must treat a tagged node as inert data and never construct Python objects from tags.
- **TOML write check (`ran it`, E10):** a Codex-shaped agent with a multi-line `developer_instructions` (quotes, backslashes, `'''`, `"""`, unicode, no trailing newline), a `features` table, `skills.bundled` and a `skills.config` array of two tables was written by `tomli-w` 1.2.0 (default mode and `multiline_strings=True`) and by `tomlkit` 0.15.3, then read back with `tomllib`. The result equalled the input in every case. `tomli-w` default mode writes the string on one line with `\n` escapes. `tomlkit` writes the array of tables as `[[skills.config]]`.
- **Not decided here:** which fields the neutral model keeps and the Codex mapping (V1-02, V1-03).

## 3. Local web server and the page (R3)

- **Choice:** the standard library `http.server.ThreadingHTTPServer`, bound to `("127.0.0.1", port)`, with small render functions built on `string.Template` and `html.escape`, and a few static files (CSS, light JavaScript) shipped inside the package.
- **Alternative:** Starlette with uvicorn, plus Jinja2. Starlette 1.10.0 and uvicorn 0.57.0 are already installed as dependencies of `mcp` 1.30.0 (`ran it`, E09; versions `read it`, E03). Jinja2 3.1.6 is not (E09), and its last release is 2025-03-05 (E03). It lost on criteria 1 and 2: a second framework surface to maintain, an approved-list entry for libraries that came in by accident, and routing, forms and auth that V1 does not need. It stays the escape hatch if the page grows past a handful of routes (section 10).
- **Evidence (`ran it`, E12, system Python 3.10.12, standard library only):**
  - Bind and refuse: a server on `127.0.0.1` refused a connection to this machine's non-loopback address on the same port (`ConnectionRefusedError`).
  - Escaping: the hostile name `<script>alert(1)</script>"&` was escaped by `html.escape`.
  - Read-only routes: a handler class with only `do_GET` answers POST with 501.
  - Write routes: a handler with `do_POST` returned 200 for a same-origin request with the page's own `Origin`, and 403 for a cross-origin request, a missing `Origin`, and a rebinding `Host: evil.example`.
- **Read first, edit next, create later:**
  - Read-only: `GET` routes call `Cellar` methods only.
  - Edit (only if OQ1 allows it): add `do_POST` routes that call the same `Cellar` write methods the MCP tools call, so validation and versioning apply. **There is no `Origin` check until editing exists:** the POC interface is read-only (GET only), so there is nothing to protect with it. The day a write route is added, every write route must check `Host` and `Origin`; the mechanism was run (E12). A per-session token is an alternative and was not tried.
  - Create: new routes and templates, no new dependency.
- **Loopback enforcement and test:** the bind address is a constant, not an option. The proposed test starts the server and asserts `server.server_address[0] == "127.0.0.1"`. It is not written yet and not run.
- **No CDN:** every script, style and font is a file under the package. A test that scans the templates for `http://` and `https://` URLs is proposed and not written. The no-outbound-call property is by construction (`inferred`).
- **Python note:** the E12 script ran on 3.10; `http.server` has the same API on 3.11 and newer (`inferred`).

## 4. Command line (R4)

- **Choice:** keep `argparse`.
- **Alternative:** typer 0.29.3 (MIT, requires Python >=3.11, brings pydantic, rich, shellingham, annotated-doc; `read it`, E03) or click 8.5.1 (BSD-3-Clause, already installed through uvicorn, `ran it`, E09). They lost on criterion 1.
- **Commands to carry:** `sources add`, `list`, `doctor [--json]`, `add`, `adopt`, `sync --target --dry-run`, `ui`, `--version`. `ran it` (E14): an `argparse` tree with all of them parses. `sync` without `--target`, `--target gemini`, `sources` alone and no command are rejected with exit code 2.
- **Gap:** none found for V1. Shell completion and coloured help are not in the epics (`inferred`).

## 5. Search (R5)

- **Choice:** an own BM25 implementation, about 30 lines of standard library, behind the `Retriever` interface in `src/agentcellar/retrieval.py` (`read it`, E23).
- **Alternative:** `rank-bm25` 0.2.2 (Apache-2.0, last release 2022-02-16, no Python requirement declared, brings numpy; `read it`, E03; installing it pulled numpy, `ran it`, E14) or `bm25s` 0.3.17 (MIT, last release 2026-11-27, brings numpy; E03). They lost on criterion 1: a compiled dependency for a few thousand documents at most, and `rank-bm25` has not been released in almost five years.
- **Evidence (`ran it`, E14):**
  - Four sample agents: "write unit tests" returns only the test writer; "kubernetes operator", an empty query, whitespace, `name:* OR 1=1; DROP TABLE agents; --` and `"unbalanced (` return `[]` without an exception; a query with NUL, a right-to-left override and an emoji returns one hit without an exception. This supports I13 (hostile query text).
  - Speed: 2,000 agents, index build 60 ms, one query 2.3 ms.
  - Quality note: "review my notes for clarity" gave weak extra hits from the common words "my", "for" and "notes" (3.67, 0.94, 0.70). Stop-word handling is an implementation choice for V1-05, not decided here. `rank-bm25` gave the same top-1 on two queries, and scores 0.0 for non-matching documents.
- **Seam for embeddings:** a second `Retriever` implementation, chosen by `Cellar`'s constructor. Front ends and MCP tools call `Cellar` and never a retriever, so no front-end or MCP tool signature changes (`inferred` from E23, which read the interfaces). `ran it` (E16): mypy 2.4.1 rejected a retriever whose `search` lacked `limit` and returned tuples with `[arg-type]`, so signature drift is caught in CI once mypy is on.
- **I11 (indexed fields):** not checked by a run in this task; the own implementation takes the field list from the caller (`inferred`). V1-05 must keep the I11 test.
- **Embeddings are not built in V1.** No embedding model or runtime is chosen here (OQ5).

## 6. File safety (R6)

| Part | Mechanism | Evidence | Test that will enforce it (proposed, not written) |
| --- | --- | --- | --- |
| (a) atomic write | temp file in the same folder, `fsync`, `os.replace` | `ran it`, E13, Linux: a crash before the rename left the old content and no temp file | `test_write_is_atomic_on_crash` (I20) |
| (b) file lock | `fcntl.flock` on a separate lock file on Linux and macOS; `msvcrt.locking` on Windows; one small module | `ran it`, E13, Linux only: four processes x 50 read-modify-write increments, final 50 without a lock, final 200 with it. macOS and Windows are `inferred` | `test_concurrent_writers_do_not_lose_updates` (I20) |
| (c) content hash | SHA-256, `hashlib` | `ran it`, E13: `sha256(b"abc")` equals the published value | `test_version_hash_matches_content` (I19) |
| (d) history layout | `history/agents/<name>/vN.md` with the hash, as in ADR 0004. No conflict found | `read it`, E23 | existing or new history test (I19) |
| (e) sync manifest | the manifest lists each file sync created, with its hash. A target file is created with `os.link(temp, target)` (fails if the target exists); an existing file not in the manifest is reported, never replaced. Applies only if OQ2 allows writes into tool folders; OQ2 is not decided here (proposed in 0007) | `ran it`, E13, Linux: `os.link` raised `FileExistsError` on an existing target, other writer's content intact | `test_sync_never_overwrites_a_foreign_file` (I25) |

- **Alternative for (b):** `filelock` 4.6.1 (MIT, requires >=3.11, no dependencies, released 2026-12-15) or `portalocker` 4.4.2 (BSD-3-Clause; E03). A hand-written Windows branch that nobody tests is a risk. If OQ3 makes Windows `supported`, prefer `filelock`; otherwise the standard library is enough (criterion 1).
- **Alternative for (e):** `open(path, "x")` (exclusive create). Simpler, but another reader can see a half-written file. `os.link` was chosen because the content is complete before the name appears. Behaviour of `os.link` on Windows and on filesystems without hard links was not checked.
- The manifest file format belongs to V1-04. Only the mechanism is decided here.

## 7. Packaging and distribution (R7)

- **Choice:** hatchling (already the build backend; 1.33.0, MIT, `read it`, E03), published to PyPI, installed with `uv tool install <package>` or `pipx install <package>`.
- **Evidence:**
  - `ran it` (E17): `uv build --wheel` produced `agentcellar-0.1.0.dev0-py3-none-any.whl` with `entry_points.txt`; `Requires-Python: >=3.10`, `Requires-Dist: mcp<2,>=1.2` and `pydantic<3,>=2.5`. `uv run --with <wheel> agentcellar --version` printed `agentcellar 0.1.0.dev0` ("Installed 30 packages" in a throwaway environment). That is not `uv tool install`.
  - The wheel still ships SQL migrations (`agentcellar/storage/migrations/*.sql`, E17), which ADR 0004 makes obsolete. Cleaning that up belongs to V1-01 (`inferred`).
  - `read it` (E18): the Claude Code MCP page documents `claude mcp add --env KEY=value --transport stdio myserver -- python server.py` with `--` before the server command and mentions `--scope user`.
- **The `claude mcp add` line:** `claude mcp add --scope user agentcellar -- agentcellar serve` (taken from the README, `read it`, E18). **Not run.** A first attempt to look at `claude mcp add --help` was refused (E20).
- **`uv tool install` and `pipx install`:** not run (E20). The commands are standard (`inferred`).
- **Publishing:** PyPI trusted publishing is the intended route. Only the existence of its documentation page was checked (E19, HTTP 200). The page was not read.
- **Name:** `agentcellar` on PyPI is taken by an unrelated project (0.2.1, A2A client library; `ran it`, E-name). `agentcellar` and `agentcellar-mcp` returned 404 on 2026-12-15, which does not reserve them. The package is named `agentcellar` during development. This name is provisional: the public name is the owner's decision, and nothing is registered or published. See OQ9.
- **No Docker and no external service** (I23): nothing in the stack needs either (`inferred`; E09 lists the resolved tree, which has no service).

## 8. Tests, lint, types, CI (R8)

- **Keep:** pytest 9.2.0 and ruff 0.17.7 (MIT; E03).
- **Type checker, yes:** mypy 2.4.1 (MIT), default strictness, as a dev dependency and one CI step. `ran it` (E15): `Success: no issues found in 12 source files`, 8.3 s on a cold cache including the download. With `--strict` there is one error (`mcp_server.py:114`, returning `Any`), so strict is a later tightening, not a day-one cost. One class of bug it catches here (`ran it`, E16): an adapter whose method signature drifted from the `Retriever` interface. That is the seam the whole stack leans on (sections 5 and 10).
- **Alternative:** `ty` 1.4.0. The run was inconclusive (could not resolve `pydantic` from the temporary environment; E15), so it is not evidence. "No type checker" is the other alternative: it keeps CI shorter and loses the seam check above.
- **CI matrix:** `ubuntu-latest` only, x Python 3.11 and 3.14. CI is Linux only. macOS and Windows are best effort and have no job; a job is added only when the owner says so.
- **Dev dependencies, separate from runtime:** pytest, ruff, mypy, hatchling (build). Whether `ruamel.yaml` ships type information was not checked; if it does not, a `types-` package or an ignore entry may be needed (`not verified`).
- **Known flaky test (`ran it`, E21):** `tests/test_concurrent_open.py::test_parallel_first_open` failed once in a full run (1 failed, 79 passed) and passed four times alone. No code changed in this task. The cause is `inferred` to be a first-open race in the SQLite store that ADR 0004 replaces; stderr was not read.

## 9. Cross-platform (R9)

| OS | Paths | Lock | Symlinks | CI tests it | Support level |
| --- | --- | --- | --- | --- | --- |
| Linux | `pathlib` | `fcntl.flock` (`ran it`, E13) | V1 creates none; reading a symlinked source follows it by default (`inferred`) | yes (CI today, `read it`, E23) | supported |
| macOS | `pathlib` | `fcntl.flock`, same module as Linux (`inferred`) | same | no (old CI had it; the new matrix is Linux only) | best effort |
| Windows | `pathlib`, drive letters and `\` (`inferred`) | `msvcrt.locking` or `filelock` (`inferred`) | creating symlinks needs a privilege; V1 creates none | no job | best effort |

- Nothing in this task was run on macOS or Windows. All three rows other than the Linux lock are `inferred` or `read it`.
- Tool folders: `~/.claude/agents/` and `~/.codex/agents/`. The Windows location of the home folder was not verified.

## 10. Growth seams (R10)

| Path | Seam | Built in V1 | Choice that would force a rewrite |
| --- | --- | --- | --- |
| More tools than two | a per-tool adapter (read, write, "cannot carry" report), with field maps as data files where possible. Exists only in V1-03 and V1-04 as a plan | nothing built beyond Claude and Codex | none: tool formats are isolated in the adapters and in `ruamel.yaml` / `tomlkit`, which are not tool-specific |
| Optional embeddings | `Retriever` interface (`src/agentcellar/retrieval.py`) | nothing built | none: own BM25 sits behind the interface (section 5) |
| Desktop wrapper | `Cellar` as the only entry point; the page is HTTP on loopback, so a wrapper can show it in a window | nothing built | none: standard library server, no framework session state |
| Second front end | `Cellar` plus the storage interface, as ARCHITECTURE requires (`read it`, E23) | nothing built | none; if the page outgrows `http.server`, Starlette is already installed through `mcp` (E09) and routes would move over |

## 11. Dependency budget (R11)

All rows: `read it` from `https://pypi.org/pypi/<name>/json`, 2026-12-15 (E03). Last release is the newest file upload. "In `mcp` tree" is `ran it` with `uv tree` (E09, 31 packages with `mcp` 1.30.0 and `pydantic`).

| Name | Proposed range | License | Last release | Python (PyPI) | Why worth it | Standard-library alternative | In `mcp` tree |
| --- | --- | --- | --- | --- | --- | --- | --- |
| mcp (approved) | `>=1.2,<2` | MIT | 1.30.0, 2026-09-07 | `>=3.10`, classifiers 3.10-3.14 | the MCP server | none | n/a |
| pydantic (approved) | `>=2.5,<3` | MIT | 2.14.4, 2026-11-19 | `>=3.10`, classifiers 3.10-3.15 | neutral model validation | `dataclasses` (no validation) | yes |
| PyYAML (added in POC-02) | `>=6,<7` | MIT | 6.0.5, 2026-12-15 | `>=3.10` | read and write YAML frontmatter | none (no YAML) | no |
| tomli-w (added in POC-04) | `>=1.2,<2` | MIT by classifier | 1.2.0, 2025-01-15 | PyPI says `>=3.9`, repository master says `>=3.10` (E04) | write Codex TOML | `tomllib` reads only | no |
| ruamel.yaml (not chosen) | `>=0.19,<0.20` | MIT | 0.19.1, 2026-01-02 | `>=3.9`, classifiers 3.9-3.14 | keeps comments and YAML 1.2 scalars | none (no YAML) | no |
| tomlkit (not chosen) | `>=0.15,<1` | MIT | 0.15.3, 2026-11-24 | `>=3.9`, classifiers 3.9-3.15 | keeps comments | `tomllib` reads only | no |

- None of the four packages has a runtime dependency of its own that matters here; the two chosen ones are absent from the `mcp` tree.
- Not in the table because the standard library does it: TOML reading (`tomllib`), HTTP server, templating, CLI, hashing, atomic writes, locking, BM25.
- At POC-01 the runtime dependency list is empty. `PyYAML` becomes approved when POC-02 adds it, `tomli-w` when POC-04 adds it, and `mcp` when POC-05 adds it.
- Every addition needs `APPROVED_DEPENDENCIES` in `tests/test_repo_rules.py` updated in the same pull request that adds it (CONTRIBUTING). This ADR changes neither.
- The ADR does not claim these versions work together with `mcp` 1.30.0 in one environment: no resolver run with them added was made (`not verified`).

## Alternatives (summary)

Each alternative is argued in its section. The ones rejected on criterion 1 are Starlette with Jinja2, typer, click, `rank-bm25`, `bm25s`, `filelock` (conditionally) and `tomli`. `ruamel.yaml` with `tomlkit` was the earlier recommendation and is not chosen for the POC (owner decision). `filelock` and "no type checker" stay open.

## Consequences

- `pyproject.toml`, `src/`, `tests/` and CI are not changed by this ADR. After acceptance a follow-up change sets `requires-python`, adds the two libraries and updates `APPROVED_DEPENDENCIES` and the CI matrix.
- The Python floor rises to 3.11. Users on 3.10 stay on the earlier development versions.
- Editing rewrites YAML frontmatter and TOML and drops comments inside them. The Markdown body is kept byte for byte.
- No runtime dependency exists at POC-01.
- The UI has no framework. If it grows beyond a few routes, the route to Starlette is open and costs no extra install weight.
- A type checker adds a dev dependency and a CI step, and makes interface drift visible.

## Conflicts with existing decisions

Flagged, not resolved. No decided item from the brief is changed in this ADR.

1. **UI editing vs read-only UI.** V1-06 adds editing in the UI. The PRD ("Read-only"), `CLAUDE.md` ("Web UI is read-only") and invariant I21 forbid it. Held by OQ1.
2. **Sync writes into tool folders.** V1-04 writes files into `~/.claude/agents/` and `~/.codex/agents/`. ADR 0004 says AgentCellar writes only in its own folder; the old invariant I17 said the same and is now I25 ("nothing the tool did not create is overwritten or deleted"). [0007](0007-writing-into-other-tools-folders.md) (Proposed) amends the rule. Held by OQ2.
3. **Python minimum.** ADR 0002 says Python >= 3.10; this ADR recommends >= 3.11. Held by OQ6 (and OQ7).
4. **Embeddings in V1.** The PRD lists a local ONNX embedding model in the stack; the epics put embeddings out of V1. This ADR follows the epics. Held by OQ5.

## Open questions for the owner

OQ3, OQ4 and OQ7 are answered by "Owner decisions applied" above, and the OQ8 (a) check is deferred until editing exists. The text of each question is kept as written. OQ4 and OQ8 below describe the earlier recommendation, which the owner decisions override. The others are not decided. Each has options and a recommendation.

1. **OQ1, UI edits vs read-only.**
   - Options: (a) V1 UI stays read-only and edits go through MCP; (b) the UI edits, with the rule changed by its own ADR.
   - Recommendation: if V1-06 stays, (b), in a separate ADR that supersedes the I21 wording and requires that UI writes call the same `Cellar` methods as MCP (validation and versioning) plus the Host/Origin check of section 3. Not decided in 0006 because it changes an invariant.
2. **OQ2, sync writes into tool folders.**
   - Options: (a) allow manifest-tracked writes there; (b) sync writes to a staging folder and the user copies.
   - Recommendation: (a), in a separate ADR that amends the "own folder only" rule of ADR 0004 (old I17, now I25) with the manifest and the `os.link` rule of section 6. Sync is a stated feature.
3. **OQ3, Windows.**
   - Options: (a) `supported`, with a CI job and `filelock`; (b) `best effort`, documented, no CI job.
   - Recommendation: (b) for V1. Nothing in this task was run on Windows. Move to (a) when someone can test it.
4. **OQ4, comments on edit.**
   - Options: (a) keep comments (`ruamel.yaml` and `tomlkit`); (b) a documented limitation (PyYAML and `tomli-w`).
   - Recommendation: (a). Same dependency count, and it keeps comments (E10, E11). It also keeps `on` and `no` as strings (E11, `ruamel.yaml` safe mode). Other YAML 1.1 traps (`3.10`, `0123`) were observed for PyYAML only; that `ruamel.yaml` avoids them is unverified, and quoting or schema validation is needed either way (section 2).
5. **OQ5, PRD vs epics on embeddings.**
   - Options: (a) epics govern V1; (b) PRD governs.
   - Recommendation: (a), and the PRD wording gets updated in a separate change. More generally, where the two differ the epics govern V1.
6. **OQ6, ADR 0002 status line.**
   - Options: (a) mark 0002 partly superseded now; (b) when 0006 is accepted.
   - Recommendation: (b), in the same pull request that accepts 0006. An accepted ADR is never edited by this task.
7. **OQ7, Python minimum.**
   - Options: (a) 3.11; (b) 3.10 with `tomli` 2.5.0 (MIT, 2026-10-07, E03).
   - Recommendation: (a), unless one of the owner's machines is stuck on 3.10. 3.10 has been end of life since 2026-10-01 (E01).
8. **OQ8, two inferred requirements.**
   - Options: keep or drop (a) cross-origin protection on write routes and (b) the transitive-dependency column.
   - Recommendation: keep both. They cost one check and one column, and (a) matters as soon as OQ1 allows a write route.
9. **OQ9 (new), PyPI name.**
   - Options: (a) `agentcellar`; (b) `agentcellar-mcp`; (c) another name.
   - Recommendation: (a), and register it before announcing, since a 404 reserves nothing (E-name). The command stays `agentcellar`. The `uv tool install` and `pipx install` lines in the README depend on the final name.

## Not verified

- The 3.10 CI cell failing: `inferred` from E05 and the test source. The test was not run on 3.10 (E07).
- The full test suite on 3.11 and 3.14. Only imports ran there (E17).
- Anything on macOS or Windows: locks, paths, `os.link`, symlinks, home folder locations.
- `uv tool install`, `pipx install` and `claude mcp add --scope user agentcellar -- agentcellar serve` (E20, E18). A real install was not done.
- PyPI trusted publishing: only the page's existence was checked (E19).
- `ty` as a checker (E15, inconclusive). `typer`, `click`, `Starlette` with Jinja2, `bm25s`, `filelock` and `portalocker`: versions and metadata were read, none was run.
- A resolver run with `ruamel.yaml` and `tomlkit` added to `mcp` and `pydantic`; typing information of `ruamel.yaml`.
- `ruamel.yaml` safe mode with an unsafe object tag (E11 tested round-trip mode only), and `ruamel.yaml` on `version: 3.10` and `id: 0123` (E11 tested them with PyYAML only).
- The PyPI name check (E-name) was not re-run in the resume run; its run time is not recorded in the log.
- I11 (indexed fields) by a test. The loopback and no-CDN tests of section 3.
- `Retriever`-based embedding swap: no embedding retriever was written. The claim that no front-end or MCP signature changes is `inferred` (E23, E16).
- The cause of the flaky `test_parallel_first_open` (E21): stderr was not read.
- The Codex mapping and the claim that no tool allowlist exists in Codex come from the brief, not from a fetch in this task.

## Final runs

Only what the verification log already shows (no new runs for this section):

- `uv run pytest tests/test_repo_rules.py -q` before any edit: 23 passed (E06, default interpreter 3.12).
- `uv run pytest -q` before any edit: 1 failed, 79 passed in 9.11 s. The failure was `tests/test_concurrent_open.py::test_parallel_first_open`; it then passed four more times alone (E21).
- `uv build --wheel` and `agentcellar --version` in a throwaway environment: ran (E17).
- mypy 2.4.1 on `src/`: no issues, 8.3 s (E15).
- Throwaway scripts: E10 (TOML), E11 (YAML), E12 (web server), E13 (files), E14 (search and CLI), E16 (type drift).
- The final check of the repository rules after this ADR was written is recorded in `evidence/0006-stack.md`.
