"""From a failure to a ticket: cluster previews and duplicates, the tracker ticket, suspect commits, duplicate cases.

A person follows these routes from a failed run to a filed defect. What they are shown must come from their own
project, and a step that cannot be finished must say why and leave the defects as they were.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.config import settings
from app.models.postgres import (
    AIAnalysis,
    AIFeedback,
    DeepFinding,
    Defect,
    DuplicateTestCaseCandidate,
    FailureCluster,
    GitHubIntegration,
    ManagedTestCase,
    Release,
    RunCommitRange,
    TestCase as CaseRow,
    TestRun as RunRow,
    UserRole,
)
from app.routers import commit_attribution, deep_investigation, integrations
from app.services import cluster_service, commit_attribution_service, defect_triage_service, github_target
from app.services.action_policy import ActionStatus
from app.services.jira_client import JiraUnavailable
from tests.routers.deployed_app import deployed_app
from tests.routers.router_app import auth, database, make_project, make_user, save

DEEP = "/api/v1/deep-investigate"
AT = datetime(2026, 5, 4, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
async def sessions():
    async with database(
        RunRow, CaseRow, FailureCluster, DeepFinding, Defect, AIAnalysis, AIFeedback, RunCommitRange,
        GitHubIntegration, ManagedTestCase, DuplicateTestCaseCandidate, Release,
    ) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with deployed_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def world(sessions):
    """A failed run of the caller's project, and a person of another project."""
    project, foreign = [await make_project(sessions) for _ in range(2)]
    run = await save(sessions, RunRow(
        id=uuid.uuid4(), project_id=project.id, build_number="41", status="FAILED", created_at=AT,
    ))
    people = {role: auth(await make_user(sessions, role, project)) for role in
              (UserRole.VIEWER, UserRole.QA_ENGINEER, UserRole.QA_LEAD)}
    return SimpleNamespace(
        project=project, foreign=foreign, run=run, viewer=people[UserRole.VIEWER],
        engineer=people[UserRole.QA_ENGINEER], lead=people[UserRole.QA_LEAD],
        stranger=auth(await make_user(sessions, UserRole.QA_LEAD, foreign)),
    )


def _cluster(run, name, label, **values):
    return FailureCluster(**{
        "id": uuid.uuid4(), "test_run_id": run.id, "cluster_id": name, "label": label, "size": 1,
        "member_test_ids": [], "created_at": AT, **values,
    })


def _case(run, name, **values):
    return CaseRow(**{
        "id": uuid.uuid4(), "test_run_id": run.id, "test_name": name, "status": "FAILED", "test_fingerprint": name,
        "created_at": AT, **values,
    })


async def _rows(sessions, model):
    async with sessions() as db:
        return list((await db.execute(select(model))).scalars())


# ── what a cluster could become ──────────────────────────────────────────────


async def test_the_grouping_preview_of_a_run_is_bounded_and_hidden_from_other_projects(client, world, monkeypatch):
    asked = []

    async def _pre_scan(_db, run, *, limit):  # the grouping itself is PostgreSQL SQL
        asked.append((run.id, limit))
        return {"run_id": run.id, "measured": False, "failing_results": 0, "groups_total": 0, "groups": [],
                "grouped_by": "error_signature", "refinement": "signature_only", "refinement_note": "n"}

    monkeypatch.setattr(deep_investigation.deep_insights, "pre_scan", _pre_scan)
    url = f"{DEEP}/{world.run.id}/pre-scan"

    assert (await client.get(f"{url}?limit=0", headers=world.viewer)).status_code == 422
    hidden = await client.get(f"{url}?limit=5", headers=world.stranger)
    assert (hidden.status_code, asked) == (404, [])
    shown = await client.get(f"{url}?limit=5", headers=world.viewer)

    assert (shown.status_code, shown.json()["measured"], asked) == (200, False, [(world.run.id, 5)])


async def test_a_cluster_the_run_does_not_have_cannot_be_drafted_or_promoted(client, sessions, world):
    other_run = await save(sessions, RunRow(id=uuid.uuid4(), project_id=world.project.id, build_number="40"))
    await save(sessions, _cluster(other_run, "cl_009", "Belongs to the run before"))
    base = f"{DEEP}/{world.run.id}/clusters/cl_009"

    draft = await client.get(f"{base}/defect-candidate", headers=world.viewer)
    promoted = await client.post(f"{base}/promote", headers=world.engineer, json={"title": "Card declined"})

    for answer in (draft, promoted):
        assert (answer.status_code, answer.json()["detail"]) == (404, f"Cluster cl_009 not found for run {world.run.id}")
    assert await _rows(sessions, Defect) == []


