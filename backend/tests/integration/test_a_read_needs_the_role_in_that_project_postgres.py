"""What a project keeps for a role is read only by those who hold that role THERE.

A route names the role it needs with ``require_role``, which reads the instance role. On a
read the project guards then asked only for a membership, so a QA lead of the instance who
is a viewer in one project read what that project keeps for its leads. A write has held the
caller to their role in the project since 2026-11-18; now a read does too.

Real app, real PostgreSQL and Redis. The first tests put a marked row behind each such read
and look for the mark in the answer. The last one asks every GET route of the app that has
a role minimum, so a new one is held to the rule without anyone naming it here.

Uses ``tests/integration/defect_w06_world.py``. Requires ``TESTLOOKUP_POSTGRES_TEST_DSN``
migrated to head and ``REDIS_URL``.
"""
from __future__ import annotations

import re
import secrets
import uuid

import pytest
from sqlalchemy import delete

from tests.integration.defect_w06_world import NOW, defect_world
from tests.integration.test_access_follows_the_current_role_postgres import (
    _drop_cached_clients,
    _key,
    _person,
    _project_role,
    _the_apps_own_redis,
)

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

NO_SUCH_ID = "00000000-0000-0000-0000-000000000000"
LADDER = ("VIEWER", "TESTER", "QA_ENGINEER", "QA_LEAD", "ADMIN")
FOR_THIS_PROJECT = re.compile(r"for this project|in this project")

#: Each read a project keeps for a role: its minimum, its path, its parameters, and the mark it returns.
MARKED_READS = {
    "agent actions": ("QA_LEAD", "/projects/{project_id}/agent-actions", (), "action"),
    "the Bitbucket connection": ("QA_LEAD", "/projects/{project_id}/bitbucket/bitbucket_cloud", (), "bitbucket"),
    "pull request measures": ("QA_LEAD", "/projects/{project_id}/change-requests/measures", (), None),
    "project observability": ("QA_LEAD", "/audit-dashboard/observability/{project_id}", (), None),
    "audit events": ("QA_LEAD", "/audit-dashboard/events", ("project_id",), "access"),
    "the audit log export": ("QA_LEAD", "/test-management/audit/export", ("project_id",), "audit"),
    "the case history export": ("QA_LEAD", "/test-management/cases/history/export", ("project_id",), "case"),
    "promoted defects": ("QA_LEAD", "/deep-investigate/defects/pending-review", ("project_id",), "defect"),
    "probe history": ("QA_LEAD", "/integration-health/history/github", ("project_id",), "probe"),
    "tier comparisons": ("QA_LEAD", "/ai-eval/tier-comparison/runs", ("project_id",), "tier"),
    "reviewer quality": ("QA_LEAD", "/ai-eval/reviewer-quality/runs", ("project_id",), "reviewer"),
    "shadow pairs": ("QA_LEAD", "/ai-eval/shadow-pairs", ("project_id",), None),
    "search usage": ("QA_LEAD", "/search/usage", ("project_id",), None),
    "the Jira projects": ("QA_ENGINEER", "/projects/{project_id}/defects/jira/metadata", (), "jira"),
    "the analysis report": ("QA_ENGINEER", "/projects/{project_id}/reports/analysis", (), "test"),
    "a stored analysis": ("QA_ENGINEER", "/analyze/{test_case_id}", (), "analysis"),
    "triage evidence": ("QA_ENGINEER", "/analyze/{test_case_id}/triage-evidence", (), None),
}

#: GET routes with a role minimum that answer about the installation, or about the caller. They name no project;
#: a row of a project in an answer is limited by the handler (``test_a_lead_reads_the_settings_changes_of_...``,
#: ``test_the_list_of_integrations_...`` and ``test_the_access_history_...``).
OF_THE_INSTALLATION = {
    "/ai-eval/agent-stack-release-gate/runs", "/ai-eval/baselines", "/ai-eval/dashboard", "/ai-eval/datasets",
    "/ai-eval/drift", "/ai-eval/gates/{checksum}", "/ai-eval/label-health", "/ai-eval/report-cycles",
    "/ai-eval/report-cycles/readiness", "/ai-eval/runs", "/ai-eval/runs/{eval_run_id}",
    "/audit-dashboard/categories", "/integration-health/status", "/integration-health/trends", "/keys",
    "/performance/budgets", "/performance/observed", "/performance/search-config",
    "/reports/email-trends/availability", "/settings/ai", "/settings/ai/embedding-index",
    "/settings/ai/ml/status", "/settings/ai/model-status", "/settings/audit-log", "/settings/flags",
    "/settings/integrations", "/settings/integrations/health", "/settings/mfa-policy", "/settings/smtp",
    "/settings/storage", "/users", "/users/{user_id}", "/users/{user_id}/access-audit",
    "/users/{user_id}/memberships",
}


