"""TM-3 V3 against real PostgreSQL: baselines through the real test-management router.

* a baseline taken from the filters, a suite or a plan holds each case once, at
  the version the source means (a pinned plan item at its pinned version);
* what it froze stays as it was after the cases are edited, retired or gone,
  and the answer says what became of each; the digest is checked against the
  stored rows;
* a case from before versions were saved gets one, so the frozen text can be read;
* a baseline has no edit route: a newer one replaces it, once, also when two
  requests race; a name is taken once per project, whatever its letter case;
* comparing two names the cases added, removed and changed;
* freezing needs QA_ENGINEER, deleting QA_LEAD and a reason; the flag off is a
  404 on every route, and no route answers for another project;
* every write is audited and in the activity feed, and a download is recorded.

Self-owned, project-scoped fixtures in the configured database; the module
skips only when the explicit opt-in DSN is absent.
"""
from __future__ import annotations

import asyncio
import json
import os
import uuid
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.deps import get_current_active_user, get_db
from app.models.postgres import (
    ManagedTestCase,
    Project,
    ProjectActivityEvent,
    ProjectMember,
    Release,
    SettingsAuditLog,
    TestBaseline as BaselineRow,
    TestBaselineItem as ItemRow,
    TestCaseAuditLog as AuditRow,
    TestCaseVersion as CaseVersionRow,
    TestPlan as PlanRow,
    TestPlanItem as PlanItemRow,
    User,
    UserRole,
)
from app.models.schemas import ManagedTestCaseCreate, ManagedTestCaseUpdate
from app.models.schemas import TestPlanCreate as PlanCreate, TestPlanItemCreate as PlanItemCreate
from app.routers import test_management as tm_router
from app.services import feature_flags
from app.services import test_baseline_service as service
from app.services import test_baseline_vocab as vocab
from app.services.test_management_service import (
    add_test_plan_item,
    create_managed_test_case,
    create_test_plan,
    update_managed_test_case,
)

asyncpg = pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

BASE = "/api/v1/test-management"


def _dsn() -> str:
    value = os.getenv("TESTLOOKUP_POSTGRES_TEST_DSN", "").strip()
    if not value:
        pytest.skip("TESTLOOKUP_POSTGRES_TEST_DSN is not configured")
    return value


@pytest.fixture
async def pg_engine():
    from app.db.postgres import dispose_engine_for_loop

    await dispose_engine_for_loop()
    engine = create_async_engine(_dsn(), pool_size=4, max_overflow=0)
    try:
        yield engine
    finally:
        await engine.dispose()
        await dispose_engine_for_loop()


@pytest.fixture
def flag(monkeypatch):
    """The ``test_baselines`` answer for this test; every other flag keeps its own."""
    answer = SimpleNamespace(on=True, asked=[])
    real = feature_flags.is_enabled

    async def _is_enabled(key, **kwargs):
        if key != vocab.FLAG:
            return await real(key, **kwargs)
        answer.asked.append(kwargs.get("project_id"))
        return answer.on

    monkeypatch.setattr(feature_flags, "is_enabled", _is_enabled)
    return answer


def _user(token: str, name: str, role: UserRole) -> User:
    return User(
        id=uuid.uuid4(), email=f"tm3b-{name}-{token}@example.invalid", username=f"tm3b-{name}-{token}",
        full_name=f"TM3 {name.title()}", hashed_password="not-a-real-password", role=role, is_active=True,
    )


