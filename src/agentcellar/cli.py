"""Command line entry point. Thin: parses arguments, calls the core and the sources, prints."""

import argparse
import json
import sys
import unicodedata
from collections.abc import Sequence
from typing import cast

from agentcellar import __version__
from agentcellar.listing import Listing, build_listing, summary_counts
from agentcellar.models import PLATFORMS, Agent, Platform, Skipped
from agentcellar.sources import (
    SourceError,
    add_source,
    agentcellar_home,
    load_sources,
    normalize,
    remove_source,
    scan_source,
)

DESCRIPTION_WIDTH = 60
COLUMNS = ("PLATFORM", "NAME", "DESCRIPTION", "SOURCE", "NOTE")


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
    sources = load_sources(agentcellar_home())
    nothing_registered = not sources
    if args.source is not None:
        wanted = str(normalize(args.source))
        sources = [s for s in sources if s.path == wanted]
        if not sources:
            raise SourceError(f"{wanted} is not a registered source")
    if args.platform is not None:
        sources = [s for s in sources if s.platform == args.platform]
    agents: list[Agent] = []
    skipped: list[Skipped] = []
    for source in sources:
        found, bad = scan_source(source)
        agents += found
        skipped += bad
    listing = build_listing(agents, skipped)
    if args.as_json:
        sys.stdout.write(format_json(listing))
        return 0
    if nothing_registered:
        print("no sources registered")
    elif listing.rows:
        print(format_table(listing))
        print()
    print(format_summary(listing))
    for item in listing.skipped:
        print(f"warning: {printable(item.path)}: {printable(item.reason)}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return run_sources(args) if args.command == "sources" else run_list(args)
    except (SourceError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
