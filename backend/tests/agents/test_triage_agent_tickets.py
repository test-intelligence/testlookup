"""The triage step on real rows: which defect a failure gets, who may file its ticket, and what a later run does to it.

Real: the agent, the ticket policy, the call ledger, the Jira client, the review route and the Jira webhook. Replaced:
Jira itself (the shared contract fake) and the step's bookkeeping (recorded). Today's policy always asks a person; the
``filing_allowed`` tests cover the half that runs when a policy lets the agent file.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from sqlalchemy import select, text

from app.agents import triage_agent as module
from app.core.config import settings
from app.models import postgres as m
from app.services import defect_jira_service, feedback_service, jira_client
from app.services.action_policy import ActionStatus
from tests.agents.agent_sqlite import accept_str_uuids
from tests.fakes import fake_integrations
from tests.fakes.fake_integrations import FakeState, create_app
from tests.routers.router_app import auth, database, make_project, make_user, running_app, save

DEEP = "/api/v1/deep-investigate"
AT = datetime(2026, 11, 2, 9, 0, tzinfo=timezone.utc)
ANALYSIS = {"confidence_score": 95, "failure_category": "PRODUCT_BUG", "root_cause_summary": "Checkout reads a null cart",
            "recommended_actions": ["Guard the cart", "Add a test", "Tell the team"]}


@pytest.fixture
async def desk(monkeypatch, fake_redis):
    accept_str_uuids(monkeypatch)
    jira, box = FakeState(), SimpleNamespace(trail=[], runs=0, agent=module.DefectTriageAgent())
    wire = httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(jira)))

    async def saved_config(_db: Any) -> dict[str, Any]:
        return {"enabled": True, "domain": "jira.fake.test", "email": jira.jira_email, "api_token": jira.jira_token,
                "default_project_key": "QA"}

    async def nothing(*_a: Any, **_kw: Any) -> None:
        return None

    async def decide(_pipeline: str, *, decision_point: str, chosen: str, **details: Any) -> None:
        box.trail.append((decision_point, chosen, details))

    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", False)
    for owner, name in ((jira_client, "get_http_client"), (defect_jira_service, "get_integration_http_client")):
        monkeypatch.setattr(owner, name, lambda *_scope: wire)
        monkeypatch.setattr(owner, "egress_block_reason", nothing, raising=False)
    for owner in (module, defect_jira_service):
        monkeypatch.setattr(owner, "resolve_jira_config", saved_config)
    monkeypatch.setattr("app.services.cache_service.bump_analytics_epoch", nothing)
    monkeypatch.setattr("app.services.defect_promoted_webhook.emit_defect_promoted", nothing)
    for name in ("mark_stage_running", "mark_stage_done", "broadcast_progress"):
        monkeypatch.setattr(box.agent, name, nothing)
    monkeypatch.setattr(box.agent, "log_decision", decide)
    async with database(m.TestRun, m.TestCase, m.Defect, m.AgentActionLedger, m.AIAnalysis, m.AIFeedback,
                        m.FailureCluster) as sessions:
        monkeypatch.setattr(module, "AsyncSessionLocal", sessions)
        async with sessions() as db:
            await db.execute(text("CREATE UNIQUE INDEX one_open ON defects (test_case_id) "
                                  "WHERE resolution_status = 'OPEN' AND test_case_id IS NOT NULL"))
            await db.commit()
        box.jira, box.sessions = jira, sessions
        box.project = await make_project(sessions)
        box.lead = await make_user(sessions, m.UserRole.QA_LEAD, box.project)
        async with running_app(sessions, monkeypatch, fake_redis) as box.web:
            yield box


@pytest.fixture
def policy_allows(monkeypatch):
    async def policy(**_asked: Any) -> dict[str, Any]:
        return {"requires_approval": False, "initial_status": ActionStatus.APPROVED, "policy_reasons": []}

    monkeypatch.setattr(module, "check_jira_ticket_creation_policy", policy)


@pytest.fixture
def filing_allowed(policy_allows, monkeypatch):
    """The policy lets the agent file, and Jira overlooks the fault that ``test_jira_takes_the_ticket...`` is about."""
    monkeypatch.setattr(fake_integrations, "adf_problems", lambda _document: [])


async def failing_run(desk: Any, *tests: str, project: Any = None) -> SimpleNamespace:
    """A run of the next day in which ``tests`` failed."""
    project = project or desk.project
    desk.runs += 1
    at = AT + timedelta(days=desk.runs)
    run = m.TestRun(id=uuid.uuid4(), project_id=project.id, build_number=f"b-{desk.runs}", status="FAILED", created_at=at)
    cases = {name: m.TestCase(id=uuid.uuid4(), test_run_id=run.id, test_name=name, test_fingerprint=f"fp-{name}",
                              status="FAILED", created_at=at) for name in tests}
    await save(desk.sessions, run, *cases.values())
    return SimpleNamespace(id=str(run.id), project=str(project.id), cases={name: str(case.id) for name, case in cases.items()})


async def triage(desk: Any, run: SimpleNamespace, **changed: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """What one pipeline over the run says about each failed test."""
    answer = await desk.agent.run({
        "pipeline_run_id": str(uuid.uuid4()), "project_id": run.project, "test_run_id": run.id, "confidence_threshold": 80,
        "analyses": {case: {**ANALYSIS, **changed.get(name, {})} for name, case in run.cases.items()}})
    names = {case: name for name, case in run.cases.items()}
    return {names[result["test_case_id"]]: result for result in answer["triage_results"]}


async def defects(desk: Any) -> list[m.Defect]:
    async with desk.sessions() as db:
        return list((await db.execute(select(m.Defect).order_by(m.Defect.signature_fingerprint, m.Defect.project_id))).scalars())


async def approve(desk: Any, defect: m.Defect) -> dict[str, Any]:
    answer = await desk.web.post(f"{DEEP}/defects/{defect.id}/review", json={"action": "approve"}, headers=auth(desk.lead))
    assert answer.status_code == 200, answer.text
    return answer.json()


# ── with today's policy a person decides ─────────────────────────────────────


async def test_a_ticket_waits_in_the_review_queue_and_nothing_reaches_jira(desk):
    told = await triage(desk, await failing_run(desk, "pays", "ships", "flakes"),
                        ships={"confidence_score": 49}, flakes={"is_flaky": True})
    assert {name: result["action"] for name, result in told.items()} == {
        "pays": "pending_review", "ships": "skipped", "flakes": "skipped"}
    assert told["pays"]["requires_approval"] is True
    [defect] = await defects(desk)
    assert (defect.resolution_status, defect.approval_status, defect.jira_ticket_id) == ("OPEN", "pending_review", None)
    queue = (await desk.web.get(f"{DEEP}/defects/pending-review", headers=auth(desk.lead))).json()
    assert [(item["defect_id"], item["policy_reasons"]) for item in queue["items"]] == [
        (str(defect.id), ["Jira ticket creation requires human approval"])]
    assert desk.jira.requests == []


async def test_the_next_failing_run_adds_to_the_open_defect_of_its_own_project(desk):
    elsewhere = await make_project(desk.sessions)
    for project in (elsewhere, desk.project, desk.project):
        run = await failing_run(desk, "pays", project=project)
        await triage(desk, run)
        await triage(desk, run)
    counted = {row.project_id: row.recurrence_count or 0 for row in await defects(desk)}
    assert counted == {elsewhere.id: 0, desk.project.id: 1}, "one defect each; a second look at one run adds nothing"


@pytest.mark.xfail(strict=True, reason=(
    "BUG: _mark_defect_pending_review stores the hold without the Jira project key and the run id the review route reads "
    "(defect_commander adds both), so approving 'Jira ticket creation requires human approval' files no ticket"))
async def test_approving_a_held_ticket_files_it(desk):
    await triage(desk, await failing_run(desk, "pays"))
    answer = await approve(desk, (await defects(desk))[0])
    assert list(desk.jira.issues) == ["QA-1"], answer["message"]


@pytest.mark.xfail(strict=True, reason=(
    "BUG: _mark_defect_pending_review overwrites whatever the defect's approval was, so a defect that a lead has approved "
    "is back in the review queue after the next failing run"))
async def test_an_approval_already_given_survives_the_next_failing_run(desk):
    await triage(desk, await failing_run(desk, "pays"))
    await approve(desk, (await defects(desk))[0])
    await triage(desk, await failing_run(desk, "pays"))
    assert [row.approval_status for row in await defects(desk)] == ["approved"]


@pytest.mark.xfail(strict=True, reason=(
    "BUG: run() counts only 'created', 'skipped' and exceptions, so held and refused tickets are in none of the numbers and "
    "'why was nothing filed?' has no answer: '0 ticket(s) created, 0 skipped, 0 error(s)'"))
@pytest.mark.parametrize("why", ["held for approval", "refused by Jira"])
async def test_the_trail_accounts_for_every_failure_that_got_no_ticket(why, desk, request):
    if why == "refused by Jira":
        request.getfixturevalue("filing_allowed")
        desk.jira.faults.append({"method": "POST", "path": "/rest/api/3/issue", "status": 400})
    await triage(desk, await failing_run(desk, "pays"))
    [(_point, _chosen, details)] = desk.trail
    counts = {name: value for name, value in details["context"].items() if isinstance(value, int) and "threshold" not in name}
    assert sum(counts.values()) == 1, details["rationale"]


# ── with a policy that lets the agent file ───────────────────────────────────


@pytest.mark.xfail(strict=True, reason=(
    "BUG: jira_client._adf_description writes a text node without text when there is no stack trace, and Jira answers 400. "
    "Triage, the defect commander and a promotion all pass stack_trace='', so none of their tickets could be filed"))
async def test_jira_takes_the_ticket_the_agent_writes(desk, policy_allows):
    told = (await triage(desk, await failing_run(desk, "pays")))["pays"]
    assert told["action"] == "created", told["error"]


@pytest.mark.parametrize(("own_key", "filed"), [(None, "QA-1"), ("OPS", "OPS-1")])
async def test_a_ticket_goes_to_the_projects_own_jira_project_and_is_linked(own_key, filed, desk, filing_allowed):
    async with desk.sessions() as db:
        (await db.get(m.Project, desk.project.id)).jira_project_key = own_key
        await db.commit()
    run = await failing_run(desk, "pays")
    told = (await triage(desk, run))["pays"]
    assert (told["action"], told["ticket_key"]) == ("created", filed)
    [(key, issue)] = desk.jira.issues.items()
    assert key == filed and "pays" in issue["fields"]["summary"]
    body = str(issue["fields"]["description"])
    assert "Checkout reads a null cart" in body and "Guard the cart, Add a test" in body and f"/runs/{run.id}" in body
    [defect] = await defects(desk)
    assert (defect.jira_ticket_url, defect.approval_status) == (f"https://jira.fake.test/browse/{filed}", "executed")


@pytest.mark.xfail(strict=True, reason=(
    "BUG: triage stores Jira's internal number in Defect.jira_ticket_id (ticket_id instead of ticket_key); every other "
    "writer stores the key, and the Jira webhook looks the defect up by key"))
async def test_a_ticket_that_is_resolved_in_jira_closes_its_defect(desk, filing_allowed):
    await triage(desk, await failing_run(desk, "pays"))
    async with desk.sessions() as db:
        said = await feedback_service.jira_resolution_webhook(
            db, {"issue": {"key": "QA-1", "fields": {"status": {"name": "Done"}}}})
        await db.commit()
    assert [row.resolution_status for row in await defects(desk)] == ["RESOLVED"], said["message"]


async def test_a_ticket_jira_refused_is_filed_once_by_a_later_attempt(desk, filing_allowed):
    desk.jira.faults.append({"method": "POST", "path": "/rest/api/3/issue", "status": 400})
    run = await failing_run(desk, "pays")
    first = (await triage(desk, run))["pays"]
    assert first["action"] == "created_jira_failed" and "400" in first["error"]
    assert [(row.resolution_status, row.jira_ticket_id) for row in await defects(desk)] == [("OPEN", None)]
    again, later = [(await triage(desk, run))["pays"] for _ in range(2)]
    assert (again["action"], again["ticket_key"], later["action"]) == ("jira_retry", "QA-1", "existing")
    assert list(desk.jira.issues) == ["QA-1"] and len(await defects(desk)) == 1


async def test_one_failure_that_cannot_be_triaged_does_not_cost_the_others_their_ticket(desk, filing_allowed):
    run = await failing_run(desk, "pays", "ships")
    run.cases = {"broken": "not-an-id", **run.cases}
    told = await triage(desk, run)
    assert {name: result["action"] for name, result in told.items()} == {"broken": "error", "pays": "created", "ships": "created"}
    assert [(point, chosen) for point, chosen, _ in desk.trail] == [("triage_ticket", "error"), ("triage_gate", "created_2")]
    assert desk.trail[0][2]["test_case_id"] == "not-an-id" and desk.trail[1][2]["context"]["errors"] == 1
    assert set(desk.jira.issues) == {"QA-1", "QA-2"}


async def test_a_call_ledger_that_cannot_be_read_at_the_start_does_not_stop_the_step(desk, filing_allowed, monkeypatch):
    async def unreadable(**_asked: Any) -> dict[str, Any]:
        raise ConnectionError("connection reset")

    monkeypatch.setattr(module, "prior_tool_calls", unreadable)
    assert (await triage(desk, await failing_run(desk, "pays")))["pays"]["ticket_key"] == "QA-1"