@pytest.fixture
async def world(pg_engine, flag):
    token = uuid.uuid4().hex[:12]
    tess = _user(token, "tester", UserRole.TESTER)
    enzo = _user(token, "engineer", UserRole.QA_ENGINEER)
    lena = _user(token, "lead", UserRole.QA_LEAD)
    vera = _user(token, "viewer", UserRole.VIEWER)
    outsider = _user(token, "outsider", UserRole.QA_LEAD)
    people = [tess, enzo, lena, vera, outsider]
    project = Project(id=uuid.uuid4(), name=f"TM3 baselines {token}", slug=f"tm3-baselines-{token}")
    other = Project(id=uuid.uuid4(), name=f"TM3 baselines other {token}", slug=f"tm3-baselines-other-{token}")
    factory = async_sessionmaker(pg_engine, expire_on_commit=False, autoflush=False)
    async with factory() as session:
        session.add_all([*people, project, other])
        await session.flush()
        session.add_all([
            ProjectMember(user_id=person.id, project_id=project.id, role=person.role.value)
            for person in (tess, enzo, lena, vera)
        ])
        session.add(ProjectMember(user_id=outsider.id, project_id=other.id, role=UserRole.QA_LEAD.value))
        release = Release(project_id=project.id, name="Release 2.4")
        foreign_release = Release(project_id=other.id, name="Release 9")
        session.add_all([release, foreign_release])
        await session.commit()
    try:
        yield SimpleNamespace(
            factory=factory, tess=tess, enzo=enzo, lena=lena, vera=vera, outsider=outsider,
            project=project, other=other, release=release, foreign_release=foreign_release, flag=flag,
        )
    finally:
        ids = [project.id, other.id]
        async with factory() as session:
            await session.execute(delete(AuditRow).where(AuditRow.project_id.in_(ids)))
            await session.execute(delete(SettingsAuditLog).where(SettingsAuditLog.actor_id.in_([p.id for p in people])))
            await session.execute(delete(Project).where(Project.id.in_(ids)))
            await session.execute(delete(User).where(User.id.in_([person.id for person in people])))
            await session.commit()


def _client(world, user):
    app = FastAPI()
    app.include_router(tm_router.router)

    async def _db():
        async with world.factory() as session:
            yield session

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_active_user] = lambda: user
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


async def _case(world, title, *, project=None, status=None, **fields):
    async with world.factory() as session:
        made = await create_managed_test_case(session, ManagedTestCaseCreate(
            project_id=(project or world.project).id, title=title,
            **{"steps": [{"step_number": 1, "action": "Open", "expected_result": "Opens"}], **fields},
        ), world.outsider if project is not None else world.tess)
        if status is not None:
            made.status = status
            await session.flush()
            version = await session.scalar(select(CaseVersionRow).where(CaseVersionRow.test_case_id == made.id))
            version.status = status
        await session.commit()
        return made.id


async def _edit(world, case_id, **fields):
    async with world.factory() as session:
        case = await session.get(ManagedTestCase, case_id)
        await update_managed_test_case(
            session, case_id, ManagedTestCaseUpdate(expected_version=case.version, **fields), world.tess,
        )
        await session.commit()


def _body(world, name, **fields):
    source = fields.pop("source", {"kind": "filter"})
    return {"project_id": str(world.project.id), "name": name, "source": source, **fields}


async def _freeze(world, name, *, user=None, expect=201, **fields):
    async with _client(world, user or world.enzo) as client:
        response = await client.post(f"{BASE}/baselines", json=_body(world, name, **fields))
    assert response.status_code == expect, response.text
    return response.json()


async def _items(world, baseline_id, **params):
    async with _client(world, world.vera) as client:
        response = await client.get(f"{BASE}/baselines/{baseline_id}/items", params=params)
    assert response.status_code == 200, response.text
    return response.json()


async def _get(world, baseline_id, user=None):
    async with _client(world, user or world.vera) as client:
        return await client.get(f"{BASE}/baselines/{baseline_id}")


# ── what is frozen ───────────────────────────────────────────────────────────


