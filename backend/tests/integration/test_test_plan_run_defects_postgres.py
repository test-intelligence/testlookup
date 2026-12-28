"""TM-5 X7 against real PostgreSQL and a fake Jira: defects from a failed result of a test plan run.

* the form starts with the case, the steps with their outcomes, the notes and the files, and names nobody;
* a QA engineer's P2 defect is there at once; a P0 or P1, one for Jira, and every defect of a tester wait for a QA
  lead; the Jira issue is filed when the lead approves;
* an open defect can be linked to more than one result, and taken off again;
* the result, the case timeline, the Defects page and the approval queue show the defect and where it came from.
"""
from __future__ import annotations

import asyncio
import uuid

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select, update

from app.core.config import settings
from app.core.deps import get_current_active_user, get_db
from app.models.postgres import (
    Defect,
    Project,
    ProjectActivityEvent,
    TestCaseAuditLog as AuditRow,
    TestPlan as PlanRow,
    TestPlanRunResultDefect as LinkRow,
)
from app.routers import deep_investigation
from app.services import analytics_service, defect_jira_service
from app.services import test_run_defect_service as defects
from app.services import test_evidence_vocab as words
from tests.fakes.fake_integrations import FakeState, adf_problems, create_app
from tests.integration.plan_run_world import BASE, add, call, case, client, edit, plan, plan_run_world, record, start

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

DOMAIN = "fake-jira.example.test"


@pytest.fixture
async def world(monkeypatch):
    async def _no_jira(_db):
        return {"enabled": False}

    monkeypatch.setattr(defect_jira_service, "resolve_jira_config", _no_jira)
    async with plan_run_world(monkeypatch) as made:
        monkeypatch.setattr("app.db.postgres.AsyncSessionLocal", made.factory)
        yield made


@pytest.fixture
async def jira(world, monkeypatch):
    """The project files in PAY, and Jira is the contract fake."""
    state = FakeState(base_url=f"https://{DOMAIN}")
    http = httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(state)))

    async def _config(_db):
        return {"enabled": True, "domain": DOMAIN, "email": state.jira_email, "api_token": state.jira_token,
                "default_project_key": "OPS"}

    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", False)
    monkeypatch.setattr(defect_jira_service, "resolve_jira_config", _config)
    monkeypatch.setattr(defect_jira_service, "get_integration_http_client", lambda *_args: http)
    async with world.factory() as session:
        await session.execute(update(Project).where(Project.id == world.project.id).values(jira_project_key="QA"))
        await session.commit()
    yield state
    await http.aclose()


async def failed(world, *, title="Pay by card", run=None, plan_id=None, **result):
    """``(plan id, run, run item id, result id)`` of a failed result."""
    if run is None:
        plan_id, _cases = await plan(world, title)
        run = await start(world, plan_id, release_id=str(world.release.id), build="2.4.1-rc2")
    held = {i["case_title"]: i for i in (await call(world, "GET", f"/plan-runs/{run['id']}/items"))["items"]}
    item_id = held[title]["id"]
    await record(world, run["id"], item_id, **{"status": "failed", **result})
    return plan_id, run, item_id, (await results(world, run, item_id))[0]["id"]


async def results(world, run, item_id, *, user=None):
    """Newest first."""
    return (await call(world, "GET", f"/plan-runs/{run['id']}/items/{item_id}", user=user))["results"]


def path(run, result_id, rest="defects"):
    return f"/plan-runs/{run['id']}/results/{result_id}/{rest}"


async def raise_defect(world, run, result_id, *, user=None, expect=201, **fields):
    return await call(world, "POST", path(run, result_id), user=user, expect=expect, json={
        "title": "Payment page stays white", "severity": "P2", **fields,
    })


async def review(world, defect_id, action, *, reason=None):
    app = FastAPI()
    app.include_router(deep_investigation.router)

    async def _db():
        async with world.factory() as session:
            yield session

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_active_user] = lambda: world.lena
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as http:
        prefix = next(r.path for r in app.routes if r.path.endswith("/defects/{defect_id}/review")).split("/defects")[0]
        pending = (await http.get(f"{prefix}/defects/pending-review", params={"project_id": str(world.project.id)})).json()
        answer = await http.post(f"{prefix}/defects/{defect_id}/review", json={"action": action, "reason": reason})
    assert answer.status_code == 200, answer.text
    return pending, answer.json()


