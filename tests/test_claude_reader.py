import pytest
import yaml

from agentcellar.claude_reader import read_claude_agent
from agentcellar.models import AgentParseError
from conftest import unsafe_claude_text

VALID = (
    "---\nname: reviewer\ndescription: Reviews code.\ntools: Read, Grep\n---\nYou review code.\n"
)


def read(text: str | bytes, path: str = "a.md"):
    data = text.encode("utf-8") if isinstance(text, str) else text
    return read_claude_agent(data, path)


def reason(text: str | bytes) -> str:
    with pytest.raises(AgentParseError) as caught:
        read(text)
    return str(caught.value)


def test_reads_a_valid_agent():
    agent = read(VALID, "/x/a.md")
    assert agent.platform == "claude"
    assert agent.name == "reviewer"
    assert agent.description == "Reviews code."
    assert agent.instructions == "You review code.\n"
    assert agent.source_path == "/x/a.md"
    assert agent.native["tools"] == "Read, Grep"


def test_crlf_line_endings():
    agent = read(VALID.replace("\n", "\r\n"))
    assert agent.name == "reviewer"
    assert agent.instructions == "You review code.\r\n"


def test_leading_bom():
    assert read("﻿" + VALID).name == "reviewer"


def test_dashes_line_in_body_stays_in_instructions():
    agent = read("---\nname: a\ndescription: b\n---\nfirst\n---\nsecond\n")
    assert agent.instructions == "first\n---\nsecond\n"


def test_absent_frontmatter_is_reported():
    assert "no frontmatter" in reason("Just text.\n")


def test_empty_frontmatter_is_reported():
    assert "empty frontmatter" in reason("---\n---\nBody\n")


def test_unclosed_frontmatter_is_reported():
    assert "unclosed" in reason("---\nname: a\ndescription: b\n")


def test_frontmatter_that_is_not_a_mapping_is_reported():
    assert "not a mapping" in reason("---\n- a\n- b\n---\nBody\n")


def test_missing_name_is_reported():
    assert "'name'" in reason("---\ndescription: b\n---\n")


def test_missing_description_is_reported():
    assert "'description'" in reason("---\nname: a\n---\n")


def test_name_on_keeps_original_text():
    agent = read("---\nname: on\ndescription: b\n---\n")
    assert agent.name == "on"
    assert agent.native["name"] is True


def test_description_no_keeps_original_text():
    agent = read("---\nname: a\ndescription: no\n---\n")
    assert agent.description == "no"


def test_version_3_10_does_not_break_reading():
    agent = read("---\nname: a\ndescription: b\nversion: 3.10\n---\n")
    assert agent.native["version"] == 3.1


def test_non_text_name_is_reported():
    assert "'name'" in reason("---\nname: [a, b]\ndescription: b\n---\n")


def test_invalid_utf8_is_reported():
    assert "UTF-8" in reason(b"---\nname: \xff\n---\n")


def test_invalid_yaml_is_reported():
    assert "invalid YAML" in reason("---\nname: [unclosed\n---\n")


def test_deeply_nested_yaml_is_reported():
    assert "too deeply nested" in reason(
        "---\nname: a\ndescription: b\nx: " + "[" * 5000 + "]" * 5000 + "\n---\n"
    )


def test_unsafe_yaml_tag_is_rejected_and_not_executed(tmp_path):
    # The payload must be live, or the assertion below proves nothing.
    live = tmp_path / "live-marker"
    yaml.unsafe_load(unsafe_claude_text(live).split("---\n")[1])
    assert live.exists()

    marker = tmp_path / "marker"
    assert "invalid YAML" in reason(unsafe_claude_text(marker))
    assert not marker.exists()
