"""The filesystem side of the agent map (ADR 0017). It only reads and runs no program.

The walk never follows a symbolic link. Git is understood from its files alone: a `.git`
directory, or a `.git` file whose `gitdir:` line leads to a directory with a `commondir` file.
"""

import os
import stat
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from agentcellar.agent_map import AgentMap, Folder, ProjectRef, UserFolder, build_map
from agentcellar.locations import TOOL_FOLDERS, personal_agents_folder
from agentcellar.models import Agent, Platform, Skipped
from agentcellar.sources import Source, scan_source

SKIP_NAMES = frozenset(
    {
        ".git",
        "node_modules",
        ".venv",
        "venv",
        "__pycache__",
        "dist",
        "build",
        "target",
        ".cache",
        ".npm",
        ".cargo",
        ".rustup",
        ".local",
    }
)
DEFAULT_DEPTH = 6  # heuristic (ADR 0017 D7)
DEFAULT_CAP = 200_000  # heuristic (ADR 0017 D7)
DEFAULT_ROOT_NAMES = ("Projects", "orca/workspaces", "code", "src", "dev", "work", "repos")
PLATFORM_FOLDERS: dict[str, Platform] = {name: tool for tool, name in TOOL_FOLDERS.items()}
GIT_FILE_LIMIT = 4096
REPO_DEPTH = 2  # heuristic: `~/clients/acme/app/.git` is found, deeper trees are left to --roots
REPO_BUDGET = 5000  # heuristic: folders looked at when guessing roots, so a huge home stays quick


@dataclass
class WalkResult:
    folders: list[Folder] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    visited: int = 0


def default_roots(user_home: Path, cwd: Path) -> list[Path]:
    found = [user_home / name for name in DEFAULT_ROOT_NAMES if (user_home / name).is_dir()]
    return found or [cwd]


def _holds_repo(folder: Path, depth: int, budget: list[int]) -> bool:
    """A git repository at `folder` or at most `depth` levels below it. Reads folder names only."""
    if os.path.lexists(folder / ".git"):
        return True
    if depth == 0:
        return False
    try:
        with os.scandir(folder) as entries:
            children = sorted(
                e.path
                for e in entries
                if not e.name.startswith(".")
                and e.name not in SKIP_NAMES
                and e.is_dir(follow_symlinks=False)
            )
    except OSError:
        return False
    for child in children:
        budget[0] -= 1
        if budget[0] < 0:
            return False
        if _holds_repo(Path(child), depth - 1, budget):
            return True
    return False


def detect_roots(user_home: Path, cwd: Path) -> list[Path]:
    """Folders likely to hold projects (ADR 0029): the usual names, the folders of the home that
    hold a git repository within `REPO_DEPTH` levels, and the repository of `cwd`. A folder inside
    another one in the list is dropped. Reads only."""
    found = [user_home / name for name in DEFAULT_ROOT_NAMES if (user_home / name).is_dir()]
    try:
        with os.scandir(user_home) as entries:
            names = sorted(
                e.path
                for e in entries
                if not e.name.startswith(".")
                and e.name not in SKIP_NAMES
                and e.is_dir(follow_symlinks=False)
            )
    except OSError:
        names = []
    budget = [REPO_BUDGET]
    for name in names:
        if Path(name) not in found and _holds_repo(Path(name), REPO_DEPTH, budget):
            found.append(Path(name))
    if project := current_project_root(user_home, cwd, found):
        found.append(project)
    resolved = sorted({p.resolve() for p in found}, key=lambda p: (len(p.parts), str(p)))
    kept: list[Path] = []
    for candidate in resolved:
        if not any(k in candidate.parents for k in kept):
            kept.append(candidate)
    return sorted(kept)


def current_project_root(user_home: Path, cwd: Path, roots: Sequence[Path]) -> Path | None:
    """The git root of `cwd` when no root already covers it, so `init` can offer it too. The
    home folder itself is never offered."""
    home = _resolve(user_home)
    for folder in (cwd, *cwd.parents):
        found = _git_at(folder)
        if found is None:
            continue
        if not isinstance(found, ProjectRef) or found.checkout == home:
            return None
        top = Path(found.checkout)
        covered = any(r.resolve() == top or r.resolve() in top.parents for r in roots)
        return None if covered else top
    return None


def user_folders(environ: Mapping[str, str], user_home: str) -> list[UserFolder]:
    """The user folder of each tool, where the tool looks (ADR 0017 D3). A default folder that
    a variable moved away from is not listed: the tool does not look there."""
    result: list[UserFolder] = []
    for platform in TOOL_FOLDERS:
        folder, variable = personal_agents_folder(platform, environ, user_home)
        result.append(UserFolder(platform, folder, variable))
    return result