async def stored(world, defect_id):
    async with world.factory() as session:
        return await session.get(Defect, uuid.UUID(str(defect_id)))


async def test_the_form_starts_with_what_the_result_says(world, monkeypatch):
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", False)
    _plan_id, run, item_id, result_id = await failed(
        world, notes="Happens in Firefox only.",
        steps=[{"step_number": 1, "status": "passed"}, {"step_number": 2, "status": "failed", "note": "White page"}],
    )
    draft = await call(world, "GET", path(run, result_id, "defect-draft"))
    assert draft["title"] == "Pay by card: step 2 failed"
    assert draft["description"] == "\n".join([
        "Test case: Pay by card (version 1)", "Run: Run 1 of the test plan Sprint 42", "Release: Release 2.4",
        "Build: 2.4.1-rc2", "",
        "Steps:", "1. Open the basket (passed)", "2. Pay by card (failed)", "   Expected: The payment is taken",
        "   Note: White page", "3. Read the receipt", "",
        "Notes:", "Happens in Firefox only.",
    ])
    assert "TM5" not in draft["description"]
    assert (draft["severity"], draft["always_reviewed"]) == ("P2", True)
    assert (draft["jira_project_key"], draft["jira_refusal"]) == (None, defects.NO_JIRA)
    assert (await call(world, "GET", path(run, result_id, "defect-draft"), user=world.enzo))["always_reviewed"] is False
    await call(world, "GET", path(run, result_id, "defect-draft"), user=world.vera, expect=403)

    # A result of an older version says so, and does not show the steps of another.
    case_id = (await call(world, "GET", f"/plan-runs/{run['id']}/items/{item_id}"))["test_case_id"]
    await edit(world, uuid.UUID(case_id), severity="critical", feature_area="Checkout")
    draft = await call(world, "GET", path(run, result_id, "defect-draft"))
    assert (draft["severity"], draft["component"]) == ("P1", "Checkout")


async def test_only_a_failed_result_can_have_a_defect(world):
    plan_id, _cases = await plan(world, "Pay by card")
    run = await start(world, plan_id)
    [item] = (await call(world, "GET", f"/plan-runs/{run['id']}/items"))["items"]
    await record(world, run["id"], item["id"], status="blocked")
    [result] = await results(world, run, item["id"])
    for method, rest, body in (
        ("GET", "defect-draft", None), ("GET", "linkable-defects", None),
        ("POST", "defects", {"title": "White page", "severity": "P2"}),
        ("POST", "defects/link", {"defect_id": str(uuid.uuid4())}),
    ):
        answer = await call(world, method, path(run, result["id"], rest), expect=409, **({"json": body} if body else {}))
        assert answer["detail"] == defects.NOT_FAILED


async def test_an_engineers_defect_is_on_the_result_the_timeline_and_the_defects_page(world):
    _plan_id, run, item_id, result_id = await failed(world)
    made = await raise_defect(
        world, run, result_id, user=world.enzo, title="  Payment page   stays white ", component="Checkout",
        description="Steps:\n1. Pay",
    )
    assert (made["title"], made["severity"], made["status"], made["waits_for_review"]) == (
        "Payment page stays white", "P2", "OPEN", False,
    )
    assert made["linked_by_name"] == "TM5 Engineer"
    assert (await results(world, run, item_id, user=world.vera))[0]["defects"] == [{**made, "can_remove": False}]
    row = await stored(world, made["id"])
    assert (row.severity, row.component, row.release_id, row.approval_status, row.failure_category) == (
        "MEDIUM", "Checkout", world.release.id, "approved", "PRODUCT_BUG",
    )
    assert row.description == "Steps:\n1. Pay"
    async with world.factory() as session:
        listed = await analytics_service.list_defects(session, str(world.project.id), None, 1, 25)
        case_id = (await call(world, "GET", f"/plan-runs/{run['id']}/items/{item_id}"))["test_case_id"]
        events = (await session.execute(select(ProjectActivityEvent.summary).where(
            ProjectActivityEvent.project_id == world.project.id,
            ProjectActivityEvent.event_type == "defect.created_from_result"))).scalars().all()
        audit = (await session.execute(select(AuditRow).where(
            AuditRow.project_id == world.project.id, AuditRow.action == "defect_created"))).scalar_one()
    [item] = listed["items"]
    assert (item["title"], item["test_name"], item["release_name"], str(item["plan_run_id"])) == (
        "Payment page stays white", "Pay by card", "Release 2.4", run["id"],
    )
    assert events == ["Defect Payment page stays white created from a failed result of Pay by card in Run 1"]
    assert audit.new_values["defect_id"] == made["id"]
    timeline = await call(world, "GET", f"/cases/{case_id}/timeline", params={"kinds": "defect"})
    [entry] = timeline["items"]
    assert (entry["title"], entry["detail"], entry["status"]) == ("Defect opened", "Payment page stays white", "OPEN")
    assert (entry["actor_id"], entry["actor_name"]) == (str(world.enzo.id), "TM5 Engineer")
    assert entry["link"]["defect_id"] == made["id"]


