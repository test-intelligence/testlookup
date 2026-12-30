"""TM-1 I6: a Gherkin ``.feature`` file read as test cases (``services/test_case_import_gherkin.py``).

1. Each scenario is a row with the line it starts on. Its lines are steps, the backgrounds around it the
   preconditions, the rule the objective, the feature the suite, every tag around it a tag.
2. A scenario outline is one case: a parameter for each column of its examples, and the tables as test data.
3. What is not imported is reported. A file that cannot be read is refused with the lines that are wrong.
4. The limits hold before a large file is parsed, and count a background in every scenario that has it.
5. A scenario is judged as a row is, in words that fit a feature file.
"""
from __future__ import annotations

import json
import uuid

import pytest
from fastapi import HTTPException

from app.core import test_library_vocab as v
from app.services import test_case_import_file as reader
from app.services import test_case_import_gherkin as gherkin
from app.services import test_case_import_service as svc
from app.worker import test_case_import_runner as runner

FEATURE = '''\
# owned by the payments team
@payments
Feature: Checkout
  As a customer
  I want to pay

  Background:
    Given a customer with a full basket
    And these items:
      | item | price |
      | tea  | 3.50  |

  @smoke @card
  Scenario: Pay with a card
    The happy path.

      Indented on purpose.

    When I pay with a card
    * I confirm
    Then the order is "paid"
    But no e-mail is sent

  Scenario: Pay by transfer
    When I send this message
      """json
      {"amount": 3.5,
        "to": "shop"}
      """
    Then I see it

  Rule: One default card
    A customer has at most one.

    Background: Two cards
      Given two cards

    @smoke
    Scenario Outline: Choose <card>
      When I choose <card>
      Then <card> is the default

      @new
      Examples: Known cards
        | card | note      |
        | Visa | a \\| b    |
        | Amex | two\\nlines |

      Examples:
        | card |  |
        | JCB  | x |
'''


def read(text: str | bytes) -> gherkin.FeatureFile:
    return gherkin.read_feature(text if isinstance(text, bytes) else text.encode("utf-8"))


def row(text: str, title: str) -> dict[str, str]:
    return next(row for _line, row in read(text).rows if row.get("title") == title)


def steps(row: dict[str, str]) -> list[str]:
    return [step["action"] for step in json.loads(row["steps_json"])]


def refused(text: str | bytes) -> str:
    with pytest.raises(gherkin.FeatureError) as caught:
        read(text)
    return str(caught.value)


# ── 1 ────────────────────────────────────────────────────────────────────────


def test_each_scenario_is_a_row_with_the_line_it_starts_on():
    found = read(FEATURE).rows
    lines = FEATURE.splitlines()
    assert [(row["title"], row["suite_name"]) for _line, row in found] == [
        ("Pay with a card", "Checkout"), ("Pay by transfer", "Checkout"), ("Choose <card>", "Checkout"),
    ]
    for line, row_ in found:
        assert lines[line - 1].strip().endswith(row_["title"])


def test_the_lines_of_a_scenario_are_its_steps_with_their_keywords():
    card = row(FEATURE, "Pay with a card")
    assert steps(card) == ["When I pay with a card", "I confirm", 'Then the order is "paid"', "But no e-mail is sent"]
    assert card["description"] == "The happy path.\n\n  Indented on purpose."
    assert svc.parse_steps_json(card["steps_json"])[1] == {"step_number": 2, "action": "I confirm", "expected_result": ""}


def test_a_doc_string_stays_in_its_step_as_it_is_written():
    assert steps(row(FEATURE, "Pay by transfer")) == [
        'When I send this message\n"""json\n{"amount": 3.5,\n  "to": "shop"}\n"""', "Then I see it",
    ]