def walk(
    roots: Sequence[Path], max_depth: int = DEFAULT_DEPTH, cap: int = DEFAULT_CAP
) -> WalkResult:
    """Find the `agents` folders of `.claude` and `.codex` below the roots, in sorted order."""
    result = WalkResult()
    seen: set[str] = set()
    too_deep = 0
    for given in roots:
        root = given.resolve()
        pending: list[tuple[str, int]] = [(str(root), 0)]
        while pending:
            if result.visited >= cap:
                result.warnings.append(
                    f"stopped early: the limit of {cap} folders was reached; "
                    "some folders were not visited"
                )
                return _finish(result, too_deep, max_depth)
            path, depth = pending.pop()
            result.visited += 1
            try:
                with os.scandir(path) as entries:
                    listing = sorted(entries, key=lambda e: e.name)
            except OSError as exc:
                result.warnings.append(f"cannot read the folder {path}: {exc.strerror or exc}")
                continue
            parent_platform = PLATFORM_FOLDERS.get(os.path.basename(path))
            children: list[tuple[str, int]] = []
            for entry in listing:
                try:
                    if entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
                        continue
                except OSError:
                    continue
                if parent_platform is not None and entry.name == "agents":
                    if entry.path not in seen:
                        seen.add(entry.path)
                        result.folders.append(Folder(parent_platform, entry.path, str(root)))
                elif entry.name in SKIP_NAMES:
                    continue
                elif depth >= max_depth:
                    too_deep += 1
                else:
                    children.append((entry.path, depth + 1))
            pending.extend(reversed(children))  # the first child is read first
    return _finish(result, too_deep, max_depth)


def map_roots(
    roots: Sequence[Path], max_depth: int, environ: Mapping[str, str], user_home: str
) -> AgentMap:
    """Walk the roots and build the map; read only. Shared by `scan` and `init`."""
    resolved = list(dict.fromkeys(str(r.resolve()) for r in roots))
    found = walk([Path(r) for r in resolved], max_depth)
    users = user_folders(environ, user_home)
    return build_map(resolved, found.folders, users, FsMapProbe(), found.warnings)


def _finish(result: WalkResult, too_deep: int, max_depth: int) -> WalkResult:
    if too_deep:
        result.warnings.append(
            f"stopped at depth {max_depth} in {too_deep} folder{'' if too_deep == 1 else 's'}; "
            "agent folders below were not visited and may be missing. To look deeper, run: "
            f"agentcellar scan --max-depth {max_depth + 2}"
        )
    result.folders.sort(key=lambda f: f.path)
    return result


def _read_line(path: Path) -> str | None:
    """The first line of a small file, or None. Only the first bytes are read."""
    try:
        with open(path, "rb") as handle:
            data = handle.read(GIT_FILE_LIMIT)
    except OSError:
        return None
    return data.decode("utf-8", "replace").splitlines()[0].strip() if data.strip() else None


def _resolve(path: Path) -> str:
    try:
        return str(path.resolve())
    except (OSError, RuntimeError):
        return str(path)


def _git_at(folder: Path) -> ProjectRef | str | None:
    """The project of the working tree at `folder`; a message when `.git` is not usable; None
    when `folder` has no `.git`."""
    dot_git = folder / ".git"
    try:
        mode = os.lstat(dot_git).st_mode
    except FileNotFoundError:
        return None
    except OSError as exc:
        return f"cannot read {dot_git}: {exc.strerror or exc}"
    if stat.S_ISDIR(mode):
        return ProjectRef(_resolve(dot_git), _resolve(folder), False, True)
    if not stat.S_ISREG(mode):
        return f"{dot_git} is not a plain file or folder, so it was not followed"
    line = _read_line(dot_git)
    if line is None or not line.startswith("gitdir:") or not line[7:].strip():
        return f"{dot_git} is not a valid git link"
    gitdir = folder / line[7:].strip()
    if not gitdir.is_dir():
        return f"{dot_git} points to a folder that does not exist"
    common = _read_line(gitdir / "commondir")
    if common is None:
        return ProjectRef(_resolve(gitdir), _resolve(folder), False, True)
    common_dir = gitdir / common
    if not common_dir.is_dir():
        return f"{dot_git}: the common git folder does not exist"
    return ProjectRef(_resolve(common_dir), _resolve(folder), True, True)


def read_git(holder: str, root: str) -> ProjectRef:
    """The project that holds `<holder>/.claude` or `<holder>/.codex`, from the folder itself up
    to `root` and never above it. No program is run."""
    start = Path(holder)
    top = Path(root)
    chain = [start]
    if top in start.parents:
        chain += [p for p in start.parents if p == top or top in p.parents]
    for folder in chain:
        found = _git_at(folder)
        if isinstance(found, ProjectRef):
            return found
        if isinstance(found, str):
            return ProjectRef(
                _resolve(start), _resolve(start), False, False, f"{found}; treated as no git"
            )
    return ProjectRef(_resolve(start), _resolve(start), False, False)


class FsMapProbe:
    def resolve(self, path: str) -> str:
        return _resolve(Path(path))

    def agents(self, path: str, platform: Platform) -> tuple[list[Agent], list[Skipped]]:
        if not Path(path).is_dir():
            return [], []  # a user folder that does not exist is simply empty
        return scan_source(Source(path, platform))

    def project(self, folder: Folder) -> ProjectRef:
        return read_git(str(Path(folder.path).parent.parent), folder.root)
