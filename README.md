<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/logo-dark.png">
  <img src="assets/logo-light.png" alt="AgentCellar" width="300">
</picture>

**A local-first library for your Claude Code and Codex subagents.**
Find the agent you already wrote, keep every version of it, and carry it to the other tool, only when you say so.

[![CI](https://github.com/antoniorcjr0/agentcellar/actions/workflows/ci.yml/badge.svg)](https://github.com/antoniorcjr0/agentcellar/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)
![Status: proof of concept](https://img.shields.io/badge/status-proof%20of%20concept-orange.svg)

[Quick start](#quick-start) · [What you get](#what-you-get) · [Safe by design](#safe-by-design) · [Roadmap](#status-and-roadmap) · [Reference](docs/reference.md)

</div>

---

## Why

If you use both Claude Code and Codex, your subagents end up scattered: Markdown files with YAML in one tool, TOML files in the other, per-project copies, and no memory of what changed. You write a good agent once and cannot find it a month later, or you copy it by hand and silently lose settings on the way.

AgentCellar keeps them in one place you control, with plain files, no database, no API key and no language model inside it. It runs entirely on your machine.

## What you get

| | | Command |
|---|---|---|
| **See** | List the agents of both tools from the folders you register | `agentcellar list` |
| **Find** | Ask "do I have an agent for this task?", in English or Portuguese | `agentcellar find "review a pull request"` |
| **Keep** | Copy an agent into your own folder with numbered, restorable versions | `agentcellar adopt`, `history`, `restore` |
| **Carry** | Translate an agent to the other tool, showing exactly what is carried and what is lost | `agentcellar replicate <name> --to codex` |
| **Ask from your assistant** | An MCP server so Claude Code or Codex can look up and fetch agents | `agentcellar serve` |
| **Map** | Find every agent on the machine, global versus project-only, with worktree copies grouped | `agentcellar scan`, `agentcellar init` |
| **Share** | Copy a project agent into your user folder so every project sees it | `agentcellar promote <name>` |
| **Check** | Structure rules for your agents, with a level per agent and no score | `agentcellar check` |
| **Measure** | Does the tool pick the right agent (L2), and does the agent do its task (L3), with your plan quota only on your say-so | `agentcellar eval routing`, `eval run` |
| **Look** | A read-only web page: agents grouped by scope (global, in a project, cellar only), versions and diffs, a preview of each translation, status and setup | `agentcellar ui` |

## How it fits together

```mermaid
flowchart LR
    C["Claude Code agents<br/>~/.claude/agents"] -- "read only" --> A(("AgentCellar"))
    X["Codex agents<br/>~/.codex/agents"] -- "read only" --> A
    A --> F["list and find"]
    A --> V["Your cellar<br/>versions and hashes<br/>~/.agentcellar"]
    A --> M["MCP server"]
    A --> U["Read-only web page<br/>127.0.0.1"]
    A -. "plan, confirm, write" .-> C
    A -. "plan, confirm, write" .-> X
```

## Quick start

AgentCellar is not on PyPI yet. Install it straight from GitHub with [`uv`](https://docs.astral.sh/uv/) and Python 3.11 or newer, with no clone:

```bash
uv tool install git+https://github.com/antoniorcjr0/agentcellar
```

To try it once without installing anything, run any command through `uvx`:

```bash
uvx --from git+https://github.com/antoniorcjr0/agentcellar agentcellar --version
```

To work on the code instead, clone the repository and run `uv sync` (see [Contributing](#contributing)).

Then run the guided first run. It walks through `where`, `scan`, `init`, a `check` summary and an offer to open the web page, explains each step in plain English and asks before each one. Nothing is written without your `y`, and it never touches the configuration of Claude Code or Codex. `agentcellar` with no arguments also tells you about it.

```bash
agentcellar start
```

If you prefer to run the setup step alone, run the guided setup. It finds every agent folder under your project roots, shows the map, and registers the folders you choose after you confirm the exact list. `--dry-run` prints the map and the plan and changes nothing:

```bash
agentcellar init
```

```text
Folders to scan for agents (read only):
  ~/Projects
Press Enter to accept, or type other folders (quote a path with spaces):
...
Proposed folders (nothing is registered until you confirm)
  1. Claude Code ~/.claude/agents (user): 2 agents
  2. Claude Code ~/Projects/app/.claude/agents (project ~/Projects/app): 4 agents
Register which folders? [all, global, none, or numbers such as 1 3 5; Enter = all]: all
Register these 2 folders? [y/N] y
...
Changed
  registered ~/.claude/agents
  registered ~/Projects/app/.claude/agents
To undo: agentcellar sources remove <folder>
...
Registered 6 agents in 2 folders (1 project).
Next: agentcellar list, agentcellar ui
```

Use `--roots PATH ...` to name the folders, `--yes` to accept the defaults, `--skip-scan` for the older flow. Run it again any time: it does nothing twice and says `nothing to do`. Registering a folder never changes the folder. The tool registration is the tool's own `mcp add` command, run only after you confirm it, and the summary prints the commands to undo each change. Details and limits are in [the reference](docs/reference.md#guided-setup).

Or do the same by hand:

```bash
agentcellar sources add ~/.claude/agents
agentcellar list
agentcellar find "turn my notes into a LinkedIn post"
```

Search matches words in English. Portuguese or other languages need agents whose text is in that language: the tool does no translation. When no agent fits, `find` says so instead of listing weak matches.

Keep an agent and see its history:

```bash
agentcellar adopt cv-analyzer
agentcellar history cv-analyzer
agentcellar status
```

Preview a translation. `--dry-run` prints the plan and writes nothing:

```bash
agentcellar replicate cv-analyzer --to codex --dry-run
```

Make a project agent available everywhere. `promote` copies it, unchanged, into your user folder (`~/.claude/agents` or `$CLAUDE_CONFIG_DIR/agents`; `~/.codex/agents` or `$CODEX_HOME/agents`) after you confirm a plan. The project copy stays; a Claude project agent still wins over the user copy inside its own project:

```bash
agentcellar promote cv-analyzer --dry-run
agentcellar promote cv-analyzer --yes
```

Browse it in a page on your machine:

```bash
agentcellar ui
```

<p align="center"><img src="docs/images/agents-by-scope.jpg" alt="The Agents page: agents available everywhere first, then one block per project" width="820"></p>
<p align="center"><sub>The Agents page groups what is available everywhere (global) apart from what lives only in a project. Demo agents.</sub></p>

<p align="center"><img src="docs/images/web-page.png" alt="The AgentCellar web page: a task search with the words that matched" width="820"></p>

The page is read-only and adds a few views that the terminal shows as text: why a search result matched, a **translation preview** (what would be carried, approximated or lost, with nothing written), a **difference between versions**, a **status** page and a **setup** page.

<p align="center">
  <img src="docs/images/web-preview.png" alt="Translation preview of an agent to Codex" width="49%">
  <img src="docs/images/web-diff.png" alt="Difference between two versions of an agent" width="49%">
</p>
<p align="center"><sub>The translation preview and a version diff, shown with sample agents.</sub></p>

To try everything without touching your real setup, run it against a copy of your agents and a throwaway home:

```bash
cp -r ~/.claude/agents /tmp/my-agents
export AGENTCELLAR_HOME=/tmp/av-home
agentcellar sources add /tmp/my-agents
```

## Where AgentCellar looks

Only your user folders and the project folder where you run the command are searched. For any other folder, use `agentcellar sources add <folder>`. To see what exists elsewhere on the machine first, use `agentcellar scan` (below).

Both tools can keep agents in several places. `agentcellar where` lists every one for this machine and this directory: why it is considered (`user`, `project`, `ancestor` or `env override`), whether it exists, how many agents it holds, and whether it is a registered source. It reads only, and `--json` prints the same.

- **Claude Code:** `~/.claude/agents` (or `$CLAUDE_CONFIG_DIR/agents`, which is inferred), and `.claude/agents` from the current directory up to the repository root. Folders are read with their subfolders. When the same name sits in more than one place, `list`, `status` and the web page mark the copy Claude Code would use and the others `shadowed by <path>`.
- **Codex:** `~/.codex/agents` (or `$CODEX_HOME/agents`) and `.codex/agents` from the current directory up to the repository root. Folders are read with their subfolders, the project copy wins over the personal one, and the agent's identity is its `name`. These rules were checked against the real Codex 0.171.0 on 2026-12-17 and are shown as `verified (Codex 0.171.0, 2026-12-17)`.
- **Codex trust:** Codex ignores a project's `.codex/agents` until the project is trusted, and says nothing about it in the agent list. `where`, `list`, `replicate` and `init` read `projects.<path>.trust_level` in `$CODEX_HOME/config.toml` (nothing else from it, read only) and warn when the project is `not trusted` or `unknown`. To trust it, run `codex` in the project and accept the prompt, or run `codex exec --trust`. AgentCellar never changes the Codex configuration.
- **Codex hides a file without `developer_instructions`** with no message; `list`, `where` and the web page report it as skipped.
- **Still unknown (shown as `inferred`):** a repository root without `.git`; subfolders of the personal folder; the order among nested project folders; trust set on a parent folder (shown as `not trusted`); Windows and macOS; Codex 0.178.0; which of two same-name files in one tree loads; whether a missing `name` or `description` hides a file.
- **Not read:** managed settings, the `--agents` flag and plugin agents.
- **Two homes:** `where` warns when `CODEX_HOME` or `CLAUDE_CONFIG_DIR` is set and the default folder also exists.

See [ADR 0014](docs/decisions/0014-where-the-tools-look-for-agents.md), [ADR 0015](docs/decisions/0015-codex-rules-verified-and-trust.md) (both Proposed) and [the reference](docs/reference.md).

## Map your agents

Most agents live in project folders, and each git worktree of a repository holds its own copy. `agentcellar scan [ROOT ...] [--max-depth N] [--json]` walks the folders you name (by default `~/Projects`, `~/orca/workspaces`, `~/code`, `~/src`, `~/dev`, `~/work` and `~/repos` when they exist, else the current directory) and prints a map: your user folders (`global`), one row per repository with its worktrees grouped (`project`), and the agents that are `identical` or `divergent` between places. It reads only: it writes nothing, not even the AgentCellar home, and runs no program (git is understood from its files). It never follows a link, skips folders such as `node_modules`, and says when it stopped early. Not read: managed settings, `--agents` and plugins. Depth 6 and 200,000 folders are our own limits (`heuristic`); `CLAUDE_CONFIG_DIR` as the user folder is `inferred`. See [ADR 0017](docs/decisions/0017-map-of-agents-scope-project-relation.md) (Proposed) and [the reference](docs/reference.md#map-your-agents-agentcellar-scan).

### The Map page

`agentcellar ui` also serves the map at `/map` (the **Map** link in the navigation), read only. A **Global** band shows your Claude and Codex user agents side by side. Each project is a block with its agents and one badge each: `only here`, `identical to global`, `identical in N projects` or `differs from <project>`. A last section lists the agents that are identical in two or more projects and not global, with the `agentcellar promote <name>` command to copy; run it in a terminal (the page runs nothing; the switch is `PROMOTE_AVAILABLE` in `ui_map.py`). The page is built from your registered folders and your user folders, and it never walks the disk, so a folder that is not registered does not appear: run `agentcellar scan` to see it and `agentcellar init` to register it. Filter by platform and by text with the form at the top; no JavaScript is used. The agent page also says where each copy lives.

<p align="center"><img src="docs/images/map.jpg" alt="The Map page: global agents side by side, then one block per project" width="820"></p> See [ADR 0018](docs/decisions/0018-web-map-page.md) (Proposed).

## Check the quality of your agents

`agentcellar check [<name>] [--platform P] [--json] [--report FILE]` looks at the structure of your registered agents: a description that is too short or never says when to use the agent, a Claude agent that inherits every tool, two agents that may compete for the same tasks, copies that differ between projects, a Codex file that Codex hides. Each finding has a rule id, `warn` or `info`, the evidence, a suggestion and how sure we are (`verified` with source and date, `inferred`, or `heuristic` for a threshold of ours). Each agent gets a level: `L0` loads in its tool, `L1` also has no `warn` finding. It reads only, uses no model and no network, and gives no score. **It checks structure, not whether the agent works well; that needs running it, which a later release will do**, and `L4 and above are not measured by this version`. Level `L2` (the right agent is chosen) comes from a stored routing result, and `L3` (the agent does its task well) from a stored task result, see below. `--report FILE` saves the same text to a new file and never overwrites one. See [ADR 0020](docs/decisions/0020-quality-check.md) (Proposed) and [the reference](docs/reference.md#check-the-quality-of-your-agents-agentcellar-check).

## Measure whether the right agent is chosen

`agentcellar eval routing <set> --offline` asks the search behind `find` which agent fits each prompt of a routing set (a YAML list of `{prompt, expect}`, where `expect` is an agent name or `none`) and prints top-1, top-3, the correct "no match" rate and the prompts it got wrong. It uses no model, costs nothing, writes nothing and runs no program. `--live claude` or `--live codex` runs your own tool on the same prompts, one process per prompt, with copies of your agents that keep only the name and description, so it measures the description and never runs the real agent. It needs `AGENTCELLAR_RUN_LIVE=1`, shows a plan (runs, model, caps, the limitation) and waits for `y` (or `--yes`, which does not replace the variable). A live run uses your plan quota: the caps are 40 prompts on Claude Code with `haiku` and 30 on Codex with low reasoning effort. The result is stored per agent file in `evals/` under the AgentCellar home, and `agentcellar check` shows an L2 line: `reached` (recall of at least 0.8 and no false positive, with at least 5 prompts of each kind, a `heuristic`), `not reached`, `too small to rate`, `stale` (the file changed since the run) or `not measured`. The prompts in `tests/fixtures/routing/` are generic examples. See [ADR 0021](docs/decisions/0021-routing-eval.md) (Proposed) and [the reference](docs/reference.md#measure-routing-agentcellar-eval-routing).

## Measure whether the agent does its task well

`agentcellar eval init <agent>` writes a commented `tasks.yml` for an agent into `evals/` under the AgentCellar home, and never overwrites one. A task has an `id`, a `prompt`, a `workspace` (a folder next to the file, copied fresh for each trial) and deterministic graders: `output_contains`, `output_matches`, `file_exists`, `file_contains`, `file_matches` and `command_exits_zero`. There is no model judge; a task may carry a `rubric` for a human, which is stored and shown but never scored. `agentcellar eval run <agent> --tool claude|codex [--trials K] [--tasks id,id] [--allow-commands] [--allow-tools] [--yes]` runs the **real agent file** on those tasks, K trials each (3 by default), in a temporary workspace in a temporary folder (for Codex also a Codex home under the user cache folder, `~/.cache/agentcellar` by default), all removed at the end. It needs `AGENTCELLAR_RUN_LIVE=1`, prints a plan (tasks x trials, model, caps of 300 s per run and 60 runs, the tools, the grader commands, a reminder that it uses your plan quota) and waits for `y`. By default the agent can only read (`Read, Grep, Glob` on Claude Code, a read-only sandbox on Codex); `--allow-tools` gives it the tools its file declares, and a tool that is allowed can run any action it is able to. A grader command runs only with `--allow-commands`, as an argument list with no shell. The report gives, per task, `c` of `n` trials passed, the pass rate, `pass@k` (some trial passed) and `pass^k` (all passed, for information). The result is stored as `tasks-<date>.json` beside the routing results, and `agentcellar check` shows an L3 line: `reached` (at least 5 scored tasks, K of at least 3 and a mean pass rate of at least 0.8, a `heuristic`, with the agent at L1 or L2, and at L2 if it has a routing result), `not reached`, `too small to rate`, `needs L1`, `needs L2` or `stale` (the agent file changed since the run). The demo in `tests/fixtures/tasks/` is generic. See [ADR 0022](docs/decisions/0022-task-eval.md) (Proposed) and [the reference](docs/reference.md#measure-tasks-agentcellar-eval-init-and-eval-run).

## See the quality of your agents on the web page

`agentcellar ui` also serves **Quality** (`/quality`), read only. It shows the level of every agent (L0 to L5 as a ladder, with the reason an agent did not reach the next level), the findings of `check`, and the stored routing (L2) and task (L3) results with their date, tool, model and number of prompts or trials. A result for an older version of the agent file is marked **stale** and the level it supported is not claimed. There is no score. The page never runs a check or an evaluation: where something is missing it shows the command to copy (`agentcellar check <name>`, `agentcellar eval routing`, `agentcellar eval run`) and says that the last two use plan quota. The agent list has a Level column and the Map page a level badge per agent. `/quality/about` explains the six levels, the claim statuses and the sources, which were read from search excerpts and must be checked against the originals. When no test was ever run, the page says so and shows how to run one. See [ADR 0023](docs/decisions/0023-web-quality.md) (Proposed).

<p align="center"><img src="docs/images/quality.jpg" alt="The Quality page: agents by level, with no L2 or L3 result yet" width="820"></p>

## Use it from Claude Code or Codex

`agentcellar serve` is an MCP server on stdio. Three tools only read (`find_agent`, `get_agent`, `list_agents`). Two plan and apply a replication, and the apply step is meant to run only after you saw the plan. See [the reference](docs/reference.md#mcp-server) for the exact limits of that safeguard.

```bash
claude mcp add --scope user agentcellar -- agentcellar serve
codex mcp add agentcellar -- agentcellar serve
```

## Safe by design

- **Your tools' folders are never edited.** AgentCellar reads the folders you register. The only writes outside its own home are `replicate` and `promote`, and only after it shows a plan and you type `y`.
- **Nothing it did not create is overwritten or deleted.** A target file that already exists, or that you edited after AgentCellar wrote it, blocks the plan.
- **Nothing is lost silently.** Every field of the source appears in the plan as *carried*, *approximated*, *stored only* or *dropped*. The original file is kept byte for byte in the cellar.
- **Every change is a version.** Edits to a cellar file are detected by SHA-256 and recorded. Restoring never deletes older versions.
- **Local only.** No network calls, no telemetry, no API key. The web page listens on `127.0.0.1`, has no write route and runs no other program.
- **Crash-safe writes.** Atomic replace with a lock, so two sessions cannot corrupt the history.

## What has been verified

| Checked | How |
|---|---|
| Reads 172 of 172 Claude and 179 of 179 Codex agent files of two public collections | Opt-in corpus test at pinned commits |
| Adopting every one of those files is byte-for-byte lossless | Same corpus test |
| Tests, lint and type checks pass on Linux, Python 3.11 and 3.14 | GitHub Actions |
| `find` and `list` over 500 agents answer in well under a second | Opt-in performance test |
| A generated Codex file loads and runs; the Codex rules in the section above | One run of the real Codex 0.171.0 on Linux, 2026-12-17, one run per case. Repeat it with the opt-in `scripts/verify_codex.py` |

Not verified yet: Windows and macOS, Codex versions other than 0.171.0, and the MCP server with a real Codex session. Translation rules marked `inferred` in the code are reported but never generated.

## Status and roadmap

AgentCellar is a **proof of concept** for trying how agents are found, kept and reused. Expect rough edges and changes.

- **Done:** list, find, cellar with versions, translation and replication, MCP server, read-only web page, a map of every agent (global versus project), `promote`, structural checks, routing (L2) and task (L3) measurements you run yourself, and the Agents, Map and Quality pages.
- **Next:** try the measurements on more real agents, tune the heuristics (they are marked `heuristic`), and a first published release.
- **Later:** editing and creating agents in the web page, actions that run from the page, skills, other tools, Windows and macOS checks.

## Documentation

| | |
|---|---|
| [Command reference](docs/reference.md) | Every command, output format and rule |
| [Architecture](docs/ARCHITECTURE.md) | Layers and the invariants that must not break |
| [Decisions](docs/decisions/README.md) | Why things are the way they are (ADRs) |
| [Contributing](CONTRIBUTING.md) | Rules and workflow, including for agentic development |

## Contributing

The repository is set up for human and agent contributors: read [`CONTRIBUTING.md`](CONTRIBUTING.md) and [`AGENTS.md`](AGENTS.md) first. Rules are enforced by tests, so `uv run pytest` tells you if something is off.

```bash
uv sync
uv run pytest
uv run ruff check .
uv run mypy src
```

## License

[MIT](LICENSE)