@pytest.fixture
def duplicates(client, monkeypatch):
    """The real check; SQLite needs the run id as a UUID where PostgreSQL also accepts its text."""
    real = cluster_service.check_duplicate

    async def _typed(run_id, cluster_id, db):
        return await real(uuid.UUID(run_id), cluster_id, db)

    monkeypatch.setattr(cluster_service, "check_duplicate", _typed)

    async def ask(world, who=None, cluster="cl_001"):
        return await client.get(
            f"{DEEP}/{world.run.id}/clusters/{cluster}/duplicate-check", headers=who or world.viewer,
        )

    return ask


async def test_the_duplicate_check_lists_the_projects_live_defects_closest_first(duplicates, sessions, world):
    def defect(title, project=None, status="OPEN", **values):
        return Defect(id=uuid.uuid4(), project_id=(project or world.project).id, title=title,
                      resolution_status=status, **values)

    await save(
        sessions, _cluster(world.run, "cl_001", "Checkout payment timeout"),
        defect("Checkout payment timeout again", jira_ticket_id="QA-7", severity="HIGH"),
        defect("Payment timeout", status="IN_PROGRESS"),
        defect("Login page is blank"),
        defect("Checkout payment timeout", status="RESOLVED"),
        defect("Checkout payment timeout", project=world.foreign),
    )

    found = (await duplicates(world)).json()

    assert (found["cluster_label"], found["has_likely_duplicate"]) == ("Checkout payment timeout", True)
    assert [(d["title"], d["similarity"], d["jira_ticket_id"]) for d in found["potential_duplicates"]] == [
        ("Checkout payment timeout again", 0.75, "QA-7"), ("Payment timeout", 0.67, None),
    ]
    assert (await duplicates(world, world.stranger)).status_code == 404
    unknown = await duplicates(world, cluster="cl_404")
    assert (unknown.status_code, "cl_404 not found" in unknown.json()["detail"]) == (404, True)


@pytest.mark.xfail(
    strict=True,
    reason="product bug: app/services/cluster_service.py:75 finds an empty title inside every label, so one open defect "
    "without a title makes every cluster of the project a 'likely duplicate' with similarity 0",
)
async def test_a_defect_without_a_title_is_not_a_likely_duplicate_of_everything(duplicates, sessions, world):
    await save(
        sessions, _cluster(world.run, "cl_001", "Checkout payment timeout"),
        Defect(id=uuid.uuid4(), project_id=world.project.id, title=None, resolution_status="OPEN"),
    )

    found = (await duplicates(world)).json()

    assert (found["potential_duplicates"], found["has_likely_duplicate"]) == ([], False)


async def test_a_defect_somebody_already_approved_keeps_its_first_approver(client, sessions, world):
    first = uuid.uuid4()
    defect = await save(sessions, Defect(
        id=uuid.uuid4(), project_id=world.project.id, title="Card declined", resolution_status="OPEN",
        approval_status=ActionStatus.APPROVED.value, approved_by=first,
    ))

    for body in ({"action": "approve"}, {"action": "reject", "reason": "not a defect"}):
        answer = await client.post(f"{DEEP}/defects/{defect.id}/review", headers=world.lead, json=body)
        assert (answer.status_code, answer.json()["detail"]) == (
            404, "Defect not found or not in pending_review status.",
        )

    [stored] = await _rows(sessions, Defect)
    assert (stored.approval_status, stored.approved_by, stored.resolution_status) == ("approved", first, "OPEN")


# ── the tracker ticket ───────────────────────────────────────────────────────


async def test_the_ticket_preview_shows_the_newest_failure_and_how_often_it_happened(client, sessions, world):
    older = await save(sessions, RunRow(id=uuid.uuid4(), project_id=world.project.id, build_number="40"))
    foreign_run = await save(sessions, RunRow(id=uuid.uuid4(), project_id=world.foreign.id, build_number="7"))
    await save(
        sessions,
        _case(older, "pays", error_message="old error", created_at=AT - timedelta(days=1)),
        _case(world.run, "pays", error_message="card was declined", suite_name="checkout"),
        _case(world.run, "logs in", status="PASSED"),
        _case(foreign_run, "theirs", error_message="another project's error"),
    )
    url = f"/api/v1/projects/{world.project.id}/defects/jira/preview"

    shown = await client.get(f"{url}?fingerprint=pays", headers=world.viewer)

    assert shown.status_code == 200, shown.text
    body = shown.json()
    assert (body["test_name"], body["suite_name"], body["error_message"]) == ("pays", "checkout", "card was declined")
    assert (body["latest_run_id"], body["occurrences"]["failing_runs"]) == (str(world.run.id), 2)
    assert "card was declined" in body["description"]
    refused = {
        "": 422,  # neither a test nor a cluster was named
        "?fingerprint=logs in": 404,  # it never failed
        "?fingerprint=theirs": 404,
        "?cluster_id=cl_404": 404,
    }
    assert {q: (await client.get(url + q, headers=world.viewer)).status_code for q in refused} == refused
    assert (await client.get(f"{url}?fingerprint=pays", headers=world.stranger)).status_code == 403


