"""Printed text: no word glued to the next one (POC-11 R4a)."""

import re
from pathlib import Path

import pytest

HERE = Path(__file__).parent
SRC = HERE.parent / "src" / "agentcellar"
GOLDEN = sorted(
    [
        *HERE.glob("golden/where_*.txt"),
        *HERE.glob("golden/init/*.txt"),
        *HERE.glob("golden/replicate/*.txt"),
        *HERE.glob("golden/trust/*.txt"),
    ]
)
GLUED_SENTENCE = re.compile(r"[a-z]{2,}[.!?][A-Z][a-z]")  # "--trust.AgentCellar"
WORD = re.compile(r"[A-Za-z]+")


def glued_words(text: str) -> list[str]:
    """Words that start with `the` and whose rest is also a word of the same text: "thename"
    next to "name". A real word such as "there" has a rest that is not a word of the text."""
    words = {w.lower() for w in WORD.findall(text)}
    return sorted(w for w in words if w.startswith("the") and len(w) > 5 and w[3:] in words)


def test_the_golden_outputs_exist():
    assert len(GOLDEN) >= 10


@pytest.mark.parametrize("path", GOLDEN, ids=lambda p: p.relative_to(HERE).as_posix())
def test_no_glued_words_in_golden_output(path):
    text = path.read_text(encoding="utf-8")
    assert GLUED_SENTENCE.findall(text) == []
    assert glued_words(text) == []


def test_the_scan_catches_the_known_defects():
    assert GLUED_SENTENCE.findall("run codex exec --trust.AgentCellar does not")
    assert glued_words("the name field is thename field")


def test_adjacent_string_fragments_keep_a_space():
    """`"... the" "name ..."` prints `thename`: a fragment must end or start with a space."""
    pattern = re.compile(r'[A-Za-z.,;:)](?<!\\n)"\s*\n\s*f?"[A-Za-z(`{]')
    offenders = [p.name for p in SRC.glob("*.py") if pattern.search(p.read_text(encoding="utf-8"))]
    assert offenders == []
