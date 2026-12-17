"""The task runner of `eval run`, with fake `claude` and `codex` programs on the PATH.

No test starts the real tools. The fake logs each call and, like a tool, works in its current
folder: it answers with the text of the first `.txt` file there. Words in the prompt change it:
crash, sleep and write (it creates `out.txt`).
"""

import builtins
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import replace
from pathlib import Path

import pytest

from agentcellar import eval_live
from agentcellar.eval_files import result_folder
from conftest import claude_text, codex_text, make_folder

FIXTURE = Path(__file__).parent / "fixtures" / "tasks"

FAKE = """#!{python}
import hashlib, json, os, sys, time

args = sys.argv[1:]
name = os.path.basename(sys.argv[0])
home = os.environ.get("CODEX_HOME")
link = os.path.join(home, "auth.json") if home else None
folder = os.path.join(os.getcwd(), "." + ("claude" if name == "claude" else "codex"), "agents")
agents = {{}}
if os.path.isdir(folder):
    for each in os.listdir(folder):
        with open(os.path.join(folder, each), "rb") as handle:
            agents[each] = hashlib.sha256(handle.read()).hexdigest()
with open(os.environ["FAKE_LOG"], "a") as handle:
    record = {{"tool": name, "args": args, "cwd": os.getcwd(), "home": home, "agents": agents}}
    record["bg_wait"] = os.environ.get("CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS")
    record["link"] = os.readlink(link) if link and os.path.islink(link) else None
    record["files"] = sorted(os.listdir("."))
    handle.write(json.dumps(record) + "\\n")
if "--version" in args:
    print(name + " 9.9.9")
    sys.exit(0)
prompt = args[-1]
if "crash" in prompt:
    sys.exit(3)
if "sleep" in prompt:
    time.sleep(30)
if "write" in prompt:
    with open("out.txt", "w") as handle:
        handle.write("done")
texts = sorted(f for f in os.listdir(".") if f.endswith(".txt") and f != "out.txt")
text = open(texts[0]).read().strip() if texts else "nothing to read"
if name == "claude":
    print(json.dumps({{"type": "system", "subtype": "init"}}), flush=True)
    block = {{"type": "text", "text": "reading"}}
    print(json.dumps({{"type": "assistant", "message": {{"content": [block]}}}}), flush=True)
    if "background" in prompt:
        note = "The agent is still running."
        print(json.dumps({{"type": "result", "is_error": False, "result": note}}), flush=True)
    print(json.dumps({{"type": "result", "is_error": False, "result": text}}), flush=True)
else:
    item = {{"type": "agent_message", "text": text}}
    print(json.dumps({{"type": "item.completed", "item": item}}))
"""


@pytest.fixture
def live(env, tmp_path, monkeypatch):
    """Fake tools on the PATH, the demo agent on both platforms with its task set, the gate open."""
    bin_dir = make_folder(tmp_path / "bin", {})
    for tool in ("claude", "codex"):
        script = bin_dir / tool
        script.write_text(FAKE.format(python=sys.executable), encoding="utf-8")
        script.chmod(0o755)
    scratch = make_folder(tmp_path / "scratch", {})
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_LOG", str(tmp_path / "calls.log"))
    monkeypatch.setenv(eval_live.VARIABLE, "1")
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    cache = make_folder(tmp_path / "cache", {})
    monkeypatch.setenv("XDG_CACHE_HOME", str(cache))
    env.auth = make_folder(env.home / ".codex", {"auth.json": "secret-token"}) / "auth.json"
    claude = make_folder(env.root / "claude-src", {})
    shutil.copy(FIXTURE / "fact-reporter.md", claude / "fact-reporter.md")
    codex = make_folder(
        env.root / "codex-src",
        {"fact-reporter.toml": codex_text("fact-reporter", "Reports one fact from a note.")},
    )
    for folder in (claude, codex):
        assert env.run("sources", "add", str(folder))[0] == 0
    for tool in ("claude", "codex"):
        install(env, tool, FIXTURE / "tasks.yml")
        shutil.copytree(FIXTURE / "workspace", result_folder(env.cellar, tool, NAME) / "workspace")
    env.log, env.scratch, env.cache, env.bin, env.claude_file = (
        tmp_path / "calls.log",
        scratch,
        cache,
        bin_dir,
        claude,
    )
    return env


