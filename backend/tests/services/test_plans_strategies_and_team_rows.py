"""Plans, strategies, suite members, team defects, the scatter chart and the flaky board: what is written, for whom.

A person acts on each of these. So a plan never lands in a project its author cannot write to, an edit is on record
with what it replaced, and a test that is simply broken is not called flaky.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlalchemy import event, func, select
from sqlalchemy.dialects import postgresql

from app.models.postgres import (
    Defect, FlakyCoachResult, ManagedTestCase, Project, ProjectMember, SuiteMembership, SuiteMembershipEvent, User,
)
from app.models.postgres import TestCase as CaseRow
from app.models.postgres import TestCaseAuditLog as AuditRow
from app.models.postgres import TestCaseHistory as HistoryRow
from app.models.postgres import TestPlan as PlanRow
from app.models.postgres import TestPlanItem as PlanItemRow
from app.models.postgres import TestPlanVersion as PlanVersionRow
from app.models.postgres import TestRun as RunRow
from app.models.postgres import TestStrategy as StrategyRow
from app.models.postgres import TestStrategyVersion as StrategyVersionRow
from app.models.postgres import TestSuite as SuiteRow
from app.models.schemas import TestPlanCreate as NewPlan
from app.models.schemas import TestPlanUpdate as PlanChange
from app.models.schemas import TestStrategyUpdate as StrategyChange
from app.services import team_value_metrics_service as team_metrics
from app.services import test_scatter_service as scatter
from app.services.analytics_scope import AnalyticsScope
from app.services.ml import flaky_confidence, model_store
from app.services.suite_sync_service import sync_suite_membership
from app.services.test_health_coach_service import refresh_flaky_coach
from app.services.test_management_ai_service import update_strategy
from app.services.test_management_service import create_test_plan, update_test_plan
from tests.agents.agent_sqlite import aware_datetimes, sqlite_sessions

T0 = datetime(2026, 5, 1, 12, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)


@pytest.fixture
async def world(monkeypatch):
    """Two projects; ``member`` belongs to the first one, ``stranger`` to the second. ``feed`` is the activity feed."""
    aware_datetimes(monkeypatch)
    feed: list[tuple] = []

    async def record(_db, *, project_id, event_type, entity_label, **_kw):
        feed.append((event_type, project_id, entity_label))

    monkeypatch.setattr("app.services.activity.service.record", record)
    async with sqlite_sessions(
        Defect, FlakyCoachResult, ManagedTestCase, Project, ProjectMember, SuiteMembership, SuiteMembershipEvent, User,
        CaseRow, AuditRow, HistoryRow, PlanRow, PlanItemRow, PlanVersionRow, RunRow, StrategyRow, StrategyVersionRow, SuiteRow,
    ) as maker, maker() as db:
        project_id, other_id = uuid.uuid4(), uuid.uuid4()
        people = []
        for name, project in (("ada", project_id), ("bob", other_id)):
            user = User(id=uuid.uuid4(), email=f"{name}@example.com", username=name, hashed_password="x",
                        role="QA_ENGINEER", is_active=True)
            db.add_all([user, Project(id=project, name=name, slug=project.hex),
                        ProjectMember(user_id=user.id, project_id=project, role="QA_ENGINEER")])
            people.append(user)
        await db.commit()
        yield SimpleNamespace(db=db, project_id=project_id, other_id=other_id, member=people[0], stranger=people[1], feed=feed)


async def _add(world, row):
    world.db.add(row)
    await world.db.flush()
    return row


async def _run(world, project_id=None, **values) -> RunRow:
    return await _add(world, RunRow(**{
        "id": uuid.uuid4(), "project_id": project_id or world.project_id, "build_number": "1", **values}))


async def _case(world, run, name, **values) -> CaseRow:
    return await _add(world, CaseRow(**{
        "id": uuid.uuid4(), "test_run_id": run.id, "test_fingerprint": name, "test_name": name, "status": "PASSED",
        "suite_name": "checkout", **values}))


async def _count(world, model) -> int:
    return await world.db.scalar(select(func.count()).select_from(model))


# ── test plans ───────────────────────────────────────────────────────────────


async def test_a_member_creates_a_plan_in_their_project_and_it_is_on_record(world):
    plan = await create_test_plan(
        world.db, NewPlan(project_id=world.project_id, name="Release 4", tags=["smoke"]), world.member)

    columns = (PlanRow.project_id, PlanRow.name, PlanRow.status, PlanRow.tags, PlanRow.created_by_id)
    assert (await world.db.execute(select(*columns))).all() == [
        (world.project_id, "Release 4", "draft", ["smoke"], world.member.id)]
    await world.db.flush()
    [audit] = (await world.db.execute(select(AuditRow))).scalars().all()
    assert (audit.entity_type, audit.entity_id, audit.action) == ("test_plan", plan.id, "created")
    assert (audit.project_id, audit.actor_id) == (world.project_id, world.member.id)
    assert world.feed == [("test_plan.created", world.project_id, "Release 4")]


async def test_no_plan_is_written_into_a_project_of_others_or_one_that_does_not_exist(world):
    for project_id, status in [(world.other_id, 403), (uuid.uuid4(), 404)]:
        with pytest.raises(HTTPException) as refused:
            await create_test_plan(world.db, NewPlan(project_id=project_id, name="Release 4"), world.member)
        assert refused.value.status_code == status
    await world.db.flush()
    assert (await _count(world, PlanRow), await _count(world, AuditRow), world.feed) == (0, 0, [])


@pytest.mark.parametrize("step", ["create", "update"])
async def test_a_plan_is_not_assigned_to_someone_outside_the_project(world, step):
    plan = await _add(world, PlanRow(project_id=world.project_id, name="Release 4"))
    with pytest.raises(HTTPException) as refused:
        if step == "create":
            await create_test_plan(world.db, NewPlan(
                project_id=world.project_id, name="Release 5", assigned_to_id=world.stranger.id), world.member)
        else:
            await update_test_plan(world.db, plan.id, PlanChange(assigned_to_id=world.stranger.id), world.member)
    assert refused.value.status_code == 422


async def test_a_plan_can_still_be_edited_after_its_assignee_left_the_project(world):
    plan = await _add(world, PlanRow(project_id=world.project_id, name="Release 4", assigned_to_id=world.stranger.id))
    change = PlanChange(name="Release 5", assigned_to_id=world.stranger.id)
    assert (await update_test_plan(world.db, plan.id, change, world.member)).name == "Release 5"
    assert (await update_test_plan(world.db, plan.id, PlanChange(assigned_to_id=world.member.id), world.member)
            ).assigned_to_id == world.member.id
    assert (await update_test_plan(world.db, plan.id, PlanChange(assigned_to_id=None), world.member)).assigned_to_id is None


async def test_a_plan_is_read_under_a_row_lock_before_it_is_changed(world):
    """Two people recording results at once would otherwise overwrite each other's counts."""
    plan = await _add(world, PlanRow(project_id=world.project_id, name="Release 4"))
    statements: list[str] = []
    event.listen(world.db.sync_session, "do_orm_execute",
                 lambda call: statements.append(str(call.statement.compile(dialect=postgresql.dialect()))))

    changed = await update_test_plan(world.db, plan.id, PlanChange(name="Release 5"), world.member)

    assert (changed.id, changed.name) == (plan.id, "Release 5")
    assert statements[0].startswith("SELECT test_plans.") and statements[0].endswith("FOR UPDATE")
    with pytest.raises(HTTPException) as refused:
        await update_test_plan(world.db, uuid.uuid4(), PlanChange(name="Release 5"), world.member)
    assert refused.value.status_code == 404


