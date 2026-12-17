"""The task set, the graders, the statistics and `eval init` (ADR 0022). Starts no real tool."""

import re
import time
from fractions import Fraction
from pathlib import Path

import pytest

from agentcellar import eval_live
from agentcellar.eval_files import WorkspaceFiles, tasks_path, workspace_source
from agentcellar.tasks import (
    MAX_TEXT,
    SKELETON,
    Grader,
    TaskSetError,
    TaskStats,
    grade,
    mean_rate,
    parse_tasks,
    select,
    task_stats,
)
from conftest import claude_text, codex_text, make_folder, snapshot

FIXTURE = Path(__file__).parent / "fixtures" / "tasks"
OK = {"id": "one", "prompt": "Do it.", "workspace": "ws", "graders": [{"output_contains": "x"}]}


def doc(*tasks: str) -> bytes:
    return ("tasks:\n" + "".join(tasks)).encode("utf-8")


def task_yaml(**changes: str) -> str:
    fields = {
        "id": "one",
        "prompt": '"Do it."',
        "workspace": "ws",
        "graders": '[{output_contains: "x"}]',
        **changes,
    }
    items = [f"{k}: {v}" for k, v in fields.items() if v is not None]
    return "  - " + items[0] + "\n" + "".join(f"    {item}\n" for item in items[1:])


def test_tasks_loader_valid():
    loaded = parse_tasks(
        doc(
            task_yaml(),
            task_yaml(id="two", rubric='"A human judges the tone."', graders="[]"),
            task_yaml(
                id="three",
                graders='[{file_exists: "a.txt"}, {file_contains: {path: a.txt, text: hi}}, '
                "{file_matches: {path: a.txt, pattern: 'h.'}}, {output_matches: 'x+'}, "
                "{command_exits_zero: [test, -f, a.txt]}]",
            ),
        )
    )
    assert [t.id for t in loaded.tasks] == ["one", "two", "three"]
    assert [t.scored for t in loaded.tasks] == [True, False, True]
    assert loaded.tasks[1].rubric == "A human judges the tone."
    assert loaded.tasks[2].commands == [("test", "-f", "a.txt")]
    assert len(loaded.sha256) == 64


def test_tasks_loader_skeleton_is_valid():
    assert len(parse_tasks(SKELETON.encode("utf-8")).tasks) == 1


@pytest.mark.parametrize(
    ("data", "fragment"),
    [
        (b"- id: a\n", "mapping with one key"),
        (b"tasks: []\n", "no tasks"),
        (b"tasks: []\nother: 1\n", "mapping with one key"),
        (b"tasks: [", "not valid YAML"),
        (b"\xff\xfe", "not UTF-8"),
        (b"tasks:\n  - &a {id: one}\n", "anchor or alias"),
        (b"tasks:\n  - *a\n", "anchor or alias"),
        (doc(task_yaml(), task_yaml()), "task 2 (one): the id repeats"),
        (doc(task_yaml(extra="1")), "task 1 (one): unknown key extra"),
        (doc(task_yaml(id="'a b'")), "task 1: `id` must be"),
        (doc(task_yaml(prompt='"a\\u0007b"')), "task 1 (one): `prompt` has a control character"),
        (doc(task_yaml(prompt='""')), "`prompt` must be a non-empty string"),
        (doc(task_yaml(workspace=None)), "`workspace` must be a non-empty string"),
        (doc(task_yaml(graders="[]")), "needs `graders`"),
        (doc(task_yaml(graders="{a: b}")), "`graders` must be a list"),
        (doc(task_yaml(graders="[{nope: x}]")), "task 1 (one), grader 1: unknown grader nope"),
        (doc(task_yaml(graders="[{output_contains: a, file_exists: b}]")), "one key"),
        (doc(task_yaml(graders="[{file_contains: {path: a}}]")), "exactly path, text"),
        (doc(task_yaml(graders="[{output_matches: '(['}]")), "regular expression"),
        (doc(task_yaml(graders="[{file_matches: {path: a, pattern: '*'}}]")), "regular expression"),
        (doc(task_yaml(graders="[{command_exits_zero: 'echo hi'}]")), "list of strings, not text"),
        (doc(task_yaml(graders="[{command_exits_zero: []}]")), "needs 1 to"),
        (doc(task_yaml(graders="[{command_exits_zero: [a, 1]}]")), "must be a non-empty string"),
        (doc(task_yaml(graders="[{output_contains: ''}]")), "non-empty string"),
        (doc(task_yaml(rubric="''")), "`rubric` must be a non-empty string"),
        (b"tasks:\n" + b"  - {id: a, x: [[[[[[[1]]]]]]]}\n", "nested too deeply"),
    ],
)
def test_tasks_loader_errors_name_the_task(data, fragment):
    with pytest.raises(TaskSetError, match=re.escape(fragment)):
        parse_tasks(data)


