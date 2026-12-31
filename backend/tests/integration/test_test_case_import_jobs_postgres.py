"""TM-1 I3 against real PostgreSQL: large imports of test cases as a background job.

1. A file above the direct import's limits is refused there with ``import_too_large`` and imported here: a
   check that writes no case, then the import. The worker runs on a pool of 1 + 1, as in production.
2. A cancelled import keeps the cases of the batches it committed, and says how many.
3. A job goes on after its last committed batch: when its turn is over, after an error, and after its worker
   died. A row is never imported twice, and a duplicate of a row from an earlier batch is still one.
4. A worker that lost its job commits nothing more, and a message delivered twice does nothing.
5. One import at a time in a project; a check is its requester's; every refusal has its own sentence.
6. The requester's access is asked again before each batch.
7. The janitor takes up jobs whose worker or message was lost and removes files and checks nobody needs.

``TESTLOOKUP_IMPORT_ROWS`` sets the size of the large import (2,500 by default; 50,000 is the limit).
"""
from __future__ import annotations

import csv
import io
import os
import uuid
from dataclasses import replace
from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app.core import test_library_vocab as v
from app.core.credential_context import REQUEST_CREDENTIAL_CTX
from app.models.postgres import ManagedTestCase, ProjectActivityEvent, ProjectMember, SettingsAuditLog, User
from app.models.postgres import TestCaseAuditLog as AuditRow
from app.services import test_case_import_job_service as jobs
from app.services import test_case_import_job_vocab as vocab
from app.services import test_case_import_service as service
from app.worker import test_case_import_runner as runner
from tests.integration.import_job_world import (
    ImportRecord,
    cases,
    change_job,
    count,
    csv_file,
    direct,
    import_world,
    imported,
    job,
    read,
    rows,
    start,
    stored,
    work,
)
from tests.integration.plan_run_world import call

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

LARGE = int(os.getenv("TESTLOOKUP_IMPORT_ROWS", "2500"))


@pytest.fixture
async def world(monkeypatch):
    async with import_world(monkeypatch) as made:
        yield made


@pytest.fixture
def small(monkeypatch):
    """Batches of five rows, so that a short file has several."""
    monkeypatch.setattr(vocab, "APPLY_BATCH_ROWS", 5)
    monkeypatch.setattr(vocab, "CHECK_BATCH_ROWS", 5)


async def checked(world, content, **params) -> str:
    check = await start(world, content, **params)
    assert await work(world) == ["checked"]
    return check["id"]


async def applied(world, import_id, **params) -> None:
    await call(world, "POST", f"/case-imports/{import_id}/apply", expect=202, **params)


@pytest.mark.parametrize("background", [False, True], ids=["direct", "background"])
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
async def test_c1_c3_preview_and_committed_steps_and_severity_agree(world, background, newline):
    content = csv_file([
        ("Checkout", f"Step 1: Open; inspect{newline}Step 2: Pay", "TeamRed"),
        ("Plain control", "Open\nPay", "major"),
    ], header=("Title", "Steps", "Severity"))
    if background:
        import_id = await checked(world, content)
        preview_rows = await rows(world, import_id)
    else:
        preview = await call(world, "POST", "/cases/import", files={"file": ("cases.csv", content)},
                             params={"project_id": str(world.project.id)})
        preview_rows = preview["rows"]
    assert await count(world) == 0
    assert preview_rows[0]["warnings"] == [
        "Severity 'TeamRed' is not one of blocker, critical, major, minor, trivial: stored as 'teamred'."
    ]
    assert preview_rows[1]["warnings"] == []
    if background:
        await applied(world, import_id)
        assert await work(world) == ["succeeded"]
        assert (await read(world, import_id))["summary"]["created"] == 2
    else:
        assert (await direct(world, content))["summary"]["created"] == 2
    case = await stored(world, "Checkout")  # a fresh session, after the route/worker committed
    assert (case.severity, case.version) == ("teamred", 1)
    assert [(step["step_number"], step["action"]) for step in case.steps] == [(1, "Open; inspect"), (2, "Pay")]
    control = await stored(world, "Plain control")
    assert control.severity == "major" and len(control.steps) == 2


