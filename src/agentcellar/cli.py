"""Command line entry point."""

import argparse
from collections.abc import Sequence

from agentcellar import __version__


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agentcellar")
    parser.add_argument("--version", action="version", version=f"agentcellar {__version__}")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    build_parser().parse_args(argv)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
