"""TM-6 L2: how the steps of a test case name shared steps, and what of it is accepted. Pure."""
from __future__ import annotations

import uuid

import pytest

from app.services import shared_step_vocab as vocab
from app.services.shared_step_vocab import Link, SharedStepError
from app.services.test_case_version_diff import diff_shared_steps

LOGIN = [{"action": "Open the sign-in page", "expected_result": "The form is shown"},
         {"action": "Sign in", "expected_result": None}]
ONE, TWO = Link("block-a", 1), Link("block-a", 2)
OTHER = Link("block-b", 1)
CONTENTS = {ONE: LOGIN, TWO: [*LOGIN, {"action": "Close the welcome message"}], OTHER: [{"action": "Log out"}]}
NAMES = {"block-a": "Log in", "block-b": "Log out"}


def own(*actions):
    return [{"action": action} for action in actions]


def use(link, content=None):
    return vocab.linked(CONTENTS[link] if content is None else content, link)


def seen(steps):
    return [(step["step_number"], step["action"], step.get(vocab.BLOCK_ID), step.get(vocab.BLOCK_VERSION)) for step in steps]


# ── a block ──────────────────────────────────────────────────────────────────


def test_a_name_is_trimmed_and_two_that_differ_in_capitals_are_the_same():
    assert vocab.clean_name("  Log   in ") == "Log in"
    assert vocab.name_key("Log In") == vocab.name_key("LOG in")
    assert vocab.clean_name("Cafe\u0301") == "Caf\u00e9"
    assert len(vocab.clean_name("x" * 100)) == 100


@pytest.mark.parametrize("name, sentence", [("", vocab.NAME_EMPTY), (None, vocab.NAME_EMPTY), (" \t", vocab.NAME_EMPTY),
                                            ("x" * 101, vocab.NAME_LONG)])
def test_a_name_that_is_no_name(name, sentence):
    with pytest.raises(SharedStepError, match=sentence):
        vocab.clean_name(name)


def test_the_steps_of_a_block_are_numbered_and_empty_ones_left_out():
    assert vocab.clean_steps([
        {"action": " Open ", "expected_result": "  "}, {"action": "  ", "expected_result": "x"}, "text",
        {"action": "Close", "expected_result": " It closes ", "shared_block_id": "x", "step_number": 9},
    ]) == [{"step_number": 1, "action": "Open", "expected_result": None},
           {"step_number": 2, "action": "Close", "expected_result": "It closes"}]


@pytest.mark.parametrize("steps, sentence", [
    ([], vocab.NO_STEPS), (None, vocab.NO_STEPS), ([{"action": " "}], vocab.NO_STEPS),
    (own(*["x"] * 51), vocab.STEPS_TOO_MANY),
])
def test_steps_that_are_no_block(steps, sentence):
    with pytest.raises(SharedStepError, match=sentence):
        vocab.clean_steps(steps)
    assert len(vocab.clean_steps(own(*["x"] * 50))) == 50


# ── what a step says ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("item", [
    {}, {"shared_block_id": "a"}, {"shared_block_version": 1}, {"shared_block_id": "", "shared_block_version": 1},
    {"shared_block_id": 7, "shared_block_version": 1}, {"shared_block_id": "a", "shared_block_version": "1"},
    {"shared_block_id": "a", "shared_block_version": True}, {"shared_block_id": "a", "shared_block_version": 0},
    {"shared_block_id": "a", "shared_block_version": 2_147_483_648},
])
def test_what_a_file_says_that_is_no_link(item):
    assert vocab.read_link(item) is None


def test_the_links_of_steps():
    steps = [*own("Pay"), *use(TWO), *use(ONE), *use(OTHER)]
    assert vocab.links_in([steps, None, "text", [None]]) == {ONE, TWO, OTHER}
    assert (vocab.versions_used(steps, "block-a"), vocab.versions_used(steps, "block-c")) == ([1, 2], [])
    assert vocab.links_in([vocab.without_links(steps)]) == set()
    assert vocab.read_link({"shared_block_id": "a", "shared_block_version": 3}) == Link("a", 3)
    assert (vocab.link_keys(None), vocab.link_keys(ONE)) == ({}, {"shared_block_id": "block-a", "shared_block_version": 1})


