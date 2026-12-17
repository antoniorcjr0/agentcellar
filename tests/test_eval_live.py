"""The live runner of `eval routing`, with fake `claude` and `codex` programs on the PATH.

No test starts the real tools. The fake logs each call, so a test can count them, and answers
from words in the prompt: alpha, beta, other, plain, crash, sleep and nomarker.
"""

import builtins
import io
import json
import os
import subprocess
import sys
import tempfile
import time
from dataclasses import replace
from pathlib import Path

import pytest

from agentcellar import eval_live
from agentcellar.eval_live import TOOLS, claude_choice, codex_choice
from agentcellar.routing import NONE
from conftest import claude_text, codex_text, make_folder

FAKE = """#!{python}
import json, os, sys, time

args = sys.argv[1:]
name = os.path.basename(sys.argv[0])
home = os.environ.get("CODEX_HOME")
link = os.path.join(home, "auth.json") if home else None
with open(os.environ["FAKE_LOG"], "a") as handle:
    record = {{"tool": name, "args": args, "cwd": os.getcwd(), "home": home}}
    record["link"] = os.readlink(link) if link and os.path.islink(link) else None
    handle.write(json.dumps(record) + "\\n")
if "--version" in args:
    print(name + " 9.9.9")
    sys.exit(0)
prompt = args[-1]
if "crash" in prompt:
    sys.exit(3)
if "sleep" in prompt:
    time.sleep(30)
target = "alpha-agent" if "alpha" in prompt else "beta-agent" if "beta" in prompt else None
if name == "claude":
    def emit(event):
        print(json.dumps(event), flush=True)
    emit({{"type": "system", "subtype": "init"}})
    target = "general-purpose" if "other" in prompt else target
    if target:
        block = {{"type": "tool_use", "name": "Agent", "input": {{"subagent_type": target}}}}
        emit({{"type": "assistant", "parent_tool_use_id": None, "message": {{"content": [block]}}}})
        time.sleep(5)
    emit({{"type": "result", "subtype": "success", "is_error": False}})
else:
    text = "hello" if "nomarker" in prompt else "ROUTED:" + (target or "none")
    item = {{"type": "agent_message", "text": text}}
    print(json.dumps({{"type": "item.completed", "item": item}}))
"""


@pytest.fixture
def live(env, tmp_path, monkeypatch):
    """Fake tools on the PATH, one claude and one codex agent registered, the gate open."""
    bin_dir = make_folder(tmp_path / "bin", {})
    for tool in ("claude", "codex"):
        script = bin_dir / tool
        script.write_text(FAKE.format(python=sys.executable), encoding="utf-8")
        script.chmod(0o755)
    log = tmp_path / "calls.log"
    scratch = make_folder(tmp_path / "scratch", {})
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_LOG", str(log))
    monkeypatch.setenv(eval_live.VARIABLE, "1")
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    auth = make_folder(env.home / ".codex", {"auth.json": "secret-token"}) / "auth.json"
    claude = make_folder(
        env.root / "claude-src",
        {
            f"{n}.md": claude_text(n, f"Handles {n} work. Use when asked.")
            for n in ("alpha-agent", "beta-agent")
        },
    )
    codex = make_folder(
        env.root / "codex-src",
        {f"{n}.toml": codex_text(n, f"Handles {n} work.") for n in ("alpha-agent", "beta-agent")},
    )
    for folder in (claude, codex):
        assert env.run("sources", "add", str(folder))[0] == 0
    env.log, env.scratch, env.auth, env.bin = log, scratch, auth, bin_dir
    return env


def routing_set(tmp_path: Path, prompts: list[tuple[str, str]], name: str = "set.yaml") -> str:
    path = tmp_path / name
    path.write_text(
        "".join(f"- {{prompt: {p!r}, expect: {e}}}\n" for p, e in prompts), encoding="utf-8"
    )
    return str(path)


def calls(env) -> list[dict]:
    if not env.log.exists():
        return []
    rows = [json.loads(line) for line in env.log.read_text(encoding="utf-8").splitlines()]
    return [r for r in rows if "--version" not in r["args"]]


def basic(tmp_path: Path) -> str:
    return routing_set(
        tmp_path,
        [("alpha one", "alpha-agent"), ("beta one", "beta-agent"), ("plain one", NONE)],
    )


