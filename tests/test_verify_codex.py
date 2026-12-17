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
  *) echo "NOT AVAILABLE" ;;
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
    assert len([c for c in calls if c.startswith("exec -s read-only")]) == 9
    assert calls[-1] == "--version"
