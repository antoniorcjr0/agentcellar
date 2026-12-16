import pytest

from agentcellar.find import find
from agentcellar.retrieval import Bm25Retriever, explain, tokenize
from conftest import make_agent


def names(result):
    return [c.name for c in result.candidates]


FIXTURE = [
    make_agent(
        "code-reviewer",
        "Reviews pull requests and finds bugs.",
        "Read the diff carefully and comment on the code.",
    ),
    make_agent(
        "test-writer", "Writes unit tests for Python functions.", "Cover edge cases with pytest."
    ),
    make_agent(
        "schema-planner",
        "Plans database schema changes.",
        "Check the schema and write migration scripts.",
        platform="codex",
    ),
    make_agent("doc-writer", "Writes documentation and README files.", "Keep the tone plain."),
    make_agent(
        "security-auditor",
        "Audits code for security problems.",
        "Look for injection and leaked secrets.",
        platform="codex",
    ),
]


def test_tokenize_lowercases_folds_accents_and_splits_hyphens():
    assert tokenize("Code-Reviewer") == ["code", "reviewer"]
    assert tokenize("Revis\u00e3o de C\u00d3DIGO") == ["revisao", "codigo"]


@pytest.mark.parametrize("word", ["the", "for", "my", "de", "para", "um"])
def test_stop_words_are_dropped(word):
    assert tokenize(word) == []
    assert tokenize(word.upper()) == []


@pytest.mark.parametrize("field", ["name", "description"])
def test_name_and_description_outrank_instructions(field):
    # Same number of words in every field of both agents; only where "apple" sits differs.
    name, description = ("apple", "plain") if field == "name" else ("gamma", "apple")
    in_field = make_agent(name, description, "plain plain")
    in_instructions = make_agent("beta", "plain", "apple plain")
    result = find([in_instructions, in_field], "apple")
    assert names(result) == [name, "beta"]


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("security", ["security-auditor"]),
        ("write migration scripts", ["schema-planner"]),
        ("unit tests", ["test-writer"]),
        ("review the code", ["code-reviewer", "security-auditor"]),
    ],
)
def test_fixture_ranking(query, expected):
    assert names(find(FIXTURE, query)) == expected


def test_portuguese_query_matches_folded_text():
    agents = [
        make_agent("revisor", "Faz revisao de codigo Python.", platform="claude"),
        make_agent("other", "Writes poems."),
    ]
    assert names(find(agents, "revis\u00e3o de c\u00f3digo")) == ["revisor"]


def test_ties_break_by_platform_then_name():
    agents = [
        make_agent("b", "same text", platform="codex"),
        make_agent("c", "same text", platform="claude"),
        make_agent("a", "same text", platform="codex"),
        make_agent("d", "same text", platform="claude"),
    ]
    # Names differ, so use a query that hits the shared description only.
    assert names(find(agents, "same text")) == ["c", "d", "a", "b"]


def test_ranking_is_deterministic():
    forward = find(FIXTURE, "write code").to_dict()
    backward = find(list(reversed(FIXTURE)), "write code").to_dict()
    assert forward == backward


def test_retriever_ignores_documents_without_the_term():
    retriever = Bm25Retriever([{"name": ["a"]}, {"name": ["b"]}], {"name": 1.0})
    assert [i for i, _ in retriever.search(["b"], 10)] == [1]
    assert retriever.search(["zzz"], 10) == []


FIELDS = {
    "name": "code-reviewer",
    "description": "Reviews pull requests.",
    "instructions": "Read the diff. Revis\u00e3o de c\u00f3digo, then comment on the code.",
}


def test_explain_says_where_each_word_matched():
    found = explain(tokenize("code review"), FIELDS)
    assert found == [("name", ("code",)), ("instructions", ("code",))]
    assert explain(tokenize("pull requests diff"), FIELDS) == [
        ("description", ("pull", "requests")),
        ("instructions", ("diff",)),
    ]


def test_explain_folds_accents_and_reads_portuguese():
    assert explain(tokenize("REVISAO codigo"), FIELDS) == [("instructions", ("revisao", "codigo"))]
    assert explain(tokenize("c\u00d3digo"), FIELDS) == [("instructions", ("codigo",))]


def test_explain_ignores_stop_words():
    assert explain(tokenize("the of de"), FIELDS) == []
    assert explain(["the"], {"name": "the one"}) == []  # a stop word is not a token of the text


def test_explain_lists_a_repeated_word_once():
    assert explain(tokenize("diff diff DIFF"), FIELDS) == [("instructions", ("diff",))]


def test_explain_no_match_and_no_stemming():
    assert explain(tokenize("kubernetes"), FIELDS) == []
    assert explain(tokenize("review"), FIELDS) == []  # "reviews" is another token, as in BM25
    assert explain([], FIELDS) == []
    assert explain(["code"], {}) == []
