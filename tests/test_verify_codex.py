"""The opt-in Codex lab script (ADR 0015 D13): it must refuse by default and clean up.

The real Codex is never started here: PATH holds a fake `codex` that only records its calls.
"""

import builtins
import importlib.util
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "verify_codex.py"
FAKE = """#!/bin/sh
echo "$@" >> "$FAKE_CODEX_LOG"
case "$1" in
  --version) echo "codex-cli 0.0.0-fake" ;;
  *)
    if [ "$FAKE_CODEX_FAIL" = "1" ]; then
      echo "OpenAI Codex banner" >&2
      echo "ERROR: $FAKE_CODEX_MESSAGE" >&2
      exit 3
    fi
    echo "NOT AVAILABLE" ;;
esac
"""


@pytest.fixture
def lab(tmp_path, monkeypatch):
    """A fake codex on a PATH of its own, a login file, and a temporary folder to watch."""
    fakebin, scratch = tmp_path / "bin", tmp_path / "tmp"
    fakebin.mkdir()
    scratch.mkdir()
    (fakebin / "codex").write_text(FAKE, encoding="utf-8")
    (fakebin / "codex").chmod(0o755)
    codex_home = tmp_path / "real_codex"
    codex_home.mkdir()
    (codex_home / "auth.json").write_text("not read by anyone", encoding="utf-8")
    log = tmp_path / "calls.log"
    monkeypatch.setenv("PATH", str(fakebin))
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    monkeypatch.setenv("TMPDIR", str(scratch))
    monkeypatch.setenv("FAKE_CODEX_LOG", str(log))
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    monkeypatch.delenv("AGENTCELLAR_RUN_CODEX", raising=False)
    return {"scratch": scratch, "log": log, "home": codex_home, "env": dict(os.environ)}


