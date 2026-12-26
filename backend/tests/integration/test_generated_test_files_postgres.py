"""Review, identity and retention are exercised through the project and case guards."""

import asyncio
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, select, update

from app.models.postgres import (
    ChangeSnapshot,
    GeneratedTestFile as File,
    ManagedTestCase as Case,
    ProjectActivityEvent,
    TestCaseAuditLog as Audit,
    TestCaseVersion as Version,
)
from app.routers.generated_test_files import router
from app.services import generated_test_files as files, rag_review_service as reviews
from app.services.case_automation_identity import automation_fingerprint
from app.services.ingestion import make_test_fingerprint
from tests.integration.pr_draft_world import world as world
from tests.integration.test_pr_draft_generation_postgres import generating as generating
from tests.integration.test_pr_draft_material_postgres import ready as ready
from tests.integration.test_pr_draft_persistence_postgres import (
    disable_score as disable_score,
)
from tests.integration.test_pr_draft_review_postgres import reviewed as reviewed
from tests.services.test_generated_test_files import PATH, SRC

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.parametrize("generating", [2], indirect=True),
]
PASSED = files.CheckResults(
    discovery="passed",
    stability="passed",
    mutation="passed",
    added_value="passed",
    caught=["M1", "M2"],
    missed=["M3"],
    additional=["M1"],
)


@pytest.fixture
async def proposal(reviewed):
    w = reviewed
    w.app.include_router(router, prefix="/api/v1/test-management")
    w.actor = w.lead
    w.cid, w.second = w.saved.case_ids
    w.api = f"/api/v1/test-management/cases/{w.cid}/generated-tests"
    async with w.sessions.begin() as db:
        await reviews.accept_case(db, w.saved.batch_id, w.cid, None, w.lead)
        case = await db.get(Case, w.cid)
        snap = await db.get(ChangeSnapshot, w.snapshot)
        w.args = dict(
            case_version=case.version,
            head_sha=snap.head_sha,
            base_sha=snap.base_sha,
            path=PATH,
            content=SRC,
        )
        row = await files.propose(db, w.pid, w.cid, w.snapshot, **w.args)
        w.file_id, w.digest = row.id, row.digest
    w.action = f"{w.api}/{w.file_id}/review"
    return w


async def check(w, results=PASSED, revision=1, digest=None):
    async with w.sessions.begin() as db:
        await files.record_checks(
            db,
            w.pid,
            w.cid,
            w.file_id,
            revision=revision,
            digest=digest or w.digest,
            results=results,
            test_name="test_tax",
            class_name="tests.unit.test_tax",
        )


async def test_unreviewed_case_and_failed_checks_never_expose_code(proposal):
    w = proposal
    async with w.sessions.begin() as db:
        assert (
            await files.propose(db, w.pid, w.cid, w.snapshot, **w.args)
        ).id == w.file_id
        with pytest.raises(HTTPException):
            await files.propose(db, w.pid, w.second, w.snapshot, **w.args)
        with pytest.raises(HTTPException):
            await files.propose(db, w.other, w.cid, w.snapshot, **w.args)
    assert (await w.client.get(w.api)).json() == []
    await check(w, files.CheckResults(discovery="failed"))
    assert (await w.client.get(w.api)).json() == []
    assert (
        await w.client.post(w.action, json={"action": "accept", "revision": 2})
    ).status_code == 404
    async with w.sessions.begin() as db:
        await db.execute(delete(ChangeSnapshot).where(ChangeSnapshot.id == w.snapshot))
        assert not await db.get(File, w.file_id)


