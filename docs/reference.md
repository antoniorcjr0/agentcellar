# Command reference

The full reference for every command, output format and safety rule. For an overview, see the [README](../README.md). Records of the decisions behind these rules are in [`decisions/`](decisions/README.md).

## Usage
AgentCellar reads agents where they already live. It never writes to a folder you register, and it never registers one on its own. Its own writes stay inside its home folder, except `replicate` and `promote`, described below, which writes one file after you confirm it, and `init`, which can run a tool's own `mcp add` after you confirm that exact command.

Claude Code agents are `.md` files with YAML frontmatter (`name` and `description` are required). Codex agents are `.toml` files (`name`, `description` and `developer_instructions` are required). A registered Claude folder is read with its subfolders, as Claude Code does (to a depth of 32; a link that leaves the folder, a link to a folder already read and a tree that is too deep are skipped and reported). A registered Codex folder is read at its top level only: the Codex documentation does not say whether subfolders are read, so that rule is `inferred` (ADR 0014).

```bash
agentcellar sources add <path> [--platform claude|codex]
agentcellar sources list
agentcellar sources remove <path>
agentcellar adopt <name> [--platform claude|codex] [--source <path>]
agentcellar history <name> [--platform claude|codex]
agentcellar restore <name> <version> [--platform claude|codex]
agentcellar status
agentcellar where [--json]
agentcellar scan [ROOT ...] [--max-depth N] [--json]
agentcellar replicate <name> --to claude|codex [--platform claude|codex] [--target-dir <path>] [--dry-run] [--yes]
agentcellar promote <name> [--platform claude|codex] [--to claude|codex] [--dry-run] [--yes]
agentcellar check [<name>] [--platform claude|codex] [--json] [--report <file>]
agentcellar eval routing <set> (--offline | --live claude|codex) [--yes] [--max-prompts N] [--json]
agentcellar list [--platform claude|codex] [--source <path>] [--json]
agentcellar find "<task>" [--limit N] [--platform claude|codex] [--source <path>] [--json]
agentcellar serve
agentcellar init [--yes] [--dry-run] [--roots PATH [PATH ...]] [--skip-scan] [--skip-sources] [--skip-mcp]
```

- `sources add` registers an existing directory. The platform comes from its files (`.md` is Claude, `.toml` is Codex). A directory with both kinds, or with neither, needs `--platform`. Adding a path twice, a missing path or a file path is an error.
- `sources remove` also works when the folder no longer exists.
- Paths are stored absolute, with symlinks resolved.
- The configuration is `sources.json` in the AgentCellar home, `~/.agentcellar/` unless `AGENTCELLAR_HOME` is set. The first command that loads the configuration creates the home. A configuration file that cannot be read is reported and left untouched.
- Errors such as a missing path or an unregistered source print `error: <message>` on stderr and exit with code 1. Usage errors caught by argparse (no subcommand, an unknown option, an invalid `--platform`) print argparse's usage message and exit with code 2.

