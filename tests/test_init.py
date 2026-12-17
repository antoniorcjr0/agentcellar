"""`agentcellar init`: the plan, the folders, the tool registration, safety and non-interactive use.

No test runs a real `claude` or `codex`: fake scripts are the only tools on the PATH.
"""

import ast
import io
import shlex
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

from agentcellar import cli, init_env
from conftest import Env, claude_text, codex_text, make_folder, snapshot

GOLDEN = Path(__file__).parent / "golden" / "init"
SRC = Path(__file__).resolve().parent.parent / "src" / "agentcellar"
ADD_CLAUDE = "claude mcp add --scope user agentcellar -- agentcellar serve"
ADD_CODEX = "codex mcp add agentcellar -- agentcellar serve"
HOSTILE = "\x1b[2J\rpwned\x07"


class Input(io.StringIO):
    def __init__(self, text: str, tty: bool) -> None:
        super().__init__(text)
        self.tty = tty

    def isatty(self) -> bool:
        return self.tty


@dataclass
class World:
    env: Env
    monkeypatch: pytest.MonkeyPatch
    bin: Path
    rec: Path
    cwd: Path

    def tool(
        self,
        name: str,
        *,
        registered: bool = False,
        list_exit: int = 0,
        add_exit: int = 0,
        noise: str = "",
    ) -> None:
        """A fake tool that records its arguments and remembers a successful `add`."""
        state, noise_file = self.rec / f"{name}.state", self.rec / f"{name}.noise"
        noise_file.write_text(noise + "\n" if noise else "", encoding="utf-8")
        if registered:
            state.write_text("", encoding="utf-8")
        script = f"""#!/bin/sh
printf '%s\\n' "{name} $*" >> '{self.rec / "calls.txt"}'
emit() {{ while IFS= read -r line; do printf '%s\\n' "$line"; done < '{noise_file}'; }}
case "$2" in
list)
  if [ {list_exit} -ne 0 ]; then emit >&2; exit {list_exit}; fi
  emit
  if [ -f '{state}' ]; then echo 'agentcellar: agentcellar serve - Connected'; fi
  ;;
add)
  if [ {add_exit} -ne 0 ]; then emit >&2; exit {add_exit}; fi
  : > '{state}'
  echo 'Added'
  ;;
esac
"""
        path = self.bin / name
        path.write_text(script, encoding="utf-8")
        path.chmod(0o755)

    def calls(self) -> list[str]:
        log = self.rec / "calls.txt"
        return log.read_text(encoding="utf-8").splitlines() if log.exists() else []

    def adds(self) -> list[str]:
        return [c for c in self.calls() if " mcp add " in c]

    def run(
        self, *args: str, stdin: str = "", tty: bool = False, scan: bool = False
    ) -> tuple[int, str, str]:
        """The tests of the plain flow pass `--skip-scan`; the map flow is `scan=True`."""
        self.monkeypatch.setattr(sys, "stdin", Input(stdin, tty))
        return self.env.run("init", *args, *(() if scan else ("--skip-scan",)))

    def world_snapshot(self) -> dict[str, str]:
        return {k: v for k, v in snapshot(self.env.root).items() if not k.startswith("rec")}

    def normalized(self, text: str) -> str:
        return text.replace(str(self.env.home), "<HOME>").replace(str(self.env.root), "<ROOT>")


@pytest.fixture
def world(env, monkeypatch) -> World:
    bin_dir = make_folder(env.root / "bin", {})
    rec = make_folder(env.root / "rec", {})
    cwd = make_folder(env.root / "cwd", {})
    fake = bin_dir / "agentcellar"
    fake.write_text("#!/bin/sh\n", encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir))
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.chdir(cwd)
    monkeypatch.setattr(cli, "running_executable", lambda: fake.resolve())
    return World(env, monkeypatch, bin_dir, rec, cwd)


def claude_folder(world: World, files: dict[str, str] | None = None) -> Path:
    files = files or {"a.md": claude_text("a"), "b.md": claude_text("b")}
    return make_folder(world.env.home / ".claude" / "agents", files)