def before_batch(monkeypatch, number: int, action) -> None:
    """Run ``action`` once, as the worker is about to write its ``number``-th batch."""
    real, seen = service.apply_rows, []

    async def _apply(db, run, judged, actor):
        seen.append(1)
        if len(seen) == number:
            await action()
        return await real(db, run, judged, actor)

    monkeypatch.setattr(service, "apply_rows", _apply)


# ── 1 ────────────────────────────────────────────────────────────────────────


async def test_a_large_file_is_checked_then_imported_by_a_worker(world):
    count_of = max(LARGE, v.IMPORT_MAX_ROWS + 1)
    content = csv_file([*cases(count_of - 2), ("", "Open", "high"), ("Case 00001", "Open the page", "high")])
    refused = await call(world, "POST", "/cases/import", files={"file": ("cases.csv", content)}, expect=422,
                         params={"project_id": str(world.project.id)})
    assert refused["detail"] == {"code": "import_too_large", "message": v.IMPORT_TOO_MANY_ROWS}

    check = await start(world, content, name="Q3 library.csv")
    assert (check["kind"], check["status"], check["total_rows"]) == ("check", "queued", None)
    assert len(world.store.objects) == 1
    assert await work(world) == ["checked"]
    check = await read(world, check["id"])
    assert (check["status"], check["total_rows"], check["done_rows"]) == ("checked", count_of, count_of)
    assert {key: check["summary"][key] for key in ("create", "invalid", "duplicate")} == {
        "create": count_of - 2, "invalid": 1, "duplicate": 1}
    assert check["headers"]["recognised"] == ["Title", "Steps", "Priority"] and check["can_undo"] is False
    assert await count(world) == 0

    await applied(world, check["id"])
    assert await work(world) == ["succeeded"]
    done = await read(world, check["id"])
    assert (done["kind"], done["status"], done["total_rows"], done["done_rows"]) == (
        "import", "succeeded", count_of, count_of)
    assert (done["summary"]["created"], done["summary"]["invalid"], done["summary"]["duplicate"]) == (count_of - 2, 1, 1)
    assert done["error"] is None and done["can_undo"] is True
    assert await count(world) == count_of - 2
    assert world.store.objects == {} and (await job(world, check["id"])).storage_key is None

    async with world.factory() as db:
        [event] = (await db.execute(select(ProjectActivityEvent).where(
            ProjectActivityEvent.project_id == world.project.id, ProjectActivityEvent.event_type.like("test_case.%")
        ))).scalars().all()
        audits = await db.scalar(select(func.count()).select_from(AuditRow).where(
            AuditRow.project_id == world.project.id, AuditRow.action == "created"))
    assert (event.event_type, event.entity_label) == ("test_case.imported", "Q3 library.csv")
    assert event.context["count"] == count_of - 2 and event.actor_id == world.tess.id
    assert audits == count_of - 2


async def test_fifty_thousand_rows_are_one_import(world):
    """The whole check of a file at the limit; importing that many is this test's sibling with the setting above."""
    check = await checked(world, csv_file(cases(vocab.JOB_MAX_ROWS)))
    answer = await read(world, check)
    assert (answer["summary"]["create"], answer["total_rows"]) == (50_000, 50_000)
    page = await call(world, "GET", f"/case-imports/{check}/rows", params={"after": 50_000, "limit": 1})
    assert [row["row"] for row in page["rows"]] == [50_001] and page["next_after"] == 50_001
    assert await count(world) == 0