# ── strategies ───────────────────────────────────────────────────────────────


async def test_an_edit_of_a_strategy_changes_the_sent_fields_only_and_keeps_what_they_replaced(world):
    strategy = await _add(world, StrategyRow(
        project_id=world.project_id, name="Checkout", scope="web", objective="no regressions", entry_criteria=["build"]))
    change = StrategyChange(scope=None, entry_criteria=["build", "smoke"])

    await update_strategy(world.db, strategy.id, change, world.member)
    await world.db.flush()

    columns = (StrategyRow.name, StrategyRow.scope, StrategyRow.objective, StrategyRow.entry_criteria)
    assert (await world.db.execute(select(*columns))).all() == [("Checkout", None, "no regressions", ["build", "smoke"])]
    [audit] = (await world.db.execute(select(AuditRow))).scalars().all()
    assert (audit.entity_type, audit.entity_id, audit.action) == ("test_strategy", strategy.id, "updated")
    assert (audit.project_id, audit.actor_id) == (world.project_id, world.member.id)
    assert audit.old_values == {"scope": "web", "entry_criteria": ["build"]}
    assert audit.new_values == {"scope": None, "entry_criteria": ["build", "smoke"]}


async def test_a_strategy_that_does_not_exist_cannot_be_edited(world):
    with pytest.raises(HTTPException) as refused:
        await update_strategy(world.db, uuid.uuid4(), StrategyChange(scope="web"), world.member)
    assert refused.value.status_code == 404
    assert await _count(world, AuditRow) == 0