def test_the_backgrounds_around_a_scenario_are_its_preconditions():
    outer = "Given a customer with a full basket\nAnd these items:\n| item | price |\n| tea  | 3.50  |"
    assert row(FEATURE, "Pay with a card")["preconditions"] == outer
    assert row(FEATURE, "Choose <card>")["preconditions"] == f"{outer}\nTwo cards\nGiven two cards"


def test_the_rule_is_the_objective_and_only_of_its_own_scenarios():
    assert row(FEATURE, "Choose <card>")["objective"] == "One default card\nA customer has at most one."
    assert "objective" not in row(FEATURE, "Pay with a card")


def test_the_tags_around_a_scenario_are_its_tags():
    assert row(FEATURE, "Pay with a card")["tags"] == "payments;smoke;card"
    assert row(FEATURE, "Pay by transfer")["tags"] == "payments"
    assert row(FEATURE, "Choose <card>")["tags"] == "payments;smoke;new"
    twice = "@a @b\nFeature: F\n  @b @a @c\n  Scenario: One\n    Given x\n"
    assert row(twice, "One")["tags"] == "a;b;c"


def test_a_scenario_with_nothing_around_it_has_only_what_it_says():
    assert read("Feature:\n  Scenario: Alone\n").rows == [(2, {"title": "Alone"})]


@pytest.mark.parametrize(("text", "first", "suite"), [
    ("# language: fr\nFonctionnalité: Paiement\n  Scénario: Par carte\n    Soit un client\n", "Soit un client", "Paiement"),
    ("# language: ja\n機能: 支払い\n  シナリオ: カード\n    前提顧客がいる\n", "前提顧客がいる", "支払い"),
])
def test_the_keywords_of_another_language_are_read(text, first, suite):
    [(_line, found)] = read(text).rows
    assert (steps(found), found["suite_name"]) == ([first], suite)


@pytest.mark.parametrize("ending", ["\r\n", "\r"])
def test_the_line_endings_and_a_byte_order_mark_change_nothing(ending):
    assert read(("\ufeff" + FEATURE.replace("\n", ending)).encode("utf-8")).rows == read(FEATURE).rows


def test_a_feature_file_is_text_and_never_the_name_of_a_file(tmp_path):
    kept = tmp_path / "kept.feature"
    kept.write_text("Feature: Kept\n  Scenario: Secret\n", encoding="utf-8")
    assert "is not expected here" in refused(str(kept))


# ── 2 ────────────────────────────────────────────────────────────────────────


def test_an_outline_is_one_case_with_a_parameter_for_each_named_column():
    outline = row(FEATURE, "Choose <card>")
    assert steps(outline) == ["When I choose <card>", "Then <card> is the default"]
    assert svc.parse_parameters_json(outline["parameters_json"]) == [
        {"name": "card", "value": "Visa | Amex | JCB", "mode": None, "masked": False},
        {"name": "note", "value": "a \\| b | two\\nlines", "mode": None, "masked": False},
    ]


def test_the_examples_are_kept_as_test_data_as_the_author_lined_them_up():
    assert row(FEATURE, "Choose <card>")["test_data"] == (
        "Known cards\n| card | note      |\n| Visa | a \\| b    |\n| Amex | two\\nlines |\n\n| card |  |\n| JCB  | x |"
    )


def test_an_outline_without_rows_keeps_the_names_and_one_without_a_table_has_no_parameters():
    text = "Feature: F\n  Scenario Outline: One\n    Given <a>\n    Examples:\n"
    assert "parameters_json" not in row(text, "One") and "test_data" not in row(text, "One")
    assert json.loads(row(text + "      | a |\n", "One")["parameters_json"]) == [{"name": "a", "value": None}]


# ── 3 ────────────────────────────────────────────────────────────────────────


def test_what_was_read_and_what_was_left_out_is_reported():
    found = read(FEATURE)
    assert found.read == ["Feature", "Rule", "Background", "Scenario", "Steps", "Examples", "Tags"]
    assert found.left_out == ["Feature description", "Comments"]
    plain = read("Feature: F\n  Scenario: One\n    Given x\n")
    assert (plain.read, plain.left_out) == (["Feature", "Scenario", "Steps"], [])


