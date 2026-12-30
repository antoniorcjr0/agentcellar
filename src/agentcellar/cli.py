"""Command line entry point. Thin: parses arguments, calls the core and the sources, prints."""

import argparse
import hashlib
import json
import os
import secrets
import shlex
import sys
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path, PurePath
from typing import Any, cast

from agentcellar import __version__
from agentcellar.agent_map import (
    found_text,
    scan_data,
    scan_summary,
    scan_text,
    shown,
    worktree_copy_count,
)
from agentcellar.cellar import (
    CellarError,
    adopt,
    build_status,
    locate,
    parse_version,
    read_cellar,
    resolve,
    restore,
)
from agentcellar.cellar_files import CellarFiles, locked_session
from agentcellar.eval_files import (
    create_tasks_file,
    read_results,
    read_task_results,
    read_tasks_file,
    tasks_path,
    workspace_source,
    write_result,
)
from agentcellar.eval_live import (
    LIMITATIONS,
    REFUSAL,
    TASK_LIMITATIONS,
    TASK_TOOLS,
    TOOLS,
    VARIABLE,
    LiveError,
    find_program,
    login_problem,
    mirror_names,
    plan_text,
    run_live,
    run_tasks,
    tool_grant,
)
from agentcellar.find import DEFAULT_LIMIT, MAX_LIMIT, MIN_LIMIT, FindResult, QueryError, find
from agentcellar.init_env import codex_project_trust, discover, execute, registered_paths
from agentcellar.init_plan import (
    INSTALL_LINE,
    NO_TERMINAL,
    SELECTION_HELP,
    Outcome,
    Proposal,
    Proposed,
    build_plan,
    folders_of,
    parse_selection,
    prompt,
    propose,
    proposed_text,
    render_outcome,
    render_plan,
    render_proposal,
    render_summary,
    render_totals,
)
from agentcellar.listing import (
    Listing,
    agent_counts,
    build_listing,
    copy_marks,
    copy_notes,
    count_text,
    summary_counts,
)
from agentcellar.locations import (
    NOT_READ_TEXT,
    TOOL_NAMES,
    Locations,
    claude_order,
    codex_order,
    trust_notice,
    trust_warning,
    where_data,
    where_text,
)
from agentcellar.locations_fs import read_locations
from agentcellar.map_fs import (
    DEFAULT_DEPTH,
    current_project_root,
    default_roots,
    detect_roots,
    map_roots,
)
from agentcellar.models import PLATFORMS, Agent, Platform, Skipped
from agentcellar.onboarding import (
    Overview,
    cellar_line,
    empty_home_text,
    home_text,
    howto_card,
    nothing_found_text,
    overview,
)
from agentcellar.quality import agent_folders, build_report, check_data, check_text
from agentcellar.replica_files import (
    apply_plan,
    make_plan,
    promote_request,
    read_manifest,
    replicate_target,
)
from agentcellar.replicate import (
    Plan,
    ReplicationError,
    Request,
    printable,
    render,
    source_platform,
    unpaired,
)
from agentcellar.routing import (
    MAX_BYTES,
    LiveRun,
    RoutingSet,
    RoutingSetError,
    StoredResult,
    check_expectations,
    live_data,
    live_text,
    offline_data,
    offline_rows,
    offline_text,
    parse_set,
    result_record,
    sample,
)
from agentcellar.show import build_card, other_platform, render_card, translation_line
from agentcellar.sources import (
    Loaded,
    SourceError,
    add_source,
    agentcellar_home,
    load_agents,
    load_sources,
    normalize,
    remove_source,
)
from agentcellar.tasks import (
    MAX_RUNS,
    SKELETON,
    StoredTasks,
    Task,
    TaskSetError,
    parse_tasks,
    select,
)
from agentcellar.tasks import plan_text as tasks_plan_text
from agentcellar.tasks import result_record as tasks_record
from agentcellar.tasks import run_text as tasks_run_text

DESCRIPTION_WIDTH = 60
MAX_TABLE_PROJECTS = 50  # heuristic: the map table of `init` stays readable; the list is complete
clock = time.monotonic
COLUMNS = ("PLATFORM", "NAME", "DESCRIPTION", "SOURCE", "CELLAR", "NOTE")
FIND_COLUMNS = ("RANK", "NAME", "PLATFORMS", "DESCRIPTION", "SOURCES", "CELLAR")
HISTORY_COLUMNS = ("VERSION", "TIME", "REASON", "SHA256")
STATUS_COLUMNS = ("PLATFORM", "NAME", "VERSION", "SOURCE")
UNCELLARED_COLUMNS = ("PLATFORM", "NAME", "PATH")
NOTE_COLUMN = "NOTE"
UNPAIRED_COLUMNS = ("PLATFORM", "NAME", "HINT")
CONFIRMATION = "Write these files? Type y to confirm: "
START_COMMAND = "agentcellar start"
HINT = f"First time here? Run: {START_COMMAND}"
HINT_COMMANDS = frozenset(
    {"list", "show", "find", "replicate", "promote", "scan", "status", "check", "where", "ui"}
)
UI_PORT = 8765
FIND_WIDTH = 100
MIN_DESCRIPTION = 20
SOURCE_LABELS = 2
MAIN_COMMANDS = {
    "start": "first run: find and register your agents",
    "list": "your agents and what they do",
    "show": "one agent in detail",
    "find": "which agent fits a task",
    "replicate": "copy a Claude agent to Codex, or back",
    "promote": "make a project agent available everywhere in the same tool",
    "ui": "the read-only page",
}
ADVANCED_COMMANDS = (
    "scan",
    "init",
    "where",
    "sources",
    "status",
    "adopt",
    "history",
    "restore",
    "serve",
)
EVALUATION_COMMANDS = ("check", "eval")
REPLICATE_TEXT = (
    "Copy this Claude agent to Codex (or a Codex agent to Claude), translated.\n"
    "It shows the plan and asks once before it writes."
)
PROMOTE_TEXT = (
    "Make this project agent available everywhere for the same tool (its user folder).\n"
    "It shows the plan and asks once before it writes."
)
MORE_COMMANDS = "More commands: agentcellar --help-all"


