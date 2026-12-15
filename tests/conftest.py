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