async def test_edit_requires_all_new_checks_then_accept_matches_runs_and_survives_expiry(
    proposal,
):
    w = proposal
    await check(w)
    response = await w.client.get(w.api)
    assert response.json()[0]["can_review"]
    assert response.headers["cache-control"] == "no-store"
    assert response.json()[0]["checks"] == PASSED.model_dump()
    edited = await w.client.post(
        w.action, json={"action": "edit", "revision": 2, "content": SRC + "# revised\n"}
    )
    assert edited.status_code == 200, edited.text
    assert (
        edited.json()["state"] == "pending"
        and edited.json()["checks"] == files.CheckResults().model_dump()
    )
    async with w.sessions() as db:
        row = await db.get(File, w.file_id)
        digest = row.digest
        assert (
            digest != w.digest and not row.checked_digest and not row.test_fingerprint
        )
    for rev in (2, 3):
        assert (
            await w.client.post(w.action, json={"action": "accept", "revision": rev})
        ).status_code == 409
    with pytest.raises(HTTPException):
        await check(w, revision=3)
    await check(w, revision=3, digest=digest)
    accepted = await w.client.post(w.action, json={"action": "accept", "revision": 4})
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["state"] == "accepted"
    async with w.sessions.begin() as db:
        case = await db.get(Case, w.cid)
        assert await automation_fingerprint(db, case) == make_test_fingerprint(
            "test_tax", "tests.unit.test_tax"
        )
        version = await db.scalar(
            select(Version).filter_by(test_case_id=case.id, version=case.version)
        )
        assert version.test_fingerprint == case.test_fingerprint
        assert "test_fingerprint" in version.changed_fields
        assert case.automation_status == "in_progress" and not case.is_automated
        assert case.version == w.args["case_version"] + 1
        await db.execute(delete(ChangeSnapshot).where(ChangeSnapshot.id == w.snapshot))
        events = (
            await db.scalars(
                select(ProjectActivityEvent).filter_by(
                    entity_id=str(w.cid), event_type="test_case.generated_file_reviewed"
                )
            )
        ).all()
        assert len(events) == 2
    assert (await w.client.get(w.api)).json()[0]["content"].endswith("# revised\n")
    async with w.sessions.begin() as db:
        await db.execute(delete(Case).where(Case.id == w.cid))
        assert not await db.get(File, w.file_id)


async def test_permissions_foreign_id_and_concurrent_reviews(proposal):
    w = proposal
    await check(w)
    body = {"action": "reject", "revision": 2}
    w.actor = w.tester
    assert not (await w.client.get(w.api)).json()[0]["can_review"]
    assert (await w.client.post(w.action, json=body)).status_code == 403
    w.actor = w.limited
    assert (await w.client.post(w.action, json=body)).status_code == 403
    w.actor = w.lead
    assert (
        await w.client.post(w.action.replace(str(w.cid), str(w.second)), json=body)
    ).status_code == 404
    assert (
        await w.client.post(w.action.replace(str(w.file_id), str(uuid4())), json=body)
    ).status_code == 404
    assert (
        await w.client.post(w.action, json=body | {"checks": {}})
    ).status_code == 422
    results = await asyncio.gather(
        *(w.client.post(w.action, json=body) for _ in range(2))
    )
    assert sorted(r.status_code for r in results) == [200, 409]
    assert (await w.client.get(w.api)).json()[0]["state"] == "rejected"


async def test_stale_or_existing_automation_cannot_be_overwritten(proposal):
    w = proposal
    await check(w)
    body = {"action": "accept", "revision": 2}
    async with w.sessions.begin() as db:
        await db.execute(
            update(Case).where(Case.id == w.cid).values(test_fingerprint="previous")
        )
    assert (await w.client.post(w.action, json=body)).status_code == 409
    async with w.sessions.begin() as db:
        await db.execute(
            update(Case)
            .where(Case.id == w.cid)
            .values(test_fingerprint=None, version=Case.version + 1)
        )
    assert (await w.client.post(w.action, json=body)).status_code == 409


async def test_preserve_existing_automation_and_fail_closed_on_corrupt_code(proposal):
    w = proposal
    await check(w)
    body = {"action": "accept", "revision": 2}
    async with w.sessions.begin() as db:
        await db.execute(update(Case).where(Case.id == w.cid).values(is_automated=True))
    assert (await w.client.post(w.action, json=body)).status_code == 409
    async with w.sessions.begin() as db:
        await db.execute(
            update(File)
            .where(File.id == w.file_id)
            .values(content="private@example.invalid")
        )
    assert (await w.client.get(w.api)).status_code == 409
    assert (await w.client.post(w.action, json=body)).status_code == 409


