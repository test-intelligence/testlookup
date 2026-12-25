"""Each filter of the project activity feed, on its own and combined (``activity.query._apply_filters``).

A filter that is accepted and ignored looks like "nothing else happened", so every one is checked against a row it
must keep and rows it must drop. Paging, search and the project boundary are in ``tests/test_activity_query.py``.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.models.postgres import ProjectActivityEvent
from app.services.activity import query as feed
from app.services.activity.query import ActivityFilters
from tests.integration_world_fakes import T0, add_project, open_world

ALICE, BOB = uuid.UUID(int=101), uuid.UUID(int=102)
SPRING, AUTUMN = uuid.UUID(int=201), uuid.UUID(int=202)


def at(minutes: int) -> datetime:
    return T0 + timedelta(minutes=minutes)


@pytest.fixture
async def ledger():
    """Four events one minute apart; the newest is ``d``."""
    async with open_world() as maker:
        project = await add_project(maker, "Ours")
        async with maker() as db:
            for minute, (name, event, actor, entity, entity_id, release, category) in enumerate([
                ("a", "run.completed", ALICE, "run", "7", SPRING, "runs"),
                ("b", "run.completed", BOB, "run", "8", AUTUMN, "runs"),
                ("c", "release.created", ALICE, "release", "7", SPRING, "releases"),
                ("d", "policy.updated", None, "policy", "9", None, "settings"),
            ]):
                db.add(ProjectActivityEvent(
                    project_id=project, occurred_at=at(minute), recorded_at=at(minute), category=category,
                    event_type=event, schema_version=1, actor_type="user" if actor else "system", actor_id=actor,
                    entity_type=entity, entity_id=entity_id, release_id=release, summary=name,
                ))
            await db.commit()
        async with maker() as db:
            yield db, project


@pytest.mark.parametrize(("chosen", "shown"), [
    ({}, "dcba"),
    ({"categories": ("runs",)}, "ba"),
    ({"categories": ("releases", "settings")}, "dc"),
    ({"event_types": ("run.completed",)}, "ba"),
    ({"event_types": ("release.created", "policy.updated")}, "dc"),
    ({"actor_id": ALICE}, "ca"),
    ({"actor_type": "system"}, "d"),
    ({"entity_type": "run"}, "ba"),
    ({"entity_id": "7"}, "ca"),
    ({"entity_id": 7}, "ca"),
    ({"entity_type": "run", "entity_id": "7"}, "a"),
    ({"release_id": SPRING}, "ca"),
    ({"since": at(1)}, "dcb"),
    ({"until": at(1)}, "ba"),
    ({"since": at(1), "until": at(2)}, "cb"),
    ({"since": at(1), "actor_id": ALICE, "release_id": SPRING}, "c"),
    ({"actor_id": uuid.UUID(int=103)}, ""),
], ids=lambda value: ",".join(value) if isinstance(value, dict) else None)
async def test_the_feed_and_its_export_show_exactly_what_was_asked_for(ledger, chosen, shown):
    db, project = ledger
    filters = ActivityFilters(**chosen)

    page = await feed.list_events(db, project, filters)
    exported, cut = await feed.iter_export_rows(db, project, filters)

    assert "".join(item["summary"] for item in page["items"]) == shown
    assert ("".join(row["summary"] for row in exported), cut) == (shown, False)


async def test_a_filter_stays_on_while_paging(ledger):
    db, project = ledger
    seen, cursor = [], None
    for _page in range(3):
        page = await feed.list_events(db, project, ActivityFilters(actor_id=ALICE, limit=1, cursor=cursor))
        seen += [item["summary"] for item in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert seen == ["c", "a"]


async def test_the_page_repeats_the_window_it_was_asked_for(ledger):
    db, project = ledger
    page = await feed.list_events(db, project, ActivityFilters(since=at(1)))
    assert page["window"] == {"since": "2026-11-02T09:01:00+00:00", "until": None}


def test_a_cursor_without_a_zone_is_read_as_utc():
    """The stored times are UTC; read in the server's zone the next page would skip or repeat hours of events."""
    project = uuid.UUID(int=1)
    cursor = feed.encode_cursor(datetime(2026, 11, 2, 9, 0), ALICE, project)
    assert feed.decode_cursor(cursor, project) == (datetime(2026, 11, 2, 9, 0, tzinfo=timezone.utc), ALICE)
