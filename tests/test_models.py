import hashlib

import pytest

from agentcellar.claude_reader import read_claude_agent
from agentcellar.codex_reader import read_codex_agent

CLAUDE = b"---\nname: a\ndescription: b\nx-custom: 1\nnested:\n  inner: [1, 2]\n---\nBody\n"
CODEX = (
    b'name = "a"\ndescription = "b"\ndeveloper_instructions = "c"\nx-custom = 1\n'
    b"[nested]\ninner = [1, 2]\n"
)
CASES = [("claude", read_claude_agent, CLAUDE), ("codex", read_codex_agent, CODEX)]


@pytest.mark.parametrize(("platform", "reader", "data"), CASES)
def test_unknown_field_is_kept_in_native(platform, reader, data):
    agent = reader(data, "f")
    assert agent.platform == platform
    assert agent.native["x-custom"] == 1
    assert agent.native["nested"] == {"inner": [1, 2]}


@pytest.mark.parametrize(("platform", "reader", "data"), CASES)
def test_known_fields_are_also_in_native(platform, reader, data):
    agent = reader(data, "f")
    assert agent.native["name"] == "a"
    assert agent.native["description"] == "b"


@pytest.mark.parametrize(("platform", "reader", "data"), CASES)
def test_content_hash_is_sha256_of_file_bytes(platform, reader, data, tmp_path):
    path = tmp_path / "agent"
    path.write_bytes(data)
    agent = reader(path.read_bytes(), str(path))
    assert agent.content_hash == hashlib.sha256(path.read_bytes()).hexdigest()
