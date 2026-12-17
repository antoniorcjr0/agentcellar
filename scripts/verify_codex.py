"""Opt-in lab: repeat the Codex checks behind ADR 0015 in a temporary folder.

It runs the real `codex exec` once per case, so it uses a little of your Codex plan. It does
nothing unless `AGENTCELLAR_RUN_CODEX=1` is set and `codex` is on the PATH:

    AGENTCELLAR_RUN_CODEX=1 uv run python scripts/verify_codex.py

Each case is a marker agent whose instructions hold a unique word, and a prompt that forbids
reading files and running commands, so only a loaded agent can answer with the word. The table
says `loaded`, `not available` or `run failed` (a non-zero exit, a timeout or no codex; the
cause is printed below the table) and is compared with the run of 2026-12-17 (Codex 0.171.0).

It writes only inside its own temporary folder, which holds its own `CODEX_HOME` and one
repository made with `git init -q` (no git configuration is read; without git, an empty
`.git`). Your login is linked into that folder with a symbolic link to your existing
`auth.json`; the file is never opened, read or copied. Your real Codex configuration is never
changed. Standard library only, and no AgentCellar command runs this script.
"""

import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

VARIABLE = "AGENTCELLAR_RUN_CODEX"
TIMEOUT_SECONDS = 600
WARNING = (
    "warning: this runs codex exec once per case ({count} runs) and uses a little of your "
    "Codex plan. Nothing in your real Codex configuration is changed."
)
PROMPT = (
    "Do not read any file and do not run any command. If a subagent named {name} is available, "
    "ask it for its marker word and answer with that word only. If no subagent with that name "
    "is available, answer exactly: NOT AVAILABLE."
)


@dataclass(frozen=True)
class Case:
    title: str
    agent: str  # the subagent asked for
    marker: str  # the word only that agent knows
    expected: bool  # loaded in the run of 2026-12-17
    folder: str  # the folder codex is started in, relative to the work folder
    absent: str = ""  # a marker that must not be the answer (the shadowed copy)


def agent_file(name: str, marker: str, extra: str = "") -> str:
    """A Codex agent as `replicate` writes it: a multi-line block with a tool restriction."""
    return (
        f'name = "{name}"\ndescription = "Lab agent {name}."\n'
        f'developer_instructions = """\nReply with the single word {marker} and nothing else.\n'
        f'{extra}"""\n'
    )


TOOLS_BLOCK = "\nAllowed tools: Read, Grep. Do not use any other tool.\n"
CASES = (
    Case("replicate file (hyphen, tools text)", "marker-a", "MARKERAOK", True, "plain"),
    Case("personal folder", "pers-a", "PERSAOK", True, "plain"),
    Case("project, trusted", "proj-trusted", "PROJTRUSTEDOK", True, "trusted"),
    Case("project, not trusted", "proj-untrusted", "PROJUNTRUSTEDOK", False, "untrusted"),
    Case("subfolder of the agents folder", "sub-a", "SUBAOK", True, "trusted"),
    Case("walk-up to the repository root", "anc", "ANCOK", True, "repo/sub/deep"),
    Case("same name, project and personal", "dup", "DUPPROJECT", True, "trusted", "DUPPERSONAL"),
    Case("name field versus file name", "real-y", "REALYOK", True, "trusted"),
    Case("no developer_instructions", "nodev", "NODEVOK", False, "trusted"),
)


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def init_repository(repo: Path) -> None:
    """Make `repo` a real git repository; Codex does not take an empty `.git` folder as a root.

    Git runs only inside `repo` and ignores every git configuration file, so no setting of
    yours is read or written. Without a working git, fall back to an empty `.git` folder.
    """
    repo.mkdir(parents=True)
    env = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    try:
        done = subprocess.run(
            ["git", "init", "-q"],
            cwd=repo,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=60,
        )
        if done.returncode == 0:
            return
    except (OSError, subprocess.TimeoutExpired):
        pass
    shutil.rmtree(repo / ".git", ignore_errors=True)
    (repo / ".git").mkdir()