@pytest.mark.parametrize("severity, who, waits", [
    ("P0", "enzo", True), ("P1", "lena", True), ("P2", "enzo", False), ("P3", "lena", False),
    ("P2", "tess", True), ("P3", "tess", True),
])
async def test_who_has_to_wait_for_a_qa_lead(world, severity, who, waits):
    _plan_id, run, _item_id, result_id = await failed(world)
    made = await raise_defect(world, run, result_id, user=getattr(world, who), severity=severity)
    row = await stored(world, made["id"])
    assert (made["waits_for_review"], row.approval_status) == (waits, "pending_review" if waits else "approved")
    assert (defects.BY_A_TESTER in row.policy_evaluation["policy_reasons"]) is (who == "tess")
    if waits:
        assert row.policy_evaluation["policy_reasons"]


async def test_a_lead_finds_a_testers_defect_in_the_queue_and_approves_or_rejects_it(world):
    _plan_id, run, item_id, result_id = await failed(world)
    made = await raise_defect(world, run, result_id)
    pending, answer = await review(world, made["id"], "approve")
    [waiting] = pending["items"]
    assert (waiting["defect_id"], waiting["plan_run_id"], waiting["cluster_id"]) == (made["id"], run["id"], None)
    assert answer["message"] == "Defect approved successfully."
    [shown] = (await results(world, run, item_id))[0]["defects"]
    assert (shown["status"], shown["waits_for_review"]) == ("OPEN", False)

    second = await raise_defect(world, run, result_id, title="Second look")
    await review(world, second["id"], "reject", reason="Works as designed")
    shown = (await results(world, run, item_id))[0]["defects"]
    assert [(d["title"], d["status"], d["waits_for_review"]) for d in shown] == [
        ("Payment page stays white", "OPEN", False), ("Second look", "INVALID", False),
    ]


async def test_the_jira_issue_is_filed_on_approval_and_never_twice(world, jira):
    _plan_id, run, item_id, result_id = await failed(world, notes="White page")
    draft = await call(world, "GET", path(run, result_id, "defect-draft"), user=world.enzo)
    assert (draft["jira_project_key"], draft["jira_refusal"]) == ("QA", None)
    made = await raise_defect(
        world, run, result_id, user=world.enzo, title=draft["title"], description=draft["description"], severity="P3",
        file_in_jira=True,
    )
    assert made["waits_for_review"] is True and made["jira_key"] is None
    assert jira.issues == {}
    _pending, answer = await review(world, made["id"], "approve")
    assert (answer["jira_status"], answer["jira_ticket"]["key"]) == ("filed", "QA-1")
    [issue] = jira.issues.values()
    fields = issue["fields"]
    assert fields["summary"] == "[TestLookup] Pay by card"
    assert adf_problems(fields["description"]) == []
    text = str(fields["description"])
    assert "Test case: Pay by card (version 1)" in text and "White page" in text and run["id"] in text
    assert {"testlookup", "test-plan-run"} <= set(fields["labels"]) and "one-click-defect" not in fields["labels"]
    [shown] = (await results(world, run, item_id))[0]["defects"]
    assert (shown["jira_key"], shown["jira_url"]) == ("QA-1", f"https://{DOMAIN}/browse/QA-1")

    # Another failure of the same case is another defect, and another issue.
    other = await raise_defect(world, run, result_id, user=world.enzo, title="Receipt is empty", file_in_jira=True)
    _pending, answer = await review(world, other["id"], "approve")
    assert answer["jira_ticket"]["key"] == "QA-2"