async def test_the_filters_freeze_what_the_case_list_shows(world):
    pay = await _case(world, "Pay by card", status="approved", priority="high", suite_name="Checkout")
    await _case(world, "Pay by invoice", status="approved", priority="low")
    await _case(world, "Pay by phone", status="draft", priority="high")
    await _case(world, "Old way to pay", status="deprecated", priority="high")
    await _case(world, "Their case", project=world.other, status="approved", priority="high")

    made = await _freeze(
        world, "  Release 2.4  ", description=" What we shipped ", release_id=str(world.release.id),
        source={"kind": "filter", "status": ["approved"], "priority": ["high"]},
    )
    assert (made["name"], made["description"], made["item_count"]) == ("Release 2.4", "What we shipped", 1)
    assert (made["release_id"], made["release_name"]) == (str(world.release.id), "Release 2.4")
    assert made["source_label"] == "Status: approved · Priority: high"
    assert made["source_filter"] == {"status": ["approved"], "priority": ["high"]}
    assert made["created_by_name"] == "TM3 Engineer"
    assert made["digest_matches"] is True
    items = (await _items(world, made["id"]))["items"]
    assert items == [{
        "test_case_id": str(pay), "case_version": 1, "case_title": "Pay by card", "case_status": "approved",
        "suite_name": "Checkout", "current_version": 1, "current_status": "approved", "state": "unchanged",
        "recorded": True,
    }]

    # No filter: every case in use. A deprecated case is left out, as on the list, unless it is asked for.
    everything = await _freeze(world, "Everything in use")
    assert everything["item_count"] == 3
    assert everything["source_label"] == "All test cases in use"
    retired = await _freeze(world, "Retired", source={"kind": "filter", "status": ["deprecated"]})
    assert retired["item_count"] == 1
    found = await _freeze(world, "Searched", source={"kind": "filter", "search": "phone"})
    assert (found["item_count"], found["source_label"]) == (1, "Search: phone")


async def test_a_suite_is_matched_as_everywhere_else_in_the_product(world):
    await _case(world, "In the suite", suite_name="Checkout")
    await _case(world, "Also in the suite", suite_name=" checkout ")
    await _case(world, "Elsewhere", suite_name="Login")
    made = await _freeze(world, "Checkout only", source={"kind": "suite", "suite_name": "CHECKOUT"})
    assert made["item_count"] == 2
    assert (made["source_kind"], made["source_label"]) == ("suite", "CHECKOUT")


async def test_a_plan_is_frozen_with_its_pinned_versions(world):
    pinned = await _case(world, "Pinned case")
    follows = await _case(world, "Following case")
    async with world.factory() as session:
        plan = await create_test_plan(session, PlanCreate(project_id=world.project.id, name="Sprint 12"), world.tess)
        await session.commit()
        for case_id in (pinned, follows):
            await add_test_plan_item(session, plan.id, PlanItemCreate(test_case_id=case_id), world.tess)
        await session.commit()
        plan_version = await session.scalar(select(PlanRow.version).where(PlanRow.id == plan.id))
        # An item from before pinning follows the live case.
        await session.execute(
            update(PlanItemRow).where(PlanItemRow.test_case_id == follows).values(pinned_case_version=None))
        await session.commit()
    await _edit(world, pinned, title="Pinned case, reworded")
    await _edit(world, follows, title="Following case, reworded")

    made = await _freeze(world, "Plan baseline", source={"kind": "plan", "plan_id": str(plan.id)})
    assert (made["source_kind"], made["source_label"]) == ("plan", "Sprint 12")
    assert (made["source_plan_id"], made["source_plan_version"]) == (str(plan.id), plan_version)
    got = {i["test_case_id"]: i for i in (await _items(world, made["id"]))["items"]}
    # The title is the FROZEN version's, not today's.
    assert (got[str(pinned)]["case_version"], got[str(pinned)]["case_title"]) == (1, "Pinned case")
    assert (got[str(pinned)]["current_version"], got[str(pinned)]["state"]) == (2, "changed")
    assert (got[str(follows)]["case_version"], got[str(follows)]["case_title"]) == (2, "Following case, reworded")
    assert got[str(follows)]["state"] == "unchanged"


async def test_nothing_to_freeze_is_refused_in_words(world):
    empty = await _freeze(world, "Empty", expect=422, source={"kind": "suite", "suite_name": "Nowhere"})
    assert empty["detail"] == vocab.NO_CASES
    async with world.factory() as session:
        plan = await create_test_plan(session, PlanCreate(project_id=world.project.id, name="Bare plan"), world.tess)
        theirs = await create_test_plan(session, PlanCreate(project_id=world.other.id, name="Theirs"), world.outsider)
        await session.commit()
    bare = await _freeze(world, "Bare", expect=422, source={"kind": "plan", "plan_id": str(plan.id)})
    assert bare["detail"] == vocab.PLAN_EMPTY
    foreign = await _freeze(world, "Foreign", expect=404, source={"kind": "plan", "plan_id": str(theirs.id)})
    assert foreign["detail"] == vocab.PLAN_NOT_FOUND
    await _case(world, "Something")
    # A release the caller cannot read is refused as everywhere else; one they can, of another project, by name.
    await _freeze(world, "Unreadable release", expect=403, release_id=str(world.foreign_release.id))
    async with world.factory() as session:
        session.add(ProjectMember(user_id=world.enzo.id, project_id=world.other.id, role=UserRole.VIEWER.value))
        await session.commit()
    release = await _freeze(world, "Foreign release", expect=404, release_id=str(world.foreign_release.id))
    assert release["detail"] == vocab.RELEASE_NOT_FOUND
    async with world.factory() as session:
        assert await session.scalar(
            select(func.count()).select_from(BaselineRow).where(BaselineRow.project_id == world.project.id)
        ) == 0


