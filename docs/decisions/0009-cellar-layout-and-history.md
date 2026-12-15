# 0009 — Cellar layout and version history

- **Status:** Proposed (2026-12-15). Refines the own folder and versions of [0004](0004-agents-as-files-from-sources.md), which is not edited. Relies on [0007](0007-writing-into-other-tools-folders.md) (Proposed) for "nothing the tool did not create is overwritten or deleted".
- **Context:** `agentcellar adopt` copies an agent into the own folder, every change becomes a numbered immutable version, and the cellar copy is the one that gets resolved. The identity of an agent is the pair (platform, name). Names come from files and are untrusted, so they must never reach a path raw. Two processes may write at once, and a crash must leave a state that can be repaired.
- **Decision:**
  - **D1 Layout.** Inside `AGENTCELLAR_HOME`, next to `sources.json`:
    ```
    cellar.lock                                   lock file, created once, never deleted
    agents/<platform>/<key>.<ext>                the current cellar copy, native bytes (.md or .toml)
    history/agents/<platform>/<key>/vN.<ext>     bytes of version N, written once
    history/agents/<platform>/<key>/vN.json      record of version N, written once
    ```
    This keeps the `agents/` and `history/agents/` of 0004 and adds a platform segment. The native file is what the owner edits by hand and what the round trip compares.
  - **D2 Platform segment.** The platform is used in a path only after it was checked against `PLATFORMS`. The extension comes from the reader table (`READERS`). There is one validation point (I16).
  - **D3 Name encoding.** `key = <slug>--<sha256 hex of the UTF-8 name>`. The slug is the lowercase name with each run of characters outside `[a-z0-9]` replaced by `-`, stripped of `-` at both ends, cut to 64 characters, and `agent` when empty. The hash makes the key unique per exact name, so case and punctuation never collide, even on case-insensitive file systems. No dot, slash, NUL or path part survives. A key is at most 130 characters and never a Windows reserved name. The raw name is never decoded from a path: each version record stores it.
  - **D4 Version record.** `vN.json` is UTF-8 JSON with `version`, `platform`, `name`, `timestamp` (UTC, `YYYY-MM-DDTHH:MM:SSZ`), `sha256` (of `vN.<ext>`), `reason` (`adopt`, `edit` or `restore`) and `origin` (the source file path for `adopt`, `null` otherwise). One file per version, written once, because an append is not an atomic replace and a rewritten log would break I19.
  - **D5 Lock.** One exclusive, blocking `fcntl.flock` on `cellar.lock` (`msvcrt.locking` on Windows, best effort and untested). Every CLI command that opens the cellar holds it for all reads, the repair, edit detection and its own write; only formatting and printing happen after it is released.
  - **D6 Write sequence for version N**, under the lock, each step atomic (temporary file in the same directory, `fsync`, `os.replace`): (1) write `vN.<ext>`; (2) write the record as `vN.pending.json`; (3) replace the current file with the same bytes (an edit record skips this step, the file already holds them); (4) rename `vN.pending.json` to `vN.json`, which is the commit. A version exists only if `vN.json` exists. Committing after the current file is in place lets the repair tell a crash from a hand edit.
  - **D7 Repair on open**, under the lock, before detection, reported on stderr as `note: ...`: temporary files of the atomic writer are deleted; `vN.pending.json` is rolled forward (renamed) when the current file's hash equals its `sha256`, otherwise rolled back (it and `vN.<ext>` are deleted); a `vN.<ext>` with no record is deleted. Only files the cellar itself creates are ever deleted (0007).
  - **D8 Detection** runs after repair in every CLI command that opens the cellar (`adopt`, `history`, `restore`, `status`, `list`, `find`). It compares the SHA-256 of each current file with its latest committed record and records a difference as a new version with reason `edit`. A missing current file is reported ("use restore"), not recorded.
  - **D9 The MCP server reads the cellar without the lock and never writes.** It serves the current cellar file, including an unrecorded hand edit, ignores temporary and pending files, and does no repair or detection. The next CLI command records the edit. This follows 0003 (no cellar writes from tools) and the read-only server of POC-05; the atomic replace means it never reads a half file.
  - **D10 The cellar wins, always.** A cellared (platform, name) masks every source copy, even when the cellar file is unreadable or its `name` was edited to something else. In those cases the agent is reported as skipped with the reason, so a broken hand edit never silently switches resolution back to a source copy.
  - **D11 Modules.** `cellar.py` (core): name encoding, the version model, adopt, restore, status and detection decisions, and resolution of source agents against cellar agents; it reaches storage through a `Protocol` defined in it. `cellar_files.py` (backend, in the edge list): the D1 layout, atomic write, lock and repair. `cli.py` builds the backend and passes it to the core; `mcp_server.py` uses it read-only.
- **Alternatives:**
  - An appended log per agent (rejected: not atomic, and rewriting it breaks I19).
  - Decoding the name from the folder name (rejected: lossy, and a hostile name would shape a path).
  - One lock per agent (rejected: more code for no gain with one user).
  - Writing the current file before the history (rejected: a crash would look like a hand edit and record a false version).
- **Consequences:**
  - A version is immutable by the code that writes it; tampering with history files is not detected.
  - Every `list` and `find` reads each cellar file once to detect hand edits, and may write a record.
  - Any cellar-opening command (`adopt`, `history`, `restore`, `status`, `list`, `find`) creates the home folder and `cellar.lock` if they are missing. With a home that cannot be written, `list` and `find` fail with exit 1. The MCP server creates nothing.
  - Cellar and history files have mode 0600, because the atomic writer uses `tempfile.mkstemp`. Accepted: the bytes are exact and the files are private to the owner.
  - Skills can later live in `history/skills/`, parallel to `history/agents/`. The POC-04 manifest can be a sibling file under the home. Another backend implements the `CellarStore` protocol of `cellar.py`.
  - The rows I15, I16, I19, I20 and I25 of `docs/ARCHITECTURE.md` name the tests that guard this.