async def test_a_workbook_and_the_report_of_an_import(world):
    from openpyxl import Workbook

    book = Workbook()
    for line in (("Title", "Steps", "Priority", "Colour"), ("=Pay by card", "Open", "high", "red"), ("", "x", "high", "")):
        book.active.append(line)
    out = io.BytesIO()
    book.save(out)
    done = await imported(world, out.getvalue(), name="cases.xlsx")
    assert (done["format"], done["summary"]["created"], done["summary"]["invalid"]) == ("xlsx", 0, 2)

    done = await imported(world, csv_file([("+Pay", "Open", "high"), ("", "x", "high")]))
    found = await rows(world, done["id"])
    assert [(row["row"], row["outcome"], row["title"]) for row in found] == [(2, "created", "+Pay"), (3, "invalid", None)]
    assert found[1]["reasons"] and await rows(world, done["id"], outcome="created") == found[:1]
    report = await call(world, "GET", f"/case-imports/{done['id']}/report", user=world.vera)
    assert report.headers["content-disposition"] == 'attachment; filename="import-report-cases.csv"'
    lines = list(csv.reader(io.StringIO(report.text.lstrip("\ufeff"))))
    assert len(lines) == 3 and lines[1][:3] == ["2", "created", "'+Pay"], "a formula is text in the report"
    async with world.factory() as db:
        [row] = (await db.execute(select(SettingsAuditLog).where(SettingsAuditLog.actor_id == world.vera.id))).scalars()
    assert row.action == "test_import_report_downloaded"


async def test_rows_are_read_by_a_known_outcome_only(world):
    done = await direct(world, csv_file([*cases(2), ("", "Open", "high")]), expected=["created", "created", "invalid"])
    assert [row["row"] for row in await rows(world, done["import_id"], outcome="invalid")] == [4]
    refused = await call(world, "GET", f"/case-imports/{done['import_id']}/rows", params={"outcome": "lost"}, expect=422)
    assert refused["detail"] == {"code": "outcome_invalid", "message": vocab.SENTENCES["outcome_invalid"]}


async def test_the_direct_import_is_in_the_same_list(world):
    await call(world, "POST", "/cases/import", files={"file": ("dry.csv", csv_file(cases(1)))},
               params={"project_id": str(world.project.id), "dry_run": "true"})
    nothing = await direct(world, csv_file([("", "Open", "high")]), expected=["invalid"])
    assert nothing["import_id"] is None
    one = await direct(world, csv_file(cases(2)), name="small.csv")
    big = await imported(world, csv_file(cases(3, "Other")), name="big.csv")
    listed = await call(world, "GET", "/case-imports", user=world.vera, params={"project_id": str(world.project.id)})
    assert [(row["file_name"], row["background"], row["summary"]["created"]) for row in listed["items"]] == [
        ("big.csv", True, 3), ("small.csv", False, 2)]
    assert listed["items"][1]["id"] == one["import_id"] and listed["items"][0]["id"] == big["id"]
    assert (listed["total"], listed["check"]) == (2, None)
    assert listed["items"][0]["requested_by"] == world.tess.full_name
    page = await call(world, "GET", "/case-imports", params={"project_id": str(world.project.id), "limit": 1, "offset": 1})
    assert [row["file_name"] for row in page["items"]] == ["small.csv"] and page["total"] == 2


# ── 2 ────────────────────────────────────────────────────────────────────────


async def test_a_cancelled_import_keeps_what_it_committed_and_says_so(world, small, monkeypatch):
    import_id = await checked(world, csv_file(cases(12)))
    await applied(world, import_id)

    async def cancel():
        answer = await call(world, "POST", f"/case-imports/{import_id}/cancel")
        assert (answer["status"], answer["cancelling"]) == ("running", True)

    before_batch(monkeypatch, 2, cancel)
    assert await work(world) == ["cancelled"]
    done = await read(world, import_id)
    assert (done["status"], done["done_rows"], done["total_rows"], done["cancelling"]) == ("cancelled", 10, 12, False)
    assert done["error"] == "The 10 test cases already imported stay as they are."
    assert (done["summary"]["created"], done["summary"]["skipped"]) == (10, 2)
    assert await count(world) == 10
    [left, _] = await rows(world, import_id, outcome="skipped")
    assert left["reasons"] == ["Not imported: the import was cancelled before this row."]
    assert world.store.objects == {}
    again = await call(world, "POST", f"/case-imports/{import_id}/cancel", expect=409)
    assert again["detail"]["code"] == "import_finished"


