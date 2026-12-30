"""TM-1 I6: a Gherkin ``.feature`` file read as test cases (``services/test_case_import_gherkin.py``).

1. Each scenario is a row with the line it starts on. Its lines are steps, the backgrounds around it the
   preconditions, the rule the objective, the feature the suite, every tag around it a tag.
2. A scenario outline is one case: a parameter for each column of its examples, and the tables as test data.
3. What is not imported is reported. A file that cannot be read is refused with the lines that are wrong.
4. The limits hold before a large file is parsed, and count a background in every scenario that has it.
5. A scenario is judged as a row is, in words that fit a feature file.
6. A scenario has a reference made of its names, and no two scenarios of an import share one.
7. Several feature files come as one ``.zip``: rows over all of them, each with its file and line.
8. A ``.zip`` is never unpacked further than the limits that were checked on it.
9. An update from a feature file keeps what the file cannot say.
"""
from __future__ import annotations

import dataclasses
import io
import json
import tracemalloc
import uuid
import zipfile
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.core import test_library_vocab as v
from app.services import test_case_import_file as reader
from app.services import test_case_import_gherkin as gherkin
from app.services import test_case_import_job_vocab as vocab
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
    assert read("Feature:\n  Scenario: Alone\n").rows == [(2, {"title": "Alone", "external_ref": "gherkin:Alone"})]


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
    one_file = svc.Known(scenarios=True, lines=True)
    assert svc._duplicate_of(run, one_file, None, "fp") == (v.IMPORT_DUPLICATE_LINE.format(row=12), {"row": 12})
    assert svc._duplicate_of(run, svc.Known(), None, "fp") == (v.IMPORT_DUPLICATE_ROW.format(row=12), {"row": 12})
    # The rows of several files are not lines of any one of them.
    assert svc._duplicate_of(run, svc.Known(scenarios=True), None, "fp") == (v.IMPORT_DUPLICATE_ROW.format(row=12), {"row": 12})


# ── 6 ────────────────────────────────────────────────────────────────────────


def refs(text: str | bytes, names: gherkin.Names | None = None) -> list[str | None]:
    raw = text if isinstance(text, bytes) else text.encode("utf-8")
    return [found.get("external_ref") for _line, found in gherkin.read_feature(raw, names).rows]


def test_the_reference_of_a_scenario_is_its_feature_its_rule_and_its_name():
    assert refs(FEATURE) == [
        "gherkin:Checkout / Pay with a card", "gherkin:Checkout / Pay by transfer",
        "gherkin:Checkout / One default card / Choose <card>",
    ]
    assert "external_ref" in gherkin.COLUMNS


def test_the_reference_stays_when_everything_but_the_names_changes():
    moved = FEATURE.replace("@smoke @card", "@later").replace("When I pay with a card", "When I pay").replace("\n", "\r\n")
    assert refs("# a new first line\n\n" + moved) == refs(FEATURE)
    assert refs("Feature:   Check \t out\n  Scenario:  Pay   now\n") == ["gherkin:Check out / Pay now"]


def test_a_scenario_without_a_name_has_no_reference():
    assert refs("Feature: F\n  Scenario:\n    Given x\n") == [None]


def test_the_second_scenario_of_a_name_is_told_apart_and_says_so():
    text = "Feature: F\n  Scenario: Pay\n  Scenario: Pay (2)\n  Scenario: Pay\n  Scenario: Pay\n"
    feature = read(text)
    assert [found["external_ref"] for _line, found in feature.rows] == [
        "gherkin:F / Pay", "gherkin:F / Pay (2)", "gherkin:F / Pay (3)", "gherkin:F / Pay (4)",
    ]
    assert feature.notes == {4: [gherkin.SAME_NAME], 5: [gherkin.SAME_NAME]}
    # A scenario of the same name in another rule, or another feature, is another scenario.
    apart = "Feature: F\n  Scenario: Pay\n  Rule: Guests\n    Scenario: Pay\n"
    assert refs(apart) == ["gherkin:F / Pay", "gherkin:F / Guests / Pay"] and read(apart).notes == {}


def test_a_long_name_ends_in_a_mark_of_all_of_it():
    long = "x" * 300
    first, second = refs(f"Feature: F\n  Scenario: {long}a\n  Scenario: {long}b\n")
    assert len(first) == len(second) == gherkin.REF_MAX and first != second
    assert first.startswith("gherkin:F / xxx") and first[-13] == "~"
    assert refs(f"Feature: F\n  Scenario: {long}a\n") == [first]              # the same on every import