async def test_jira_is_refused_when_it_is_off_or_the_project_has_no_key(world, jira, monkeypatch):
    _plan_id, run, _item_id, result_id = await failed(world)
    async with world.factory() as session:
        await session.execute(update(Project).where(Project.id == world.project.id).values(jira_project_key=None))
        await session.commit()

    async def _no_default(_db):
        return {"enabled": True, "domain": DOMAIN, "email": "a", "api_token": "b", "default_project_key": None}

    monkeypatch.setattr(defect_jira_service, "resolve_jira_config", _no_default)
    refused = await raise_defect(world, run, result_id, user=world.enzo, file_in_jira=True, expect=409)
    assert refused["detail"] == defects.NO_JIRA_PROJECT
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", True)
    refused = await raise_defect(world, run, result_id, user=world.enzo, file_in_jira=True, expect=409)
    assert refused["detail"] == defects.NO_JIRA_OFFLINE
    assert (await raise_defect(world, run, result_id, user=world.enzo))["waits_for_review"] is False


async def test_the_button_pressed_twice_raises_one_defect(world):
    _plan_id, run, _item_id, result_id = await failed(world)
    body = {"title": "Payment page stays white", "severity": "P2"}
    async with client(world, world.enzo) as http:
        answers = await asyncio.gather(*(http.post(f"{BASE}{path(run, result_id)}", json=body) for _ in range(3)))
    assert sorted(answer.status_code for answer in answers) == [201, 409, 409]
    assert {a.json()["detail"] for a in answers if a.status_code == 409} == {defects.SAME_TITLE}


async def test_an_open_defect_is_linked_to_another_result_and_taken_off(world):
    plan_id, run, item_id, result_id = await failed(world)
    made = await raise_defect(world, run, result_id, user=world.enzo)
    noise = await raise_defect(world, run, result_id, user=world.enzo, title="Receipt is empty")
    second = await start(world, plan_id)
    _plan_id, second, second_item, second_result = await failed(world, run=second)
    # A failure of another case of the project is offered after this case's own.
    await add(world, plan_id, await case(world, "Refund"))
    third = await start(world, plan_id)
    _plan_id, third, _third_item, third_result = await failed(world, run=third, title="Refund")
    foreign = await raise_defect(world, third, third_result, user=world.enzo, title="Refund is refused")
    offered = (await call(world, "GET", path(second, second_result, "linkable-defects")))["items"]
    assert [(d["title"], d["same_case"]) for d in offered] == [
        ("Receipt is empty", True), ("Payment page stays white", True), ("Refund is refused", False),
    ]
    found = await call(world, "GET", path(second, second_result, "linkable-defects"), params={"search": "white"})
    assert [d["id"] for d in found["items"]] == [made["id"]]
    assert (await call(world, "GET", path(second, second_result, "linkable-defects"), params={"search": "100%"}))["items"] == []

    linked = await call(world, "POST", path(second, second_result, "defects/link"), expect=201,
                        json={"defect_id": made["id"]})
    assert (linked["id"], linked["linked_by_name"]) == (made["id"], "TM5 Tester")
    again = await call(world, "POST", path(second, second_result, "defects/link"), expect=409,
                       json={"defect_id": made["id"]})
    assert again["detail"] == defects.ALREADY_LINKED
    # One defect on two results is one entry of the case's timeline.
    case_id = (await call(world, "GET", f"/plan-runs/{run['id']}/items/{item_id}"))["test_case_id"]
    timeline = await call(world, "GET", f"/cases/{case_id}/timeline", params={"kinds": "defect"})
    assert sorted((e["detail"], e["actor_name"]) for e in timeline["items"]) == [
        ("Payment page stays white", "TM5 Engineer"), ("Receipt is empty", "TM5 Engineer"),        # not who linked it later
    ]
    async with world.factory() as session:       # and one row of the Defects page, with the run it came from
        listed = await analytics_service.list_defects(session, str(world.project.id), None, 1, 25)
    assert listed["total"] == len(listed["items"]) == 3
    assert {i["title"]: str(i["plan_run_id"]) for i in listed["items"]}["Payment page stays white"] == run["id"]

    await call(world, "POST", path(second, second_result, "defects/link"), expect=201, user=world.enzo,
               json={"defect_id": foreign["id"]})
    for user, theirs in ((world.tess, {made["id"]}), (world.enzo, {made["id"], foreign["id"]}), (world.vera, set())):
        shown = (await results(world, second, second_item, user=user))[0]["defects"]
        assert {defect["id"] for defect in shown if defect["can_remove"]} == theirs
    refused = await call(world, "DELETE", path(second, second_result, f"defects/{foreign['id']}"), expect=403)
    assert refused["detail"] == defects.NOT_YOUR_LINK
    await call(world, "DELETE", path(second, second_result, f"defects/{made['id']}"), expect=204)       # her own link
    await call(world, "DELETE", path(second, second_result, f"defects/{made['id']}"), expect=404)
    [left] = (await results(world, second, second_item))[0]["defects"]
    assert left["id"] == foreign["id"]
    assert (await stored(world, made["id"])).resolution_status == "OPEN"
    assert noise["id"]


