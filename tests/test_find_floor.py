"""The relevance floor (I12): "no agent matches" is an answer. Generic fixture, no real text."""

import pytest

from agentcellar.find import find
from agentcellar.retrieval import explain, tokenize
from conftest import make_agent

FIXTURE = [
    make_agent(
        "cv-analyzer",
        "Analyze a curriculum vitae and list its strengths and gaps.",
        "Read the CV section by section. Review the dates and the layout. Keep the code of "
        "conduct of the employer in mind and implement the fixes the owner accepts.",
    ),
    make_agent(
        "linkedin-about-writer",
        "Rewrite the About section of a LinkedIn profile in a clear voice.",
        "Ask for the goal, then draft the text. Review the draft with the owner.",
    ),
    make_agent(
        "linkedin-profile-optimizer",
        "Optimize a LinkedIn profile: headline, summary and skills.",
        "Compare the profile with the target role and suggest changes to the design.",
    ),
]


@pytest.mark.parametrize("query", ["code review", "implement code", "ux review", "agent"])
def test_nothing_relevant_is_no_match(query):
    result = find(FIXTURE, query)
    assert result.status == "NO_MATCH"
    assert result.candidates == ()


@pytest.mark.parametrize(
    ("query", "first"),
    [
        ("analyze my CV", "cv-analyzer"),
        ("rewrite my LinkedIn About section", "linkedin-about-writer"),
        ("optimize a LinkedIn profile", "linkedin-profile-optimizer"),
    ],
)
def test_relevant_query_puts_the_right_agent_first(query, first):
    result = find(FIXTURE, query)
    assert result.status == "MATCH"
    assert result.candidates[0].name == first


def test_instruction_only_match_needs_every_term():
    agents = [make_agent("poet", "Writes poems.", "Use short lines and check the rhyme.")]
    assert find(agents, "check rhyme").status == "MATCH"
    assert find(agents, "check taxes").status == "NO_MATCH"


def test_weaker_candidates_ride_along_when_one_is_strong():
    result = find(FIXTURE, "optimize a LinkedIn profile")
    assert [c.name for c in result.candidates][0] == "linkedin-profile-optimizer"
    assert len(result.candidates) > 1  # the About writer matches "linkedin" and "profile"


def test_the_explanation_still_names_the_words_that_matched():
    query = "analyze my CV"
    top = find(FIXTURE, query).candidates[0]
    agent = next(a for a in FIXTURE if a.name == top.name)
    fields = {"name": agent.name, "description": agent.description}
    assert explain(tokenize(query), fields) == [
        ("name", ("cv",)),
        ("description", ("analyze",)),
    ]


CHORES = [
    make_agent(
        "illustrator",
        "Draws icons and diagrams. Keep a README in each asset folder.",
        "Draw the picture, export it, and write the README of the asset folder.",
    ),
    make_agent(
        "qa-checker",
        "Checks a release before it ships.",
        "Fix the failing step, then check the typo list of the release.",
    ),
    make_agent(
        "readme-maintainer",
        "Fix a typo or an out-of-date line in the README.",
        "Edit only the line that is wrong and keep the rest of the file as it is.",
    ),
]


@pytest.mark.parametrize(
    "query", ["fix the typo in the README", "rename a variable", "update the changelog"]
)
def test_a_generic_edit_does_not_match_an_agent_that_shares_one_word(query):
    result = find(CHORES[:2], query)
    assert (result.status, result.candidates) == ("NO_MATCH", ())


def test_a_generic_edit_still_finds_the_agent_made_for_it():
    result = find(CHORES, "fix the typo in the README")
    assert result.candidates[0].name == "readme-maintainer"


@pytest.mark.parametrize(
    ("query", "first"),
    [("tweak balance", "economy-designer"), ("update the roadmap", "release-planner")],
)
def test_a_short_edit_of_a_domain_thing_still_finds_its_agent(query, first):
    domain = [
        make_agent("economy-designer", "Owns the balance of costs and rewards.", "Use tables."),
        make_agent("release-planner", "Keeps the roadmap and the milestones.", "Plan by quarter."),
    ]
    result = find([*CHORES[:2], *domain], query)
    assert result.status == "MATCH"
    assert result.candidates[0].name == first
