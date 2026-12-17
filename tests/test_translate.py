"""The mapping tables and the translation (R3, R4). Pure: no files, no cellar."""

import tomllib
from typing import Any

import pytest
import yaml

from agentcellar.claude_reader import read_claude_agent
from agentcellar.codex_reader import read_codex_agent
from agentcellar.mapping import CLAUDE_TO_CODEX, CODEX_TO_CLAUDE, COMMON_EFFORT, LAB
from agentcellar.translate import (
    BLOCK_END,
    BLOCK_START,
    scan_instructions,
    source_items,
    translate,
)
from field_oracle import expected_fields

RAW: dict[str, bytes] = {}  # file bytes by content hash, for the independent field check
CLAUDE_KEYS = {"name", "description", "model", "effort"}
ALIASES = {"opus": "gpt-x"}
CODEX_ALIASES = {"gpt-x": "opus"}


def claude(extra: str = "", body: str = "Body.\n", name: str = "a") -> Any:
    text = f"---\nname: {name}\ndescription: Does a job.\n{extra}---\n{body}"
    agent = read_claude_agent(text.encode(), "/x/a.md")
    RAW[agent.content_hash] = text.encode()
    return agent


def codex(extra: str = "", instructions: str = "Body.\n", name: str = "a") -> Any:
    head = f'name = "{name}"\ndescription = "Does a job."\n'
    text = f"{head}developer_instructions = '''\n{instructions}'''\n{extra}"
    agent = read_codex_agent(text.encode(), "/x/a.toml")
    RAW[agent.content_hash] = text.encode()
    return agent


def rows_of(result):
    return {f.field: f for f in result.fields}


def toml_of(result) -> dict:
    return tomllib.loads(result.output.decode())


def front_of(result) -> dict:
    return yaml.safe_load(result.output.decode().split("---\n")[1])


# (direction, source field, `when`) -> (agent, field, expected action, expected target)
def _claude_cases() -> dict:
    cases: dict[tuple[str, str, str], tuple[Any, str, str, str]] = {
        ("claude-to-codex", "name", ""): (claude(), "name", "carried", "name"),
        ("claude-to-codex", "description", ""): (claude(), "description", "carried", "description"),
        ("claude-to-codex", "(body)", ""): (
            claude(),
            "(body)",
            "carried",
            "developer_instructions",
        ),
        ("claude-to-codex", "effort", "common-effort"): (
            claude("effort: high\n"),
            "effort",
            "carried",
            "model_reasoning_effort",
        ),
        ("claude-to-codex", "effort", "other-effort"): (
            claude("effort: ultra\n"),
            "effort",
            "stored only",
            "-",
        ),
        ("claude-to-codex", "model", "alias"): (
            claude("model: opus\n"),
            "model",
            "approximated",
            "model",
        ),
        ("claude-to-codex", "model", "no-alias"): (
            claude("model: sonnet\n"),
            "model",
            "stored only",
            "-",
        ),
        ("claude-to-codex", "tools", ""): (
            claude("tools: Read, Grep\n"),
            "tools",
            "approximated",
            "developer_instructions",
        ),
        ("claude-to-codex", "disallowedTools", ""): (
            claude("disallowedTools: Write\n"),
            "disallowedTools",
            "approximated",
            "developer_instructions",
        ),
        ("claude-to-codex", "*", ""): (claude("zzz: 1\n"), "zzz", "stored only", "-"),
    }
    for field in (
        "permissionMode", "mcpServers", "skills", "hooks", "memory", "background",
        "isolation", "maxTurns", "color", "initialPrompt",
    ):  # fmt: skip
        cases[("claude-to-codex", field, "")] = (
            claude(f"{field}: x\n"),
            field,
            "stored only",
            "-",
        )
    return cases