async def test_a_result_is_reached_only_through_its_own_run(world):
    """The run in the address is the one whose access is checked: another run's result has to be a 404."""
    _plan_id, run, _item_id, result_id = await failed(world)
    _plan_id, other, _other_item, _other_result = await failed(world, title="Refund")
    made = await raise_defect(world, run, result_id, user=world.lena)
    for method, more, body in (
        ("GET", "defect-draft", None), ("GET", "linkable-defects", None),
        ("POST", "defects", {"title": "Elsewhere", "severity": "P2"}),
        ("POST", "defects/link", {"defect_id": made["id"]}), ("DELETE", f"defects/{made['id']}", None),
    ):
        refused = await call(world, method, path(other, result_id, more), user=world.lena, expect=404,
                             **({"json": body} if body else {}))
        assert refused["detail"] == words.RESULT_NOT_FOUND, more


async def test_what_cannot_be_linked(world):
    _plan_id, run, _item_id, result_id = await failed(world)
    async with world.factory() as session:
        theirs = Defect(project_id=world.other.id, title="Elsewhere", resolution_status="OPEN")
        closed = Defect(project_id=world.project.id, title="Done", resolution_status="RESOLVED")
        session.add_all([theirs, closed])
        await session.commit()
    link = path(run, result_id, "defects/link")
    assert (await call(world, "GET", path(run, result_id, "linkable-defects")))["items"] == []
    assert (await call(world, "POST", link, expect=404, json={"defect_id": str(theirs.id)}))["detail"] == defects.DEFECT_NOT_FOUND
    assert (await call(world, "POST", link, expect=409, json={"defect_id": str(closed.id)}))["detail"] == (
        defects.DEFECT_CLOSED.format(status="resolved"))
    await call(world, "POST", link, user=world.vera, expect=403, json={"defect_id": str(closed.id)})
    await call(world, "POST", link, user=world.outsider, expect=403, json={"defect_id": str(theirs.id)})
    for body in ({"title": "ab", "severity": "P2"}, {"title": "   a   ", "severity": "P2"},
                 {"title": "White page", "severity": "CRITICAL"}, {"title": "x" * 256, "severity": "P2"}):
        await call(world, "POST", path(run, result_id), expect=422, json=body)


async def test_a_closed_run_can_still_get_a_defect_and_a_deleted_plan_leaves_it(world):
    plan_id, run, _item_id, result_id = await failed(world)
    await call(world, "POST", f"/plan-runs/{run['id']}/close", user=world.lena)
    made = await raise_defect(world, run, result_id, user=world.enzo)
    async with world.factory() as session:
        await session.execute(delete(PlanRow).where(PlanRow.id == plan_id))
        await session.commit()
    row = await stored(world, made["id"])
    assert row.title == "Payment page stays white"
    async with world.factory() as session:
        assert (await session.execute(select(LinkRow).where(LinkRow.defect_id == row.id))).first() is None
        listed = await analytics_service.list_defects(session, str(world.project.id), None, 1, 25)
    assert (listed["items"][0]["test_name"], listed["items"][0]["plan_run_id"]) == (None, None)