def test_live_refuses_without_variable(live, tmp_path, monkeypatch):
    monkeypatch.delenv(eval_live.VARIABLE)
    for tool in ("claude", "codex"):
        code, out, err = live.run(
            "eval", "routing", str(tmp_path / "nope.yaml"), "--live", tool, "--yes"
        )
        assert (code, out) == (2, "")
        assert err == eval_live.REFUSAL + "\n"
    monkeypatch.setenv(eval_live.VARIABLE, "yes")
    assert live.run("eval", "routing", basic(tmp_path), "--live", "claude", "--yes")[0] == 2
    assert not live.log.exists()


def test_live_without_confirmation_runs_nothing(live, tmp_path, monkeypatch):
    for answer in ("n\n", "", "yes\n", "\n"):
        monkeypatch.setattr(sys, "stdin", io.StringIO(answer))
        code, out, _ = live.run("eval", "routing", basic(tmp_path), "--live", "claude")
        assert code == 1 and "nothing was run" in out
        assert "plan quota" in out and "Prompts chosen" in out and "Limitation" in out
        assert eval_live.CLAUDE_ROUTER in out
    assert not live.log.exists()
    assert not (live.cellar / "evals").exists()


def test_live_plan_prints_the_codex_frame(live, tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.StringIO("n\n"))
    code, out, _ = live.run("eval", "routing", basic(tmp_path), "--live", "codex")
    assert code == 1 and eval_live.CODEX_FRAME in out and not live.log.exists()


def test_live_a_typed_y_runs_the_set(live, tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.StringIO("y\n"))
    assert live.run("eval", "routing", basic(tmp_path), "--live", "codex")[0] == 0
    assert len(calls(live)) == 3


@pytest.mark.parametrize("tool", ["claude", "codex"])
def test_live_yes_runs_fake_once_per_prompt(live, tmp_path, tool):
    code, out, err = live.run("eval", "routing", basic(tmp_path), "--live", tool, "--yes")
    assert (code, err) == (0, "")
    made = calls(live)
    assert [r["tool"] for r in made] == [tool] * 3
    files = sorted((live.cellar / "evals" / tool).glob("*/routing-*.json"))
    assert len(files) == 2 and "Results written: 2 files" in out
    saved = json.loads(files[0].read_text(encoding="utf-8"))
    assert saved["tool"] == tool and saved["tool_version"] == f"{tool} 9.9.9"
    assert [p["outcome"] for p in saved["prompts"]] == ["correct"] * 3
    assert saved["agent_sha256"] and saved["set_sha256"]
    version_calls = [r for r in live.log.read_text().splitlines() if "--version" in r]
    assert len(version_calls) == 1


def test_live_claude_arguments_are_the_caps_and_the_mirrors(live, tmp_path):
    assert live.run("eval", "routing", basic(tmp_path), "--live", "claude", "--yes")[0] == 0
    args = calls(live)[0]["args"]
    assert args[args.index("--model") + 1] == "haiku"
    assert args[args.index("--setting-sources") + 1] == "project"
    assert args[-2:] == ["--", "alpha one"]
    mirrors = json.loads(args[args.index("--agents") + 1])
    assert sorted(mirrors) == ["alpha-agent", "beta-agent"]
    assert "ROUTED:alpha-agent" in mirrors["alpha-agent"]["prompt"]
    assert mirrors["alpha-agent"]["tools"] == []
    assert Path(calls(live)[0]["cwd"]).parent.parent == live.scratch


def test_live_codex_lab_has_a_temporary_home_and_the_mirrors(live, tmp_path):
    assert live.run("eval", "routing", basic(tmp_path), "--live", "codex", "--yes")[0] == 0
    first = calls(live)[0]
    assert "model_reasoning_effort=low" in first["args"]
    assert first["args"][:2] == ["exec", "--json"] and "read-only" in first["args"]
    assert Path(first["home"]).parent.parent == live.scratch
    assert first["link"] == str(live.auth)


