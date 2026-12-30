# ruff: noqa: F811
"""`agentcellar init` with the map: roots, scan, proposal, selection, registration (ADR 0017 D10).

The fake tools of `test_init.py` are the only programs on the PATH; no real tool is run.
"""

import json
import os
import time
from pathlib import Path

import pytest

from agentcellar import cli
from conftest import claude_text, codex_text, make_folder
from test_init import ADD_CLAUDE, HOSTILE, World, registered, world  # noqa: F401
from test_scan import agents, typical, worktrees

GOLDEN = Path(__file__).parent / "golden" / "init_map"


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    monkeypatch.setattr(cli, "clock", lambda: 0.0)


def check(world: World, name: str, text: str) -> None:
    shown = world.normalized(text)
    path = GOLDEN / f"{name}.txt"
    if os.environ.get("UPDATE_GOLDEN") == "1":
        path.parent.mkdir(exist_ok=True)
        path.write_text(shown, encoding="utf-8")
    assert shown == path.read_text(encoding="utf-8")


def paths(world: World) -> list[str]:
    return [s["path"] for s in registered(world)]


def init(world: World, *args: str, stdin: str = "", tty: bool = False) -> tuple[int, str, str]:
    return world.run(*args, stdin=stdin, tty=tty, scan=True)


# -- R1: roots and scan ------------------------------------------------------------------------


def test_dry_run_golden_shows_the_map_the_proposal_and_the_plan(world):
    work = typical(world.env)
    code, out, err = init(world, "--dry-run", "--skip-mcp", "--roots", str(work))
    assert (code, err) == (0, "")
    check(world, "dry_run", out)
    assert not world.env.cellar.exists() and "dry run: nothing changed" in out


def test_the_map_shows_the_elapsed_time(world):
    work = typical(world.env)
    _, out, _ = init(world, "--dry-run", "--skip-mcp", "--roots", str(work))
    assert "Scanned 1 root(s) in 0.0s" in out


def test_two_roots_with_the_flag(world):
    first = agents(make_folder(world.env.root / "r1" / "p1", {}), {"a.md": claude_text("a")})
    second = agents(make_folder(world.env.root / "r2" / "p2", {}), {"b.md": claude_text("b")})
    roots = [str(first.parent.parent.parent), str(second.parent.parent.parent)]
    code, out, _ = init(world, "--yes", "--skip-mcp", "--roots", *roots)
    assert code == 0
    assert sorted(paths(world)) == sorted([str(first), str(second)])


def test_a_root_that_is_not_a_folder_exits_2_and_changes_nothing(world):
    code, _, err = init(world, "--yes", "--roots", str(world.env.root / "missing"))
    assert code == 2 and "is not a folder" in err and not world.env.cellar.exists()


def test_yes_without_roots_scans_the_detected_ones(world):
    project = agents(
        make_folder(world.env.home / "Projects" / "app", {}), {"a.md": claude_text("a")}
    )
    code, out, _ = init(world, "--yes", "--skip-mcp")
    assert code == 0 and paths(world) == [str(project)]
    assert f"  {world.env.home / 'Projects'}\n" in out


def test_the_prompt_accepts_the_detected_roots_with_enter(world):
    project = agents(
        make_folder(world.env.home / "Projects" / "app", {}), {"a.md": claude_text("a")}
    )
    code, out, _ = init(world, "--skip-mcp", stdin="\nall\ny\n", tty=True)
    assert code == 0 and paths(world) == [str(project)]
    assert "Folders to scan for agents (read only):" in out and "Press Enter to accept" in out


def test_the_prompt_takes_typed_roots_and_asks_again_on_a_bad_one(world):
    work = typical(world.env)
    missing = world.env.root / "nope"
    answer = f"{missing}\n'unterminated\n{work}\nall\n"
    code, out, _ = init(world, "--skip-mcp", stdin=answer, tty=True)
    assert code == 0 and "not a folder:" in out and "cannot read that answer" in out
    assert str(work / "app" / ".claude" / "agents") in paths(world)


def test_a_typed_root_may_hold_spaces_when_quoted(world):
    spaced = make_folder(world.env.root / "my work" / "app", {})
    folder = agents(spaced, {"a.md": claude_text("a")})
    answer = f"'{spaced.parent}'\nall\ny\n"
    assert init(world, "--skip-mcp", stdin=answer, tty=True)[0] == 0
    assert paths(world) == [str(folder)]