async def test_a_job_no_worker_has_is_cancelled_at_once(world, small):
    waiting = await start(world, csv_file(cases(3)))
    answer = await call(world, "POST", f"/case-imports/{waiting['id']}/cancel")
    assert answer["status"] == "cancelled"
    assert await work(world) == ["skipped"]                 # its message is still in the queue
    second = await checked(world, csv_file(cases(3)))
    assert (await call(world, "POST", f"/case-imports/{second}/cancel"))["status"] == "cancelled"
    refused = await call(world, "POST", f"/case-imports/{second}/apply", expect=409)
    assert refused["detail"]["code"] == "import_not_checked"
    assert await count(world) == 0


async def test_a_check_can_be_cancelled_while_it_reads(world, small, monkeypatch):
    check = await start(world, csv_file(cases(12)))
    real, seen = service.judge_rows, []

    async def _judge(db, run, parsed):
        seen.append(1)
        if len(seen) == 2:
            await call(world, "POST", f"/case-imports/{check['id']}/cancel")
        return await real(db, run, parsed)

    monkeypatch.setattr(service, "judge_rows", _judge)
    assert await work(world) == ["cancelled"]
    assert (await read(world, check["id"]))["status"] == "cancelled" and len(seen) == 2


# ── 3 ────────────────────────────────────────────────────────────────────────


async def test_a_job_whose_turn_is_over_goes_on_after_its_last_batch(world, small):
    repeated = ("Case 00002", "Open the page", "high")       # row 3 again, two batches later
    import_id = await checked(world, csv_file([*cases(11), repeated]))
    await applied(world, import_id)
    ticks = iter(range(0, 100_000, vocab.TURN_SECONDS + 1))
    assert await work(world, clock=lambda: next(ticks)) == ["turn_over", "turn_over", "turn_over", "succeeded"]
    done = await read(world, import_id)
    assert (done["summary"]["created"], done["summary"]["duplicate"], done["done_rows"]) == (11, 1, 12)
    assert await count(world) == 11
    [copy] = await rows(world, import_id, outcome="duplicate")
    assert copy["row"] == 13 and "row 3" in " ".join(copy["reasons"])


async def test_an_error_is_tried_again_after_the_last_batch(world, small, monkeypatch):
    import_id = await checked(world, csv_file(cases(12)))
    await applied(world, import_id)

    async def fails():
        raise ConnectionError("the database went away")

    before_batch(monkeypatch, 2, fails)
    assert await work(world) == ["queued", "succeeded"]
    assert world.task.countdowns[-1] == runner.RETRY_SECONDS
    done = await read(world, import_id)
    assert (done["status"], done["summary"]["created"], done["error"]) == ("succeeded", 12, None)
    assert await count(world) == 12


async def test_an_import_that_keeps_failing_stops_and_says_what_it_did(world, small, monkeypatch):
    import_id = await checked(world, csv_file(cases(12)))
    await applied(world, import_id)
    real, seen = service.apply_rows, []

    async def _apply(db, run, judged, actor):
        seen.append(1)
        if len(seen) > 1:
            raise ConnectionError("the database went away")
        return await real(db, run, judged, actor)

    monkeypatch.setattr(service, "apply_rows", _apply)
    assert await work(world) == ["queued", "queued", "failed"]
    done = await read(world, import_id)
    assert (done["status"], done["error_code"]) == ("failed", "job_error")
    assert done["error"] == ("It stopped because of an error (ConnectionError). "
                             "The 5 test cases already imported stay as they are.")
    assert (done["summary"]["created"], done["summary"]["skipped"]) == (5, 7) and await count(world) == 5


# ── 4 ────────────────────────────────────────────────────────────────────────


