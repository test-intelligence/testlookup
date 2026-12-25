"""What a Jira ticket is pre-filled with: whose evidence, how much history, and which signature."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models.postgres import AIAnalysis, Defect, FailureCluster, TestCase as CaseRow
from app.services import defect_jira_service as svc
from tests.integration_world_fakes import T0, add_project, add_run, open_world


@pytest.fixture
async def maker(monkeypatch):
    monkeypatch.setattr(svc.settings, "PUBLIC_BASE_URL", "https://tl.example")
    async with open_world() as sessions:
        yield sessions


async def _case_id(maker, run_id) -> uuid.UUID:
    async with maker() as db:
        return await db.scalar(select(CaseRow.id).where(CaseRow.test_run_id == run_id))


async def _analysis(maker, run_id, summary, *, minutes=0) -> None:
    case_id = await _case_id(maker, run_id)
    async with maker() as db:
        db.add(AIAnalysis(id=uuid.uuid4(), test_case_id=case_id, root_cause_summary=summary, confidence_score=80,
                          failure_category="PRODUCT_BUG", created_at=T0 + timedelta(minutes=minutes)))
        await db.commit()


async def _cluster(maker, run_id, label, *, minutes=0, cluster_id="cl_001") -> None:
    async with maker() as db:
        db.add(FailureCluster(id=uuid.uuid4(), test_run_id=run_id, cluster_id=cluster_id, label=label, size=4,
                              representative_error=f"{label}: stack", created_at=T0 + timedelta(minutes=minutes)))
        await db.commit()


async def _defect(maker, project_id, **fields) -> uuid.UUID:
    defect_id = uuid.uuid4()
    async with maker() as db:
        db.add(Defect(id=defect_id, project_id=project_id, **fields))
        await db.commit()
    return defect_id


async def _prefill(maker, project_id, **by):
    async with maker() as db:
        return await svc.build_prefill(db, str(project_id), **by)


async def _prefill_defect(maker, defect_id):
    async with maker() as db:
        return await svc._prefill_for_defect(db, await db.get(Defect, defect_id))


# ── by fingerprint ───────────────────────────────────────────────────────────


async def test_the_ticket_carries_the_newest_failure_and_only_this_projects_history(maker):
    mine, other = await add_project(maker), await add_project(maker)
    await add_run(maker, mine, {"pay": ("FAILED", "first")})
    await add_run(maker, mine, {"pay": ("PASSED", None)}, minutes=10)
    newest = await add_run(maker, mine, {"pay": ("BROKEN", "newest")}, minutes=20, branch="main",
                           build_number="b-9", ci_run_url="https://ci.example/9")
    foreign = await add_run(maker, other, {"pay": ("FAILED", "foreign secret")}, minutes=30)
    await _analysis(maker, newest, "Card service times out", minutes=20)
    await _analysis(maker, foreign, "Foreign cause", minutes=30)

    prefill = await _prefill(maker, mine, fingerprint="pay")

    assert prefill["signature"] == "pay" and prefill["summary"] == "[TestLookup] test_pay"
    assert prefill["error_message"] == "newest"
    assert prefill["occurrences"] == {
        "first_seen": T0, "last_seen": T0 + timedelta(minutes=20), "failing_runs": 2,  # the passing run is no failure
    }
    assert prefill["context"] == {"branch": "main", "build_number": "b-9", "ci_run_url": "https://ci.example/9"}
    assert prefill["ai_analysis"]["root_cause"] == "Card service times out"
    assert prefill["deep_link"] == f"https://tl.example/runs/{newest}"
    assert "newest" in prefill["description"]
    assert "oreign" not in str(prefill)


async def test_a_summary_is_one_line_and_fits_jiras_limit(maker):
    pid = await add_project(maker)
    run = await add_run(maker, pid, {"pay": ("FAILED", "x")})
    async with maker() as db:
        (await db.scalar(select(CaseRow).where(CaseRow.test_run_id == run))).test_name = "test[a\nb]" + "z" * 400
        await db.commit()
    summary = (await _prefill(maker, pid, fingerprint="pay"))["summary"]
    assert summary.startswith("[TestLookup] test[a b]") and len(summary) == 255


async def test_an_unavailable_analysis_does_not_stop_the_ticket(maker, monkeypatch):
    async def broken(*_args):
        raise RuntimeError("analysis store down")

    monkeypatch.setattr("app.services.feedback_service.latest_analysis_for_fingerprint", broken)
    pid = await add_project(maker)
    await add_run(maker, pid, {"pay": ("FAILED", "x")})
    assert (await _prefill(maker, pid, fingerprint="pay"))["ai_analysis"] is None


@pytest.mark.parametrize(
    ("by", "status"),
    [({}, 422), ({"fingerprint": "green"}, 404), ({"fingerprint": "foreign"}, 404), ({"cluster_id": "cl_001"}, 404)],
)
async def test_a_signature_that_does_not_fail_in_this_project_is_refused(maker, by, status):
    mine, other = await add_project(maker), await add_project(maker)
    await add_run(maker, mine, {"green": ("PASSED", None)})
    foreign = await add_run(maker, other, {"foreign": ("FAILED", "x")})
    await _cluster(maker, foreign, "Foreign cluster")
    with pytest.raises(HTTPException) as refused:
        await _prefill(maker, mine, **by)
    assert refused.value.status_code == status


# ── by cluster ───────────────────────────────────────────────────────────────


async def test_a_cluster_ticket_uses_the_clusters_evidence(maker):
    pid = await add_project(maker)
    run = await add_run(maker, pid, {"a": ("FAILED", "x")})
    await _cluster(maker, run, "Gateway timeout")
    prefill = await _prefill(maker, pid, cluster_id="cl_001")
    assert prefill["signature"] == svc.cluster_signature("Gateway timeout")
    assert prefill["summary"] == "[TestLookup] Gateway timeout"
    assert prefill["error_message"] == "Gateway timeout: stack"
    assert prefill["occurrences"]["failing_runs"] == 1 and prefill["test_name"] is None


# ── for an existing defect ───────────────────────────────────────────────────


async def test_a_defects_own_title_and_signature_win_over_the_evidence(maker):
    pid = await add_project(maker)
    run = await add_run(maker, pid, {"pay": ("FAILED", "declined")})
    defect = await _defect(maker, pid, test_case_id=await _case_id(maker, run), title="Reviewed\ntitle",
                           signature_fingerprint="sig-of-the-defect")
    prefill = await _prefill_defect(maker, defect)
    assert prefill["summary"] == "[TestLookup] Reviewed title"
    assert prefill["signature"] == "sig-of-the-defect"
    assert prefill["error_message"] == "declined"


async def test_a_defect_never_borrows_another_projects_test(maker):
    mine, other = await add_project(maker), await add_project(maker)
    foreign = await add_run(maker, other, {"pay": ("FAILED", "foreign")})
    defect = await _defect(maker, mine, test_case_id=await _case_id(maker, foreign), title="Mine")
    assert await _prefill_defect(maker, defect) is None


async def test_a_defect_whose_evidence_is_gone_is_filed_from_its_own_text(maker):
    pid = await add_project(maker)
    defect = await _defect(maker, pid, signature_fingerprint="s" * 64, description="What the reviewer wrote",
                           cluster_id="cl_404")
    prefill = await _prefill_defect(maker, defect)
    assert prefill["description"] == "What the reviewer wrote"
    assert prefill["summary"] == f"[TestLookup] defect {str(defect)[:8]}"
    assert prefill["deep_link"] == f"https://tl.example/defects?defect={defect}"
    assert prefill["occurrences"]["failing_runs"] == 0


@pytest.mark.parametrize("known_by", ["source_run_id", "requested_run_id", "test_case"])
async def test_a_cluster_defect_is_filed_with_its_own_runs_cluster_not_a_later_one(maker, known_by):
    """Every run numbers its clusters from cl_001, so the id alone names a later failure too."""
    pid = await add_project(maker)
    old = await add_run(maker, pid, {"a": ("PASSED", None)})  # no failing test left: only the cluster has evidence
    await _cluster(maker, old, "Gateway timeout")
    by = ({"test_case_id": await _case_id(maker, old)} if known_by == "test_case"
          else {"policy_evaluation": {known_by: str(old)}})
    defect = await _defect(maker, pid, cluster_id="cl_001", title="Payments are down", **by)
    later = await add_run(maker, pid, {"b": ("FAILED", "y")}, minutes=60)
    await _cluster(maker, later, "Null pointer in search", minutes=60)
    prefill = await _prefill_defect(maker, defect)
    assert prefill["error_message"] == "Gateway timeout: stack"
    assert prefill["deep_link"] == f"https://tl.example/runs/{old}"
    assert "Null pointer" not in str(prefill)


async def test_a_cluster_defect_of_no_known_run_is_filed_from_its_own_text(maker):
    pid = await add_project(maker)
    defect = await _defect(maker, pid, cluster_id="cl_001", signature_fingerprint="s" * 64, description="Reviewed",
                           policy_evaluation={"source_run_id": "not-an-id"})
    later = await add_run(maker, pid, {"b": ("FAILED", "y")})
    await _cluster(maker, later, "Null pointer in search")
    prefill = await _prefill_defect(maker, defect)
    assert prefill["description"] == "Reviewed" and prefill["error_message"] is None


# ── closed in Jira, still failing here? ──────────────────────────────────────


@pytest.mark.parametrize(
    ("status", "age", "own_project", "expected"),
    [
        ("FAILED", timedelta(days=1), True, True),
        ("BROKEN", timedelta(days=svc.CONFLICT_LOOKBACK_DAYS) - timedelta(hours=1), True, True),
        ("FAILED", timedelta(days=svc.CONFLICT_LOOKBACK_DAYS) + timedelta(hours=1), True, False),
        ("PASSED", timedelta(days=1), True, False),
        ("FAILED", timedelta(days=1), False, False),
    ],
    ids=["recent", "inside-window", "outside-window", "passing", "other-project"],
)
async def test_still_failing_counts_recent_failures_of_this_project_only(maker, status, age, own_project, expected):
    mine, other = await add_project(maker), await add_project(maker)
    run = await add_run(maker, mine if own_project else other, {"pay": (status, "x")})
    async with maker() as db:
        case = await db.scalar(select(CaseRow).where(CaseRow.test_run_id == run))
        case.created_at = datetime.now(timezone.utc) - age
        await db.commit()
        defect = Defect(id=uuid.uuid4(), project_id=mine, signature_fingerprint="pay")
        assert await svc._signature_still_failing(db, defect) is expected


async def test_still_failing_reads_the_signature_from_the_test_when_the_defect_has_none(maker):
    pid = await add_project(maker)
    run = await add_run(maker, pid, {"pay": ("FAILED", "x")})
    case_id = await _case_id(maker, run)
    async with maker() as db:
        (await db.get(CaseRow, case_id)).created_at = datetime.now(timezone.utc)
        await db.commit()
        assert await svc._signature_still_failing(db, Defect(project_id=pid, test_case_id=case_id)) is True
        assert await svc._signature_still_failing(db, Defect(project_id=pid, test_case_id=uuid.uuid4())) is False
        assert await svc._signature_still_failing(db, Defect(project_id=pid)) is False