@pytest.mark.parametrize(("text", "sentence"), [
    ("", gherkin.NO_SCENARIO),
    ("Feature: Empty\n  Later.\n", gherkin.NO_SCENARIO),
    ("Feature: F\n  Rule: R\n", gherkin.NO_SCENARIO),
    ("Title,Steps\nPay,Open\n", "Line 1: 'Title,Steps' is not expected here. Line 2: 'Pay,Open' is not expected here."),
    ("Feature: F\n  Scenario: S\n    Given x\n    given y\n", "Line 4: 'given y' is not expected here."),
    ("Feature: F\n  Scenario: S\n    Given x\n      | a | b |\n      | 1 |\n", gherkin.UNEVEN_TABLE.format(line=5)),
    ("# language: xx\nFeature: F\n", gherkin.UNKNOWN_LANGUAGE.format(line=1, text="# language: xx")),
    ('Feature: F\n  Scenario: S\n    Given x\n      """\n      open\n', gherkin.ENDS_EARLY),
    ("Feature: F\n  Scenario: S\n    Given x\n" + "".join(f"    no {n}\n" for n in range(5)),
     "Line 4: 'no 0' is not expected here. Line 5: 'no 1' is not expected here. "
     "Line 6: 'no 2' is not expected here. And 2 more."),
])
def test_a_file_that_cannot_be_read_says_which_lines_are_wrong(text, sentence):
    said = refused(text)
    assert said == (sentence if sentence == gherkin.NO_SCENARIO else gherkin.NOT_READABLE.format(problems=sentence))


def test_a_long_line_is_not_repeated_whole():
    assert len(refused("nothing " * 500)) < 200


def test_text_that_is_not_utf_8_is_refused():
    assert refused("Feature: Café\n".encode("latin-1")) == gherkin.NOT_UTF8


# ── 4 ────────────────────────────────────────────────────────────────────────


def parse(content: str | bytes, name: str = "login.feature") -> reader.ParsedImport:
    return reader.parse_upload(name, content if isinstance(content, bytes) else content.encode("utf-8"))


def detail(content: str | bytes, limits: reader.Limits = reader.DIRECT) -> object:
    raw = content if isinstance(content, bytes) else content.encode("utf-8")
    with pytest.raises(HTTPException) as caught:
        list(reader.read_rows(reader.ParsedImport(format=v.GHERKIN), raw, limits=limits))
    assert caught.value.status_code == 422
    return caught.value.detail


def many(count: int, before: str = "") -> str:
    return "Feature: F\n" + before + "".join(f"  Scenario: Number {n}\n    Given {n}\n" for n in range(count))


def test_the_reader_answers_rows_and_a_report_without_columns_to_map():
    parsed = parse(FEATURE, "Checkout.FEATURE")
    assert (parsed.format, len(parsed.rows)) == ("gherkin", 3)
    assert parsed.headers() == {"recognised": read(FEATURE).read, "ignored": ["Feature description", "Comments"], "unknown": []}
    assert parsed.mapping_report() is None
    assert {"title", "steps_json", "tags"} <= parsed.fields and "status" not in parsed.fields


def test_control_characters_are_dropped_before_they_can_reach_the_database():
    [(_line, found)] = parse(b"Feature: F\n  Scenario: O\x00n\x0be\n    Given x\x1f\ty\n").rows
    assert (found["title"], steps(found)) == ("One", ["Given x\ty"])


def test_what_is_wrong_with_the_file_is_the_refusal():
    assert detail("nonsense") == gherkin.NOT_READABLE.format(problems="Line 1: 'nonsense' is not expected here.")


