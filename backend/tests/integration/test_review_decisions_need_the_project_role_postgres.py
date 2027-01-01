"""AI-S02: who may review a test case is decided in the case's project (real PostgreSQL, the real routes).

A generated Draft becomes a test only through review, so "who may review" is part of the pilot's
authorization. The user guide's rule is that in a project the lower of a person's two roles decides what
they may change: the role on the instance and the role in that project.

``POST /api/v1/test-management/cases/{case_id}/transition`` is driven here by signed-in people whose two
roles differ, against rows PostgreSQL stores:

* a QA engineer of the project claims and approves (the control that the path works at all);
* a QA lead of the instance who is not a member is refused before the lifecycle is asked, and reads nothing;
* an administrator of the instance who is not a member reviews (the documented administrator rule);
* a QA lead or QA engineer of the instance who is only a TESTER in this project cannot claim, decide,
  take over another person's claim or review request, retire a case, or approve a case of their own;
* a TESTER of the instance who is a QA lead in this project cannot either;
* a QA engineer of the instance who is a QA lead in this project reviews, and cannot retire or take over;
* a QA lead of the instance who only views this project is offered nothing and told why;
* the same person is refused in the project where they are a TESTER and reviews in the project where
  they are a QA lead;
* a lead whose role in the project is lowered is refused on their next request, and reviews again once
  it is restored (the role is read on every request);
* a reviewer removed from the project while holding a claim cannot decide; the claim stays theirs in
  storage until a lead of the project releases it, and another reviewer then decides.

Each refusal is checked in storage as well as in the answer: the case, its review row and its version
count are what they were. ``GET .../allowed-transitions`` must offer no action the POST then refuses for
a role reason, and neither must the case's own ``allowed_actions``.

Before this file the lifecycle checked the instance role only. The route's own minimum in the project is
TESTER, so an instance QA lead who was a TESTER in a project approved, retired and took over reviews there.

Nothing in the lifecycle, the guards or the membership routes is replaced. The world replaces only where
a database session comes from, because CI runs every ``*_postgres.py`` module in one process.
"""
from __future__ import annotations

import os
import sys
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

CASES = "/api/v1/test-management/cases"
REVIEW_REFUSAL = (
    "This needs the QA Engineer role or higher in this project to review test cases. Your role in this project "
    "is lower; ask a project QA lead or an administrator to raise it."
)
RETIRE_REFUSAL = (
    "This needs the QA Lead role or higher in this project. Your role in this project is lower; ask a project "
    "QA lead or an administrator to raise it."
)

# name: (role on the instance, role in the project or None for not a member)
PEOPLE = {
    "author": ("TESTER", "TESTER"),
    "engineer": ("QA_ENGINEER", "QA_ENGINEER"),
    "second_engineer": ("QA_ENGINEER", "QA_ENGINEER"),
    "lead": ("QA_LEAD", "QA_LEAD"),
    "lead_tester_here": ("QA_LEAD", "TESTER"),
    "engineer_tester_here": ("QA_ENGINEER", "TESTER"),
    "tester_lead_here": ("TESTER", "QA_LEAD"),
    "engineer_lead_here": ("QA_ENGINEER", "QA_LEAD"),
    "second_lead": ("QA_LEAD", "QA_LEAD"),
    "lead_viewer_here": ("QA_LEAD", "VIEWER"),
    "outsider": ("QA_LEAD", None),
    "admin": ("ADMIN", None),
}
# The three people whose instance role and project role disagree about reviewing.
LOWER_ROLE_DECIDES = ("lead_tester_here", "engineer_tester_here", "tester_lead_here")
# The second project: who is a member of it, and as what.
ELSEWHERE = {"author": "TESTER", "lead_tester_here": "QA_LEAD"}


def _env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        pytest.skip(f"{name} is not configured")
    return value