@pytest.mark.parametrize("twin", ["is open", "was closed meanwhile", "is unknown: the defect has no test any more"])
async def test_a_reopen_the_database_refuses_names_the_open_defect_of_that_test_if_there_is_one(
    client, sessions, world, monkeypatch, twin
):
    case = await save(sessions, _case(world.run, "pays"))
    defect = await save(sessions, Defect(
        id=uuid.uuid4(), project_id=world.project.id, title="Card declined", resolution_status="RESOLVED",
        test_case_id=None if "no test" in twin else case.id,
    ))
    other = await save(sessions, Defect(
        id=uuid.uuid4(), project_id=world.project.id, title="Same test", test_case_id=case.id,
        resolution_status="OPEN" if twin == "is open" else "CLOSED",
    ))
    await save(sessions, Defect(id=uuid.uuid4(), project_id=world.project.id, title="No test", resolution_status="OPEN"))

    async def _refused_by_the_index(*_args, **_kwargs):
        raise IntegrityError("UPDATE defects", {}, Exception('unique constraint "ix_defects_test_case_open_unique"'))

    monkeypatch.setattr(defect_triage_service, "update_defect", _refused_by_the_index)

    answer = await client.patch(
        f"/api/v1/projects/{world.project.id}/defects/{defect.id}", headers=world.engineer,
        json={"resolution_status": "OPEN"},
    )

    assert answer.status_code == 409, answer.text
    detail = answer.json()["detail"]
    assert (detail["code"], detail["defect_id"]) == (
        defect_triage_service.REOPEN_CONFLICT, str(other.id) if twin == "is open" else None)
    assert "already has an open defect" in detail["message"]
    assert next(d for d in await _rows(sessions, Defect) if d.id == defect.id).resolution_status == "RESOLVED"


@pytest.fixture
def tracker(client, monkeypatch):
    """A tracker that is configured when the request arrives; ``error`` is what filing the issue then raises."""
    state = SimpleNamespace(error=None, filed=[])

    async def _config(_db):
        return {"enabled": True}

    async def _available(_cfg):
        return None

    async def _key(_db, _project_id, _user, requested, *, cfg):
        return requested

    async def _policy(**_facts):
        return {"initial_status": ActionStatus.APPROVED, "policy_reasons": []}

    async def _create(**issue):
        if state.error:
            raise state.error
        state.filed.append(issue)
        return {"ticket_id": "1", "ticket_key": "QA-1", "ticket_url": "https://jira.example.test/browse/QA-1"}

    monkeypatch.setattr(integrations, "resolve_jira_config", _config)
    monkeypatch.setattr(integrations, "jira_unavailable_reason", _available)
    monkeypatch.setattr(integrations, "resolve_jira_project_key", _key)
    monkeypatch.setattr(integrations, "check_jira_ticket_creation_policy", _policy)
    monkeypatch.setattr(integrations, "create_jira_issue", _create)
    return state


def _ticket(case_id, run_id):
    return {"project_key": "QA", "test_case_id": str(case_id), "test_name": "typed by the client",
            "run_id": str(run_id), "ai_summary": "Declined", "recommended_action": "Retry"}


async def test_a_ticket_is_filed_with_the_stored_failure_and_only_for_the_callers_project(
    client, sessions, world, tracker
):
    case = await save(sessions, _case(world.run, "pays", error_message="card was declined"))
    body = _ticket(case.id, world.run.id)

    refused = await client.post("/api/v1/integrations/jira", headers=world.stranger, json=body)
    assert (refused.status_code, tracker.filed) == (403, [])
    filed = await client.post("/api/v1/integrations/jira", headers=world.engineer, json=body)

    assert (filed.status_code, filed.json()["ticket_key"]) == (200, "QA-1"), filed.text
    [issue] = tracker.filed
    assert (issue["test_name"], issue["stack_trace"]) == ("pays", "card was declined")
    assert issue["dashboard_link"].endswith(f"/runs/{world.run.id}/tests/{case.id}")