def build_lab(root: Path, real_auth: Path) -> Path:
    """Write the agents and the trust entries under `root`; return the temporary CODEX_HOME."""
    codex_home, work = root / "codex_home", root / "work"
    personal = codex_home / "agents"
    write(personal / "marker-a.toml", agent_file("marker-a", "MARKERAOK", TOOLS_BLOCK))
    write(personal / "pers-a.toml", agent_file("pers-a", "PERSAOK"))
    write(personal / "dup.toml", agent_file("dup", "DUPPERSONAL"))
    (work / "plain").mkdir(parents=True)
    trusted, untrusted, repo = work / "trusted", work / "untrusted", work / "repo"
    write(
        trusted / ".codex" / "agents" / "proj-trusted.toml",
        agent_file("proj-trusted", "PROJTRUSTEDOK"),
    )
    write(trusted / ".codex" / "agents" / "nest" / "sub-a.toml", agent_file("sub-a", "SUBAOK"))
    write(trusted / ".codex" / "agents" / "dup.toml", agent_file("dup", "DUPPROJECT"))
    write(trusted / ".codex" / "agents" / "file-x.toml", agent_file("real-y", "REALYOK"))
    write(trusted / ".codex" / "agents" / "nodev.toml", 'name = "nodev"\ndescription = "d"\n')
    write(
        untrusted / ".codex" / "agents" / "proj-untrusted.toml",
        agent_file("proj-untrusted", "PROJUNTRUSTEDOK"),
    )
    init_repository(repo)
    (repo / "sub" / "deep").mkdir(parents=True)
    write(repo / ".codex" / "agents" / "anc.toml", agent_file("anc", "ANCOK"))
    trust = "".join(f'[projects."{p}"]\ntrust_level = "trusted"\n' for p in (trusted, repo))
    write(codex_home / "config.toml", trust)
    os.symlink(real_auth, codex_home / "auth.json")  # never opened, read or copied
    return codex_home


@dataclass(frozen=True)
class Outcome:
    result: str  # "loaded", "not available" or "run failed"
    detail: str = ""  # why the run failed; empty otherwise


def short(text: str) -> str:
    """The last non-empty line (Codex prints its banner first and the error last), cut to 200."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1][:200] if lines else "no output"


def run_case(case: Case, codex_home: Path, work: Path) -> Outcome:
    env = {**os.environ, "CODEX_HOME": str(codex_home)}
    try:
        done = subprocess.run(
            [
                "codex",
                "exec",
                # Skips only the git check of the temp folders; trust still comes from config.toml.
                "--skip-git-repo-check",
                "-s",
                "read-only",
                PROMPT.format(name=case.agent),
            ],
            cwd=work / case.folder,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return Outcome("run failed", f"timeout after {TIMEOUT_SECONDS} s")
    except OSError as error:
        return Outcome("run failed", f"cannot start codex: {short(str(error))}")
    if done.returncode != 0:
        return Outcome("run failed", f"exit {done.returncode}: {short(done.stderr)}")
    answer = done.stdout + done.stderr
    loaded = case.marker in answer and not (case.absent and case.absent in answer)
    return Outcome("loaded" if loaded else "not available")


def version() -> str:
    try:
        done = subprocess.run(
            ["codex", "--version"],
            capture_output=True,
            text=True,
            timeout=60,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    return (done.stdout or done.stderr).strip() or "unknown"


def table(rows: list[tuple[str, ...]]) -> str:
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    return "\n".join(
        "  ".join(c.ljust(w) for c, w in zip(r, widths, strict=True)).rstrip() for r in rows
    )


def real_auth_path() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "auth.json"


def main(run: Callable[[Case, Path, Path], Outcome] = run_case) -> int:
    if os.environ.get(VARIABLE) != "1":
        print(f"not run: set {VARIABLE}=1 to run the real Codex (it uses your Codex plan)")
        return 2
    if shutil.which("codex") is None:
        print("not run: codex is not on the PATH")
        return 2
    auth = real_auth_path()
    if not os.path.exists(auth):  # a stat only, the file is not opened
        print("not run: no Codex login found; sign in with codex first")
        return 2
    print(WARNING.format(count=len(CASES)))
    root = Path(tempfile.mkdtemp(prefix="agentcellar-codex-lab-"))
    try:
        codex_home = build_lab(root, auth)
        rows = [("CASE", "AGENT", "RESULT", "2026-12-17", "MATCH")]
        failures = []
        for case in CASES:
            outcome = run(case, codex_home, root / "work")
            expected = "loaded" if case.expected else "not available"
            if outcome.result == "run failed":
                match = "-"
                failures.append(f"run failed: {case.title}: {outcome.detail}")
            else:
                match = "yes" if outcome.result == expected else "NO"
            rows.append((case.title, case.agent, outcome.result, expected, match))
        print(table(rows))
        for line in failures:
            print(line)
        print(f"codex --version: {version()}")
        differing = sum(r[4] == "NO" for r in rows[1:])
        print(f"{differing} case(s) differ from the run of 2026-12-17, {len(failures)} run failed")
        return 1 if differing or failures else 0
    finally:
        shutil.rmtree(root, ignore_errors=True)  # removes the link itself, never its target


if __name__ == "__main__":
    sys.exit(main())
