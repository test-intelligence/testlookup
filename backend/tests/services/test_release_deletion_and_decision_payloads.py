"""Removing a release, and telling the outside world what was decided about a run.

A deleted release must not take runs out of the reports or leave a project without a release for its next run. A
webhook says what the release page says, or nothing. Rows, constraints and the release policy are real (SQLite).
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.db.mongo import Collections
from app.models.postgres import (
    AgentPipelineRun, Defect, FailureCluster, Project, Release, ReleaseDecision, ReleaseGateDecision, ReleaseGatePolicy,
    ReleaseOutcome, ReleasePhase, ReleaseTestRunLink, ReviewRequest,
)
from app.models.postgres import TestCase as CaseRow
from app.models.postgres import TestRun as RunRow
from app.services import release_decision_webhook, release_lifecycle_service, webhook_service
from app.services.release_lifecycle_service import get_or_create_active_release, rotate_on_close
from app.services.release_linker import resolve_or_create_release
from app.services.release_service import delete_release
from app.services.run_compare_service import resolve_latest_suite_pair
from app.services.trends_report_service import _delta, delta_text
from tests.agents.agent_sqlite import accept_str_uuids, aware_datetimes, sqlite_sessions
from tests.fakes.fake_ai_history_store import FakeMongo

T0 = datetime(2026, 6, 1, 12, tzinfo=timezone.utc)


def _at(hours: float) -> datetime:
    return T0 + timedelta(hours=hours)


@pytest.fixture
async def world(monkeypatch):
    aware_datetimes(monkeypatch)
    accept_str_uuids(monkeypatch)
    async with sqlite_sessions(
        AgentPipelineRun, CaseRow, Defect, FailureCluster, Project, Release, ReleaseDecision, ReleaseGateDecision,
        ReleaseGatePolicy, ReleaseOutcome, ReleasePhase, ReleaseTestRunLink, ReviewRequest, RunRow,
    ) as maker, maker() as db:
        project = Project(id=uuid.uuid4(), name="shop", slug="shop")
        db.add(project)
        await db.commit()
        yield SimpleNamespace(maker=maker, db=db, project_id=project.id)


async def _add(world, row):
    world.db.add(row)
    await world.db.commit()
    return row


async def _release(world, name, **values) -> Release:
    return await _add(world, Release(project_id=world.project_id, name=name, **{"status": "in_progress", **values}))


async def _run(world, **values) -> RunRow:
    return await _add(world, RunRow(**{
        "id": uuid.uuid4(), "project_id": world.project_id, "build_number": uuid.uuid4().hex, "status": "PASSED", **values,
    }))


async def _link(world, run, release, source="manual_ui", hours=0.0, primary=False) -> None:
    await _add(world, ReleaseTestRunLink(
        release_id=release.id, test_run_id=run.id, link_source=source, linked_at=_at(hours), is_primary=primary))
    if primary:
        run.primary_release_id = release.id
        await world.db.commit()


async def _delete(world, release) -> None:
    await delete_release(world.db, str(release.id))
    await world.db.commit()


async def _attribution(world, run) -> tuple:
    """The release analytics count the run for, and the releases the run list shows as its own."""
    primary = await world.db.scalar(select(RunRow.primary_release_id).where(RunRow.id == run.id))
    linked = (await world.db.execute(select(ReleaseTestRunLink.release_id).where(
        ReleaseTestRunLink.test_run_id == run.id, ReleaseTestRunLink.is_primary.is_(True)))).scalars().all()
    return primary, list(linked)


async def _active(world) -> list[tuple[str, str]]:
    rows = await world.db.execute(select(Release.name, Release.status).where(Release.is_active.is_(True)))
    return [tuple(row) for row in rows]


# ── deleting a release ───────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("remaining", "chosen"),
    [
        # What somebody said counts for more than what a rule, a date or a default guessed, whoever came first.
        ([("rule_match", 1), ("manual_ui", 9)], "manual_ui"),
        ([("rule_match", 1), ("external_match", 9)], "external_match"),
        ([("cutoff_window", 1), ("explicit_client", 9)], "explicit_client"),
        ([("active_release", 1), ("rule_match", 9)], "rule_match"),
        ([("active_release", 1), ("cutoff_window", 9)], "cutoff_window"),
        ([(None, 1), ("active_release", 9)], "active_release"),
        # Equally good: the link that was there first.
        ([("explicit_client", 5), ("external_match", 3)], "external_match"),
        ([("cutoff_window", 5), ("rule_match", 3)], "rule_match"),
    ],
)
async def test_a_run_moves_to_its_best_remaining_release_when_its_own_is_deleted(world, remaining, chosen):
    doomed, run, others = await _release(world, "2.4.0"), await _run(world), {}
    await _link(world, run, doomed, primary=True)
    for source, hours in remaining:
        others[source] = await _release(world, f"from {source}")
        await _link(world, run, others[source], source, hours)

    await _delete(world, doomed)

    assert await _attribution(world, run) == (others[chosen].id, [others[chosen].id])


async def test_deleting_a_release_touches_only_the_runs_that_counted_for_it(world):
    doomed, kept, hotfix = [await _release(world, name) for name in ("2.4.0", "2.5.0", "2.4.1")]
    only_here, elsewhere = await _run(world), await _run(world)
    await _link(world, only_here, doomed, primary=True)
    await _link(world, elsewhere, kept, "active_release", primary=True)
    await _link(world, elsewhere, doomed, "manual_ui")
    await _link(world, elsewhere, hotfix, "manual_ui")

    await _delete(world, doomed)

    assert await _attribution(world, only_here) == (None, [])
    assert await _attribution(world, elsewhere) == (kept.id, [kept.id])
    assert set((await world.db.execute(select(Release.name))).scalars()) == {"2.5.0", "2.4.1"}


@pytest.mark.parametrize(("planned", "successor"), [("2.5.0", "2.5.0"), (None, "Unreleased")])
async def test_deleting_the_active_release_hands_over_first(world, planned, successor):
    doomed = await _release(world, "2.4.0", is_active=True)
    await _release(world, "2.3.0", status="released")
    if planned:
        await _release(world, planned, status="planning")

    await _delete(world, doomed)

    assert await _active(world) == [(successor, "in_progress")]


# ── a project always has a release for its next run ──────────────────────────


async def test_an_unfinished_placeholder_is_used_again_and_a_finished_one_is_not(world):
    waiting = await _release(world, "Unreleased", status="planning", is_auto_named=True)
    assert (await get_or_create_active_release(world.db, world.project_id)).id == waiting.id
    assert (waiting.is_active, waiting.status) == (True, "in_progress")
    assert (await get_or_create_active_release(world.db, world.project_id)).id == waiting.id

    waiting.status, waiting.is_active = "released", False
    await world.db.commit()
    fresh = await get_or_create_active_release(world.db, world.project_id)
    assert (fresh.name, fresh.is_active, fresh.is_auto_named) == ("Unreleased (2)", True, True)


@pytest.mark.xfail(strict=True, reason=(
    "BUG: _create_auto_release reuses the oldest is_auto_named release, and ingest marks every release name a client "
    "sends that way, so a CI job's string becomes the release that all unlabelled runs are counted for"))
async def test_a_name_that_only_a_ci_job_sent_does_not_become_the_active_release(world):
    closing = await _release(world, "2.4.0", is_active=True)
    await resolve_or_create_release(world.db, world.project_id, "nightly-771")

    await rotate_on_close(world.db, closing)
    await world.db.commit()

    assert await _active(world) == [("Unreleased", "in_progress")]


@pytest.fixture
def overtaken(world, monkeypatch):
    """Another request stores ``overtaken.by`` just before the placeholder of this one is written."""
    race = SimpleNamespace(by=None)
    look_up = release_lifecycle_service._next_free_auto_name

    async def then_somebody_else_writes(db, project_id):
        name = await look_up(db, project_id)
        db.add(race.by)
        await db.flush()
        return name

    monkeypatch.setattr(release_lifecycle_service, "_next_free_auto_name", then_somebody_else_writes)
    return race


async def test_two_requests_that_find_no_active_release_end_up_with_the_same_one(world, overtaken):
    overtaken.by = Release(project_id=world.project_id, name="2.4.0", status="in_progress", is_active=True)

    found = await get_or_create_active_release(world.db, world.project_id)
    await world.db.commit()

    assert found.name == "2.4.0"
    assert (await world.db.execute(select(Release.name))).scalars().all() == ["2.4.0"]


async def test_a_name_taken_meanwhile_is_an_error_to_retry_and_never_a_missing_release(world, overtaken):
    # From migration 0059; the models do not carry it.
    await world.db.execute(text("CREATE UNIQUE INDEX uq_releases_project_lower_name ON releases (project_id, lower(name))"))
    closing = await _release(world, "2.4.0", is_active=True)

    overtaken.by = Release(project_id=world.project_id, name="unreleased", status="planning")
    with pytest.raises(IntegrityError):
        await rotate_on_close(world.db, closing)
    await world.db.rollback()
    await world.db.refresh(closing)
    assert closing.is_active is True  # nothing was handed over

    closing.is_active = False
    await world.db.commit()
    overtaken.by = Release(project_id=world.project_id, name="unreleased", status="planning")
    with pytest.raises(IntegrityError):
        await get_or_create_active_release(world.db, world.project_id)


# ── which two runs a suite comparison takes ──────────────────────────────────


@pytest.mark.parametrize("branch", ["main", None])
async def test_a_suite_is_compared_with_its_previous_finished_run_on_the_same_branch(world, branch):
    async def suite_run(name, **values):
        return await _run(world, build_number=name, **{"branch": branch, "primary_suite_name": "Checkout", **values})

    await suite_run("still running", status="IN_PROGRESS", end_time=_at(9))
    latest = await suite_run("latest", primary_suite_name=" CHECKOUT ", end_time=_at(8))
    await suite_run("other branch", branch="hotfix", end_time=_at(7))
    await suite_run("other project", project_id=uuid.uuid4(), end_time=_at(7))
    await suite_run("other suite", primary_suite_name="Search", end_time=_at(7))
    # Its suite is known from its tests only, and it never got an end time.
    previous = await suite_run("previous", primary_suite_name=None, end_time=None, created_at=_at(6))
    await _add(world, CaseRow(id=uuid.uuid4(), test_run_id=previous.id, test_name="t", test_fingerprint="t",
                              status="PASSED", suite_name="checkout"))
    await suite_run("older, uploaded late", end_time=_at(2), created_at=_at(20))

    pair = await resolve_latest_suite_pair(world.db, project_id=world.project_id, suite_name=" checkout ")

    assert [run.build_number for run in pair] == ["previous", "latest"]
    assert pair[1].id == latest.id


@pytest.mark.parametrize(("branch", "named"), [("main", "branch main"), (None, "branch no branch")])
async def test_a_suite_with_one_finished_run_on_its_branch_cannot_be_compared(world, branch, named):
    await _run(world, branch=branch, primary_suite_name="Checkout", end_time=_at(2))
    await _run(world, branch="hotfix", primary_suite_name="Checkout", end_time=_at(1))
    with pytest.raises(LookupError, match=f"two completed runs .* suite Checkout on {named}"):
        await resolve_latest_suite_pair(world.db, project_id=world.project_id, suite_name="Checkout")


@pytest.mark.parametrize(
    ("dashboard", "shown"),
    [
        ({"avg_pass_rate_7d": {"pass_rate_delta_pp": -2.5, "trend": 12.0}}, "-2.5 pp vs previous 14 days"),
        ({"avg_pass_rate_7d": {"pass_rate_delta_pp": 0.0}}, "+0.0 pp vs previous 14 days"),
        # No earlier period to compare with: the relative trend is a percentage, not points, so it is no stand-in.
        ({"avg_pass_rate_7d": {"pass_rate_delta_pp": None, "trend": 12.0}}, None),
        ({"avg_pass_rate_7d": {"pass_rate_delta_pp": "n/a"}}, None),
        ({"avg_pass_rate_7d": 81.0}, None),
        (None, None),
    ],
)
def test_the_trends_report_prints_a_change_only_when_one_was_measured(dashboard, shown):
    assert delta_text({"pass_rate_delta_pp": _delta(dashboard), "window_days": 14}) == shown


# ── announcing a decision ────────────────────────────────────────────────────

EVIDENCE = "e" * 64


@pytest.fixture
async def announced(world, monkeypatch):
    """A run with a stored decision; ``events`` holds the ``release.decided`` webhooks that would leave, ``warnings``
    what an operator would read about the ones that did not."""
    mongo, events, warnings = FakeMongo(), [], []

    async def emit_event(event_type, *, project_id, payload, delivery_scope):
        events.append(SimpleNamespace(type=event_type, sent_to=project_id, scope=delivery_scope, **payload))
        return 1

    monkeypatch.setattr("app.db.mongo.get_mongo_db", lambda: mongo)
    monkeypatch.setattr(release_decision_webhook, "AsyncSessionLocal", world.maker)
    monkeypatch.setattr(release_decision_webhook, "logger", SimpleNamespace(warning=lambda name, **_kw: warnings.append(name)))
    monkeypatch.setattr(webhook_service, "_post_allowed", AsyncMock(return_value=True))
    monkeypatch.setattr(webhook_service, "emit_event", emit_event)
    run = await _run(world, pass_rate=85.0, total_tests=20, passed_tests=17, failed_tests=3)
    decision = await _add(world, ReleaseDecision(
        test_run_id=run.id, pipeline_run_id=uuid.uuid4(), recommendation="GO", risk_score=12,
        blocking_issues=["stored issue"], conditions_for_go=["stored condition"], created_at=_at(1), updated_at=_at(2)))
    return SimpleNamespace(
        events=events, warnings=warnings, reports=mongo[Collections.DECISION_REPORTS].docs, run=run, decision=decision)


async def _emit(announced, trigger="agent", **values) -> int:
    return await release_decision_webhook.emit_release_decided(announced.run.id, trigger=trigger, **values)


@pytest.mark.parametrize(
    ("changed", "sent"),
    [
        ({}, True),
        ({"status": "rejected"}, False),
        ({"pipeline_run_id": str(uuid.uuid4())}, False),
        # Without the evidence nobody can say which version of the decision was reviewed.
        ({"evidence_bundle_sha256": None}, False),
        ({"decision_intelligence": {"release_decision": {}}}, False),
    ],
)
async def test_a_pipelines_decision_is_announced_from_its_published_report_or_not_at_all(world, announced, changed, sent):
    pipeline_id = announced.decision.pipeline_run_id
    announced.reports.append({
        "test_run_id": str(announced.run.id), "pipeline_run_id": str(pipeline_id), "status": "published",
        "report_version": 1, "evidence_bundle_sha256": EVIDENCE,
        "decision_intelligence": {"release_decision": {
            "recommendation": "NO_GO", "risk_score": 80, "blocking_issues": ["payments down"], "conditions_for_go": None}},
        **changed,
    })
    await _add(world, ReviewRequest(
        project_id=world.project_id, subject_type="pipeline_run", subject_id=str(pipeline_id), pipeline_run_id=pipeline_id,
        test_run_id=announced.run.id, evidence_bundle_sha256=EVIDENCE, state="accepted", reviewed_at=_at(3),
        ai_disclaimer_version="1"))

    assert await _emit(announced, pipeline_run_id=pipeline_id) == int(sent)

    assert (len(announced.events), announced.warnings) == (int(sent), [])
    if sent:
        [event] = announced.events
        assert (event.type, event.sent_to, event.pipeline_run_id) == ("release.decided", world.project_id, str(pipeline_id))
        assert (event.recommendation, event.risk_score) == ("NO_GO", 80)
        assert (event.blocking_issues, event.conditions_for_go) == (["payments down"], [])
        assert (event.evidence_bundle_sha256, event.review["state"]) == (EVIDENCE, "accepted")


async def test_a_decision_without_a_pipeline_is_announced_as_the_release_page_shows_it(world, announced):
    """The stored verdict is GO. The project's policy calls 85 % red, and the page follows the policy."""
    announced.decision.pipeline_run_id, announced.decision.updated_at = None, _at(4)
    await _add(world, ReleaseGatePolicy(
        project_id=world.project_id, version=1, name="gate", is_active=True, is_draft=False, created_by=uuid.uuid4(),
        rules={"pass_rate_bands": {"orange_min": 90.0, "yellow_min": 95.0, "green_min": 99.0}}))

    assert await _emit(announced) == 1

    [event] = announced.events
    assert (event.recommendation, event.risk_score, event.overridden, event.synthesized) == ("NO_GO", 12, False, False)
    assert (event.blocking_issues, event.conditions_for_go) == (["stored issue"], ["stored condition"])
    assert (event.pipeline_run_id, event.evidence_bundle_sha256) == (None, None)
    assert (event.created_at, event.updated_at) == (_at(1).isoformat(), _at(4).isoformat())

    unknown_run = await release_decision_webhook.build_release_decided_payload(
        world.db, run_id=uuid.uuid4(), project_id=world.project_id, decision=announced.decision, trigger="agent")
    assert unknown_run is None


