"""TM-3 V6: what changed between two saved versions of a test case, and the words a label may be.

The cases are shared with the History tab
(``frontend/src/pages/test-management/__fixtures__/caseVersionDiffs.json``, read by
``caseHistoryModel.test.ts`` too), so the page and ``GET /cases/{id}/diff`` cannot drift apart. The routes
themselves run on PostgreSQL in ``tests/integration/test_test_strategy_history_postgres.py``.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.models.schemas import TestCaseVersionLabelRequest as LabelRequest
from app.services.test_case_version_diff import DIFF_FIELDS, diff_parameters, diff_versions

FIXTURE = Path(__file__).resolve().parents[2] / "frontend/src/pages/test-management/__fixtures__/caseVersionDiffs.json"
SHARED = json.loads(FIXTURE.read_text(encoding="utf-8"))


def _version(overrides: dict) -> SimpleNamespace:
    return SimpleNamespace(**{**SHARED["base"], **overrides})


def _short(change: dict) -> dict:
    """A change as the shared fixture writes it."""
    short: dict = {"field": change["field"]}
    if "steps" in change:
        short["steps"] = [[c["kind"], c["position"], c["part"], c["before"], c["after"]] for c in change["steps"]]
    if "parameters" in change:
        short["parameters"] = [[c["kind"], c["name"], c["before"], c["after"]] for c in change["parameters"]]
    if "requirement_links" in change:
        short["requirement_links"] = [
            [c["kind"], c["requirement_key"], c["before"], c["after"]] for c in change["requirement_links"]
        ]
    if "custom_fields" in change:
        short["custom_fields"] = [[c["key"], c["name"], c["before"], c["after"]] for c in change["custom_fields"]]
    if "shared_steps" in change:
        short["shared_steps"] = [[c["name"], c["before"], c["after"]] for c in change["shared_steps"]]
    if "files" in change:
        short["files"] = [[c["kind"], c["file_name"]] for c in change["files"]]
    return short


@pytest.mark.parametrize("case", SHARED["cases"], ids=lambda case: case["name"])
def test_the_shared_cases_answer_as_the_history_tab_does(case):
    names = {field["key"]: field["name"] for field in SHARED["fields"]}
    changes = diff_versions(
        _version(case["before"]), _version(case["after"]), field_names=names, people=SHARED["people"],
        block_names=SHARED["shared_steps"], file_names=SHARED["files"],
    )
    assert [_short(change) for change in changes] == case["changes"]


def test_every_compared_field_is_a_column_of_a_version():
    from app.models.postgres import TestCaseVersion

    columns = {column.key for column in TestCaseVersion.__table__.columns}
    assert {field for field, _label in DIFF_FIELDS} <= columns
    # What a version holds and the diff leaves out, each for a reason: identity and bookkeeping, the
    # fingerprint the server derives from the title, the suite id (its name is compared), the label, and the
    # folder (TM-6: a move to another folder is no change of the case).
    assert columns - {field for field, _label in DIFF_FIELDS} == {
        "id", "test_case_id", "version", "change_summary", "changed_by_id", "changed_fields", "change_type",
        "created_at", "source", "test_fingerprint", "label", "test_suite_id", "folder_id",
    }


def test_a_stored_secret_that_changed_is_named_and_not_carried():
    before = [{"name": "token", "value": "first-secret", "masked": True}]
    after = [{"name": "token", "value": "second-secret", "masked": True}]
    changes = diff_parameters(before, after)
    assert changes == [{"name": "token", "kind": "masked", "before": None, "after": None}]
    assert diff_parameters(before, [dict(before[0])]) == []
    assert "secret" not in str(diff_parameters(before, []))
    assert "secret" not in str(diff_parameters([], after))


@pytest.mark.parametrize("sent, kept", [("release 2.4", "release 2.4"), ("  release   2.4 ", "release 2.4"), ("é" * 60, "é" * 60)])
def test_a_label_is_one_trimmed_line(sent, kept):
    assert LabelRequest(label=sent).label == kept


@pytest.mark.parametrize("label", ["", "  ", "x" * 61, "a\x00b", "a\u202eb"])
def test_a_label_that_is_empty_long_or_hides_characters_is_refused(label):
    with pytest.raises(ValidationError):
        LabelRequest(label=label)