@pytest.mark.parametrize("name", ["Zahlung über Karte", "支払い: カード", "Pay 50% / 2", "a:b", "  'quoted'  ", "é" * 300])
def test_the_reference_is_one_the_product_stores_as_it_is(name):
    [found] = refs(f"Feature: Kasse\n  Scenario: {name}\n")
    assert v.normalize_external_ref(found) == found and len(found) <= v.EXTERNAL_REF_MAX
    assert svc.check_row(2, {"title": name.strip(), "external_ref": found}, scenario=True).fields["external_ref"] == found


def test_two_files_with_a_feature_of_the_same_name_do_not_share_a_reference():
    names = gherkin.Names()
    text = "Feature: Login\n  Scenario: Sign in\n"
    assert refs(text, names) == ["gherkin:Login / Sign in"]
    assert refs(text, names) == ["gherkin:Login / Sign in (2)"]
    assert refs(text) == ["gherkin:Login / Sign in"]                           # each import counts from the start


# ── 7 ────────────────────────────────────────────────────────────────────────

LOGIN = "Feature: Login\n  Scenario: Sign in\n    Given a user\n"
PAY = "@web\nFeature: Pay\n  # by card\n  Scenario: Card\n    When I pay\n\n  Scenario: Cash\n    When I pay\n"


def zipped(files: dict[str, str | bytes], method: int = zipfile.ZIP_DEFLATED) -> bytes:
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w", method) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return packed.getvalue()


def unpacked(content: bytes, limits: reader.Limits = reader.DIRECT) -> tuple[reader.ParsedImport, list]:
    parsed = reader.ParsedImport(format=v.GHERKIN, archive=True)
    return parsed, list(reader.read_rows(parsed, content, limits=limits))


def refusal(content: bytes, limits: reader.Limits = reader.DIRECT, status: int = 422) -> object:
    with pytest.raises(HTTPException) as caught:
        unpacked(content, limits)
    assert caught.value.status_code == status
    return caught.value.detail


def test_a_zip_is_feature_files_and_its_name_says_so():
    assert (reader.format_of("Features.ZIP"), reader.is_archive("Features.ZIP")) == (v.GHERKIN, True)
    assert not reader.is_archive("login.feature") and not reader.is_archive("cases.xlsx")
    parsed = reader.parse_upload("features.zip", zipped({"login.feature": LOGIN}))
    assert (parsed.format, parsed.archive, parsed.mapping_report()) == (v.GHERKIN, True, None)
    assert not reader.parse_upload("login.feature", LOGIN.encode()).archive


def test_the_rows_count_over_all_the_files_in_the_order_of_their_paths():
    content = zipped({"web/pay.feature": PAY, "Web/a.feature": LOGIN.replace("Login", "Zebra"), "login.feature": LOGIN})
    parsed, rows = unpacked(content)
    assert [(number, found["title"]) for number, found in rows] == [(1, "Sign in"), (2, "Sign in"), (3, "Card"), (4, "Cash")]
    assert parsed.places == {
        1: reader.Place("login.feature", 2), 2: reader.Place("Web/a.feature", 2),
        3: reader.Place("web/pay.feature", 4), 4: reader.Place("web/pay.feature", 7),
    }
    assert (parsed.unread, parsed.notes) == ({}, {})
    # Whatever order the archive lists them in.
    again, _rows = unpacked(zipped({"login.feature": LOGIN, "Web/a.feature": LOGIN.replace("Login", "Zebra"), "web/pay.feature": PAY}))
    assert again.places == parsed.places


def test_the_report_of_a_zip_says_what_was_read_and_which_files_were_left_out():
    parsed, _rows = unpacked(zipped({
        "pay.feature": PAY, "login.feature": LOGIN, "notes.feature": "Feature: Later\n", "README.md": "x",
        "steps/pay.py": "x", "empty.feature": "",
    }))
    assert parsed.headers() == {
        "recognised": ["Feature", "Scenario", "Steps", "Tags"],
        "ignored": ["Comments", "2 other files", "2 feature files without a scenario"], "unknown": [],
    }
    one, _rows = unpacked(zipped({"login.feature": LOGIN, "a.txt": "x", "b.feature": "# nothing\n"}))
    assert one.headers()["ignored"] == ["1 other file", "1 feature file without a scenario"]