async def test_a_worker_that_lost_its_job_commits_nothing_more(world, small, monkeypatch):
    import_id = await checked(world, csv_file(cases(12)))
    await applied(world, import_id)
    before_batch(monkeypatch, 2, lambda: change_job(world, import_id, run_token=uuid.uuid4()))
    assert await work(world) == ["superseded"]
    held = await job(world, import_id)
    assert (held.status, held.done_rows, held.last_row) == ("running", 5, 6)
    assert await count(world) == 5
    assert await runner.run_import_job(uuid.UUID(import_id), session_factory=world.worker) == "skipped"


# ── 5 ────────────────────────────────────────────────────────────────────────


async def test_a_check_belongs_to_the_person_who_started_it(world):
    check = await checked(world, csv_file(cases(2)))
    for other in (world.lena, world.outsider):
        for method, path in (("GET", ""), ("GET", "/rows"), ("GET", "/report"), ("POST", "/apply"), ("POST", "/cancel")):
            answer = await call(world, method, f"/case-imports/{check}{path}", user=other, expect=404)
            assert answer["detail"] == {"code": "import_not_found", "message": "Import not found."}
    mine = await call(world, "GET", "/case-imports", params={"project_id": str(world.project.id)})
    theirs = await call(world, "GET", "/case-imports", user=world.lena, params={"project_id": str(world.project.id)})
    assert (mine["check"]["id"], mine["items"], theirs["check"], theirs["items"]) == (check, [], None, [])


async def test_one_import_at_a_time_and_who_may_stop_it(world):
    first = await checked(world, csv_file(cases(2)))
    second = await start(world, csv_file(cases(2, "Other")), by=world.enzo)      # a finished check blocks nobody
    for refused in (
        await start(world, csv_file(cases(1)), expect=409),
        await call(world, "POST", f"/case-imports/{first}/apply", expect=409),
    ):
        assert refused["detail"] == {"code": "import_running", "message": vocab.SENTENCES["import_running"]}
    assert await work(world) == ["checked"]
    await applied(world, second["id"], user=world.enzo)
    seen = await read(world, second["id"], by=world.vera)
    assert (seen["kind"], seen["status"]) == ("import", "queued")                # an import is the project's
    refused = await call(world, "POST", f"/case-imports/{second['id']}/cancel", expect=403)
    assert refused["detail"]["code"] == "cancel_not_yours"
    assert (await call(world, "POST", f"/case-imports/{second['id']}/cancel", user=world.lena))["status"] == "cancelled"
    await read(world, second["id"], by=world.outsider, expect=404)


async def test_two_requests_at_once_start_one_import(world, monkeypatch):
    await start(world, csv_file(cases(1)))

    async def _none_seen(*_args):
        return None

    monkeypatch.setattr(jobs, "live_job", _none_seen)      # what the second of two requests sees
    refused = await start(world, csv_file(cases(1)), expect=409)
    assert refused["detail"]["code"] == "import_running"
    assert await work(world) == ["checked"]


async def test_what_the_route_refuses(world, monkeypatch):
    good = csv_file(cases(1))
    assert (await start(world, good, name="cases.txt", expect=400))["detail"] == v.IMPORT_NOT_A_FILE
    assert (await start(world, good, name="cases.xlsx", expect=400))["detail"] == v.IMPORT_NOT_A_FILE
    assert (await start(world, good, mode="replace", expect=422))["detail"] == v.IMPORT_MODE_INVALID
    assert (await start(world, good, apply_status="true", expect=403))["detail"] == v.IMPORT_STATUS_ADMIN
    await start(world, good, by=world.vera, expect=403)
    await start(world, good, by=world.outsider, expect=403)
    bad = await call(world, "GET", f"/case-imports/{uuid.uuid4()}", expect=404)
    assert bad["detail"]["code"] == "import_not_found"
    monkeypatch.setattr(vocab, "JOB_MAX_BYTES", len(good) - 1)
    big = await start(world, good, expect=413)
    assert big["detail"] == {"code": "file_too_large", "message": vocab.SENTENCES["file_too_large"]}
    assert world.task.sent == [] and world.store.objects == {}
    async with world.factory() as db:
        assert await db.scalar(select(func.count()).select_from(ImportRecord).where(
            ImportRecord.project_id == world.project.id)) == 0