async def test_no_ticket_is_filed_for_a_test_that_is_unknown_or_has_lost_its_run(client, sessions, world, tracker):
    orphan = await save(sessions, _case(SimpleNamespace(id=uuid.uuid4()), "left behind"))

    for case_id in (uuid.uuid4(), orphan.id):
        answer = await client.post(
            "/api/v1/integrations/jira", headers=world.engineer, json=_ticket(case_id, world.run.id),
        )
        assert (answer.status_code, answer.json()["detail"]) == (404, "Test case not found")
    assert tracker.filed == []


async def test_a_tracker_switched_off_while_filing_says_so_in_its_own_sentence(client, sessions, world, tracker):
    case = await save(sessions, _case(world.run, "pays"))
    tracker.error = JiraUnavailable("disabled")

    answer = await client.post(
        "/api/v1/integrations/jira", headers=world.engineer, json=_ticket(case.id, world.run.id),
    )

    assert (answer.status_code, answer.json()["detail"]) == (
        503, "Jira is unavailable: the Jira integration is disabled in Settings › Integrations.",
    )


# ── suspect commits ──────────────────────────────────────────────────────────


def _commit(sha, author, *files):
    return {"sha": sha, "author": author, "message": f"Change {sha}", "files": list(files)}


async def _range(sessions, run, *commits):
    await save(sessions, RunCommitRange(
        run_id=run.id, project_id=run.project_id, source="supplied", base_source="supplied", base_commit="a0",
        head_commit="f0", commits=list(commits), resolved_at=AT,
    ))


async def test_suspects_are_the_commits_that_touched_the_failing_test_first(client, sessions, world):
    logs_in = _case(world.run, "logs in", class_name="shop.login.LoginTest")
    await save(
        sessions, logs_in, _case(world.run, "pays", class_name="shop.checkout.CheckoutTest"),
        _cluster(world.run, "cl_2", "Login fails", member_test_ids=[str(logs_in.id)]),
    )
    await _range(
        sessions, world.run, _commit("c1", "cy", "src/login/login.py"),
        _commit("c2", "ana", "src/checkout/checkout.py"), _commit("c3", "bo", "docs/readme.md"),
    )
    url = f"/api/v1/runs/{world.run.id}/suspects"

    of_test, of_cluster, of_run = [(await client.get(url, params=asked, headers=world.viewer)).json()
                                   for asked in ({"fingerprint": "pays"}, {"cluster_id": "cl_2"}, {})]

    assert (of_test["available"], of_test["base_commit"]) == (True, "a0")
    assert [found["target_test_count"] for found in (of_test, of_cluster, of_run)] == [1, 1, 2]
    # The newest commit changed only the documentation, so an older one leads.
    assert [(s["sha"], s["rationale"]["overlapping_files"]) for s in of_test["suspects"]] == [
        ("c2", ["src/checkout/checkout.py"]), ("c3", []), ("c1", []),
    ]
    assert of_test["suspects"][0]["score"] > of_test["suspects"][1]["score"]
    assert [s["sha"] for s in of_cluster["suspects"]] == ["c1", "c3", "c2"]
    assert (await client.get(url, headers=world.stranger)).status_code == 404


@pytest.mark.xfail(
    strict=True,
    reason="product bug: app/services/commit_attribution_service.py:1186 negates recency_rank (1 = newest), so of two "
    "suspects with the same score the OLDER commit is listed first; the documented tie-break is recency",
)
async def test_of_two_equal_suspects_the_newer_commit_comes_first(client, sessions, world):
    await save(sessions, _case(world.run, "pays", class_name="shop.checkout.CheckoutTest"))
    touched = "src/checkout/checkout.py"
    # c1 earns for its author's second change what c3 earns for being two commits newer.
    await _range(
        sessions, world.run, _commit("c1", "ana", touched), _commit("c2", "ana", touched),
        _commit("c3", "bo", touched), _commit("c4", "cy", "docs/readme.md"),
    )

    found = (await client.get(f"/api/v1/runs/{world.run.id}/suspects", headers=world.viewer)).json()

    scores = {s["sha"]: s["score"] for s in found["suspects"]}
    assert scores["c1"] == scores["c3"]
    assert [s["sha"] for s in found["suspects"]] == ["c2", "c3", "c1", "c4"]