def codex_folder(world: World, files: dict[str, str] | None = None) -> Path:
    return make_folder(world.env.home / ".codex" / "agents", files or {"c.toml": codex_text("c")})


def registered(world: World) -> list[dict[str, str]]:
    import json

    if not world.env.config.exists():
        return []
    return json.loads(world.env.config.read_text(encoding="utf-8"))["sources"]


# -- R1: the plan -------------------------------------------------------------------------------


def golden_both(world: World) -> None:
    claude_folder(world, {"a.md": claude_text("a"), "b.md": claude_text("b"), "bad.md": "nope"})
    codex_folder(world)
    world.tool("claude")
    world.tool("codex")


def golden_one(world: World) -> None:
    make_folder(world.cwd / ".codex" / "agents", {"c.toml": codex_text("c")})
    world.tool("codex")


@pytest.mark.parametrize(
    ("case", "setup"),
    [("both_tools", golden_both), ("one_tool", golden_one), ("none", lambda world: None)],
)
def test_init_plan_golden(world, case, setup):
    setup(world)
    code, out, err = world.run("--dry-run")
    assert (code, err) == (0, "")
    assert world.normalized(out) == (GOLDEN / f"{case}.txt").read_text(encoding="utf-8")


def test_init_dry_run_changes_nothing(world):
    golden_both(world)
    before = world.world_snapshot()
    code, out, _ = world.run("--dry-run")
    assert code == 0 and "dry run: nothing changed" in out
    assert world.world_snapshot() == before
    assert not world.env.cellar.exists()
    assert world.adds() == []


# -- R2: folders --------------------------------------------------------------------------------


def test_init_registers_a_found_folder(world):
    folder = claude_folder(world)
    code, out, _ = world.run("--yes", "--skip-mcp")
    assert code == 0
    assert registered(world) == [{"path": str(folder), "platform": "claude"}]
    assert "2 agents, 0 skipped" in out


def test_init_skips_an_already_registered_folder(world):
    folder = claude_folder(world)
    world.env.run("sources", "add", str(folder))
    code, out, _ = world.run("--yes", "--skip-mcp")
    assert code == 0 and "already registered" in out and "nothing to do" in out
    assert len(registered(world)) == 1


def test_init_does_not_offer_an_empty_folder(world):
    make_folder(world.env.home / ".claude" / "agents", {"notes.txt": "x"})
    code, out, _ = world.run("--yes", "--skip-mcp")
    assert code == 0 and "nothing to do" in out and "notes" not in out
    assert not world.env.config.exists()


def test_init_counts_unreadable_files_as_skipped(world):
    claude_folder(world, {"a.md": claude_text("a"), "bad.md": "no frontmatter"})
    code, out, _ = world.run("--dry-run", "--skip-mcp")
    assert code == 0 and "1 agent, 1 skipped" in out


def test_init_does_not_offer_a_folder_with_both_kinds(world):
    folder = claude_folder(world, {"a.md": claude_text("a"), "c.toml": codex_text("c")})
    code, out, _ = world.run("--yes", "--skip-mcp")
    assert code == 0 and "nothing to do" in out
    assert f"agentcellar sources add {folder} --platform claude, or " in out
    assert f"agentcellar sources add {folder} --platform codex" in out
    assert "|" not in out
    assert not world.env.config.exists()


def test_a_registered_folder_with_both_kinds_is_reported_as_registered(world):
    folder = claude_folder(world, {"a.md": claude_text("a"), "c.toml": codex_text("c")})
    world.env.run("sources", "add", str(folder), "--platform", "claude")
    code, out, _ = world.run("--dry-run", "--skip-mcp")
    assert code == 0 and "already registered" in out
    assert "not offered" not in out and "add it yourself" not in out


