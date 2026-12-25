"""The two backfills behind "My failures": every project gets a QA lead, every old failure gets a person.

Both run every few minutes over all projects, so each must touch only what has no owner, keep one project's
people out of another project's failures, and do nothing the second time.
"""
from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import func, select, update

from app.models.postgres import Project, ProjectMember, TestSuiteOwner, User
from app.models.postgres import TestCase as CaseRow
from app.services import codeowners_service
from app.services import default_qa_lead_service as leads
from app.services import failed_test_assignment_service as assignment
from tests.integration_world_fakes import T0, add_project, add_run, open_world


@pytest.fixture
async def maker():
    async with open_world() as sessions:
        yield sessions


async def add_member(maker, project, role="QA_LEAD", *, minutes=0, **account) -> uuid.UUID:
    uid = uuid.uuid4()
    async with maker() as db:
        db.add(User(**{"id": uid, "email": f"{uid.hex}@example.test", "username": uid.hex, "hashed_password": "x",
                       "role": role, "is_active": True, **account}))
        db.add(ProjectMember(user_id=uid, project_id=project, role=role, created_at=T0 + timedelta(minutes=minutes)))
        await db.commit()
    return uid


async def add_slug(maker, slug: str, **fields) -> uuid.UUID:
    row = {"id": uuid.uuid4(), "name": slug, "slug": slug, "is_active": True, **fields}
    async with maker() as db:
        db.add(Project(**row))
        await db.commit()
    return row["id"]


async def backfill(maker, project=None, **options) -> dict:
    async with maker() as db:
        totals = await assignment.backfill_unassigned_failures(db, project, **options)
        await db.commit()
    return totals


async def owners(maker, run) -> dict[str, uuid.UUID | None]:
    async with maker() as db:
        found = await db.execute(
            select(CaseRow.test_fingerprint, CaseRow.assigned_to_user_id).where(CaseRow.test_run_id == run))
        return {fingerprint: owner for fingerprint, owner in found}


# ── Old failures get a person ────────────────────────────────────────────

#: Who gets a test follows from the project's id and the test's fingerprint, so the tests that spread
#: failures over several people use one fixed project.
FIXED = uuid.UUID("5f0c2a51-0000-4000-8000-000000000001")
TWELVE = {f"t{n}": ("FAILED", "x") for n in range(12)}


async def test_unowned_failures_get_a_lead_once_and_a_persons_own_choice_is_kept(maker):
    project = await add_project(maker)
    team = {await add_member(maker, project), await add_member(maker, project, minutes=1)}
    first = await add_run(maker, project, {
        "a": ("FAILED", "x"), "b": ("BROKEN", "x"), "ok": ("PASSED", None), "off": ("SKIPPED", None),
        "taken": ("FAILED", "x"),
    })
    second = await add_run(maker, project, {"a": ("FAILED", "x")}, minutes=5)
    somebody = await add_member(maker, project, "QA_ENGINEER")
    async with maker() as db:
        await db.execute(update(CaseRow).where(CaseRow.test_fingerprint == "taken").values(
            assigned_to_user_id=somebody))
        await db.commit()

    assert await backfill(maker, project) == {"runs": 2, "assigned": 3, "unassigned": 0}

    now = await owners(maker, first)
    assert {now["a"], now["b"], (await owners(maker, second))["a"]} <= team
    assert (now["taken"], now["ok"], now["off"]) == (somebody, None, None)
    assert await backfill(maker, project) == {"runs": 0, "assigned": 0, "unassigned": 0}


async def test_the_leads_share_the_load_and_a_test_stays_with_one_of_them(maker):
    project = await add_slug(maker, "shop", id=FIXED)
    team = {await add_member(maker, project), await add_member(maker, project, minutes=1)}
    first = await add_run(maker, project, TWELVE)
    await backfill(maker, project)
    second = await add_run(maker, project, TWELVE, minutes=5)
    await backfill(maker, project)

    assert set((await owners(maker, first)).values()) == team
    assert await owners(maker, second) == await owners(maker, first)


