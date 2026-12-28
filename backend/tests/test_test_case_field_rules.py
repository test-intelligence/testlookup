"""The rules for a project's own test case fields: names, keys, options, values, cells and filters (TM-6 L3)."""
from __future__ import annotations

import math
import uuid

import pytest

from app.services import test_case_field_vocab as vocab
from app.services.test_case_field_vocab import Field, FieldError

PERSON = "0b3e0f5c-0000-4000-8000-000000000001"
TEXT = Field("ticket", "Ticket", vocab.TEXT)
NUMBER = Field("risk", "Risk", vocab.NUMBER)
DATE = Field("due", "Due", vocab.DATE)
ONE = Field("browser", "Browser", vocab.SINGLE, ("Chrome", "Firefox"))
MANY = Field("areas", "Areas", vocab.MULTI, ("Web", "API", "App"))
WHO = Field("expert", "Expert", vocab.USER)


def _refusal(call, *args) -> str:
    with pytest.raises(FieldError) as refused:
        call(*args)
    return str(refused.value)


# ── a definition ─────────────────────────────────────────────────────────────


def test_a_name_is_one_line():
    assert vocab.clean_name("  Browser \n version ") == "Browser version"
    assert vocab.clean_name("Cafe\u0301") == "Caf\u00e9"
    assert _refusal(vocab.clean_name, " \n ") == vocab.NAME_EMPTY
    assert _refusal(vocab.clean_name, "a\u200bb") == vocab.NAME_LINE
    assert vocab.clean_name("x" * 100) == "x" * 100
    assert _refusal(vocab.clean_name, "x" * 101) == vocab.NAME_TOO_LONG


def test_help_text_is_trimmed_and_has_no_control_characters():
    assert vocab.clean_help(" two\nlines\x00 ") == "two\nlines"
    assert (vocab.clean_help(" "), vocab.clean_help(None)) == (None, None)
    assert len(vocab.clean_help("x" * 300)) == 300
    assert _refusal(vocab.clean_help, "x" * 301) == vocab.HELP_TOO_LONG


@pytest.mark.parametrize("type_, options, answer", [
    (vocab.SINGLE, [" Google  Chrome ", "Edge"], ["Google Chrome", "Edge"]),
    (vocab.TEXT, None, None),
    (vocab.TEXT, [], None),
    (vocab.TEXT, ["x"], vocab.OPTIONS_NOT_USED),
    (vocab.SINGLE, [], vocab.OPTIONS_NEEDED),
    (vocab.MULTI, None, vocab.OPTIONS_NEEDED),
    (vocab.MULTI, ["x", " "], vocab.OPTION_EMPTY),
    (vocab.MULTI, ["a\u200bb"], vocab.OPTION_LINE),
    (vocab.MULTI, ["a;b"], vocab.OPTION_SEPARATOR),
    (vocab.MULTI, ["x" * 101], vocab.OPTION_TOO_LONG),
    (vocab.MULTI, ["Web", "WEB"], vocab.OPTION_TWICE.format(option="WEB")),
    (vocab.MULTI, [str(n) for n in range(101)], vocab.TOO_MANY_OPTIONS),
    (vocab.MULTI, [str(n) for n in range(100)], [str(n) for n in range(100)]),
])
def test_only_a_choice_has_options(type_, options, answer):
    if isinstance(answer, str):
        assert _refusal(vocab.clean_options, type_, options) == answer
    else:
        assert vocab.clean_options(type_, options) == answer


@pytest.mark.parametrize("name, taken, key", [
    ("Browser version", (), "browser_version"),
    ("Größe (cm)", (), "groe_cm"),
    ("2nd review", (), "field_2nd_review"),
    ("テスト", (), "field"),
    ("テスト", ("field", "field_2"), "field_3"),
    ("Browser", ("browser",), "browser_2"),
    ("x" * 100, (), "x" * 60),
    ("x" * 100, ("x" * 60,), "x" * 58 + "_2"),
])
def test_a_key_is_made_from_the_name_and_is_never_one_that_is_taken(name, taken, key):
    assert vocab.make_key(name, taken) == key