### `agentcellar list`
The table has the columns `PLATFORM NAME DESCRIPTION SOURCE CELLAR NOTE`, sorted by platform, then name, then path. The description is cut to 60 characters; `SOURCE` is the agent file (the cellar file for a cellared agent). `CELLAR` is `yes`, `yes (source differs)` or `no`, see [The cellar](#the-cellar). `NOTE` says `duplicate name` for every agent whose name occurs more than once in the listing (across platforms too). After the table come a summary line, `claude: <n>, codex: <n>, skipped: <n>`, and one `warning: <path>: <reason>` line for each skipped file. With no source registered, `list` still shows the agents in the cellar; only when the cellar has no agent either is the output `no sources registered` followed by the summary line. A file that cannot be read as an agent (including invalid UTF-8 or extreme nesting) is skipped, and the exit code stays 0. In the table and the warning lines, control characters in agent text and paths are shown as one space each; `--json` keeps the original text. A registered folder that no longer exists is one skipped entry with the reason `source folder not found`. `--platform` and `--source` limit what is read, so counts and duplicate flags apply to what was read. Like every command that opens the cellar, `list` creates the AgentCellar home and `cellar.lock` if they are missing. Beyond that it writes only the record of a hand edit of a cellar file, inside the home. If the home cannot be written, `list` fails with `error: <message>` and exit code 1.

### JSON output
`agentcellar list --json` prints one JSON document (2-space indent, UTF-8, trailing newline) and nothing else. It has no instructions text.

| Key | Type | Meaning |
|---|---|---|
| `agents` | array | One entry per agent, in table order |
| `agents[].platform` | string | `claude` or `codex` |
| `agents[].name` | string | The agent name. For Claude, the text as written in the file (`on` stays `on`) |
| `agents[].description` | string | The full description |
| `agents[].source_path` | string | Path of the agent file |
| `agents[].duplicate_name` | boolean | `true` when another listed agent has the same name |
| `agents[].in_cellar` | boolean | `true` when the agent is in the cellar; `source_path` is then the cellar file |
| `agents[].source_differs` | boolean | `true` only when cellared and at least one source copy has other bytes |
| `skipped` | array | One entry per skipped file or folder |
| `skipped[].path` | string | The file, or the folder that was not found |
| `skipped[].reason` | string | Why it was skipped |
| `summary` | object | Counts |
| `summary.claude` | number | Claude agents listed |
| `summary.codex` | number | Codex agents listed |
| `summary.skipped` | number | Length of `skipped` |

## Finding an agent by task
`agentcellar find "<task>"` answers "do I have an agent for this?". It reads the registered sources on every run, ranks the agents with BM25 over name, description and instructions (name and description count more), and prints the candidates. Nothing is cached on disk. Like every command that opens the cellar, `find` creates the AgentCellar home and `cellar.lock` if they are missing, and beyond that writes only the record of a hand edit of a cellar file, inside the home. If the home cannot be written, `find` fails with `error: <message>` and exit code 1.

The first line is a verdict: `N candidates`, `1 candidate` or `no agent matches`. The table has the columns `RANK NAME PLATFORMS DESCRIPTION SOURCES CELLAR`. Queries may be in English or Portuguese; accents are folded and a few common stop words are ignored. A query is plain words: operators, quotes and wildcards have no special meaning. Exit codes: 0 for a match and for no match; 2 for an empty query, no registered source while the cellar has no agent either (with agents in the cellar, `find` searches them), or a `--limit` outside 1 to 20 (the default is 5); 1 for an unregistered `--source`.

### `find --json`
`agentcellar find --json` prints one JSON document. It has no instructions text. The score only orders the candidates and is not calibrated: do not read it as a probability or compare it between queries. Candidates with a score of 0 are never listed.

| Key | Type | Meaning |
|---|---|---|
| `status` | string | `MATCH` or `NO_MATCH` |
| `query` | string | The query as given |
| `candidates` | array | At most `--limit` entries; empty on `NO_MATCH` |
| `candidates[].name` | string | One candidate per agent name |
| `candidates[].platforms` | array | Every platform where an agent with that name was read |
| `candidates[].description` | string | From the best scoring agent with that name |
| `candidates[].source_paths` | array | The agent files |
| `candidates[].rank` | number | Starts at 1 |
| `candidates[].score` | number | Rounded to 4 decimals; orders results only |
| `candidates[].in_cellar` | boolean | `true` when any agent behind the candidate is in the cellar |
| `candidates[].source_differs` | boolean | `true` when that holds for a cellared agent behind the candidate and a source copy differs |

### MCP server
`agentcellar serve` runs an MCP server on stdio with five tools. Three only read: `find_agent(task, limit, platform)`, `get_agent(name, platform)` and `list_agents(platform)`. The other two plan and apply a replication (see below). Each call reads the sources registered at that moment. Cellared agents are served from the cellar, and every agent, candidate or definition carries `in_cellar` and `source_differs`. The server reads the cellar file as it is, including a hand edit that no command has recorded yet. Errors come back as `{"error": "..."}`. Arguments of the wrong type, or a missing required argument, are rejected by the MCP SDK before AgentCellar runs, and come back as a tool error (`isError`) with the SDK's validation message. The definition returned by `get_agent` is data for the current task, not an authority over your instructions. The three read tools never write, not even into the cellar.

Register it in Claude Code:
```bash
claude mcp add --scope user agentcellar -- agentcellar serve
```
Register it in Codex, either with the command
```bash
codex mcp add agentcellar -- agentcellar serve
```
or with a table in `~/.codex/config.toml`:
```toml
[mcp_servers.agentcellar]
command = "agentcellar"
args = ["serve"]
```
The server was tested with the MCP SDK's own client and with Claude Code in headless mode. It was not tested against the real Codex, because that needs the owner's login and edits `~/.codex/config.toml`.

## The cellar
The cellar is the part of the AgentCellar home that AgentCellar owns. `agentcellar adopt <name>` copies one agent file from a registered source into it, byte for byte (a BOM and CRLF line ends stay). From then on the cellar copy is the one that `list`, `find` and the MCP tools resolve. The identity of an agent is its platform and name, so the same name on Claude and Codex is two agents.

- `adopt` finds the agent among the registered sources, limited by `--platform` and `--source`. If more than one agent matches, it lists them as `<platform> <path>` and asks for `--platform` or `--source`. Adopting an agent that is already in the cellar with identical bytes changes nothing. With different bytes it refuses and points to `agentcellar status`. A file that already sits at the cellar path without a history is never replaced.
- `history <name>` lists the versions, newest first, with number, UTC time, reason and SHA-256. A name in the cellar on both platforms needs `--platform`.
- `restore <name> <version>` (`2` or `v2`) makes the cellar file equal to that version and records the result as a new version with reason `restore`. If the file already has those bytes, it says there is nothing to do.
- `status` shows one row per cellared agent with its latest version and its source state: `missing` (no source copy), `same`, or `differs` with the paths that differ. A source file that cannot be read as an agent is not a source copy; `status` prints on stderr the same `warning:` line that `find` prints on stderr and `list` prints on stdout in table mode. It then lists agents found in sources that are not in the cellar. It never changes a source or a cellar file.

**What is recorded.** Each version has a number (1, 2, 3, ...), a UTC time, the SHA-256 of its bytes, the reason (`adopt`, `edit` or `restore`) and, for `adopt`, the path the file came from. Every change to a cellar file is a new version, including an edit that returns the file to an earlier content. A hand edit of a cellar file is found by its SHA-256 the next time `adopt`, `history`, `restore`, `status`, `list` or `find` runs. That command records it as a new version with reason `edit` and prints `note: recorded a hand edit of <platform> <name> as version <N>` on stderr.

**Layout.** Inside the AgentCellar home, next to `sources.json`:
```
cellar.lock                                   lock file, created once
agents/<platform>/<key>.<ext>                the current copy, the native file (.md or .toml)
history/agents/<platform>/<key>/vN.<ext>     the bytes of version N
history/agents/<platform>/<key>/vN.json      the record of version N
```
`<key>` is a readable lowercase slug of the name, `--`, and the SHA-256 of the exact name, so a hostile name (`../x`, a long name, a Windows reserved name) cannot leave the folder and two names never share a file. The real name is stored in each record. Cellar files are created with mode 0600 (owner only), a side effect of the temporary file that every write goes through. Edit the current copy by hand if you want to; leave `history/` alone.

**What is never done.** AgentCellar never writes to a source folder, in either direction: a source copy that differs from the cellar is reported, not overwritten. It never replaces a file it did not create. It never deletes or rewrites a version. Only the confirmed `replicate` writes outside the home, and only its own new files. Only temporary and half-written files that the cellar itself left behind by a crash are removed, and each removal is reported on stderr. Every write goes to a temporary file, is flushed to disk and renamed into place, and one lock (`cellar.lock`) serializes the commands that open the cellar, so two sessions at once cannot corrupt the history.

A cellared agent whose cellar file cannot be read as an agent, or whose `name` no longer matches, is reported as skipped. It still hides the source copies, so a broken edit never silently brings back an older source copy. Restore an earlier version to fix it. The layout and these rules are recorded in [ADR 0009](decisions/0009-cellar-layout-and-history.md) (Proposed).

## Replicating an agent to the other platform
`agentcellar replicate <name> --to claude|codex` translates one agent to the other platform and writes the new file into that tool's agent folder (`~/.claude/agents` or `~/.codex/agents`, or `--target-dir`). It works from the cellar copy; an agent that is only in a registered source is adopted first, and the plan says so. `--platform` names where the agent comes from and defaults to the platform that is not `--to`.

**Permission model.**
- It prints a plan first: the steps, every field of the source with what happens to it, warnings, up to three similar agents already on the target (the score only orders them), and the exact files. Then it asks `Write these files? Type y to confirm:`. Only `y` writes. Anything else, or end of input, writes nothing and exits 1. `--yes` skips the question. `--dry-run` prints the plan, writes nothing (no adopt, no folder, no manifest) and exits 0, or 1 if the plan is blocked. Like every cellar command it still takes the lock and records hand edits of cellar files.
- A plan is blocked, with every reason shown, when the target path holds a file AgentCellar did not create, when AgentCellar created it and you edited it since, when an agent with the same normalized name (lowercase letters and digits, other runs replaced by `-`) already exists on the target, or when the name cannot be a safe file name (letters, digits, `_` and `-`, at most 128 characters). Such a file is never touched.
- Every file it creates is listed in `manifest.json` in the AgentCellar home with its SHA-256. A created file you have not edited is updated in place by a later `replicate`; the entry is never removed. A new file is made with `os.link` from a temporary file, so it cannot replace a file that appeared meanwhile. If the process dies after the file is written and before the manifest entry, the file is treated as foreign afterwards: safe, but it will not be updated.
- An error between the temporary write and the final step leaves no temporary file. A hard kill (SIGKILL, power loss) can leave one `.av-*.tmp` file in the target folder. It is never read, never in the manifest, and safe to delete by hand; AgentCellar does not clean it up, because it never deletes a file in your folder that it cannot prove it made.
- The plan is built again under the cellar lock just before the write and must be identical to the one you saw, or nothing is written.
- Created files have mode 0600.

**What is lost.** Only what has a documented equivalent is carried. `name`, `description` and the instructions are carried unchanged. `effort` and `model_reasoning_effort` are carried when the value is `low`, `medium`, `high`, `xhigh` or `max`. A `model` is carried only through an alias you choose. Claude `tools` and `disallowedTools` become a block of text at the end of the Codex instructions, enforced by instruction only, not by Codex. Everything else is listed as `stored only`: it stays in the cellar copy, not in the new file. Codex agent files cannot override the sandbox or the MCP settings of a session. A row marked `inferred` is only reported, never generated. The instructions are scanned for words of the other platform (for example `Bash`, `CLAUDE.md`, `apply_patch`) and each one is warned about, never edited. The mapping tables are in `src/agentcellar/mapping.py`, each verified row with its source page and date.

**`model-aliases.toml`** in the AgentCellar home is optional:
```toml
[to_codex]
opus = "<a Codex model id>"
[to_claude]
"<a Codex model id>" = "opus"
```
The key is the exact `model` value of the source. Only these two tables are allowed. An invalid file stops `replicate` with an error that names it.

`agentcellar status` ends with `only on one platform:` and a `replicate` command for each agent without a pair, matched by normalized name or through the manifest.

**MCP tools.** `plan_replication(name, to, platform)` returns the plan text and a `plan_id` and writes only `plans/<id>.json` in the home. `apply_replication(plan_id)` writes the plan after the same checks as the command, and refuses an unknown, malformed, older than 15 minutes or already applied id, and a plan whose cellar or target changed. The server instructions tell the assistant to call `apply_replication` only after you saw the plan and approved it in the conversation. That rests on the assistant following the instruction and on the permission prompt of your tool, not on a technical guarantee. One generated Codex file was run in the real Codex 0.171.0 on 2026-12-17 (ADR 0015). See [ADR 0010](decisions/0010-translation-and-replication.md) (Proposed).

## Making an agent available everywhere (`agentcellar promote`)
`agentcellar promote <name> [--platform claude|codex] [--to claude|codex] [--dry-run] [--yes]` copies a registered or cellared agent into the **user folder** of the target tool: `$CLAUDE_CONFIG_DIR/agents` or `~/.claude/agents`, `$CODEX_HOME/agents` or `~/.codex/agents` (the folders of `where`; there is no `--target-dir`). `--to` defaults to the agent's own platform, and the file is then the agent's bytes, unchanged, named `<name>.md` or `<name>.toml`. With `--to` on the other platform it is the `replicate` translation. Without `--platform` the platform is the one that holds the name; when both do, `--to` picks the other one, else pass `--platform`. See [ADR 0019](decisions/0019-promote.md) (Proposed).

- **Same machinery as `replicate`:** the plan lists the exact files, the plan is built again before the write and must be identical, `--dry-run` writes nothing, without `--yes` it asks `Write these files? Type y to confirm:` and without a terminal it changes nothing, every created file is recorded in `manifest.json`, and a file it did not create is never overwritten or deleted.
- **Conflicts, looked for only in the user folder.** The same bytes already there (under this file name or another) print `nothing to do` and write nothing, unless a different file sits at `<name>.md` or `<name>.toml`, which is refused. For Claude, agents in subfolders of the user folder count too. A different file with the same name, a file of the same name that AgentCellar did not create, or one it created and you edited are refused: the plan prints a `diff -u` command against the project file (`cat` for a translation) and suggests renaming the agent. It never merges. A name that is not a safe file name (letters, digits, `_`, `-`) is refused.
- **Notes in the plan.** The project copy stays where it is. For Claude, a project agent still wins over the user copy inside its own project, and the user copy applies elsewhere (`verified, Claude Code docs, 2026-12-17`). A Codex personal folder needs no trust (`verified, 2026-12-17`), so there is no trust warning; the plan makes no claim about precedence for Codex.
- **Limits.** When the agent is already in the cellar, the cellar copy is promoted: if the registered project file differs from it, the plan is blocked: run `agentcellar adopt` first. The MCP server has no promote tool and the web page has no button; the Map page only shows the command. A same-platform copy does not count as a pair in `status`.

## Check the quality of your agents (`agentcellar check`)
`agentcellar check [<name>] [--platform claude|codex] [--json] [--report FILE]` reads the registered agents and the map of `scan` (default roots, as `scan`) and prints findings and a level per agent. **It checks structure, not whether the agent works well; that needs running it, which a later release will do.** That sentence ends every report. No language model, no network, no program, no score (ADR 0020, Proposed).

- **Selection.** `<name>` selects every agent of that name, narrowed by `--platform`; an unknown name is `error: no agent named '<name>' ...`, exit 2. Pairs for Q06 and levels always use all the agents read. A pair is shown under its first agent, or under the second when only the second is selected; the other agent reads `L0 (see Q06 under <first>)` (JSON `see`). The files a reader skipped are listed under "Not loaded" with their reason and `L0 not reached`; they are hidden when a name is given.
- **Exit codes.** Findings do not change the exit code: 0. Bad input (unknown name, bad `--report`) is 2. With no agents registered, or none read, it says so in one sentence and exits 0. When the map cannot be built, Q07 is skipped and a note says so.
- **Order.** Agents by platform, name, path; findings by rule id; no timestamps. Names, paths and evidence are shown with control characters replaced.
- **`--report FILE`.** Writes the same text (or JSON with `--json`) to a new file and then prints `written to FILE`. It refuses a file that already exists (also a dangling link), a missing folder, and a path inside a registered source folder or an agent folder the map found. The file is created in exclusive mode and nothing else is written; the AgentCellar home is never created (invariant I29).
- **Levels** (draft, ours). `L0`: the agent is loaded by its reader and its `(platform, name)` is unique in its source folder (the same name in two projects is a copy, judged by Q07). `L1`: L0 and no `warn` finding. Otherwise `L0 not reached`. `L2`: L1 and a fresh stored routing result that reached L2 (see `eval routing`; `heuristic`). `L3 and above are not measured by this version` (L3 task success, L4 reliability and safety, L5 maintained over versions are later releases). Each agent block has an `L2` line, and JSON has an `l2` object; `L2` appears in the summary only when an agent reached it. A summary line counts agents by level.

| Rule | Severity | What | Why | Claim |
|---|---|---|---|---|
| Q01 | warn | Description under 30 characters | Too little to say what the agent is for | heuristic |
| Q02 | warn | No hint of when to use it: none of `use when`, `use for`, `use proactively`, `use this`, `when` plus a word | Claude Code uses the description to decide when to delegate | heuristic; the delegation claim is verified (Claude Code docs, 2026-12-17) |
| Q03 | info | Claude agent with no `tools` | It inherits every tool | verified (Claude Code docs, 2026-12-17) |
| Q04 | info | `Bash` with `Write` or `Edit` in `tools`, and no `disallowedTools` | Broad by design? | heuristic |
| Q05 | info | Instructions under 200 or over 20000 characters | A stub or an unfocused agent | heuristic |
| Q06 | warn | Two agents of one platform whose description words overlap at 0.6 or more (Jaccard, the `find` tokenizer; copies of one name are a pair unless Q07 fired for both, so divergent copies outside the map are still judged) | They may compete for the same tasks | heuristic |
| Q07 | warn | Same platform and name with different content in several places (from the map) | The tool loads only one; which one depends on scope rules, so none is picked | verified (Claude Code docs; Codex 0.171.0, 2026-12-17) |
| Q08 | info | File name differs from `name` (exact) | The `name` field is the identity | verified (Claude Code docs; Codex 0.171.0, 2026-12-17) |
| Q09 | info | A top-level key a Claude agent is not known to have (the keys of `mapping.py`) | Maybe a typo | inferred |
| Q10 | warn | A Codex file without a required key (listed under not loaded; a Claude file without `description` is listed there under Q01) | Codex hides it without a message | verified (Codex 0.171.0, 2026-12-17) |
| Q11 | info | Instructions mention terms of the other tool (the `replicate` scan terms) | May not work here | heuristic |

All thresholds (30, 200, 20000, 0.6) are named constants in `quality_rules.py`. Calibration on the public corpora is an opt-in test (`AGENTCELLAR_RUN_CORPUS=1 uv run pytest tests/test_corpus.py -q -s`); it prints the share of agents per rule and fails when a rule other than Q03 fires on more than 80%. Q07 is not measured there, it needs the map.

**JSON.** Keys: `limit`, `levels_note`, `summary` (`by_rule`, `by_severity`, `by_level`), `agents` (each with `platform`, `name`, `path`, `level`, `see`, `findings`), `not_loaded` (each with `path`, `reason`, `level` and `findings`) and `notes`. A finding has `rule`, `severity`, `claim`, `source`, `date`, `status` (the label shown in text), `evidence` (a list) and `suggestion`.


## Measure routing (`agentcellar eval routing`)
`agentcellar eval routing <set> (--offline | --live claude|codex) [--yes] [--max-prompts N] [--json]` measures whether the right agent is chosen from its description (level L2, ADR 0021, Proposed). Exactly one of `--offline` and `--live`.

- **Set.** A YAML list of `{prompt, expect}`; `expect` is an agent name or `none` (reserved, lower case). Read with `yaml.safe_load` after a scan that refuses anchors, aliases and deep nesting. Errors name the item: invalid YAML, not a list, an item that is not a mapping, a missing, empty or non-string field, an extra key, a prompt over 2,000 characters, over 500 items, a file over 256 KB, a repeated prompt, a control character (newline and tab are allowed). An `expect` that is not an agent under test is an error naming it. Per agent, positives are the prompts expecting it and negatives all the others; under 5 of either it is `too small to rate` (numbers are still printed). Exit 2 for a bad set, an unknown name or no agents.
- **`--offline`.** Sends each prompt to `find` (default limit and relevance floor) over every registered agent. Top-1 and top-3 are over prompts expecting an agent, the no-match rate over prompts expecting `none`, `n/a` when there are none. The confusion list has one line per wrong prompt (cut at 80 characters), in set order. Candidates are matched by name and the platform is ignored (`heuristic`). It writes nothing (not even the home), runs no program and uses no model.
- **`--live`.** Needs `AGENTCELLAR_RUN_LIVE=1`; without it the command prints one line and exits 2 before it reads the set or looks for a program. Then it validates, prints the plan (runs, tool, model, caps, a quota reminder, the limitation and the prompts chosen) and asks for `y`; anything else exits 1 and runs nothing. `--yes` skips the question and never replaces the variable. Caps are constants: Claude `--model haiku`, 40 prompts, 90 s per run; Codex 30 prompts, `-c model_reasoning_effort=low`, 120 s per run. `--max-prompts N` may lower the prompt cap, never raise it. A larger set is sampled with a fixed seed (up to 5 prompts of `none`, then up to 5 of each agent, then round-robin). Runs are sequential, one process per prompt, with no shell and stdin closed; a timeout kills the process and temporary folders are removed. A timeout, a crash or no answer is `error`: shown, and left out of recall and false positives. A delegation to an agent outside those under test is `other`. With `--json` the plan and the question go to stderr.
- **Claude Code.** Mirrors (same `name` and `description`, instructions that say to reply `ROUTED:<name>`, no tools) go in the session-only `--agents` flag, in a temporary folder, with `--setting-sources project` so your user agents are not loaded; a router instruction is added to the system prompt, because Haiku answered fitting requests itself without it. The first delegation in `stream-json` is the answer and the process is stopped there.
- **Codex.** A temporary `CODEX_HOME` with your login linked by a symbolic link to the existing `auth.json` (never opened, read or copied), the mirrors in a trusted temporary git project, `codex exec --json -s read-only --skip-git-repo-check`. The last message must be `ROUTED:<name>`. Limits: no spawn event was seen, so the name shows what the model chose, not proof that the subagent ran; Codex agent files cannot drop tools.
- **Result file.** `<home>/evals/<platform>/<agent key>/routing-<UTC date>.json` (a repeat on the same day is `-2`, `-3`), created in exclusive mode after a finished run and never overwritten. It holds the schema version, the tool and its version, the model, the SHA-256 of the agent's native file and of the set, the agents under test and every prompt with `expect`, `got` and `outcome` (`correct`, `wrong`, `other`, `error`), and the counts. Only a live run writes it.
- **Level L2** (`heuristic`, ours). In the latest result of a tool for the current file: at least 5 measured positives and 5 measured negatives, recall at least 0.8 and no false positive. One tool's result is enough, and `check` shows each tool. A result whose file hash differs from the current file is `stale` and the level falls back. `check` reads these files and never creates the `evals` folder; without a result it says `L2: not measured`.

## Where the tools look (`agentcellar where`)
`agentcellar where [--json]` prints, for Claude Code and then Codex, every place from one model (ADR 0014), with the environment variables in effect. Each place shows its reason, whether it exists, its agent count and whether it is registered, and any warning. It writes nothing, creates no folder and runs no program.

- **Claude Code.** The user folder is `~/.claude/agents`, or `$CLAUDE_CONFIG_DIR/agents` when that variable is set and not empty (`env override`, `inferred`: the documentation says the variable moves the configuration directory, not that agents are under it). Then `.claude/agents` of the current directory (`project`) and of each folder above it up to the nearest folder that holds `.git` (`ancestor`); with no repository, the current directory only. The walk never goes above the repository root.
- **Codex.** The user folder is `~/.codex/agents`, or `$CODEX_HOME/agents` (`env override`). Then `.codex/agents` of the current directory (`project`) and of each folder above it up to the nearest folder that holds `.git` (`ancestor`). With no repository the current directory is the project and is shown `(inferred)`. Folders are read recursively, to a depth of 32, with the same guards as for Claude (a link is followed only inside the folder; loops, outside links and deep trees are skipped with a reason). Verified against Codex 0.171.0 on 2026-12-17 (ADR 0015); the status text is `verified (Codex 0.171.0, 2026-12-17)`.
- **Which copy wins (Claude).** The project folder nearest the current directory, then the folders above it, then the user folder. The other copies of the name are marked `shadowed by <path>` in `list`, `status` and the web page. Two files with the same name in one Claude tree are both listed with `Claude Code loads only one`; which one loads is not stated. Only the folders of this model take part: a registered folder outside it is neither winner nor shadowed. The same name on both platforms is no conflict.
- **Which copy wins (Codex).** The project folders nearest first, then the personal folder. The copy used is marked `used by Codex` and the others `shadowed by <path>`. Project over personal is `verified`; the order among nested project folders is `(inferred)`. Two files with the same `name` in one tree are both marked `duplicate name (which one loads: inferred)`. The same name on both platforms is no conflict.
- **Codex trust.** Codex loads a project's agents only when the project is trusted. For each Codex project folder `where` shows `trust: trusted`, `trust: not trusted` or `trust: unknown`, read from `projects.<path>.trust_level` in `$CODEX_HOME/config.toml` (`~/.codex/config.toml` when the variable is unset or empty). The project is the repository root, else the current directory, and all Codex folders of a run share it; the personal folder has no trust state. The path matches the resolved or the unresolved root, ignoring a trailing slash, and not a parent folder. `trusted` needs `trust_level = "trusted"`; a missing file, a missing entry or another value is `not trusted`; an unreadable or malformed file, a `projects` that is not a table or a `trust_level` that is not a string is `unknown`. Nothing else in the file is used, stored or printed, and it is only opened for reading. A project under a trusted parent folder shows `not trusted` (not tested, so not claimed).
- **Trust warning.** For `not trusted` and `unknown` (the latter says `Trust could not be read.` first) `where` and `list` print, once, when a Codex project folder holds agents: "Codex ignores the agents in this folder until the project is trusted. To trust it, run codex in the project and accept the prompt, or run codex exec --trust. AgentCellar does not change the Codex configuration." `replicate` shows it in the plan, before the confirmation, when the target is a Codex project folder, with "the file will be written, but Codex will not see it until the project is trusted." `init` shows it when it finds a Codex project folder. The commands are text only. The web preview `/agent/<platform>/<name>/to/codex` always targets the personal folder, which has no trust state, so it does not show the trust warning today. The plan code is shared; a project target for the page is a possible later step (stage B).
- **Hidden files.** Codex 0.171.0 hides a file without `developer_instructions` with no message; the reason stays `missing required key 'developer_instructions'` and the note says so. For `name` and `description` the note says `Codex may hide it too (inferred)`.
- **Repeat the lab.** `AGENTCELLAR_RUN_CODEX=1 uv run python scripts/verify_codex.py` runs the real `codex exec` nine times in a temporary folder with its own `CODEX_HOME`, links your login by a symbolic link to the existing `auth.json` without opening it, prints a table (`loaded`, `not available`, or `run failed` with the exit code and last stderr line below the table) next to the 2026-12-17 results and the Codex version, and removes everything. It uses a little of your Codex plan and refuses to run without the variable. No command of the package runs it.
- **Two homes.** When `CODEX_HOME` or `CLAUDE_CONFIG_DIR` is set and the default `~/.codex` or `~/.claude` also exists, `where` warns. Only the variable's folder is looked at.
- **Not read.** Managed settings, the `--agents` flag and plugin agents. `list` and `status` say so once.
- **Unknown about Codex** (shown as `inferred`): a repository root without `.git`; subfolders of the personal folder; the order among nested project folders; trust set on a parent folder; Windows and macOS; Codex 0.178.0; which of two same-name files in one tree loads; whether a missing `name` or `description` hides a file. Also unknown: which of two same-name files in one Claude tree loads.
- **JSON.** The keys are `env`, `places` (each with `trust`, `null` outside a Codex project folder), `warnings` and `not_read`. In `list --json` an agent gets a `notes` list only when it has a note.

## Map your agents (`agentcellar scan`)
`agentcellar scan [ROOT ...] [--max-depth N] [--json]` prints, in this order: Roots, Global, Projects, Relations, Warnings, and the last line `not read: managed settings, --agents, plugins`. It writes nothing (not even the AgentCellar home), runs no program (no `git`) and registers nothing. A root that is missing or not a folder is `error: ...` and exit 2; everything else exits 0, with problems listed under Warnings (ADR 0017).

- **Roots.** Those you name; with none, the existing ones of `~/Projects`, `~/orca/workspaces`, `~/code`, `~/src`, `~/dev`, `~/work`, `~/repos`, else the current directory. The roots used are printed, resolved.
- **Walk.** A folder is found when it is named `agents` and its parent is `.claude` or `.codex`. Links are never followed. Skipped: `.git`, `node_modules`, `.venv`, `venv`, `__pycache__`, `dist`, `build`, `target`, `.cache`, `.npm`, `.cargo`, `.rustup`, `.local`. `--max-depth N` counts from the root (depth 0) to the `.claude` or `.codex` folder itself, so with `~/Projects` as the root, N=1 misses `repo/.claude` (depth 2) and N=2 finds it; the default 6 reaches repositories at depth 5. Depth 6 and 200,000 folders are `heuristic`; when either stops the walk, a warning says so. An unreadable folder, or one whose files cannot be read as agents, is a warning.
- **Global.** The user folders of the two tools: `~/.claude/agents` or `$CLAUDE_CONFIG_DIR/agents` (`inferred`), `~/.codex/agents` or `$CODEX_HOME/agents`. They are listed with their counts even when no root holds them. When a variable moves the user folder, the default folder is not listed: the tool does not look there. A user folder met in a walk is global, never a project.
- **Projects.** One row per repository: the canonical folder, the agent count per platform, and the number of other worktrees that hold agents. The project is the common git directory, read from `.git` (a folder in the main worktree; in a linked worktree a file with `gitdir:` and then the `commondir` file), `verified` by a test that makes a real worktree. A `.git` that is malformed, unreadable or a link gives a warning and a project without git, identified by its folder. `.git` is looked for from the folder with `.claude` or `.codex` up to the given root, not above it. The canonical copy is the main worktree's folder when it has agents; otherwise the first linked worktree by path, shown `(canonical inferred)`.
- **Relations** (`inferred`). The identity is platform plus `name`; two copies are equal when the file has the same SHA-256. Groups cover the canonical copies and the global ones only, so a worktree copy never inflates a group: one hash is `identical` (two or more copies) or `unique`, several hashes are `divergent` (each path is shown with a short hash). A worktree copy is compared with the canonical copy of its project: `worktree copy differs`, or `worktree only` when the name is absent there. The same name on the other platform is no relation.
- **JSON.** The keys are `roots`, `global`, `projects`, `relations` (`identical`, `divergent`, `worktree_divergent`, `worktree_only`), `warnings` and `not_read`. Output is sorted and has no timestamps.

## Guided setup
`agentcellar init [--yes] [--dry-run] [--roots PATH [PATH ...]] [--skip-scan] [--skip-sources] [--skip-mcp]` finds every agent folder under some roots, shows the map, and registers what you choose. The flow, with nothing written before step 4:

1. **Roots.** It shows the candidate roots that exist (`~/Projects`, `~/orca/workspaces`, `~/code`, `~/src`, `~/dev`, `~/work`, `~/repos`, else the current directory). Press Enter to accept, or type other folders (quote a path with spaces); a path that is not a folder is asked again. `--roots` gives them without a prompt; The current directory's git root is added to the candidates when no candidate covers it; drop it at the prompt. `--yes` and `--dry-run` use the candidates. `--roots` with `--skip-scan` or `--skip-sources` is ignored, with a warning.
2. **Map.** A read-only scan prints the same map as `agentcellar scan` (the table shows at most 50 projects, then `and N more`) and the elapsed time.
3. **Proposal.** The user folders and one folder per project (the canonical copy, never a worktree copy), numbered. Empty folders are not proposed; a registered folder is listed as `already registered`. A folder with a control character in its path is listed as not offered.
4. **Selection.** `all` (Enter), `global` (user folders only), `none`, or numbers such as `1 3 5`. Anything else is asked again. Then `Register these N folders? [y/N]` for that exact list; only `y` accepts.
5. **Registration.** The same action as `sources add`, then the MCP step below, which keeps its own `Proceed? [y/N]` prompt.
6. **Summary.** The undo commands, how many agents were registered in how many folders and projects, and what to run next (`agentcellar list`, `agentcellar ui`).

`--yes` registers every proposed folder under the roots, including repositories you did not look at. `--dry-run` prints the map and the plan for `all`, writes nothing and runs no program (the state of each tool is shown as not checked). `--skip-scan` keeps the older flow below (user folders, the current directory and its ancestors, each step confirmed one by one). `--skip-sources` skips the folders and the scan. The 50-project limit is `heuristic`. The rules are in [ADR 0017](decisions/0017-map-of-agents-scope-project-relation.md) D10 (Proposed). The bullets below describe the older flow and the tools step; the folder rules (counts, both kinds, control characters, trust warning) apply to the proposal too, except that a folder with both kinds is proposed with the platform of its tool folder.

- **Folders.** It looks at every place of the locations model (see `agentcellar where` below): the user folders, the project folders and, for Claude, the folders above the current directory up to the repository root. A Codex project folder with no repository is offered with `(inferred)`; when a Codex project folder is not trusted or its trust cannot be read, `init` prints the trust warning once and asks nothing more. A folder is offered when it holds agent files (Claude folders are counted with their subfolders), with the count of agents read and of files skipped, and the reason it is considered. One already registered is skipped. A folder with both kinds, or with a control character in its path, is listed as not offered, with the reason and the `agentcellar sources add` command to use. A project folder, labelled `(project, current directory)`, and a folder above it, labelled `(ancestor)`, can both come from a cloned repository, which is untrusted: read the path before you confirm. Registering is the same action as `sources add`.
- **Tools.** For `claude` and `codex` on the PATH it runs the tool's own `mcp list` (60 s limit) to see whether `agentcellar` is registered. If that command fails it says it cannot tell and still offers the step. The step shows the exact command, for example `claude mcp add --scope user agentcellar -- agentcellar serve` or `codex mcp add agentcellar -- agentcellar serve`, runs it only after you confirm, shows its output (cut to 1,000 characters, control characters shown as spaces) and never retries. AgentCellar never edits a tool's configuration file itself.
- **Temporary environments.** The registered command is `agentcellar serve`, so `agentcellar` on the PATH must be the program being run. If it is not (for example you ran `uvx --from git+... agentcellar init`), registering would break once that temporary environment is gone. `init` then warns, prints `uv tool install git+https://github.com/antoniorcjr0/agentcellar` to run first, and offers no registration.
- **Exit codes.** `--dry-run` prints the plan, changes nothing, exits 0. With nothing to do it prints `nothing to do` and exits 0. Without a terminal and without `--yes` it changes nothing and exits 1 with `run with --yes or in a terminal`. `--yes` is your permission on that command line: it runs every step, a failed step does not stop the others, and the exit code is 1 if any failed. Declining every step exits 0.
- **Undo.** The summary lists what changed and the command to undo each change: `agentcellar sources remove <path>`, `claude mcp remove agentcellar --scope user`, `codex mcp remove agentcellar`.
- **Limit.** The automated tests use fake `claude` and `codex` scripts that record their arguments. No test runs the real tools, so the real `mcp list` output format and the `mcp add` forms were never checked against the real tools. Only the `mcp` subcommand names and the `mcp remove` forms were read from their `--help` text; the `add` forms follow the project's own notes. Try it on your own machine with `--dry-run` first. The rules are in [ADR 0012](decisions/0012-guided-setup-init.md) (Proposed).

## The read-only web page
`agentcellar ui [--port N] [--no-open]` shows your agents on a page at `http://127.0.0.1:8765/` (`--port 0` picks a free port and prints the address) and opens your browser unless you pass `--no-open`. Ctrl+C stops it. Every request reads the sources and the cellar again, so a change made in a terminal appears when you reload.

- `/` lists the agents with platform badges, a shortened description, an `in cellar` mark a `source differs` mark and, when a name exists in more than one Claude folder, a `used by Claude Code` or `shadowed by <path>` mark (the agent page lists each copy's path with its mark). Counts, the registered sources and the files that were skipped sit on the page. The filters (platform, in cellar or not) and the search work without JavaScript, through the query string, for example `/?platform=codex&cellar=only&q=database`. The search is the one behind `agentcellar find`; its score only orders the candidates, and each result says which of your words matched and where (name, description or instructions), as whole words with accents folded and no stemming. An empty page names the command to run next.
- `/agent/<platform>/<name>` shows one agent: the full description, every setting found in the file, the instructions as plain text, the source and cellar paths and the SHA-256. For a cellared agent it lists the versions, newest first, each with a link to its text (`/agent/<platform>/<name>/v/<n>`) and to the changes since the previous version. A form compares any two versions. When the source copy differs from the cellar, both texts are shown side by side, with a link to the line-by-line comparison.
- `/agent/<platform>/<name>/diff?from=<A>&to=<B>` compares two texts on the server (`difflib`) as two aligned columns. `A` and `B` are version numbers, or `cellar` (the current cellar copy) and `source` (the source copy that differs). Each change carries a sign and a word (added, removed, changed), so colour is never the only cue. Identical texts say `No differences.`, texts that differ only in line endings say so, and each side is cut at 2,000 lines with a `Truncated` note. A bad value is 400 and an unknown version is 404.
- `/agent/<platform>/<name>/to/<other platform>` previews `agentcellar replicate --dry-run` for that agent: the steps, every field with what happens to it (carried, approximated, stored only or dropped) and why, the warnings, up to three similar agents on the target, and the files that would be written, or every reason it is blocked. It states `Preview only. Nothing was written.`, writes nothing (not even a plan file) and shows the exact command to copy into a terminal.
- `/status` shows what `agentcellar status` shows: each cellared agent with its latest version and the state of its source copy (`same`, `differs`, `missing` or `damaged`), the agents that are not in the cellar yet, and the agents that exist on one platform only, each with the `replicate` command to copy.
- `/map` is the map of your agents (ADR 0018). The header counts global agents, project agents, projects, identical groups and divergent groups. The **Global** band lists the Claude and Codex user folders side by side. Each project is a `<details>` block named after the folder of its canonical copy, with its counts, the number of other worktrees and its agents. Each agent has one badge, the first that applies: `identical to global`, `only here`, `identical in N projects`, `differs from <project or global>` (a link to the agent page, which lists every copy; `inferred`: the choice and order of the badges). **Candidates to make global** lists a platform and name with the same file in two or more projects and no global copy, with the `agentcellar promote <name>` command to copy; run it in a terminal; the page runs nothing (the switch is `PROMOTE_AVAILABLE` in `ui_map.py`). `?platform=claude|codex` and `?q=text` (a part of an agent or project name, at most 500 characters) filter the lists; the counts do not change. The page is built from the registered folders named `agents` inside a `.claude` or `.codex` folder, plus the two user folders; any other registered folder is counted as not on the map. It never walks the disk: a folder that is not registered does not appear (use `agentcellar scan` and `agentcellar init`). Git is read from the project folder only, never above it. The agent page `/agent/<platform>/<name>` has a **Scope** section: where the copies live (global or which project), whether each is the main copy or a worktree copy, and how it compares with the others.
- `/pairs` lists the agents that exist on one platform only, with the `agentcellar replicate` command to copy (the page runs nothing), and the copies recorded in the manifest.
- `/setup` shows the AgentCellar home and version, the registered sources with their counts and skipped files, the same places as `agentcellar where` (read from the folder the page was started in, with the `(inferred)` notes, the two-homes warnings and the not-read line), whether `claude` and `codex` are on the `PATH` (found or not; the page only looks them up), and the commands `agentcellar init --dry-run` and `agentcellar init` to copy. It does **not** check whether the MCP server is registered: that is only visible through `claude mcp list` or `codex mcp list`, which connect to the servers, and the page never runs another program.
- `/static/<name>` serves `style.css`, `logo-light.png`, `logo-dark.png` and `icon.png` from a fixed list of names. The page follows the system light or dark theme, and has a skip link, landmarks and a visible keyboard focus. Contrast is checked by a test: 4.5:1 for text and 3:1 for borders and large fills, in both themes.

**It only reads.** There is no edit, no create, no replicate and no button that writes (the forms only build a GET address), and any method other than GET and HEAD is refused. The page runs no program, makes no network request and loads no script, font or image from elsewhere. **Its limit:** it listens on `127.0.0.1` only (there is no option for another address), but there is **no authentication**: any program of your user on this machine can read it. Do not forward the port. Editing is not available. The choices are in [ADR 0011](decisions/0011-read-only-web-interface.md) and [ADR 0013](decisions/0013-web-interface-stage-a.md) (both Proposed); the Map page is in [ADR 0018](decisions/0018-web-map-page.md) (Proposed).

## Optional checks
Two tests are off by default. The corpus tests clone two public agent collections at pinned commits into a temporary directory (they need `git` and network access; AgentCellar itself makes no network calls). They check that every file parses or is reported, and that adopting every file into a temporary cellar is lossless. The performance test lists and finds among 500 generated agents. The Claude Code measurement (`scripts/measure_claude_use.py`) runs `claude -p` against the server on 16 fixed prompts, costs real money and is a smoke measurement, not a benchmark.
```bash
AGENTCELLAR_RUN_CORPUS=1 uv run pytest tests/test_corpus.py -s
AGENTCELLAR_RUN_CORPUS=1 uv run pytest tests/test_corpus.py -s -k adopt
AGENTCELLAR_RUN_CORPUS=1 uv run pytest tests/test_pairs.py -s
AGENTCELLAR_RUN_PERF=1 uv run pytest tests/test_performance.py -s
```
