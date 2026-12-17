"""Routing results as files in the AgentCellar home (ADR 0021 D8).

`evals/<platform>/<agent key>/routing-<UTC date>[-N].json`. A file is created once, in exclusive
mode, and never rewritten. Reading creates nothing.
"""

import json
import os
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from agentcellar.cellar import cellar_key, check_platform
from agentcellar.routing import ResultError, StoredResult, stored_from_dict

EVALS = "evals"
MAX_RESULT_BYTES = 1_000_000
MAX_SUFFIX = 999
DATE = re.compile(r"\d{4}-\d{2}-\d{2}\Z")
FILE_NAME = re.compile(r"routing-(\d{4}-\d{2}-\d{2})(?:-([2-9]|[1-9]\d+))?\.json\Z")


def result_folder(home: Path, platform: str, name: str) -> Path:
    return home / EVALS / check_platform(platform) / cellar_key(name)


def write_result(home: Path, platform: str, name: str, date: str, record: dict[str, Any]) -> Path:
    """Create the next free `routing-<date>[-N].json`; an existing file is never touched."""
    if not DATE.match(date):
        raise ValueError("the date must be YYYY-MM-DD")
    folder = result_folder(home, platform, name)
    folder.mkdir(parents=True, exist_ok=True)
    text = json.dumps(record, indent=2, ensure_ascii=False) + "\n"
    for number in range(1, MAX_SUFFIX + 1):
        path = folder / (f"routing-{date}.json" if number == 1 else f"routing-{date}-{number}.json")
        try:
            with open(path, "x", encoding="utf-8") as handle:
                handle.write(text)
        except FileExistsError:
            continue
        return path
    raise OSError(f"too many results for {date} in {folder}")


def _read_one(path: str, date: str, suffix: int) -> StoredResult:
    with open(path, "rb") as handle:
        raw = handle.read(MAX_RESULT_BYTES + 1)
    if len(raw) > MAX_RESULT_BYTES:
        raise ResultError("the file is too large")
    stored = stored_from_dict(json.loads(raw), suffix)
    if stored.date != date:
        raise ResultError("the date inside differs from the file name")
    return stored


def read_results(
    home: Path, agents: Iterable[tuple[str, str]]
) -> tuple[dict[tuple[str, str], list[StoredResult]], list[str]]:
    """Every readable result of each `(platform, name)`, and one line for each file left out."""
    found: dict[tuple[str, str], list[StoredResult]] = {}
    problems: list[str] = []
    for platform, name in sorted(set(agents)):
        folder = result_folder(home, platform, name)
        if folder.is_symlink() or not folder.is_dir():
            continue
        with os.scandir(folder) as entries:
            listed = sorted(entries, key=lambda e: e.name)
        for entry in listed:
            match = FILE_NAME.match(entry.name)
            if match is None:
                continue
            try:
                if entry.is_symlink() or not entry.is_file():
                    raise ResultError("not a regular file")
                stored = _read_one(entry.path, match.group(1), int(match.group(2) or 1))
            except (OSError, ValueError, RecursionError) as exc:
                problems.append(f"result {entry.path} left out: {exc}")
                continue
            found.setdefault((platform, name), []).append(stored)
    return found, problems