# ── a value ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("field, sent, kept", [
    *((field, empty, None) for field in (TEXT, NUMBER, DATE, ONE, MANY, WHO) for empty in (None, "", "  ", [])),
    (TEXT, " PAY-1\r\nPAY-2\x07 ", "PAY-1\nPAY-2"),
    (TEXT, "\x00", None),
    (TEXT, "x" * 2000, "x" * 2000),
    (NUMBER, 3, 3), (NUMBER, 0, 0), (NUMBER, -2.5, -2.5), (NUMBER, 3.0, 3), (NUMBER, 1e15, 10**15),
    (DATE, " 2027-02-28 ", "2027-02-28"),
    (ONE, "Firefox", "Firefox"),
    (MANY, ["App", "Web", "App"], ["Web", "App"]),
    (WHO, PERSON.upper(), PERSON),
])
def test_a_value_as_it_is_kept(field, sent, kept):
    value = vocab.clean_value(field, sent)
    assert value == kept and type(value) is type(kept)


@pytest.mark.parametrize("field, sent, sentence", [
    (TEXT, 7, vocab.VALUE_TEXT.format(name="Ticket")),
    (TEXT, ["x"], vocab.VALUE_TEXT.format(name="Ticket")),
    (TEXT, "x" * 2001, vocab.VALUE_TEXT_LONG.format(name="Ticket")),
    *((NUMBER, bad, vocab.VALUE_NUMBER.format(name="Risk"))
      for bad in ("3", True, [3], math.nan)),
    *((NUMBER, bad, vocab.VALUE_NUMBER_LARGE.format(name="Risk"))
      for bad in (math.inf, -math.inf, 1.1e15, 10**400, -(10**400))),
    *((DATE, bad, vocab.VALUE_DATE.format(name="Due")) for bad in ("31.01.2027", "2027-02-30", "20270131", 20270131)),
    (ONE, "Opera", vocab.VALUE_CHOICE.format(name="Browser", options="Chrome, Firefox")),
    (ONE, ["Chrome"], vocab.VALUE_CHOICE.format(name="Browser", options="Chrome, Firefox")),
    (ONE, "chrome", vocab.VALUE_CHOICE.format(name="Browser", options="Chrome, Firefox")),
    (MANY, "Web", vocab.VALUE_CHOICES.format(name="Areas", options="Web, API, App")),
    (MANY, ["Web", "Desk"], vocab.VALUE_CHOICES.format(name="Areas", options="Web, API, App")),
    (WHO, "nobody", vocab.VALUE_USER.format(name="Expert")),
    (WHO, 7, vocab.VALUE_USER.format(name="Expert")),
])
def test_a_value_that_is_refused(field, sent, sentence):
    assert _refusal(vocab.clean_value, field, sent) == sentence


def test_a_case_keeps_an_option_that_is_gone():
    assert vocab.clean_value(ONE, "Opera", "Opera") == "Opera"
    assert _refusal(vocab.clean_value, ONE, "Opera", "Safari").startswith("Browser must be one of")
    assert vocab.clean_value(MANY, ["Desk", "API"], ["Desk", "Web"]) == ["API", "Desk"]
    assert _refusal(vocab.clean_value, MANY, ["Desk"], ["Web"]).startswith("Areas must be a list of")


def test_a_long_list_of_options_is_cut_in_the_sentence():
    field = Field("n", "N", vocab.SINGLE, tuple(str(n) for n in range(12)))
    assert _refusal(vocab.clean_value, field, "x") == "N must be one of: 0, 1, 2, 3, 4, 5, 6, 7, 8, 9 and 2 more."


# ── a cell of a file ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("field, cell, value", [
    *((field, " ", None) for field in (TEXT, NUMBER, DATE, ONE, MANY, WHO)),
    (TEXT, " PAY-1 ", "PAY-1"), (DATE, "2027-01-31", "2027-01-31"),
    (NUMBER, "3", 3), (NUMBER, "-2.50", -2.5), (NUMBER, "3.0", 3), (NUMBER, "1e3", 1000), (NUMBER, ".5", 0.5),
    (NUMBER, "900000000000001", 900000000000001),
    (ONE, "chrome", "Chrome"), (MANY, " app ; WEB;", ["Web", "App"]), (WHO, "Lena@Example.invalid", PERSON),
])
def test_a_cell_as_the_value_it_stands_for(field, cell, value):
    read = vocab.value_from_text(field, cell, {"lena@example.invalid": PERSON})
    assert read == value and type(read) is type(value)