async def test_too_many_cases_are_refused_with_the_count(world, monkeypatch):
    monkeypatch.setattr(vocab, "MAX_ITEMS", 1)
    await _case(world, "One")
    await _case(world, "Two")
    refused = await _freeze(world, "Too many", expect=422)
    assert refused["detail"].startswith("2 test cases match")


async def test_the_preview_counts_what_would_be_frozen_and_saves_nothing(world):
    await _case(world, "One", status="approved")
    await _case(world, "Two", status="draft")
    async with _client(world, world.enzo) as client:
        answer = await client.post(f"{BASE}/baselines/preview", json={
            "project_id": str(world.project.id), "source": {"kind": "filter"}})
        none = await client.post(f"{BASE}/baselines/preview", json={
            "project_id": str(world.project.id), "source": {"kind": "suite", "suite_name": "Nowhere"}})
    body = answer.json()
    # What a signed creation has to name (TM-4 A5): the digest the baseline would get.
    content_digest = body.pop("content_digest")
    assert len(content_digest) == 64
    assert body == {"count": 2, "by_status": {"approved": 1, "draft": 1}, "source_label": "All test cases in use"}
    assert (none.status_code, none.json()["count"], none.json()["content_digest"]) == (200, 0, None)
    async with world.factory() as session:
        assert await session.scalar(
            select(func.count()).select_from(BaselineRow).where(BaselineRow.project_id == world.project.id)) == 0


async def test_a_case_without_a_saved_version_gets_one_when_it_is_frozen(world):
    old = await _case(world, "From before versions")
    async with world.factory() as session:
        await session.execute(delete(CaseVersionRow).where(CaseVersionRow.test_case_id == old))
        await session.commit()
    made = await _freeze(world, "First freeze")
    assert (await _items(world, made["id"]))["items"][0]["recorded"] is True
    async with world.factory() as session:
        saved = (await session.execute(
            select(CaseVersionRow).where(CaseVersionRow.test_case_id == old))).scalars().all()
    assert [(v.version, v.title, v.change_type, v.changed_by_id) for v in saved] == [
        (1, "From before versions", "baseline", None)]
    assert saved[0].steps[0]["action"] == "Open"
    # A second freeze finds it and writes no other.
    await _freeze(world, "Second freeze")
    async with world.factory() as session:
        assert await session.scalar(
            select(func.count()).select_from(CaseVersionRow).where(CaseVersionRow.test_case_id == old)) == 1


# ── what stays frozen ────────────────────────────────────────────────────────


async def test_a_baseline_stays_as_it_was_and_says_what_became_of_its_cases(world):
    kept = await _case(world, "A kept")
    edited = await _case(world, "B edited")
    retired = await _case(world, "C retired")
    gone = await _case(world, "D gone")
    made = await _freeze(world, "Release 2.4")
    await _edit(world, edited, title="B edited since")
    async with world.factory() as session:
        await session.execute(update(ManagedTestCase).where(ManagedTestCase.id == retired).values(status="archived"))
        await session.execute(delete(ManagedTestCase).where(ManagedTestCase.id == gone))
        await session.commit()

    detail = (await _get(world, made["id"])).json()
    assert detail["states"] == {"unchanged": 1, "changed": 1, "retired": 1, "missing": 1}
    assert (detail["item_count"], detail["content_digest"], detail["digest_matches"]) == (
        4, made["content_digest"], True)
    page = await _items(world, made["id"])
    assert [(i["case_title"], i["case_version"], i["state"], i["recorded"]) for i in page["items"]] == [
        ("A kept", 1, "unchanged", True), ("B edited", 1, "changed", True),
        ("C retired", 1, "retired", True), ("D gone", 1, "missing", False)]
    only = await _items(world, made["id"], state="changed")
    assert [i["test_case_id"] for i in only["items"]] == [str(edited)]
    assert (only["total"], (await _items(world, made["id"], search="KEPT"))["items"][0]["test_case_id"]) == (
        1, str(kept))
    first = await _items(world, made["id"], size=3)
    second = await _items(world, made["id"], size=3, page=2)
    assert (first["total"], first["pages"], len(first["items"]), len(second["items"])) == (4, 2, 3, 1)