@pytest.mark.parametrize(("tool", "cap"), [("claude", 40), ("codex", 30)])
def test_live_caps_enforced(live, tmp_path, monkeypatch, tool, cap):
    many = routing_set(tmp_path, [(f"alpha {n}", "alpha-agent") for n in range(cap + 5)])
    assert live.run("eval", "routing", many, "--live", tool, "--yes")[0] == 0
    assert len(calls(live)) == cap
    live.log.unlink()
    assert live.run("eval", "routing", many, "--live", tool, "--yes", "--max-prompts", "3")[0] == 0
    assert len(calls(live)) == 3
    live.log.unlink()
    code, _, err = live.run(
        "eval", "routing", many, "--live", tool, "--yes", "--max-prompts", str(cap + 1)
    )
    assert code == 2 and f"from 1 to {cap}" in err
    assert not live.log.exists()


def test_live_timeout_kills_a_sleeping_fake(live, tmp_path, monkeypatch):
    monkeypatch.setitem(TOOLS, "claude", replace(TOOLS["claude"], timeout=1))
    monkeypatch.setitem(TOOLS, "codex", replace(TOOLS["codex"], timeout=1))
    prompts = [("alpha sleep", "alpha-agent"), ("alpha ok", "alpha-agent")]
    for tool in ("claude", "codex"):
        started = time.monotonic()
        code, out, _ = live.run(
            "eval", "routing", routing_set(tmp_path, prompts), "--live", tool, "--yes", "--json"
        )
        assert code == 0 and time.monotonic() - started < 20
        runs = json.loads(out)["prompts"]
        assert (runs[0]["outcome"], runs[0]["detail"]) == ("error", "timeout")
        assert runs[1]["outcome"] != "error"


def test_claude_stops_after_first_delegation(live, tmp_path):
    started = time.monotonic()
    path = routing_set(tmp_path, [("alpha beta", "alpha-agent")])
    code, out, _ = live.run("eval", "routing", path, "--live", "claude", "--yes", "--json")
    assert code == 0 and time.monotonic() - started < 4  # the fake waits 5 s after delegating
    assert json.loads(out)["prompts"][0]["got"] == "alpha-agent"


def test_live_never_reads_auth(live, tmp_path, monkeypatch):
    opened: list[str] = []
    real_open = builtins.open

    def spy(file, *args, **kwargs):
        opened.append(os.fspath(file) if isinstance(file, str | os.PathLike) else "")
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", spy)
    monkeypatch.setattr(io, "open", spy)
    assert live.run("eval", "routing", basic(tmp_path), "--live", "codex", "--yes")[0] == 0
    assert not [p for p in opened if p.endswith("auth.json")]
    assert calls(live)[0]["link"] == str(live.auth)
    assert live.auth.read_text(encoding="utf-8") == "secret-token"


def test_live_without_a_login_runs_nothing(live, tmp_path):
    live.auth.unlink()
    code, _, err = live.run("eval", "routing", basic(tmp_path), "--live", "codex", "--yes")
    assert code == 2 and "no Codex login" in err
    assert not live.log.exists()


@pytest.mark.parametrize("tool", ["claude", "codex"])
def test_live_cleans_temp(live, tmp_path, tool):
    prompts = [("alpha ok", "alpha-agent"), ("crash alpha", "alpha-agent")]
    assert (
        live.run("eval", "routing", routing_set(tmp_path, prompts), "--live", tool, "--yes")[0] == 0
    )
    assert list(live.scratch.iterdir()) == []
    assert live.auth.exists()


