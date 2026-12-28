"""Guards for the project rules in CONTRIBUTING.md and docs/ARCHITECTURE.md.

These tests fail when someone (human or AI session) breaks a rule, so the rules do not
depend on anyone remembering them. If a rule must change, change it deliberately: write an
ADR, update ARCHITECTURE.md, then update the test in the same pull request.
"""

import ast
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "agentcellar"

TEXT_SUFFIXES = {".py", ".md", ".toml", ".yml", ".yaml", ".json", ".txt", ""}
# Files that may hold non-English text on purpose (the character range below is in this file).
NON_ENGLISH_ALLOWED = {"tests/test_repo_rules.py"}
# The routing fixture holds a few prompts in Portuguese on purpose: they must be left unrouted
# (ADR 0021). Only this folder is allowed; the rest of the repository stays English.
NON_ENGLISH_ALLOWED_FOLDERS = ("tests/fixtures/routing/",)
EMAIL_ALLOWED = ("noreply@anthropic.com", "noreply@github.com")


def repo_files() -> list[Path]:
    """Files git knows about plus new, not-yet-added ones (so a fresh file is checked too)."""
    try:
        out = subprocess.run(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.splitlines()
        files = [ROOT / name for name in out]
    except (subprocess.CalledProcessError, FileNotFoundError):  # e.g. an sdist without .git
        files = [p for p in ROOT.rglob("*") if ".venv" not in p.parts and ".git" not in p.parts]
    return [p for p in files if p.is_file()]


def tracked_files() -> list[Path]:
    """Text files to scan for language and privacy rules."""
    skip = {"uv.lock", "LICENSE"}
    return [p for p in repo_files() if p.suffix in TEXT_SUFFIXES and p.name not in skip]


def rel(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


# -- language, privacy and scope ------------------------------------------------------------


def test_repository_text_is_english():
    """Everything written in the repo is English (commits, comments, docs, code)."""
    accented = re.compile("[À-ÿ]")
    offenders = [
        rel(p)
        for p in tracked_files()
        if rel(p) not in NON_ENGLISH_ALLOWED
        and not rel(p).startswith(NON_ENGLISH_ALLOWED_FOLDERS)
        and accented.search(p.read_text(encoding="utf-8"))
    ]
    assert offenders == [], f"non-English characters found in: {offenders}"


def test_no_personal_data_in_repository():
    """No absolute home paths and no e-mail addresses (except bot addresses)."""
    home = re.compile(r"(?:/home|/Users)/[A-Za-z0-9._-]+/")
    email = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
    offenders = []
    for p in tracked_files():
        if rel(p) == "tests/test_repo_rules.py":
            continue
        text = p.read_text(encoding="utf-8")
        found = home.findall(text) + [m for m in email.findall(text) if m not in EMAIL_ALLOWED]
        if found:
            offenders.append((rel(p), found[:3]))
    assert offenders == [], offenders


FORBIDDEN_DOCUMENT_NAMES = {
    "PRD.md",
    "ROADMAP.md",
    "STATUS.md",
    "IMPLEMENTATION-PLAN.md",
    "COMPETITIVE-LANDSCAPE.md",
}
FORBIDDEN_DOCUMENT_FOLDERS = ("docs/epics/", "docs/stories/")


def test_no_product_documents_in_repository():
    """Product documents stay outside the public repository."""
    offenders = [
        rel(p)
        for p in repo_files()
        if p.name in FORBIDDEN_DOCUMENT_NAMES or rel(p).startswith(FORBIDDEN_DOCUMENT_FOLDERS)
    ]
    assert offenders == [], f"product documents must not be committed: {offenders}"


# -- architecture layering ------------------------------------------------------------------

CORE: list[str] = [
    "models.py",
    "claude_reader.py",
    "codex_reader.py",
    "listing.py",
    "retrieval.py",
    "find.py",
    "cellar.py",
    "mapping.py",
    "translate.py",
    "replicate.py",
    "init_plan.py",
    "locations.py",
    "agent_map.py",
    "show.py",
    "onboarding.py",
    "quality_rules.py",
    "quality.py",
    "routing.py",
    "tasks.py",
    "quality_view.py",
]
# Modules that are not core: the package root, backends, edge adapters and front ends.
EDGES = {
    "__init__.py",
    "cli.py",
    "sources.py",
    "mcp_server.py",
    "cellar_files.py",
    "replica_files.py",
    "ui.py",
    "ui_pages.py",
    "ui_html.py",
    "ui_map.py",
    "ui_quality.py",
    "init_env.py",
    "locations_fs.py",
    "map_fs.py",
    "eval_files.py",
    "eval_live.py",
}
FORBIDDEN_IN_CORE = ("sqlite3", "mcp", "agentcellar.cli")


def imports_of(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
            names.update(f"{node.module}.{a.name}" for a in node.names)
    return names


@pytest.mark.parametrize("module", CORE)
def test_core_does_not_depend_on_backends_or_front_ends(module):
    """The core knows storage only through the interface, and knows no front end."""
    bad = [
        n
        for n in imports_of(SRC / module)
        if any(n == f or n.startswith(f + ".") for f in FORBIDDEN_IN_CORE)
    ]
    assert bad == [], f"{module} imports {bad}"


def test_core_modules_list_is_current():
    """Every module is either listed as core or knowingly an edge (backend or front end)."""
    modules = {p.relative_to(SRC).as_posix() for p in SRC.rglob("*.py")}
    unknown = modules - EDGES - set(CORE)
    assert unknown == set(), (
        f"new module(s) {sorted(unknown)}: add them to CORE or to EDGES in this test, "
        "and describe them in docs/ARCHITECTURE.md"
    )


# -- documentation hygiene ------------------------------------------------------------------


def test_every_adr_has_status_and_is_indexed():
    folder = ROOT / "docs" / "decisions"
    index = (folder / "README.md").read_text(encoding="utf-8")
    adrs = sorted(folder.glob("[0-9][0-9][0-9][0-9]-*.md"))
    assert adrs, "no ADRs found"
    numbers = [int(p.name[:4]) for p in adrs]
    assert numbers == list(range(1, len(numbers) + 1)), f"ADR numbers must be contiguous: {numbers}"
    for p in adrs:
        assert "**Status:**" in p.read_text(encoding="utf-8"), f"{p.name} has no Status line"
        assert p.name in index, f"{p.name} is not listed in docs/decisions/README.md"


@pytest.mark.parametrize(
    "path",
    [
        "README.md",
        "CLAUDE.md",
        "AGENTS.md",
        "CONTRIBUTING.md",
        "docs/ARCHITECTURE.md",
        "docs/decisions/README.md",
        ".github/pull_request_template.md",
        ".github/workflows/ci.yml",
        "uv.lock",
    ],
)
def test_required_project_files_exist(path):
    assert (ROOT / path).is_file(), f"{path} is required (see CONTRIBUTING.md)"


# -- dependencies and scope -----------------------------------------------------------------

APPROVED_DEPENDENCIES: set[str] = {"pyyaml>=6,<7", "mcp>=1.2,<2", "tomli-w>=1.2,<2"}


def test_runtime_dependencies_are_the_approved_ones():
    """A new runtime dependency needs an ADR; then update this set in the same pull request."""
    import tomllib

    declared = set(tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["dependencies"])
    assert declared == APPROVED_DEPENDENCIES, (
        f"dependencies changed to {sorted(declared)}. Record the decision in docs/decisions/ "
        "first (project rule: new tech only when it solves an identified problem)."
    )


def test_no_language_model_client_inside_agentcellar():
    """ADR 0005: AgentCellar has no model or API key; the user's own session does the judging."""
    forbidden = ("anthropic", "openai", "litellm", "google.generativeai", "ollama")
    bad = {
        rel(p): sorted(
            n for n in imports_of(p) if any(n == f or n.startswith(f + ".") for f in forbidden)
        )
        for p in SRC.rglob("*.py")
    }
    assert {k: v for k, v in bad.items() if v} == {}


# -- the README only names commands that exist (ADR 0028) -------------------------------------


def test_readme_commands_match_the_parser():
    from agentcellar import cli

    text = (ROOT / "README.md").read_text(encoding="utf-8")
    code = re.findall(r"`([^`\n]+)`", text) + re.findall(r"```[a-z]*\n(.*?)```", text, re.S)
    commands = set(cli.command_summaries(cli.build_parser()))
    mentioned = {
        word
        for chunk in code
        for word in re.findall(r"(?<![\w/.-])agentcellar (?!-)([a-z][\w-]*)", chunk)
    }
    unknown = mentioned - commands
    assert not unknown, f"the README names commands the parser does not have: {sorted(unknown)}"
    for name in cli.MAIN_COMMANDS:
        assert name in mentioned, f"the README never shows `agentcellar {name}`"