async def test_limit_files_per_case(proposal, monkeypatch):
    w = proposal
    monkeypatch.setattr(files, "MAX_FILES", 1)
    async with w.sessions.begin() as db:
        with pytest.raises(HTTPException, match="file limit"):
            await files.propose(
                db,
                w.pid,
                w.cid,
                w.snapshot,
                **(w.args | {"path": "tests/test_extra.py"}),
            )


async def test_fork_requires_project_maintainer_and_pinned_workspace(
    proposal, monkeypatch
):
    from unittest.mock import AsyncMock
    from app.services import pytest_workspace as work, change_snapshots

    w = proposal
    attempt = work.Attempt(w.pid, w.cid, w.file_id, 1)
    reader = AsyncMock()
    reader.python_tree.return_value = {"lib.py": "x=1"}
    reader.read.return_value = w.source
    source = AsyncMock(return_value=reader)
    monkeypatch.setattr(work, "_source", source)
    assert w.source.change.is_fork
    for actor in (None, w.tester, w.limited):
        with pytest.raises(HTTPException) as err:
            await work.prepare(w.sessions, attempt, started_by=actor)
        assert err.value.status_code == 403
    source.assert_not_awaited()
    job = await work.prepare(w.sessions, attempt, started_by=w.lead)
    assert job.target == PATH and job.content == SRC
    reader.python_tree.assert_awaited_once_with("acme/demo", w.args["head_sha"])
    reader.read.return_value = w.source.model_copy(
        update={"change": w.source.change.model_copy(update={"head_sha": "f" * 40})}
    )
    with pytest.raises(change_snapshots.StaleSnapshot):
        await work.prepare(w.sessions, attempt, started_by=w.lead, base=True)
    reader.python_tree.assert_awaited_with("acme/demo", w.args["base_sha"])


@pytest.mark.parametrize("second", ["passed", "failed", "repeated_failure"])
async def test_one_correction_then_recheck_before_review(proposal, monkeypatch, second):
    from unittest.mock import AsyncMock
    from app.services import (
        pytest_author as author,
        pytest_workspace as work,
        pytest_check_jobs,
    )

    w = proposal
    attempt = work.Attempt(w.pid, w.cid, w.file_id, 1)
    reader = AsyncMock()
    reader.python_tree.return_value = {
        "cart.py": w.source.files[0].content,
        "tests/test_other.py": "def test_other(): pass",
    }
    reader.read.return_value = w.source
    monkeypatch.setattr(work, "_source", AsyncMock(return_value=reader))
    correction = AsyncMock()
    correction.write.return_value = author.Proposal(
        files=[author.SourceFile(case="C1", path=PATH, content=SRC + "# revised\n")],
        notes="",
    )
    runner = AsyncMock()
    if second == "repeated_failure":
        runner.run.side_effect = ["passed"] + ["failed"] * 3 + ["not_checked"]
    else:
        runner.run.side_effect = ["passed"] * 9 + ["passed"] * 7 + ["failed", second]
    evidence = await pytest_check_jobs.evaluate_file(
        w.sessions, attempt, runner, started_by=w.lead, retry_author=correction
    )
    if second == "repeated_failure":
        assert evidence.repeated_failure
        correction.write.assert_not_awaited()
    else:
        correction.write.assert_awaited_once()
        handoff = correction.write.await_args.args[0]
        assert handoff.previous == SRC and handoff.reason == "mutation"
    rows = (await w.client.get(w.api)).json()
    assert evidence.checks.passed() == (second == "passed")
    if second == "passed":
        assert rows[0]["content"].endswith("# revised\n")
        assert rows[0]["state"] == "ready" and rows[0]["revision"] == 4
    elif second == "repeated_failure":
        assert rows[0]["state"] == "possible_bug"
        assert rows[0]["checks"]["bug"]["base_result"] == "not_checked"
    else:
        assert not rows


