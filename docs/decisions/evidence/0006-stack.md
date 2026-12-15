# Build log: stack (decision task, ADR 0006)

Author: Priya (Dev). Date of every command and fetch below: **2026-12-15**.
`<repo>` is the repository root. `<scratch>` is `/tmp/claude-1000/s/385505245729/scratchpad/stack-checks`.
(Correction: the first run was interrupted before the ADR was written; the ADR and index line were written in the resume run.) Nothing was written inside the repository except `docs/decisions/0006-stack.md`, `docs/decisions/README.md` and this file (this file is under the git-ignored `.work/`).

## Requirement status

| Req | Status | Files touched | How verified |
| --- | --- | --- | --- |
| R1 Python minimum | Done | ADR section 1 | E01, E02, E05, E06, E07 |
| R2 YAML and TOML | Done | ADR section 2 | E10, E11 (ran it, four libraries) |
| R3 Web server | Done | ADR section 3 | E12 (ran it), E09 |
| R4 CLI | Done | ADR section 4 | E14 (ran it) |
| R5 Search | Done | ADR section 5 | E14, E03 |
| R6 File safety | Done | ADR section 6 | E13 (ran it, Linux only) |
| R7 Packaging | Partial | ADR section 7 | E17, E18, E19 ran/read; `uv tool install` and `claude mcp add` not run (E20) |
| R8 Test, lint, types, CI | Done | ADR section 8 | E15, E16, E17 |
| R9 Cross-platform | Partial | ADR section 9 | Linux only was run; macOS and Windows rows are `inferred` or `read it` |
| R10 Growth seams | Done | ADR section 10 | E23 (read the interfaces) |
| R11 Dependency budget | Done | ADR section 11 | E03, E09 |
| R12 ADR form | Done (corrected 2026-12-15) | `docs/decisions/0006-stack.md`, `docs/decisions/README.md` | The earlier "Done" was false: the first run was interrupted and the ADR did not exist. It was written in the resume run; `uv run pytest tests/test_repo_rules.py -q` -> 23 passed (see Final runs) |
| R13 Evidence log | Done | this file | self |
| R14 Conflicts | Done | ADR "Conflicts with existing decisions" | read of sources, E23 |
| R15 No code changes | Done | none | E22 (`git status --porcelain`) |

ADRs and invariants consulted: 0001, 0002, 0004, 0005 (0003 not affected); I1-I23 in `docs/ARCHITECTURE.md`; `CONTRIBUTING.md` rules 1-12. New ADR created: **0006 (Proposed)**. Deviation: none from an accepted decision. Four conflicts and one new open question (PyPI name) are reported in the ADR, not resolved.

Deviation of form: ADRs 0001-0005 use bold bullets (`- **Context:**`); 0006 uses headed sections with the same five fields because it has eleven sub-decisions. The test only requires the `**Status:**` line.

## Permission note (honest record)
Several shell commands were refused by the permission layer: shell loops over many packages, a heredoc Python script, `git diff`, `git remote -v`, `cp -r` of `src/` into scratch, running a scratch-venv interpreter directly, env-var-prefixed `uv` commands (`UV_TOOL_DIR=... uv tool install`, `UV_PROJECT_ENVIRONMENT=... uv run`), and `claude mcp add --help`. I did not work around any of them in a way that changes what is tested. Where it left a gap, the gap is in the "not verified" list. PyPI facts were fetched with one `curl | python3 -I -c` per package instead of a loop.

## Evidence (E-numbers are cited in the ADR)

