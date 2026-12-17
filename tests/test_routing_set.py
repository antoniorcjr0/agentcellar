"""The routing set: loader rejections, `expect` names, the deterministic sample and the rates."""

import pytest

from agentcellar.routing import (
    MAX_BYTES,
    MAX_ITEMS,
    MAX_PROMPT,
    NONE,
    Item,
    PromptRun,
    RoutingSetError,
    agent_counts,
    check_expectations,
    parse_set,
    sample,
    state_of,
)


def load(text: str):
    return parse_set(text.encode("utf-8"))


def item(prompt: str = "Review my diff.", expect: str = "reviewer") -> str:
    return f"- prompt: {prompt!r}\n  expect: {expect}\n"


def test_a_good_set_loads_and_is_hashed():
    loaded = load(item("One.") + item("Two.", NONE))
    assert [(i.prompt, i.expect) for i in loaded.items] == [("One.", "reviewer"), ("Two.", "none")]
    assert len(loaded.sha256) == 64


@pytest.mark.parametrize(
    ("text", "fragment"),
    [
        ("- prompt: [unclosed\n", "not valid YAML"),
        ("prompt: a\nexpect: b\n", "must be a YAML list"),
        ("[]\n", "no items"),
        ("- just text\n", "item 1: must be a mapping"),
        (item() + "- prompt: Other.\n", "item 2: `expect` must be a non-empty string"),
        (item() + "- expect: x\n", "item 2: `prompt` must be a non-empty string"),
        (item() + "- {prompt: '  ', expect: x}\n", "item 2: `prompt` must be a non-empty string"),
        (item() + "- {prompt: 7, expect: x}\n", "item 2: `prompt` must be a non-empty string"),
        (item() + "- {prompt: A, expect: [x]}\n", "item 2: `expect` must be a non-empty string"),
        (item() + "- {prompt: A, expect: x, why: y}\n", "item 2: unknown key why"),
        (item("A.") + item("A."), "item 2: the prompt repeats"),
        ('- {prompt: "a\\u0007b", expect: x}\n', "item 1: `prompt` has a control character"),
        ('- {prompt: a, expect: "x\\u001b[2J"}\n', "item 1: `expect` has a control character"),
        ("- &a {prompt: A, expect: x}\n- *a\n", "anchor or alias"),
        ("- {prompt: " + "a" * (MAX_PROMPT + 1) + ", expect: x}\n", "item 1: the prompt is longer"),
        ("- !!python/object/apply:os.getcwd []\n", "not valid YAML"),
    ],
)
def test_set_rejections_name_the_item(text, fragment):
    with pytest.raises(RoutingSetError) as caught:
        load(text)
    assert fragment in str(caught.value)


def test_set_error_is_a_value_error():
    assert issubclass(RoutingSetError, ValueError)


def test_too_many_items_and_too_big_a_file_are_rejected():
    many = "".join(f"- {{prompt: p{n}, expect: x}}\n" for n in range(MAX_ITEMS + 1))
    with pytest.raises(RoutingSetError, match="more than 500 items"):
        load(many)
    with pytest.raises(RoutingSetError, match="larger than 256 KB"):
        parse_set(b"#" * (MAX_BYTES + 1))
    with pytest.raises(RoutingSetError, match="not UTF-8"):
        parse_set(b"\xff\xfe- x")


def test_newline_and_tab_are_allowed_in_a_prompt():
    assert load('- {prompt: "a\\n\\tb", expect: x}\n').items[0].prompt == "a\n\tb"


def test_a_deep_nesting_is_an_error_not_a_crash():
    with pytest.raises(RoutingSetError, match="nested too deeply"):
        load("- " + "[" * 5000 + "]" * 5000 + "\n")


def test_unknown_expect_is_an_error_naming_it():
    items = load(item("A.", "known") + item("B.", "ghost") + item("C.", NONE)).items
    check_expectations(items[:1] + items[2:], {"known"})
    with pytest.raises(RoutingSetError) as caught:
        check_expectations(items, {"known"})
    assert "item 2" in str(caught.value) and "'ghost'" in str(caught.value)


def test_none_is_case_sensitive():
    items = load(item("A.", "None")).items
    with pytest.raises(RoutingSetError, match="'None'"):
        check_expectations(items, {"known"})


def runs(positives: int, negatives: int, name: str = "a") -> list[PromptRun]:
    own = [PromptRun(f"p{n}", name, name, "correct") for n in range(positives)]
    rest = [PromptRun(f"n{n}", NONE, NONE, "correct") for n in range(negatives)]
    return own + rest


@pytest.mark.parametrize(
    ("positives", "negatives", "small"), [(4, 10, True), (10, 4, True), (5, 5, False)]
)
def test_too_small_set_is_not_rated(positives, negatives, small):
    counts = agent_counts(runs(positives, negatives), "a")
    assert (counts.positives, counts.negatives) == (positives, negatives)
    assert (state_of(counts) == "too small to rate") is small


def test_errors_are_left_out_of_recall_and_false_positives():
    made = runs(5, 5)
    made += [PromptRun("e1", "a", "", "error", "timeout"), PromptRun("e2", NONE, "", "error")]
    counts = agent_counts(made, "a")
    assert (counts.positives, counts.negatives, counts.errors) == (5, 5, 2)
    assert counts.recall.hits == 5 and counts.false_positives == 0
    assert state_of(counts) == "reached"


def test_recall_threshold_and_false_positives_decide_the_state():
    four_of_five = runs(4, 5) + [PromptRun("m", "a", NONE, "wrong")]
    assert state_of(agent_counts(four_of_five, "a")) == "reached"
    three_of_five = runs(3, 5) + [PromptRun(f"m{n}", "a", NONE, "wrong") for n in range(2)]
    assert state_of(agent_counts(three_of_five, "a")) == "not reached"
    wrong_pick = runs(5, 4) + [PromptRun("fp", "b", "a", "wrong")]
    counts = agent_counts(wrong_pick, "a")
    assert counts.false_positives == 1 and state_of(counts) == "not reached"


def items_of(counts: dict[str, int]) -> list[Item]:
    return [Item(f"{key} {n}", key) for key, count in counts.items() for n in range(count)]


def test_sample_is_deterministic_and_keeps_each_agents_positives():
    items = items_of({"a": 6, "b": 6, "c": 6, "d": 2, NONE: 10})
    first = sample(items, 25)
    assert first == sample(items, 25) == sorted(first)
    assert len(first) == 25
    chosen = [items[i].expect for i in first]
    assert all(chosen.count(key) >= 5 for key in ("a", "b", "c", NONE))


def test_sample_gives_none_a_share_even_when_the_cap_is_tight():
    items = items_of({"a": 6, "b": 6, "c": 6, "d": 6, "e": 6, "f": 6, NONE: 12})
    chosen = [items[i].expect for i in sample(items, 30)]
    assert chosen.count(NONE) == 5 and len(chosen) == 30


def test_sample_returns_everything_under_the_cap():
    assert sample(items_of({"a": 3}), 40) == [0, 1, 2]