def test_no_terminal_without_yes_refuses_and_changes_nothing(world):
    work = typical(world.env)
    before = world.world_snapshot()
    code, out, _ = init(world, "--skip-mcp", "--roots", str(work))
    assert code == 1 and "run with --yes or in a terminal" in out
    assert "Proposed folders" in out and world.world_snapshot() == before


def test_end_of_input_at_the_roots_prompt_changes_nothing(world):
    typical(world.env)
    before = world.world_snapshot()
    code, out, _ = init(world, stdin="", tty=True)
    assert code == 0 and "nothing changed" in out and world.world_snapshot() == before


def test_the_table_shows_50_projects_and_the_list_shows_all(world):
    work = make_folder(world.env.root / "many", {})
    for n in range(52):
        agents(work / f"p{n:02d}", {"a.md": claude_text("a")})
    _, out, _ = init(world, "--dry-run", "--skip-mcp", "--verbose", "--roots", str(work))
    table = out.split("Relations")[0]
    assert table.count("worktree copies") == 50 and "  and 2 more\n" in table
    assert "worktree copies" not in init(world, "--dry-run", "--skip-mcp", "--roots", str(work))[1]
    assert out.count("(project)") == 52 and "  52. " in out


def test_dry_run_runs_no_program_and_says_the_tools_were_not_checked(world):
    world.tool("claude")
    world.tool("codex")
    work = typical(world.env)
    code, out, _ = init(world, "--dry-run", "--roots", str(work))
    assert code == 0 and world.calls() == []
    assert "tool claude: found at" in out and "not checked in a dry run" in out


def test_the_current_project_outside_the_roots_is_offered_and_can_be_dropped(world):
    projects = make_folder(world.env.home / "Projects", {})
    app = make_folder(world.env.root / "elsewhere" / "app" / ".git", {}).parent
    folder = agents(app, {"a.md": claude_text("a")})
    world.monkeypatch.chdir(app)
    code, out, _ = init(world, "--skip-mcp", stdin="\nnone\n", tty=True)
    assert f"  {projects}\n  {app}\n" in out and "Proposed folders" in out
    assert paths(world) == []  # offered, but nothing registered without a typed answer
    code, out, _ = init(world, "--skip-mcp", stdin=f"{projects}\n", tty=True)
    assert code == 0 and paths(world) == [] and str(folder) not in out


def test_roots_with_skip_scan_warns(world):
    work = typical(world.env)
    _, _, err = init(world, "--dry-run", "--skip-mcp", "--skip-scan", "--roots", str(work))
    assert "--roots is ignored" in err


def test_skip_sources_does_not_scan(world):
    typical(world.env)
    _, out, _ = init(world, "--dry-run", "--skip-sources", "--skip-mcp")
    assert "Roots" not in out and "folders: skipped (--skip-sources)" in out


# -- R2: proposal and selection ----------------------------------------------------------------


def numbered(out: str) -> list[str]:
    block = out.split("Proposed folders", 1)[1].split("\n\n")[0]
    return [line for line in block.splitlines() if line[:3].strip().rstrip(".").isdigit()]


def test_one_folder_per_project_and_never_a_worktree_copy(world):
    work = worktrees(world.env)
    _, out, _ = init(world, "--dry-run", "--skip-mcp", "--roots", str(work))
    lines = numbered(out)
    assert len(lines) == 2  # the main worktree of `team` and the inferred canonical of `orphan`
    assert all("team-wt" not in line and "/w2/" not in line for line in lines)
    init(world, "--yes", "--skip-mcp", "--roots", str(work))
    assert not [p for p in paths(world) if "team-wt" in p or "/w2/" in p]


def test_an_empty_folder_is_not_proposed(world):
    work = make_folder(world.env.root / "work", {})
    make_folder(work / "app" / ".claude" / "agents", {"notes.txt": "x"})
    make_folder(work / "app" / ".git", {})
    _, out, _ = init(world, "--yes", "--skip-mcp", "--roots", str(work))
    assert not numbered(out) and not world.env.config.exists()