async def test_what_the_check_refuses(world, monkeypatch):
    monkeypatch.setattr(runner, "LIMITS", replace(runner.LIMITS, rows=3))
    for content, code, said in (
        (csv_file(cases(4)), "file_refused", vocab.SENTENCES["too_many_rows"]),
        (b"Name,Steps\nx,y\n", "import_no_title_column", v.IMPORT_NO_TITLE_COLUMN),
        (b"\xff\xfe\x00bad", "file_refused", v.IMPORT_UNREADABLE),
    ):
        check = await start(world, content)
        assert await work(world) == ["failed"]
        answer = await read(world, check["id"])
        assert (answer["status"], answer["error_code"], answer["error"]) == ("failed", code, said)
        assert world.store.objects == {}


async def test_a_store_that_refuses_and_a_broker_that_is_down(world):
    world.store.down = True
    refused = await start(world, csv_file(cases(1)), expect=503)
    assert refused["detail"] == {"code": "file_store", "message": vocab.SENTENCES["file_store"]}
    world.store.down, world.task.down = False, True
    check = await start(world, csv_file(cases(1)))           # and the refused one does not block it
    assert check["status"] == "queued"
    world.task.down = False
    later = check_time(await job(world, check["id"])) + timedelta(minutes=vocab.QUEUED_REDISPATCH_MINUTES)
    swept = await runner.run_sweep(now=later, session_factory=world.worker)
    assert swept["sent_again"] == 1 and await work(world) == ["checked"]
    world.store.objects.clear()
    await applied(world, check["id"])
    assert await work(world) == ["failed"]
    assert (await read(world, check["id"]))["error"] == vocab.SENTENCES["file_unreadable"]


def check_time(found: ImportRecord):
    return found.queued_at


# ── 6 ────────────────────────────────────────────────────────────────────────


async def test_an_import_stops_when_its_requester_loses_access(world, small, monkeypatch):
    import_id = await checked(world, csv_file(cases(12)))
    await applied(world, import_id)

    async def switched_off():
        async with world.factory() as db:
            (await db.get(User, world.tess.id)).is_active = False
            await db.commit()

    before_batch(monkeypatch, 1, switched_off)
    assert await work(world) == ["failed"]
    done = await read(world, import_id, by=world.lena)
    assert (done["error_code"], done["summary"]["created"], done["done_rows"]) == ("requester_gone", 5, 5)
    assert done["error"].startswith(vocab.SENTENCES["requester_gone"])


@pytest.mark.parametrize("now", ["VIEWER", None])
async def test_a_project_role_below_tester_stops_it_too(world, now):
    check = await start(world, csv_file(cases(1)))
    async with world.factory() as db:
        member = (await db.execute(select(ProjectMember).where(
            ProjectMember.project_id == world.project.id, ProjectMember.user_id == world.tess.id))).scalar_one()
        if now is None:
            await db.delete(member)
        else:
            member.role = now
        await db.commit()
    assert await work(world) == ["failed"]
    assert (await job(world, check["id"])).error_code == "requester_gone"


async def test_statuses_need_an_administrator_at_every_step(world):
    async def role(now):
        async with world.factory() as db:
            (await db.get(User, world.admin.id)).role = world.admin.role = now
            await db.commit()

    async with world.factory() as db:
        db.add(ProjectMember(project_id=world.project.id, user_id=world.admin.id, role="QA_LEAD"))
        await db.commit()
    first = (await start(world, csv_file(cases(1)), by=world.admin, apply_status="true"))["id"]
    assert await work(world) == ["checked"]
    await role("QA_LEAD")
    refused = await call(world, "POST", f"/case-imports/{first}/apply", user=world.admin, expect=403)
    assert refused["detail"] == v.IMPORT_STATUS_ADMIN
    await role("ADMIN")
    await call(world, "POST", f"/case-imports/{first}/apply", user=world.admin, expect=202)
    await role("QA_LEAD")
    assert await work(world) == ["failed"]
    assert (await job(world, first)).error_code == "requester_gone"
    assert await count(world) == 0