def _codex_cases() -> dict:
    d = "codex-to-claude"
    return {
        (d, "name", "name-ok"): (codex(), "name", "carried", "name"),
        (d, "name", "name-bad"): (codex(name="a:b"), "name", "stored only", "-"),
        (d, "description", ""): (codex(), "description", "carried", "description"),
        (d, "developer_instructions", ""): (
            codex(), "developer_instructions", "carried", "(body)",
        ),
        (d, "model_reasoning_effort", "common-effort"): (
            codex('model_reasoning_effort = "low"\n'),
            "model_reasoning_effort", "carried", "effort",
        ),
        (d, "model_reasoning_effort", "other-effort"): (
            codex('model_reasoning_effort = "ultra"\n'),
            "model_reasoning_effort", "stored only", "-",
        ),
        (d, "model", "alias"): (codex('model = "gpt-x"\n'), "model", "approximated", "model"),
        (d, "model", "no-alias"): (codex('model = "gpt-y"\n'), "model", "stored only", "-"),
        (d, "model_reasoning_summary", ""): (
            codex('model_reasoning_summary = "auto"\n'),
            "model_reasoning_summary", "stored only", "-",
        ),
        (d, "model_verbosity", ""): (
            codex('model_verbosity = "low"\n'), "model_verbosity", "stored only", "-",
        ),
        (d, "features.*", ""): (
            codex("[features]\nshell_tool = true\n"), "features.shell_tool", "stored only", "-",
        ),
        (d, "skills.*", ""): (
            codex("[skills.bundled]\nenabled = false\n"),
            "skills.bundled.enabled", "stored only", "-",
        ),
        (d, "*", ""): (codex('sandbox_mode = "read-only"\n'), "sandbox_mode", "stored only", "-"),
    }  # fmt: skip


CASES = {**_claude_cases(), **_codex_cases()}
TABLES = {"claude-to-codex": CLAUDE_TO_CODEX, "codex-to-claude": CODEX_TO_CLAUDE}


def case_id(key: tuple[str, str, str]) -> str:
    direction, field, when = key
    return f"{direction}-{field}" + (f"-{when}" if when else "")


@pytest.mark.parametrize("key", CASES, ids=case_id)
def test_mapping_row(key):
    direction, _, _ = key
    agent, field, action, target = CASES[key]
    to = "codex" if direction == "claude-to-codex" else "claude"
    aliases = ALIASES if to == "codex" else CODEX_ALIASES
    result = translate(agent, to, aliases)
    row = rows_of(result)[field]
    assert (row.action, row.target) == (action, target)
    assert bool(result.blocked) == (key[2] == "name-bad")
    if action == "carried" and key[1] != "name":
        generated = toml_of(result) if to == "codex" else front_of(result)
        assert target in generated or target == "(body)"


def test_every_mapping_row_has_a_case():
    for direction, table in TABLES.items():
        wanted = {(direction, r.source_field, r.when) for r in table if r.when != "also:no-bash"}
        have = {k for k in CASES if k[0] == direction}
        assert wanted <= have, sorted(wanted - have)
        assert have <= wanted, sorted(have - wanted)


def test_verified_rows_cite_source_and_date():
    for row in (*CLAUDE_TO_CODEX, *CODEX_TO_CLAUDE):
        if row.status == "verified":
            assert row.source and (row.source.startswith("https://") or row.source == LAB)
            assert row.checked and len(row.checked) == 10
        assert row.action in ("carried", "approximated", "stored only", "dropped")


def lab_row(source_field: str, target_field: str):
    (row,) = [
        r
        for r in CLAUDE_TO_CODEX
        if (r.source_field, r.target_field) == (source_field, target_field)
    ]
    return row


def test_the_name_row_cites_the_lab_test_for_hyphens():
    row = lab_row("name", "name")
    assert (row.status, row.source, row.checked) == (
        "verified",
        "lab test, Codex 0.171.0, 2026-12-17",
        "2026-12-17",
    )
    assert row.source == LAB


def test_the_tools_row_cites_the_lab_test_for_the_multi_line_block():
    row = lab_row("tools", "developer_instructions")
    assert (row.status, row.source, row.checked) == (
        "verified",
        "lab test, Codex 0.171.0, 2026-12-17",
        "2026-12-17",
    )


def test_only_the_two_tested_rows_cite_the_lab_test():
    lab = [(r.source_field, r.target_field) for r in CLAUDE_TO_CODEX if r.source == LAB]
    assert lab == [("name", "name"), ("tools", "developer_instructions")]
    assert not [r for r in CODEX_TO_CLAUDE if r.source == LAB]


def test_inferred_rows_generate_nothing():
    agent = claude("tools: Read, Grep\n")
    result = translate(agent, "codex", {})
    assert "features" not in toml_of(result)
    assert [(f.field, f.target, f.status) for f in result.inferred] == [
        ("tools", "features.shell_tool", "inferred")
    ]
    assert not translate(claude("tools: Bash, Read\n"), "codex", {}).inferred
    both = (*CLAUDE_TO_CODEX, *CODEX_TO_CLAUDE)
    assert all(r.target_field is None for r in both if r.status == "inferred" and not r.when)


