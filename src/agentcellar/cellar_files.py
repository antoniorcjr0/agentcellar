"""The files backend of the cellar: layout, atomic writes, the lock and the repair of leftovers.

Only files inside the AgentCellar home are written, and only files this module created are
ever deleted. See docs/decisions/0009-cellar-layout-and-history.md.
"""

import json
import os
import re
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from agentcellar.models import PLATFORMS, Platform
from agentcellar.sources import READERS
from agentcellar.cellar import (
    DamagedRecord,
    CellarError,
    Version,
    check_platform,
    detect_edits,
    sha256_hex,
)

LOCK_NAME = "cellar.lock"
TEMP_PREFIX = ".av-"
TEMP_SUFFIX = ".tmp"

if sys.platform == "win32":  # best effort, not covered by CI
    import msvcrt

    def _lock(handle) -> None:
        msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)

    def _unlock(handle) -> None:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _lock(handle) -> None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)

    def _unlock(handle) -> None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def atomic_write(path: Path, data: bytes) -> None:
    """Temporary file in the same folder, fsync, then replace: old or new, never half."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        dir=path.parent, prefix=TEMP_PREFIX, suffix=TEMP_SUFFIX
    )
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


class CellarFiles:
    """Implements `cellar.CellarStore`. Reading needs no lock; writing and repair need it."""

    def __init__(self, home: Path):
        self.home = home

    def _current(self, platform: Platform, key: str) -> Path:
        extension = READERS[check_platform(platform)][0]
        return self.home / "agents" / platform / f"{key}{extension}"

    def _folder(self, platform: Platform, key: str) -> Path:
        return self.home / "history" / "agents" / check_platform(platform) / key

    def _data_file(self, platform: Platform, key: str, number: int) -> Path:
        return self._folder(platform, key) / f"v{number}{READERS[platform][0]}"

    def slots(self) -> list[tuple[Platform, str]]:
        found: list[tuple[Platform, str]] = []
        for platform in PLATFORMS:
            base = self.home / "history" / "agents" / platform
            if base.is_dir():
                found += [(platform, d.name) for d in sorted(base.iterdir()) if d.is_dir()]
        return found

    def versions(self, platform: Platform, key: str) -> list[Version]:
        folder = self._folder(platform, key)
        if not folder.is_dir():
            return []
        found = []
        for path in folder.iterdir():
            if re.fullmatch(r"v\d+\.json", path.name):
                try:
                    found.append(Version.from_dict(json.loads(path.read_text(encoding="utf-8"))))
                except (ValueError, CellarError, OSError) as exc:  # bad JSON, bad UTF-8, bad record
                    raise DamagedRecord(str(path), exc) from exc
        return sorted(found, key=lambda v: v.version)

    def read_version(self, platform: Platform, key: str, number: int) -> bytes:
        return self._data_file(platform, key, number).read_bytes()

    def read_current(self, platform: Platform, key: str) -> bytes | None:
        try:
            return self._current(platform, key).read_bytes()
        except FileNotFoundError:
            return None

    def current_path(self, platform: Platform, key: str) -> str:
        return str(self._current(platform, key))

    def adopt_paths(self, platform: Platform, key: str) -> list[str]:
        """The files `adopt` creates for an agent that has no version yet (ADR 0009 D6)."""
        folder = self._folder(platform, key)
        return [
            str(folder / "v1.json"),
            str(self._data_file(platform, key, 1)),
            self.current_path(platform, key),
        ]

    def write_version(self, key: str, version: Version, data: bytes, replace_current: bool) -> None:
        platform, number = version.platform, version.version
        folder = self._folder(platform, key)
        atomic_write(self._data_file(platform, key, number), data)
        pending = folder / f"v{number}.pending.json"
        text = json.dumps(version.to_dict(), indent=2, ensure_ascii=False) + "\n"
        atomic_write(pending, text.encode("utf-8"))
        if replace_current:
            atomic_write(self._current(platform, key), data)
        os.replace(pending, folder / f"v{number}.json")  # the commit

    def repair(self) -> list[str]:
        """Finish or undo an interrupted write. Returns one sentence per repair."""
        notes: list[str] = []
        for root in (self.home / "agents", self.home / "history"):
            if root.is_dir():
                for path in sorted(root.rglob(f"{TEMP_PREFIX}*{TEMP_SUFFIX}")):
                    path.unlink()
                    notes.append(f"removed the leftover temporary file {path}")
        for platform, key in self.slots():
            notes += self._repair_slot(platform, key)
        return notes

    def _repair_slot(self, platform: Platform, key: str) -> list[str]:
        notes: list[str] = []
        folder = self._folder(platform, key)
        current = self.read_current(platform, key)
        for pending in sorted(folder.glob("v*.pending.json")):
            match = re.fullmatch(r"v(\d+)\.pending\.json", pending.name)
            if not match:
                continue
            number = int(match.group(1))
            try:
                wanted = Version.from_dict(json.loads(pending.read_text(encoding="utf-8")))
            except (ValueError, CellarError):
                wanted = None
            if wanted and current is not None and sha256_hex(current) == wanted.sha256:
                os.replace(pending, folder / f"v{number}.json")
                notes.append(
                    f"completed the interrupted write of version {number} of {platform} {key}"
                )
            else:
                pending.unlink()
                notes.append(
                    f"discarded the incomplete write of version {number} of {platform} {key}"
                )
        for data_file in sorted(folder.iterdir()):
            match = re.fullmatch(r"v(\d+)" + re.escape(READERS[platform][0]), data_file.name)
            if match and not (folder / f"v{match.group(1)}.json").exists():
                data_file.unlink()
                notes.append(f"removed {data_file.name} of {platform} {key}, which has no record")
        return notes


@contextmanager
def locked_cellar(home: Path) -> Iterator[tuple[CellarFiles, list[str]]]:
    """Hold the one exclusive lock of the cellar, repair leftovers, and hand over the store."""
    home.mkdir(parents=True, exist_ok=True)
    with open(home / LOCK_NAME, "ab") as handle:
        _lock(handle)
        try:
            store = CellarFiles(home)
            yield store, store.repair()
        finally:
            _unlock(handle)


@contextmanager
def locked_session(home: Path) -> Iterator[tuple[CellarFiles, list[str]]]:
    """`locked_cellar`, then the recording of hand edits. The notes say what was done or found."""
    with locked_cellar(home) as (store, notes):
        found = detect_edits(store)
        notes += [
            f"recorded a hand edit of {v.platform} {v.name} as version {v.version}"
            for v in found.recorded
        ]
        notes += [
            f"the cellar file of {v.platform} {v.name} is missing: use restore"
            for v in found.missing
        ]
        notes += [f"{text}: that agent is skipped" for text in found.damaged]
        yield store, notes
