"""What `agentcellar init` reads and runs: the folder scan, the tools on the PATH, subprocesses.

Never uses a shell: every command is an argument list (ADR 0012). The only file it writes is
`sources.json`, through `add_source`.
"""

import os
import shutil
import subprocess
import unicodedata
from pathlib import Path

from agentcellar.init_plan import (
    Findings,
    Folder,
    NotOffered,
    Outcome,
    Step,
    Tool,
    ToolState,
    both_kinds_reason,
    control_character_reason,
)
from agentcellar.models import Platform
from agentcellar.replicate import printable
from agentcellar.sources import (
    READERS,
    Source,
    SourceError,
    add_source,
    load_sources,
    scan_source,
)

TIMEOUT_SECONDS = 60  # `claude mcp list` may health-check the servers
OUTPUT_LIMIT = 1000
SERVER_NAME = "agentcellar"
SERVE = ("agentcellar", "serve")

# The one place that knows each tool's command line (checked with `--help` only, ADR 0012).
# `claude mcp remove` without --scope works too; --scope user keeps the undo exact.
MCP_FORMS: dict[str, dict[str, tuple[str, ...]]] = {
    "claude": {
        "list": ("claude", "mcp", "list"),
        "add": ("claude", "mcp", "add", "--scope", "user", SERVER_NAME, "--", *SERVE),
        "remove": ("claude", "mcp", "remove", SERVER_NAME, "--scope", "user"),
    },
    "codex": {
        "list": ("codex", "mcp", "list"),
        "add": ("codex", "mcp", "add", SERVER_NAME, "--", *SERVE),
        "remove": ("codex", "mcp", "remove", SERVER_NAME),
    },
}


def candidate_folders(user_home: Path, cwd: Path) -> list[tuple[Path, bool]]:
    """The four places init looks, in order, with whether each is under the current directory."""
    codex_home = os.environ.get("CODEX_HOME")
    codex = Path(codex_home) if codex_home else user_home / ".codex"
    return [
        (user_home / ".claude" / "agents", False),
        (codex / "agents", False),
        (cwd / ".claude" / "agents", True),
        (cwd / ".codex" / "agents", True),
    ]


def _kinds(folder: Path) -> set[Platform]:
    return {
        platform
        for platform, (suffix, _) in READERS.items()
        if any(p.suffix == suffix and p.is_file() for p in folder.iterdir())
    }


def find_folders(
    home: Path, user_home: Path, cwd: Path
) -> tuple[list[Folder], list[tuple[str, bool]], list[NotOffered]]:
    # `load_sources` creates the home, and a dry run must change nothing.
    registered = {s.path for s in load_sources(home)} if home.exists() else set()
    offered: list[Folder] = []
    already: list[tuple[str, bool]] = []
    refused: list[NotOffered] = []
    seen: set[Path] = set()
    for candidate, under_cwd in candidate_folders(user_home, cwd):
        try:
            folder = candidate.resolve()
            if folder in seen or not folder.is_dir():
                continue
            seen.add(folder)
            kinds = _kinds(folder)
        except OSError as exc:
            refused.append(NotOffered(str(candidate), f"cannot read the folder: {exc.strerror}"))
            continue
        path = str(folder)
        if not kinds:
            continue
        if path in registered:
            already.append((path, under_cwd))
        elif any(unicodedata.category(c) == "Cc" for c in path):
            refused.append(NotOffered(path, control_character_reason()))
        elif len(kinds) > 1:
            refused.append(NotOffered(path, both_kinds_reason(path)))
        else:
            (platform,) = kinds
            agents, skipped = scan_source(Source(path, platform))
            offered.append(Folder(path, platform, len(agents), len(skipped), under_cwd))
    return offered, already, refused


def run_tool(command: list[str]) -> tuple[int | None, str]:
    """Run one command. The code is None when it could not run or timed out."""
    try:
        done = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return None, f"no answer after {TIMEOUT_SECONDS} seconds"
    except OSError as exc:
        return None, f"cannot run it: {exc.strerror or exc}"
    text = printable((done.stdout + done.stderr).strip())
    return done.returncode, text[:OUTPUT_LIMIT]


def _registered(output: str) -> bool:
    return any(
        line.split()[0].rstrip(":") == SERVER_NAME for line in output.splitlines() if line.split()
    )


def find_tool(name: str) -> Tool:
    forms = MCP_FORMS[name]
    executable = shutil.which(name)
    state: ToolState = "unknown"
    detail = ""
    if executable is not None:
        code, output = run_tool([executable, *forms["list"][1:]])
        if code == 0:
            state = "registered" if _registered(output) else "not registered"
        else:
            detail = output or f"the list command exited with {code}"
    return Tool(name, executable, state, detail, forms["add"], forms["remove"])


def discover(
    home: Path,
    user_home: Path,
    cwd: Path,
    running: Path,
    skip_sources: bool = False,
    skip_mcp: bool = False,
) -> Findings:
    """Read-only: the folders, the tools and whether the program being run is the one on PATH."""
    folders: list[Folder] = []
    registered: list[tuple[str, bool]] = []
    refused: list[NotOffered] = []
    if not skip_sources:
        folders, registered, refused = find_folders(home, user_home, cwd)
    tools: list[Tool] = []
    on_path = shutil.which(SERVER_NAME)
    can_register = on_path is not None and Path(on_path).resolve() == running
    if not skip_mcp:
        tools = [find_tool(name) for name in MCP_FORMS]
    return Findings(
        tuple(folders),
        tuple(registered),
        tuple(refused),
        tuple(tools),
        can_register,
        skip_sources,
        skip_mcp,
    )


def execute(step: Step, home: Path) -> Outcome:
    """Run one confirmed step. A failure is reported, never raised."""
    if step.kind == "source":
        try:
            source = add_source(home, step.target, step.platform)
        except (SourceError, OSError) as exc:
            return Outcome(step, "failed", str(exc))
        return Outcome(step, "done", f"added {source.platform} source {source.path}")
    code, output = run_tool([step.executable, *step.command[1:]])
    if code == 0:
        return Outcome(step, "done", output)
    return Outcome(step, "failed", output or f"exit code {code}")