def test_live_never_uses_a_shell(live, tmp_path, monkeypatch):
    seen = []

    class Recording(subprocess.Popen):
        def __init__(self, args, **kwargs):
            seen.append((args, kwargs))
            super().__init__(args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", Recording)
    for tool in ("claude", "codex"):
        assert live.run("eval", "routing", basic(tmp_path), "--live", tool, "--yes")[0] == 0
    assert len(seen) >= 6
    for args, kwargs in seen:
        assert isinstance(args, list) and not kwargs.get("shell")
        assert kwargs.get("stdin") == subprocess.DEVNULL
    text = (Path(eval_live.__file__)).read_text(encoding="utf-8")
    assert "shell=True" not in text and "os.system" not in text and "os.popen" not in text


def test_live_error_outcomes_are_excluded_from_rates(live, tmp_path):
    prompts = [(f"alpha {n}", "alpha-agent") for n in range(5)] + [("alpha crash", "alpha-agent")]
    prompts += [(f"plain {n}", NONE) for n in range(5)] + [("plain nomarker", NONE)]
    path = routing_set(tmp_path, prompts)
    code, out, _ = live.run("eval", "routing", path, "--live", "codex", "--yes", "--json")
    assert code == 0
    rows = {a["name"]: a for a in json.loads(out)["agents"]}
    alpha = rows["alpha-agent"]
    assert (alpha["positives"], alpha["correct"], alpha["errors"]) == (5, 5, 2)
    assert alpha["state"] == "reached"
    text = live.run("eval", "routing", path, "--live", "codex", "--yes")[1]
    assert "Errors: 2 (shown below, left out of recall and false positives)" in text
    assert "error: expected alpha-agent, got - (no answer (exit 3))" in text


def test_live_a_delegation_outside_the_agents_is_other(live, tmp_path):
    path = routing_set(tmp_path, [("other thing", NONE), ("alpha one", "alpha-agent")])
    code, out, _ = live.run("eval", "routing", path, "--live", "claude", "--yes", "--json")
    assert code == 0
    assert [(p["got"], p["outcome"]) for p in json.loads(out)["prompts"]] == [
        ("general-purpose", "other"),
        ("alpha-agent", "correct"),
    ]


def test_live_two_results_on_one_day_do_not_overwrite(live, tmp_path):
    for _ in range(2):
        assert live.run("eval", "routing", basic(tmp_path), "--live", "claude", "--yes")[0] == 0
    names = sorted(p.name for p in (live.cellar / "evals" / "claude").glob("*/routing-*.json"))
    assert len(names) == 4 and sum(n.endswith("-2.json") for n in names) == 2


def test_live_duplicate_agent_names_are_refused(live, tmp_path):
    other = make_folder(
        live.root / "claude-two",
        {"alpha-agent.md": claude_text("alpha-agent", "Another. Use when asked.")},
    )
    assert live.run("sources", "add", str(other))[0] == 0
    code, _, err = live.run("eval", "routing", basic(tmp_path), "--live", "claude", "--yes")
    assert code == 2 and "more than once" in err
    assert not live.log.exists()


# -- reading the answers, on sample output ----------------------------------------------------

DELEGATION = {
    "type": "assistant",
    "parent_tool_use_id": None,
    "message": {
        "content": [{"type": "tool_use", "name": "Agent", "input": {"subagent_type": "a-b"}}]
    },
}


def stream(*events) -> list[str]:
    return [json.dumps(e) if not isinstance(e, str) else e for e in events]


def test_claude_choice_reads_the_first_delegation():
    later = json.loads(json.dumps(DELEGATION))
    later["message"]["content"][0]["input"]["subagent_type"] = "late"
    assert claude_choice(stream({"type": "system"}, "not json", DELEGATION, later)) == "a-b"
    task = json.loads(json.dumps(DELEGATION))
    task["message"]["content"][0]["name"] = "Task"
    assert claude_choice(stream(task)) == "a-b"
    task["message"]["content"][0]["input"] = {}
    assert claude_choice(stream(task)) == "general-purpose"


def test_claude_choice_without_delegation_or_answer():
    assert claude_choice(stream({"type": "result", "is_error": False})) == NONE
    assert claude_choice(stream({"type": "result", "is_error": True})) is None
    assert claude_choice(stream({"type": "system"})) is None
    inner = {**DELEGATION, "parent_tool_use_id": "toolu_1"}
    other_tool = {
        "type": "assistant",
        "message": {"content": [{"type": "tool_use", "name": "Bash"}]},
    }
    assert claude_choice(stream(inner, other_tool, "[]", "7")) is None


def message(text: str) -> str:
    return json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": text}})


def test_codex_choice_reads_the_last_marker():
    assert codex_choice([message("ROUTED:a-b")]) == "a-b"
    assert codex_choice([message("ROUTED:first"), message("ROUTED:second\n")]) == "second"
    assert codex_choice([message("ROUTED:none")]) == NONE


def test_codex_choice_without_marker_is_none():
    assert codex_choice([]) is None
    assert codex_choice([message("hello")]) is None
    assert codex_choice([message("ROUTED:a"), message("done")]) is None
    assert codex_choice(["garbage", '{"type": "turn.completed"}', "[1]"]) is None
    assert codex_choice([message("ROUTED:")]) is None