async def _seed(w, monkeypatch):
    """One marked row in project P behind each read; what fills a path's ids."""
    from app.core.config import settings
    from app.models import postgres as m
    from app.services import defect_jira_service

    names = ("action", "bitbucket", "access", "audit", "case", "defect", "probe", "tier", "jira", "test", "analysis",
             "github")
    w.mark = {name: f"mark{number}x{secrets.token_hex(5)}" for number, name in enumerate(names)}
    case_id, action_id, managed_id, plan_id, run_id, item_id, result_id, hook_id = (uuid.uuid4() for _ in range(8))
    async with w.sessions.begin() as db:
        test_id = await w.case(db, test_name=f"test_{w.mark['test']}", error_message="AssertionError: boom")
        await w.defect(db, title=w.mark["defect"], approval_status="pending_review")
        change = m.ChangeRequest(
            project_id=w.P, provider="github", repository="o/r", number=7, title="A change", author_login="someone",
            url="https://example.test/7", state="open", base_branch="main", head_sha="b" * 40,
        )
        quality = m.AIEvalReviewerQuality(
            id=uuid.uuid4(), project_id=w.P, agent_id="agent.reviewer.v1", source="scheduled", status="pass",
            manifest_checksum_sha256="d" * 64, window_started_at=NOW, window_ended_at=NOW, evaluated_at=NOW,
        )
        w.mark["reviewer"] = str(quality.id)  # the row has no text of its own
        db.add_all([
            change,
            m.AIAnalysis(
                test_case_id=test_id, root_cause_summary=w.mark["analysis"], failure_category="PRODUCT_BUG",
                confidence_score=77, llm_provider="x", llm_model="y", requires_human_review=False,
            ),
            m.AgentActionLedger(
                id=action_id, project_id=w.P, test_run_id=w.run_r, action_type="file_defect", target_type="defect",
                target_id="t", status="pending_review", idempotency_key=uuid.uuid4().hex, request_sha256="a" * 64,
                request_payload={"title": w.mark["action"], "rationale": "why"},
            ),
            m.BitbucketIntegration(
                project_id=w.P, provider="bitbucket_cloud", api_base="https://api.bitbucket.org/2.0",
                repository=f"team/{w.mark['bitbucket']}", token_ciphertext="x",
            ),
            m.GitHubIntegration(
                project_id=w.P, enabled=True, repo_owner="team", repo_name=w.mark["github"],
            ),
            m.IntegrationProbeResult(
                provider="github", scope_key=str(w.P), status="down", message=w.mark["probe"],
            ),
            m.AIEvalGateRun(
                change_id=w.mark["tier"], gate_type="tier_comparison", manifest_checksum_sha256=secrets.token_hex(32),
                status="passed", manifest={}, project_id=w.P, agent_id="agent.summary.v1", sample_count=5,
            ),
            quality,
            m.AccessAuditLog(
                actor_user_id=w.admin_id, actor_name=w.mark["access"], target_user_id=w.member_id, project_id=w.P,
                action="role_changed", before_value={"role": "VIEWER"}, after_value={"role": "QA_ENGINEER"},
            ),
            m.ManagedTestCase(
                id=managed_id, project_id=w.P, title=w.mark["case"], status="draft", author_id=w.member_id,
            ),
            m.TestCaseAuditLog(
                entity_type="test_case", entity_id=managed_id, project_id=w.P, action="created",
                actor_id=w.member_id, actor_name="someone", details=w.mark["audit"], new_values={"title": "x"},
            ),
            m.TestPlan(id=plan_id, project_id=w.P, name="A plan"),
            m.WebhookSubscription(
                id=hook_id, project_id=w.P, name="hook", events=["run.completed"],
                target_url="https://example.test/hook",
            ),
        ])
        await db.flush()
        db.add(m.TestCaseVersion(
            test_case_id=managed_id, version=1, title=w.mark["case"], status="draft", changed_by_id=w.member_id,
            change_type="created",
        ))
        db.add(m.TestPlanRun(id=run_id, project_id=w.P, plan_id=plan_id, number=1, name="Run 1", source="person"))
        await db.flush()
        db.add(m.TestPlanRunItem(
            id=item_id, run_id=run_id, test_case_id=managed_id, case_title=w.mark["case"], case_version=1,
            status="failed", result_count=1,
        ))
        await db.flush()
        db.add(m.TestPlanRunResult(
            id=result_id, run_item_id=item_id, number=1, status="failed", source="person", recorded_at=NOW,
        ))

    # Jira is configured and its answer is already cached, so no call leaves the machine.
    async def jira(db):
        return {"enabled": True, "domain": "jira.example.test", "email": "a@example.test", "api_token": "t",
                "default_project_key": "SHOP"}

    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", False)
    monkeypatch.setattr(defect_jira_service, "resolve_jira_config", jira)
    monkeypatch.setattr(defect_jira_service, "_metadata_cache", {})
    defect_jira_service._metadata_cache_put(
        {"projects": [{"key": "SHOP", "name": w.mark["jira"]}], "issue_types": ["Bug"]}
    )
    w.managed_id = managed_id
    w.ids = {
        "project_id": w.P, "run_id": w.run_r, "test_run_id": w.run_r, "test_case_id": test_id, "release_id": w.R,
        "case_id": managed_id, "user_id": w.member_id, "provider": "bitbucket_cloud", "action_id": action_id,
        "change_request_id": change.id, "plan_run_id": run_id, "result_id": result_id, "subscription_id": hook_id,
    }