async def test_a_changed_row_no_longer_matches_the_digest(world):
    case_id = await _case(world, "Frozen")
    made = await _freeze(world, "Release 2.4")
    async with world.factory() as session:
        await session.execute(
            update(ItemRow).where(ItemRow.test_case_id == case_id).values(case_version=7))
        await session.commit()
    assert (await _get(world, made["id"])).json()["digest_matches"] is False


async def test_there_is_no_route_that_edits_a_baseline(world):
    await _case(world, "Frozen")
    made = await _freeze(world, "Release 2.4")
    async with _client(world, world.lena) as client:
        for method in ("PUT", "PATCH", "POST"):
            answer = await client.request(method, f"{BASE}/baselines/{made['id']}", json={"name": "Other"})
            assert answer.status_code == 405, method


async def test_the_release_name_stays_when_the_release_is_deleted(world):
    await _case(world, "Frozen")
    made = await _freeze(world, "For the release", release_id=str(world.release.id))
    async with world.factory() as session:
        await session.execute(delete(Release).where(Release.id == world.release.id))
        await session.commit()
    detail = (await _get(world, made["id"])).json()
    assert (detail["release_id"], detail["release_name"]) == (None, "Release 2.4")


# ── superseding, names, races ────────────────────────────────────────────────


async def test_a_newer_baseline_replaces_an_older_one_once(world):
    await _case(world, "Frozen")
    first = await _freeze(world, "Release 2.4")
    second = await _freeze(world, "Release 2.4, corrected", supersedes_id=first["id"])
    assert (second["supersedes_id"], second["supersedes_name"]) == (first["id"], "Release 2.4")
    detail = (await _get(world, first["id"])).json()
    assert (detail["superseded_by_id"], detail["superseded_by_name"]) == (second["id"], "Release 2.4, corrected")
    again = await _freeze(world, "Third", expect=409, supersedes_id=first["id"])
    assert again["detail"] == '"Release 2.4" has already been replaced by "Release 2.4, corrected".'
    missing = await _freeze(world, "Fourth", expect=404, supersedes_id=str(uuid.uuid4()))
    assert missing["detail"] == vocab.SUPERSEDED_NOT_FOUND
    # Deleting the newer one makes the older one current again: nothing was written on it.
    async with _client(world, world.lena) as client:
        gone = await client.request("DELETE", f"{BASE}/baselines/{second['id']}", json={"reason": "Wrong cases"})
    assert gone.status_code == 204, gone.text
    assert (await _get(world, first["id"])).json()["superseded_by_id"] is None


async def test_a_name_is_taken_once_per_project_whatever_its_letter_case(world):
    await _case(world, "Frozen")
    await _freeze(world, "Release 2.4")
    refused = await _freeze(world, "RELEASE 2.4", expect=409)
    assert refused["detail"] == 'This project already has a baseline named "Release 2.4".'


async def test_two_requests_for_one_name_make_one_baseline(world, monkeypatch):
    """The index decides: both requests pass the check that reads first."""
    await _case(world, "Frozen")
    both_read = asyncio.Barrier(2)
    real = service._refuse_a_taken_name

    async def _check(db, project_id, name):
        await real(db, project_id, name)
        await both_read.wait()

    monkeypatch.setattr(service, "_refuse_a_taken_name", _check)
    async with _client(world, world.enzo) as client:
        answers = await asyncio.gather(*[
            client.post(f"{BASE}/baselines", json=_body(world, "Same name")) for _ in range(2)])
    assert sorted(a.status_code for a in answers) == [201, 409]
    assert next(a for a in answers if a.status_code == 409).json()["detail"] == vocab.NAME_TAKEN.format(name="Same name")
    async with world.factory() as session:
        heads = (await session.execute(
            select(BaselineRow.id).where(BaselineRow.project_id == world.project.id))).scalars().all()
        rows = await session.scalar(select(func.count()).select_from(ItemRow).where(ItemRow.baseline_id.in_(heads)))
    assert (len(heads), rows) == (1, 1)