# ── the steps of a test case ─────────────────────────────────────────────────


def test_every_use_is_whole_in_its_own_text_and_numbered():
    sent = [*own("Open the shop"), *use(ONE), *use(ONE), *own("Pay"), *use(OTHER)]
    kept = vocab.checked(sent, CONTENTS, NAMES)
    assert seen(kept) == [
        (1, "Open the shop", None, None),
        (2, "Open the sign-in page", "block-a", 1), (3, "Sign in", "block-a", 1),
        (4, "Open the sign-in page", "block-a", 1), (5, "Sign in", "block-a", 1),
        (6, "Pay", None, None), (7, "Log out", "block-b", 1),
    ]
    assert vocab.checked(own("Pay"), {}, {}) == own("Pay")          # no shared steps: as it was sent
    side_by_side = [*use(ONE), *use(TWO), *use(OTHER)]
    assert [step[2:] for step in seen(vocab.checked(side_by_side, CONTENTS, NAMES))] == (
        [("block-a", 1)] * 2 + [("block-a", 2)] * 3 + [("block-b", 1)])


@pytest.mark.parametrize("part", [
    [{**LOGIN[0], "action": "Open another page"}, LOGIN[1]],                       # another action
    [{**LOGIN[0], "expected_result": "Nothing"}, LOGIN[1]],                        # another expected result
    LOGIN[:1],                                                                      # one is missing
    LOGIN[::-1],                                                                    # another order
    [*LOGIN, LOGIN[0]],                                                             # one too many
])
def test_a_use_that_reads_differently(part):
    sent = [*use(ONE, part), *own("Pay")]
    with pytest.raises(SharedStepError, match='The steps of "Log in" are shared'):
        vocab.checked(sent, CONTENTS, NAMES)
    kept = vocab.checked(sent, CONTENTS, NAMES, refuse=False)
    assert [step["action"] for step in kept] == [*[step["action"] for step in part], "Pay"]
    assert len([step for step in kept if vocab.link_of(step)]) == (2 if len(part) == 3 else 0)


def test_a_version_that_is_not_there():
    with pytest.raises(SharedStepError):
        vocab.checked(use(ONE), {}, NAMES)
    assert vocab.links_in([vocab.checked(use(ONE), {}, {}, refuse=False)]) == set()


def test_taking_a_case_to_another_version():
    sizes = {link: len(content) for link, content in CONTENTS.items()}
    steps = [*use(ONE), *use(ONE), *own("Pay"), *use(OTHER)]
    newer = vocab.at_version(steps, "block-a", 2, CONTENTS[TWO], sizes)
    assert [step["action"] for step in newer] == [step["action"] for step in [*CONTENTS[TWO] * 2, *own("Pay"), *CONTENTS[OTHER]]]
    assert [step["step_number"] for step in newer] == list(range(1, 9))
    assert vocab.versions_used(newer, "block-a") == [2] and vocab.versions_used(newer, "block-b") == [1]
    assert vocab.at_version(newer, "block-a", 2, CONTENTS[TWO], sizes) is None
    assert vocab.at_version(own("Pay"), "block-a", 2, CONTENTS[TWO], sizes) is None


def test_an_imported_project_has_blocks_of_its_own():
    old, new = uuid.uuid4(), uuid.uuid4()
    steps = [*vocab.linked(LOGIN, Link(str(old), 1)), *use(OTHER), *own("Pay")]
    moved = vocab.relinked(steps, {old: new})
    assert [step.get(vocab.BLOCK_ID) for step in moved] == [str(new), str(new), None, None]
    assert vocab.BLOCK_VERSION not in moved[2]
    assert vocab.relinked(None, {}) is None and vocab.relinked(["text"], {}) == ["text"]


def test_what_changed_between_two_versions_names_only_what_did():
    names = {"block-a": "Log in", "block-b": "Log out"}
    assert diff_shared_steps([*use(ONE), *use(OTHER)], [*use(ONE), *use(TWO), *use(OTHER)], names=names) == [
        {"name": "Log in", "before": 1, "after": 2}]
    assert diff_shared_steps(use(OTHER), own("Log out"), names=names) == [{"name": "Log out", "before": 1, "after": None}]
    assert diff_shared_steps(use(ONE), use(ONE), names=names) == []
