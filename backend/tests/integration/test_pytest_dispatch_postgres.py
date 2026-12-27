"""A real API request and a separate PostgreSQL worker, with fake external systems."""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import delete, select, update

from app.core.config import settings
from app.models.postgres import (
    AgentRun,
    ProjectActivityEvent,
    ChangeSnapshot,
    GeneratedTestJob as Job,
    ManagedTestCase as Case,
    TestCaseAuditLog as Audit,
    User,
)
from app.routers.generated_test_files import router
from app.services import pytest_dispatch as jobs
from app.worker import pytest_jobs as worker
from tests.integration.pr_draft_world import world as world
from tests.services.test_pr_draft_model import configured as configured, wrap
from tests.integration.test_pr_draft_generation_postgres import generating as generating
from tests.integration.test_pr_draft_material_postgres import ready as ready
from tests.integration.test_pr_draft_persistence_postgres import (
    disable_score as disable_score,
)
from tests.integration.test_pr_draft_review_postgres import reviewed as reviewed
from tests.integration.test_pytest_author_postgres import accepted as accepted, output

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.parametrize("generating", [2], indirect=True),
]


@pytest.fixture
async def site(accepted, configured, monkeypatch):
    w = accepted
    w.app.include_router(router, prefix="/api/v1/test-management")
    w.actor = w.lead
    w.api = f"/api/v1/test-management/cases/{w.cid}/generated-tests"
    w.job = w.api + "/job"
    monkeypatch.setattr(settings, "PYTEST_SANDBOX_RUNTIME", "docker")
    monkeypatch.setattr(settings, "PYTEST_SANDBOX_IMAGE", "sha256:" + "b" * 64)
    configured.update(provider="ollama", model="local")
    w.model = wrap(configured)
    w.model.ainvoke.return_value = SimpleNamespace(
        content=output().model_dump_json(),
        usage_metadata={"input_tokens": 1024, "output_tokens": 60},
    )
    w.reader = AsyncMock()
    w.reader.python_tree.return_value = {
        "cart.py": w.source.files[0].content,
        "tests/test_other.py": "def test_other(): pass",
    }
    w.reader.read.return_value = w.source
    monkeypatch.setattr(
        worker.github_change_source, "for_project", AsyncMock(return_value=w.reader)
    )
    w.runtime = AsyncMock()
    w.runtime.run.side_effect = (["passed"] * 7 + ["failed", "passed"]) * 2
    monkeypatch.setattr(worker, "runner", lambda plan: w.runtime)
    return w


async def status(w):
    result = await w.client.get(w.job)
    assert result.status_code == 200, result.text
    assert result.headers["cache-control"] == "no-store"
    return result.json()


async def enqueue(w, **fields):
    data = {"action": "generate", "token": (await status(w))["token"], **fields}
    response = await w.client.post(w.job, json=data)
    assert response.status_code == 202, response.text
    assert response.json()["state"] == "queued"
    return data