async def test_the_database_refuses_a_second_replacement_and_an_empty_baseline(world):
    await _case(world, "Frozen")
    first = await _freeze(world, "Release 2.4")
    await _freeze(world, "Replacement", supersedes_id=first["id"])
    for bad in (
        {"supersedes_id": uuid.UUID(first["id"]), "item_count": 1},
        {"supersedes_id": None, "item_count": 0},
    ):
        async with world.factory() as session:
            session.add(BaselineRow(
                project_id=world.project.id, name=f"Direct {bad['item_count']}", source_kind="filter",
                content_digest="0" * 64, **bad))
            with pytest.raises(IntegrityError):
                await session.commit()


# ── comparing ────────────────────────────────────────────────────────────────


async def test_two_baselines_compare_as_added_removed_and_changed(world):
    same = await _case(world, "A same")
    changed = await _case(world, "B changed")
    removed = await _case(world, "C removed")
    before = await _freeze(world, "Release 2.3")
    await _edit(world, changed, title="B changed since")
    async with world.factory() as session:
        await session.execute(update(ManagedTestCase).where(ManagedTestCase.id == removed).values(status="deprecated"))
        await session.commit()
    added = await _case(world, "D added")
    after = await _freeze(world, "Release 2.4")

    async with _client(world, world.vera) as client:
        async def compare(**params):
            return await client.get(f"{BASE}/baselines/compare", params={
                "from": before["id"], "to": after["id"], **params})

        answer = (await compare()).json()
        assert (answer["from_name"], answer["to_name"]) == ("Release 2.3", "Release 2.4")
        assert answer["counts"] == {"added": 1, "removed": 1, "changed": 1, "unchanged": 1}
        assert [(i["case_title"], i["change"], i["from_version"], i["to_version"]) for i in answer["items"]] == [
            ("B changed since", "changed", 1, 2), ("C removed", "removed", 1, None), ("D added", "added", None, 1)]
        assert (answer["total"], answer["items"][2]["test_case_id"]) == (3, str(added))
        assert [i["test_case_id"] for i in (await compare(change="unchanged")).json()["items"]] == [str(same)]
        assert (await compare(change="changed")).json()["total"] == 1
        assert (await compare(change="other")).json()["detail"] == vocab.CHANGE_INVALID
        # The changed case's own difference is the case diff.
        diff = await client.get(f"{BASE}/cases/{changed}/diff", params={"from": 1, "to": 2})
        assert [c["field"] for c in diff.json()["changes"]] == ["title"]
        itself = await client.get(f"{BASE}/baselines/compare", params={"from": before["id"], "to": before["id"]})
        assert (itself.status_code, itself.json()["detail"]) == (422, vocab.COMPARE_SAME)


# ── who may, and where ───────────────────────────────────────────────────────


async def test_roles_and_the_reason_for_a_delete(world):
    await _case(world, "Frozen")
    await _freeze(world, "By a tester", user=world.tess, expect=403)
    await _freeze(world, "By a viewer", user=world.vera, expect=403)
    made = await _freeze(world, "Release 2.4")
    url = f"{BASE}/baselines/{made['id']}"
    async with _client(world, world.enzo) as client:
        assert (await client.request("DELETE", url, json={"reason": "I made it"})).status_code == 403
    async with _client(world, world.lena) as client:
        assert (await client.request("DELETE", url, json={"reason": "  "})).status_code == 422
        assert (await client.request("DELETE", url)).status_code == 422
        assert (await client.request("DELETE", url, json={"reason": "Froze the wrong suite"})).status_code == 204
        assert (await client.get(url)).status_code == 404
    async with world.factory() as session:
        assert await session.scalar(
            select(func.count()).select_from(ItemRow).where(ItemRow.baseline_id == uuid.UUID(made["id"]))) == 0


