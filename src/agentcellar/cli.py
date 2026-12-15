"""Command line entry point. Thin: parses arguments, calls the core and the sources, prints."""

import argparse
import json
import sys
import unicodedata
from collections.abc import Sequence
from typing import cast

from agentcellar import __version__
from agentcellar.find import DEFAULT_LIMIT, MAX_LIMIT, MIN_LIMIT, FindResult, QueryError, find
from agentcellar.listing import Listing, build_listing, summary_counts
from agentcellar.models import PLATFORMS, Platform
from agentcellar.sources import (
    SourceError,
    add_source,
    agentcellar_home,
    load_agents,
    load_sources,
    normalize,
    remove_source,
)

DESCRIPTION_WIDTH = 60
COLUMNS = ("PLATFORM", "NAME", "DESCRIPTION", "SOURCE", "NOTE")
FIND_COLUMNS = ("RANK", "NAME", "PLATFORMS", "DESCRIPTION", "SOURCES")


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

    commands.add_parser("serve", help="run the read-only MCP server on stdio")
    return parser


def printable(text: str) -> str:
    """Agent text is untrusted: a control character must not add a line or drive the terminal."""
    return "".join(" " if unicodedata.category(c) == "Cc" else c for c in text)


def shorten(description: str) -> str:
    text = printable(description)
    return text if len(text) <= DESCRIPTION_WIDTH else text[: DESCRIPTION_WIDTH - 3] + "..."


def format_table(listing: Listing) -> str:
    rows = [COLUMNS] + [
        (
            r.agent.platform,
            printable(r.agent.name),
            shorten(r.agent.description),
            printable(r.agent.source_path),
            "duplicate name" if r.duplicate_name else "",
        )
        for r in listing.rows
    ]
    widths = [max(len(row[i]) for row in rows) for i in range(len(COLUMNS))]
    lines = ("  ".join(c.ljust(w) for c, w in zip(row, widths, strict=True)) for row in rows)
    return "\n".join(line.rstrip() for line in lines)


def format_json(listing: Listing) -> str:
    document = {
        "agents": [
            {
                "platform": r.agent.platform,
                "name": r.agent.name,
                "description": r.agent.description,
                "source_path": r.agent.source_path,
                "duplicate_name": r.duplicate_name,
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
        )
        for c in result.candidates
    ]
    widths = [max(len(row[i]) for row in rows) for i in range(len(FIND_COLUMNS))]
    lines = ("  ".join(c.ljust(w) for c, w in zip(row, widths, strict=True)) for row in rows)
    return verdict + "\n" + "\n".join(line.rstrip() for line in lines)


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


def run_list(args: argparse.Namespace) -> int:
    loaded = load_agents(agentcellar_home(), args.platform, args.source)
    listing = build_listing(loaded.agents, loaded.skipped)
    if args.as_json:
        sys.stdout.write(format_json(listing))
        return 0
    if loaded.nothing_registered:
        print("no sources registered")
    elif listing.rows:
        print(format_table(listing))
        print()
    print(format_summary(listing))
    for item in listing.skipped:
        print(f"warning: {printable(item.path)}: {printable(item.reason)}")
    return 0


def run_find(args: argparse.Namespace) -> int:
    loaded = load_agents(agentcellar_home(), args.platform, args.source)
    if loaded.nothing_registered:
        print(
            "error: no sources registered. Register a folder of agent files with: "
            "agentcellar sources add <path>",
            file=sys.stderr,
        )
        return 2
    try:
        result = find(loaded.agents, args.task, args.limit)
    except QueryError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    for item in loaded.skipped:
        print(f"warning: {printable(item.path)}: {printable(item.reason)}", file=sys.stderr)
    if args.as_json:
        sys.stdout.write(json.dumps(result.to_dict(), indent=2, ensure_ascii=False) + "\n")
    else:
        print(format_find_table(result))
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
        if args.command == "serve":
            return run_serve()
        return run_list(args)
    except (SourceError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