def test_a_registered_folder_under_the_current_directory_keeps_its_label(world):
    folder = make_folder(world.cwd / ".claude" / "agents", {"a.md": claude_text("a")})
    world.env.run("sources", "add", str(folder))
    _, out, _ = world.run("--dry-run", "--skip-mcp")
    assert "(project, current directory): already registered" in out


def test_unreadable_folder_not_offered(world, monkeypatch):
    folder = claude_folder(world)
    real = init_env._kinds

    def fail(path: Path):
        if path == folder.resolve():
            raise PermissionError(13, "Permission denied")
        return real(path)

    monkeypatch.setattr(init_env, "_kinds", fail)
    code, out, _ = world.run("--yes", "--skip-mcp")
    assert code == 0 and "not offered, cannot read the folder: Permission denied" in out
    assert not world.env.config.exists()


def test_init_labels_the_current_directory_and_dedupes(world, monkeypatch):
    make_folder(world.cwd / ".claude" / "agents", {"a.md": claude_text("a")})
    codex_folder(world)
    link = world.env.root / "link"
    link.symlink_to(world.env.home / ".codex")
    monkeypatch.setenv("CODEX_HOME", str(link))
    _, out, _ = world.run("--dry-run", "--skip-mcp")
    found = [line for line in out.splitlines() if line.startswith("  folder ")]
    assert len(found) == 2  # the symlinked Codex folder is listed once, plus the one under cwd
    assert "(project, current directory)" in out


# -- ADR 0014: the locations model ----------------------------------------------------------------


def test_init_honours_codex_home_and_claude_config_dir(world, monkeypatch):
    codex = make_folder(world.env.root / "orca" / "agents", {"c.toml": codex_text("c")})
    claude = make_folder(world.env.root / "second" / "agents", {"a.md": claude_text("a")})
    monkeypatch.setenv("CODEX_HOME", str(codex.parent))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(claude.parent))
    code, out, _ = world.run("--dry-run", "--skip-mcp")
    assert code == 0
    assert f"folder {codex} (env override): codex, 1 agent" in out
    assert f"folder {claude} (env override) (inferred): claude, 1 agent" in out


def test_init_offers_a_claude_folder_above_the_current_directory_with_its_reason(world):
    make_folder(world.env.root / "repo" / ".git", {})
    folder = make_folder(world.env.root / "repo" / ".claude" / "agents", {"a.md": claude_text("a")})
    nested = make_folder(world.env.root / "repo" / "pkg" / "deep", {})
    world.monkeypatch.chdir(nested)
    code, out, _ = world.run("--dry-run", "--skip-mcp")
    assert code == 0 and f"folder {folder} (ancestor): claude, 1 agent" in out
    assert "(inferred)" not in out


def test_init_shows_a_codex_ancestor_as_inferred(world):
    make_folder(world.env.root / "repo" / ".git", {})
    folder = make_folder(world.env.root / "repo" / ".codex" / "agents", {"c.toml": codex_text("c")})
    world.monkeypatch.chdir(make_folder(world.env.root / "repo" / "pkg", {}))
    code, out, _ = world.run("--dry-run", "--skip-mcp")
    assert code == 0 and f"folder {folder} (ancestor): codex, 1 agent" in out


def test_init_does_not_look_above_the_repository_root(world):
    make_folder(world.env.root / ".claude" / "agents", {"a.md": claude_text("a")})
    make_folder(world.env.root / "repo" / ".git", {})
    world.monkeypatch.chdir(make_folder(world.env.root / "repo" / "pkg", {}))
    _, out, _ = world.run("--dry-run", "--skip-mcp")
    assert "nothing to do" in out


def test_init_counts_agents_in_subfolders_and_registers_such_a_folder(world):
    folder = claude_folder(world, {"a.md": claude_text("a")})
    make_folder(folder / "team", {"b.md": claude_text("b")})
    code, out, _ = world.run("--yes", "--skip-mcp")
    assert code == 0 and "2 agents, 0 skipped" in out
    assert registered(world) == [{"path": str(folder), "platform": "claude"}]