def test_tasks_loader_size_limits():
    with pytest.raises(TaskSetError, match="larger than 256 KB"):
        parse_tasks(b"tasks: []\n" + b"#" * (256 * 1024))
    many = "".join(task_yaml(id=f"t{n}") for n in range(101))
    with pytest.raises(TaskSetError, match="more than 100 tasks"):
        parse_tasks(doc(many))
    assert len(parse_tasks(doc("".join(task_yaml(id=f"t{n}") for n in range(100)))).tasks) == 100


@pytest.mark.parametrize(
    "workspace",
    ["../escape", "/etc", "a/../../b", "a\\\\b", "C:data", ".", "./", "''"],
)
def test_tasks_hostile_workspace_path(workspace):
    with pytest.raises(TaskSetError):
        parse_tasks(doc(task_yaml(workspace=workspace)))


def test_tasks_hostile_workspace_on_disk(tmp_path):
    base = make_folder(tmp_path / "set", {})
    outside = make_folder(tmp_path / "outside", {"secret.txt": "s"})
    (base / "up").symlink_to(outside)
    good = make_folder(base / "good", {"a.txt": "a"})
    assert workspace_source(base, "good") == good.resolve()
    with pytest.raises(TaskSetError, match="not a folder inside"):
        workspace_source(base, "up")
    with pytest.raises(TaskSetError, match="not a folder inside"):
        workspace_source(base, "missing")
    (good / "link").symlink_to(outside / "secret.txt")
    with pytest.raises(TaskSetError, match="holds a link"):
        workspace_source(base, "good")


def test_select_keeps_set_order_and_names_a_missing_id():
    loaded = parse_tasks(doc(task_yaml(id="a"), task_yaml(id="b"), task_yaml(id="c")))
    assert [t.id for t in select(loaded.tasks, ["c", "a"])] == ["a", "c"]
    assert len(select(loaded.tasks, None)) == 3
    with pytest.raises(TaskSetError, match="'z'"):
        select(loaded.tasks, ["a", "z"])


def test_demo_tasks_load():
    loaded = parse_tasks((FIXTURE / "tasks.yml").read_bytes())
    assert [t.id for t in loaded.tasks] == [
        "report-colour",
        "report-count",
        "report-city",
        "report-planet",
    ]
    assert all(t.scored for t in loaded.tasks)
    for task in loaded.tasks:
        assert (workspace_source(FIXTURE, task.workspace) / "notes.txt").is_file()
    assert (FIXTURE / "fact-reporter.md").is_file()


# -- graders ----------------------------------------------------------------------------------


class Spy:
    """A `Files` view that records the paths it is asked for."""

    def __init__(self) -> None:
        self.asked: list[str] = []

    def read(self, relative: str, limit: int) -> bytes | None:
        self.asked.append(relative)
        return b"data"


def never(args):
    raise AssertionError("a command ran")


@pytest.fixture
def work(tmp_path):
    return make_folder(tmp_path / "work", {"a.txt": "hello world\n", "empty.txt": ""})


def verdict(grader: Grader, final: str, work: Path, run=never) -> bool:
    return grade(grader, final, WorkspaceFiles(work), run).passed