@pytest.mark.parametrize("field, cell, sentence", [
    *((NUMBER, cell, vocab.VALUE_NUMBER.format(name="Risk"))
      for cell in ("three", "1,5", "0x10", "nan", "inf")),
    *((NUMBER, cell, vocab.VALUE_NUMBER_LARGE.format(name="Risk")) for cell in ("1e999", "-1e16", "9" * 5000)),
    (ONE, "Opera", vocab.VALUE_CHOICE.format(name="Browser", options="Chrome, Firefox")),
    (MANY, "Web, API", vocab.VALUE_CHOICES.format(name="Areas", options="Web, API, App")),
    (WHO, "otto", vocab.VALUE_USER.format(name="Expert")),
    (WHO, PERSON, vocab.VALUE_USER.format(name="Expert")),
])
def test_a_cell_that_is_refused(field, cell, sentence):
    assert _refusal(vocab.value_from_text, field, cell, {"lena": PERSON}) == sentence


def test_a_cell_with_an_option_that_is_gone_is_read_as_the_case_has_it():
    assert vocab.value_from_text(ONE, "opera", {}, "Opera") == "Opera"
    assert vocab.value_from_text(MANY, "desk; web", {}, ["Desk"]) == ["Web", "Desk"]
    assert _refusal(vocab.value_from_text, ONE, "opera", {}, None).startswith("Browser must be one of")


def test_a_value_as_one_cell():
    assert vocab.text_of(MANY, ["Web", "App"], {}) == "Web; App"
    assert vocab.text_of(WHO, PERSON, {PERSON: "lena"}) == "lena"
    assert vocab.text_of(WHO, PERSON, {}) == ""
    assert (vocab.text_of(NUMBER, 0, {}), vocab.text_of(None, "x", {}), vocab.text_of(TEXT, None, {})) == ("0", "x", "")


def test_the_people_that_values_name():
    values = {"expert": PERSON, "ticket": PERSON}
    assert vocab.people_in([TEXT, WHO], values) == [PERSON]
    assert vocab.people_in([WHO], {"expert": None}) == []


def test_the_sentence_for_what_is_missing():
    assert vocab.required_sentence(["Risk"]) == "Risk is required."
    assert vocab.required_sentence(["Risk", "Due"]) == "These fields are required: Risk, Due."


# ── the list filter ──────────────────────────────────────────────────────────


def test_a_filter_is_a_key_and_a_value():
    assert vocab.split_filter(" ticket :a:b ") == ("ticket", "a:b")
    assert vocab.split_filter("ticket:") == ("ticket", "")
    for bad in ("ticket", ":x", " :x", "ticket:" + "x" * 201):
        assert _refusal(vocab.split_filter, bad) == vocab.FILTER_INVALID


@pytest.mark.parametrize("field, value, ends", [
    (NUMBER, "3", (3.0, 3.0)), (NUMBER, "1..5", (1.0, 5.0)), (NUMBER, "..5", (None, 5.0)), (NUMBER, "1.5 ..", (1.5, None)),
    (DATE, "2027-01-31", ("2027-01-31", "2027-01-31")), (DATE, "2027-01-01..", ("2027-01-01", None)),
])
def test_a_number_or_a_date_is_asked_for_by_a_range(field, value, ends):
    test = vocab.parse_filter(field, value)
    assert (test.low, test.high) == ends and not test.empty
    assert test.label == f"{field.name}: {value}"


@pytest.mark.parametrize("field, value, sentence", [
    *((NUMBER, bad, vocab.FILTER_NUMBER.format(name="Risk")) for bad in ("..", "x", "1..x", "1e999", "..1e999")),
    *((DATE, bad, vocab.FILTER_DATE.format(name="Due")) for bad in ("..", "2027", "2027-01-01..x", "2027-02-30")),
    (WHO, "lena", vocab.FILTER_USER.format(name="Expert")),
])
def test_a_filter_that_the_field_cannot_be_asked(field, value, sentence):
    assert _refusal(vocab.parse_filter, field, value) == sentence


def test_no_value_and_one_value():
    for field in (TEXT, NUMBER, DATE, ONE, MANY, WHO):
        nothing = vocab.parse_filter(field, "")
        assert nothing.empty and nothing.label == f"{field.name}: no value"
    assert vocab.parse_filter(ONE, "Chrome").value == "Chrome"
    assert vocab.parse_filter(WHO, PERSON.upper()).value == str(uuid.UUID(PERSON))