NAME = "fact-reporter"


def install(env, tool: str, tasks: Path | str) -> Path:
    folder = result_folder(env.cellar, tool, NAME)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / "tasks.yml"
    if isinstance(tasks, Path):
        shutil.copy(tasks, target)
    else:
        target.write_text(tasks, encoding="utf-8")
    return folder


def calls(env) -> list[dict]:
    if not env.log.exists():
        return []
    rows = [json.loads(line) for line in env.log.read_text(encoding="utf-8").splitlines()]
    return [r for r in rows if "--version" not in r["args"]]


def go(env, tool: str, *extra: str) -> tuple[int, str, str]:
    return env.run("eval", "run", NAME, "--tool", tool, "--yes", "--allow-commands", *extra)


def stored(env, tool: str) -> list[dict]:
    folder = result_folder(env.cellar, tool, NAME)
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(folder.glob("tasks-*.json"))]


def own_task(env, tool: str, *rows: str, workspace: str = "workspace/colour") -> None:
    body = "".join(
        f"  - id: {n}\n    prompt: {p!r}\n    workspace: {workspace}\n    graders:\n{g}\n"
        for n, p, g in (r.split("|") for r in rows)
    )
    install(env, tool, "tasks:\n" + body)


def test_tasks_live_no_variable(live, monkeypatch):
    monkeypatch.delenv(eval_live.VARIABLE)
    for tool in ("claude", "codex"):
        code, out, err = go(live, tool)
        assert (code, out) == (2, "") and err == eval_live.REFUSAL + "\n"
    code, out, err = live.run("eval", "run", "nobody-at-all", "--tool", "claude", "--yes")
    assert (code, out) == (2, "") and err == eval_live.REFUSAL + "\n"
    monkeypatch.setenv(eval_live.VARIABLE, "yes")
    assert go(live, "claude")[0] == 2
    assert not live.log.exists() and not list(live.scratch.iterdir())


def test_tasks_live_no_confirmation_runs_nothing(live, monkeypatch):
    for answer in ("n\n", "", "yes\n", "\n"):
        monkeypatch.setattr(sys, "stdin", io.StringIO(answer))
        code, out, _ = live.run("eval", "run", NAME, "--tool", "claude", "--allow-commands")
        assert code == 1 and "nothing was run" in out
        assert "4 tasks x 3 trials = 12 runs" in out and "plan quota" in out
        assert "test -f notes.txt" in out and "any action" in out and "300 s" in out
        assert "Read, Grep, Glob" in out and "haiku" in out
    assert not live.log.exists()
    assert not list(result_folder(live.cellar, "claude", NAME).glob("tasks-*.json"))


def test_tasks_live_a_typed_y_runs(live, monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.StringIO("y\n"))
    code, out, _ = live.run(
        "eval", "run", NAME, "--tool", "codex", "--allow-commands", "--tasks", "report-colour",
        "--trials", "1",
    )  # fmt: skip
    assert code == 0 and len(calls(live)) == 1
    assert "effort low" in out and "Mean pass rate: 1.00" in out


@pytest.mark.parametrize("tool", ["claude", "codex"])
def test_tasks_live_fake_runs_tasks_times_trials(live, tool):
    code, out, err = go(live, tool, "--trials", "2")
    assert (code, err) == (0, "")
    made = calls(live)
    assert [r["tool"] for r in made] == [tool] * 8
    assert [Path(r["cwd"]).name for r in made[:3]] == ["work-1", "work-2", "work-3"]
    (saved,) = stored(live, tool)
    assert saved["tool_version"] == f"{tool} 9.9.9" and saved["trials"] == 2
    assert saved["agent_sha256"] and saved["tasks_sha256"] and saved["read_only"] is True
    assert [(t["id"], t["passed"], t["trials"]) for t in saved["tasks"]] == [
        ("report-colour", 2, 2),
        ("report-count", 2, 2),
        ("report-city", 2, 2),
        ("report-planet", 2, 2),
    ]
    graders = [g["type"] for g in saved["tasks"][3]["runs"][0]["graders"]]
    assert graders == ["output_matches", "file_matches", "command_exits_zero"]
    assert all(g["passed"] for t in saved["tasks"] for r in t["runs"] for g in r["graders"])
    assert "blue" in saved["tasks"][0]["runs"][0]["transcript"]
    assert "Mean pass rate: 1.00" in out and "pass@k on 4, pass^k on 4" in out
    versions = [r for r in live.log.read_text().splitlines() if "--version" in r]
    assert len(versions) == 1


