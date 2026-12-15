"""Command line entry point. Thin: parses arguments, calls the core and the sources, prints."""

import argparse
import json
import sys
import unicodedata
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import cast

from agentcellar import __version__
from agentcellar.find import DEFAULT_LIMIT, MAX_LIMIT, MIN_LIMIT, FindResult, QueryError, find
from agentcellar.listing import Listing, build_listing, summary_counts
from agentcellar.models import PLATFORMS, Platform, Skipped
from agentcellar.sources import (
    SourceError,
    add_source,
    agentcellar_home,
    load_agents,
    load_sources,
    normalize,
    remove_source,
)
from agentcellar.cellar import (
    CellarError,
    adopt,
    build_status,
    detect_edits,
    locate,
    parse_version,
    read_cellar,
    resolve,
    restore,
)
from agentcellar.cellar_files import CellarFiles, locked_cellar

DESCRIPTION_WIDTH = 60
COLUMNS = ("PLATFORM", "NAME", "DESCRIPTION", "SOURCE", "CELLAR", "NOTE")
FIND_COLUMNS = ("RANK", "NAME", "PLATFORMS", "DESCRIPTION", "SOURCES", "CELLAR")
HISTORY_COLUMNS = ("VERSION", "TIME", "REASON", "SHA256")
STATUS_COLUMNS = ("PLATFORM", "NAME", "VERSION", "SOURCE")
UNCELLARED_COLUMNS = ("PLATFORM", "NAME", "PATH")


def limit_argument(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        value = 0
    if not MIN_LIMIT <= value <= MAX_LIMIT:
        raise argparse.ArgumentTypeError(f"must be a whole number from {MIN_LIMIT} to {MAX_LIMIT}")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agentcellar")
    parser.add_argument("--version", action="version", version=f"agentcellar {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    sources = commands.add_parser("sources", help="manage the registered source folders")
    actions = sources.add_subparsers(dest="action", required=True)
    add = actions.add_parser("add", help="register a folder of agent files")
    add.add_argument("path")
    add.add_argument("--platform", choices=PLATFORMS)
    actions.add_parser("list", help="show the registered folders")
    remove = actions.add_parser("remove", help="unregister a folder")
    remove.add_argument("path")

    listing = commands.add_parser("list", help="list the agents found in the registered folders")
    listing.add_argument("--platform", choices=PLATFORMS)
    listing.add_argument("--source", metavar="PATH")
    listing.add_argument("--json", action="store_true", dest="as_json")

    finder = commands.add_parser("find", help="find the agents that fit a task")
    finder.add_argument("task")
    finder.add_argument("--limit", type=limit_argument, default=DEFAULT_LIMIT, metavar="N")
    finder.add_argument("--platform", choices=PLATFORMS)
    finder.add_argument("--source", metavar="PATH")
    finder.add_argument("--json", action="store_true", dest="as_json")

    adopter = commands.add_parser("adopt", help="copy an agent into the cellar")
    adopter.add_argument("name")
    adopter.add_argument("--platform", choices=PLATFORMS)
    adopter.add_argument("--source", metavar="PATH")

    history = commands.add_parser("history", help="list the versions of a cellared agent")
    history.add_argument("name")
    history.add_argument("--platform", choices=PLATFORMS)

    restorer = commands.add_parser("restore", help="bring back an earlier version of an agent")
    restorer.add_argument("name")
    restorer.add_argument("version", metavar="VERSION")
    restorer.add_argument("--platform", choices=PLATFORMS)

    commands.add_parser("status", help="compare the cellar with the registered sources")

    commands.add_parser("serve", help="run the read-only MCP server on stdio")
    return parser


def printable(text: str) -> str:
    """Agent text is untrusted: a control character must not add a line or drive the terminal."""
    return "".join(" " if unicodedata.category(c) == "Cc" else c for c in text)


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
                "duplicate name" if r.duplicate_name else "",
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


def format_find_table(result: FindResult) -> str:
    count = len(result.candidates)
    if not count:
        return "no agent matches"
    verdict = "1 candidate" if count == 1 else f"{count} candidates"
    rows = [FIND_COLUMNS] + [
        (
            str(c.rank),
            printable(c.name),
            ", ".join(c.platforms),
            shorten(c.description),
            printable(", ".join(c.source_paths)),
            cellar_label(c.in_cellar, c.source_differs),
        )
        for c in result.candidates
    ]
    return verdict + "\n" + format_rows(rows)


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
    with locked_cellar(agentcellar_home()) as (store, repairs):
        for text in repairs:
            note(text)
        found = detect_edits(store)
        for version in found.recorded:
            name = printable(version.name)
            note(f"recorded a hand edit of {version.platform} {name} as version {version.version}")
        for version in found.missing:
            name = printable(version.name)
            note(f"the cellar file of {version.platform} {name} is missing: use restore")
        yield store


def print_warnings(skipped: Sequence[Skipped]) -> None:
    for item in skipped:
        print(f"warning: {printable(item.path)}: {printable(item.reason)}", file=sys.stderr)


def run_list(args: argparse.Namespace) -> int:
    with opened_cellar() as store:
        loaded = load_agents(agentcellar_home(), args.platform, args.source)
        resolution = resolve(
            loaded.agents, read_cellar(store), args.platform, args.source is not None
        )
    listing = build_listing(
        resolution.agents, [*loaded.skipped, *resolution.skipped], resolution.state
    )
    if args.as_json:
        sys.stdout.write(format_json(listing))
        return 0
    if listing.rows:
        print(format_table(listing))
        print()
    elif loaded.nothing_registered:
        print("no sources registered")
    print(format_summary(listing))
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
        print(format_find_table(result))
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


def run_status() -> int:
    with opened_cellar() as store:
        loaded = load_agents(agentcellar_home())
        status = build_status(read_cellar(store), loaded.agents)
    print_warnings(loaded.skipped)
    if not status.rows:
        print("no agents in the cellar")
    else:
        rows = [STATUS_COLUMNS] + [
            (
                r.platform,
                printable(r.name),
                str(r.version),
                r.state
                if r.state != "differs"
                else "differs: " + printable(", ".join(r.differing)),
            )
            for r in status.rows
        ]
        print(format_rows(rows))
    if status.not_in_cellar:
        print()
        print("not in the cellar:")
        uncellared = [UNCELLARED_COLUMNS] + [
            (a.platform, printable(a.name), printable(a.source_path)) for a in status.not_in_cellar
        ]
        print(format_rows(uncellared))
    return 0


def run_serve() -> int:
    from agentcellar.mcp_server import serve  # imported here so `find` does not load the SDK

    serve()
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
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
        if args.command == "serve":
            return run_serve()
        return run_list(args)
    except (SourceError, CellarError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