@pytest.fixture
async def world(monkeypatch):
    pytest.importorskip("asyncpg")
    pytest.importorskip("redis.asyncio")
    from httpx import ASGITransport, AsyncClient

    from app.core.security import create_access_token
    from app.db import mongo as app_mongo
    from app.db import postgres as app_postgres
    from app.db import redis_client as app_redis
    from app.db.postgres import get_db
    from app.main import app
    from app.models import postgres as m

    await app_postgres.dispose_engine_for_loop()
    app_mongo.reset_mongo_client()
    # The app's pooled cache client belongs to the loop that first used it, so each test starts without
    # one, and every app module gets the real accessor back (an earlier module may have left its own).
    app_redis._client = app_redis._pool = None
    for name, module in list(sys.modules.items()):
        if name.startswith("app.") and getattr(module, "get_redis", app_redis.get_redis) is not app_redis.get_redis:
            monkeypatch.setattr(module, "get_redis", app_redis.get_redis)
    engine = create_async_engine(_env("TESTLOOKUP_POSTGRES_TEST_DSN"), pool_size=4, max_overflow=0)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def _get_db():
        async with sessions() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_db] = _get_db
    monkeypatch.setattr("app.db.postgres.AsyncSessionLocal", sessions, raising=False)

    tag, P, P2 = uuid.uuid4().hex[:10], uuid.uuid4(), uuid.uuid4()
    users = {name: uuid.uuid4() for name in PEOPLE}
    client = AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver")
    headers = {name: {"Authorization": f"Bearer {create_access_token(str(uid))}"} for name, uid in users.items()}
    try:
        async with sessions() as db:
            for project, suffix in ((P, ""), (P2, "-two")):
                name = f"s02-{tag}{suffix}"
                db.add(m.Project(id=project, name=name, slug=name, is_active=True, require_case_review=True))
            for name, uid in users.items():
                db.add(m.User(
                    id=uid, email=f"s02-{name}-{tag}@example.com", username=f"s02_{name}_{tag}",
                    full_name=f"S02 {name}", hashed_password="!unusable", role=PEOPLE[name][0],
                ))
            await db.flush()
            for name, (_, here) in PEOPLE.items():
                if here:
                    db.add(m.ProjectMember(project_id=P, user_id=users[name], role=here))
            for name, there in ELSEWHERE.items():
                db.add(m.ProjectMember(project_id=P2, user_id=users[name], role=there))
            await db.commit()
        yield SimpleNamespace(client=client, headers=headers, sessions=sessions, P=P, P2=P2, users=users, tag=tag)
    finally:
        await client.aclose()
        app.dependency_overrides.pop(get_db, None)
        ids = list(users.values())
        async with sessions() as db:
            cases = "(SELECT id FROM managed_test_cases WHERE project_id = ANY(:p))"
            for statement in (
                "DELETE FROM test_case_audit_logs WHERE project_id = ANY(:p)",
                f"DELETE FROM test_case_comments WHERE test_case_id IN {cases}",
                f"DELETE FROM test_case_reviews WHERE test_case_id IN {cases}",
                f"DELETE FROM test_case_versions WHERE test_case_id IN {cases}",
                "DELETE FROM managed_test_cases WHERE project_id = ANY(:p)",
                "DELETE FROM project_members WHERE project_id = ANY(:p)",
                "DELETE FROM project_activity_events WHERE project_id = ANY(:p)",
                "DELETE FROM projects WHERE id = ANY(:p)",
            ):
                await db.execute(text(statement), {"p": [P, P2]})
            # A changed project role is written to the access audit, which outlives its project.
            await db.execute(
                text("DELETE FROM access_audit_logs WHERE actor_user_id = ANY(:ids) OR target_user_id = ANY(:ids)"),
                {"ids": ids},
            )
            await db.execute(text("DELETE FROM users WHERE id = ANY(:ids)"), {"ids": ids})
            await db.commit()
        await app_redis.close_redis()
        await engine.dispose()
        await app_postgres.dispose_engine_for_loop()
        app_mongo.reset_mongo_client()


async def act(w, who: str, case_id: str, action: str, version: int, **more):
    return await w.client.post(
        f"{CASES}/{case_id}/transition",
        json={"action": action, "expected_version": version, **more},
        headers=w.headers[who],
    )


async def moved(w, who: str, case_id: str, action: str, version: int, state: str, **more) -> int:
    """``who`` takes ``action``; the case is now in ``state`` at the next version, which is returned."""
    answer = await act(w, who, case_id, action, version, **more)
    assert answer.status_code == 200, (who, action, answer.status_code, answer.text)
    body = answer.json()
    assert (body["status"], body["version"]) == (state, version + 1), (who, action, body["status"])
    return version + 1


async def new_case(w, who: str = "author", *, in_review: bool = True, project=None) -> tuple[str, int]:
    """A case ``who`` wrote, waiting for a reviewer unless ``in_review`` is false. Returns (id, version)."""
    made = await w.client.post(
        CASES, json={"project_id": str(project or w.P), "title": f"Pay with a card {uuid.uuid4().hex[:8]}"},
        headers=w.headers[who],
    )
    assert made.status_code == 201, made.text
    case = made.json()
    assert (case["status"], case["version"], case["author_id"]) == ("draft", 1, str(w.users[who]))
    if not in_review:
        return case["id"], 1
    return case["id"], await moved(w, who, case["id"], "request_review", 1, "review_requested")


