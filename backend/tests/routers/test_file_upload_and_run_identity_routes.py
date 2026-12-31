"""``/api/v1/ingest``: a CI job hands in its report.

A report that is refused is refused before anything is stored or queued. An accepted one is queued once, with what the
worker must know. A build that is sent again lands on the run it made the first time. A caller that goes away in the
middle gives back the upload slot it held.
"""
from __future__ import annotations

import asyncio
import json
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.core.security import hash_token
from app.db import storage
from app.models.postgres import ApiKey, FeatureFlag, ProjectMember, TestRun as RunRow, UserRole
from app.routers import ingest
from app.services import ingestion_backpressure, ingestion_rate_limit, upload_receipts
from app.worker import upload_dispatch
from app.worker import upload_receipts as boundary
from tests.routers.deployed_app import deployed_app
from tests.routers.router_app import auth, database, make_project, make_user, save

INGEST = "/api/v1/ingest"
JUNIT = b'<testsuite name="checkout"><testcase name="pays"/></testsuite>'
PLAYWRIGHT = json.dumps({"config": {}, "suites": []}).encode()


@pytest.fixture
async def sessions():
    async with database(RunRow, FeatureFlag) as maker:
        yield maker


@pytest.fixture
def world(monkeypatch, upload_receipt_store):
    """The object store and the queue replaced: what was stored, and what the worker was given."""
    world = SimpleNamespace(stored={}, queued=[], receipts=upload_receipt_store)

    async def _put(key, content, content_type):
        world.stored[key] = (content, content_type)

    async def _publish(_task, *, kwargs, task_id):
        world.queued.append(kwargs)

    monkeypatch.setattr(storage, "get_storage_provider", lambda: SimpleNamespace(put_object=_put))
    monkeypatch.setattr(upload_dispatch, "publish_upload", _publish)
    monkeypatch.setattr(ingestion_backpressure, "enforce_redis_memory_backpressure", AsyncMock())
    monkeypatch.setattr(ingestion_rate_limit, "enforce_ingest_rate_limit", AsyncMock())
    return world


@pytest.fixture
async def client(sessions, world, monkeypatch, fake_redis):
    free = ingest._PREPARATION_SLOTS._value
    async with deployed_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac
    assert ingest._PREPARATION_SLOTS._value == free  # every path gives its slot back


@pytest.fixture
async def project(sessions):
    return await make_project(sessions)


@pytest.fixture
async def engineer(sessions, project):
    return await make_user(sessions, UserRole.QA_ENGINEER, project)


async def _upload(client, user, project, content=JUNIT, name="report.xml", headers=None, **form):
    return await client.post(
        f"{INGEST}/file", files={"file": (name, content)}, headers=headers or auth(user),
        data={"project_id": str(project.id), "build_number": "42", **form})


# -- one report file ---------------------------------------------------------------------------------------------


async def test_a_report_is_stored_once_and_queued_with_what_the_job_said(client, engineer, project, world):
    answer = await _upload(client, engineer, project, branch="main", commit_hash="abc1234", ci_provider="github",
                           ci_repo="shop/web", pr_number="7", environment="staging", run_ai="false")

    assert answer.status_code == 202, answer.text
    [job], [(key, stored)] = world.queued, world.stored.items()
    assert (job["run_id"], job["file_storage_key"], stored) == (
        answer.json()["run_id"], key, (JUNIT, "application/octet-stream"))
    assert key.startswith(f"uploads/{project.id}/{job['run_id']}/queued/")
    assert {name: job[name] for name in ("project_id", "build_number", "file_format", "branch", "commit_hash", "run_ai",
                                         "ci_provider", "ci_repo", "pr_number", "environment", "disabled_formats")} == {
        "project_id": str(project.id), "build_number": "42", "file_format": "junit", "branch": "main",
        "commit_hash": "abc1234", "run_ai": False, "ci_provider": "github", "ci_repo": "shop/web", "pr_number": 7,
        "environment": "staging", "disabled_formats": []}
    assert "commit_range_truncated" not in job


@pytest.mark.parametrize(("form", "status", "reason"), [
    ({"build_number": "\x00\x00"}, 422, "build_number must not be empty"),
    ({"format": "csv"}, 400, "Unsupported format 'csv'. Expected one of: allure, auto, cucumber"),
    ({"commit_range": "abc..def"}, 422, "commit_range must be a JSON list of commits"),
    ({"commit_range": '[{"sha": NaN}]'}, 422, "Out of range float values are not JSON compliant"),
    ({"project_id": "checkout"}, 400, "Invalid project_id"),
])
async def test_a_report_that_makes_no_sense_is_refused_before_it_is_stored(
    client, engineer, project, world, form, status, reason,
):
    answer = await _upload(client, engineer, project, **form)
    assert (answer.status_code, answer.json()["detail"][:len(reason)]) == (status, reason)
    assert (world.stored, world.queued, world.receipts) == ({}, [], {})


