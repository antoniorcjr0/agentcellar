"""`eval routing --offline` on the fixture set: golden files; it writes and runs nothing."""

import json
import os
import subprocess
from pathlib import Path

from agentcellar.routing import NONE, offline_rows, parse_set
from conftest import make_agent, make_folder, snapshot

FIXTURE = Path(__file__).parent / "fixtures" / "routing"
GOLDEN = Path(__file__).parent / "golden"
SET = FIXTURE / "set.yaml"


def register_fixture(env) -> None:
    assert env.run("sources", "add", str(FIXTURE / "agents"))[0] == 0


def test_offline_golden_text(env):
    register_fixture(env)
    code, out, err = env.run("eval", "routing", str(SET), "--offline")
    assert (code, err) == (0, "")
    assert (GOLDEN / "routing_offline.txt").read_text(encoding="utf-8") == out


def test_offline_golden_json(env):
    register_fixture(env)
    code, out, err = env.run("eval", "routing", str(SET), "--offline", "--json")
    assert (code, err) == (0, "")
    assert (GOLDEN / "routing_offline.json").read_text(encoding="utf-8") == out
    data = json.loads(out)
    assert data["top1"]["total"] == 39 and data["no_match"]["total"] == 11


def test_offline_writes_nothing(env):
    code, _, err = env.run("eval", "routing", str(SET), "--offline")
    assert code == 2 and "no agents to test" in err
    assert not env.cellar.exists()
    register_fixture(env)
    watched = (env.home, env.cellar, FIXTURE)
    before = [snapshot(p) for p in watched]
    assert env.run("eval", "routing", str(SET), "--offline")[0] == 0
    assert env.run("eval", "routing", str(SET), "--offline", "--json")[0] == 0
    assert [snapshot(p) for p in watched] == before
    assert not (env.cellar / "evals").exists()


def test_offline_runs_no_program(env, monkeypatch):
    register_fixture(env)

    def refuse(*args, **kwargs):
        raise AssertionError("--offline started a program")

    for name in ("Popen", "run", "call", "check_call", "check_output"):
        monkeypatch.setattr(subprocess, name, refuse)
    monkeypatch.setattr(os, "system", refuse)
    assert env.run("eval", "routing", str(SET), "--offline")[0] == 0
    src = Path(__file__).parent.parent / "src" / "agentcellar"
    for name in ("routing.py", "eval_files.py"):
        text = (src / name).read_text(encoding="utf-8")
        assert "subprocess" not in text and "os.system" not in text and "Popen" not in text


def test_offline_rejects_an_unusable_set_and_an_unknown_name(env, tmp_path):
    register_fixture(env)
    bad = tmp_path / "bad.yaml"
    bad.write_text("- {prompt: a, expect: nobody}\n", encoding="utf-8")
    code, out, err = env.run("eval", "routing", str(bad), "--offline")
    assert (code, out) == (2, "")
    assert "item 1" in err and "'nobody'" in err
    code, _, err = env.run("eval", "routing", str(tmp_path / "missing.yaml"), "--offline")
    assert code == 2 and "not a file" in err
    bad.write_text("not: a list\n", encoding="utf-8")
    assert env.run("eval", "routing", str(bad), "--offline")[0] == 2


def test_offline_rates_and_a_denominator_of_zero(env, tmp_path):
    folder = make_folder(
        env.root / "one",
        {"cat.md": "---\nname: cat\ndescription: Feeds the cat tuna.\n---\nbody\n"},
    )
    assert env.run("sources", "add", str(folder))[0] == 0
    only_none = tmp_path / "s.yaml"
    only_none.write_text("- {prompt: Feed the cat tuna., expect: none}\n", encoding="utf-8")
    code, out, _ = env.run("eval", "routing", str(only_none), "--offline")
    assert code == 0
    assert "Top-1, prompts expecting an agent: n/a" in out
    assert "Correct no-match, prompts expecting none: 0/1 (0.00)" in out
    assert "expected none, got cat: Feed the cat tuna." in out


def test_offline_rows_match_by_name_and_say_none_for_no_match():
    agents = [make_agent("cat", "Feeds the cat tuna.", platform="claude")]
    agents += [make_agent("cat", "Feeds the cat tuna.", platform="codex")]
    items = parse_set(b"- {prompt: feed the cat, expect: cat}\n- {prompt: zzz qqq, expect: none}\n")
    rows = offline_rows(items.items, agents)
    assert [(r.got, r.top3) for r in rows] == [("cat", ("cat",)), (NONE, ())]