async def stored(w, case_id: str) -> dict:
    """What PostgreSQL holds for one case: its state, its claimant, its review rows, its version count."""
    async with w.sessions() as db:
        case = (await db.execute(text(
            "SELECT status, version, reviewer_id FROM managed_test_cases WHERE id = :id"
        ), {"id": case_id})).one()
        reviews = (await db.execute(text(
            "SELECT status, reviewer_id FROM test_case_reviews WHERE test_case_id = :id ORDER BY created_at, id"
        ), {"id": case_id})).all()
        versions = (await db.execute(text(
            "SELECT count(*) FROM test_case_versions WHERE test_case_id = :id"
        ), {"id": case_id})).scalar_one()
    return {
        "status": case[0], "version": case[1], "claimant": case[2],
        "reviews": [(row[0], row[1]) for row in reviews], "versions": versions,
    }


async def offered(w, who: str, case_id: str) -> set[str]:
    """Every action the API tells ``who`` they may take on the case now, by either of its two answers."""
    answer = await w.client.get(f"{CASES}/{case_id}/allowed-transitions", headers=w.headers[who])
    assert answer.status_code == 200, (who, answer.status_code, answer.text)
    by_the_transitions = {row["action"] for row in answer.json() if row["allowed"]}
    # The case's own answer lists what its page shows as buttons.
    case = await w.client.get(f"{CASES}/{case_id}", headers=w.headers[who])
    assert case.status_code == 200, (who, case.status_code, case.text)
    return by_the_transitions | set(case.json()["allowed_actions"])


async def refused(w, who: str, case_id: str, action: str, version: int, detail: str, **more) -> None:
    """``who`` is refused ``action`` with ``detail``, is not offered it, and storage is unchanged."""
    before = await stored(w, case_id)
    was_offered = action in await offered(w, who, case_id)
    answer = await act(w, who, case_id, action, version, **more)
    assert answer.status_code == 403, (who, action, answer.status_code, answer.text)
    assert answer.json()["detail"] == detail, (who, action, answer.json())
    assert await stored(w, case_id) == before, (who, action)
    assert not was_offered, (who, action, "refused, but offered")


async def test_a_reviewer_of_the_project_claims_and_approves(world):
    w = world
    case, version = await new_case(w)
    assert "claim_review" in await offered(w, "engineer", case)

    version = await moved(w, "engineer", case, "claim_review", version, "under_review")
    assert (await stored(w, case))["claimant"] == w.users["engineer"]
    assert "approve" in await offered(w, "engineer", case)
    await moved(w, "engineer", case, "approve", version, "approved", notes="Reads well")

    after = await stored(w, case)
    assert (after["status"], after["version"]) == ("approved", 4)
    assert after["reviews"] == [("approved", w.users["engineer"])]


async def test_a_lead_of_the_instance_who_is_not_a_member_is_refused_before_the_lifecycle(world):
    w = world
    case, version = await new_case(w)
    before = await stored(w, case)

    for method, path, body in (
        ("POST", f"{CASES}/{case}/transition", {"action": "claim_review", "expected_version": version}),
        ("GET", f"{CASES}/{case}/allowed-transitions", None),
        ("GET", f"{CASES}/{case}", None),
        ("GET", f"{CASES}/{case}/history", None),
    ):
        answer = await w.client.request(method, path, json=body, headers=w.headers["outsider"])
        assert answer.status_code == 403, (method, path, answer.status_code, answer.text)
        assert answer.json()["detail"] == "You do not have access to this project", (method, path)

    assert await stored(w, case) == before


async def test_an_administrator_of_the_instance_reviews_without_being_a_member(world):
    w = world
    case, version = await new_case(w)

    version = await moved(w, "admin", case, "claim_review", version, "under_review")
    await moved(w, "admin", case, "approve", version, "approved")

    assert (await stored(w, case))["reviews"] == [("approved", w.users["admin"])]


@pytest.mark.parametrize("who", LOWER_ROLE_DECIDES)
async def test_the_lower_of_the_two_roles_decides_who_claims_a_review(world, who):
    w = world
    case, version = await new_case(w)

    await refused(w, who, case, "claim_review", version, REVIEW_REFUSAL)

    # The case is still there for a reviewer of the project.
    await moved(w, "engineer", case, "claim_review", version, "under_review")