async def test_a_run_whose_commits_cannot_be_fetched_still_answers_without_suspects(
    client, sessions, world, monkeypatch
):
    asked = []
    run = await save(sessions, RunRow(
        id=uuid.uuid4(), project_id=world.project.id, build_number="42", commit_hash="f0", created_at=AT,
    ))

    async def _reachable(_db, _project_id, *, ci_repo):
        return None, "https://api.github.example.test"

    async def _fails(_db, run_id):
        asked.append(run_id)
        raise TimeoutError("the git host did not answer")

    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", False)
    monkeypatch.setattr(commit_attribution, "AsyncSessionLocal", sessions)
    monkeypatch.setattr(github_target, "github_target_status", _reachable)
    monkeypatch.setattr(commit_attribution_service, "resolve_commit_range", _fails)

    answer = await client.get(f"/api/v1/runs/{run.id}/suspects", headers=world.viewer)

    assert (answer.status_code, asked) == (200, [run.id])
    assert (answer.json()["available"], answer.json()["reason"], answer.json()["suspects"]) == (
        False, "no_commit_range", [],
    )


# ── a run that does not exist ────────────────────────────────────────────────


@pytest.mark.parametrize(("method", "path", "said"), [
    ("POST", "/api/v1/deep-investigate/{}", "Test run not found"),
    ("GET", "/api/v1/deep-investigate/{}/pre-scan", "Test run not found"),
    ("POST", "/api/v1/deep-investigate/{}/clusters/cl_1/promote", "Test run not found"),
    ("POST", "/api/v1/runs/{}/investigations", "Test run not found"),
    ("GET", "/api/v1/runs/{}/commit-range", "Run not found"),
    ("GET", "/api/v1/runs/{}/suspects", "Run not found"),
])
async def test_an_administrator_is_told_that_the_run_does_not_exist(client, sessions, world, monkeypatch, method, path, said):
    """The access check lets an administrator past without a look at the run, so each route looks for itself."""
    monkeypatch.setattr(settings, "DEEP_INVESTIGATION_ENABLED", True)
    admin = auth(await make_user(sessions, UserRole.ADMIN))

    answer = await client.request(
        method, path.format(uuid.uuid4()), headers=admin, json={"title": "Card declined"} if method == "POST" else None)

    assert (answer.status_code, answer.json()["detail"]) == (404, said)
    assert await _rows(sessions, Defect) == []


# ── duplicate authored cases ─────────────────────────────────────────────────


@pytest.fixture
async def pairs(sessions, world):
    def case(title, project=world.project):
        return ManagedTestCase(id=uuid.uuid4(), project_id=project.id, title=title, status="active")

    def pair(a, b, band, score, project=world.project):
        return DuplicateTestCaseCandidate(
            id=uuid.uuid4(), project_id=project.id, case_a_id=a.id, case_b_id=b.id, band=band, score=score,
            method="structural", status="open", detected_at=AT,
        )

    cases = [case(f"Pays {n}") for n in range(4)]
    theirs = [case(f"Theirs {n}", world.foreign) for n in range(2)]
    exact, possible = pair(*cases[:2], "exact", 1.0), pair(*cases[2:], "possible", 0.6)
    await save(sessions, *cases, *theirs, exact, possible, pair(*theirs, "exact", 1.0, world.foreign))
    return SimpleNamespace(url=f"/api/v1/projects/{world.project.id}/duplicate-candidates", cases=cases,
                           exact=exact, possible=possible)


async def test_the_duplicate_queue_can_be_narrowed_to_one_band(client, world, pairs):
    whole = (await client.get(pairs.url, headers=world.viewer)).json()
    exact = (await client.get(f"{pairs.url}?band=exact", headers=world.viewer)).json()

    assert [item["id"] for item in whole["items"]] == [str(pairs.exact.id), str(pairs.possible.id)]
    assert ([item["id"] for item in exact["items"]], exact["total"]) == ([str(pairs.exact.id)], 1)
    assert exact["open_count"] == 2  # the badge counts the whole queue, whatever is shown
    assert (await client.get(pairs.url, headers=world.stranger)).status_code == 403


async def test_an_engineer_may_merge_a_pair_but_not_retire_the_losing_case(client, sessions, world, pairs):
    url = f"{pairs.url}/{pairs.exact.id}/merge"
    body = {"candidate_id": str(pairs.exact.id), "keep_case_id": str(pairs.cases[0].id), "deprecate_loser": True}

    answer = await client.post(url, headers=world.engineer, json=body)

    assert (answer.status_code, answer.json()["detail"]) == (
        403, "Deprecating a duplicate merge loser requires QA_LEAD or ADMIN",
    )
    assert {c.status for c in await _rows(sessions, DuplicateTestCaseCandidate)} == {"open"}
    assert {c.status for c in await _rows(sessions, ManagedTestCase)} == {"active"}