def test_a_feature_file_over_the_limit_is_refused_before_it_is_parsed(monkeypatch):
    monkeypatch.setattr(reader, "read_feature", lambda _content: pytest.fail("it was parsed"))
    large = b"#" * (v.IMPORT_MAX_FEATURE_BYTES + 1)
    assert detail(large) == {"code": "import_too_large", "message": v.IMPORT_FEATURE_TOO_LARGE}
    assert detail(b"#" * (runner.LIMITS.feature_bytes + 1), runner.LIMITS) == runner.LIMITS.feature_too_large


def test_more_scenarios_than_the_direct_import_takes_go_to_the_background():
    assert len(parse(many(v.IMPORT_MAX_ROWS)).rows) == v.IMPORT_MAX_ROWS
    over = many(v.IMPORT_MAX_ROWS + 1)
    assert detail(over) == {"code": "import_too_large", "message": v.IMPORT_TOO_MANY_ROWS}
    parsed = reader.ParsedImport(format=v.GHERKIN)
    assert len(list(reader.read_rows(parsed, over.encode(), limits=runner.LIMITS))) == v.IMPORT_MAX_ROWS + 1


def test_a_background_counts_in_each_scenario_that_has_it():
    """A file of 110 KB would write 80 MB of preconditions."""
    background = "  Background:\n    Given " + "x" * 40_000 + "\n"
    assert detail(many(2_000, background)) == {"code": "import_too_large", "message": v.IMPORT_FEATURE_TOO_MUCH_TEXT}
    assert detail(many(2_000, background), runner.LIMITS) == runner.LIMITS.feature_too_much_text
    assert len(parse(many(100, background)).rows) == 100


# ── 5 ────────────────────────────────────────────────────────────────────────


def check(text: str, title: str) -> svc.RowCheck:
    line, raw = next(one for one in read(text).rows if one[1].get("title", "") == title)
    return svc.check_row(line, raw, scenario=True)


def test_a_scenario_is_checked_as_a_row_is():
    found = check(FEATURE, "Choose <card>")
    assert found.reasons == found.warnings == []
    assert found.fields["tags"] == ["payments", "smoke", "new"]
    assert [step["step_number"] for step in found.fields["steps"]] == [1, 2]
    assert [one["name"] for one in found.fields["parameters"]] == ["card", "note"]
    assert (found.fields["priority"], found.fields["test_type"], found.fields["is_automated"]) == ("medium", "functional", False)


def test_a_scenario_without_a_name_is_told_what_it_lacks():
    assert check("Feature: F\n  Scenario:\n    Given x\n", "").reasons == [v.IMPORT_ROW_SCENARIO_NAME]
    assert svc.check_row(2, {"title": ""}).reasons == [v.IMPORT_ROW_TITLE]


def test_a_leading_quote_is_the_authors_own():
    title = "'+1' is counted"
    found = check(f"Feature: F\n  Scenario: {title}\n", title)
    assert (found.fields["title"], found.warnings) == (title, [])
    assert svc.check_row(2, {"title": title}).fields["title"] == title[1:]          # as an export writes it


def test_a_part_that_is_too_long_is_called_what_the_file_calls_it():
    long = "x" * (v.IMPORT_MAX_CELL_CHARS + 1)
    text = f"Feature: F\n  Background:\n    Given {long}\n  Scenario: One\n    Given {long}\n"
    assert check(text, "One").reasons == [v.IMPORT_ROW_CELL_TOO_LONG.format(column=name) for name in ("Background", "Steps")]


def test_a_repeated_scenario_names_the_line_of_the_first():
    run = svc.Run(project_id=uuid.uuid4(), file_name="login.feature", options=svc.Options(), seen_rows={"fp": 12})
    assert svc._duplicate_of(run, svc.Known(scenarios=True), None, "fp") == (v.IMPORT_DUPLICATE_LINE.format(row=12), {"row": 12})
    assert svc._duplicate_of(run, svc.Known(), None, "fp") == (v.IMPORT_DUPLICATE_ROW.format(row=12), {"row": 12})