async def test_one_claim_no_replay_and_manual_edit_never_calls_author(site):
    w = site
    assert (await status(w))["fork"]
    payload = await enqueue(w)
    async with w.sessions() as db:
        first_job = await db.scalar(select(Job.id).filter_by(case_id=w.cid))
        assert first_job
    assert (await status(w))["token"] is None
    results = await asyncio.gather(
        worker.run_one(w.sessions), worker.run_one(w.sessions)
    )
    assert sorted(results) == ["idle", "ready"]
    assert (await w.client.post(w.job, json=payload)).status_code == 409
    assert (await status(w))["state"] == "ready"
    (file,) = (await w.client.get(w.api)).json()
    assert file["state"] == "ready"
    reply = await w.client.post(
        w.api + "/" + file["id"] + "/review",
        json={
            "action": "edit",
            "revision": file["revision"],
            "content": file["content"] + "# revised\n",
        },
    )
    assert reply.status_code == 200, reply.text
    edit = reply.json()
    fields = {"action": "recheck", "file_id": edit["id"], "revision": edit["revision"]}
    for change in [
        {"revision": 2},
        {"file_id": str(uuid4())},
        {"started_by": str(w.lead.id)},
    ]:
        response = await w.client.post(
            w.job, json={"token": (await status(w))["token"], **fields, **change}
        )
        assert response.status_code in (404, 409, 422)
    await enqueue(w, **fields)
    assert await worker.run_one(w.sessions) == "ready"
    assert (await w.client.get(w.api)).json()[0]["state"] == "ready"
    w.model.ainvoke.assert_awaited_once()
    async with w.sessions() as db:
        audit = (
            await db.scalars(
                select(AgentRun).filter_by(
                    project_id=w.pid, agent_id="pr_pytest_author"
                )
            )
        ).all()
        assert sorted(x.usage_status for x in audit) == ["no_calls", "reported"]
        assert sum(x.tokens for x in audit) == 1084
        events = await db.scalars(
            select(ProjectActivityEvent).filter_by(
                project_id=w.pid, event_type="test_case.generated_test_requested"
            )
        )
        assert sorted(event.context["action"] for event in events) == [
            "generate",
            "recheck",
        ]
        # Polling, replay and invalid revisions produce no audit rows. A recheck
        # replaces the job, but the first request must still be attributable.
        current_job = await db.scalar(select(Job.id).filter_by(case_id=w.cid))
        assert current_job and current_job != first_job
        entries = (
            await db.scalars(
                select(Audit).filter_by(
                    entity_type="test_case",
                    entity_id=w.cid,
                    action="generated_test_requested",
                )
            )
        ).all()
        assert len(entries) == 2
        assert all(
            row.project_id == w.pid and row.actor_id == w.lead.id for row in entries
        )
        version = await db.scalar(select(Case.version).filter_by(id=w.cid))
        assert {row.new_values["action"]: row.new_values for row in entries} == {
            "generate": {
                "action": "generate",
                "job_id": str(first_job),
                "case_version": version,
                "file_id": None,
                "revision": None,
            },
            "recheck": {
                "action": "recheck",
                "job_id": str(current_job),
                "case_version": version,
                "file_id": edit["id"],
                "revision": edit["revision"],
            },
        }


@pytest.mark.parametrize(
    "drift", ["actor", "image", "case", "fork", "commit", "expired", "removed"]
)
async def test_stale_request_stops_before_model_and_sandbox(site, monkeypatch, drift):
    w = site
    await enqueue(w)
    async with w.sessions.begin() as db:
        if drift == "actor":
            await db.execute(
                update(User).filter_by(id=w.lead.id).values(is_active=False)
            )
        elif drift == "image":
            monkeypatch.setattr(settings, "PYTEST_SANDBOX_IMAGE", "sha256:" + "f" * 64)
        elif drift == "case":
            await db.execute(
                update(Case).filter_by(id=w.cid).values(version=Case.version + 1)
            )
        elif drift == "fork":
            await db.execute(
                update(ChangeSnapshot).filter_by(id=w.snapshot).values(is_fork=False)
            )
        elif drift == "commit":
            w.reader.read.return_value = w.source.model_copy(
                update={
                    "change": w.source.change.model_copy(update={"head_sha": "4" * 40})
                }
            )
        elif drift == "expired":
            await db.execute(
                update(Job)
                .filter_by(case_id=w.cid)
                .values(updated_at=datetime.now(UTC) - timedelta(hours=1))
            )
        else:
            await db.execute(delete(ChangeSnapshot).filter_by(id=w.snapshot))
    assert await worker.run_one(w.sessions) == (
        "idle" if drift in ("expired", "removed") else "failed"
    )
    if drift == "expired":
        assert (await status(w))["state"] == "expired"
    w.model.ainvoke.assert_not_awaited()
    w.runtime.run.assert_not_awaited()


async def test_only_authorized_human_can_start_and_interrupted_jobs_expire(
    site, monkeypatch
):
    w = site
    token = (await status(w))["token"]
    for w.actor in (w.limited, w.tester):
        assert (
            await w.client.post(w.job, json={"action": "generate", "token": token})
        ).status_code == 403
    w.actor = w.lead
    await enqueue(w)
    job = await jobs.claim(w.sessions)
    assert job
    async with w.sessions.begin() as db:
        await db.execute(
            update(Job)
            .filter_by(id=job)
            .values(updated_at=datetime.now(UTC) - timedelta(hours=1))
        )
    assert await worker.run_one(w.sessions) == "idle"
    assert (await status(w))["state"] == "expired"
    w.model.ainvoke.assert_not_awaited()
    from app.services.pr_draft_measures import measure

    async with w.sessions() as db:
        usage = await measure(db, w.pid, 30)
        assert usage.cost_usd is None and usage.cost_basis == "unknown"
    monkeypatch.setattr(settings, "PYTEST_SANDBOX_RUNTIME", "")
    assert (await status(w))["state"] == "disabled"
    assert (
        await w.client.post(w.job, json={"action": "generate", "token": token})
    ).status_code == 409
