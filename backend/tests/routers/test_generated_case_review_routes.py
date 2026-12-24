"""Reviewing generated test cases: the batch, accepting and rejecting its cases, and the lists that need a person."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models.postgres import (
    FeatureFlag,
    GenerationBatch,
    GenerationCaseSource,
    KnowledgeChunk,
    KnowledgeSource,
    ManagedTestCase,
    RequirementCoverage,
    TestCaseAuditLog,
    TestCaseReview,
    TestCaseVersion,
    UserRole,
)
from tests.routers.deployed_app import deployed_app
from tests.routers.router_app import auth, database, make_project, make_user, save

API = "/api/v1/test-management"
NOW = datetime(2026, 11, 3, 9, tzinfo=timezone.utc)


@pytest.fixture
async def sessions():
    async with database(
            FeatureFlag, GenerationBatch, GenerationCaseSource, KnowledgeChunk, KnowledgeSource, ManagedTestCase,
            RequirementCoverage, TestCaseAuditLog, TestCaseReview, TestCaseVersion) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with deployed_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def project(sessions):
    return await make_project(sessions)


@pytest.fixture
async def other(sessions):
    return await make_project(sessions)


@pytest.fixture
async def engineer(sessions, project):
    return await make_user(sessions, UserRole.QA_ENGINEER, project)


@pytest.fixture
async def viewer(sessions, project):
    return await make_user(sessions, UserRole.VIEWER, project)


@pytest.fixture
async def outsider(sessions, other):
    return await make_user(sessions, UserRole.QA_LEAD, other)


async def _batch(sessions, project, **values):
    return await save(sessions, GenerationBatch(**{
        "id": uuid.uuid4(), "project_id": project.id, "generation_mode": "grounded", "status": "completed",
        "cases_generated": 2, "cases_accepted": 0, "cases_rejected": 0, **values}))


async def _case(sessions, project, batch=None, **values):
    return await save(sessions, ManagedTestCase(**{
        "id": uuid.uuid4(), "project_id": project.id, "title": "Pay with a card", "description": "As generated",
        "status": "draft", "version": 1, "ai_generated": True,
        "generation_batch_id": batch.id if batch is not None else None, **values}))


async def _reload(sessions, row):
    async with sessions() as db:
        return await db.get(type(row), row.id)


async def _actions(sessions, case):
    """What the audit trail says was done to ``case``."""
    async with sessions() as db:
        found = await db.execute(select(TestCaseAuditLog.action).where(TestCaseAuditLog.entity_id == case.id))
        return set(found.scalars())


# ── the batch ────────────────────────────────────────────────────────────────


async def test_members_read_a_batch_with_the_requirements_it_covers_and_how_it_was_received(
        client, sessions, project, viewer, outsider):
    batch = await _batch(sessions, project, cases_generated=4, cases_accepted=1, cases_rejected=2, coverage_score=50)
    earlier = await _batch(sessions, project)
    cited, _uncited = await _case(sessions, project, batch), await _case(sessions, project, batch)
    await save(
        sessions,
        *[GenerationCaseSource(
            id=uuid.uuid4(), batch_id=batch.id, case_id=cited.id, source_id=uuid.uuid4(), chunk_vector_id=f"v{n}")
          for n in range(2)],
        RequirementCoverage(id=uuid.uuid4(), batch_id=batch.id, project_id=project.id, requirement_id="REQ-1",
                            coverage_status="covered", covered_by_case_ids=[str(cited.id)]),
        RequirementCoverage(id=uuid.uuid4(), batch_id=batch.id, project_id=project.id, requirement_id="REQ-2",
                            coverage_status="uncovered"),
        RequirementCoverage(id=uuid.uuid4(), batch_id=earlier.id, project_id=project.id, requirement_id="REQ-9",
                            coverage_status="covered"))
    paths = [f"{API}/batches/{batch.id}{part}" for part in ("", "/coverage", "/eval")]

    read, coverage, quality = [(await client.get(path, headers=auth(viewer))).json() for path in paths]

    assert (read["id"], read["cases_generated"], read["cases_accepted"], read["coverage_score"]) == (
        str(batch.id), 4, 1, 50)
    assert {row["requirement_id"]: (row["coverage_status"], row["covered_by_case_ids"]) for row in coverage} == {
        "REQ-1": ("covered", [str(cited.id)]), "REQ-2": ("uncovered", None)}
    assert (quality["acceptance_rate"], quality["citation_presence_rate"], quality["coverage_score"]) == (25.0, 25.0, 50)
    assert [(await client.get(path, headers=auth(outsider))).status_code for path in paths] == [403] * 3
    assert (await client.get(f"{API}/batches/{uuid.uuid4()}", headers=auth(viewer))).status_code == 404


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=(
    "BUG: the batch check lets an administrator through unseen, and run_eval_for_batch answers an unknown batch with "
    "200 and {'error': 'Batch not found'}"))
async def test_a_batch_nobody_has_is_not_found(client, sessions):
    administrator = await make_user(sessions, UserRole.ADMIN)
    assert (await client.get(f"{API}/batches/{uuid.uuid4()}/eval", headers=auth(administrator))).status_code == 404


# ── accepting ────────────────────────────────────────────────────────────────


async def test_an_accepted_case_stays_a_draft_and_is_counted_once(client, sessions, project, engineer):
    batch = await _batch(sessions, project)
    case = await _case(sessions, project, batch)
    path = f"{API}/batches/{batch.id}/cases/{case.id}/accept"

    accepted = await client.post(path, json={"edits": {"title": "Pay with a saved card"}}, headers=auth(engineer))
    again = await client.post(path, json={"edits": {"title": "Changed my mind"}}, headers=auth(engineer))

    assert (accepted.status_code, accepted.json()) == (
        200, {"id": str(case.id), "title": "Pay with a saved card", "status": "draft"})
    assert again.status_code == 409 and again.json()["detail"]["disposition"] == "accepted"
    stored = await _reload(sessions, case)
    assert (stored.title, stored.description, stored.status, stored.version) == (
        "Pay with a saved card", "As generated", "draft", 2)
    assert (await _reload(sessions, batch)).cases_accepted == 1
    async with sessions() as db:
        (version,) = (await db.execute(select(TestCaseVersion))).scalars().all()
    assert (version.version, version.title, version.changed_fields) == (2, "Pay with a saved card", ["title"])


async def test_several_cases_are_accepted_together_or_not_at_all(client, sessions, project, engineer):
    batch = await _batch(sessions, project)
    first, second, rejected = [await _case(sessions, project, batch) for _ in range(3)]
    foreign = await _case(sessions, project, await _batch(sessions, project))
    gone = await client.post(
        f"{API}/batches/{batch.id}/cases/{rejected.id}/reject", json={}, headers=auth(engineer))
    assert gone.status_code == 204
    path = f"{API}/batches/{batch.id}/accept"

    for unfit, status in ((rejected, 409), (foreign, 404)):
        refused = await client.post(
            path, json={"case_ids": [str(first.id), str(unfit.id)]}, headers=auth(engineer))
        assert refused.status_code == status
        assert await _actions(sessions, first) == set() and (await _reload(sessions, batch)).cases_accepted == 0

    accepted = await client.post(path, headers=auth(engineer), json={
        "case_ids": [str(first.id), str(second.id), str(first.id)],
        "edits": {str(second.id): {"priority": "critical"}}})

    assert (accepted.status_code, [case["id"] for case in accepted.json()]) == (200, [str(first.id), str(second.id)])
    assert (await _reload(sessions, batch)).cases_accepted == 2
    assert [(await _reload(sessions, case)).priority for case in (first, second)] == ["medium", "critical"]


async def test_a_case_the_evidence_does_not_support_is_not_accepted(client, sessions, project, engineer):
    await save(sessions, FeatureFlag(
        id=uuid.uuid4(), key="rag_faithfulness_gate", enabled_global=True, rollout_percent=100))
    batch = await _batch(sessions, project)
    doubtful = await _case(sessions, project, batch, faithfulness_score=0.2, faithfulness_evaluator="rules")
    supported = await _case(sessions, project, batch, faithfulness_score=0.9, faithfulness_evaluator="rules")

    refused, accepted = [
        await client.post(f"{API}/batches/{batch.id}/cases/{case.id}/accept",
                          json={"edits": {"title": "Edited"}}, headers=auth(engineer))
        for case in (doubtful, supported)]

    assert refused.status_code == 409
    assert (refused.json()["detail"]["error"], refused.json()["detail"]["score"]) == ("faithfulness_below_threshold", 0.2)
    assert accepted.status_code == 200
    assert [(await _reload(sessions, case)).title for case in (doubtful, supported)] == ["Pay with a card", "Edited"]
    assert (await _reload(sessions, batch)).cases_accepted == 1


@pytest.mark.xfail(
    strict=True, raises=IntegrityError,
    reason="BUG: accepting a generated case with `title: null` is a 500 (the column is not nullable), not a 422")
async def test_an_edit_that_empties_the_title_is_refused(client, sessions, project, engineer):
    batch = await _batch(sessions, project)
    case = await _case(sessions, project, batch)

    answer = await client.post(
        f"{API}/batches/{batch.id}/cases/{case.id}/accept", json={"edits": {"title": None}}, headers=auth(engineer))

    assert answer.status_code == 422


# ── rejecting ────────────────────────────────────────────────────────────────


async def test_a_rejected_case_keeps_the_reason_and_cannot_be_accepted_afterwards(
        client, sessions, project, engineer):
    batch = await _batch(sessions, project)
    case = await _case(sessions, project, batch)
    path = f"{API}/batches/{batch.id}/cases/{case.id}"

    rejected = await client.post(f"{path}/reject", json={"reason": " Out of scope "}, headers=auth(engineer))
    accepted = await client.post(f"{path}/accept", json={}, headers=auth(engineer))

    assert (rejected.status_code, rejected.content) == (204, b"")
    assert accepted.status_code == 409 and accepted.json()["detail"]["disposition"] == "rejected"
    stored = await _reload(sessions, case)
    assert (stored.status, stored.description) == ("rejected", "[Rejected: Out of scope]\n\nAs generated")
    counted = await _reload(sessions, batch)
    assert (counted.cases_accepted, counted.cases_rejected) == (0, 1)


@pytest.mark.parametrize("action, body", [
    ("cases/{case}/accept", {}), ("cases/{case}/reject", {"reason": "no"}), ("accept", {"case_ids": ["{case}"]})])
async def test_only_an_engineer_of_the_project_decides_about_a_generated_case(
        client, sessions, project, viewer, outsider, action, body):
    batch = await _batch(sessions, project)
    case = await _case(sessions, project, batch)
    path = f"{API}/batches/{batch.id}/{action.format(case=case.id)}"
    if "case_ids" in body:
        body = {"case_ids": [str(case.id)]}

    for person in (viewer, outsider):
        assert (await client.post(path, json=body, headers=auth(person))).status_code == 403

    stored, counted = await _reload(sessions, case), await _reload(sessions, batch)
    assert (stored.status, stored.version, stored.description) == ("draft", 1, "As generated")
    assert (counted.cases_accepted, counted.cases_rejected) == (0, 0)


# ── the lists that need a person ─────────────────────────────────────────────


async def test_cases_held_back_for_review_are_listed_least_supported_first(
        client, sessions, project, other, viewer, outsider):
    batch = await _batch(sessions, project)
    better = await _case(
        sessions, project, batch, faithfulness_score=0.6, needs_review_reason="0.60 < 0.70",
        faithfulness_evaluator="rules", faithfulness_evaluated_at=NOW)
    worse = await _case(sessions, project, faithfulness_score=0.1, needs_review_reason="0.10 < 0.70")
    await _case(sessions, project, faithfulness_score=0.9)
    await _case(sessions, other, faithfulness_score=0.0, needs_review_reason="another project's")

    async def listed(person, **params):
        return await client.get(
            f"{API}/cases/needs-review", params={"project_id": str(project.id), **params}, headers=auth(person))

    rows = (await listed(viewer)).json()

    assert [row["id"] for row in rows] == [str(worse.id), str(better.id)]
    assert rows[0]["generation_batch_id"] is rows[0]["faithfulness_evaluated_at"] is None
    assert (rows[1]["needs_review_reason"], rows[1]["faithfulness_evaluated_at"], rows[1]["generation_batch_id"]) == (
        "0.60 < 0.70", "2026-11-03T09:00:00+00:00", str(batch.id))
    assert [row["id"] for row in (await listed(viewer, limit=1)).json()] == [str(worse.id)]
    assert (await listed(outsider)).status_code == 403
    nowhere = await listed(viewer, project_id="")  # never every project's
    assert (nowhere.status_code, nowhere.json()["detail"]) == (400, "Invalid project ID")


async def test_a_case_whose_source_changed_is_listed_until_someone_has_checked_it(
        client, sessions, project, other, engineer, viewer, outsider):
    stale = {"is_stale": True, "stale_reason": "Source archived since generation"}
    old = await _case(sessions, project, title="Old", updated_at=NOW, **stale)
    new = await _case(sessions, project, title="New", updated_at=NOW + timedelta(hours=1), **stale)
    await _case(sessions, project)
    await _case(sessions, other, **stale)

    async def listed(**params):
        return (await client.get(
            f"{API}/cases/stale", params={"project_id": str(project.id), **params}, headers=auth(viewer))).json()

    async def dismiss(person, case=new):
        return (await client.post(f"{API}/cases/{case.id}/dismiss-stale", headers=auth(person))).status_code

    assert await listed(size=1) == {
        "items": [{"id": str(new.id), "title": "New", "stale_reason": "Source archived since generation"}],
        "total": 2, "page": 1, "size": 1}
    assert [item["title"] for item in (await listed(size=1, page=2))["items"]] == ["Old"]
    assert [await dismiss(viewer), await dismiss(outsider)] == [403, 403]
    assert (await listed())["total"] == 2

    assert await dismiss(engineer) == 204

    assert [item["id"] for item in (await listed())["items"]] == [str(old.id)]
    assert (await _reload(sessions, new)).stale_reason is None


async def test_the_status_counts_only_what_the_caller_may_see(
        client, sessions, project, other, viewer, outsider):
    await save(sessions, FeatureFlag(
        id=uuid.uuid4(), key="knowledge_rag", enabled_global=True, enabled_projects=[str(project.id)],
        rollout_percent=100))
    for n, (owner, archived) in enumerate(((project, False), (project, True), (other, False), (other, False))):
        await save(sessions, KnowledgeSource(
            id=uuid.uuid4(), project_id=owner.id, source_type="url", title="Spec", is_archived=archived,
            canonical_url=f"https://docs.example.com/{n}"))
    await _batch(sessions, project)
    await save(sessions, *[
        KnowledgeChunk(id=uuid.uuid4(), source_id=uuid.uuid4(), project_id=project.id, vector_id=f"v{n}",
                       chunk_index=n, is_active=n < 3) for n in range(4)])
    nobody = await make_user(sessions, UserRole.QA_LEAD)
    admin = await make_user(sessions, UserRole.ADMIN)

    async def status(person, project_id=None):
        params = {"project_id": str(project_id)} if project_id else None
        return await client.get(f"{API}/rag/status", params=params, headers=auth(person))

    counts = {}
    for name, person in (("viewer", viewer), ("nobody", nobody), ("admin", admin)):
        body = (await status(person)).json()
        counts[name] = (body["total_sources"], body["total_batches"], body["total_chunks"])
    assert counts == {"viewer": (1, 1, 3), "nobody": (0, 0, 0), "admin": (3, 1, 3)}
    assert (await status(viewer, project.id)).json()["enabled"] is True
    assert (await status(outsider, other.id)).json()["enabled"] is False
    assert (await status(outsider, project.id)).status_code == 403