def test_tasks_live_runs_the_real_agent_file(live):
    assert go(live, "claude", "--trials", "1", "--tasks", "report-colour")[0] == 0
    first = calls(live)[0]
    real = (FIXTURE / "fact-reporter.md").read_bytes()
    assert first["agents"] == {"fact-reporter.md": hashlib.sha256(real).hexdigest()}
    assert "fact-reporter subagent" in first["args"][-1] and "Read notes.txt" in first["args"][-1]
    assert Path(first["cwd"]).parent.parent == live.scratch
    assert first["files"] == [".claude", "notes.txt"]
    assert go(live, "codex", "--trials", "1", "--tasks", "report-colour")[0] == 0
    second = calls(live)[1]
    assert list(second["agents"]) == ["fact-reporter.toml"]
    assert second["files"] == [".codex", ".git", "notes.txt"]
    assert second["link"] == str(live.auth)
    assert Path(second["home"]).parent.parent.parent == live.cache
    assert not Path(second["home"]).is_relative_to(live.scratch)
    assert list((live.cache / "agentcellar").iterdir()) == []


def test_tasks_live_caps(live):
    code, out, err = go(live, "claude", "--tasks", "report-colour", "--trials", "60")
    assert code == 0 and len(calls(live)) == 60
    live.log.unlink()
    code, out, err = go(live, "claude", "--trials", "16")
    assert (code, out) == (2, "") and "64 runs" in err and "cap of 60" in err
    assert go(live, "codex", "--tasks", "report-colour", "--trials", "61")[0] == 2
    assert go(live, "claude", "--trials", "0")[0] == 2
    assert not live.log.exists()


def test_tasks_live_timeout_kills(live, monkeypatch):
    for tool in ("claude", "codex"):
        monkeypatch.setitem(
            eval_live.TASK_TOOLS, tool, replace(eval_live.TASK_TOOLS[tool], timeout=1)
        )
        own_task(
            live,
            tool,
            "slow|sleep please|      - output_contains: x",
            "fine|ok|      - output_contains: blue",
        )
        started = time.monotonic()
        assert go(live, tool, "--trials", "1")[0] == 0
        assert time.monotonic() - started < 20
        runs = {t["id"]: t["runs"][0] for t in stored(live, tool)[0]["tasks"]}
        assert (runs["slow"]["passed"], runs["slow"]["error"]) == (False, "timeout")
        assert runs["slow"]["graders"] == [] and runs["fine"]["passed"] is True


def test_tasks_live_claude_answer_is_the_last_result_and_waits_for_background(live):
    own_task(live, "claude", "bg|background|      - output_contains: blue")
    assert go(live, "claude", "--trials", "1")[0] == 0
    assert calls(live)[0]["bg_wait"] == "0"
    (saved,) = stored(live, "claude")
    assert saved["tasks"][0]["passed"] == 1
    assert "still running" in saved["tasks"][0]["runs"][0]["transcript"]


def test_tasks_live_a_crash_is_a_failed_trial(live):
    own_task(live, "claude", "bad|crash|      - output_contains: blue")
    code, out, _ = go(live, "claude", "--trials", "2")
    assert code == 0 and "2 not finished" in out and "Mean pass rate: 0.00" in out
    (saved,) = stored(live, "claude")
    assert [r["error"] for r in saved["tasks"][0]["runs"]] == ["no answer (exit 3)"] * 2
    assert list(live.scratch.iterdir()) == []


def test_tasks_live_cleanup_on_failure(live, monkeypatch):
    real = eval_live.copy_workspace
    count = []

    def broken(source, target):
        count.append(1)
        if len(count) == 3:
            raise OSError("disk full")
        real(source, target)

    monkeypatch.setattr(eval_live, "copy_workspace", broken)
    for tool in ("claude", "codex"):
        count.clear()
        code, _, err = go(live, tool, "--trials", "1")
        assert code == 1 and "disk full" in err
        assert list(live.scratch.iterdir()) == []
        assert list((live.cache / "agentcellar").glob("*")) == []
        assert not stored(live, tool)
    assert live.auth.exists()