async def test_each_projects_failures_go_to_its_own_lead(maker):
    ours, theirs = await add_project(maker, "Ours"), await add_project(maker, "Theirs")
    our_lead, their_lead = await add_member(maker, ours), await add_member(maker, theirs)
    our_run = await add_run(maker, ours, {"same": ("FAILED", "x")})
    their_run = await add_run(maker, theirs, {"same": ("FAILED", "x")}, minutes=1)

    assert (await backfill(maker, ours))["assigned"] == 1
    assert (await owners(maker, our_run), await owners(maker, their_run)) == ({"same": our_lead}, {"same": None})

    assert await backfill(maker) == {"runs": 1, "assigned": 1, "unassigned": 0}
    assert await owners(maker, their_run) == {"same": their_lead}


async def test_a_long_backlog_is_worked_off_newest_first(maker):
    project = await add_project(maker)
    lead = await add_member(maker, project)
    old, middle, new = [await add_run(maker, project, {"a": ("FAILED", "x")}, minutes=n) for n in (0, 10, 20)]

    assert (await backfill(maker, project, max_runs=2))["runs"] == 2
    assert [(await owners(maker, run))["a"] for run in (old, middle, new)] == [None, lead, lead]

    assert (await backfill(maker, project, max_runs=2))["runs"] == 1
    assert (await owners(maker, old))["a"] == lead


async def test_without_a_lead_the_manager_gets_them_and_without_anyone_they_are_counted(maker):
    nobody, managed = await add_project(maker, "Nobody"), await add_project(maker, "Managed")
    await add_member(maker, nobody, "VIEWER")
    manager = await add_member(maker, managed, "QA_ENGINEER")
    async with maker() as db:
        await db.execute(update(Project).where(Project.id == managed).values(manager_user_id=manager))
        await db.commit()
    lost = await add_run(maker, nobody, {"a": ("FAILED", "x"), "b": ("FAILED", "x")})
    found = await add_run(maker, managed, {"a": ("FAILED", "x")})

    assert await backfill(maker) == {"runs": 2, "assigned": 1, "unassigned": 2}
    assert await owners(maker, lost) == {"a": None, "b": None}
    assert await owners(maker, found) == {"a": manager}


async def test_a_failure_with_no_suite_goes_to_the_owner_of_the_default_suite(maker):
    project = await add_project(maker)
    await add_member(maker, project)
    keeper = await add_member(maker, project, "QA_ENGINEER")
    async with maker() as db:
        from app.services.test_suite_service import get_or_create_default_suite

        suite = await get_or_create_default_suite(db, await db.get(Project, project))
        db.add(TestSuiteOwner(project_id=project, suite_name=suite.name, owner_user_id=keeper))
        await db.commit()
    run = await add_run(maker, project, {"a": ("FAILED", "x")})

    await backfill(maker, project)

    assert await owners(maker, run) == {"a": keeper}


async def test_a_lead_whose_account_is_off_gets_no_new_failures(maker):
    """The Assign dialog does not offer a deactivated user; the automatic assignment must not pick one either."""
    project = await add_slug(maker, "shop", id=FIXED)
    await add_member(maker, project, is_active=False)
    here = await add_member(maker, project, minutes=1)
    run = await add_run(maker, project, TWELVE)

    await backfill(maker, project)

    assert set((await owners(maker, run)).values()) == {here}


@pytest.mark.parametrize("was", ["default_qa_lead_user_id", "manager_user_id", "suite owner"])
async def test_a_failure_is_nobodys_rather_than_a_person_whose_account_is_off(maker, was):
    project = await add_project(maker)
    gone = await add_member(maker, project, "QA_ENGINEER", is_active=False)
    await add_member(maker, project, "VIEWER")
    async with maker() as db:
        if was == "suite owner":
            db.add(TestSuiteOwner(project_id=project, suite_name="checkout", owner_user_id=gone))
        else:
            await db.execute(update(Project).where(Project.id == project).values({was: gone}))
        await db.commit()
    run = await add_run(maker, project, {"a": ("FAILED", "x")}, primary_suite_name="checkout")

    assert await backfill(maker, project) == {"runs": 1, "assigned": 0, "unassigned": 1}
    assert await owners(maker, run) == {"a": None}


async def test_a_codeowners_line_names_only_members_whose_account_is_on(maker):
    project = await add_project(maker)
    here = await add_member(maker, project, "QA_ENGINEER", username="Kim")
    await add_member(maker, project, "QA_ENGINEER", username="lee", is_active=False)
    async with maker() as db:
        found = await codeowners_service.resolve_handles_to_users(db, {"kim", "lee"}, project_id=project)
    assert found == {"kim": here}