@pytest.mark.parametrize(("name", "path"), [
    ("features/login.feature", "features/login.feature"),
    ("features\\win\\Login.FEATURE", "features/win/Login.FEATURE"),
    ("./a//b.feature", "a/b.feature"),
    ("a\x00b\x1f.feature", "ab.feature"),
    ("login.feature.txt", None), ("features/", None), ("feature", None),
    ("node_modules/pkg/x.feature", None), ("a/node_modules/x.feature", None),
    (".git/x.feature", None), ("a/.cache/x.feature", None), ("a/.hidden.feature", None),
    ("__MACOSX/a/._login.feature", None), ("a/._login.feature", None),
    ("../x.feature", None),
])
def test_which_files_of_a_zip_are_feature_files_of_the_project(name, path):
    assert reader.feature_path(name) == path


def test_a_long_path_keeps_its_end():
    shown = reader.feature_path("/".join(["folder"] * 60) + "/login.feature")
    assert len(shown) == v.IMPORT_SOURCE_FILE_CHARS and shown.startswith("…") and shown.endswith("/folder/login.feature")


def test_a_file_that_cannot_be_read_is_a_row_and_the_others_are_read():
    broken = "Feature: A\n  Scenario: One\n    Given x\n  and then some\n"
    parsed, rows = unpacked(zipped({"a.feature": broken, "b.feature": LOGIN}))
    assert rows == [(1, {}), (2, rows[1][1])] and rows[1][1]["title"] == "Sign in"
    assert parsed.places == {1: reader.Place("a.feature"), 2: reader.Place("b.feature", 2)}
    assert parsed.unread == {1: gherkin.NOT_READABLE.format(problems="Line 4: 'and then some' is not expected here.")}
    # A file that is not text is one too.
    parsed, rows = unpacked(zipped({"a.feature": b"\xff\xfe\x00F", "b.feature": LOGIN}))
    assert list(parsed.unread) == [1] and len(rows) == 2


def test_two_files_with_the_same_scenario_are_told_apart_by_their_order():
    parsed, rows = unpacked(zipped({"b/login.feature": LOGIN, "a/login.feature": LOGIN}))
    assert [found["external_ref"] for _row, found in rows] == ["gherkin:Login / Sign in", "gherkin:Login / Sign in (2)"]
    assert parsed.notes == {2: [gherkin.SAME_NAME]}


def test_a_zip_without_anything_to_import_is_refused():
    assert refusal(zipped({"README.md": "x", ".git/a.feature": LOGIN})) == v.IMPORT_ARCHIVE_NO_FEATURE
    assert refusal(zipped({"a.feature": "Feature: A\n", "b.feature": ""})) == v.IMPORT_ARCHIVE_NO_SCENARIO
    assert refusal(b"Feature: F\n", status=400) == v.IMPORT_NOT_A_FILE
    whole = zipped({"a.feature": LOGIN})
    assert refusal(whole[:-30]) == refusal(whole[:40]) == v.IMPORT_ARCHIVE_UNREADABLE


def test_what_is_said_of_the_files_together_fits_a_folder_as_well():
    """The page and the command line pack a folder themselves: who chose a folder never made a .zip file."""
    for said in (v.IMPORT_ARCHIVE_TOO_LARGE, v.IMPORT_ARCHIVE_NO_SCENARIO, vocab.SENTENCES["archive_too_large"]):
        assert ".zip" not in said and "feature files" in said
    assert vocab.SENTENCES["archive_too_large"] == "The feature files come to more than 20 MB together. Import them in parts."


