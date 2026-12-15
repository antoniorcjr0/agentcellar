import pytest

from agentcellar.codex_reader import read_codex_agent
from agentcellar.models import AgentParseError

VALID = 'name = "planner"\ndescription = "Plans work."\ndeveloper_instructions = "Plan it."\n'


def read(text: str, path: str = "file-name.toml"):
    return read_codex_agent(text.encode("utf-8"), path)


def test_reads_a_valid_agent():
    agent = read(VALID, "/x/a.toml")
    assert agent.platform == "codex"
    assert agent.name == "planner"
    assert agent.description == "Plans work."
    assert agent.instructions == "Plan it."
    assert agent.source_path == "/x/a.toml"


@pytest.mark.parametrize("key", ["name", "description", "developer_instructions"])
def test_missing_required_key_is_reported(key):
    text = "\n".join(line for line in VALID.splitlines() if not line.startswith(key + " "))
    with pytest.raises(AgentParseError, match=key):
        read(text)


def test_required_key_that_is_not_a_string_is_reported():
    with pytest.raises(AgentParseError, match="name"):
        read(VALID.replace('name = "planner"', "name = 3"))


def test_multiline_developer_instructions_and_skills_config():
    text = (
        'name = "a"\ndescription = "b"\n'
        'developer_instructions = """\nLine one.\n  Line two.\n"""\n'
        '[[skills.config]]\npath = "/one"\n[[skills.config]]\npath = "/two"\n'
    )
    agent = read(text)
    assert agent.instructions == "Line one.\n  Line two.\n"
    assert agent.native["skills"]["config"] == [{"path": "/one"}, {"path": "/two"}]


def test_invalid_toml_is_reported():
    with pytest.raises(AgentParseError, match="invalid TOML"):
        read("name = ")


def test_invalid_utf8_is_reported():
    with pytest.raises(AgentParseError, match="UTF-8"):
        read_codex_agent(b"name = \xff", "a.toml")


def test_deeply_nested_toml_is_reported():
    with pytest.raises(AgentParseError, match="too deeply nested"):
        read("x = " + "[" * 5000 + "]" * 5000)


def test_name_key_wins_over_filename():
    assert read(VALID, "/x/other-name.toml").name == "planner"