# ── Every project gets a lead ────────────────────────────────────────────


async def provision(maker) -> dict[str, int]:
    async with maker() as db:
        totals = await leads.backfill_default_qa_lead_for_all_projects(db)
        await db.commit()
    return totals


async def lead_of(maker, project) -> User | None:
    async with maker() as db:
        chosen = (await db.get(Project, project)).default_qa_lead_user_id
        return await db.get(User, chosen) if chosen else None


async def test_every_active_project_gets_its_own_shared_lead_and_a_chosen_person_stays(maker):
    shop, blog = await add_slug(maker, "shop"), await add_slug(maker, "blog")
    archived = await add_slug(maker, "old", is_active=False)
    chosen = await add_slug(maker, "chosen")
    person = await add_member(maker, chosen)
    async with maker() as db:
        await db.execute(update(Project).where(Project.id == chosen).values(default_qa_lead_user_id=person))
        await db.commit()

    assert await provision(maker) == {"provisioned": 2, "already_set": 1, "errors": 0}

    lead = await lead_of(maker, shop)
    assert (lead.username, lead.role, lead.is_synthetic, lead.is_active) == ("qalead-shop", "QA_LEAD", True, True)
    assert (await lead_of(maker, blog)).id != lead.id
    assert await lead_of(maker, archived) is None
    assert (await lead_of(maker, chosen)).id == person
    async with maker() as db:
        roles = await db.execute(select(ProjectMember.project_id, ProjectMember.role).where(
            ProjectMember.user_id == lead.id))
        assert [tuple(row) for row in roles] == [(shop, "QA_LEAD")]
        people = (await db.execute(select(func.count(User.id)))).scalar_one()

    assert await provision(maker) == {"provisioned": 0, "already_set": 3, "errors": 0}
    async with maker() as db:
        assert (await db.execute(select(func.count(User.id)))).scalar_one() == people


async def test_a_lead_left_by_an_earlier_attempt_is_reused_and_repaired(maker):
    shop = await add_slug(maker, "shop")
    earlier = await add_member(
        maker, shop, "VIEWER", email="qalead-shop@qa-lead.testlookup.local", username="qalead-shop",
        is_synthetic=False,
    )

    assert (await provision(maker))["provisioned"] == 1

    lead = await lead_of(maker, shop)
    assert lead.id == earlier and lead.is_synthetic is True, "the review gate refuses only synthetic accounts"
    async with maker() as db:
        assert (await db.execute(select(ProjectMember.role).where(ProjectMember.user_id == earlier))).scalars().all() == [
            "QA_LEAD"]


async def test_a_lead_whose_account_was_deleted_is_replaced(maker):
    shop = await add_slug(maker, "shop", default_qa_lead_user_id=uuid.uuid4())

    await provision(maker)

    assert (await lead_of(maker, shop)).username == "qalead-shop"


async def test_one_project_whose_lead_cannot_be_created_does_not_cost_the_others(maker):
    """Somebody already uses the login name ``qalead-shop`` under their own address."""
    first = await add_slug(maker, "blog")
    clash = await add_slug(maker, "shop")
    last = await add_slug(maker, "wiki")
    await add_member(maker, first, "VIEWER", username="qalead-shop")

    totals = await provision(maker)

    assert totals == {"provisioned": 2, "already_set": 0, "errors": 1}
    assert await lead_of(maker, clash) is None
    assert (await lead_of(maker, first)).username == "qalead-blog"
    assert (await lead_of(maker, last)).username == "qalead-wiki"


async def test_a_project_that_fails_half_way_is_undone_and_the_others_go_on(maker, monkeypatch):
    broken, last = await add_slug(maker, "blog"), await add_slug(maker, "shop")
    ensure = leads.ensure_default_qa_lead

    async def half_way(db, project):
        lead = await ensure(db, project)
        if project.id == broken:
            raise ConnectionError("the connection was lost")
        return lead

    monkeypatch.setattr(leads, "ensure_default_qa_lead", half_way)

    assert await provision(maker) == {"provisioned": 1, "already_set": 0, "errors": 1}
    assert await lead_of(maker, broken) is None
    assert (await lead_of(maker, last)).username == "qalead-shop"