# ── members of a suite ───────────────────────────────────────────────────────


async def _member(world, name, **values) -> SuiteMembership:
    return await _add(world, SuiteMembership(**{
        "project_id": world.project_id, "suite_name": "checkout", "test_fingerprint": name, "test_name": name,
        "class_name": "Cart", **values}))


async def test_a_test_that_moved_to_another_class_is_a_change_with_both_names(world):
    await _member(world, "pays")
    run = await _run(world)
    await _case(world, run, "pays", class_name="Payment")

    [summary] = await sync_suite_membership(world.db, world.project_id, run.id)

    assert (summary["modified_count"], summary["unchanged_count"], summary["added_count"]) == (1, 0, 0)
    assert (await world.db.execute(select(SuiteMembership.class_name, SuiteMembership.last_seen_run_id))).all() == [
        ("Payment", run.id)]
    [change] = (await world.db.execute(select(SuiteMembershipEvent))).scalars().all()
    assert (change.event_type, change.run_id) == ("modified", run.id)
    assert (change.old_values, change.new_values) == ({"class_name": "Cart"}, {"class_name": "Payment"})


@pytest.mark.parametrize("status", ["deleted", "needs_review"])
async def test_a_test_marked_as_gone_is_active_again_when_it_runs(world, status):
    await _member(world, "pays", status=status, review_tag="needs_review", deleted_at_run_id=uuid.uuid4())
    run = await _run(world)
    await _case(world, run, "pays", class_name="Payment")

    [summary] = await sync_suite_membership(world.db, world.project_id, run.id)

    assert (summary["restored_count"], summary["modified_count"], summary["deleted_count"]) == (1, 0, 0)
    columns = (SuiteMembership.suite_name, SuiteMembership.status, SuiteMembership.review_tag,
               SuiteMembership.deleted_at_run_id, SuiteMembership.class_name)
    assert (await world.db.execute(select(*columns))).all() == [("checkout", "active", None, None, "Payment")]
    assert (await world.db.execute(select(SuiteMembershipEvent.event_type))).scalars().all() == ["restored"]


async def test_a_sync_that_cannot_be_saved_leaves_the_suite_as_it_was(world, monkeypatch):
    await _member(world, "pays")
    run = await _run(world)
    await _case(world, run, "refunds")
    await world.db.commit()
    monkeypatch.setattr(world.db, "commit", AsyncMock(side_effect=ConnectionError("database went away")))

    with pytest.raises(ConnectionError):
        await sync_suite_membership(world.db, world.project_id, run.id)

    assert (await world.db.execute(select(SuiteMembership.test_fingerprint, SuiteMembership.status))).all() == [
        ("pays", "active")]
    assert await _count(world, SuiteMembershipEvent) == 0


