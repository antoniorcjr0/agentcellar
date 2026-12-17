# 0014 — Where the tools look for agents

- **Status:** Proposed (2026-12-17). Amends [0012](0012-guided-setup-init.md) D2 (four fixed paths, top-level files only); relies on [0004](0004-agents-as-files-from-sources.md) (sources are read-only, none is added unasked), [0007](0007-writing-into-other-tools-folders.md) (nothing is written by this decision) and [0013](0013-web-interface-stage-a.md) (the page runs no program).
- **Context:** Both tools keep agents in several places and AgentCellar knew four. Read from the official Claude Code pages on 2026-12-17: project agents are found by walking up from the working directory to the repository root; `.claude/agents/` and `~/.claude/agents/` are scanned recursively; two files with the same `name` in one tree load only one; a project agent beats a user agent and the nearest project folder beats a farther one; `CLAUDE_CONFIG_DIR` overrides the configuration directory (that the user agents then sit under `$CLAUDE_CONFIG_DIR/agents` is inferred, not stated). From the Codex page: `~/.codex/agents/` and `.codex/agents/`, and state under `CODEX_HOME`. Not stated for Codex: whether it walks up to a repository root, scans subfolders, or which copy wins.
- **Decision:**
  - **D1 One model, in the core.** `locations.py` holds the rules as path arithmetic. It reads the disk only through a `Probe` (`kind`, `count`, `registered`, plus `resolve`, which dedupes symlinked paths). `locations_fs.py` is the edge that implements the probe on the real filesystem. `init`, `where` and the web page use the same function.
  - **D2 Places.** Each place has a tool, a resolved path, a reason (`user`, `project`, `ancestor`, `env override`), `inferred`, whether it exists, whether it is a folder, an agent count, whether it is a registered source, and warnings. Claude: the user folder, then `.claude/agents` from the current directory up to the repository root. Codex: the user folder, `.codex/agents` in the current directory, then `.codex/agents` above it up to the root.
  - **D3 Environment variables.** `CLAUDE_CONFIG_DIR` and `CODEX_HOME` count when set and not empty, and then the place has the reason `env override`. The default home, if it also exists, is only a warning ("two homes"), never a place.
  - **D4 Repository root.** The nearest ancestor (current directory included) that holds `.git`, file or folder. With none, the current directory only. The walk never goes above it. `.git` is only tested for existence, never read.
  - **D5 Inferred.** Codex folders above the current directory, and `$CLAUDE_CONFIG_DIR/agents`, are `inferred`. They are shown with `(inferred)` and never as certain.
  - **D6 Claude folders are read recursively** (amends 0012 D2), to a depth of 32. A symlinked folder or file is followed only when its target is inside the folder being scanned; a loop, a link that leaves the folder and a subtree that is too deep are reported as skipped with the reason, never as an error. Codex folders stay top level only: the Codex page does not say, so this is `inferred`.
  - **D7 Same name.** In one Claude tree both files are reported with the warning `Claude Code loads only one` (which one loads is not stated). Across Claude folders the copy nearest the working directory wins, then the user folder; the others are `shadowed by <path>`. Only folders of the model for the current directory take part; a registered folder outside it is neither winner nor shadowed. The same name on both platforms is no conflict. For Codex no winner is claimed: `duplicate name`, and "precedence is not documented (inferred)".
  - **D8 Not read.** Managed settings, the `--agents` flag and plugin agents are not read, and the tools say so once per run.
  - **D9 Read-only.** `where`, the model and the page write nothing and run no program. `init` still asks before each step (0012, I28).
- **Open questions (Codex, to be answered by a real Codex run, not by this decision):**
  1. Does Codex read `.codex/agents` in folders above the working directory?
  2. Does Codex read subfolders of an `agents` folder?
  3. Which copy wins when a project and a personal agent share a name?
  Until then each rule built on them stays `inferred`. Also open: which of two same-name files in one Claude tree loads.
- **Alternatives:**
  - Keep the four fixed paths (rejected: it misses agents and guesses the Codex home).
  - Name a Codex winner by analogy with Claude (rejected: not documented).
  - Treat a registered folder outside the model as ranked after the user folder (rejected for now: nothing says Claude Code loads it at all).
  - Recursion for Codex too (rejected until a real Codex answers open question 2).
- **Consequences:**
  - Two new modules, `locations.py` (core) and `locations_fs.py` (edge), in the layering test and `docs/ARCHITECTURE.md`. No new invariant: I4, I5, I18, I21, I24, I25, I27 and I28 already cover it.
  - The depth limit of 32 is this decision's choice, not the tool's.
  - `list`, `status` and the web page read the model on each run; no cache.
  - `init` may now offer a Claude folder above the current directory and an inferred Codex ancestor. Each is a separate confirmed step.