def limit_argument(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        value = 0
    if not MIN_LIMIT <= value <= MAX_LIMIT:
        raise argparse.ArgumentTypeError(f"must be a whole number from {MIN_LIMIT} to {MAX_LIMIT}")
    return value


def port_argument(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        value = -1
    if not 0 <= value <= 65535:
        raise argparse.ArgumentTypeError("must be a whole number from 0 to 65535")
    return value


def depth_argument(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        value = -1
    if value < 0:
        raise argparse.ArgumentTypeError("must be a whole number, 0 or more")
    return value


class HelpFormatter(argparse.RawDescriptionHelpFormatter):
    """argparse leaves out the extra indent of sub-commands when it sizes the name column, so a
    long name such as `replicate` wrapped onto its own line (seen on Python 3.11)."""

    def add_argument(self, action: argparse.Action) -> None:
        super().add_argument(action)
        for sub in self._iter_indented_subactions(action):
            width = len(self._format_action_invocation(sub)) + self._current_indent
            self._action_max_length = max(self._action_max_length, width)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agentcellar",
        formatter_class=HelpFormatter,
        epilog=MORE_COMMANDS,
    )
    parser.add_argument("--version", action="version", version=f"agentcellar {__version__}")
    parser.add_argument("--help-all", action="store_true", help="show every command, grouped")
    commands = parser.add_subparsers(dest="command", metavar="COMMAND")

    def new_command(name: str, help: str, **kwargs: Any) -> argparse.ArgumentParser:
        """Only the main commands are listed in `--help`; `--help-all` lists the rest."""
        listed: dict[str, Any] = {"help": MAIN_COMMANDS[name]} if name in MAIN_COMMANDS else {}
        return commands.add_parser(
            name,
            **listed,
            description=help,
            formatter_class=HelpFormatter,
            **kwargs,
        )

    new_command("help", "show the help of every command", add_help=False).add_argument(
        "topic", nargs="?", choices=["all"]
    )
    show = new_command("show", MAIN_COMMANDS["show"])
    show.add_argument("name")
    show.add_argument("--platform", choices=PLATFORMS)

    sources = new_command("sources", help="manage the registered source folders")
    actions = sources.add_subparsers(dest="action", required=True)
    add = actions.add_parser("add", help="register a folder of agent files")
    add.add_argument("path")
    add.add_argument("--platform", choices=PLATFORMS)
    actions.add_parser("list", help="show the registered folders")
    remove = actions.add_parser("remove", help="unregister a folder")
    remove.add_argument("path")

    listing = new_command("list", help=MAIN_COMMANDS["list"])
    listing.add_argument("--platform", choices=PLATFORMS)
    listing.add_argument("--source", metavar="PATH")
    listing.add_argument("--json", action="store_true", dest="as_json")

    finder = new_command("find", help=MAIN_COMMANDS["find"])
    finder.add_argument("task")
    finder.add_argument("--limit", type=limit_argument, default=DEFAULT_LIMIT, metavar="N")
    finder.add_argument("--platform", choices=PLATFORMS)
    finder.add_argument("--source", metavar="PATH")
    finder.add_argument("--json", action="store_true", dest="as_json")
    finder.add_argument("--verbose", action="store_true", help="show the full path of every copy")

    adopter = new_command("adopt", help="copy an agent into the cellar")
    adopter.add_argument("name")
    adopter.add_argument("--platform", choices=PLATFORMS)
    adopter.add_argument("--source", metavar="PATH")

    history = new_command("history", help="list the versions of a cellared agent")
    history.add_argument("name")
    history.add_argument("--platform", choices=PLATFORMS)

    restorer = new_command("restore", help="bring back an earlier version of an agent")
    restorer.add_argument("name")
    restorer.add_argument("version", metavar="VERSION")
    restorer.add_argument("--platform", choices=PLATFORMS)

    new_command("status", help="compare the cellar with the registered sources")

    place = new_command("where", help="show where Claude Code and Codex look for agents")
    place.add_argument("--json", action="store_true", dest="as_json")

    scanner = new_command(
        "scan", help="map the agents found under some folders; reads only, writes nothing"
    )
    scanner.add_argument("roots", nargs="*", metavar="ROOT")
    scanner.add_argument("--max-depth", type=depth_argument, default=DEFAULT_DEPTH, metavar="N")
    scanner.add_argument("--json", action="store_true", dest="as_json")
    scanner.add_argument("--verbose", action="store_true", help="print the path of every copy")

    checker = new_command(
        "check", help="check the structure of your agents; reads only, no model, no score"
    )
    checker.add_argument("name", nargs="?")
    checker.add_argument("--platform", choices=PLATFORMS)
    checker.add_argument("--json", action="store_true", dest="as_json")
    checker.add_argument("--report", metavar="FILE")

    evaluator = new_command(
        "eval", help="measure whether the right agent is chosen (L2) and does the task well (L3)"
    )
    evaluation = evaluator.add_subparsers(dest="action", required=True)
    routing = evaluation.add_parser(
        "routing", help="L2: is the right agent chosen from its description? (ADR 0021)"
    )
    routing.add_argument("set", metavar="SET", help="a YAML list of {prompt, expect}")
    mode = routing.add_mutually_exclusive_group(required=True)
    mode.add_argument("--offline", action="store_true", help="the search baseline: no model, free")
    mode.add_argument(
        "--live", choices=sorted(TOOLS), help=f"run the real tool; needs {VARIABLE}=1 and a yes"
    )
    routing.add_argument("--yes", action="store_true", help="skip the question, not the variable")
    routing.add_argument("--max-prompts", type=int, metavar="N", help="lower the cap of prompts")
    routing.add_argument("--json", action="store_true", dest="as_json")
    starter = evaluation.add_parser(
        "init", help="L3: write a skeleton tasks.yml for an agent; never overwrites (ADR 0022)"
    )
    starter.add_argument("agent")
    starter.add_argument("--platform", choices=PLATFORMS)
    runner = evaluation.add_parser(
        "run", help="L3: run the real agent on its tasks and grade the outcome (ADR 0022)"
    )
    runner.add_argument("agent")
    runner.add_argument("--tool", required=True, choices=sorted(TASK_TOOLS))
    runner.add_argument("--trials", type=int, default=3, metavar="K", help="trials per task")
    runner.add_argument("--tasks", metavar="ID,ID", help="run only these tasks")
    runner.add_argument("--model", metavar="NAME", help="the model of the tool")
    runner.add_argument(
        "--allow-commands", action="store_true", help="let graders run their commands"
    )
    runner.add_argument(
        "--allow-tools", action="store_true", help="give the agent the tools of its file"
    )
    runner.add_argument("--yes", action="store_true", help="skip the question, not the variable")

    replicator = new_command("replicate", help=REPLICATE_TEXT)
    replicator.add_argument("name")
    replicator.add_argument(
        "--to", choices=PLATFORMS, help="the target tool; default: the other tool of the agent"
    )
    replicator.add_argument("--platform", choices=PLATFORMS)
    replicator.add_argument("--target-dir", metavar="PATH")
    replicator.add_argument("--dry-run", action="store_true")
    replicator.add_argument("--yes", action="store_true")

    promoter = new_command("promote", help=PROMOTE_TEXT)
    promoter.add_argument("name")
    promoter.add_argument("--platform", choices=PLATFORMS)
    promoter.add_argument("--to", choices=PLATFORMS)
    promoter.add_argument("--dry-run", action="store_true")
    promoter.add_argument("--yes", action="store_true")

    new_command("serve", help="run the read-only MCP server on stdio")

    setup = new_command(
        "init", help="find your agent folders and tools, and set up after you confirm each step"
    )
    setup.add_argument("--yes", action="store_true")
    setup.add_argument("--dry-run", action="store_true")
    setup.add_argument("--verbose", action="store_true", help="show the scan detail and the paths")
    setup.add_argument("--skip-sources", action="store_true")
    setup.add_argument("--skip-mcp", action="store_true")
    setup.add_argument(
        "--skip-scan",
        action="store_true",
        help="do not scan; use only the user, current and ancestor folders",
    )
    setup.add_argument(
        "--roots", nargs="+", metavar="PATH", help="folders to scan, without a prompt"
    )

    start = new_command(
        "start", help="first time? find your agents, register them, see how to use them"
    )
    start.add_argument(
        "--max-depth", type=depth_argument, default=DEFAULT_DEPTH, metavar="N", help="scan depth"
    )
    start.add_argument(
        "--yes", action="store_true", help="safe defaults; never registers the MCP server"
    )
    start.add_argument("--dry-run", action="store_true", help="show the plan; create nothing")
    start.add_argument("--skip-mcp", action="store_true")
    start.add_argument(
        "--roots", nargs="+", metavar="PATH", help="folders to scan, without a prompt"
    )

    web = new_command("ui", help="show your agents on a read-only page on 127.0.0.1")
    web.add_argument("--port", type=port_argument, default=UI_PORT, metavar="N")
    web.add_argument("--no-open", action="store_true", help="do not open a browser")
    order = list(MAIN_COMMANDS)
    commands._choices_actions.sort(key=lambda a: order.index(a.dest))
    return parser


def shorten(description: str) -> str:
    text = printable(description)
    return text if len(text) <= DESCRIPTION_WIDTH else text[: DESCRIPTION_WIDTH - 3] + "..."


def format_rows(rows: Sequence[tuple[str, ...]]) -> str:
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    lines = ("  ".join(c.ljust(w) for c, w in zip(row, widths, strict=True)) for row in rows)
    return "\n".join(line.rstrip() for line in lines)


def cellar_label(in_cellar: bool, source_differs: bool) -> str:
    return "no" if not in_cellar else "yes (source differs)" if source_differs else "yes"


def format_table(listing: Listing) -> str:
    return format_rows(
        [COLUMNS]
        + [
            (
                r.agent.platform,
                printable(r.agent.name),
                shorten(r.agent.description),
                printable(r.agent.source_path),
                cellar_label(r.in_cellar, r.source_differs),
                "; ".join((["duplicate name"] if r.duplicate_name else []) + list(r.notes)),
            )
            for r in listing.rows
        ]
    )


def format_json(listing: Listing) -> str:
    document = {
        "agents": [
            {
                "platform": r.agent.platform,
                "name": r.agent.name,
                "description": r.agent.description,
                "source_path": r.agent.source_path,
                "duplicate_name": r.duplicate_name,
                "in_cellar": r.in_cellar,
                "source_differs": r.source_differs,
                **({"notes": list(r.notes)} if r.notes else {}),
            }
            for r in listing.rows
        ],
        "skipped": [{"path": s.path, "reason": s.reason} for s in listing.skipped],
        "summary": summary_counts(listing),
    }
    return json.dumps(document, indent=2, ensure_ascii=False) + "\n"


def format_summary(listing: Listing) -> str:
    counts = summary_counts(listing)
    return ", ".join(f"{key}: {value}" for key, value in counts.items())


def copy_label(path: str, home: Path) -> str:
    """The project (or `user`) a copy of an agent lives in: the folder above `<tool>/agents`."""
    parts = PurePath(path).parts
    if "agents" in parts:
        holder = PurePath(*parts[: len(parts) - 1 - parts[::-1].index("agents") - 1])
        return "user" if holder == home else holder.name or str(holder)
    return PurePath(path).parent.name


def sources_text(paths: Sequence[str], home: Path, verbose: bool) -> str:
    if verbose:
        return printable(", ".join(paths))
    labels = list(dict.fromkeys(copy_label(p, home) for p in paths))
    shown_labels = labels[:SOURCE_LABELS] + (["..."] if len(labels) > SOURCE_LABELS else [])
    count = f"{len(paths)} cop{'y' if len(paths) == 1 else 'ies'}"
    return printable(f"{count} ({', '.join(shown_labels)})")


def clip(text: str, width: int) -> str:
    return text if len(text) <= width else text[: width - 3] + "..."


def fit_columns(
    rows: Sequence[tuple[str, ...]], width: int, minimum: dict[int, int]
) -> list[tuple[str, ...]]:
    """Clip the widest of the columns named in `minimum` until a row fits in `width`."""
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    gaps = 2 * (len(widths) - 1)
    while sum(widths) + gaps > width:
        column = max(minimum, key=lambda i: widths[i] - minimum[i])
        if widths[column] <= minimum[column]:
            break
        widths[column] -= 1
    return [tuple(clip(cell, widths[i]) for i, cell in enumerate(row)) for row in rows]


def format_find_table(result: FindResult, verbose: bool = False, home: Path | None = None) -> str:
    count = len(result.candidates)
    if not count:
        return "no agent matches"
    verdict = "1 candidate" if count == 1 else f"{count} candidates"
    base = home or Path.home()
    rows: list[tuple[str, ...]] = [
        (
            str(c.rank),
            printable(c.name) + (" (weak)" if c.weak else ""),
            ", ".join(c.platforms),
            printable(c.description),
            sources_text(c.source_paths, base, verbose),
            cellar_label(c.in_cellar, c.source_differs),
        )
        for c in result.candidates
    ]
    if verbose:
        rows = [(*r[:3], shorten(r[3]), *r[4:]) for r in rows]
    else:
        rows = fit_columns([FIND_COLUMNS, *rows], FIND_WIDTH, {1: 12, 3: MIN_DESCRIPTION, 4: 20})[
            1:
        ]
    return verdict + "\n" + format_rows([FIND_COLUMNS, *rows])


def run_sources(args: argparse.Namespace) -> int:
    home = agentcellar_home()
    if args.action == "add":
        source = add_source(home, args.path, cast(Platform | None, args.platform))
        print(f"added {source.platform} source {source.path}")
    elif args.action == "remove":
        remove_source(home, args.path)
        print(f"removed {normalize(args.path)}")
    else:
        sources = load_sources(home)
        if not sources:
            print("no sources registered")
        for source in sources:
            print(f"{source.platform}  {source.path}")
    return 0


def note(text: str) -> None:
    print(f"note: {text}", file=sys.stderr)


@contextmanager
def opened_cellar() -> Iterator[CellarFiles]:
    """Lock the cellar, repair leftovers, record hand edits, and say so on stderr."""
    with locked_session(agentcellar_home()) as (store, notes):
        for text in notes:
            note(printable(text))
        yield store


def print_warnings(skipped: Sequence[Skipped]) -> None:
    for item in skipped:
        print(f"warning: {printable(item.path)}: {printable(item.reason)}", file=sys.stderr)


def read_model() -> Locations:
    """The folders of both tools for the current directory (ADR 0014, 0015)."""
    return read_locations(agentcellar_home(), Path.home(), Path.cwd())


def run_list(args: argparse.Namespace) -> int:
    with opened_cellar() as store:
        loaded = load_agents(agentcellar_home(), args.platform, args.source)
        resolution = resolve(
            loaded.agents, read_cellar(store), args.platform, args.source is not None
        )
    model = read_model()
    listing = build_listing(
        resolution.agents,
        [*loaded.skipped, *resolution.skipped],
        resolution.state,
        claude_order(model),
        loaded.claude_sources,
        *codex_order(model),
    )
    if args.as_json:
        sys.stdout.write(format_json(listing))
        return 0
    if listing.rows:
        print(format_table(listing))
        print()
    elif loaded.nothing_registered:
        print("no sources registered")
    if listing.rows:
        print(count_text(*agent_counts((r.agent.platform, r.agent.name) for r in listing.rows)))
    print(format_summary(listing))
    print(NOT_READ_TEXT)
    if args.platform != "claude" and (notice := trust_notice(model)):
        print(f"warning: {notice}")
    for item in listing.skipped:
        print(f"warning: {printable(item.path)}: {printable(item.reason)}")
    return 0


def run_find(args: argparse.Namespace) -> int:
    with opened_cellar() as store:
        loaded = load_agents(agentcellar_home(), args.platform, args.source)
        resolution = resolve(
            loaded.agents, read_cellar(store), args.platform, args.source is not None
        )
    if loaded.nothing_registered and not resolution.agents:
        print(
            "error: no sources registered. Register a folder of agent files with: "
            "agentcellar sources add <path>",
            file=sys.stderr,
        )
        return 2
    try:
        result = find(resolution.agents, args.task, args.limit, cellar_state=resolution.state)
    except QueryError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print_warnings([*loaded.skipped, *resolution.skipped])
    if args.as_json:
        sys.stdout.write(json.dumps(result.to_dict(), indent=2, ensure_ascii=False) + "\n")
    else:
        print(format_find_table(result, args.verbose))
    return 0


def run_adopt(args: argparse.Namespace) -> int:
    with opened_cellar() as store:
        loaded = load_agents(agentcellar_home(), args.platform, args.source)
        matches = sorted(
            (a for a in loaded.agents if a.name == args.name),
            key=lambda a: (a.platform, a.source_path),
        )
        if not matches:
            print(
                f"error: no agent named {printable(args.name)!r} in the registered sources",
                file=sys.stderr,
            )
            return 1
        if len(matches) > 1:
            listed = "\n".join(f"  {a.platform} {printable(a.source_path)}" for a in matches)
            print(
                f"error: {printable(args.name)!r} matches more than one agent:\n{listed}\n"
                "Pass --platform or --source to choose one",
                file=sys.stderr,
            )
            return 1
        agent = matches[0]
        result = adopt(store, agent, Path(agent.source_path).read_bytes())
    where = f"{agent.platform} {printable(agent.name)}"
    if result.created:
        print(
            f"adopted {where} from {printable(agent.source_path)} into {result.path} "
            f"as version {result.version.version}"
        )
    else:
        print(
            f"{where} is already in the cellar with identical content "
            f"(version {result.version.version}): nothing changed"
        )
    return 0


def run_history(args: argparse.Namespace) -> int:
    with opened_cellar() as store:
        found = locate(store, args.name, args.platform)
    rows = [HISTORY_COLUMNS] + [
        (str(v.version), v.timestamp, v.reason, v.sha256) for v in reversed(found.versions)
    ]
    print(f"{found.platform} {printable(found.name)}")
    print(format_rows(rows))
    return 0


def run_restore(args: argparse.Namespace) -> int:
    number = parse_version(args.version)
    with opened_cellar() as store:
        version = restore(store, args.name, number, args.platform)
        found = locate(store, args.name, args.platform)
    where = f"{found.platform} {printable(found.name)}"
    if version is None:
        print(f"{where} already holds the content of version {number}: nothing to do")
    else:
        print(f"restored {where} to the content of version {number} as version {version.version}")
    return 0


def run_show(args: argparse.Namespace) -> int:
    """One agent in detail. Reads only: the plan of `replicate` is made and never applied."""
    home = agentcellar_home()
    loaded = load_agents(home, args.platform) if home.is_dir() else Loaded(True, [], [], ())
    print_warnings(loaded.skipped)
    named = [a for a in loaded.agents if a.name == args.name]
    if not named:
        print(
            f"error: no agent named {printable(args.name)!r} among the registered agents "
            "(see `agentcellar list`)",
            file=sys.stderr,
        )
        return 2
    users = [p.path for p in read_model().places if p.reason in ("user", "env override")]
    store = CellarFiles(home)
    cards = []
    for platform in PLATFORMS:
        copies = [a for a in named if a.platform == platform]
        if not copies:
            continue
        card = build_card(copies, users)
        request = Request(card.name, other_platform(platform), platform)
        try:
            line = translation_line(card, make_plan(home, store, request))
        except CellarError as exc:
            line = translation_line(card, None, str(exc))
        cards.append(render_card(card, line))
    print("\n".join(cards), end="")
    return 0


def run_replicate(args: argparse.Namespace) -> int:
    try:
        if args.to is None:
            with opened_cellar() as store:
                args.to = replicate_target(agentcellar_home(), store, args.name, args.platform)
        source = source_platform(args.to, args.platform)
    except ReplicationError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    home = agentcellar_home()
    target_dir = str(Path(args.target_dir).resolve()) if args.target_dir else None
    return run_plan(home, Request(args.name, args.to, source, target_dir), args)


def run_promote(args: argparse.Namespace) -> int:
    home = agentcellar_home()
    try:
        with opened_cellar() as store:
            request = promote_request(home, store, args.name, args.to, args.platform)
    except ReplicationError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return run_plan(home, request, args)


def run_plan(home: Path, request: Request, args: argparse.Namespace) -> int:
    plan_id = secrets.token_hex(16)
    with opened_cellar() as store:
        plan = make_plan(home, store, request)
        print(render(plan), end="")
        if plan.blocked:
            return 1
        if args.dry_run or plan.unchanged:
            return 0
        if args.yes:
            return finish_replication(apply_plan(home, store, request, plan.fingerprint, plan_id))
    if plan.candidates:
        count = len(plan.candidates)
        print(f"{count} similar agent(s) listed above exist on {request.to}.")
    print(CONFIRMATION, end="", flush=True)
    answer = sys.stdin.readline().strip()
    if answer != "y":
        print("nothing written")
        return 1
    with opened_cellar() as store:
        return finish_replication(apply_plan(home, store, request, plan.fingerprint, plan_id))


def finish_replication(plan: Plan) -> int:
    if plan.unchanged:
        print("nothing to do")
        return 0
    print(f"{plan.action}d {printable(plan.target_path or '')}")
    return 0


def run_status() -> int:
    with opened_cellar() as store:
        loaded = load_agents(agentcellar_home())
        cellar = read_cellar(store)
        status = build_status(cellar, loaded.agents)
        resolved = resolve(loaded.agents, cellar).agents
        try:
            manifest = read_manifest(agentcellar_home())
        except ReplicationError as exc:
            print(f"warning: {exc}", file=sys.stderr)
            manifest = []
    model = read_model()
    notes = copy_notes(
        loaded.agents, claude_order(model), loaded.claude_sources, *codex_order(model)
    )
    print_warnings(loaded.skipped)
    if not status.rows:
        print("no agents in the cellar")
    else:
        marks = [copy_marks(r.copies, notes) for r in status.rows]
        header = STATUS_COLUMNS + ((NOTE_COLUMN,) if any(marks) else ())
        rows = [header] + [
            (
                r.platform,
                printable(r.name),
                str(r.version) if r.version else "-",
                r.state
                if r.state != "differs"
                else "differs: " + printable(", ".join(r.differing)),
            )
            + ((printable("; ".join(found)),) if any(marks) else ())
            for r, found in zip(status.rows, marks, strict=True)
        ]
        print(format_rows(rows))
    if status.not_in_cellar:
        print()
        print("not in the cellar:")
        header = UNCELLARED_COLUMNS + ((NOTE_COLUMN,) if notes else ())
        uncellared = [header] + [
            (a.platform, printable(a.name), printable(a.source_path))
            + (("; ".join(notes.get(a.source_path, ())),) if notes else ())
            for a in status.not_in_cellar
        ]
        print(format_rows(uncellared))
    lonely = unpaired(resolved, manifest, lambda path: Path(path).exists())
    if lonely:
        print()
        print("only on one platform:")
        other = {"claude": "codex", "codex": "claude"}
        hints = [UNPAIRED_COLUMNS] + [
            (
                platform,
                printable(name),
                f"agentcellar replicate {shlex.quote(name)} --to {other[platform]}",
            )
            for platform, name in lonely
        ]
        print(format_rows(hints))
    print(NOT_READ_TEXT)
    return 0


def cellar_text() -> str:
    return cellar_line(agentcellar_home(), Path.home())


def run_where(args: argparse.Namespace) -> int:
    locations = read_locations(agentcellar_home(), Path.home(), Path.cwd())
    if args.as_json:
        sys.stdout.write(json.dumps(where_data(locations), indent=2, ensure_ascii=False) + "\n")
    else:
        print(cellar_text())
        print(where_text(locations), end="")
    return 0


def run_scan(args: argparse.Namespace) -> int:
    for root in args.roots:
        if not Path(root).expanduser().is_dir():
            print(f"error: {root} is not a folder", file=sys.stderr)
            return 2
    given = [Path(r).expanduser() for r in args.roots] or default_roots(Path.home(), Path.cwd())
    roots = [str(r) for r in given]
    mapped = map_roots([Path(r) for r in roots], args.max_depth, os.environ, str(Path.home()))
    if args.as_json:
        sys.stdout.write(json.dumps(scan_data(mapped), indent=2, ensure_ascii=False) + "\n")
    else:
        print(scan_text(mapped, verbose=args.verbose), end="")
    return 0


def report_problem(target: Path) -> str | None:
    """Why `--report` cannot create `target`, judged without reading any agent."""
    if os.path.lexists(target):
        return f"{target} already exists; --report never overwrites"
    if not target.parent.is_dir():
        return f"the folder {target.parent} does not exist"
    return None


def report_inside(target: Path, protected: Sequence[str]) -> str | None:
    final = target.parent.resolve() / target.name
    for folder in protected:
        if final.is_relative_to(Path(folder).resolve()):
            return f"{final} is inside {folder}; --report never writes into an agent folder"
    return None


def run_check(args: argparse.Namespace) -> int:
    target = Path(args.report).expanduser() if args.report else None
    if target is not None and (problem := report_problem(target)):
        print(f"error: {problem}", file=sys.stderr)
        return 2
    home = agentcellar_home()
    # `load_sources` would create the home; `check` creates nothing.
    registered = [s.path for s in load_sources(home)] if home.is_dir() else []
    loaded = load_agents(home, args.platform) if home.is_dir() else Loaded(True, [], [], ())
    notes: list[str] = []
    results: dict[tuple[str, str], list[StoredResult]] = {}
    task_results: dict[tuple[str, str], list[StoredTasks]] = {}
    problems: list[str] = []
    if home.is_dir():
        pairs = [(a.platform, a.name) for a in loaded.agents]
        results, problems = read_results(home, pairs)
        task_results, task_problems = read_task_results(home, pairs)
        problems += task_problems
    notes += problems
    try:
        roots = default_roots(Path.home(), Path.cwd())
        mapped = map_roots(roots, DEFAULT_DEPTH, os.environ, str(Path.home()))
        notes += mapped.warnings
    except OSError as exc:
        mapped = None
        notes.append(f"the map could not be built: {exc.strerror or exc}")
    if target is not None and (
        problem := report_inside(target, registered + (agent_folders(mapped) if mapped else []))
    ):
        print(f"error: {problem}", file=sys.stderr)
        return 2
    report = build_report(
        loaded.agents,
        loaded.skipped,
        mapped,
        registered,
        loaded.nothing_registered,
        args.name,
        notes,
        results,
        task_results,
    )
    if args.name is not None and not report.agents:
        print(
            f"error: no agent named {printable(args.name)!r} among the registered agents "
            "(see `agentcellar list`)",
            file=sys.stderr,
        )
        return 2
    if args.as_json:
        text = json.dumps(check_data(report), indent=2, ensure_ascii=False) + "\n"
    else:
        text = check_text(report)
    sys.stdout.write(text)
    if target is not None:
        try:
            with open(target, "x", encoding="utf-8") as handle:
                handle.write(text)
        except FileExistsError:
            print(f"error: {target} already exists; --report never overwrites", file=sys.stderr)
            return 2
        print(f"written to {target}")
    return 0


def read_set(path: Path) -> bytes:
    if not path.is_file():
        raise RoutingSetError(f"{path} is not a file")
    with open(path, "rb") as handle:
        return handle.read(MAX_BYTES + 1)


def run_eval(args: argparse.Namespace) -> int:
    """`eval routing`: the gate of the live runner comes first, then the set, then the agents."""
    if args.action == "init":
        return run_eval_init(args)
    if args.action == "run":
        return run_eval_tasks(args)
    if args.live and os.environ.get(VARIABLE) != "1":
        print(REFUSAL, file=sys.stderr)
        return 2
    try:
        routing = parse_set(read_set(Path(args.set).expanduser()))
    except (RoutingSetError, OSError) as exc:
        print(f"error: {printable(str(exc))}", file=sys.stderr)
        return 2
    home = agentcellar_home()
    loaded = load_agents(home, args.live) if home.is_dir() else Loaded(True, [], [], ())
    if not loaded.agents:
        print(
            "error: no agents to test. Register a folder of agent files with: "
            "agentcellar sources add <path>",
            file=sys.stderr,
        )
        return 2
    print_warnings(loaded.skipped)
    try:
        check_expectations(routing.items, {a.name for a in loaded.agents})
    except RoutingSetError as exc:
        print(f"error: {printable(str(exc))}", file=sys.stderr)
        return 2
    if not args.live:
        names = sorted({a.name for a in loaded.agents})
        rows = offline_rows(routing.items, loaded.agents)
        if args.as_json:
            data = offline_data(rows, names, routing)
            sys.stdout.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
        else:
            sys.stdout.write(offline_text(rows, names, routing))
        return 0
    return run_live_eval(args, routing, loaded.agents, home)


def one_agent(agents: Sequence[Agent], name: str, platform: str | None) -> tuple[Agent | None, str]:
    named = [a for a in agents if a.name == name and platform in (None, a.platform)]
    if not named:
        return None, f"no agent named {printable(name)!r} among the registered agents"
    if len({a.platform for a in named}) > 1:
        return None, f"{printable(name)!r} exists on both platforms; add --platform"
    if len(named) > 1:
        return None, f"the name {printable(name)!r} is defined more than once; keep one"
    return named[0], ""


def load_for_eval(args: argparse.Namespace, home: Path, platform: Platform | None) -> Agent | None:
    loaded = load_agents(home, platform) if home.is_dir() else Loaded(True, [], [], ())
    agent, problem = one_agent(loaded.agents, args.agent, platform)
    if agent is None:
        print(f"error: {problem}", file=sys.stderr)
    return agent


def run_eval_init(args: argparse.Namespace) -> int:
    """`eval init`: write the skeleton once, in exclusive mode, inside the home."""
    home = agentcellar_home()
    agent = load_for_eval(args, home, args.platform)
    if agent is None:
        return 2
    try:
        path = create_tasks_file(home, agent.platform, agent.name, SKELETON)
    except FileExistsError:
        target = tasks_path(home, agent.platform, agent.name)
        print(f"error: {target} already exists; init never overwrites it", file=sys.stderr)
        return 2
    print(f"written: {path}")
    print(
        f"Edit it, then run: agentcellar eval run {printable(agent.name)} --tool {agent.platform}"
    )
    return 0


def tasks_problem(args: argparse.Namespace, tasks: Sequence[Task]) -> str | None:
    """What stops the run before anything starts, judged from the set and the flags alone."""
    commands = [t.id for t in tasks if t.commands]
    if commands and not args.allow_commands:
        return (
            f"the tasks {', '.join(commands)} have grader commands; add --allow-commands to "
            "run them"
        )
    runs = len(tasks) * args.trials
    if args.trials < 1:
        return "--trials must be at least 1"
    if runs > MAX_RUNS:
        return (
            f"{len(tasks)} tasks x {args.trials} trials = {runs} runs, more than the cap of "
            f"{MAX_RUNS}; lower --trials or choose tasks with --tasks"
        )
    return None


def run_eval_tasks(args: argparse.Namespace) -> int:
    """`eval run`: the gate comes first, then the set, then the program, then the plan."""
    if os.environ.get(VARIABLE) != "1":
        print(REFUSAL, file=sys.stderr)
        return 2
    home, caps = agentcellar_home(), TASK_TOOLS[args.tool]
    agent = load_for_eval(args, home, args.tool)
    if agent is None:
        return 2
    path = tasks_path(home, agent.platform, agent.name)
    try:
        wanted = [t.strip() for t in args.tasks.split(",") if t.strip()] if args.tasks else None
        loaded = parse_tasks(read_tasks_file(path))
        chosen = select(loaded.tasks, wanted)
        problem = tasks_problem(args, chosen)
        if problem:
            raise TaskSetError(problem)
        for task in chosen:
            workspace_source(path.parent, task.workspace)
        tools = tool_grant(args.tool, agent, args.allow_tools)[1]
        data = read_agent_file(agent)
    except (TaskSetError, LiveError, OSError) as exc:
        print(f"error: {printable(str(exc))}", file=sys.stderr)
        return 2
    exe = find_program(args.tool)
    problem = f"{args.tool} is not on the PATH" if exe is None else login_problem(args.tool)
    if problem or exe is None:
        print(f"error: {problem}", file=sys.stderr)
        return 2
    model = args.model or caps.model
    print(
        tasks_plan_text(
            tool=args.tool,
            agent=agent.name,
            agent_path=agent.source_path,
            tasks=chosen,
            trials=args.trials,
            model=model,
            timeout=caps.timeout,
            effort=caps.effort,
            tools=tools,
            allow_tools=args.allow_tools,
            result_folder=str(path.parent),
        )
    )
    if not args.yes:
        count = len(chosen) * args.trials
        print(f"Run {count} trials with {args.tool}? Type y to confirm: ", end="")
        sys.stdout.flush()
        if sys.stdin.readline().strip().lower() != "y":
            print("not confirmed: nothing was run")
            return 1
    try:
        version, runs = run_tasks(
            args.tool,
            exe,
            agent,
            data,
            chosen,
            path.parent,
            args.trials,
            caps,
            args.model,
            args.allow_tools,
        )
    except LiveError as exc:
        print(f"error: {printable(str(exc))}", file=sys.stderr)
        return 1
    date = datetime.now(UTC).strftime("%Y-%m-%d")
    record = tasks_record(
        runs,
        tool=args.tool,
        version=version,
        model=model,
        effort=caps.effort,
        trials=args.trials,
        name=agent.name,
        agent_sha256=agent.content_hash,
        tasks_sha256=loaded.sha256,
        date=date,
        read_only=not args.allow_tools,
        limitation=TASK_LIMITATIONS[args.tool],
    )
    written = write_result(home, agent.platform, agent.name, date, record, "tasks")
    sys.stdout.write(
        tasks_run_text(runs, args.tool, version, model, args.trials, f"Result written: {written}")
    )
    return 0


def read_agent_file(agent: Agent) -> bytes:
    """The bytes of the real agent file, which must still be what was read."""
    with open(agent.source_path, "rb") as handle:
        data = handle.read()
    if hashlib.sha256(data).hexdigest() != agent.content_hash:
        raise LiveError("the agent file changed while it was being read; try again")
    return data


def run_live_eval(
    args: argparse.Namespace, routing: RoutingSet, agents: Sequence[Agent], home: Path
) -> int:
    caps = TOOLS[args.live]
    limit = caps.max_prompts
    if args.max_prompts is not None:
        if not 1 <= args.max_prompts <= caps.max_prompts:
            print(f"error: --max-prompts must be from 1 to {caps.max_prompts}", file=sys.stderr)
            return 2
        limit = args.max_prompts
    exe = find_program(args.live)
    problem = f"{args.live} is not on the PATH" if exe is None else login_problem(args.live)
    try:
        names = mirror_names(agents)
    except LiveError as exc:
        problem = problem or str(exc)
    if problem or exe is None:
        print(f"error: {printable(problem or '')}", file=sys.stderr)
        return 2
    chosen = [routing.items[i] for i in sample(routing.items, limit)]
    out = sys.stderr if args.as_json else sys.stdout  # `--json` keeps stdout for the data
    print(plan_text(args.live, caps, chosen, len(routing.items), names, home), file=out)
    if not args.yes:
        print(f"Run {len(chosen)} prompts with {args.live}? Type y to confirm: ", end="", file=out)
        out.flush()
        if sys.stdin.readline().strip().lower() != "y":
            print("not confirmed: nothing was run", file=out)
            return 1
    try:
        version, runs = run_live(args.live, exe, agents, chosen, caps)
    except LiveError as exc:
        print(f"error: {printable(str(exc))}", file=sys.stderr)
        return 1
    model = caps.model + (f", reasoning effort {caps.effort}" if caps.effort else "")
    live = LiveRun(
        args.live,
        version,
        model,
        tuple(names),
        tuple(runs),
        len(routing.items),
        routing.sha256,
        LIMITATIONS[args.live],
    )
    date = datetime.now(UTC).strftime("%Y-%m-%d")
    by_name = {a.name: a for a in agents}
    written = [
        str(
            write_result(
                home, args.live, n, date, result_record(live, n, by_name[n].content_hash, date)
            )
        )
        for n in names
    ]
    if args.as_json:
        sys.stdout.write(json.dumps(live_data(live, written), indent=2, ensure_ascii=False) + "\n")
    else:
        sys.stdout.write(
            live_text(live, f"Results written: {len(written)} files under {home / 'evals'}")
        )
    return 0


def running_executable() -> Path:
    return Path(sys.argv[0]).resolve()


def ask(question: str) -> str | None:
    """One answer from the input; None at the end of input."""
    print(question, end="", flush=True)
    line = sys.stdin.readline()
    return line.strip() if line else None


def read_roots(answer: str) -> list[str] | None:
    """The folders typed at the prompt, or None (after saying why) when one is not usable."""
    try:
        typed = shlex.split(answer)
    except ValueError as exc:
        print(f"cannot read that answer: {exc}")
        return None
    bad = [t for t in typed if not Path(t).expanduser().is_dir()]
    if bad:
        print(f"not a folder: {', '.join(shown(b) for b in bad)}")
        return None
    return typed


def choose_roots(args: argparse.Namespace, ask_user: bool) -> list[str] | None:
    """The roots to scan; None when the owner ended the input without answering."""
    if args.roots:
        return list(args.roots)
    found = default_roots(Path.home(), Path.cwd())
    if project := current_project_root(Path.home(), Path.cwd(), found):
        found.append(project)  # the owner can drop it at the prompt
    detected = [str(p) for p in found]
    if not ask_user:
        return detected
    print("Folders to scan for agents (read only):")
    print("".join(f"  {shown(r)}\n" for r in detected), end="")
    while True:
        answer = ask("Press Enter to accept, or type other folders (quote a path with spaces): ")
        if answer is None:
            return None
        if not answer:
            return detected
        if (typed := read_roots(answer)) is not None:
            return typed


def choose_folders(proposal: Proposal) -> tuple[Proposed, ...] | None:
    while True:
        answer = ask(f"Register which folders? [{SELECTION_HELP}]: ")
        if answer is None:
            return None
        if (picked := parse_selection(answer, proposal)) is not None:
            return picked
        print(f"not understood: {printable(answer)}. Answer {SELECTION_HELP}.")


def run_init_map(args: argparse.Namespace, home: Path) -> int:
    ask_user = not args.yes and not args.dry_run and sys.stdin.isatty()
    for root in args.roots or []:
        if not Path(root).expanduser().is_dir():
            print(f"error: {root} is not a folder", file=sys.stderr)
            return 2
    roots = choose_roots(args, ask_user)
    if roots is None:
        print("nothing changed: no answer")
        return 0
    started = clock()
    mapped = map_roots(
        [Path(r).expanduser() for r in roots], DEFAULT_DEPTH, os.environ, str(Path.home())
    )
    verbose = getattr(args, "verbose", False)
    if verbose:
        print(scan_text(mapped, MAX_TABLE_PROJECTS, True), end="")
    else:
        print(scan_summary(mapped, True), end="")
    print(f"Scanned {len(mapped.roots)} root(s) in {clock() - started:.1f}s")
    if not verbose:
        print("".join(f"  {shown(r)}\n" for r in mapped.roots), end="")
    print()
    proposal = propose(mapped, registered_paths(home))
    print(render_proposal(proposal, worktree_copy_count(mapped)), end="")
    picked = proposal.items
    if ask_user and proposal.items:
        chosen = choose_folders(proposal)
        if chosen is None:
            print("nothing changed: no answer")
            return 0
        picked = chosen
    found = discover(
        home, Path.home(), Path.cwd(), running_executable(), True, args.skip_mcp, not args.dry_run
    )
    found = replace(
        found,
        folders=folders_of(picked),
        sources_skipped=False,
        mapped=True,
        codex_trust=codex_project_trust(picked, Path.home()),
    )
    steps = build_plan(found)
    print()
    print(render_plan(found, steps), end="")
    if not steps:
        return 0
    if args.dry_run:
        print("dry run: nothing changed")
        return 0
    if not args.yes and not sys.stdin.isatty():
        print(f"nothing changed: {NO_TERMINAL}")
        return 1
    by_path = {i.path: i for i in picked}
    outcomes: list[Outcome] = []
    sources = [s for s in steps if s.kind == "source"]
    for step in sources:  # the answer to the numbered list was the one confirmation
        outcomes.append(execute(step, home))
        if verbose or outcomes[-1].status != "done":
            print(render_outcome(outcomes[-1]))
    for step in (s for s in steps if s.kind == "mcp"):
        if not args.yes and ask(prompt(step, len(steps))) != "y":
            outcomes.append(Outcome(step, "declined"))
        else:
            outcomes.append(execute(step, home))
        print(render_outcome(outcomes[-1]))
    if text := render_summary(outcomes, verbose):
        print()
        print(text)
    done = [
        by_path[o.step.target] for o in outcomes if o.status == "done" and o.step.kind == "source"
    ]
    if done:
        print(render_totals(done))
    return 1 if any(o.status == "failed" for o in outcomes) else 0


def run_init(args: argparse.Namespace) -> int:
    home = agentcellar_home()
    if args.roots and (args.skip_scan or args.skip_sources):
        print("warning: --roots is ignored with --skip-scan or --skip-sources", file=sys.stderr)
    if not args.skip_scan and not args.skip_sources:
        return run_init_map(args, home)
    findings = discover(
        home, Path.home(), Path.cwd(), running_executable(), args.skip_sources, args.skip_mcp
    )
    steps = build_plan(findings)
    print(render_plan(findings, steps), end="")
    if not steps:
        return 0
    if args.dry_run:
        print("dry run: nothing changed")
        return 0
    if not args.yes and not sys.stdin.isatty():
        print(f"nothing changed: {NO_TERMINAL}")
        return 1
    outcomes: list[Outcome] = []
    for step in steps:
        if not args.yes:
            print(prompt(step, len(steps)), end="", flush=True)
            if sys.stdin.readline().strip() != "y":
                outcomes.append(Outcome(step, "declined"))
                print(render_outcome(outcomes[-1]))
                continue
        outcomes.append(execute(step, home))
        print(render_outcome(outcomes[-1]))
    print()
    print(render_summary(outcomes))
    return 1 if any(o.status == "failed" for o in outcomes) else 0


START_INTRO = """AgentCellar start: finds agents, registers what you accept, shows how to use them.
Your agents' files are only read, never edited. Registering writes only AgentCellar's own
sources file, and `agentcellar sources remove PATH` undoes it."""
START_PLAN = (
    "  1. Look for project folders and agent files (reads only).",
    "  2. Register the folders you accept.",
    "  3. Ask once whether Claude Code and Codex may ask AgentCellar for your agents.",
    "  4. Print a short how-to card.",
)
OPEN_QUESTION = "Open in your browser? [Y/n] "
MCP_QUESTION = "Let Claude Code and Codex ask AgentCellar for your agents? [y/N] "
YES = ("", "y", "yes")


def confirm(question: str, default: bool) -> bool | None:
    """True or False for a yes/no question; None at the end of input. Only a clear yes is a yes
    when the default is No, and only Enter or a clear yes when it is Yes."""
    answer = ask(question)
    if answer is None:
        return None
    if not answer:
        return default
    return answer.lower() in ("y", "yes")


def start_roots(args: argparse.Namespace, asking: bool) -> list[str] | None:
    """The folders to scan: `--roots`, or the detected ones after one question. None when the
    input ended without an answer."""
    if args.roots:
        return list(args.roots)
    detected = [str(p) for p in detect_roots(Path.home(), Path.cwd())]
    if detected:
        print("Folders that may hold your projects (read only):")
        print("".join(f"  {shown(r)}\n" for r in detected), end="")
    else:
        print("No project folders were found automatically.")
    while asking:
        if detected:
            question = "Scan these? [Y/n, or type folders to scan; add PATH adds one]: "
        else:
            question = "Type the folders to scan, or Enter to use only your user folders: "
        answer = ask(question)
        if answer is None:
            return None
        if not detected and not answer.strip():
            return []
        if detected and answer.lower() in YES:
            return detected
        if answer.lower() in ("n", "no"):
            detected = []
            print("Which folders instead?")
            continue
        adding = answer.startswith("add ")
        if (typed := read_roots(answer[4:] if adding else answer)) is not None and typed:
            return [*detected, *typed] if adding else typed
    return detected


def start_register(picked: Sequence[Proposed], asking: bool) -> bool | None:
    count = len(picked)
    question = (
        f"Register {count} folder{'' if count == 1 else 's'} ({proposed_text(picked)})? [Y/n] "
    )
    return confirm(question, True) if asking else True


def print_mcp_offer(steps: Sequence[Any]) -> None:
    tools = " and of ".join(TOOL_NAMES.get(step.target, step.target) for step in steps)
    print(
        f"This adds an entry to the settings of {tools}, so that they can ask "
        "AgentCellar for your agents.\nIt would run:"
    )
    for step in steps:
        print(f"  {shlex.join(step.command)}")
        print(f"    undo: {step.undo}")


def run_start(args: argparse.Namespace) -> int:
    """Find the folders, register them after one yes, show how to use them (ADR 0029)."""
    for root in args.roots or []:
        if not Path(root).expanduser().is_dir():
            print(f"error: {root} is not a folder", file=sys.stderr)
            return 2
    interactive = sys.stdin.isatty()
    asking = interactive and not args.yes and not args.dry_run
    print(START_INTRO)
    if not interactive and not args.yes and not args.dry_run:
        print("\nIt would do this:\n" + "\n".join(START_PLAN))
        note("no terminal to ask in, so nothing was run. Use a terminal, or add --dry-run or --yes")
        return 0
    if args.dry_run:
        print("\nDry run: nothing will be created.")
    if args.yes:
        print("\n--yes: no questions, safe defaults.")
        if not args.skip_mcp:
            print("--yes does not register the MCP server with Claude Code or Codex.")
            print("Run agentcellar start to be asked, or agentcellar init.")
    print()
    home = agentcellar_home()
    print(cellar_text())
    print()
    roots = start_roots(args, asking)
    if roots is None:
        print("nothing changed: no answer")
        return 0
    started = clock()
    mapped = map_roots(
        [Path(r).expanduser() for r in roots], args.max_depth, os.environ, str(Path.home())
    )
    globals_ = sum(o.scope == "global" for o in mapped.occurrences)
    print(
        f"Scanned {len(mapped.roots)} folder(s) in {clock() - started:.1f}s: "
        f"{len(mapped.projects)} project(s), {globals_} global agent(s)"
    )
    print(f"Found: {found_text(mapped)}")
    for warning in mapped.warnings:
        if warning.startswith("stopped at depth"):
            print(
                f"warning: some folders were searched only to depth {args.max_depth}; agent "
                f"folders below may be missing. Include them with: "
                f"agentcellar start --max-depth {args.max_depth + 2}"
            )
        else:
            print(f"warning: {shown(warning)}")
    proposal = propose(mapped, registered_paths(home))
    print()
    print(render_proposal(proposal, worktree_copy_count(mapped)), end="")
    picked = proposal.items
    found = discover(
        home,
        Path.home(),
        Path.cwd(),
        running_executable(),
        True,
        args.skip_mcp or args.yes,
        not args.dry_run,
    )
    found = replace(
        found,
        folders=folders_of(picked),
        sources_skipped=False,
        mapped=True,
        codex_trust=codex_project_trust(picked, Path.home()),
    )
    if notice := trust_warning(found.codex_trust):
        print(f"warning: {printable(notice)}")
    steps = build_plan(found)
    code = 0
    outcomes: list[Outcome] = []
    if args.dry_run:
        print("\ndry run: nothing changed")
        return 0
    if picked:
        go = start_register(picked, asking)
        if go is None:
            print("nothing changed: no answer")
            return 0
        if not go:
            print(f"nothing registered. Run {START_COMMAND} again when you are ready.")
            return 0
        by_path = {i.path: i for i in picked}
        outcomes = [execute(s, home) for s in steps if s.kind == "source"]
        print("".join(render_outcome(o) + "\n" for o in outcomes if o.status != "done"), end="")
        done = [by_path[o.step.target] for o in outcomes if o.status == "done"]
        if done:
            print(render_totals(done, next_step=False))
        code = 1 if any(o.status == "failed" for o in outcomes) else 0
    elif not found.can_register and any(t.executable for t in found.tools):
        print(f"MCP: not offered. Install agentcellar first: {INSTALL_LINE}")
    mcp = [s for s in steps if s.kind == "mcp"]
    if mcp and asking:
        print()
        print_mcp_offer(mcp)
        if confirm(MCP_QUESTION, False):
            results = [execute(s, home) for s in mcp]
            print("".join(render_outcome(o) + "\n" for o in results), end="")
            code = 1 if any(o.status == "failed" for o in results) else code
    print()
    now = load_overview()
    print(howto_card(now) if now.agents else nothing_found_text(roots), end="")
    return code


def load_overview() -> Overview:
    """The counts and examples of the registered agents. Reads only; never creates the home."""
    home = agentcellar_home()
    if not home.is_dir():
        return overview([], [], 0)
    loaded = load_agents(home)
    users = [p.path for p in read_model().places if p.reason in ("user", "env override")]
    return overview(loaded.agents, users, len(load_sources(home)))


def run_home() -> int:
    """`agentcellar` alone: set up on a new cellar, a short summary on a used one (ADR 0029)."""
    now = load_overview()
    if now.agents:
        print(home_text(now, cellar_text()), end="")
        return 0
    print(empty_home_text(), end="")
    if not sys.stdin.isatty():
        print(f"To set up, run: {START_COMMAND}")
        return 0
    if confirm("Set up now? [Y/n] ", True):
        return run_start(build_parser().parse_args(["start"]))
    print(f"Run {START_COMMAND} when you are ready.")
    return 0


def run_serve() -> int:
    from agentcellar.mcp_server import serve  # imported here so `find` does not load the SDK

    serve()
    return 0


def run_ui(args: argparse.Namespace) -> int:
    from agentcellar.ui import run  # imported here so the other commands do not load the server

    interactive = not args.no_open and sys.stdin.isatty()
    ask_open = (lambda: bool(confirm(OPEN_QUESTION, True))) if interactive else None
    return run(args.port, interactive, ask_open)


def dispatch(args: argparse.Namespace) -> int:
    if args.command == "sources":
        return run_sources(args)
    if args.command == "find":
        return run_find(args)
    if args.command == "adopt":
        return run_adopt(args)
    if args.command == "history":
        return run_history(args)
    if args.command == "restore":
        return run_restore(args)
    if args.command == "status":
        return run_status()
    if args.command == "where":
        return run_where(args)
    if args.command == "scan":
        return run_scan(args)
    if args.command == "check":
        return run_check(args)
    if args.command == "eval":
        return run_eval(args)
    if args.command == "replicate":
        return run_replicate(args)
    if args.command == "promote":
        return run_promote(args)
    if args.command == "serve":
        return run_serve()
    if args.command == "init":
        return run_init(args)
    if args.command == "ui":
        return run_ui(args)
    if args.command == "start":
        return run_start(args)
    if args.command == "show":
        return run_show(args)
    return run_list(args)


def cellar_is_empty() -> bool:
    """No registered source. Reads only: it must not create the home."""
    home = agentcellar_home()
    if not home.is_dir():
        return True
    try:
        return not load_sources(home)
    except (SourceError, OSError):
        return False  # the error itself is the message


def command_summaries(parser: argparse.ArgumentParser) -> dict[str, str]:
    """The first line of every command's description, by name."""
    action = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    return {name: (sub.description or "").splitlines()[0] for name, sub in action.choices.items()}


def help_all(parser: argparse.ArgumentParser) -> str:
    lines = command_summaries(parser)
    groups = (
        ("Main", tuple(MAIN_COMMANDS)),
        ("Advanced", ADVANCED_COMMANDS),
        ("Evaluation (early, phase 2)", EVALUATION_COMMANDS),
    )
    out = ["usage: agentcellar COMMAND [options]", ""]
    for title, names in groups:
        out.append(f"{title}:")
        out += [f"  {name:<11}{MAIN_COMMANDS.get(name, lines[name])}" for name in names]
        out.append("")
    out.append("Run agentcellar COMMAND --help for the options of one command.")
    return "\n".join(out) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.help_all or (args.command == "help" and args.topic == "all"):
        print(help_all(parser), end="")
        return 0
    if args.command == "help":
        parser.print_help()
        return 0
    try:
        code = run_home() if args.command is None else dispatch(args)
    except (SourceError, CellarError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        code = 1
    if args.command in HINT_COMMANDS and not getattr(args, "as_json", False) and cellar_is_empty():
        print(HINT, file=sys.stderr)  # stderr: stdout stays clean for pipes and JSON
    return code


if __name__ == "__main__":
    raise SystemExit(main())