def test_a_registered_folder_is_shown_as_registered_and_not_proposed_again(world):
    work = typical(world.env)
    done = work / "app" / ".claude" / "agents"
    world.env.run("sources", "add", str(done))
    _, out, _ = init(world, "--dry-run", "--skip-mcp", "--roots", str(work))
    assert f"{done} (project): 2 agents: already registered" in out
    assert all(str(done) not in line for line in numbered(out))
    assert init(world, "--yes", "--skip-mcp", "--roots", str(work))[0] == 0
    assert paths(world).count(str(done)) == 1


ANSWERS = {
    "all": "all\n",
    "default": "\n",  # Enter alone registers nothing
    "global": "global\n",
    "none": "none\n",
    "numbers": "2, 4\n",
    "retry": "9\nabc\n0\n1 1\n",
}


@pytest.mark.parametrize("case", ANSWERS)
def test_answers_golden(world, case):
    work = typical(world.env)
    code, out, err = init(world, "--skip-mcp", "--roots", str(work), stdin=ANSWERS[case], tty=True)
    assert (code, err) == (0, "")
    check(world, f"answer_{case}", out)


def test_each_answer_registers_the_right_folders(world):
    work = typical(world.env)
    home_claude, home_codex = (
        world.env.home / ".claude" / "agents",
        world.env.home / ".codex" / "agents",
    )
    app = [work / "app" / ".claude" / "agents", work / "app" / ".codex" / "agents"]
    plain = work / "plain" / ".claude" / "agents"
    everything = {str(p) for p in (home_claude, home_codex, *app, plain)}
    expected = {
        "all": everything,
        "global": {str(home_claude), str(home_codex)},
        "none": set(),
        "numbers": {str(home_codex), str(app[1])},
    }
    for case, want in expected.items():
        if world.env.cellar.exists():
            world.env.config.unlink(missing_ok=True)
        code, _, _ = init(world, "--skip-mcp", "--roots", str(work), stdin=ANSWERS[case], tty=True)
        assert code == 0 and set(paths(world)) == want, case


def test_invalid_answers_are_asked_again_and_never_crash(world):
    work = typical(world.env)
    stdin = "\x00\n-1\n1.5\n1 2 99\nall nothing\n²\nnone\n"
    code, out, err = init(world, "--skip-mcp", "--roots", str(work), stdin=stdin, tty=True)
    assert code == 0 and err == "" and out.count("not understood") == 6
    assert not world.env.config.exists()


def test_end_of_input_at_the_selection_changes_nothing(world):
    work = typical(world.env)
    before = world.world_snapshot()
    code, out, _ = init(world, "--roots", str(work), stdin="", tty=True)
    assert code == 0 and "nothing changed" in out and world.world_snapshot() == before


def test_a_folder_with_a_control_character_is_not_offered(world):
    evil = make_folder(world.env.root / f"evil{HOSTILE}dir", {})
    agents(evil / "app", {"a.md": claude_text("a")})
    code, out, _ = init(world, "--yes", "--skip-mcp", "--roots", str(evil))
    assert code == 0 and "not offered, its path has a control character" in out
    assert "\x1b" not in out and "\r" not in out and not world.env.config.exists()


def test_a_codex_project_folder_shows_the_trust_warning(world):
    work = make_folder(world.env.root / "work" / "app" / ".git", {}).parent.parent
    agents(work / "app", {"c.toml": codex_text("c")}, ".codex")
    _, out, _ = init(world, "--dry-run", "--skip-mcp", "--roots", str(work))
    assert "Codex ignores the agents in this folder until the project is trusted" in out


# -- R3: registration and the cellar -----------------------------------------------------------


def test_registering_writes_only_in_the_home_and_through_sources_add(world, monkeypatch):
    work = typical(world.env)
    seen = []
    real = cli.execute

    def spy(step, home):
        seen.append(step.kind)
        return real(step, home)

    monkeypatch.setattr(cli, "execute", spy)
    before = world.world_snapshot()
    assert init(world, "--yes", "--skip-mcp", "--roots", str(work))[0] == 0
    after = world.world_snapshot()
    changed = {k for k in after if before.get(k) != after[k]} | (set(before) - set(after))
    assert changed == {"cellar", "cellar/sources.json"} and seen == ["source"] * 5