@pytest.fixture
async def world(monkeypatch):
    from app.models.postgres import IntegrationProbeResult, TestCaseAuditLog

    _the_apps_own_redis(monkeypatch)
    async with defect_world() as w:
        await _seed(w, monkeypatch)
        try:
            yield w
        finally:
            async with w.sessions.begin() as db:  # these rows outlive their project
                await db.execute(delete(IntegrationProbeResult).where(IntegrationProbeResult.scope_key == str(w.P)))
                await db.execute(delete(TestCaseAuditLog).where(TestCaseAuditLog.entity_id == w.managed_id))
    await _drop_cached_clients()


def _path(w, template):
    return "/api/v1" + re.sub(r"\{(\w+)(?::[^}]*)?\}", lambda m: str(w.ids.get(m.group(1), NO_SUCH_ID)), template)


def _marks(w, response):
    return {name for name, mark in w.mark.items() if mark in response.text}


async def _read(w, name, headers, *, name_the_project=True):
    _, template, params, _ = MARKED_READS[name]
    asked = {key: str(w.ids[key]) for key in params} if name_the_project else {}
    return await w.client.get(_path(w, template), params=asked, headers=headers)


@pytest.mark.parametrize("name", MARKED_READS)
async def test_a_role_on_the_instance_does_not_read_what_a_project_keeps_for_that_role(world, name):
    w = world
    floor, _, params, mark = MARKED_READS[name]
    elsewhere = await _person(w, floor, P="VIEWER", Q=floor)
    here = await _person(w, floor, P=floor)

    for headers in (w.jwt(here), await _key(w, here, w.P), w.admin):
        if floor == "QA_LEAD" and "X-API-Key" in headers:
            continue  # most of these routes are closed to a project's key, whoever owns it
        served = await _read(w, name, headers)
        assert served.status_code == 200, served.text
        assert mark is None or mark in _marks(w, served), served.text[:400]

    for headers in (w.jwt(elsewhere), await _key(w, elsewhere, w.P)):
        refused = await _read(w, name, headers)
        assert refused.status_code == 403, (refused.status_code, refused.text[:200])
        assert not _marks(w, refused)
        if params:  # "every project of mine" is every project in which the caller holds the role
            across = await _read(w, name, headers, name_the_project=False)
            assert not _marks(w, across), across.text[:400]

    # The role is asked for on every request: lowered now, refused next.
    await _project_role(w, here, "VIEWER")
    lowered = await _read(w, name, w.jwt(here))
    assert lowered.status_code == 403 and not _marks(w, lowered)


async def test_a_list_across_projects_still_holds_the_projects_the_caller_leads(world):
    w = world
    lead = w.jwt(await _person(w, "QA_LEAD", P="QA_LEAD", Q="VIEWER"))
    for name in ("audit events", "promoted defects"):
        assert MARKED_READS[name][3] in _marks(w, await _read(w, name, lead, name_the_project=False)), name


async def test_the_list_of_integrations_names_those_of_the_projects_the_caller_leads(world):
    w = world

    async def named(in_project):
        headers = w.jwt(await _person(w, "QA_LEAD", P=in_project, Q="QA_LEAD"))
        answer = await w.client.get("/api/v1/integration-health/status", params={"scope": "all"}, headers=headers)
        assert answer.status_code == 200, answer.text
        return str(w.P) in {row.get("project_id") for row in answer.json()}

    assert await named("QA_LEAD") is True
    assert await named("VIEWER") is False