@pytest.mark.parametrize("who", LOWER_ROLE_DECIDES)
async def test_the_lower_of_the_two_roles_decides_who_takes_a_review_over(world, who):
    w = world
    # Another person's request: only its author or a lead may withdraw it.
    waiting, waiting_version = await new_case(w)
    await refused(
        w, who, waiting, "withdraw_review", waiting_version, "Only the author or a lead may withdraw this review",
    )
    # Another person's claim: only the claimant or a lead may release it, and only the claimant decides.
    claimed, version = await new_case(w)
    version = await moved(w, "engineer", claimed, "claim_review", version, "under_review")
    await refused(w, who, claimed, "unclaim", version, "Only the current claimant or a lead may unclaim")

    # A lead of the project does both.
    await moved(w, "lead", waiting, "withdraw_review", waiting_version, "draft")
    await moved(w, "lead", claimed, "unclaim", version, "review_requested")


@pytest.mark.parametrize("who", LOWER_ROLE_DECIDES)
async def test_the_lower_of_the_two_roles_decides_who_retires_a_case(world, who):
    w = world
    case, version = await new_case(w, in_review=False)

    await refused(w, who, case, "deprecate", version, RETIRE_REFUSAL, reason="No longer a requirement")

    version = await moved(w, "lead", case, "deprecate", version, "deprecated", reason="No longer a requirement")
    await refused(w, who, case, "archive", version, RETIRE_REFUSAL, reason="Kept for the record")
    await refused(w, who, case, "reinstate", version, RETIRE_REFUSAL, reason="Needed again")


@pytest.mark.parametrize("who", LOWER_ROLE_DECIDES)
async def test_the_lower_of_the_two_roles_decides_who_approves_their_own_case(world, who):
    w = world
    case, version = await new_case(w, who)

    before = await stored(w, case)
    was_offered = "approve" in await offered(w, who, case)
    answer = await act(w, who, case, "approve", version, reason="I wrote it and I vouch for it")
    # Not a move the table allows for this person: only a lead of the project may approve their own case.
    assert answer.status_code == 409, (who, answer.status_code, answer.text[:300])
    assert "approve" not in answer.json()["detail"]["allowed_actions"]
    assert await stored(w, case) == before
    assert not was_offered, (who, "refused, but offered")

    # A lead of the project may, with a reason, and the approval is recorded as theirs.
    own, own_version = await new_case(w, "lead")
    await moved(w, "lead", own, "approve", own_version, "approved", reason="Reviewed against the requirement")
    assert (await stored(w, own))["reviews"] == [("approved", w.users["lead"])]


async def test_a_claimant_removed_from_the_project_cannot_decide_and_a_lead_releases_the_claim(world):
    w = world
    case, version = await new_case(w)
    version = await moved(w, "second_engineer", case, "claim_review", version, "under_review")
    leaver = w.users["second_engineer"]

    removed = await w.client.delete(f"/api/v1/projects/{w.P}/members/{leaver}", headers=w.headers["admin"])
    assert removed.status_code == 204, removed.text

    before = await stored(w, case)
    assert (before["status"], before["claimant"], before["reviews"]) == (
        "under_review", leaver, [("in_progress", leaver)],
    )
    for action in ("approve", "reject", "request_changes", "unclaim"):
        answer = await act(w, "second_engineer", case, action, version, notes="Decided after leaving")
        assert answer.status_code == 403, (action, answer.status_code, answer.text)
        assert answer.json()["detail"] == "You do not have access to this project", action
    # The claim is not lost and not decided: it is still the removed person's.
    assert await stored(w, case) == before
    # Another reviewer cannot decide someone else's claim, and cannot take it.
    await refused(w, "engineer", case, "approve", version, "Only the current claimant may decide")
    await refused(w, "engineer", case, "unclaim", version, "Only the current claimant or a lead may unclaim")

    version = await moved(w, "lead", case, "unclaim", version, "review_requested")
    version = await moved(w, "engineer", case, "claim_review", version, "under_review")
    await moved(w, "engineer", case, "approve", version, "approved")

    after = await stored(w, case)
    # An approved case has no claimant; the review row says who decided.
    assert (after["status"], after["claimant"]) == ("approved", None), after
    assert after["reviews"][-1] == ("approved", w.users["engineer"])