### Python versions
- **E01** `curl -s https://devguide.python.org/versions/` (text extracted). Result: 3.10 end-of-life 2026-10-01 (status "end-of-life"); 3.11 security, EOL 2027-10; 3.12 security, EOL 2028-10; 3.13 security, EOL 2029-10; 3.14 bugfix, EOL 2030-10; 3.15 bugfix, first release 2026-10-09, EOL 2031-10.
- **E02** `curl -s https://endoflife.date/api/python.json` (secondary source, same dates): 3.10 eol 2026-10-01; 3.11 eol 2027-10-31; 3.12 eol 2028-10-31.
- **E05** `python3 -I -c "import sys; print(sys.version); import tomllib"` on the system interpreter, 3.10.12: `ModuleNotFoundError: No module named 'tomllib'`.
- **E06** `cd <repo> && uv run pytest tests/test_repo_rules.py -q` (before any edit): `23 passed`. This ran on the default interpreter of the repo environment (3.12; `uv python list --only-installed` shows 3.10.12, 3.11.16, 3.12.14).
- **E07** Attempts to run `tests/test_repo_rules.py` itself on 3.10 (scratch venv `uv venv <scratch>/venv310 --python 3.10`, `uv pip install pytest`; then running that venv's python) were refused by the permission layer. Not run. The 3.10 CI result is `inferred` from E05 plus the test source (`import tomllib` at the top of `test_runtime_dependencies_are_the_approved_ones`, tests/test_repo_rules.py line 184).

### PyPI JSON API (`https://pypi.org/pypi/<name>/json`)
- **E03** One `curl -s https://pypi.org/pypi/<name>/json | python3 -I -c ...` per package. Fields read: `info.version`, newest `urls[].upload_time_iso_8601`, `license_expression` or `license` or the License classifier, `requires_python`, Python 3.x classifiers, `requires_dist`. Results:

| Package | Version | Newest file upload | License | requires_python | 3.x classifiers | requires_dist (no extras) |
| --- | --- | --- | --- | --- | --- | --- |
| mcp (latest overall) | 2.3.0 | 2026-10-02 | MIT | >=3.10 | 3.10-3.14 | includes httpx2, mcp-types (v2, excluded by our pin) |
| mcp 1.x (`/pypi/mcp/1.30.0/json`) | 1.30.0 | 2026-09-07 | MIT | >=3.10 | 3.10-3.14 | anyio, httpx, httpx-sse, jsonschema, pydantic-settings, pydantic, pyjwt[crypto], python-multipart, pywin32 (Windows), sse-starlette, starlette, typing-extensions, typing-inspection, uvicorn |
| mcp 1.x recent releases | 1.27.2 2026-05-29, 1.28.0 2026-06-16, 1.28.1 2026-06-26, 1.29.0 2026-07-28, 1.29.1 2026-08-24, 1.30.0 2026-09-07 | | | | | |
| pydantic | 2.14.4 | 2026-11-19 | MIT | >=3.10 | 3.10-3.15 | annotated-types, pydantic-core, typing-extensions, typing-inspection |
| PyYAML | 6.0.5 | 2026-12-15 (6.0.4 was 2026-11-20, 6.0.3 2025-09-25) | MIT | >=3.10 | 3.10-3.15 | none |
| ruamel.yaml | 0.19.1 | 2026-01-02 (0.19.0 2025-12-31) | MIT | >=3.9 | 3.9-3.14 | none |
| tomli | 2.5.0 | 2026-10-07 | MIT | >=3.8 | none listed | none |
| tomli-w | 1.2.0 | 2025-01-15 (1.1.0 2024-10-08) | MIT (License classifier; `license` field empty) | >=3.9 | none listed | none |
| tomlkit | 0.15.3 | 2026-11-24 | MIT | >=3.9 | 3.9-3.15 | none |
| starlette | 1.10.0 | 2026-10-24 | BSD-3-Clause | >=3.11 | not read | anyio, typing-extensions |
| uvicorn | 0.57.0 | 2026-12-14 | BSD-3-Clause | >=3.11 | not read | click, h11 |
| Jinja2 | 3.1.6 | 2025-03-05 | BSD (classifier) | >=3.7 | not read | MarkupSafe |
| click | 8.5.1 | 2026-11-06 | BSD-3-Clause | >=3.10 | not read | none |
| typer | 0.29.3 | 2026-11-26 | MIT | >=3.11 | not read | pydantic, shellingham, rich, annotated-doc, colorama (Windows) |
| rank-bm25 | 0.2.2 | 2022-02-16 | Apache-2.0 (`license` field "Apache2.0") | none declared | none | numpy |
| bm25s | 0.3.17 | 2026-11-27 | MIT (classifier) | >=3.8 | not read | numpy |
| filelock | 4.6.1 | 2026-12-15 | MIT | >=3.11 | not read | none |
| portalocker | 4.4.2 | 2026-10-28 | BSD-3-Clause | >=3.10 | not read | none |
| platformdirs | 4.15.1 | 2026-12-15 | MIT | >=3.11 | not read | none (fetched, not used by the ADR) |
| mypy | 2.4.1 | 2026-10-28 | MIT | >=3.10 | not read | |
| ty | 1.4.0 | 2026-12-10 | MIT (classifier); "Development Status :: 5 - Production/Stable" | >=3.8 | not read | |
| ruff | 0.17.7 | 2026-12-10 | MIT | >=3.7 | not read | |
| pytest | 9.2.0 | 2026-10-27 | MIT | >=3.10 | not read | |
| hatchling | 1.33.0 | 2026-10-28 | MIT | >=3.10 | not read | |
| types-PyYAML | 6.0.12.20261206 | 2026-12-06 | Apache-2.0 | >=3.10 | not read | |

- **E04** `curl -s https://raw.githubusercontent.com/hukkin/tomli-w/master/pyproject.toml`: master declares `requires-python = ">=3.10"`, classifiers include `Typing :: Typed`, Windows, macOS, Linux. (The PyPI index entry for 1.2.0 says `>=3.9`; the table uses the index value.)
- **E-name** `curl -s -o /dev/null -w "%{http_code}" https://pypi.org/pypi/agentcellar/json` -> **200**: the name is taken. `curl -s .../pypi/agentcellar/json | python3 -I -c ...`: project "agentcellar" 0.2.1, summary "Core Python client library for A2A protocol, MCP, and secure local key management.", releases 0.1.0 2025-04-12, 0.2.0 2025-04-15, 0.2.1 2025-04-16. Not this project. `.../pypi/agentcellar/json` -> 404 (free at the time of the check); `.../pypi/agentcellar-mcp/json` -> 404. A 404 is not a reservation.

### Dependency tree
- **E09** Scratch project `<scratch>/treeproj/pyproject.toml` with `dependencies = ["mcp>=1.2,<2", "pydantic>=2.5,<3"]`, `requires-python >=3.11`. `uv tree --directory <scratch>/treeproj --python 3.12` -> 31 packages resolved. mcp 1.30.0 brings: anyio, httpx (+ httpcore, h11, certifi, idna), httpx-sse, jsonschema (+ attrs, referencing, rpds-py, jsonschema-specifications), pydantic (+ annotated-types, pydantic-core, typing-inspection), pydantic-settings (+ python-dotenv), pyjwt[crypto] (+ cryptography, cffi, pycparser), python-multipart, sse-starlette, starlette, typing-extensions, uvicorn (+ click, h11). **Not present:** PyYAML, ruamel.yaml, tomli, tomli-w, tomlkit, Jinja2, MarkupSafe, filelock, numpy, rank-bm25, typer, rich.

### Throwaway checks (scripts in `<scratch>`, run with `uv run --no-project --python X --with LIB python -I script`)
- **E10** `check_toml.py tomli_w` (tomli-w 1.2.0, Python 3.12.14): wrote a Codex-shaped agent (multi-line `developer_instructions` with quotes, backslashes, `'''`, `"""`, unicode, no trailing newline; `features` table; `skills.bundled`; `skills.config` array of two tables), read it back with `tomllib.loads`; result equal to the input dict, in default mode and with `multiline_strings=True`. Default mode writes the string on one line with `\n` escapes and `skills.config` as an inline array of tables. `multiline_strings=True` writes a `"""` block.
  `check_toml.py tomlkit` (tomlkit 0.15.3): same dict through `tomlkit.dumps`, round trip equal (`[[skills.config]]` array of tables). Editing a parsed document kept `# keep me` and `# inline keep`.
  Standard library has no TOML writer: `uv run --no-project --python 3.12 python -I -c "import tomllib; print([n for n in dir(tomllib) if not n.startswith('_')])"` -> `['TOMLDecodeError', 'load', 'loads']` (ran it, 3.12.14).
- **E11** `check_yaml.py pyyaml` (PyYAML 6.0.5, C loader available): frontmatter split handles CRLF and a BOM and keeps a `---` line inside the body; `safe_load` of a folded description and a flow list works. YAML 1.1 scalars: `name: on` -> `True`, `model: no` -> `False`, `version: 3.10` -> `3.1`, `when: 2026-12-15` -> `datetime.date`, `id: 0123` -> `83`. `!!python/object/apply:os.system` rejected with `ConstructorError`. `safe_dump(sort_keys=False)` after editing one field **drops both comments** and rewrites the folded scalar and the flow list. Keeping the raw frontmatter text and replacing only the body keeps the frontmatter bytes identical (checked on the sample).
  `check_yaml.py ruamel` (ruamel.yaml 0.19.1): round-trip load, edit one field, dump: both comments, the `>-` folded style and the flow list kept. Safe mode keeps `on`/`no` as strings (YAML 1.2 defaults). Round-trip mode with `!!python/object/apply:os.system` was **accepted as a tagged node and not executed** (the command's `echo pwned` never printed).
- **E12** `check_web.py` on system Python 3.10.12 (stdlib only): `ThreadingHTTPServer(("127.0.0.1", 0))`. Hostile name `<script>alert(1)</script>"&` escaped with `html.escape`; request with `Host: evil.example` -> 403; handler class with only `do_GET`: POST -> 501; connecting to this machine's non-loopback address (a private LAN address, not recorded) on the server's port -> `ConnectionRefusedError`; handler with `do_POST`: same-origin 200 with escaped echo, cross-origin 403, missing `Origin` 403, rebinding `Host` 403.
- **E13** `check_files.py <scratch>/filesdir` (Python 3.12.14, Linux): atomic write (temp file in same directory, `fsync`, `os.replace`): a crash before the rename left the old content and no temp file. Four processes x 50 read-modify-write increments of one counter: **without** lock final 50 (expected 200); **with** `fcntl.flock` on a separate lock file final 200. `os.link(temp, target)` created a new file once and raised `FileExistsError` when the target already existed (content of the other writer intact). `hashlib.sha256(b"abc")` = `ba7816bf...15ad` (known value). Linux only.
- **E14** `check_bm25_cli.py` (Python 3.11.16, `--with rank-bm25`): own BM25 (about 30 lines, stdlib) over four sample agents: "review my notes for clarity" -> note-reviewer 3.67, release-notes 0.94, test-writer 0.70 (weak hits from the common words "my", "for", "notes"); "write unit tests" -> test-writer only; "kubernetes operator", empty, whitespace, `name:* OR 1=1; DROP TABLE agents; --`, `"unbalanced (` -> `[]`, no exception; a query with NUL, a right-to-left override and an emoji -> one hit, no exception. 2,000 agents: index build 60 ms, one query 2.3 ms. rank-bm25 0.2.2 on the same corpus: same top-1 for two queries; scores 0.0 for non-matching documents. Installing rank-bm25 pulled numpy ("Installed 2 packages").
  Same script, argparse tree: `sources add`, `list`, `doctor --json`, `add`, `adopt`, `sync --target {claude,codex} --dry-run`, `ui` all parse; `sync` without `--target`, `--target gemini`, `sources` alone, and no command are rejected with exit 2.
- **E15** `cd <scratch> && uv run --no-project --python 3.12 --with "mcp>=1.2,<2" --with "pydantic>=2.5,<3" --with mypy mypy --cache-dir=<scratch>/mypycache <repo>/src`: mypy 2.4.1: `Success: no issues found in 12 source files`; whole command 8.3 s wall clock on a cold cache including downloading mypy. With `--strict`: 1 error, `mcp_server.py:114: Returning Any from function declared to return "dict[str, Any]"`. `ty check` (ty 1.4.0): could not resolve `pydantic` and the project modules from the temporary environment (4 diagnostics, 3 of them `import-not-found`, 1 deprecation warning); **inconclusive**, not used as evidence.
- **E16** `<scratch>/drift/drift.py` with mypy 2.4.1: a retriever adapter whose `search` lacks the `limit` argument and returns tuples, passed where `Retriever` is expected: `error: Argument 1 to "Cellar" has incompatible type "EmbeddingRetriever"; expected "Retriever" [arg-type]`.

### Packaging
- **E17** `uv build --wheel --out-dir <scratch>/dist <repo>` -> `agentcellar-0.1.0.dev0-py3-none-any.whl`. Wheel listing (zip names) shows non-Python files inside the package (`agentcellar/storage/migrations/0001_initial.sql`, `0002_skills_and_agents.sql`) and `entry_points.txt`; METADATA `Requires-Python: >=3.10`, `Requires-Dist: mcp<2,>=1.2`, `pydantic<3,>=2.5`. `uv run --no-project --python 3.12 --with <wheel> agentcellar --version` -> `agentcellar 0.1.0.dev0` ("Installed 30 packages"). Same wheel imports `agentcellar.mcp_server` and `agentcellar.cli` on Python 3.14.7 (uv downloaded it) and on 3.11.16 (also `import tomllib` ok). This is an ephemeral environment, not `uv tool install`.
- **E18** `curl -sL https://docs.claude.com/en/docs/claude-code/mcp`: the page documents `claude mcp add --env KEY=value --transport stdio myserver -- python server.py --port 8080` ("the `--` separates Claude's own options from the command"; options go before the server name) and mentions `--scope user` six times. The exact AgentCellar line comes from `README.md` line 32 (`claude mcp add --scope user agentcellar -- agentcellar serve`), which an earlier session recorded as not tested at user scope (docs/STATUS.md).
- **E19** `curl -sL -o /dev/null -w "%{http_code} %{url_effective}" https://docs.pypi.org/trusted-publishers/` -> `200`. Only the page's existence was checked; its content was not read.
- **E20** Refused by the permission layer, so **not run**: `UV_TOOL_DIR=<scratch>/tooldir UV_TOOL_BIN_DIR=<scratch>/toolbin uv tool install --python 3.12 <wheel>`; `claude mcp add --help`. `which claude` shows a `claude` binary exists on this machine; it was not used.

### Tests and repository checks
- **E21** `cd <repo> && uv run pytest -q` (before my edits): `1 failed, 79 passed in 9.11s`. Failed: `tests/test_concurrent_open.py::test_parallel_first_open` (AssertionError at line 24: one of eight processes opening a fresh SQLite store at the same time returned non-zero). `uv run pytest tests/test_concurrent_open.py -q` four more times: `1 passed` each time. So it is **intermittent**, not caused by this task (no code was changed). Likely a first-open race in the SQLite store that ADR 0004 replaces (`inferred`; the stderr was not read).
- **E22** Final checks after the ADR was written: see "Final runs" at the end of this file.
- **E23** Read: `CLAUDE.md`, `CLAUDE.local.md` (as given), `CONTRIBUTING.md`, `AGENTS.md` (first 40 lines), `docs/ARCHITECTURE.md`, `docs/decisions/0001`-`0005` and `README.md`, `.work/stack/spec.md`, `brief.md`, `epics-v1.md`, `status.md`, `pyproject.toml`, `.github/workflows/ci.yml`, `src/agentcellar/retrieval.py`, `src/agentcellar/cli.py`, `tests/test_repo_rules.py` lines 1-200, `tests/test_concurrent_open.py`, `.gitignore`, `README.md` and `docs/PRD.md` lines found by grep (`claude mcp add`, `uv tool`, `pipx`, `uvx`), `docs/IMPLEMENTATION-PLAN.md` line 38-41 and `docs/STATUS.md` line 37 via the same grep.

## Final runs
Resume run, 2026-12-15, after writing `docs/decisions/0006-stack.md` and its index line:
- `uv run pytest tests/test_repo_rules.py -q` -> `23 passed in 0.10s`.
- `uv run ruff check .` -> `All checks passed!`.
- `git status --porcelain -- pyproject.toml src tests .github` -> empty (R15).
- No new broad verification was run. The ADR cites E01-E23 and also E-name (sections 7 and OQ9). Provenance of E-name: this log does not record whether it ran in the first run or in the resume run, so it is **not re-verified in the resume run** and its timing is unknown. (Correction of the earlier line "E01-E23 only".) Open question OQ9 (PyPI name) was added by the ADR; the 8 spec questions each have options plus a recommendation, none answered.
- Not run in the resume run: the full `uv run pytest` (last full result is E21, 1 intermittent failure unrelated to this task).

Not verified (also listed in the ADR): 3.10 CI cell (E07); full suite on 3.11 and 3.14; anything on macOS and Windows; `uv tool install`, `pipx`, `claude mcp add` (E20, E18); trusted publishing content (E19); `ty` (E15); a resolver run with ruamel.yaml and tomlkit added; ruamel.yaml typing; ruamel.yaml safe mode with an unsafe tag, and ruamel.yaml on `3.10` and `0123` (E11 did not test them); E-name not re-verified in the resume run; I9, loopback and no-CDN tests; the cause of the flaky test (E21).
