"""A chat may be pinned to one published report. What the caller sends is checked before the session is saved.

The answers of such a chat quote the report, so an anchor on somebody else's run, on a draft or on a version
that does not exist must be refused, and never replaced by "the latest one".
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.models.postgres import ProjectMember
from app.models.schemas import ChatSessionCreate
from app.services import chat_service
from tests.integration_world_fakes import add_project, add_run, open_world


class Reports:
    """The report collection: an exact match on every field asked for, as MongoDB does."""

    def __init__(self) -> None:
        self.documents: list[dict] = []

    def __getitem__(self, _name):
        return self

    async def find_one(self, query, _projection=None):
        return next((d for d in self.documents if all(d.get(k) == v for k, v in query.items())), None)


@pytest.fixture
async def desk(monkeypatch):
    """A member of one project. Its run has report v3 published and v4 in draft; v5 and v6 belong elsewhere."""
    reports = Reports()
    monkeypatch.setattr("app.db.mongo.get_mongo_db", lambda: reports)
    async with open_world() as maker:
        ours, theirs = await add_project(maker, "Ours"), await add_project(maker, "Theirs")
        run, earlier_run, their_run = [await add_run(maker, project) for project in (ours, ours, theirs)]
        me = SimpleNamespace(id=uuid.uuid4(), role="QA_ENGINEER")
        async with maker() as db:
            db.add(ProjectMember(user_id=me.id, project_id=ours, role="QA_ENGINEER"))
            await db.commit()
        for project, where, version, status in (
            (ours, run, 3, "published"), (ours, run, 4, "draft"), (theirs, their_run, 1, "published"),
            (ours, earlier_run, 5, "published"), (theirs, run, 6, "published"),
        ):
            reports.documents.append({
                "report_id": "rep", "project_id": str(project), "test_run_id": str(where),
                "report_version": version, "status": status,
            })
        yield SimpleNamespace(maker=maker, me=me, ours=ours, theirs=theirs, run=run, their_run=their_run,
                              reports=reports)


async def bind(desk, user=None, **anchor) -> ChatSessionCreate:
    payload = ChatSessionCreate(**anchor)
    async with desk.maker() as db:
        await chat_service.validate_report_binding(db, payload, user or desk.me)
    return payload


async def test_a_chat_opened_from_a_report_is_pinned_to_the_published_version(desk):
    asked = {"project_id": desk.ours, "active_test_run_id": desk.run, "active_report_id": "rep"}

    assert (await bind(desk, **asked)).active_report_version == 3, "the draft is not what the reader was looking at"
    assert (await bind(desk, **asked, active_report_version=3)).active_report_version == 3


@pytest.mark.parametrize("version", [4, 2, 5, 6], ids=[
    "a draft", "a version that never existed", "a report on another run", "a report stored for another project",
])
async def test_a_version_not_published_for_this_run_is_refused_and_not_replaced(desk, version):
    with pytest.raises(ValueError, match="Published DecisionReport version not found"):
        await bind(desk, project_id=desk.ours, active_test_run_id=desk.run, active_report_id="rep",
                   active_report_version=version)


async def test_another_projects_run_is_refused_even_when_its_report_exists(desk):
    with pytest.raises(ValueError, match="Test run not found in the selected project"):
        await bind(desk, project_id=desk.ours, active_test_run_id=desk.their_run, active_report_id="rep")


async def test_a_project_the_person_cannot_open_is_refused_before_anything_is_looked_up(desk):
    theirs = {"project_id": desk.theirs, "active_test_run_id": desk.their_run, "active_report_id": "rep"}

    with pytest.raises(HTTPException) as refused:
        await bind(desk, **theirs)
    assert refused.value.status_code == 403

    admin = SimpleNamespace(id=uuid.uuid4(), role="ADMIN")
    assert (await bind(desk, admin, **theirs)).active_report_version == 1


@pytest.mark.parametrize("missing", ["project_id", "active_test_run_id", "active_report_id"])
async def test_half_an_anchor_is_refused(desk, missing):
    whole = {"project_id": desk.ours, "active_test_run_id": desk.run, "active_report_id": "rep",
             "active_report_version": 3}

    with pytest.raises(ValueError, match="required for report-grounded chat"):
        await bind(desk, **{k: v for k, v in whole.items() if k != missing})


async def test_an_ordinary_chat_needs_no_report(desk):
    desk.reports.documents.clear()

    assert (await bind(desk)).active_report_version is None
    # The page has no project the person can open: a chat without an anchor is not this check's business.
    assert (await bind(desk, project_id=desk.theirs)).active_report_id is None