async def test_hidden_case_visibility_and_isolated_outcomes(proposal, monkeypatch):
    from app.routers.change_requests import router as changes
    from app.services import hidden_pr_cases, pr_draft_comment as comment
    from tests.integration.test_pr_draft_review_postgres import read
    from types import SimpleNamespace

    w = proposal
    w.app.include_router(changes)
    async with w.sessions() as db:
        snap = await db.get(ChangeSnapshot, w.snapshot)
        pr = snap.change_request_id
        case = await db.get(Case, w.cid)
        change = {"case_version": case.version, "previous": False, "hidden": True}
    url = f"/api/v1/projects/{w.pid}/pr-draft-cases/{w.cid}/visibility"
    status = f"/api/v1/projects/{w.pid}/change-requests/{pr}/status"
    w.actor = w.tester
    assert not (await read(w))["can_manage_visibility"]
    assert (await w.client.put(url, json=change)).status_code == 403
    w.actor = w.limited
    assert (await w.client.put(url, json=change)).status_code == 403
    w.actor = w.lead
    assert (await read(w))["can_manage_visibility"]
    assert (
        await w.client.put(url.replace(str(w.cid), str(w.second)), json=change)
    ).status_code == 409
    with monkeypatch.context() as patch:
        patch.setattr(hidden_pr_cases, "api_key_grant", lambda user: object())
        assert (await w.client.put(url, json=change)).status_code == 403
    assert (await w.client.put(url, json=change)).status_code == 204
    assert (await w.client.put(url, json=change)).status_code == 409
    assert next(row for row in (await read(w))["cases"] if row["id"] == str(w.cid))[
        "hidden_from_agents"
    ]
    pending = (await w.client.get(status)).json()
    assert pending["hidden_passed"] == pending["hidden_failed"] == 0
    await check(w)
    assert (await w.client.get(status)).json()["hidden_passed"] == 1
    assert (
        await w.client.post(w.action, json={"action": "accept", "revision": 2})
    ).status_code == 200
    result = (await w.client.get(status)).json()
    assert result["hidden_passed"] == 1 and result["hidden_failed"] == 0
    file = w.api + "/" + str(w.file_id)
    patch_result = await w.client.get(file + "/patch", params={"revision": 3})
    assert patch_result.status_code == 409 and SRC not in patch_result.text
    work = SimpleNamespace(project=w.pid, request=pr, number=11)
    async with w.sessions.begin() as db:
        summary = await comment._summary(db, work, "drafted")
        assert summary.accepted == 0
        rendered = comment.render(work, summary, "https://qa.example.org")
        assert (
            "Hidden tests · 1 passed · 0 failed" in rendered
            and case.title not in rendered
        )
        assert SRC not in rendered and PATH not in rendered
        assert await hidden_pr_cases.outcomes(db, w.other, w.snapshot) == (0, 0)
        live = await db.get(Case, w.cid)
        assert not live.test_fingerprint and not await automation_fingerprint(db, live)
        latest = live.version
        live.version += 1
        await db.flush()
        assert await hidden_pr_cases.outcomes(db, w.pid, w.snapshot) == (0, 0)
    show = {"previous": True, "hidden": False, "case_version": latest + 1}
    assert (await w.client.put(url, json=show)).status_code == 204
    async with w.sessions() as db:
        rows = (
            await db.scalars(
                select(ProjectActivityEvent).filter_by(
                    project_id=w.pid, event_type="test_case.agent_visibility_changed"
                )
            )
        ).all()
        assert len(rows) == 2 and all(
            case.title not in str(row.context) for row in rows
        )


