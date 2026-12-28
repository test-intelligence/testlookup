"""TM-8 W2: what an assistant may propose in Test Management, read as the routes read it."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy.dialects import postgresql

from app.models.schemas import ManagedTestCaseCreate, ManagedTestCaseUpdate, TestPlanRunResultCreate
from app.services import mcp_test_management_writes as writes
from app.services import mcp_write_approval_service as approvals

PROJECT, CASE, RUN, ITEM = (str(uuid.uuid4()) for _ in range(4))
IDS_IN_THE_PATH = {"case_id", "plan_run_id", "run_item_id"}


def refused(action, arguments):
    with pytest.raises(approvals.ApprovalRefused) as caught:
        approvals.canonical_arguments(action, arguments)
    return caught.value


def test_the_reviewer_reads_the_values_that_are_saved():
    asked = {"project_id": PROJECT.upper(), "title": "Refund", "priority": " P1 ", "severity": "Major",
             "steps": [{"step_number": 1, "action": "Open", "colour": "red"}]}
    values, digest = approvals.canonical_arguments("case.create", asked)
    assert values == {"project_id": PROJECT, "title": "Refund", "priority": "high", "severity": "major",
                      "steps": [{"step_number": 1, "action": "Open"}]}
    # The same proposal, and what the route makes of the same request, are the same thing.
    assert approvals.canonical_arguments("case.create", values) == (values, digest)
    route = ManagedTestCaseCreate.model_validate(asked).model_dump(mode="json", exclude_unset=True)
    assert approvals.canonical_arguments("case.create", route) == (values, digest)
    assert approvals.canonical_arguments("case.create", {**values, "title": "Refunds"})[1] != digest


def test_an_edit_keeps_what_it_empties_apart_from_what_it_leaves_alone():
    values, _ = approvals.canonical_arguments(
        "case.update", {"case_id": CASE, "expected_version": 3, "objective": None, "priority": "P0"},
    )
    assert values == {"case_id": CASE, "expected_version": 3, "objective": None, "priority": "critical"}
    said = refused("case.update", {"case_id": CASE, "expected_version": 3, "change_summary": "Nothing"})
    assert (said.code, said.status_code, said.message) == (
        "arguments_invalid", 422, "Name at least one field to change.",
    )


@pytest.mark.parametrize(("action", "arguments", "message"), [
    ("case.create", {"project_id": PROJECT}, "title: Field required"),
    ("case.create", {"project_id": "x", "title": "A case"}, "project_id: Input should be a valid UUID"),
    ("case.update", {"case_id": CASE, "expected_version": 0, "title": "A case"}, "expected_version: Input should be"),
    ("case.update", {"case_id": CASE, "expected_version": 1, "test_type": "?"}, "test_type must be"),
    ("plan_run.record_result", {"plan_run_id": RUN, "run_item_id": ITEM, "notes": "Seen"}, "Choose a result"),
    ("plan_run.record_result", {"plan_run_id": RUN, "run_item_id": ITEM, "status": "secret-word"}, "status: "),
])
def test_a_wrong_value_is_named_and_not_repeated(action, arguments, message):
    said = refused(action, arguments)
    assert (said.code, said.status_code) == ("arguments_invalid", 422)
    assert said.message.startswith(message) and "secret-word" not in said.message


def test_ids_are_checked():
    assert refused("case.update", {"case_id": "TC-1", "expected_version": 1, "title": "A case"}).code == "case_id_invalid"


@pytest.mark.parametrize("field", ["parameters", "assignee_id", "folder_id", "custom_fields", "file_ids", "status",
                                   "is_automated", "automation_status"])
def test_the_other_fields_of_a_case_cannot_be_proposed(field):
    for action, ids in (("case.create", {"project_id": PROJECT}), ("case.update", {"case_id": CASE, "expected_version": 1})):
        assert refused(action, {**ids, "title": "A case", field: None}).code == "arguments_unknown"


def test_every_listed_field_is_one_that_the_route_reads():
    for action, model in (("case.create", ManagedTestCaseCreate), ("case.update", ManagedTestCaseUpdate),
                          ("plan_run.record_result", TestPlanRunResultCreate)):
        assert writes.FIELDS[action] - IDS_IN_THE_PATH <= set(model.model_fields)
        assert approvals.ACTION_SPECS[action].allowed_keys == approvals.ACTION_SPECS[action].dispatch_keys
    assert set(writes.FIELDS) == set(writes.IDS) == writes.ACTIONS


class _Statements:
    def __init__(self):
        self.sent = []

    async def execute(self, statement):
        self.sent.append(str(statement.compile(dialect=postgresql.dialect())))


@pytest.mark.asyncio
async def test_a_plan_is_locked_before_its_run_as_recording_a_result_does():
    db = _Statements()
    await writes.lock_target(db, "plan_run.record_result", {"plan_run_id": RUN, "run_item_id": ITEM})
    assert [sent.split("FROM ")[1].split()[0] for sent in db.sent] == ["test_plans", "test_plan_runs"]
    assert all("FOR UPDATE" in sent for sent in db.sent)
    db.sent.clear()
    await writes.lock_target(db, "case.update", {"case_id": CASE})
    assert len(db.sent) == 1 and "managed_test_cases" in db.sent[0] and "FOR UPDATE" in db.sent[0]
    db.sent.clear()
    await writes.lock_target(db, "case.create", {"project_id": PROJECT})
    assert db.sent == []