def test_without_confirmation_nothing_changes_in_the_new_flow(world):
    work = typical(world.env)
    world.tool("claude")
    before = world.world_snapshot()
    for answer in ("", "n\nn\n", "yes\n", "y\n", "\n\n", "none\n"):
        code, out, _ = init(world, "--roots", str(work), stdin=answer, tty=True)
        assert code == 0 and "nothing changed" in out, answer
        assert world.world_snapshot() == before
    assert world.adds() == []


def test_the_mcp_step_keeps_its_own_confirmation(world):
    work = typical(world.env)
    world.tool("claude")
    code, out, _ = init(world, "--roots", str(work), stdin="global\nn\n", tty=True)
    assert code == 0 and len(registered(world)) == 2 and world.adds() == []
    assert "[3/3] register agentcellar with claude" in out
    code, _, _ = init(world, "--roots", str(work), stdin="none\ny\n", tty=True)
    assert world.adds() == [ADD_CLAUDE]


def test_the_summary_counts_agents_and_projects_and_says_what_is_next(world):
    work = typical(world.env)
    _, out, _ = init(world, "--yes", "--skip-mcp", "--roots", str(work))
    assert "Registered 5 folders (2 projects), 5 agents (7 files). Undo all:" in out
    assert "undo:" not in out and "register " not in out.split("Proposed")[1].split("Registered")[0]
    assert out.rstrip().endswith("Next: agentcellar list, agentcellar ui")


def test_a_second_run_proposes_nothing(world):
    work = typical(world.env)
    init(world, "--yes", "--skip-mcp", "--roots", str(work))
    before = world.env.config.read_bytes()
    code, out, _ = init(world, "--yes", "--skip-mcp", "--roots", str(work))
    assert code == 0 and "nothing to do" in out and world.env.config.read_bytes() == before


def test_sixty_folders_of_fifty_agents_register_and_list_quickly(world, monkeypatch):
    work = make_folder(world.env.root / "big", {})
    for n in range(60):
        agents(work / f"p{n:02d}", {f"a{i}.md": claude_text(f"a{n}x{i}") for i in range(50)})
    start = time.monotonic()
    assert init(world, "--yes", "--skip-mcp", "--roots", str(work))[0] == 0
    code, out, _ = world.env.run("list", "--json")
    elapsed = time.monotonic() - start
    assert (
        code == 0 and len(registered(world)) == 60 and json.loads(out)["summary"]["claude"] == 3000
    )
    assert elapsed < 30, f"{elapsed:.1f}s"  # heuristic bound; 12.6 s measured alone


# -- ADR 0028: summary first, the list once, paths only with --verbose -------------------------


def test_init_with_worktrees_prints_the_summary_first_and_each_folder_once(world):
    work = worktrees(world.env)
    before = world.world_snapshot()
    code, out, err = init(world, "--dry-run", "--skip-mcp", "--roots", str(work))
    assert (code, err) == (0, "") and world.world_snapshot() == before
    assert out.startswith("Summary\n  1 root, 2 projects, 0 global agents\n")
    assert "4 worktree copies not proposed (see scan)" in out
    assert out.count(str(work / "team" / ".claude" / "agents")) == 1
    assert "team-wt" not in out and "Relations" not in out
    assert out.count("dry run: nothing changed") == 1


def test_init_verbose_restores_the_detail_and_the_paths(world):
    work = worktrees(world.env)
    _, out, _ = init(world, "--dry-run", "--skip-mcp", "--verbose", "--roots", str(work))
    assert "Relations" in out and str(work / "team-wt" / ".claude" / "agents" / "y.md") in out
    assert out.index("Relations") < out.index("Proposed folders")


def test_init_asks_once_and_the_result_is_one_line(world):
    work = typical(world.env)
    code, out, _ = init(world, "--skip-mcp", "--roots", str(work), stdin="all\n", tty=True)
    assert code == 0 and out.count("Register which folders?") == 1
    assert "[y/N]" not in out and "undo:" not in out


def test_init_verbose_prints_the_undo_of_each_folder(world):
    work = typical(world.env)
    code, out, _ = init(
        world, "--skip-mcp", "--verbose", "--roots", str(work), stdin="all\n", tty=True
    )
    assert code == 0 and out.count("undo: agentcellar sources remove") == 5