def test_init_offers_a_claude_folder_that_only_has_subfolders(world):
    folder = make_folder(world.env.home / ".claude" / "agents" / "team", {"b.md": claude_text("b")})
    _, out, _ = world.run("--dry-run", "--skip-mcp")
    assert f"folder {folder.parent} (user): claude, 1 agent" in out


# -- R3: MCP registration -----------------------------------------------------------------------


def test_tool_not_installed(world):
    code, out, _ = world.run("--yes")
    assert code == 0 and "tool claude: not found" in out and "nothing to do" in out
    assert world.calls() == []


def test_tool_installed_and_not_registered(world):
    world.tool("claude")
    code, out, _ = world.run("--yes")
    assert code == 0
    assert world.adds() == [ADD_CLAUDE]
    assert f"1. register agentcellar with claude: {ADD_CLAUDE}" in out


def test_tool_already_registered(world):
    world.tool("codex", registered=True)
    code, out, _ = world.run("--yes")
    assert code == 0 and "agentcellar is registered" in out and "nothing to do" in out
    assert world.adds() == []


def test_registration_fails(world):
    world.tool("codex", add_exit=3, noise="permission denied")
    code, out, _ = world.run("--yes")
    assert code == 1
    assert "failed: register agentcellar with codex" in out and "permission denied" in out
    assert "undo:" not in out and "nothing changed" in out


def test_list_fails_so_the_tool_says_it_cannot_tell(world):
    world.tool("claude", list_exit=2, noise="list is broken")
    code, out, _ = world.run("--yes")
    assert code == 0
    assert "cannot tell if agentcellar is registered (list is broken)" in out
    assert world.adds() == [ADD_CLAUDE]


def test_temporary_environment_offers_no_registration(world, monkeypatch):
    world.tool("claude")
    elsewhere = world.env.root / "uvx-env" / "agentcellar"
    monkeypatch.setattr(cli, "running_executable", lambda: elsewhere)
    code, out, _ = world.run("--yes")
    assert code == 0 and "nothing to do" in out
    assert "temporary environment" in out
    assert "uv tool install git+https://github.com/antoniorcjr0/agentcellar" in out
    assert world.adds() == []


def test_agentcellar_not_on_the_path_is_the_same_case(world):
    world.tool("claude")
    (world.bin / "agentcellar").unlink()
    code, out, _ = world.run("--yes")
    assert code == 0 and "uv tool install" in out and world.adds() == []


# -- R4: idempotent and reversible --------------------------------------------------------------


def test_init_yes_twice_second_run_is_noop(world):
    claude_folder(world)
    world.tool("claude")
    world.tool("codex")
    assert world.run("--yes")[0] == 0
    config = world.env.config
    before = (config.read_bytes(), config.stat().st_mtime_ns)
    adds = len(world.adds())
    code, out, _ = world.run("--yes")
    assert code == 0 and "nothing to do" in out
    assert len(world.adds()) == adds == 2
    assert (config.read_bytes(), config.stat().st_mtime_ns) == before


def test_summary_lists_undo_commands(world):
    folder = claude_folder(world)
    world.tool("claude")
    world.tool("codex")
    code, out, _ = world.run("--yes")
    assert code == 0
    assert f"undo: agentcellar sources remove {shlex.quote(str(folder))}" in out
    assert "undo: claude mcp remove agentcellar --scope user" in out
    assert "undo: codex mcp remove agentcellar" in out


# -- R5: safety ---------------------------------------------------------------------------------


def test_init_writes_only_in_home(world):
    claude_folder(world)
    codex_folder(world)
    make_folder(world.cwd / ".claude" / "agents", {"x.md": claude_text("x")})
    world.tool("claude")
    world.tool("codex")
    before = world.world_snapshot()
    assert world.run("--yes")[0] == 0
    after = world.world_snapshot()
    changed = {k for k in after if before.get(k) != after[k]} | (set(before) - set(after))
    assert changed == {"cellar", "cellar/sources.json"}


