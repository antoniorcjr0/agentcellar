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

## Optional checks
Two tests are off by default. The corpus test clones two public agent collections at pinned commits into a temporary directory (it needs `git` and network access; AgentCellar itself makes no network calls). The performance test lists 500 generated agents.
```bash
AGENTCELLAR_RUN_CORPUS=1 uv run pytest tests/test_corpus.py -s
AGENTCELLAR_RUN_PERF=1 uv run pytest tests/test_performance.py -s
```

## License
MIT
