"""TM-2 E1 / TM-1 I1, I2: the parts of the case file that need no database.

The Requirements cell and how it reads back, a case's reference in another system,
and what the dry run shows of a change: both sides, a long text cut to where it
differs, and never more than one answer may hold.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

from app.core import test_library_vocab as V
from app.services import test_case_external_ref as external_refs
from app.services import test_case_file_columns as columns
from app.services import test_case_import_changes as changes


def _link(key, link_type="verifies"):
    return {"requirement_key": key, "requirement_key_norm": key.upper(), "link_type": link_type}


# ── requirements ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("links", "cell"), [
    ([], ""),
    ([_link("REQ-1")], "REQ-1"),
    ([_link("REQ-1"), _link("REQ-2", "partially_verifies"), _link("REQ-3", "related")],
     "REQ-1; REQ-2 (partially verifies); REQ-3 (related)"),
    # A key with the separator in it, and one that ends in the words of a link type.
    ([_link("A;B"), _link("Pay (related)")], "A\\;B; Pay (related) (verifies)"),
])
def test_the_requirements_cell_reads_back_as_it_was_written(links, cell):
    assert columns.requirements_cell(links) == cell
    assert columns.parse_requirements(cell) == links


def test_a_typed_cell_may_use_lines_any_case_and_repeats():
    assert columns.parse_requirements(" req-1 (Partially_Verifies)\n;REQ-1; REQ-2 (RELATED) ;") == [
        {"requirement_key": "req-1", "requirement_key_norm": "REQ-1", "link_type": "partially_verifies"},
        _link("REQ-2", "related"),
    ]


@pytest.mark.parametrize("suffix", ["\\", "\\\\", "\\\\\\", "\\;part", ";", ""])
@pytest.mark.parametrize("link_type", ["verifies", "partially_verifies", "related"])
def test_c2_backslashes_and_semicolons_round_trip_between_links(suffix, link_type):
    links = [_link("REQ-1" + suffix, link_type), _link("REQ-2"), _link("REQ-3\\")]
    assert columns.parse_requirements(columns.requirements_cell(links)) == links


def test_c2_legacy_backslashes_are_not_reinterpreted_as_new_escapes():
    # Existing files did not double literal backslashes. Keep their spelling,
    # including two backslashes in the middle of a key and escaped semicolons.
    assert columns.parse_requirements(r"A\\B; C\;D; E\F") == [
        _link("A\\\\B"), _link("C;D"), _link("E\\F"),
    ]


def test_a_key_that_is_too_long_is_said_as_the_rows_reason():
    with pytest.raises(ValueError, match="requirement keys separated by ;"):
        columns.parse_requirements("REQ-1; " + "x" * 201)


def test_the_same_links_in_another_order_or_spelling_are_the_same():
    one, other = [_link("REQ-1"), _link("REQ-2")], [_link("req-2"), _link("REQ-1")]
    assert columns.same_links(one, other)
    assert not columns.same_links(one, [_link("REQ-1"), _link("REQ-2", "related")])
    assert not columns.same_links(one, one[:1])


def test_a_retired_requirement_takes_no_new_link_and_keeps_the_one_it_has():
    retired = {"REQ-1": {}, "REQ-9": {}}
    wanted = [_link("REQ-1"), _link("REQ-2"), _link("REQ-9")]
    refused = columns.refused_links(wanted, [_link("REQ-1")], retired)
    assert len(refused) == 1 and "REQ-9" in refused[0]
    # Another kind of link is a new link.
    assert len(columns.refused_links([_link("REQ-1", "related")], [_link("REQ-1")], retired)) == 1


# ── the name in another system ───────────────────────────────────────────────


@pytest.mark.parametrize(("typed", "stored"), [
    (None, None), ("", None), ("   ", None),
    ("TestRail: C1234 ", "testrail:C1234"),
    ("azure devops:4711", "azure devops:4711"),
    ("jira:PAY-1:2", "jira:PAY-1:2"),
])
def test_an_external_ref_is_the_system_in_lower_case_and_the_id_as_typed(typed, stored):
    assert V.normalize_external_ref(typed) == stored


@pytest.mark.parametrize("typed", [
    "C1234", ":C1234", "testrail:", "testrail: ", "test/rail:C1", "x" * 51 + ":C1", "testrail:" + "1" * 250, "testrail:C1\nC2", "testrail:C\x00",
])
def test_anything_else_is_refused(typed):
    with pytest.raises(ValueError, match="for example testrail:C1234"):
        V.normalize_external_ref(typed)


# ── a cell nobody edited ─────────────────────────────────────────────────────


def test_a_cell_that_reads_as_exported_is_no_edit():
    exported = {"objective": "Line 1\nLine 2", "tags": "a, b", "priority": "high", "title": "'=1+1", "owner": "dana"}
    raw = {"objective": "Line 1\r\nLine 2 ", "tags": "a, b, c", "priority": "", "title": "=1+1", "steps_json": "[]"}
    left, names = changes.edited(raw, {"objective", "tags", "priority", "title", "steps_json"}, exported,
                                 originals={**exported, "title": "=1+1"})
    assert left == {"tags": "a, b, c", "priority": "", "steps_json": "[]"}
    # `owner` is no column of the file, so a missing cell is not an edit and is not in what is left.
    assert names == {"tags", "priority", "steps_json"}


@pytest.mark.parametrize("original", ["'Tis ready", "''Tis ready", "'=literal text"])
def test_c4_removing_a_literal_apostrophe_is_an_edit(original):
    raw = {"description": original[1:]}
    assert changes.edited(raw, {"description"}, {"description": original}) == (raw, {"description"})


@pytest.mark.parametrize("original", ["'Tis ready", "Ready", "'=literal text"])
def test_c4_an_unmodified_literal_cell_is_unchanged(original):
    assert changes.edited({"description": original}, {"description"}, {"description": original}) == ({}, set())


# ── what the dry run shows ───────────────────────────────────────────────────


def test_a_long_text_is_cut_to_where_it_differs():
    before = "a" * 1000 + "old" + "b" * 1000
    after = "a" * 1000 + "new" + "b" * 1000
    was, now = changes.shortened(before, after)
    assert was[0] == now[0] == "…" and was[-1] == now[-1] == "…"
    assert "old" in was and "new" in now
    assert len(was) == len(now) == changes.SHOWN_CHARS + 2
    assert was.index("old") == now.index("new") == 61


def test_a_short_pair_is_left_alone_and_a_one_sided_text_keeps_its_start():
    assert changes.shortened("old", "new") == ("old", "new")
    assert changes.shortened(["a"], ["b"]) == (["a"], ["b"])
    was, now = changes.shortened(None, "x" * 501)
    assert was is None and now == "x" * 500 + "…"
    # The same beginning, and one side ends there.
    was, now = changes.shortened("y" * 600, "y" * 600 + "z")
    assert was != now and now.endswith("z")


def _case(**over):
    fields = dict(
        id=uuid.uuid4(), title="Pay", status="active", assignee_id=None, description=None, objective="One", preconditions=None,
        steps=[], expected_result=None, parameters=[{"name": "pin", "value": "s3cret", "masked": True}], test_data=None,
        test_type="functional", priority="high", severity="major", feature_area=None, suite_name=None, tags=[],
        estimated_duration_minutes=None, is_automated=False, automation_status="not_automated", custom_fields={"browser": "firefox"},
        file_ids=None, external_ref=None,
    )
    return SimpleNamespace(**{**fields, **over})


def _shown(stored, change, **over):
    return changes.field_changes(stored, change, field_names={"browser": "Browser"}, people={}, **over)


def test_each_change_shows_both_sides_and_a_masked_value_never_does():
    shown = _shown(
        _case(),
        {"objective": "x" * 900, "external_ref": "testrail:C1", "status": "deprecated", "owner": None, "folder_path": "Checkout/Cards",
         "requirement_links": [_link("REQ-1")], "custom_fields": {"browser": "safari"},
         "parameters": [{"name": "pin", "value": "n3w", "masked": True}]},
        owner="dana", links=[], folder=None,
    )
    by_field = {change["field"]: change for change in shown}
    assert [change["field"] for change in shown] == [
        "status", "objective", "parameters", "requirement_links", "custom_fields", "external_ref", "owner", "folder_path"]
    assert (by_field["status"]["before"], by_field["status"]["after"]) == ("active", "deprecated")
    assert len(by_field["objective"]["after"]) == changes.SHOWN_CHARS + 1
    assert (by_field["owner"]["before"], by_field["owner"]["after"]) == ("dana", None)
    assert (by_field["folder_path"]["before"], by_field["folder_path"]["after"]) == (None, "Checkout/Cards")
    assert by_field["custom_fields"]["custom_fields"][0]["before"] == "firefox"
    assert "s3cret" not in str(shown) and "n3w" not in str(shown)


def test_a_long_step_is_cut_too():
    stored = _case(steps=[{"step_number": 1, "action": "a" * 2000}])
    (steps,) = _shown(stored, {"steps": [{"step_number": 1, "action": "a" * 1999 + "b"}]})
    assert steps["steps"][0]["after"].endswith("b") and len(steps["steps"][0]["after"]) < 100


def test_an_answer_shows_changes_until_its_allowance_is_used():
    allowance = changes.Allowance(chars=100)
    small = [{"field": "title", "before": "a", "after": "b"}]
    assert allowance.take(small) is small
    assert allowance.take([{"field": "objective", "before": "x" * 80, "after": "y"}]) is None
    # A row that does not fit takes nothing from the rows after it.
    assert allowance.take(small) is small


def test_a_reference_is_as_long_as_its_column():
    longest = "testrail:" + "C" * (V.EXTERNAL_REF_MAX - len("testrail:"))
    assert V.normalize_external_ref(longest) == longest
    with pytest.raises(ValueError):
        V.normalize_external_ref(longest + "C")


@pytest.mark.parametrize(("ref", "constraint", "told"), [
    ("testrail:C1", "uq_mtc_external_ref", True),
    ("testrail:C1", "fk_managed_test_cases_folder", False),
    (None, "uq_mtc_external_ref", False),
])
async def test_only_a_reference_taken_at_the_same_moment_is_told_as_one(ref, constraint, told):
    """Any other refusal of the database keeps its own cause: a person who changes the reference would not get past it."""
    class Session:
        async def flush(self):
            raise IntegrityError("INSERT", {}, Exception(f'violates constraint "{constraint}"'))

    with pytest.raises(HTTPException if told else IntegrityError) as refused:
        await external_refs.save(Session(), ref)
    if told:
        assert (refused.value.status_code, refused.value.detail) == (409, V.EXTERNAL_REF_TAKEN_RACE.format(ref=ref))