def test_init_without_confirmation_changes_nothing(world):
    claude_folder(world)
    world.tool("claude")
    before = world.world_snapshot()
    for answer in ("", "n\nn\n", "yes\n", "Y\n", "\n\n"):
        code, out, _ = world.run(stdin=answer, tty=True)
        assert code == 0 and "nothing changed" in out
        assert world.world_snapshot() == before
    assert world.adds() == []


def test_hostile_names_and_output(world):
    evil = make_folder(world.env.root / f"evil{HOSTILE}dir", {})
    make_folder(evil / ".claude" / "agents", {"a.md": claude_text("a")})
    world.monkeypatch.chdir(evil)
    world.tool("claude", add_exit=1, noise=HOSTILE)
    world.tool("codex", list_exit=1, noise=HOSTILE)
    code, out, err = world.run("--yes")
    assert code == 1
    for text in (out, err):
        assert "\x1b" not in text and "\r" not in text and "\x07" not in text
    assert "not offered, its path has a control character" in out
    assert "pwned" in out  # the text is shown, as plain text


def test_init_never_uses_a_shell(world, monkeypatch):
    world.tool("claude")
    calls = []
    real = subprocess.run

    def spy(*args, **kwargs):
        calls.append((args, kwargs))
        return real(*args, **kwargs)

    monkeypatch.setattr(init_env.subprocess, "run", spy)
    assert world.run("--yes")[0] == 0
    assert len(calls) == 2  # list, then add
    for args, kwargs in calls:
        assert isinstance(args[0], list) and not kwargs.get("shell")
    forbidden = []
    for path in SRC.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.keyword) and node.arg == "shell":
                forbidden.append(f"{path.name}: shell=")
            if isinstance(node, ast.Attribute) and node.attr in {"system", "popen"}:
                if isinstance(node.value, ast.Name) and node.value.id == "os":
                    forbidden.append(f"{path.name}: os.{node.attr}")
    assert forbidden == []


def test_a_corrupt_configuration_is_reported_and_left_alone(world):
    claude_folder(world)
    world.env.cellar.mkdir()
    world.env.config.write_text("{not json", encoding="utf-8")
    code, _, err = world.run("--yes")
    assert code == 1 and "cannot read the configuration file" in err
    assert world.env.config.read_text(encoding="utf-8") == "{not json"


# -- R6: non-interactive use --------------------------------------------------------------------


def test_no_terminal_no_yes_exits_1(world):
    claude_folder(world)
    world.tool("claude")
    before = world.world_snapshot()
    code, out, _ = world.run()
    assert code == 1
    assert "Steps" in out and "run with --yes or in a terminal" in out
    assert world.world_snapshot() == before and world.adds() == []


def test_yes_continues_after_failed_step(world):
    folder = claude_folder(world)
    world.tool("claude", add_exit=1, noise="boom")
    world.tool("codex")
    code, out, _ = world.run("--yes")
    assert code == 1
    assert registered(world) == [{"path": str(folder), "platform": "claude"}]
    assert world.adds() == [ADD_CLAUDE, ADD_CODEX]
    assert "failed: register agentcellar with claude" in out and "boom" in out


def test_each_step_is_confirmed_on_its_own(world):
    claude_folder(world)
    world.tool("claude")
    code, out, _ = world.run(stdin="y\nn\n", tty=True)
    assert code == 0
    assert "[1/2] " in out and "[2/2] " in out and "Proceed? [y/N] " in out
    assert len(registered(world)) == 1 and world.adds() == []
    assert "skipped: register agentcellar with claude" in out


def test_skip_flags_remove_their_steps_and_say_so(world):
    claude_folder(world)
    world.tool("claude")
    code, out, _ = world.run("--dry-run", "--skip-sources")
    assert "folders: skipped (--skip-sources)" in out and "1. register agentcellar" in out
    code, out, _ = world.run("--dry-run", "--skip-mcp")
    assert "tools: skipped (--skip-mcp)" in out and "1. register " in out
    assert world.calls() == ["claude mcp list"]  # only the first run asked a tool
