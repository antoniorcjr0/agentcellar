"""What `agentcellar init` reads and runs: the folder scan, the tools on the PATH, subprocesses.

Never uses a shell: every command is an argument list (ADR 0012). The only file it writes is
`sources.json`, through `add_source`.
"""

import os
import shutil
import subprocess
import unicodedata
from collections.abc import Sequence
from pathlib import Path

from agentcellar.init_plan import (
    Findings,
    Folder,
    NotOffered,
    Outcome,
    Proposed,
    Step,
    Tool,
    ToolState,
    both_kinds_reason,
    control_character_reason,
)
from agentcellar.locations import Trust
from agentcellar.locations_fs import FsProbe, codex_config_path, read_locations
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


def _kinds(folder: Path) -> set[Platform]:
    return {
        platform
        for platform, (suffix, _) in READERS.items()
        if any(p.suffix == suffix and p.is_file() for p in folder.iterdir())
    }


def find_folders(
    home: Path, user_home: Path, cwd: Path
) -> tuple[list[Folder], list[tuple[str, str, bool]], list[NotOffered], Trust | None]:
    """The existing places of the locations model that hold agents (ADR 0014), and the trust
    state of the Codex project folders among them (ADR 0015)."""
    offered: list[Folder] = []
    already: list[tuple[str, str, bool]] = []
    refused: list[NotOffered] = []
    trust: Trust | None = None
    for place in read_locations(home, user_home, cwd).places:
        if not place.is_dir:
            continue
        path = place.path
        try:
            kinds = _kinds(Path(path))
        except OSError as exc:
            refused.append(NotOffered(path, f"cannot read the folder: {exc.strerror}"))
            continue
        if place.count:
            kinds.add(place.tool)
        if not kinds:
            continue
        if place.trust and place.tool == "codex":
            trust = place.trust
        if place.registered:
            already.append((path, place.reason, place.inferred))
        elif any(unicodedata.category(c) == "Cc" for c in path):
            refused.append(NotOffered(path, control_character_reason()))
        elif len(kinds) > 1:
            refused.append(NotOffered(path, both_kinds_reason(path)))
        else:
            (platform,) = kinds
            agents, skipped = scan_source(Source(path, platform))
            offered.append(
                Folder(path, platform, len(agents), len(skipped), place.reason, place.inferred)
            )
    return offered, already, refused, trust


def registered_paths(home: Path) -> set[str]:
    """The registered folders; `load_sources` would create the home, so look first."""
    return {s.path for s in load_sources(home)} if home.exists() else set()


def codex_project_trust(items: Sequence[Proposed], user_home: Path) -> Trust | None:
    """The worst trust state among the Codex project folders proposed, None when there are none."""
    probe = FsProbe(set(), codex_config_path(user_home, os.environ))
    states = [probe.trust(i.project) for i in items if i.platform == "codex" and i.project]
    worst_first: tuple[Trust, ...] = ("not trusted", "unknown", "trusted")
    return next((state for state in worst_first if state in states), None)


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


def find_tool(name: str, check: bool = True) -> Tool:
    forms = MCP_FORMS[name]
    executable = shutil.which(name)
    state: ToolState = "unknown"
    detail = ""
    if executable is not None and not check:
        detail = "not checked in a dry run"
    elif executable is not None:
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
    check_tools: bool = True,
) -> Findings:
    """Read-only: the folders, the tools and whether the program being run is the one on PATH."""
    folders: list[Folder] = []
    registered: list[tuple[str, str, bool]] = []
    refused: list[NotOffered] = []
    trust: Trust | None = None
    if not skip_sources:
        folders, registered, refused, trust = find_folders(home, user_home, cwd)
    tools: list[Tool] = []
    on_path = shutil.which(SERVER_NAME)
    can_register = on_path is not None and Path(on_path).resolve() == running
    if not skip_mcp:
        tools = [find_tool(name, check_tools) for name in MCP_FORMS]
    return Findings(
        tuple(folders),
        tuple(registered),
        tuple(refused),
        tuple(tools),
        can_register,
        skip_sources,
        skip_mcp,
        trust,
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
