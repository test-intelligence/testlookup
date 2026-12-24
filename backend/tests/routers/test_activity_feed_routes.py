"""``/api/v1/projects/{id}/activity``: the feed, one entity's history, what one event changed, and the export."""
from __future__ import annotations

import csv
import io
import json
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app.models.postgres import AccessAuditLog, ProjectActivityEvent, ProjectMember, UserRole
from app.services.activity import live, query
from tests.routers.deployed_app import deployed_app
from tests.routers.router_app import auth, database, make_project, make_user, save

START = datetime(2026, 10, 1, 9, tzinfo=timezone.utc)
RUN = str(uuid.UUID(int=7))


@pytest.fixture
async def sessions():
    async with database() as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with deployed_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def team(sessions):
    """Three events in our project (two about one run), one about the same run's id in another project."""
    ours, theirs = await make_project(sessions), await make_project(sessions)
    events = [
        ProjectActivityEvent(
            id=uuid.uuid4(), project_id=project.id, occurred_at=START + timedelta(minutes=minute), recorded_at=START,
            category="runs", event_type="run.completed", schema_version=1, actor_type="system", actor_name="ingestion",
            entity_type=kind, entity_id=entity, entity_label="Build", summary=summary, diff=diff)
        for project, minute, kind, entity, summary, diff in (
            (ours, 0, "run", RUN, "first", {"status": ["RUNNING", "FAILED"]}), (ours, 1, "run", RUN, "=second", None),
            (ours, 2, "release", RUN, "third", None), (theirs, 3, "run", RUN, "foreign", None))]
    await save(sessions, *events)
    return SimpleNamespace(
        ours=ours, theirs=theirs, first=events[0], foreign=events[3], feed=f"/api/v1/projects/{ours.id}/activity",
        viewer=await make_user(sessions, UserRole.VIEWER, ours), admin=await make_user(sessions, UserRole.ADMIN),
        outsider=await make_user(sessions, UserRole.QA_LEAD, theirs))


# -- reading ----------------------------------------------------------------------------------------------


async def test_every_member_reads_the_feed_page_by_page_newest_first(client, team):
    headers = auth(team.viewer)
    first = (await client.get(team.feed, params={"limit": 2}, headers=headers)).json()
    rest = (await client.get(team.feed, params={"limit": 2, "cursor": first["next_cursor"]}, headers=headers)).json()

    assert [e["summary"] for page in (first, rest) for e in page["items"]] == ["third", "=second", "first"]
    assert rest["next_cursor"] is None and datetime.fromisoformat(first["ledger_started_at"]) == START
    assert (await client.get(team.feed, headers=auth(team.outsider))).status_code == 403


async def test_a_cursor_that_is_not_this_projects_is_refused(client, team):
    page = (await client.get(team.feed, params={"limit": 1}, headers=auth(team.admin))).json()
    elsewhere = f"/api/v1/projects/{team.theirs.id}/activity"
    for url, cursor in ((elsewhere, page["next_cursor"]), (team.feed, "not-a-cursor")):
        response = await client.get(url, params={"cursor": cursor}, headers=auth(team.admin))
        assert response.status_code == 400 and "Cursor" in response.json()["detail"]


@pytest.mark.parametrize("filters,named", [
    ({"q": "ab"}, "at least 3 characters"), ({"entity_type": "runs"}, "Unknown entity_type"),
    ({"category": "run"}, "Unknown category"), ({"since": "2026-10-02T00:00:00Z", "until": "2026-10-01T00:00:00Z"}, "since"),
])
async def test_a_filter_the_feed_cannot_apply_is_refused_not_ignored(client, team, filters, named):
    response = await client.get(team.feed, params=filters, headers=auth(team.viewer))
    assert response.status_code == 422 and named in response.json()["detail"]


async def test_the_history_of_one_run_holds_nothing_else(client, team):
    rows = (await client.get(f"{team.feed}/entity/run/{RUN}", headers=auth(team.viewer))).json()["items"]
    newest = (await client.get(f"{team.feed}/entity/run/{RUN}", params={"limit": 1}, headers=auth(team.viewer))).json()

    assert [e["summary"] for e in rows] == ["=second", "first"]
    assert [e["summary"] for e in newest["items"]] == ["=second"]
    assert (await client.get(f"{team.feed}/entity/runs/{RUN}", headers=auth(team.viewer))).status_code == 422
    assert (await client.get(f"{team.feed}/entity/run/{RUN}", headers=auth(team.outsider))).status_code == 403


