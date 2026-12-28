import hashlib
from dataclasses import dataclass
from pathlib import Path

import pytest

from agentcellar.cli import main
from agentcellar.models import Agent, Platform


@dataclass
class Env:
    """A fake HOME and a separate AgentCellar home, both inside tmp_path."""

    root: Path
    home: Path
    cellar: Path
    capsys: pytest.CaptureFixture[str]

    @property
    def config(self) -> Path:
        return self.cellar / "sources.json"

    def run(self, *args: str) -> tuple[int, str, str]:
        try:
            code = main(list(args))
        except SystemExit as exit_:  # argparse errors
            code = int(exit_.code or 0)
        captured = self.capsys.readouterr()
        return code, captured.out, captured.err


@pytest.fixture
def env(tmp_path, monkeypatch, capsys) -> Env:
    root = tmp_path.resolve()
    home = root / "home"
    cellar = root / "cellar"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("AGENTCELLAR_HOME", str(cellar))
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    return Env(root, home, cellar, capsys)


def claude_text(name: str, description: str = "Does a job.", body: str = "Instructions.\n") -> str:
    return f"---\nname: {name}\ndescription: {description}\n---\n{body}"


def unsafe_claude_text(marker: Path) -> str:
    """Frontmatter whose payload creates `marker` under an unsafe YAML loader."""
    return (
        "---\nname: a\ndescription: b\n"
        f'x: !!python/object/apply:os.mkdir ["{marker.as_posix()}"]\n---\n'
    )


def codex_text(name: str, description: str = "Does a job.") -> str:
    return (
        f'name = "{name}"\ndescription = "{description}"\n'
        'developer_instructions = "Instructions."\n'
    )


def without_hint(err: str) -> str:
    """Stderr without the first-use hint, which an empty cellar adds (ADR 0027)."""
    return err.replace("First time here? Run: agentcellar start\n", "")


def make_folder(path: Path, files: dict[str, str | bytes]) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        data = content.encode("utf-8") if isinstance(content, str) else content
        (path / name).write_bytes(data)
    return path


def snapshot(root: Path) -> dict[str, str]:
    """Relative path of every file and directory under root, with the SHA-256 of each file."""
    result = {}
    for p in sorted(root.rglob("*")):
        digest = hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "<dir>"
        result[p.relative_to(root).as_posix()] = digest
    return result


def make_agent(
    name: str,
    description: str = "Does a job.",
    instructions: str = "",
    platform: Platform = "claude",
    path: str | None = None,
) -> Agent:
    return Agent(
        platform=platform,
        name=name,
        description=description,
        instructions=instructions,
        source_path=path or f"/agents/{platform}/{name}",
        content_hash="0" * 64,
        native={"name": name, "description": description},
    )


def cellar_path(env: Env, platform: str, name: str) -> Path:
    """Where the current cellar copy of an agent lives, by the documented layout."""
    from agentcellar.cellar import cellar_key
    from agentcellar.cellar_files import CellarFiles

    return Path(CellarFiles(env.cellar).current_path(platform, cellar_key(name)))


def cellar_versions(env: Env, platform: str, name: str):
    """The committed versions of an agent, read straight from the files."""
    from agentcellar.cellar import cellar_key
    from agentcellar.cellar_files import CellarFiles

    return CellarFiles(env.cellar).versions(platform, cellar_key(name))


def cellar_world(env: Env) -> Path:
    """One cellared agent whose source is the same, one whose source copy differs, one plain."""
    folder = make_folder(
        env.root / "claude",
        {
            "same.md": claude_text("same", "Handles alpha work."),
            "changed.md": claude_text("changed", "Handles beta work."),
            "plain.md": claude_text("plain", "Handles gamma work."),
        },
    )
    env.run("sources", "add", str(folder))
    assert env.run("adopt", "same")[0] == 0
    assert env.run("adopt", "changed")[0] == 0
    (folder / "changed.md").write_text(claude_text("changed", "Edited later."), encoding="utf-8")
    return folder