# ── defects per team ─────────────────────────────────────────────────────────


async def test_a_team_is_charged_with_the_defects_of_its_own_tests_raised_in_the_window(world):
    async def raised(name, created_at, project_id=None, run=(), **case):
        row = await _case(world, await _run(world, project_id, **dict(run)), name, **case)
        await _add(world, Defect(project_id=project_id or world.project_id, test_case_id=row.id, created_at=created_at,
                                 resolved_at=created_at + 2 * HOUR))

    await raised("on time", T0, suite_name=" checkout ", feature="Pay", epic="Shop", owner="ada")
    await raised("live", T0 + HOUR, run={"trigger_source": "live_stream", "primary_suite_name": "smoke"}, epic="Shop")
    await raised("too early", T0 - timedelta(seconds=1))
    await raised("other project", T0, world.other_id)

    rows = {row["test_fingerprint"]: row for row in await team_metrics._defect_rows(world.db, world.project_id, T0)}

    assert {name: (row["suite_name"], row["own_label"], row["own_owner"]) for name, row in rows.items()} == {
        "on time": ("checkout", "Pay", "ada"), "live": ("smoke", "Shop", None)}
    assert (rows["live"]["created_at"], rows["live"]["resolved_at"]) == (T0 + HOUR, T0 + 3 * HOUR)
    rule = SimpleNamespace(id=uuid.uuid4(), match_type="suite_name", match_pattern="smoke", service_name="Checkout",
                           team_name="Payments", team_contact=None, priority=0, is_active=True)
    # The ownership rules can read these rows: a rule on the suite wins, else the test's own owner counts.
    assert [team_metrics.team_of([rule], None, rows[name]) for name in ("live", "on time")] == ["Payments", "ada"]


# ── the scatter chart ────────────────────────────────────────────────────────


class _Answers:
    """Answers one statement with fixed rows and keeps the bound values as the PostgreSQL driver would get them."""

    def __init__(self, *rows):
        self.rows, self.bound = rows, None

    async def execute(self, statement, params):
        compiled = statement.bindparams(**params).compile(
            dialect=postgresql.dialect(), compile_kwargs={"render_postcompile": True})
        self.bound = compiled.params
        return SimpleNamespace(fetchall=lambda: list(self.rows))


def _scope(project_id, **values) -> AnalyticsScope:
    return AnalyticsScope(**{"project_id": project_id, "allowed_project_ids": None, "release_ids": (),
                             "suite_names": ("Checkout", "Search"), "days": 7, **values})


async def test_the_scatter_chart_asks_for_the_scope_and_draws_the_answer(world):
    slow = SimpleNamespace(part="point", fp="fp-1", label="pays", executions=9, passed=6, failed=1, broken=1, p95=250.0,
                           qualifying=4)
    left_out = SimpleNamespace(part="excluded", reason="no_duration", tests=2)
    db = _Answers(slow, left_out)
    # 01:00 in Berlin on 1 June is still 31 May in UTC, the clock of every chart.
    now = datetime(2026, 6, 1, 1, tzinfo=timezone(2 * HOUR))

    chart = await scatter.build_test_scatter(db, _scope(world.project_id), scatter.ScatterSpec(5, 1, "failures"), now=now)

    [point] = chart["points"]
    assert (point["label"], point["x"], point["y"], point["n"]) == ("pays", 250.0, 25.0, 8)
    assert (chart["excluded"]["no_duration"], chart["truncated"], chart["truncated_total"]) == (2, True, 4)
    assert "failing" in chart["definitions"]["order"]
    values = list(db.bound.values())
    assert {str(world.project_id), "checkout", "search", datetime(2026, 5, 25, tzinfo=timezone.utc)} <= set(values)