async def test_what_an_event_changed_is_shown_for_an_event_of_this_project_only(client, team):
    opened = (await client.get(f"{team.feed}/{team.first.id}", headers=auth(team.viewer))).json()
    assert (opened["summary"], opened["diff"]) == ("first", {"status": ["RUNNING", "FAILED"]})
    for event_id in (team.foreign.id, uuid.uuid4()):
        assert (await client.get(f"{team.feed}/{event_id}", headers=auth(team.viewer))).status_code == 404
    assert (await client.get(f"{team.feed}/{team.first.id}", headers=auth(team.outsider))).status_code == 403


async def test_a_live_tail_that_could_not_start_does_not_use_up_the_persons_streams(client, team, monkeypatch):
    def _broken(**_options):
        raise OSError("no frames")

    monkeypatch.setattr(live, "stream_head", AsyncMock(return_value="0-0"))
    monkeypatch.setattr(live, "stream_frames", _broken)
    for _ in range(live.MAX_STREAMS_PER_USER + 1):
        with pytest.raises(OSError, match="no frames"):
            await client.get(f"{team.feed}/stream", headers=auth(team.viewer))
    assert live.SLOTS.held(team.viewer.id) == 0


# -- taking it out -----------------------------------------------------------------------------------------------


@pytest.fixture
async def lead(sessions, team):
    """Leads this project, though the person is only a QA engineer on the instance."""
    person = await make_user(sessions, UserRole.QA_ENGINEER)
    await save(sessions, ProjectMember(id=uuid.uuid4(), user_id=person.id, project_id=team.ours.id, role="QA_LEAD"))
    return person


async def _exports(sessions) -> list:
    async with sessions() as db:
        return (await db.execute(select(AccessAuditLog).order_by(AccessAuditLog.created_at))).scalars().all()


async def test_the_projects_lead_exports_the_filtered_history_and_that_is_on_record(client, sessions, team, lead):
    as_csv = await client.get(f"{team.feed}/export", params={"entity_type": "run"}, headers=auth(lead))
    as_json = await client.get(f"{team.feed}/export", params={"format": "ndjson"}, headers=auth(lead))

    assert (as_csv.status_code, as_csv.headers["content-type"].split(";")[0]) == (200, "text/csv")
    assert (as_csv.headers["X-Row-Count"], as_csv.headers["X-Truncated"]) == ("2", "false")
    assert as_csv.headers["Content-Disposition"].endswith(f'activity-{team.ours.id}.csv"')
    assert [r["summary"] for r in csv.DictReader(io.StringIO(as_csv.text))] == ["'=second", "first"]  # never a formula
    assert as_json.headers["content-type"].startswith("application/x-ndjson")
    assert [json.loads(line)["summary"] for line in as_json.text.splitlines()] == ["third", "=second", "first"]

    records = await _exports(sessions)
    assert sorted((r.action, r.actor_user_id, r.project_id, r.after_value["format"], r.after_value["row_count"])
                  for r in records) == [
        ("report_activity_exported", lead.id, team.ours.id, "csv", 2),
        ("report_activity_exported", lead.id, team.ours.id, "ndjson", 3)]
    async with sessions() as db:  # reading the ledger adds nothing to it
        assert len((await db.execute(select(ProjectActivityEvent.id))).all()) == 4


async def test_an_export_that_had_to_stop_says_so(client, sessions, team, lead, monkeypatch):
    monkeypatch.setattr(query, "EXPORT_MAX_ROWS", 2)
    response = await client.get(f"{team.feed}/export", headers=auth(lead))
    assert (response.headers["X-Row-Count"], response.headers["X-Truncated"]) == ("2", "true")
    (record,) = await _exports(sessions)
    assert record.after_value["truncated"] is True


async def test_leading_another_project_does_not_let_a_viewer_export_this_one(client, sessions, team):
    visitor = await make_user(sessions, UserRole.QA_LEAD, team.theirs)
    await save(sessions, ProjectMember(id=uuid.uuid4(), user_id=visitor.id, project_id=team.ours.id, role="VIEWER"))
    for person in (visitor, team.viewer, team.outsider):
        assert (await client.get(f"{team.feed}/export", headers=auth(person))).status_code == 403
    assert await _exports(sessions) == []
    assert (await client.get(f"{team.feed}/export", headers=auth(team.admin))).status_code == 200