@pytest.mark.parametrize(("sent", "kept", "cut"), [(100, 100, False), (101, 100, True)])
@pytest.mark.parametrize("shape", ["list", "range"])
async def test_a_commit_range_past_the_limit_is_cut_and_the_worker_is_told(
    client, engineer, project, world, sent, kept, cut, shape,
):
    commits = [{"sha": f"{n:040x}"} for n in range(sent)]
    given = commits if shape == "list" else {"base": "a", "head": "b", "commits": commits}

    assert (await _upload(client, engineer, project, commit_range=json.dumps(given))).status_code == 202

    [job] = world.queued
    held = job["commit_range"] if shape == "list" else job["commit_range"]["commits"]
    assert (held, job.get("commit_range_truncated", False)) == (commits[:kept], cut)


async def test_a_gated_report_format_needs_its_flag_for_that_project(client, sessions, engineer, project, world):
    for name, body, sent_as in (("results.json", PLAYWRIGHT, "playwright"), ("results.json", b"{}", "cypress")):
        refused = await _upload(client, engineer, project, body, name, format=sent_as)
        assert refused.status_code == 503 and f"'{sent_as}_ingest' feature flag" in refused.json()["detail"]
    assert (world.stored, world.queued) == ({}, [])

    zipped = await _upload(client, engineer, project, b"PK\x03\x04rest", "results.zip")
    assert zipped.status_code == 202  # what is inside is not known yet: the worker leaves the gated formats out
    assert (world.queued[-1]["file_format"], world.queued[-1]["disabled_formats"]) == ("archive", ["cypress", "playwright"])


async def test_a_gated_report_format_is_accepted_where_its_flag_is_on(client, sessions, engineer, project, world):
    other = await make_project(sessions)
    both = await make_user(sessions, UserRole.QA_ENGINEER, project, other)
    await save(sessions, FeatureFlag(id=uuid.uuid4(), key="playwright_ingest", enabled_global=True, rollout_percent=100,
                                     enabled_projects=[str(project.id)]))

    here = await _upload(client, both, project, PLAYWRIGHT, "results.json", format="playwright")
    there = await _upload(client, both, other, PLAYWRIGHT, "results.json", format="playwright")

    assert (here.status_code, there.status_code) == (202, 503), here.text
    assert [(job["project_id"], job["file_format"]) for job in world.queued] == [(str(project.id), "playwright")]


@pytest.mark.parametrize("as_json", [False, True])
async def test_results_are_taken_only_from_people_who_may_submit_them_in_that_project(
    client, sessions, project, world, as_json,
):
    """The role a person holds on the instance is not enough: they must hold it in this project as well."""
    stranger = await make_user(sessions, UserRole.QA_ENGINEER, await make_project(sessions))
    reader = await make_user(sessions, UserRole.QA_ENGINEER)
    await save(sessions, ProjectMember(user_id=reader.id, project_id=project.id, role=UserRole.VIEWER.value))
    body = {"project_id": str(project.id), "build_number": "42", "results": [{"test_name": "pays", "status": "PASSED"}]}

    for person, reason in (
        (stranger, "You do not have access to this project"),
        (reader, "This needs the QA Engineer role or higher in this project to submit test results. Your role in this project is lower; ask a project QA lead or an administrator to raise it."),
    ):
        refused = (await client.post(INGEST, json=body, headers=auth(person)) if as_json
                   else await _upload(client, person, project))
        assert (refused.status_code, refused.json()["detail"]) == (403, reason)
    assert (world.stored, world.queued, world.receipts) == ({}, [], {})


async def test_a_projects_key_uploads_to_that_project_only(client, sessions, project, world):
    other = await make_project(sessions)
    owner = await make_user(sessions, UserRole.QA_ENGINEER, project, other)
    await save(sessions, ApiKey(id=uuid.uuid4(), user_id=owner.id, project_id=project.id, name="ci", is_active=True,
                                key_hash=hash_token("ci-key-value"), key_hint="ci-k"))
    key = {"X-API-Key": "ci-key-value"}

    refused = await _upload(client, owner, other, headers=key)
    assert (refused.status_code, refused.json()["detail"]) == (403, "This API key is restricted to a different project")
    assert world.queued == []
    assert (await _upload(client, owner, project, headers=key)).status_code == 202
    assert [job["project_id"] for job in world.queued] == [str(project.id)]


# -- which run a repeated build lands on ----------------------------------------------------------------------------