def test_tasks_live_fresh_workspace_per_trial(live):
    own_task(live, "claude", "w|write it|      - file_exists: out.txt")
    assert go(live, "claude", "--trials", "3")[0] == 0
    assert [r["files"] for r in calls(live)] == [[".claude", "notes.txt"]] * 3
    (saved,) = stored(live, "claude")
    assert saved["tasks"][0]["passed"] == 3
    assert list(live.scratch.iterdir()) == []


def test_tasks_live_a_failed_grader_is_a_failed_trial(live):
    own_task(live, "claude", "m|ok|      - output_contains: green")
    assert go(live, "claude", "--trials", "3")[0] == 0
    (saved,) = stored(live, "claude")
    assert saved["tasks"][0]["passed"] == 0
    assert saved["tasks"][0]["runs"][0]["graders"][0] == {
        "type": "output_contains", "passed": False, "detail": "not found"
    }  # fmt: skip


def test_command_refused_without_flag(live):
    code, out, err = live.run("eval", "run", NAME, "--tool", "claude", "--yes")
    assert (code, out) == (2, "") and "--allow-commands" in err and "report-planet" in err
    assert not live.log.exists() and not stored(live, "claude")
    # the tasks that run no command start without the flag
    code, _, _ = live.run(
        "eval", "run", NAME, "--tool", "claude", "--yes", "--tasks", "report-city"
    )
    assert code == 0 and len(calls(live)) == 3


def test_rubric_not_scored(live):
    install(
        live, "claude",
        "tasks:\n  - id: judged\n    prompt: Report it.\n    workspace: workspace/colour\n"
        "    rubric: A human reads the reply for tone.\n"
        "  - id: graded\n    prompt: Report it.\n    workspace: workspace/colour\n"
        "    graders:\n      - output_contains: blue\n",
    )  # fmt: skip
    code, out, _ = go(live, "claude", "--trials", "3")
    assert code == 0 and "judged: not scored" in out and "Scored tasks: 1." in out
    assert "A human reads the reply for tone." in out
    tasks = {t["id"]: t for t in stored(live, "claude")[0]["tasks"]}
    assert tasks["judged"]["scored"] is False and tasks["graded"]["scored"] is True
    assert tasks["judged"]["rubric"] == "A human reads the reply for tone."


def test_tasks_live_read_only_default_and_allow_tools(live):
    assert go(live, "claude", "--trials", "1", "--tasks", "report-colour")[0] == 0
    args = calls(live)[0]["args"]
    assert args[args.index("--allowedTools") + 1] == "Read,Grep,Glob"
    assert args[args.index("--model") + 1] == "haiku"
    assert args[args.index("--setting-sources") + 1] == "project"
    assert args[-2] == "--" and "--allow-tools" not in args
    assert go(live, "codex", "--trials", "1", "--tasks", "report-colour")[0] == 0
    args = calls(live)[1]["args"]
    assert args[args.index("-s") + 1] == "read-only" and "model_reasoning_effort=low" in args
    assert args[:2] == ["exec", "--json"] and "-m" not in args
    assert saved_read_only(live, "claude") is True
    assert go(live, "claude", "--trials", "1", "--tasks", "report-colour", "--allow-tools")[0] == 0
    args = calls(live)[2]["args"]
    assert args[args.index("--allowedTools") + 1 : args.index("--output-format")] == [
        "Read", "Grep", "Glob",
    ]  # fmt: skip
    assert go(live, "codex", "--trials", "1", "--tasks", "report-colour", "--allow-tools")[0] == 0
    assert calls(live)[3]["args"][calls(live)[3]["args"].index("-s") + 1] == "workspace-write"
    assert sorted(s["read_only"] for s in stored(live, "claude")) == [False, True]


def saved_read_only(env, tool: str) -> bool:
    return stored(env, tool)[0]["read_only"]


