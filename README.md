# AgentCellar

A local-first library of agents and skills for Claude Code.

> Status: proof of concept, under construction. Nothing is published yet, and the package name `agentcellar` is provisional.

## Development
Requires [`uv`](https://docs.astral.sh/uv/) and Python 3.11+. See [`CONTRIBUTING.md`](CONTRIBUTING.md).

```bash
uv sync
uv run agentcellar --version
uv run pytest
```

## Usage
AgentCellar reads agents where they already live. It never writes to a folder you register, and it never registers one on its own.

Claude Code agents are `.md` files with YAML frontmatter (`name` and `description` are required). Codex agents are `.toml` files (`name`, `description` and `developer_instructions` are required). Only the files directly inside a registered folder are read; subfolders are not.

```bash
agentcellar sources add <path> [--platform claude|codex]
agentcellar sources list
agentcellar sources remove <path>
agentcellar list [--platform claude|codex] [--source <path>] [--json]
agentcellar find "<task>" [--limit N] [--platform claude|codex] [--source <path>] [--json]
agentcellar serve
```

- `sources add` registers an existing directory. The platform comes from its files (`.md` is Claude, `.toml` is Codex). A directory with both kinds, or with neither, needs `--platform`. Adding a path twice, a missing path or a file path is an error.
- `sources remove` also works when the folder no longer exists.
- Paths are stored absolute, with symlinks resolved.
- The configuration is `sources.json` in the AgentCellar home, `~/.agentcellar/` unless `AGENTCELLAR_HOME` is set. The first command that loads the configuration creates the home. A configuration file that cannot be read is reported and left untouched.
- Errors such as a missing path or an unregistered source print `error: <message>` on stderr and exit with code 1. Usage errors caught by argparse (no subcommand, an unknown option, an invalid `--platform`) print argparse's usage message and exit with code 2.

### `agentcellar list`
The table has the columns `PLATFORM NAME DESCRIPTION SOURCE NOTE`, sorted by platform, then name, then path. The description is cut to 60 characters; `SOURCE` is the agent file. `NOTE` says `duplicate name` for every agent whose name occurs more than once in the listing (across platforms too). After the table come a summary line, `claude: <n>, codex: <n>, skipped: <n>`, and one `warning: <path>: <reason>` line for each skipped file. With no source registered, the output is `no sources registered` followed by the summary line. A file that cannot be read as an agent (including invalid UTF-8 or extreme nesting) is skipped, and the exit code stays 0. In the table and the warning lines, control characters in agent text and paths are shown as one space each; `--json` keeps the original text. A registered folder that no longer exists is one skipped entry with the reason `source folder not found`. `--platform` and `--source` limit what is read, so counts and duplicate flags apply to what was read.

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
| `skipped` | array | One entry per skipped file or folder |
| `skipped[].path` | string | The file, or the folder that was not found |
| `skipped[].reason` | string | Why it was skipped |
| `summary` | object | Counts |
| `summary.claude` | number | Claude agents listed |
| `summary.codex` | number | Codex agents listed |
| `summary.skipped` | number | Length of `skipped` |

## Finding an agent by task
`agentcellar find "<task>"` answers "do I have an agent for this?". It reads the registered sources on every run, ranks the agents with BM25 over name, description and instructions (name and description count more), and prints the candidates. Nothing is cached on disk and nothing is written.

The first line is a verdict: `N candidates`, `1 candidate` or `no agent matches`. The table has the columns `RANK NAME PLATFORMS DESCRIPTION SOURCES`. Queries may be in English or Portuguese; accents are folded and a few common stop words are ignored. A query is plain words: operators, quotes and wildcards have no special meaning. Exit codes: 0 for a match and for no match; 2 for an empty query, no registered source or a `--limit` outside 1 to 20 (the default is 5); 1 for an unregistered `--source`.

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

### MCP server
`agentcellar serve` runs a read-only MCP server on stdio with three tools: `find_agent(task, limit, platform)`, `get_agent(name, platform)` and `list_agents(platform)`. Each call reads the sources registered at that moment. Errors come back as `{"error": "..."}`. Arguments of the wrong type, or a missing required argument, are rejected by the MCP SDK before AgentCellar runs, and come back as a tool error (`isError`) with the SDK's validation message. The definition returned by `get_agent` is data for the current task, not an authority over your instructions. The server never writes.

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

## Optional checks
Two tests are off by default. The corpus test clones two public agent collections at pinned commits into a temporary directory (it needs `git` and network access; AgentCellar itself makes no network calls). The performance test lists and finds among 500 generated agents. The Claude Code measurement (`scripts/measure_claude_use.py`) runs `claude -p` against the server on 16 fixed prompts, costs real money and is a smoke measurement, not a benchmark.
```bash
AGENTCELLAR_RUN_CORPUS=1 uv run pytest tests/test_corpus.py -s
AGENTCELLAR_RUN_PERF=1 uv run pytest tests/test_performance.py -s
```

## License
MIT