async def test_a_reader_without_access_gets_an_empty_chart_and_no_query_runs(world):
    db = _Answers()
    chart = await scatter.build_test_scatter(db, _scope(None, denied=True), scatter.ScatterSpec(5, 10, "volume"))
    assert (chart["points"], chart["truncated"], db.bound) == ([], False, None)
    assert "medians" not in chart
    assert set(scatter.ENVELOPE_KEYS) | {"definitions"} <= set(chart)  # what the route takes out of the answer


# ── the flaky board ──────────────────────────────────────────────────────────


@pytest.fixture
def no_model(monkeypatch, tmp_path):
    monkeypatch.setattr(flaky_confidence.settings, "ML_MODEL_DIR", str(tmp_path))
    monkeypatch.setattr(model_store, "sync_down", AsyncMock())
    flaky_confidence._reset_cache_for_tests()
    yield
    flaky_confidence._reset_cache_for_tests()


async def _verdict(world, outcomes: str, errors=("timeout",)) -> FlakyCoachResult:
    """The board's row for a test with these results, newest first, one run an hour: P(ass), F(ail) or S(kip)."""
    names, newest = {"P": "PASSED", "F": "FAILED", "S": "SKIPPED"}, datetime.now(timezone.utc) - HOUR
    # A test without a fingerprint cannot be told from another one, so it is on no board.
    for fingerprint in ("pays", ""):
        for age, letter in enumerate(outcomes):
            at, run = newest - age * HOUR, await _run(world)
            case = await _case(world, run, fingerprint, status=names[letter], error_message=errors[age % len(errors)])
            await _add(world, HistoryRow(test_case_id=case.id, test_run_id=run.id, test_fingerprint=fingerprint,
                                         status=names[letter], created_at=at))
    assert await refresh_flaky_coach(world.project_id, world.db) == 1
    await world.db.flush()
    return (await world.db.execute(select(FlakyCoachResult))).scalars().one()


@pytest.mark.parametrize(
    ("outcomes", "recommendation", "advice"),
    [
        ("FPPPFPPP", "INVESTIGATE", "Prioritize flakiness investigation in next sprint"),  # exactly a quarter
        ("FPPPFPPPP", "MONITOR", "Continue monitoring"),
        ("FPPPPPPPPP", "MONITOR", "Continue monitoring"),  # exactly a tenth
    ],
)
async def test_the_advice_follows_the_share_of_failed_runs(world, no_model, outcomes, recommendation, advice):
    row = await _verdict(world, outcomes)
    assert (row.quarantine_recommendation, row.stabilization_actions[0].startswith(advice)) == (recommendation, True)
    assert (row.failed_runs, row.total_runs) == (outcomes.count("F"), len(outcomes))


async def test_a_test_that_fails_once_in_eleven_runs_is_healthy_and_needs_no_work(world, no_model):
    row = await _verdict(world, "FPPPPPPPPPP")
    assert row.quarantine_recommendation == "HEALTHY"
    assert not any("monitoring" in action or "Quarantine" in action for action in row.stabilization_actions)


async def test_a_test_broken_twice_with_the_same_error_is_a_regression_and_not_put_away(world, no_model):
    row = await _verdict(world, "FFFFFFPPPPF")
    assert row.quarantine_recommendation == "INVESTIGATE"
    assert any("real regression, not a flake" in action for action in row.stabilization_actions)


async def test_the_same_history_with_changing_errors_is_a_flake(world, no_model):
    errors = [f"{word} refused" for word in ("socket", "login", "cart", "stock", "price", "mail", "", "", "", "", "tax")]
    row = await _verdict(world, "FFFFFFPPPPF", errors)
    assert row.quarantine_recommendation == "QUARANTINE"
    assert row.stabilization_actions[0].startswith("Quarantine this test immediately")


async def test_a_broken_test_that_is_skipped_in_every_other_run_is_not_put_away(world, no_model):
    row = await _verdict(world, "FSFSFP")
    assert row.quarantine_recommendation != "QUARANTINE"