@pytest.mark.parametrize(
    ("grader", "final", "expected"),
    [
        (Grader("output_contains", "blue"), "the sky is blue", True),
        (Grader("output_contains", "blue"), "the sky is red", False),
        (Grader("output_matches", r"\b42\b"), "there are 42 apples", True),
        (Grader("output_matches", r"\b42\b"), "there are 420 apples", False),
        (Grader("file_exists", "a.txt"), "", True),
        (Grader("file_exists", "empty.txt"), "", True),
        (Grader("file_exists", "b.txt"), "", False),
        (Grader("file_contains", "hello", "a.txt"), "", True),
        (Grader("file_contains", "bye", "a.txt"), "", False),
        (Grader("file_contains", "x", "b.txt"), "", False),
        (Grader("file_matches", r"w\w+d", "a.txt"), "", True),
        (Grader("file_matches", r"^w", "a.txt"), "", False),
    ],
)
def test_grader_each_type_pass_and_fail(work, grader, final, expected):
    assert verdict(grader, final, work) is expected


def test_grader_command_uses_the_exit_code(work):
    seen = []

    def run(args):
        seen.append(args)
        return 0 if args[0] == "good" else 2 if args[0] == "bad" else None

    for program, expected, detail in (
        ("good", True, ""),
        ("bad", False, "exit code 2"),
        ("lost", False, "did not finish"),
    ):
        result = grade(Grader("command_exits_zero", command=(program, "x")), "", Spy(), run)
        assert result.passed is expected and detail in result.detail
    assert seen[0] == ("good", "x")


def test_grader_hostile_paths_are_never_read(work, tmp_path):
    (tmp_path / "secret.txt").write_text("the secret", encoding="utf-8")
    (work / "up.txt").symlink_to(tmp_path / "secret.txt")
    spy = Spy()
    for path in (
        "../secret.txt",
        str(tmp_path / "secret.txt"),
        "a/../../secret.txt",
        "C:x",
        "a\\b",
    ):
        for kind in ("file_exists", "file_contains", "file_matches"):
            grader = (
                Grader(kind, "the secret", path) if kind != "file_exists" else Grader(kind, path)
            )
            result = grade(grader, "", spy, never)
            assert not result.passed and "leaves the workspace" in result.detail
    assert spy.asked == []
    for kind in ("file_exists", "file_contains", "file_matches"):
        grader = (
            Grader(kind, "secret", "up.txt") if kind != "file_exists" else Grader(kind, "up.txt")
        )
        assert verdict(grader, "", work) is False  # a link that leaves the workspace


def test_grader_a_link_inside_the_workspace_is_read(work):
    (work / "inside.txt").symlink_to(work / "a.txt")
    assert verdict(Grader("file_contains", "hello", "inside.txt"), "", work)


def test_grader_a_folder_is_not_a_file(work):
    (work / "dir").mkdir()
    assert verdict(Grader("file_exists", "dir"), "", work) is False


def test_grader_input_is_cut_to_20_kb(work):
    (work / "big.txt").write_text("a" * MAX_TEXT + "needle", encoding="utf-8")
    assert verdict(Grader("file_contains", "needle", "big.txt"), "", work) is False
    assert verdict(Grader("file_matches", "a+$", "big.txt"), "", work) is True
    assert verdict(Grader("output_contains", "needle"), "a" * MAX_TEXT + "needle", work) is False
    assert verdict(Grader("output_contains", "a"), "a" * MAX_TEXT + "needle", work) is True


def test_grader_command_has_no_shell(tmp_path):
    here = make_folder(tmp_path / "here", {})
    assert eval_live.run_command(["true", ";", "touch", "x"], here) == 0
    assert eval_live.run_command(["true", "&&", "touch", "x", "$(touch x)"], here) == 0
    assert list(here.iterdir()) == []
    assert eval_live.run_command(["false"], here) == 1
    assert eval_live.run_command(["agentcellar-no-such-program"], here) is None


def test_grader_command_timeout_kills(tmp_path, monkeypatch):
    monkeypatch.setattr(eval_live, "COMMAND_TIMEOUT", 1)
    started = time.monotonic()
    assert eval_live.run_command(["sleep", "30"], make_folder(tmp_path / "w", {})) is None
    assert time.monotonic() - started < 10