async def test_the_access_history_of_a_person_is_read_by_the_leads_of_the_project(world):
    from app.models.postgres import AccessAuditLog

    w = world
    everywhere = await _person(w, "QA_LEAD", P="QA_LEAD", Q="QA_LEAD")
    here = await _person(w, "QA_LEAD", P="VIEWER", Q="QA_LEAD")
    async with w.sessions.begin() as db:
        for project_id, who in ((w.Q, "in Q"), (None, "on the instance")):
            db.add(AccessAuditLog(
                actor_user_id=w.admin_id, actor_name=f"{w.tag} {who}", target_user_id=w.member_id,
                project_id=project_id, action="role_changed",
            ))

    async def seen(headers):
        url = f"/api/v1/users/{w.member_id}/access-audit"
        answer = await w.client.get(url, params={"limit": 200}, headers=headers)
        assert answer.status_code == 200, answer.text
        return {label for label, text in (("P", w.mark["access"]), ("Q", f"{w.tag} in Q"),
                                          ("instance", f"{w.tag} on the instance")) if text in answer.text}

    assert await seen(w.admin) == {"P", "Q", "instance"}
    # A project both share is needed as before, so make the member one of Q as well.
    from app.models.postgres import ProjectMember
    async with w.sessions.begin() as db:
        db.add(ProjectMember(project_id=w.Q, user_id=w.member_id, role="QA_ENGINEER"))
    assert await seen(w.jwt(everywhere)) == {"P", "Q"}
    assert await seen(w.jwt(here)) == {"Q"}


# ── every route ─────────────────────────────────────────────────────────────


def _get_routes_with_a_minimum():
    """``(path below /api/v1, minimum, names of its query parameters)`` of each GET route that states a role."""
    from fastapi.routing import APIRoute

    from app.core.deps import _MIN_ROLE_ATTR
    from app.main import app

    def minimums(dependant):
        role = getattr(dependant.call, _MIN_ROLE_ATTR, None)
        if role is not None:
            yield role.value
        for child in dependant.dependencies:
            yield from minimums(child)

    for route in app.routes:
        if not isinstance(route, APIRoute) or "GET" not in route.methods:
            continue
        floor = max(minimums(route.dependant), key=LADDER.index, default="VIEWER")
        if floor not in ("VIEWER", "ADMIN"):  # a viewer meets the first everywhere; only an administrator the last
            yield route.path.removeprefix("/api/v1"), floor, {p.name for p in route.dependant.query_params}


async def test_every_get_route_with_a_role_minimum_asks_for_it_in_the_project(world):
    w = world
    routes = list(_get_routes_with_a_minimum())
    assert {path for path, _, _ in routes} >= OF_THE_INSTALLATION, "a route of the list is gone: take it out"
    people = {
        floor: (w.jwt(await _person(w, floor, P="VIEWER", Q=floor)), w.jwt(await _person(w, floor, P=floor)))
        for floor in LADDER[1:4]
    }
    held, answered_anyway, not_reached = [], [], []
    for path, floor, params in routes:
        elsewhere, here = people[floor]
        asked = {key: str(w.ids[key]) for key in params & {"project_id", "run_id", "test_run_id"}}
        low = await w.client.get(_path(w, path), params=asked, headers=elsewhere)
        across = await w.client.get(_path(w, path), headers=elsewhere)
        # No mark of P reaches them, on any route, whether or not the request names P.
        assert not _marks(w, low) and not _marks(w, across), path
        if path in OF_THE_INSTALLATION:
            continue
        if low.status_code != 403 or not FOR_THIS_PROJECT.search(low.text):
            answered_anyway.append((path, low.status_code, low.text[:120]))
        # Proof that the refusal was about the role: the same request passes the guard for a holder of it.
        right = await w.client.get(_path(w, path), params=asked, headers=here)
        (held if right.status_code in (200, 422) else not_reached).append((path, right.status_code))

    assert not answered_anyway, (
        "read with a role minimum, and answered to someone who does not hold that role in the project. Name the "
        "project through a guard of app.core.deps, or list the route under OF_THE_INSTALLATION if it returns "
        f"nothing of a single project: {answered_anyway}"
    )
    assert not not_reached, f"seed a row in _seed so the guard is really asked: {not_reached}"
    assert len(held) >= 25, held