async def test_no_route_answers_for_another_project(world):
    case_id = await _case(world, "Frozen")
    made = await _freeze(world, "Release 2.4")
    await _case(world, "Theirs", project=world.other)
    async with _client(world, world.outsider) as client:
        theirs = (await client.post(f"{BASE}/baselines", json={
            "project_id": str(world.other.id), "name": "Theirs", "source": {"kind": "filter"}})).json()
        project = {"project_id": str(world.project.id)}
        refused = [
            await client.get(f"{BASE}/baselines", params=project),
            await client.get(f"{BASE}/baselines/{made['id']}"),
            await client.get(f"{BASE}/baselines/{made['id']}/items"),
            await client.get(f"{BASE}/baselines/{made['id']}/export"),
            await client.get(f"{BASE}/baselines/compare", params={"from": theirs["id"], "to": made["id"]}),
            await client.get(f"{BASE}/baselines/compare", params={"from": made["id"], "to": theirs["id"]}),
            await client.request("DELETE", f"{BASE}/baselines/{made['id']}", json={"reason": "Not mine"}),
            await client.post(f"{BASE}/baselines", json=_body(world, "Sneaked in")),
            await client.post(f"{BASE}/baselines/preview", json={**project, "source": {"kind": "filter"}}),
        ]
        assert [r.status_code for r in refused] == [403] * len(refused), [r.text for r in refused]
        # Their own project cannot replace this one's baseline.
        replaced = await client.post(f"{BASE}/baselines", json={
            "project_id": str(world.other.id), "name": "Replaces", "source": {"kind": "filter"},
            "supersedes_id": made["id"]})
        assert (replaced.status_code, replaced.json()["detail"]) == (404, vocab.SUPERSEDED_NOT_FOUND)
        assert str(case_id) not in "".join(r.text for r in refused)


async def test_the_flag_off_is_a_404_on_every_route(world):
    await _case(world, "Frozen")
    made = await _freeze(world, "Release 2.4")
    world.flag.on = False
    world.flag.asked.clear()
    async with _client(world, world.lena) as client:
        project = {"project_id": str(world.project.id)}
        answers = [
            await client.get(f"{BASE}/baselines", params=project),
            await client.get(f"{BASE}/baselines/{made['id']}"),
            await client.get(f"{BASE}/baselines/{made['id']}/items"),
            await client.get(f"{BASE}/baselines/{made['id']}/export"),
            await client.get(f"{BASE}/baselines/compare", params={"from": made["id"], "to": made["id"]}),
            await client.request("DELETE", f"{BASE}/baselines/{made['id']}", json={"reason": "Flag off"}),
            await client.post(f"{BASE}/baselines", json=_body(world, "Another")),
            await client.post(f"{BASE}/baselines/preview", json={**project, "source": {"kind": "filter"}}),
        ]
    assert [(a.status_code, a.json()["detail"]) for a in answers] == [(404, vocab.OFF)] * len(answers)
    assert world.flag.asked == [world.project.id] * len(answers)


async def test_baselines_of_two_projects_are_not_compared(world):
    """Even for someone who reads both: the same case is never in two projects."""
    await _case(world, "Ours")
    await _case(world, "Theirs", project=world.other)
    ours = await _freeze(world, "Ours")
    theirs = await _freeze(world, "Theirs", user=world.outsider, project_id=str(world.other.id))
    pair = {"from": ours["id"], "to": theirs["id"]}
    async with _client(world, world.enzo) as client:
        assert (await client.get(f"{BASE}/baselines/compare", params=pair)).status_code == 403
        async with world.factory() as session:
            session.add(ProjectMember(user_id=world.enzo.id, project_id=world.other.id, role=UserRole.VIEWER.value))
            await session.commit()
        both = await client.get(f"{BASE}/baselines/compare", params=pair)
    assert (both.status_code, both.json()["detail"]) == (422, vocab.COMPARE_OTHER_PROJECT)