def test_tool_restriction_becomes_an_instruction_block():
    agent = claude("tools: [Read, Grep]\ndisallowedTools: Write\n", body="Do it.\n")
    text = toml_of(translate(agent, "codex", {}))["developer_instructions"]
    assert text.startswith("Do it.\n\n" + BLOCK_START)
    assert "Use only these tools: Read, Grep." in text
    assert "Never use these tools: Write." in text
    assert text.endswith(BLOCK_END + "\n")


@pytest.mark.parametrize(
    "text",
    [
        'say "hi"',
        "back\\slash",
        "it's '''triple''' and \"\"\"triple\"\"\"",
        "ends with a backslash\\",
        "no trailing newline",
        "crlf\r\nline two\r\n",
        "unicode: 日本語 \U0001f600",
        "line one\nline two\n",
    ],
)
def test_codex_output_round_trip(text):
    agent = claude(body=text)
    output = translate(agent, "codex", {}).output.decode()
    parsed = tomllib.loads(output)
    assert parsed["developer_instructions"] == text
    assert {"name", "description", "developer_instructions"} <= parsed.keys()
    if "\n" in text and "\r" not in text:
        assert 'developer_instructions = """' in output or "developer_instructions = '''" in output


def test_claude_output_is_valid():
    agent = codex('model = "gpt-x"\nmodel_reasoning_effort = "high"\n', "Be brief.\n", name="on")
    result = translate(agent, "claude", CODEX_ALIASES)
    back = read_claude_agent(result.output, "/x/on.md")
    assert (back.name, back.description, back.instructions) == ("on", "Does a job.", "Be brief.\n")
    assert set(front_of(result)) <= CLAUDE_KEYS
    assert front_of(result)["effort"] == "high"
    assert front_of(result)["model"] == "opus"
    for value in ("on", "no", "3.10"):
        out = translate(codex(name=value), "claude", {})
        assert read_claude_agent(out.output, "/x").name == value


def test_model_alias_applied():
    result = translate(claude("model: opus\n"), "codex", ALIASES)
    assert toml_of(result)["model"] == "gpt-x"
    result = translate(codex('model = "gpt-x"\n'), "claude", CODEX_ALIASES)
    assert front_of(result)["model"] == "opus"


def test_model_without_alias_is_stored_only():
    result = translate(claude("model: sonnet\n"), "codex", ALIASES)
    assert "model" not in toml_of(result)
    assert rows_of(result)["model"].action == "stored only"


def test_scan_warns_without_editing():
    body = "Use Read and Bash.\nSee CLAUDE.md. Readme is fine. Task\n"
    result = translate(claude(body=body), "codex", {})
    assert toml_of(result)["developer_instructions"] == body
    text = "\n".join(result.warnings)
    assert "'Read'" in text and "line 1" in text
    assert "'CLAUDE.md'" in text and "'Task'" in text and "line 2" in text
    assert not any("Readme" in w for w in result.warnings)
    assert not scan_instructions("nothing here", "codex")
    assert scan_instructions("run apply_patch\nin ~/.codex/x", "claude")
    # An agent without a restriction keeps its text exactly; one with it only gains the block.
    plain = translate(claude(), "codex", {})
    assert toml_of(plain)["developer_instructions"] == "Body.\n"


FIXTURES = {
    "claude-minimal": claude(),
    "claude-full": claude(
        "model: opus\neffort: max\ntools: Read\ndisallowedTools: Bash\npermissionMode: plan\n"
        "mcpServers: x\nskills: [a]\nhooks: {}\nmemory: user\nunknown: 1\n"
    ),
    "codex-minimal": codex(),
    "codex-full": codex(
        'model = "gpt-x"\nmodel_reasoning_effort = "ultra"\nsandbox_mode = "read-only"\n'
        "[features]\nshell_tool = false\n[skills.bundled]\nenabled = true\n"
        "[[skills.config]]\npath = 'x'\n[mcp_servers.s]\ncommand = 'c'\n"
    ),
}


@pytest.mark.parametrize("key", FIXTURES)
def test_field_table_lists_every_source_field(key):
    agent = FIXTURES[key]
    to = "codex" if agent.platform == "claude" else "claude"
    result = translate(agent, to, {})
    expected = expected_fields(RAW[agent.content_hash], agent.platform)
    assert {f.field for f in result.fields} == expected
    assert len(result.fields) == len(expected)


def test_array_of_tables_is_one_field():
    fields = {f for f, _ in source_items(FIXTURES["codex-full"])}
    assert "skills.config" in fields and "skills.bundled.enabled" in fields
    assert "mcp_servers.s.command" in fields


def test_common_effort_set():
    assert COMMON_EFFORT == ("low", "medium", "high", "xhigh", "max")
