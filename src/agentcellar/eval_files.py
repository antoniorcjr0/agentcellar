"""Eval results and task sets as files in the AgentCellar home (ADR 0021 D8, ADR 0022).

`evals/<platform>/<agent key>/routing-<UTC date>[-N].json`, `tasks-<UTC date>[-N].json` and
`tasks.yml`. A file is created once, in exclusive mode, and never rewritten. Reading creates
nothing. The workspace of a task is copied here, and a link that leaves it is refused.
"""

import json
import os
import re
import shutil
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any, TypeVar

from agentcellar.cellar import cellar_key, check_platform
from agentcellar.routing import ResultError, StoredResult, stored_from_dict
from agentcellar.tasks import MAX_BYTES, StoredTasks, TaskSetError, stored_tasks_from_dict

EVALS = "evals"
ROUTING = "routing"
TASKS = "tasks"
TASKS_FILE = "tasks.yml"
MAX_RESULT_BYTES = 1_000_000
MAX_SUFFIX = 999
MAX_WORKSPACE_FILES = 500
MAX_WORKSPACE_BYTES = 20_000_000
DATE = re.compile(r"\d{4}-\d{2}-\d{2}\Z")
T = TypeVar("T")


def result_folder(home: Path, platform: str, name: str) -> Path:
    return home / EVALS / check_platform(platform) / cellar_key(name)


def write_result(
    home: Path, platform: str, name: str, date: str, record: dict[str, Any], kind: str = ROUTING
) -> Path:
    """Create the next free `<kind>-<date>[-N].json`; an existing file is never touched."""
    if not DATE.match(date):
        raise ValueError("the date must be YYYY-MM-DD")
    folder = result_folder(home, platform, name)
    folder.mkdir(parents=True, exist_ok=True)
    text = json.dumps(record, indent=2, ensure_ascii=False) + "\n"
    for number in range(1, MAX_SUFFIX + 1):
        path = folder / (f"{kind}-{date}.json" if number == 1 else f"{kind}-{date}-{number}.json")
        try:
            with open(path, "x", encoding="utf-8") as handle:
                handle.write(text)
        except FileExistsError:
            continue
        return path
    raise OSError(f"too many results for {date} in {folder}")


def _read_one(path: str, date: str, suffix: int, parse: Callable[[Any, int], T]) -> T:
    with open(path, "rb") as handle:
        raw = handle.read(MAX_RESULT_BYTES + 1)
    if len(raw) > MAX_RESULT_BYTES:
        raise ResultError("the file is too large")
    data = json.loads(raw)
    stored = parse(data, suffix)
    if not isinstance(data, dict) or data.get("date") != date:
        raise ResultError("the date inside differs from the file name")
    return stored


def _read_kind(
    home: Path, agents: Iterable[tuple[str, str]], kind: str, parse: Callable[[Any, int], T]
) -> tuple[dict[tuple[str, str], list[T]], list[str]]:
    pattern = re.compile(kind + r"-(\d{4}-\d{2}-\d{2})(?:-([2-9]|[1-9]\d+))?\.json\Z")
    found: dict[tuple[str, str], list[T]] = {}
    problems: list[str] = []
    for platform, name in sorted(set(agents)):
        folder = result_folder(home, platform, name)
        if folder.is_symlink() or not folder.is_dir():
            continue
        with os.scandir(folder) as entries:
            listed = sorted(entries, key=lambda e: e.name)
        for entry in listed:
            match = pattern.match(entry.name)
            if match is None:
                continue
            try:
                if entry.is_symlink() or not entry.is_file():
                    raise ResultError("not a regular file")
                stored = _read_one(entry.path, match.group(1), int(match.group(2) or 1), parse)
            except (OSError, ValueError, RecursionError) as exc:
                problems.append(f"result {entry.path} left out: {exc}")
                continue
            found.setdefault((platform, name), []).append(stored)
    return found, problems


def read_results(
    home: Path, agents: Iterable[tuple[str, str]]
) -> tuple[dict[tuple[str, str], list[StoredResult]], list[str]]:
    """Every readable result of each `(platform, name)`, and one line for each file left out."""
    return _read_kind(home, agents, ROUTING, stored_from_dict)


def read_task_results(
    home: Path, agents: Iterable[tuple[str, str]]
) -> tuple[dict[tuple[str, str], list[StoredTasks]], list[str]]:
    return _read_kind(home, agents, TASKS, stored_tasks_from_dict)


# -- the task set and its workspaces ----------------------------------------------------------


def tasks_path(home: Path, platform: str, name: str) -> Path:
    return result_folder(home, platform, name) / TASKS_FILE


def create_tasks_file(home: Path, platform: str, name: str, text: str) -> Path:
    """Write the skeleton once; an existing file or link is left byte for byte as it was."""
    path = tasks_path(home, platform, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "x", encoding="utf-8") as handle:
        handle.write(text)
    return path


def read_tasks_file(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise TaskSetError(f"{path} is not a regular file; create it with `eval init`")
    with open(path, "rb") as handle:
        return handle.read(MAX_BYTES + 1)


def workspace_source(base: Path, relative: str) -> Path:
    """The folder of a task, which must exist inside `base` and hold no link at all."""
    root = base.resolve()
    source = root / relative
    if not source.resolve().is_relative_to(root) or not source.is_dir():
        raise TaskSetError(f"the workspace {relative!r} is not a folder inside {base}")
    count = size = 0
    for here, folders, names in os.walk(source, followlinks=False):
        for entry in [*folders, *names]:
            path = Path(here, entry)
            if path.is_symlink():
                raise TaskSetError(f"the workspace {relative!r} holds a link: {path.name}")
        for entry in names:
            count += 1
            size += Path(here, entry).stat().st_size
    if count > MAX_WORKSPACE_FILES or size > MAX_WORKSPACE_BYTES:
        raise TaskSetError(f"the workspace {relative!r} is larger than the limit")
    return source


def copy_workspace(source: Path, target: Path) -> None:
    shutil.copytree(source, target, symlinks=True)


class WorkspaceFiles:
    """The `Files` view of the core on a real folder: regular files only, and never a path that
    leaves it, even through a link the agent made."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    def read(self, relative: str, limit: int) -> bytes | None:
        try:
            path = (self.root / relative).resolve()
            if not path.is_relative_to(self.root) or not path.is_file():
                return None
            with open(path, "rb") as handle:
                return handle.read(limit)
        except (OSError, ValueError):
            return None