@pytest.mark.parametrize(
    ("ordinal", "recorded_at", "sent"),
    [(1, "10:00", True), (2, "11:00", True), (1, "11:00", False), (3, "11:00", False), (0, "11:00", False), (None, "10:00", False)],
)
async def test_only_an_override_on_record_is_announced(world, announced, ordinal, recorded_at, sent):
    announced.decision.human_override = "known flake"
    announced.decision.override_audit = [{"timestamp": "10:00"}, {"timestamp": "11:00"}]
    await world.db.commit()
    snapshot = {"recommendation": "GO", "risk_score": 40, "blocking_issues": None, "conditions_for_go": ["watch it"]}

    result = await _emit(announced, "override", override_ordinal=ordinal, override_audit_timestamp=recorded_at,
                         override_snapshot=snapshot)

    assert (result, announced.warnings) == (int(sent), [])
    assert [(e.recommendation, e.risk_score, e.overridden, e.updated_at, e.scope) for e in announced.events] == ([
        ("GO", 40, True, recorded_at, f"release-decided:{announced.run.id}:override:{ordinal}:v1"),
    ] if sent else [])


async def test_a_webhook_that_cannot_be_sent_never_disturbs_the_release_gate(world, announced, monkeypatch):
    announced.decision.pipeline_run_id = None
    await world.db.commit()

    monkeypatch.setattr(webhook_service, "_post_allowed", AsyncMock(return_value=False))
    assert await _emit(announced) == 0
    monkeypatch.setattr(webhook_service, "_post_allowed", AsyncMock(return_value=True))
    assert await release_decision_webhook.emit_release_decided(uuid.uuid4(), trigger="agent") == 0

    def refuse():
        raise ConnectionError("no database")

    monkeypatch.setattr(release_decision_webhook, "AsyncSessionLocal", refuse)
    assert await _emit(announced) == 0
    assert (announced.events, announced.warnings) == ([], ["release_decided_decision_missing", "release_decided_emit_failed"])