async def test_the_list_is_newest_first_and_narrows_to_a_release(world):
    await _case(world, "Frozen")
    await _freeze(world, "First")
    await _freeze(world, "Second", release_id=str(world.release.id))
    async with _client(world, world.vera) as client:
        project = {"project_id": str(world.project.id)}
        page = (await client.get(f"{BASE}/baselines", params=project)).json()
        one = (await client.get(f"{BASE}/baselines", params={**project, "size": 1, "page": 2})).json()
        release = (await client.get(f"{BASE}/baselines", params={
            **project, "release_id": str(world.release.id)})).json()
        everywhere = await client.get(f"{BASE}/baselines")
    assert ([b["name"] for b in page["items"]], page["total"]) == (["Second", "First"], 2)
    assert ([b["name"] for b in one["items"]], one["pages"]) == (["First"], 2)
    assert [b["name"] for b in release["items"]] == ["Second"]
    assert (everywhere.status_code, everywhere.json()["detail"]) == (422, vocab.NEEDS_PROJECT)


# ── the record ───────────────────────────────────────────────────────────────


async def test_every_write_is_audited_and_in_the_feed_and_a_download_is_recorded(world):
    await _case(world, "=Frozen")
    first = await _freeze(world, "Release 2.4")
    second = await _freeze(world, "Release 2.4b", supersedes_id=first["id"])
    async with _client(world, world.vera) as client:
        csv = await client.get(f"{BASE}/baselines/{second['id']}/export")
        document = json.loads((await client.get(f"{BASE}/baselines/{second['id']}/export?format=json")).content)
        workbook = await client.get(f"{BASE}/baselines/{second['id']}/export?format=xlsx")
        unknown = await client.get(f"{BASE}/baselines/{second['id']}/export?format=pdf")
    async with _client(world, world.lena) as client:
        await client.request("DELETE", f"{BASE}/baselines/{second['id']}", json={"reason": "Froze too early"})

    async with world.factory() as session:
        audit = (await session.execute(
            select(AuditRow).where(AuditRow.project_id == world.project.id, AuditRow.entity_type == "test_baseline")
            .order_by(AuditRow.created_at, AuditRow.action))).scalars().all()
        feed = (await session.execute(
            select(ProjectActivityEvent.event_type).where(
                ProjectActivityEvent.project_id == world.project.id,
                ProjectActivityEvent.event_type.like("baseline.%")))).scalars().all()
        downloads = (await session.execute(
            select(SettingsAuditLog).where(SettingsAuditLog.actor_id == world.vera.id))).scalars().all()
    by_action = {(row.action, str(row.entity_id)): row for row in audit}
    assert sorted(by_action) == sorted([
        ("created", first["id"]), ("created", second["id"]), ("superseded", first["id"]), ("deleted", second["id"])])
    created = by_action[("created", second["id"])]
    assert (created.actor_id, created.new_values["content_digest"], created.new_values["supersedes"]) == (
        world.enzo.id, second["content_digest"], "Release 2.4")
    deleted = by_action[("deleted", second["id"])]
    assert (deleted.actor_id, deleted.reason, deleted.old_values["name"], deleted.old_values["item_count"]) == (
        world.lena.id, "Froze too early", "Release 2.4b", 1)
    # The audit log's own words name the baseline, and a deletion says why.
    assert [by_action[key].details for key in (
        ("created", second["id"]), ("superseded", first["id"]), ("deleted", second["id"]))] == [
        '"Release 2.4b": 1 test case frozen', '"Release 2.4" replaced by "Release 2.4b"',
        '"Release 2.4b" deleted: Froze too early']
    assert sorted(feed) == ["baseline.created", "baseline.created", "baseline.deleted", "baseline.superseded"]

    assert csv.status_code == 200 and "'=Frozen" in csv.text
    assert 'filename="baseline-Release_2.4b.csv"' in csv.headers["content-disposition"]
    assert document["kind"] == "testlookup.test_baseline"
    assert document["baseline"]["content_digest"] == second["content_digest"]
    assert (document["count"], document["rows"][0]["case_title"], document["rows"][0]["state"]) == (
        1, "=Frozen", "unchanged")
    assert workbook.content[:2] == b"PK" and unknown.status_code == 422
    assert [row.action for row in downloads] == ["test_baseline_downloaded"] * 3