async def test_a_build_sent_again_lands_on_the_run_it_made_before(client, sessions, engineer, project, world):
    def _run(build, **values):
        return RunRow(**{"id": uuid.uuid4(), "project_id": project.id, "build_number": build, "status": "PASSED",
                         "ingestion_source": "sdk", "ingestion_identity": None, **values})

    old, by_hand = _run("42"), _run("50", ingestion_source="upload")
    twins = [_run("60"), _run("60")]
    elsewhere = _run("70", project_id=(await make_project(sessions)).id)
    of_a_job = _run("90", ingestion_identity="c" * 64)
    await save(sessions, old, by_hand, elsewhere, of_a_job, *twins)

    async def _sent(build, **values):
        body = {"project_id": str(project.id), "build_number": build,
                "results": [{"test_name": "pays", "status": "PASSED"}], **values}
        answer = await client.post(INGEST, json=body, headers=auth(engineer))
        assert answer.status_code == 202, answer.text
        return answer.json()["run_id"]

    assert await _sent("42") == str(old.id)
    assert await _sent("42", ci_provider="jenkins", jenkins_job="nightly") != str(old.id)  # another job, same number
    assert await _sent("50") != str(by_hand.id)  # a manual upload is a submission of its own
    assert await _sent("60") not in {str(twin.id) for twin in twins}  # two candidates: neither is picked
    assert await _sent("70") != str(elsewhere.id)
    assert await _sent("90") != str(of_a_job.id)  # that number is taken by one CI job's own run
    assert await _sent("80") == await _sent("80")  # a new build has one id, however often it is sent


# -- when something stops half way -------------------------------------------------------------------------------------


async def _reserved(project, state="pending"):
    row = await boundary.reserve_upload(
        task_id=str(uuid.uuid4()), run_id=str(uuid.uuid4()), project_id=str(project.id), kind="batch", storage_key="k",
        task_kwargs={})
    row.state = state
    return row


async def test_an_upload_is_read_retried_and_cleaned_up_by_its_projects_people_only(
    client, sessions, engineer, project, world, monkeypatch,
):
    cleaned = AsyncMock(return_value=True)
    monkeypatch.setattr(boundary, "cleanup_terminal_upload", cleaned)
    waiting, done = await _reserved(project), await _reserved(project, sorted(upload_receipts.TERMINAL_STATES)[0])
    stranger = await make_user(sessions, UserRole.QA_LEAD, await make_project(sessions))
    url = f"{INGEST}/uploads"

    for method, path in (("GET", f"{url}/{done.task_id}"), ("POST", f"{url}/{waiting.task_id}/retry"),
                         ("POST", f"{url}/{done.task_id}/cleanup")):
        refused = await client.request(method, path, headers=auth(stranger))
        assert (refused.status_code, refused.json()["detail"]) == (403, "You do not have access to this project"), path

    assert (world.queued, cleaned.await_count) == ([], 0)
    read = await client.get(f"{url}/{done.task_id}", headers=auth(engineer))
    assert (read.status_code, read.json()["run_id"]) == (200, str(done.run_id))
    assert (await client.get(f"{url}/{uuid.uuid4()}", headers=auth(engineer))).status_code == 404


@pytest.mark.parametrize("waits_in", ["reserve_upload", "acquire_upload_lock", "a retry's acquire_upload_lock"])
async def test_a_caller_that_goes_away_gives_its_slot_back(client, engineer, project, world, monkeypatch, waits_in):
    waiting, free = asyncio.Event(), ingest._PREPARATION_SLOTS._value
    row = await _reserved(project)

    async def _hang(*_args, **_kwargs):
        waiting.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(boundary, waits_in.split()[-1], _hang)
    call = (client.post(f"{INGEST}/uploads/{row.task_id}/retry", headers=auth(engineer)) if "retry" in waits_in
            else _upload(client, engineer, project))
    async with asyncio.timeout(20):
        request = asyncio.create_task(call)
        await waiting.wait()
        assert ingest._PREPARATION_SLOTS._value == free - 1
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request
    assert ingest._PREPARATION_SLOTS._value == free
    assert (world.stored, world.queued) == ({}, [])


async def test_a_reservation_that_disappeared_is_not_queued(client, engineer, project, world, monkeypatch):
    monkeypatch.setattr(boundary, "read_upload", AsyncMock(return_value=None))
    answer = await _upload(client, engineer, project)
    [row] = world.receipts.values()
    assert (answer.status_code, answer.headers["X-Upload-Task-ID"]) == (503, str(row.task_id))
    assert (world.stored, world.queued) == ({}, []) and boundary.release_upload_lock.await_count == 1


async def test_a_finished_uploads_payload_is_removed_or_the_caller_is_told_to_try_again(
    client, engineer, project, monkeypatch,
):
    done, running = await _reserved(project, sorted(upload_receipts.TERMINAL_STATES)[0]), await _reserved(project)
    removed = []

    async def _cleanup(task_id):
        if not removed:
            removed.append(task_id)
            raise OSError("bucket store-3 unavailable")
        return True

    monkeypatch.setattr(boundary, "cleanup_terminal_upload", _cleanup)

    async def _clean(row):
        return await client.post(f"{INGEST}/uploads/{row.task_id}/cleanup", headers=auth(engineer))

    assert (await _clean(running)).status_code == 409 and removed == []
    failed = await _clean(done)
    assert (failed.status_code, failed.json()["detail"]) == (503, "Upload payload cleanup is temporarily unavailable")
    assert (await _clean(done)).json() == {"task_id": str(done.task_id), "cleaned": True}