def test_the_limits_of_a_zip_are_on_each_file_on_all_of_them_and_on_the_rows():
    large = "#" + "x" * v.IMPORT_MAX_FEATURE_BYTES
    assert refusal(zipped({"a.feature": LOGIN, "b.feature": large})) == {"code": "import_too_large", "message": v.IMPORT_FEATURE_TOO_LARGE}
    half = "#" + "x" * (v.IMPORT_MAX_FEATURE_BYTES // 2) + "\n" + LOGIN
    together = zipped({"a.feature": half, "b.feature": half})
    assert refusal(together) == {"code": "import_too_large", "message": v.IMPORT_ARCHIVE_TOO_LARGE}
    _parsed, rows = unpacked(together, runner.LIMITS)                           # the background import takes it
    assert len(rows) == 2
    part = "#" + "x" * (vocab.JOB_MAX_ARCHIVE_BYTES // 5) + "\n" + LOGIN
    assert len(part) < runner.LIMITS.feature_bytes
    assert refusal(zipped({f"{n}.feature": part for n in range(5)}), runner.LIMITS) == vocab.SENTENCES["archive_too_large"]

    files = {f"{n}.feature": many(v.IMPORT_MAX_ROWS // 4 + 1).replace("Feature: F", f"Feature: F{n}") for n in range(4)}
    assert refusal(zipped(files)) == {"code": "import_too_large", "message": v.IMPORT_TOO_MANY_ROWS}
    _parsed, rows = unpacked(zipped(files), runner.LIMITS)
    assert len(rows) == v.IMPORT_MAX_ROWS + 4

    # A file that is not read is a row as well: a zip of broken files cannot be longer than one of scenarios.
    three = dataclasses.replace(reader.DIRECT, rows=3)
    broken = {f"{n}.feature": "Feature: F\n  Scenario: One\n    Given x\n  and then some\n" for n in range(3)}
    assert len(unpacked(zipped(broken), three)[1]) == len(unpacked(zipped({**broken, "empty.feature": ""}), three)[1]) == 3
    assert refusal(zipped({**broken, "3.feature": broken["0.feature"]}), three) == refusal(zipped({**broken, "3.feature": LOGIN}), three)
    assert refusal(zipped({**broken, "3.feature": LOGIN}), three) == {"code": "import_too_large", "message": v.IMPORT_TOO_MANY_ROWS}

    background = "  Background:\n    Given " + "x" * 40_000 + "\n"
    heavy = {f"{n}.feature": many(40, background).replace("Feature: F", f"Feature: F{n}") for n in range(4)}
    assert refusal(zipped(heavy)) == {"code": "import_too_large", "message": v.IMPORT_FEATURE_TOO_MUCH_TEXT}


# ── 8 ────────────────────────────────────────────────────────────────────────


def _patched(content: bytes, marker: bytes, at: int, value: bytes) -> bytes:
    start = content.rfind(marker)
    assert start >= 0
    return content[:start + at] + value + content[start + at + len(value):]


def test_a_zip_that_lists_too_much_is_refused_before_its_list_is_read(monkeypatch):
    content = zipped({"a.feature": LOGIN})
    long_list = _patched(content, b"PK\x05\x06", 12, (v.IMPORT_ARCHIVE_DIRECTORY_BYTES + 1).to_bytes(4, "little"))
    # The 64-bit format has a second length that would be believed over the first: such a file is not taken.
    at = content.rfind(b"PK\x05\x06")
    second_length = content[:at] + b"PK\x06\x07" + bytes(16) + content[at:]
    monkeypatch.setattr(reader.zipfile, "ZipFile", lambda *_a, **_k: pytest.fail("the list was read"))
    assert refusal(long_list) == v.IMPORT_ARCHIVE_TOO_MANY
    assert refusal(second_length) == v.IMPORT_ARCHIVE_UNREADABLE


def test_a_zip_with_more_files_than_the_limit_is_refused(monkeypatch):
    monkeypatch.setattr(reader, "IMPORT_ARCHIVE_MAX_ENTRIES", 3)
    files = {f"{n}.txt": "" for n in range(3)}
    assert refusal(zipped({**files, "a.feature": LOGIN})) == v.IMPORT_ARCHIVE_TOO_MANY
    assert len(unpacked(zipped({"0.txt": "", "1.txt": "", "a.feature": LOGIN}))[1]) == 1


def test_a_file_that_unpacks_to_more_than_it_says_is_not_unpacked_further():
    """30 MB behind a size of 100 bytes: the limits were checked on the 100."""
    bomb = zipped({"a.feature": b"\n" * 30_000_000, "b.feature": LOGIN})
    first = bomb.find(b"PK\x01\x02")
    assert bomb[first + 46:first + 55] == b"a.feature"
    bomb = bomb[:first + 24] + (100).to_bytes(4, "little") + bomb[first + 28:]
    assert len(bomb) < 100_000
    tracemalloc.start()
    try:
        parsed, rows = unpacked(bomb)
        _now, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 4_000_000, peak
    assert parsed.unread == {1: v.IMPORT_ARCHIVE_MEMBER} and [number for number, _found in rows] == [1, 2]


def test_a_file_packed_in_a_way_that_is_not_bounded_is_not_unpacked(monkeypatch):
    """``zipfile`` unpacks all it is given of a bzip2 or an LZMA member, whatever size was asked for."""
    both = io.BytesIO()
    with zipfile.ZipFile(both, "w") as archive:
        archive.writestr("a.feature", LOGIN, zipfile.ZIP_BZIP2)
        archive.writestr("b.feature", LOGIN.replace("Login", "Other"), zipfile.ZIP_STORED)
        archive.writestr("c.feature", LOGIN.replace("Login", "Third"), zipfile.ZIP_DEFLATED)
    opened, real = [], zipfile.ZipFile.open

    def watched(self, member, *args, **kwargs):
        opened.append(member.filename)
        return real(self, member, *args, **kwargs)

    monkeypatch.setattr(zipfile.ZipFile, "open", watched)
    parsed, rows = unpacked(both.getvalue())
    assert opened == ["b.feature", "c.feature"]
    assert parsed.unread == {1: v.IMPORT_ARCHIVE_MEMBER}
    assert [found.get("suite_name") for _number, found in rows] == [None, "Other", "Third"]


def test_a_file_behind_a_password_is_a_row_that_says_it_could_not_be_read():
    content = zipped({"a.feature": LOGIN, "b.feature": LOGIN.replace("Login", "Other")})
    first = content.find(b"PK\x01\x02")
    locked = content[:first + 8] + (1).to_bytes(2, "little") + content[first + 10:]
    parsed, rows = unpacked(locked)
    assert parsed.unread == {1: v.IMPORT_ARCHIVE_MEMBER} and rows[1][1]["title"] == "Sign in"


# ── 9 ────────────────────────────────────────────────────────────────────────


def test_a_row_says_where_it_is_from():
    places = {3: reader.Place("web/pay.feature", 12), 4: reader.Place("broken.feature")}
    several = svc.Known(scenarios=True, places=places)
    assert (several.where(3), several.where(4)) == ("web/pay.feature, line 12", "broken.feature")
    assert svc.Known(scenarios=True, lines=True).where(12) == "line 12"
    assert svc.Known().where(12) == "row 12"


def test_an_update_from_a_feature_file_keeps_what_the_file_cannot_say():
    stored = SimpleNamespace(
        steps=[
            {"action": "When I pay", "expected_result": "The total shows"},
            {"action": "Then I leave", "expected_result": ""},
            {"action": "When I pay", "expected_result": "A receipt is sent"},
        ],
        parameters=[
            {"name": "card", "value": "Visa", "mode": "iteration", "masked": False},
            {"name": "pin", "value": "0000", "mode": "masked", "masked": True},
        ],
    )
    check = svc.RowCheck(row=4, fields={
        "steps": [
            {"step_number": 1, "action": "When I pay", "expected_result": ""},
            {"step_number": 2, "action": "When I pay", "expected_result": ""},
            {"step_number": 3, "action": "When I pay", "expected_result": ""},
            {"step_number": 4, "action": "Then I stay", "expected_result": ""},
        ],
        "parameters": [
            {"name": "card", "value": "Visa | Amex"}, {"name": "pin", "value": "1234"}, {"name": "new", "value": "x"},
        ],
    }, reasons=[], warnings=[])
    svc._keep_beside_the_file(check, stored)
    assert [step["expected_result"] for step in check.fields["steps"]] == ["The total shows", "A receipt is sent", "", ""]
    assert check.fields["parameters"] == [
        {"name": "card", "value": "Visa | Amex", "mode": "iteration", "masked": False},
        {"name": "pin", "value": None, "mode": "masked", "masked": True},      # hidden on purpose: its value stays
        {"name": "new", "value": "x"},
    ]


def test_a_scenario_that_has_a_case_says_whether_it_changed():
    case_id, project = uuid.uuid4(), uuid.uuid4()
    ref = "gherkin:Login / Sign in"
    run = svc.Run(project_id=project, file_name="login.feature", options=svc.Options(), fingerprints={"same": (case_id, "Sign in")})
    known = svc.Known(scenarios=True, lines=True, refs={ref: (case_id, "Sign in")})
    of = {"case_id": case_id, "title": "Sign in"}
    assert svc._duplicate_of(run, known, ref, "same") == (v.IMPORT_DUPLICATE_EXISTING, of)
    assert svc._duplicate_of(run, known, ref, "other") == (v.IMPORT_DUPLICATE_SCENARIO, of)
    # Another case of the project reads as the file does now. The scenario's own case does not: the two differ.
    run.fingerprints["elsewhere"] = (uuid.uuid4(), "Sign in, copied")
    assert svc._duplicate_of(run, known, ref, "elsewhere") == (v.IMPORT_DUPLICATE_SCENARIO, of)
    # A reference that a column of a spreadsheet gave is named, as before.
    assert svc._duplicate_of(run, svc.Known(refs=known.refs), ref, "other") == (v.IMPORT_DUPLICATE_REF.format(ref=ref), of)