async def test_an_engineer_of_the_instance_who_leads_the_project_reviews_and_cannot_retire_or_take_over(world):
    """The project role does not replace the instance role: the lower one decides in both directions."""
    w = world
    who = "engineer_lead_here"
    case, version = await new_case(w)
    version = await moved(w, who, case, "claim_review", version, "under_review")
    await moved(w, who, case, "approve", version, "approved", notes="Reads well")

    waiting, waiting_version = await new_case(w)
    await refused(
        w, who, waiting, "withdraw_review", waiting_version, "Only the author or a lead may withdraw this review",
    )
    claimed, claimed_version = await new_case(w)
    claimed_version = await moved(w, "engineer", claimed, "claim_review", claimed_version, "under_review")
    await refused(w, who, claimed, "unclaim", claimed_version, "Only the current claimant or a lead may unclaim")
    draft, draft_version = await new_case(w, in_review=False)
    await refused(w, who, draft, "deprecate", draft_version, RETIRE_REFUSAL, reason="No longer a requirement")


async def test_the_role_that_decides_is_the_one_in_the_case_s_own_project(world):
    w = world
    who = "lead_tester_here"  # a QA lead of the instance: a TESTER in the first project, a QA lead in the second
    here, here_version = await new_case(w)
    there, there_version = await new_case(w, project=w.P2)

    await refused(w, who, here, "claim_review", here_version, REVIEW_REFUSAL)
    there_version = await moved(w, who, there, "claim_review", there_version, "under_review")
    there_version = await moved(w, who, there, "approve", there_version, "approved", notes="Reads well")
    await moved(w, who, there, "deprecate", there_version, "deprecated", reason="No longer a requirement")
    # Having reviewed and retired in the second project changes nothing in the first.
    await refused(w, who, here, "claim_review", here_version, REVIEW_REFUSAL)
    draft, draft_version = await new_case(w, in_review=False)
    await refused(w, who, draft, "deprecate", draft_version, RETIRE_REFUSAL, reason="No longer a requirement")

    # A lead of the first project alone is outside the second.
    answer = await act(w, "lead", there, "reinstate", there_version + 1, reason="Needed again")
    assert (answer.status_code, answer.json()["detail"]) == (403, "You do not have access to this project")
    assert (await stored(w, there))["status"] == "deprecated"


async def test_a_lead_whose_project_role_is_lowered_is_refused_on_the_next_request(world):
    w = world
    who = "second_lead"
    member = f"/api/v1/projects/{w.P}/members/{w.users[who]}"
    first, first_version = await new_case(w, in_review=False)
    await moved(w, who, first, "deprecate", first_version, "deprecated", reason="No longer a requirement")

    lowered = await w.client.patch(member, json={"role": "TESTER"}, headers=w.headers["admin"])
    assert lowered.status_code == 200, lowered.text
    assert lowered.json()["role"] == "TESTER"

    draft, draft_version = await new_case(w, in_review=False)
    waiting, waiting_version = await new_case(w)
    await refused(w, who, draft, "deprecate", draft_version, RETIRE_REFUSAL, reason="No longer a requirement")
    await refused(w, who, waiting, "claim_review", waiting_version, REVIEW_REFUSAL)
    await refused(w, who, first, "reinstate", first_version + 1, RETIRE_REFUSAL, reason="Needed again")

    restored = await w.client.patch(member, json={"role": "QA_LEAD"}, headers=w.headers["admin"])
    assert restored.status_code == 200, restored.text
    await moved(w, who, draft, "deprecate", draft_version, "deprecated", reason="No longer a requirement")
    waiting_version = await moved(w, who, waiting, "claim_review", waiting_version, "under_review")
    await moved(w, who, waiting, "approve", waiting_version, "approved")


async def test_a_lead_of_the_instance_who_only_views_the_project_is_offered_nothing_and_told_why(world):
    w = world
    who = "lead_viewer_here"
    case, version = await new_case(w)
    before = await stored(w, case)

    answer = await w.client.get(f"{CASES}/{case}/allowed-transitions", headers=w.headers[who])
    assert answer.status_code == 200, answer.text
    rows = answer.json()
    assert rows and [row["action"] for row in rows if row["allowed"]] == []
    assert {row["blocked_reason"] for row in rows} == {"Viewers cannot change test cases"}
    assert await offered(w, who, case) == set()

    refusal = await act(w, who, case, "claim_review", version)
    assert refusal.status_code == 403, (refusal.status_code, refusal.text)
    # The route's own minimum in the project answers the write, before the lifecycle is asked.
    assert refusal.json()["detail"].startswith("This needs the Tester role or higher in this project."), refusal.json()
    assert await stored(w, case) == before