async def test_the_trail_names_the_key_that_started_the_import(world):
    key = uuid.uuid4()
    bound = REQUEST_CREDENTIAL_CTX.set(("api_key", key))
    try:
        check = await start(world, csv_file(cases(1)))
        await call(world, "POST", f"/case-imports/{check['id']}/cancel")
        check = await start(world, csv_file(cases(1)))
    finally:
        REQUEST_CREDENTIAL_CTX.reset(bound)
    assert await work(world) == ["skipped", "checked"]
    await applied(world, check["id"])
    assert await work(world) == ["succeeded"] and REQUEST_CREDENTIAL_CTX.get() is None
    async with world.factory() as db:
        [row] = (await db.execute(select(AuditRow).where(AuditRow.project_id == world.project.id))).scalars()
    assert (row.actor_id, row.actor_credential_kind, row.actor_credential_id) == (world.tess.id, "api_key", key)


# ── 7 ────────────────────────────────────────────────────────────────────────


async def test_the_janitor_takes_up_an_import_whose_worker_died(world, small, monkeypatch):
    import_id = await checked(world, csv_file(cases(12)))
    await applied(world, import_id)

    class Killed(BaseException):
        """The worker process is gone: nothing of the runner runs any more."""

    async def killed():
        raise Killed

    before_batch(monkeypatch, 2, killed)
    with pytest.raises(Killed):
        await work(world)
    held = await job(world, import_id)
    assert (held.status, held.done_rows) == ("running", 5)
    assert (await runner.run_sweep(session_factory=world.worker)).get("recovered_queued") is None, "it just reported"
    later = held.heartbeat_at + timedelta(minutes=vocab.STALE_MINUTES)
    assert (await runner.run_sweep(now=later, session_factory=world.worker))["recovered_queued"] == 1
    assert await work(world) == ["succeeded"]
    assert await count(world) == 12 and (await read(world, import_id))["summary"]["created"] == 12


async def test_an_import_lost_three_times_is_ended(world, small):
    import_id = await checked(world, csv_file(cases(2)))
    await applied(world, import_id)
    async with world.factory() as db:
        assert await jobs.claim(db, uuid.UUID(import_id)) is not None
        await db.commit()
    await change_job(world, import_id, attempts=vocab.MAX_ATTEMPTS - 1)
    later = (await job(world, import_id)).heartbeat_at + timedelta(minutes=vocab.STALE_MINUTES)
    assert (await runner.run_sweep(now=later, session_factory=world.worker))["recovered_failed"] == 1
    done = await read(world, import_id)
    assert (done["status"], done["error"]) == ("failed", vocab.SENTENCES["interrupted"])
    assert done["summary"]["skipped"] == 2 and await count(world) == 0


async def test_the_janitor_removes_what_nobody_needs(world):
    old = await checked(world, csv_file(cases(1)))
    done = await imported(world, csv_file(cases(1, "Kept")))
    finished = (await job(world, old)).finished_at
    swept = await runner.run_sweep(now=finished + timedelta(hours=23), session_factory=world.worker)
    assert (swept["files_removed"], swept["checks_removed"]) == (0, 0) and len(world.store.objects) == 1
    day = finished + timedelta(hours=vocab.CHECK_TTL_HOURS)
    world.store.down = True
    swept = await runner.run_sweep(now=day, session_factory=world.worker)
    assert (swept["files_removed"], swept["checks_removed"]) == (0, 0), "the check stays while its file does"
    world.store.down = False
    swept = await runner.run_sweep(now=day, session_factory=world.worker)
    assert (swept["files_removed"], swept["checks_removed"]) == (1, 1) and world.store.objects == {}
    await read(world, old, expect=404)
    assert (await read(world, done["id"]))["status"] == "succeeded"
    assert (await stored(world, "Kept 00001")).status == "draft"
    assert await count(world, ManagedTestCase.status != "draft") == 0