def test_tasks_live_allow_tools_needs_a_tools_list(live):
    (live.claude_file / "fact-reporter.md").write_text(
        claude_text("fact-reporter", "Reports one fact. Use when asked."), encoding="utf-8"
    )
    code, _, err = go(live, "claude", "--allow-tools", "--tasks", "report-colour")
    assert code == 2 and "needs a `tools` list" in err and not live.log.exists()
    assert go(live, "claude", "--tasks", "report-colour", "--trials", "1")[0] == 0


def test_tasks_live_model_flag(live):
    assert (
        go(live, "claude", "--trials", "1", "--tasks", "report-colour", "--model", "sonnet")[0] == 0
    )
    args = calls(live)[0]["args"]
    assert args[args.index("--model") + 1] == "sonnet"
    assert (
        go(live, "codex", "--trials", "1", "--tasks", "report-colour", "--model", "gpt-x")[0] == 0
    )
    assert calls(live)[1]["args"][calls(live)[1]["args"].index("-m") + 1] == "gpt-x"
    assert stored(live, "claude")[0]["model"] == "sonnet"


def test_tasks_live_no_shell(live, monkeypatch):
    seen = []

    class Recording(subprocess.Popen):
        def __init__(self, args, **kwargs):
            seen.append((args, kwargs))
            super().__init__(args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", Recording)
    for tool in ("claude", "codex"):
        assert go(live, tool, "--trials", "1")[0] == 0
    assert len(seen) >= 8
    for args, kwargs in seen:
        assert isinstance(args, list) and not kwargs.get("shell")
        assert kwargs.get("stdin") == subprocess.DEVNULL
    text = Path(eval_live.__file__).read_text(encoding="utf-8")
    assert "shell=True" not in text and "os.system" not in text and "os.popen" not in text


def test_tasks_live_never_reads_auth(live, monkeypatch):
    opened: list[str] = []
    real_open = builtins.open

    def spy(file, *args, **kwargs):
        opened.append(os.fspath(file) if isinstance(file, str | os.PathLike) else "")
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", spy)
    monkeypatch.setattr(io, "open", spy)
    assert go(live, "codex", "--trials", "1")[0] == 0
    assert not [p for p in opened if p.endswith("auth.json")]
    assert calls(live)[0]["link"] == str(live.auth)
    assert live.auth.read_text(encoding="utf-8") == "secret-token"
    assert live.auth.exists()


def test_tasks_live_without_a_login_runs_nothing(live):
    live.auth.unlink()
    code, _, err = go(live, "codex")
    assert code == 2 and "no Codex login" in err and not live.log.exists()


def test_tasks_live_a_missing_program_runs_nothing(live, monkeypatch):
    monkeypatch.setenv("PATH", str(live.root))
    code, _, err = go(live, "claude")
    assert code == 2 and "not on the PATH" in err


def test_tasks_live_bad_workspace_runs_nothing(live):
    shutil.rmtree(result_folder(live.cellar, "claude", NAME) / "workspace" / "city")
    code, _, err = go(live, "claude", "--trials", "1")
    assert code == 2 and "not a folder inside" in err and not live.log.exists()
    assert go(live, "claude", "--trials", "1", "--tasks", "report-colour")[0] == 0


def test_tasks_live_unknown_task_runs_nothing(live):
    code, _, err = go(live, "claude", "--tasks", "report-colour,nope")
    assert code == 2 and "'nope'" in err and not live.log.exists()


def test_tasks_live_without_a_task_set_says_init(live):
    (result_folder(live.cellar, "claude", NAME) / "tasks.yml").unlink()
    code, _, err = go(live, "claude")
    assert code == 2 and "eval init" in err and not live.log.exists()


def test_tasks_live_agent_must_exist_on_the_tool_platform(live):
    code, _, err = live.run("eval", "run", "nobody", "--tool", "claude", "--yes")
    assert code == 2 and "no agent named" in err and not live.log.exists()


def test_tasks_live_two_results_on_one_day_do_not_overwrite(live):
    for _ in range(2):
        assert go(live, "claude", "--trials", "1", "--tasks", "report-colour")[0] == 0
    names = sorted(p.name for p in result_folder(live.cellar, "claude", NAME).glob("tasks-*.json"))
    assert len(names) == 2 and names[0].endswith("-2.json")
