"""Suite owners, classification hints, timeline notes and knowledge sources: scope and edits.

These are small project-scoped CRUD services whose router tests replace the
service, so the real SQL (and its ``project_id`` filter) never ran in the unit
suite. Here it does, on in-memory SQLite.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlalchemy import JSON, Column, DateTime, MetaData, Table, UniqueConstraint, event, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.postgres import (
    AppSetting,
    ClassificationHint,
    KnowledgeSource,
    Project,
    ProjectMember,
    TimelineNote,
    User,
)
from app.models.postgres import TestCase as CaseRow
from app.models.postgres import TestRun as RunRow
from app.models.postgres import TestSuiteOwner as SuiteOwnerRow
from app.models.schemas import (
    ClassificationHintCreate,
    ClassificationHintUpdate,
    TimelineNoteCreate,
    TimelineNoteUpdate,
)
from app.services import classification_hint_service as hints
from app.services import knowledge_source_service as sources
from app.services import suite_review_service as owners
from app.services import timeline_note_service as notes

MODELS = (
    AppSetting, ClassificationHint, KnowledgeSource, Project, ProjectMember, TimelineNote, User, CaseRow, RunRow,
    SuiteOwnerRow,
)


def _portable(table: Table) -> Table:
    """The table without its PostgreSQL-only checks and defaults; unique constraints stay."""
    columns = [
        Column(
            c.name, JSON() if isinstance(c.type, JSON) else c.type,
            primary_key=c.primary_key, nullable=c.nullable,
            server_default=func.now() if c.server_default is not None and isinstance(c.type, DateTime) else None,
        )
        for c in table.columns
    ]
    uniques = [
        UniqueConstraint(*[c.name for c in k.columns])
        for k in table.constraints if isinstance(k, UniqueConstraint)
    ]
    return Table(table.name, MetaData(), *columns, *uniques)


@pytest.fixture
async def factory():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:", poolclass=StaticPool, connect_args={"check_same_thread": False},
    )

    # SAVEPOINTs only nest inside a real transaction when the driver does not
    # manage BEGIN itself (SQLAlchemy's documented pysqlite recipe).
    @event.listens_for(engine.sync_engine, "connect")
    def _no_driver_begin(connection, _record):
        connection.isolation_level = None

    @event.listens_for(engine.sync_engine, "begin")
    def _begin(connection):
        connection.exec_driver_sql("BEGIN")

    async with engine.begin() as conn:
        for model in MODELS:
            await conn.run_sync(_portable(model.__table__).create)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture
async def db(factory):
    async with factory() as session:
        yield session


async def _user(db, name, role="QA_ENGINEER") -> User:
    row = User(id=uuid.uuid4(), email=f"{name}@example.com", username=name, full_name=name.title(),
               hashed_password="not-a-hash", role=role)
    db.add(row)
    await db.flush()
    return row


async def _project(db, *, lead=None, manager=None) -> uuid.UUID:
    pid = uuid.uuid4()
    db.add(Project(id=pid, name="p", slug=pid.hex, default_qa_lead_user_id=lead and lead.id,
                   manager_user_id=manager and manager.id))
    await db.flush()
    return pid


async def _own(db, project, suite, user) -> None:
    db.add(SuiteOwnerRow(id=uuid.uuid4(), project_id=project, suite_name=suite, owner_user_id=user and user.id))
    await db.flush()


async def _failure(db, project, *, suite="checkout", days=1, status="FAILED", name="test_pay", primary=None, error=None):
    at = datetime.now(timezone.utc) - timedelta(days=days)
    rid = uuid.uuid4()
    db.add(RunRow(id=rid, project_id=project, build_number=f"b{days}", created_at=at, primary_suite_name=primary))
    case = CaseRow(id=uuid.uuid4(), test_run_id=rid, test_fingerprint="fp", test_name=name, suite_name=suite,
                   status=status, error_message=error, created_at=at)
    db.add(case)
    await db.flush()
    return case


# ── suite owners ─────────────────────────────────────────────────────────────


async def test_owners_are_listed_with_the_projects_own_fallback(db):
    ann, lead, boss, stranger = [await _user(db, n) for n in ("ann", "lead", "boss", "stranger")]
    project = await _project(db, lead=lead, manager=boss)
    await _own(db, project, "checkout", ann)
    await _own(db, project, "cleared", None)
    await _own(db, await _project(db), "search", stranger)  # another project's owner of the same suite name

    found = await owners.list_suite_owners(db, project, ["checkout", "search", "cleared"])

    assert {s: (r["owner_email"], r["is_fallback"]) for s, r in found.items()} == {
        "checkout": ("ann@example.com", False),
        "search": ("lead@example.com", True),
        "cleared": ("lead@example.com", True),
    }


async def test_an_older_project_falls_back_to_its_manager_and_a_bare_one_to_nobody(db):
    boss = await _user(db, "boss")
    managed = await owners.list_suite_owners(db, await _project(db, manager=boss), ["s"])
    bare = await owners.list_suite_owners(db, await _project(db), ["s"])
    assert (managed["s"]["owner_full_name"], managed["s"]["is_fallback"]) == ("Boss", True)
    assert bare["s"] == {"owner_user_id": None, "owner_email": None, "owner_full_name": None, "is_fallback": False}
    assert await owners.list_suite_owners(db, uuid.uuid4(), []) == {}


async def test_assigning_replaces_and_clearing_returns_the_suite_to_the_fallback(db):
    ann, bob, lead = [await _user(db, n) for n in ("ann", "bob", "lead")]
    project = await _project(db, lead=lead)
    for user in (ann, bob):
        db.add(ProjectMember(id=uuid.uuid4(), user_id=user.id, project_id=project, role="QA_LEAD"))
    await db.commit()

    first = await owners.set_suite_owner(db, project, "checkout", ann.id)
    second = await owners.set_suite_owner(db, project, "checkout", bob.id)
    assert (second.id, second.owner_user_id) == (first.id, bob.id)

    await owners.set_suite_owner(db, project, "checkout", None)
    assert (await owners.resolve_suite_owner(db, project, "checkout"))[0].id == lead.id
    assert await owners.set_suite_owner(db, project, "never-owned", None) is None
    await db.rollback()  # the service staged everything; the caller never committed
    assert (await db.execute(select(func.count()).select_from(SuiteOwnerRow))).scalar() == 0


async def test_a_lead_of_another_project_cannot_be_assigned(db):
    ann = await _user(db, "ann")
    mine, other = await _project(db), await _project(db)
    db.add(ProjectMember(id=uuid.uuid4(), user_id=ann.id, project_id=other, role="QA_LEAD"))
    await db.flush()
    with pytest.raises(HTTPException) as refused:
        await owners.set_suite_owner(db, mine, "checkout", ann.id)
    assert refused.value.status_code == 400
    assert (await db.execute(select(SuiteOwnerRow))).scalars().all() == []


async def test_the_newest_failure_in_this_project_picks_who_is_notified(db):
    old_owner, new_owner, stranger = [await _user(db, n) for n in ("old", "new", "stranger")]
    project, other = await _project(db), await _project(db)
    await _own(db, project, "legacy", old_owner)
    await _own(db, project, "checkout", new_owner)
    await _own(db, other, "foreign", stranger)
    await _failure(db, project, suite="legacy", days=5)
    latest = await _failure(db, project, suite="checkout", days=2, status="BROKEN")
    await _failure(db, project, suite="legacy", days=1, status="PASSED")
    await _failure(db, other, suite="foreign", days=0)

    found = await owners.resolve_test_to_suite_owner(db, project, "test_pay", 30)

    assert (found["suite_name"], found["owner"].id, found["is_fallback"]) == ("checkout", new_owner.id, False)
    assert (found["latest_failed_test_case_id"], found["latest_run_build"]) == (latest.id, "b2")


async def test_a_failure_outside_the_window_notifies_nobody(db):
    boss = await _user(db, "boss")
    project = await _project(db, manager=boss)
    await _failure(db, project, days=10)
    found = await owners.resolve_test_to_suite_owner(db, project, "test_pay", 7)
    assert (found["owner"], found["suite_name"], found["latest_run_id"]) == (None, None, None)


async def test_a_test_without_a_suite_reaches_the_project_manager(db):
    boss = await _user(db, "boss")
    project = await _project(db, manager=boss)
    await _failure(db, project, suite=None)
    found = await owners.resolve_test_to_suite_owner(db, project, "test_pay", 7)
    assert (found["owner"].id, found["is_fallback"], found["suite_name"]) == (boss.id, True, None)


@pytest.mark.xfail(strict=True, reason=(
    "resolve_test_to_suite_owner falls back to manager_user_id only for a suite-less test: "
    "default_qa_lead_user_id (preferred everywhere else since 0079) is ignored, so nobody is notified"))
async def test_a_test_without_a_suite_reaches_the_default_qa_lead(db):
    lead = await _user(db, "lead")
    project = await _project(db, lead=lead)
    await _failure(db, project, suite=None)
    found = await owners.resolve_test_to_suite_owner(db, project, "test_pay", 7)
    assert found["owner"] is not None and found["owner"].id == lead.id


@pytest.mark.xfail(strict=True, reason=(
    "resolve_test_to_suite_owner reads test_cases.suite_name only: a live-stream row without one belongs to its "
    "run's primary_suite_name, whose explicit owner is skipped"))
async def test_a_test_without_its_own_suite_belongs_to_the_runs_primary_suite(db):
    ann, boss = await _user(db, "ann"), await _user(db, "boss")
    project = await _project(db, manager=boss)
    await _own(db, project, "checkout", ann)
    await _failure(db, project, suite=None, primary="checkout")
    found = await owners.resolve_test_to_suite_owner(db, project, "test_pay", 7)
    assert found["owner"].id == ann.id


# ── classification hints ─────────────────────────────────────────────────────


def _hint(pattern="ECONNREFUSED", **kw) -> ClassificationHintCreate:
    return ClassificationHintCreate(**{"match_field": "error_message", "category": "infrastructure",
                                       "pattern": pattern, **kw})


async def test_a_created_hint_is_cleaned_attributed_and_listed_in_its_project_only(db):
    ann = await _user(db, "ann")
    mine, other = uuid.uuid4(), uuid.uuid4()
    created = await hints.create_hint(db, mine, ann, _hint("  ECONNREFUSED ", note="  "))
    await hints.create_hint(db, other, ann, _hint("other"))
    assert (created["pattern"], created["category"], created["note"]) == ("ECONNREFUSED", "INFRASTRUCTURE", None)
    assert created["created_by_name"] == "Ann"
    assert [h["id"] for h in await hints.list_hints(db, mine)] == [created["id"]]


async def test_the_hint_cap_counts_this_projects_hints(db, monkeypatch):
    monkeypatch.setattr(hints, "MAX_HINTS_PER_PROJECT", 2)
    ann, project = await _user(db, "ann"), uuid.uuid4()
    for number in range(2):
        await hints.create_hint(db, uuid.uuid4(), ann, _hint(f"foreign {number}"))
        await hints.create_hint(db, project, ann, _hint(f"mine {number}"))
    with pytest.raises(HTTPException) as refused:
        await hints.create_hint(db, project, ann, _hint("one too many"))
    assert (refused.value.status_code, refused.value.detail) == (422, hints.TOO_MANY_HINTS)


async def test_the_same_rule_in_another_case_is_a_duplicate(db):
    index = next(i for i in ClassificationHint.__table__.indexes if i.name == hints.DUPLICATE_CONSTRAINT)
    await (await db.connection()).run_sync(lambda c: c.execute(text(
        f"CREATE UNIQUE INDEX {index.name} ON classification_hints (project_id, match_field, lower(pattern))")))
    ann, project = await _user(db, "ann"), uuid.uuid4()
    await hints.create_hint(db, project, ann, _hint("Timeout"))
    with pytest.raises(IntegrityError):
        await hints.create_hint(db, project, ann, _hint("TIMEOUT"))


async def test_an_update_applies_only_what_was_sent_and_reports_only_what_changed(db):
    ann, project = await _user(db, "ann"), uuid.uuid4()
    created = await hints.create_hint(db, project, ann, _hint(note="why"))
    hint_id = uuid.UUID(created["id"])

    payload, before, after = await hints.update_hint(
        db, project, hint_id, ann,
        ClassificationHintUpdate(pattern=created["pattern"], category="flaky", enabled=False),
    )
    assert (before, after) == (
        {"category": "INFRASTRUCTURE", "enabled": True}, {"category": "FLAKY", "enabled": False})
    assert (payload["note"], payload["created_by_name"]) == ("why", "Ann")
    assert await hints.load_enabled_hints(db, project) == []

    _, before, after = await hints.update_hint(db, project, hint_id, ann, ClassificationHintUpdate(note=None))
    assert (before, after) == ({"note": "why"}, {"note": None})
    _, before, after = await hints.update_hint(
        db, project, hint_id, ann, ClassificationHintUpdate(match_field="error_message"))
    assert (before, after) == ({}, {})


@pytest.mark.parametrize(("body", "detail"), [
    ({}, hints.NOTHING_TO_CHANGE), ({"enabled": None}, hints.NOTHING_TO_CHANGE),
    ({"pattern": "ab"}, hints.PATTERN_INVALID), ({"category": "UNKNOWN"}, hints.CATEGORY_INVALID),
])
async def test_an_invalid_update_changes_nothing(db, body, detail):
    ann, project = await _user(db, "ann"), uuid.uuid4()
    created = await hints.create_hint(db, project, ann, _hint())
    with pytest.raises(HTTPException) as refused:
        await hints.update_hint(db, project, uuid.UUID(created["id"]), ann, ClassificationHintUpdate(**body))
    assert (refused.value.status_code, refused.value.detail) == (422, detail)
    assert await hints.list_hints(db, project) == [created]


async def test_another_projects_hint_cannot_be_changed_or_deleted(db):
    ann, project = await _user(db, "ann"), uuid.uuid4()
    created = await hints.create_hint(db, project, ann, _hint())
    hint_id, intruder = uuid.UUID(created["id"]), uuid.uuid4()
    for attempt in (
        hints.update_hint(db, intruder, hint_id, ann, ClassificationHintUpdate(category="FLAKY")),
        hints.delete_hint(db, intruder, hint_id, ann),
    ):
        with pytest.raises(HTTPException) as refused:
            await attempt
        assert refused.value.status_code == 404
    assert await hints.list_hints(db, project) == [created]


async def test_a_preview_samples_this_projects_recent_failures(db):
    mine, other = await _project(db), await _project(db)
    await _failure(db, mine, name="hit", error="x" * 300 + " EconnRefused at db:5432")
    await _failure(db, mine, name="miss", error="assertion failed")
    await _failure(db, mine, name="no-message", error=None)
    await _failure(db, mine, name="passed", status="PASSED", error="ECONNREFUSED")
    await _failure(db, mine, name="too-old", days=31, error="ECONNREFUSED")
    await _failure(db, other, name="foreign", error="ECONNREFUSED")

    preview = await hints.preview_hint(db, mine, "error_message", " econnrefused ")

    assert (preview["matched"], preview["sampled"]) == (1, 3)
    [example] = preview["examples"]
    assert example["test_name"] == "hit"
    assert "EconnRefused" in example["value"] and len(example["value"]) <= hints.PREVIEW_VALUE_CHARS


async def test_a_preview_counts_every_match_but_shows_a_few(db):
    project = await _project(db)
    for number in range(hints.PREVIEW_EXAMPLES + 2):
        await _failure(db, project, name=f"t{number}", error="timeout")
    preview = await hints.preview_hint(db, project, "error_message", "timeout")
    assert (preview["matched"], len(preview["examples"])) == (7, 5)


# ── timeline notes ───────────────────────────────────────────────────────────

DAY = date(2026, 12, 10)


def _day(offset: int) -> date:
    return DAY + timedelta(days=offset)


async def _note(db, project, actor, start=0, end=None, suite=None, body="deploy"):
    return await notes.create_note(db, project, actor, TimelineNoteCreate(
        starts_on=_day(start), ends_on=None if end is None else _day(end), text=body, suite_name=suite))


async def test_the_list_holds_every_note_that_touches_the_window(db):
    ann, project = await _user(db, "ann"), uuid.uuid4()
    await _note(db, project, ann, -5, 0, body="ends on the first day")
    await _note(db, project, ann, 3, 9, body="starts on the last day")
    await _note(db, project, ann, -9, -1, body="before")
    await _note(db, project, ann, 4, body="after")
    await _note(db, uuid.uuid4(), ann, 1, body="foreign")
    rows, total = await notes.list_notes(db, project, start=_day(0), end=_day(3), suite=None)
    assert [n.text for n in rows] == ["ends on the first day", "starts on the last day"]
    assert (total, rows[0].created_by_name) == (2, "Ann")


async def test_a_suite_filter_keeps_the_project_wide_notes(db):
    ann, project = await _user(db, "ann"), uuid.uuid4()
    for suite in (None, "Checkout", "search"):
        await _note(db, project, ann, suite=suite, body=str(suite))
    rows, _ = await notes.list_notes(db, project, start=DAY, end=DAY, suite=" checkout ")
    assert {n.text for n in rows} == {"None", "Checkout"}


async def test_a_capped_list_still_reports_the_total(db, monkeypatch):
    monkeypatch.setattr(notes, "NOTES_LIST_MAX", 1)
    ann, project = await _user(db, "ann"), uuid.uuid4()
    await _note(db, project, ann, body="a")
    await _note(db, project, ann, body="b")
    rows, total = await notes.list_notes(db, project, start=DAY, end=DAY, suite=None)
    assert (len(rows), total) == (1, 2)
    assert await notes.list_notes(db, uuid.uuid4(), start=DAY, end=DAY, suite=None) == ([], 0)


async def test_a_note_defaults_to_one_day_and_a_backwards_range_is_refused(db):
    ann, project = await _user(db, "ann"), uuid.uuid4()
    note = await _note(db, project, ann, 2, suite="  ")
    assert (note.ends_on, note.suite_name, note.created_by_id) == (_day(2), None, ann.id)
    with pytest.raises(HTTPException) as refused:
        await _note(db, project, ann, 2, 1)
    assert refused.value.detail == notes.NOTE_RANGE_INVALID


async def test_an_edit_reports_exactly_what_changed(db):
    ann, project = await _user(db, "ann"), uuid.uuid4()
    note = await _note(db, project, ann, 0, 4, suite="checkout")

    async def edit(**body):
        return (await notes.update_note(db, project, note.id, ann, TimelineNoteUpdate(**body)))[1:]

    assert await edit() == ([], {}, {})
    assert await edit(starts_on=None, text=" deploy ") == ([], {}, {})
    assert await edit(ends_on=None, suite_name=" ") == (
        ["dates", "suite"],
        {"starts_on": "2026-12-10", "ends_on": "2026-12-14", "suite_name": "checkout"},
        {"starts_on": "2026-12-10", "ends_on": "2026-12-10", "suite_name": None},
    )
    assert await edit(text="rollback") == (["text"], {"text": "deploy"}, {"text": "rollback"})
    # Moving the start past a kept end is refused, and nothing is half applied.
    with pytest.raises(HTTPException):
        await edit(starts_on=_day(1), text="half")
    assert (note.starts_on, note.text) == (DAY, "rollback")


async def test_who_may_edit_a_note(db):
    ann, bob, lead = await _user(db, "ann"), await _user(db, "bob"), await _user(db, "lead", "QA_LEAD")
    project = uuid.uuid4()
    note = await _note(db, project, ann)
    body = TimelineNoteUpdate(text="edited")
    with pytest.raises(HTTPException) as not_yours:
        await notes.update_note(db, project, note.id, bob, body)
    with pytest.raises(HTTPException) as other_project:
        await notes.update_note(db, uuid.uuid4(), note.id, lead, body)
    assert (not_yours.value.status_code, other_project.value.status_code) == (403, 404)
    updated, *_ = await notes.update_note(db, project, note.id, lead, body)
    assert (updated.text, updated.created_by_name) == ("edited", "Ann")


# ── knowledge sources ────────────────────────────────────────────────────────


@pytest.fixture
def rag(monkeypatch):
    """RAG enabled; the caller may read the projects put in the returned set."""
    allowed: set[uuid.UUID] = set()
    monkeypatch.setattr(sources, "require_rag_enabled_async", AsyncMock())
    monkeypatch.setattr(sources, "get_accessible_project_ids", AsyncMock(side_effect=lambda *_: allowed))
    return allowed


async def _source(db, project, title, minutes=0, **kw):
    db.add(KnowledgeSource(**{
        "id": uuid.uuid4(), "project_id": project, "source_type": "confluence", "title": title,
        "canonical_url": f"https://docs.example.com/{title}", "sync_status": "synced", "classification": "internal",
        "is_archived": False, "created_at": datetime(2026, 12, 1) + timedelta(minutes=minutes), **kw}))
    await db.flush()


async def test_sources_are_filtered_paged_and_counted_within_one_project(db, rag):
    mine, other, reader = uuid.uuid4(), uuid.uuid4(), SimpleNamespace(id=uuid.uuid4())
    rag.add(mine)
    for number in range(3):
        await _source(db, mine, f"doc {number}", number)
    await _source(db, mine, "archived", 9, is_archived=True)
    await _source(db, mine, "failed web page", 8, sync_status="failed", source_type="web", classification="public")
    await _source(db, other, "foreign", 99)

    async def titles(**kw):
        page = await sources.list_sources(db, reader, mine, **kw)
        return [s.title for s in page["items"]], page["total"]

    assert await titles(page=1, page_size=2) == (["failed web page", "doc 2"], 4)
    assert await titles(page=2, page_size=2) == (["doc 1", "doc 0"], 4)
    assert await titles(include_archived=True, page_size=1) == (["archived"], 5)
    for one_filter in ({"sync_status": "failed"}, {"source_type": "web"}, {"classification": "public"}):
        assert await titles(**one_filter) == (["failed web page"], 1)


async def test_a_project_the_reader_cannot_open_lists_nothing(db, rag):
    project = uuid.uuid4()
    await _source(db, project, "secret")
    with pytest.raises(HTTPException) as refused:
        await sources.list_sources(db, SimpleNamespace(id=uuid.uuid4()), project)
    assert refused.value.status_code == 403


async def test_the_domain_allowlist_round_trips_cleaned_and_is_replaced_not_merged(db):
    assert await sources.get_domain_allowlist(db) == []
    assert await sources.set_domain_allowlist(db, [" Docs.Example.com", "docs.example.com", " "]) == ["docs.example.com"]
    await db.flush()
    await sources.set_domain_allowlist(db, ["wiki.example.com"])
    await db.flush()
    assert await sources.get_domain_allowlist(db) == ["wiki.example.com"]


async def test_an_unreadable_allowlist_allows_no_domain(db):
    db.add(AppSetting(key=sources.ALLOWLIST_SETTINGS_KEY, value="{not json"))
    await db.flush()
    assert await sources.get_domain_allowlist(db) == []


async def test_the_confluence_scope_is_stored_per_project_and_replaced(db):
    project = uuid.uuid4()
    await sources.set_confluence_space_scope(db, ["OLD"], {})
    await db.flush()
    await sources.set_confluence_space_scope(db, [], {str(project): ["ENG", "ENG"]})
    await db.commit()
    [row] = (await db.execute(select(AppSetting))).scalars().all()
    assert row.value == {"default": [], "projects": {str(project): ["ENG"]}}
    with pytest.raises(ValueError):
        await sources.set_confluence_space_scope(db, [], {"not-a-project-id": ["ENG"]})