async def test_only_accepted_revision_downloads_even_after_expiry(proposal):
    w = proposal
    url = w.api + "/" + str(w.file_id) + "/patch"

    async def patch(revision=3):
        return await w.client.get(url, params={"revision": revision})

    await check(w)
    assert (await patch(2)).status_code == 404
    assert (
        await w.client.post(w.action, json={"action": "accept", "revision": 2})
    ).status_code == 200
    assert (await patch(2)).status_code == 404
    async with w.sessions.begin() as db:
        await db.execute(delete(ChangeSnapshot).filter_by(id=w.snapshot))
    reply = await patch()
    assert reply.status_code == 200, reply.text
    assert reply.headers["cache-control"] == "no-store"
    assert reply.headers["x-content-type-options"] == "nosniff"
    assert reply.headers["content-disposition"].endswith(f'{w.file_id}.patch"')
    assert "--- /dev/null" in reply.text and f"+++ b/{PATH}" in reply.text
    assert (
        await w.client.get(
            url.replace(str(w.cid), str(w.second)), params={"revision": 3}
        )
    ).status_code == 404
    w.actor = w.limited
    assert (await patch()).status_code == 403
    w.actor = w.lead
    async with w.sessions.begin() as db:
        await db.execute(
            update(File).filter_by(id=w.file_id).values(content=SRC + "# changed")
        )
    assert (await patch()).status_code == 409


async def test_delivery_authority_binds_material_and_expires(proposal, monkeypatch):
    from app.core.config import settings
    from app.services import pytest_delivery_approval as approval
    from datetime import datetime, UTC, timedelta
    from uuid import UUID

    w = proposal
    await check(w)
    assert (
        await w.client.post(w.action, json={"action": "accept", "revision": 2})
    ).status_code == 200
    route = w.api + "/" + str(w.file_id) + "/delivery"

    async def preview():
        response = await w.client.get(route, params={"revision": 3})
        assert response.status_code == 200, response.text
        return response.json()

    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", True)
    assert "Offline" in (await preview())["message"]
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", False)
    assert "fork" in (await preview())["message"]
    async with w.sessions.begin() as db:
        await db.execute(
            update(ChangeSnapshot).filter_by(id=w.snapshot).values(is_fork=False)
        )
    data = await preview()
    assert data["paths"] == [PATH] and SRC not in str(data)
    payload = {"digest": data["digest"], "revision": 3}
    w.actor = w.limited
    assert (await w.client.post(route, json=payload)).status_code == 403
    w.actor = w.lead
    assert (
        await w.client.post(route, json=payload | {"digest": "b" * 64})
    ).status_code == 409
    response = await w.client.post(route, json=payload)
    assert response.status_code == 200, response.text
    identity = UUID(response.json()["approval_id"])
    async with w.sessions.begin() as db:
        # Only the approved POST is a decision. Previews, permission failures
        # and stale requests must leave the sealed trail untouched.
        (entry,) = (
            await db.scalars(
                select(Audit).filter_by(
                    entity_type="test_case",
                    entity_id=w.cid,
                    action="pytest_delivery_authorized",
                )
            )
        ).all()
        assert entry.project_id == w.pid and entry.actor_id == w.lead.id
        assert entry.new_values == {
            "file_id": str(w.file_id),
            "revision": 3,
            "digest": data["digest"],
            "count": 1,
        }
        assert (
            entry.details
            == "Authorized a draft pull request for the accepted test files."
        )
        bundle = await approval.approved(db, w.pid, identity)
        assert bundle.files[0].content == SRC and bundle.head == w.args["head_sha"]
        from app.services import hidden_pr_cases

        case = await db.get(Case, w.cid)
        with pytest.raises(HTTPException, match="delivery has started"):
            await hidden_pr_cases.set_visibility(
                db,
                w.pid,
                case.id,
                w.lead,
                hidden_pr_cases.Visibility(
                    case_version=case.version, previous=False, hidden=True
                ),
            )
        with pytest.raises(HTTPException):
            await approval.approved(db, w.other, identity)

    class Future(datetime):
        @classmethod
        def now(cls, tz=UTC):
            return datetime.now(tz) + timedelta(minutes=16)

    with monkeypatch.context() as ctx:
        ctx.setattr(approval, "datetime", Future)
        async with w.sessions.begin() as db:
            with pytest.raises(HTTPException):
                await approval.approved(db, w.pid, identity)
    async with w.sessions.begin() as db:
        await db.execute(
            update(Case).filter_by(id=w.cid).values(version=Case.version + 1)
        )
        with pytest.raises(HTTPException):
            await approval.approved(db, w.pid, identity)