def test_grader_command_runs_in_the_workspace(work):
    assert eval_live.run_command(["test", "-f", "a.txt"], work) == 0
    assert eval_live.run_command(["test", "-f", "b.txt"], work) == 1


# -- statistics -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("outcomes", "c", "n", "rate", "at_k", "hat_k"),
    [
        ([False, False, False], 0, 3, Fraction(0), False, False),
        ([True, True, True], 3, 3, Fraction(1), True, True),
        ([True, False, True], 2, 3, Fraction(2, 3), True, False),
        ([True], 1, 1, Fraction(1), True, True),
        ([False], 0, 1, Fraction(0), False, False),
    ],
)
def test_stats_golden(outcomes, c, n, rate, at_k, hat_k):
    s = task_stats(outcomes)
    assert (s.passed, s.trials, s.rate, s.at_k, s.hat_k) == (c, n, rate, at_k, hat_k)


def test_stats_mean_rate_and_not_rated():
    assert mean_rate([TaskStats(3, 3), TaskStats(0, 3), TaskStats(3, 3), TaskStats(2, 3)]) == (
        Fraction(2, 3)
    )
    assert mean_rate([TaskStats(1, 1), TaskStats(0, 1)]) == Fraction(1, 2)
    assert mean_rate([]) is None


# -- eval init --------------------------------------------------------------------------------


@pytest.fixture
def one_agent(env):
    folder = make_folder(env.root / "src", {"fact-reporter.md": claude_text("fact-reporter")})
    assert env.run("sources", "add", str(folder))[0] == 0
    env.target = tasks_path(env.cellar, "claude", "fact-reporter")
    return env


def test_init_writes_skeleton(one_agent):
    env = one_agent
    code, out, err = env.run("eval", "init", "fact-reporter")
    assert (code, err) == (0, "") and "written:" in out and "eval run fact-reporter" in out
    assert env.target.read_text(encoding="utf-8") == SKELETON
    assert env.target.parent.parent.name == "claude"
    assert len(parse_tasks(env.target.read_bytes()).tasks) == 1


def test_init_never_overwrites(one_agent):
    env = one_agent
    assert env.run("eval", "init", "fact-reporter")[0] == 0
    env.target.write_text("tasks: []  # the owner's own file\n", encoding="utf-8")
    before = snapshot(env.cellar)
    code, _, err = env.run("eval", "init", "fact-reporter")
    assert code == 2 and "already exists" in err
    assert snapshot(env.cellar) == before
    assert env.target.read_text(encoding="utf-8") == "tasks: []  # the owner's own file\n"


def test_init_does_not_follow_a_link(one_agent, tmp_path):
    env = one_agent
    elsewhere = tmp_path / "elsewhere.txt"
    elsewhere.write_text("mine", encoding="utf-8")
    env.target.parent.mkdir(parents=True)
    env.target.symlink_to(elsewhere)
    assert env.run("eval", "init", "fact-reporter")[0] == 2
    assert elsewhere.read_text(encoding="utf-8") == "mine"


def test_init_unknown_agent_creates_nothing(one_agent):
    env = one_agent
    code, _, err = env.run("eval", "init", "nobody")
    assert code == 2 and "no agent named" in err
    assert not (env.cellar / "evals").exists()


def test_init_needs_a_platform_when_the_name_is_on_both(env):
    claude = make_folder(env.root / "c", {"twin.md": claude_text("twin")})
    codex = make_folder(env.root / "x", {"twin.toml": codex_text("twin")})
    for folder in (claude, codex):
        assert env.run("sources", "add", str(folder))[0] == 0
    code, _, err = env.run("eval", "init", "twin")
    assert code == 2 and "--platform" in err
    assert env.run("eval", "init", "twin", "--platform", "codex")[0] == 0
    assert tasks_path(env.cellar, "codex", "twin").is_file()
    assert not tasks_path(env.cellar, "claude", "twin").exists()