def load_script():
    spec = importlib.util.spec_from_file_location("verify_codex", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_refuses_without_variable(lab):
    done = subprocess.run(
        [sys.executable, str(SCRIPT)], env=lab["env"], capture_output=True, text=True, timeout=60
    )
    assert done.returncode != 0
    assert len(done.stdout.strip().splitlines()) == 1 and "AGENTCELLAR_RUN_CODEX=1" in done.stdout
    assert list(lab["scratch"].iterdir()) == []  # no temporary folder
    assert not lab["log"].exists()  # codex was never called


def test_refuses_without_codex_on_the_path(lab, monkeypatch, capsys):
    monkeypatch.setenv("AGENTCELLAR_RUN_CODEX", "1")
    monkeypatch.setenv("PATH", str(lab["scratch"]))
    assert load_script().main() != 0
    assert "codex is not on the PATH" in capsys.readouterr().out
    assert list(lab["scratch"].iterdir()) == [] and not lab["log"].exists()


def test_never_opens_auth_json(lab, monkeypatch, capsys):
    monkeypatch.setenv("AGENTCELLAR_RUN_CODEX", "1")
    real_open, links = builtins.open, []
    real_symlink = os.symlink

    def guarded_open(file, *args, **kwargs):
        assert "auth.json" not in str(file), "the login file was opened"
        return real_open(file, *args, **kwargs)

    def recording_symlink(target, link, *args, **kwargs):
        links.append((str(target), str(link)))
        return real_symlink(target, link, *args, **kwargs)

    module = load_script()
    monkeypatch.setattr(builtins, "open", guarded_open)
    monkeypatch.setattr(os, "symlink", recording_symlink)
    module.main()
    monkeypatch.undo()
    assert links == [(str(lab["home"] / "auth.json"), links[0][1])]
    assert links[0][1].endswith("codex_home/auth.json")
    assert "uses a little of your Codex plan" in capsys.readouterr().out
    assert (lab["home"] / "auth.json").read_text(encoding="utf-8") == "not read by anyone"


def test_cleans_up(lab, monkeypatch, capsys):
    monkeypatch.setenv("AGENTCELLAR_RUN_CODEX", "1")
    assert load_script().main() in (0, 1)
    out = capsys.readouterr().out
    assert "codex --version: codex-cli 0.0.0-fake" in out and "not available" in out
    assert list(lab["scratch"].iterdir()) == []  # folder and link are gone
    assert (lab["home"] / "auth.json").exists()  # the real login is untouched
    assert (lab["home"] / "config.toml").exists() is False  # no real configuration written


def test_cleans_up_when_a_case_fails(lab, monkeypatch):
    monkeypatch.setenv("AGENTCELLAR_RUN_CODEX", "1")

    def broken(case, codex_home, work):
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        load_script().main(broken)
    assert list(lab["scratch"].iterdir()) == []


def test_the_fake_codex_is_what_ran(lab, monkeypatch):
    monkeypatch.setenv("AGENTCELLAR_RUN_CODEX", "1")
    load_script().main()
    calls = lab["log"].read_text(encoding="utf-8").splitlines()
    runs = [c for c in calls if c.startswith("exec ")]
    assert len(runs) == 9
    assert all(c.startswith("exec --skip-git-repo-check -s read-only ") for c in runs)
    assert not any("--trust" in c or "trust_level" in c for c in runs)  # trust: config.toml only
    assert calls[-1] == "--version"


def test_a_failed_run_is_not_reported_as_not_available(lab, monkeypatch, capsys):
    monkeypatch.setenv("AGENTCELLAR_RUN_CODEX", "1")
    monkeypatch.setenv("FAKE_CODEX_FAIL", "1")
    monkeypatch.setenv("FAKE_CODEX_MESSAGE", "model x " + "y" * 400)
    assert load_script().main() == 1
    out = capsys.readouterr().out
    rows = [line for line in out.splitlines() if line.rstrip().endswith("  -")]
    assert len(rows) == 9 and all("run failed" in line for line in rows)
    assert "0 case(s) differ" in out
    diagnostics = [line for line in out.splitlines() if line.startswith("run failed:")]
    assert all("exit 3: ERROR: model x" in line for line in diagnostics)
    assert all(len(line.split(": ", 2)[2]) <= len("exit 3: ") + 200 for line in diagnostics)
    assert "9 run failed" in out and list(lab["scratch"].iterdir()) == []


def test_the_reasoning_flag_is_not_passed(lab, monkeypatch):
    monkeypatch.setenv("AGENTCELLAR_RUN_CODEX", "1")
    load_script().main()
    assert "model_reasoning_effort" not in lab["log"].read_text(encoding="utf-8")


FAKE_GIT = """#!/bin/sh
echo "$@|$GIT_CONFIG_GLOBAL|$GIT_CONFIG_SYSTEM|$GIT_CONFIG_NOSYSTEM|$PWD" >> "$FAKE_GIT_LOG"
[ "$FAKE_GIT_FAIL" = "1" ] && { /bin/mkdir .git; echo partial > .git/partial; exit 1; }
/bin/mkdir .git && echo "ref: refs/heads/main" > .git/HEAD
"""


def add_fake_git(lab, monkeypatch):
    fakebin = lab["home"].parent / "bin"
    (fakebin / "git").write_text(FAKE_GIT, encoding="utf-8")
    (fakebin / "git").chmod(0o755)
    log = lab["home"].parent / "git.log"
    monkeypatch.setenv("FAKE_GIT_LOG", str(log))
    return log


def test_the_repository_case_uses_git_init_in_the_lab_only(lab, monkeypatch):
    log = add_fake_git(lab, monkeypatch)
    monkeypatch.setenv("AGENTCELLAR_RUN_CODEX", "1")
    seen = []
    module = load_script()

    def keep(case, codex_home, work):
        if case.folder == "repo/sub/deep":
            seen.append((work / "repo" / ".git" / "HEAD").is_file())
        return module.Outcome("loaded")

    module.main(keep)
    assert seen == [True]  # a real repository, not an empty folder
    calls = log.read_text(encoding="utf-8").splitlines()
    assert len(calls) == 1
    args, glob, system, nosystem, cwd = calls[0].split("|")
    assert args == "init -q" and (glob, system, nosystem) == (os.devnull, os.devnull, "1")
    assert cwd.startswith(str(lab["scratch"])) and cwd.endswith("/work/repo")
    assert list(lab["scratch"].iterdir()) == []


@pytest.mark.parametrize("fail", ["0", "1"])
def test_without_a_working_git_the_empty_folder_stays(lab, monkeypatch, tmp_path, fail):
    module = load_script()
    repo = tmp_path / "repo"
    if fail == "1":
        add_fake_git(lab, monkeypatch)
        monkeypatch.setenv("FAKE_GIT_FAIL", "1")  # git exists but fails after a partial write
    module.init_repository(repo)
    assert (repo / ".git").is_dir() and list((repo / ".git").iterdir()) == []


def test_timeout_and_missing_program_are_run_failures(lab, monkeypatch):
    module = load_script()
    case = module.CASES[0]

    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired("codex", 1)

    def missing(*args, **kwargs):
        raise FileNotFoundError("codex gone")

    monkeypatch.setattr(subprocess, "run", timeout)
    assert module.run_case(case, lab["home"], lab["scratch"]) == module.Outcome(
        "run failed", f"timeout after {module.TIMEOUT_SECONDS} s"
    )
    monkeypatch.setattr(subprocess, "run", missing)
    outcome = module.run_case(case, lab["home"], lab["scratch"])
    assert outcome.result == "run failed" and "codex gone" in outcome.detail
