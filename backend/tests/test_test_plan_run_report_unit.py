"""TM-5 X5, X6, X8: the parts of assignment, environments, the run report and the release evidence that need no database.

Their behaviour is tested on real PostgreSQL in ``integration/test_test_plan_run_assignment_postgres.py`` and
``integration/test_test_plan_run_report_postgres.py``.
"""
from __future__ import annotations

import typing
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from app.models import schemas
from app.models.postgres import TestEnvironment as EnvironmentRow
from app.services import test_environment_vocab as environments
from app.services import test_plan_run_vocab as vocab
from app.services.release_manual_run_service import TOO_MANY, judge, policy_blocks
from app.services.test_plan_run_report_service import burndown

START = datetime(2026, 12, 1, 9, 20, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)


def _hour(n: int) -> datetime:
    """The start of the n-th clock hour after 09:00."""
    return START.replace(minute=0) + n * HOUR


def _left(points: list[dict]) -> list[int]:
    return [point["remaining"] for point in points]


# ── burndown ─────────────────────────────────────────────────────────────────


def test_a_point_never_shows_a_result_from_after_it():
    # Results in the hours from 10:00 and from 12:00; the run was started at 09:20 and closed at 12:30.
    points = burndown([(_hour(1), 2), (_hour(3), 1)], total=4, started_at=START, ended_at=START + 3 * HOUR + timedelta(minutes=10))
    assert [point["at"] for point in points] == [START, _hour(1), _hour(2), _hour(3), START + 3 * HOUR + timedelta(minutes=10)]
    # 11:00 is the first point after the hour from 10:00; the end has every result.
    assert _left(points) == [4, 4, 2, 2, 1]


def test_a_run_without_results_stays_level_and_an_empty_one_has_no_points():
    assert set(_left(burndown([], total=3, started_at=START, ended_at=START + 5 * HOUR))) == {3}
    assert burndown([], total=0, started_at=START, ended_at=START + HOUR) == []


def test_a_run_read_in_the_minute_it_was_started_has_its_start_and_its_end():
    assert _left(burndown([], total=3, started_at=START, ended_at=START)) == [3, 3]


def test_results_from_before_the_run_was_made_move_its_start():
    """An imported run holds results that are older than the run itself."""
    points = burndown([(_hour(-48), 1), (_hour(-1), 1)], total=3, started_at=START, ended_at=START + HOUR)
    assert points[0] == {"at": _hour(-48), "remaining": 3}
    assert _left(points)[-1] == 1


@pytest.mark.parametrize("days", [1, 2, 3, 30, 90, 400, 2_000])
def test_a_long_run_keeps_the_chart_readable(days):
    end = START + timedelta(days=days)
    first = [(START.replace(minute=0) + timedelta(days=day), 1) for day in range(days)]
    points = burndown(first, total=days + 5, started_at=START, ended_at=end)
    assert len(points) <= vocab.BURNDOWN_POINTS + 2
    times = [point["at"] for point in points]
    assert times == sorted(times) and times[0] == START and times[-1] == end
    assert _left(points) == sorted(_left(points), reverse=True)
    assert _left(points)[0] == days + 5 and _left(points)[-1] == 5


# ── the release's evidence ───────────────────────────────────────────────────


def _run(state: str = "closed", **counts) -> dict:
    return {
        "plan_name": "Regression", "name": "Run 2", "environment_name": "Staging", "state": state,
        "counts": {"total": 4, "not_run": 0, "passed": 4, "failed": 0, "blocked": 0, "skipped": 0, **counts},
    }


def _evidence(*runs: dict, blocking: bool = True, truncated: bool = False) -> dict:
    return {"blocking": blocking, "truncated": truncated, "runs": list(runs)}


@pytest.mark.parametrize("rules, blocks", [
    (None, False), ({}, False), ({"manual_runs": None}, False), ({"manual_runs": {}}, False),
    ({"manual_runs": {"blocking": False}}, False), ({"manual_runs": {"blocking": "true"}}, False),
    ({"manual_runs": {"blocking": 1}}, False), ({"manual_runs": True}, False), ({"manual_runs": {"blocking": True}}, True),
])
def test_only_an_explicit_true_makes_them_count(rules, blocks):
    assert policy_blocks(rules) is blocks


def test_without_evidence_or_without_the_policy_nothing_changes():
    assert judge(None) == ("GO", [])
    assert judge(_evidence()) == ("GO", [])
    assert judge(_evidence(_run(failed=2), _run("open"), blocking=False)) == ("GO", [])


@pytest.mark.parametrize("run, verdict, reason", [
    (_run(), "GO", None),
    (_run(passed=3, skipped=1), "GO", None),
    (_run(passed=1, failed=2, blocked=1), "NO_GO", "test plan \"Regression\" (Run 2, Staging): 2 failed and 1 blocked"),
    (_run(passed=3, blocked=1), "NO_GO", "test plan \"Regression\" (Run 2, Staging): 1 blocked"),
    (_run(passed=3, not_run=1), "NOT_EVALUATED", "test plan \"Regression\" (Run 2, Staging): 1 not run"),
    # An open run can still change, so what failed in it so far is not a verdict.
    (_run("open", failed=1, passed=3), "NOT_EVALUATED", "test plan \"Regression\" (Run 2, Staging) is still open"),
])
def test_one_run(run, verdict, reason):
    assert judge(_evidence(run)) == (verdict, [reason] if reason else [])


def test_a_failure_wins_over_what_is_not_known_and_both_are_said():
    verdict, reasons = judge(_evidence(_run("open"), {**_run(failed=1), "environment_name": None}, truncated=True))
    assert verdict == "NO_GO"
    assert reasons == [
        "test plan \"Regression\" (Run 2): 1 failed", "test plan \"Regression\" (Run 2, Staging) is still open", TOO_MANY,
    ]


def test_more_runs_than_were_read_is_not_a_go():
    assert judge(_evidence(_run(), truncated=True)) == ("NOT_EVALUATED", [TOO_MANY])


# ── one list of words ────────────────────────────────────────────────────────


def test_the_environment_types_are_the_same_everywhere():
    check = next(c for c in EnvironmentRow.__table__.constraints if c.name == "ck_test_environments_type")
    assert all(f"'{one}'" in str(check.sqltext) for one in environments.TYPES)
    assert str(check.sqltext).count("'") == 2 * len(environments.TYPES)
    assert typing.get_args(schemas.TestEnvironmentType) == environments.TYPES
    assert str(environments.MAX_PER_PROJECT) in environments.TOO_MANY


def test_the_limits_of_a_request_are_the_ones_of_the_service():
    def longest(model: type, field: str) -> int:
        return next(meta.max_length for meta in model.model_fields[field].metadata if hasattr(meta, "max_length"))

    assert longest(schemas.TestPlanRunCreate, "environment_ids") == environments.MAX_PER_START
    assert longest(schemas.TestPlanRunAssign, "run_item_ids") == vocab.ASSIGN_MAX
    assert longest(schemas.TestEnvironmentCreate, "name") == environments.NAME_MAX
    assert typing.get_args(schemas.TestPlanRunAssign.model_fields["scope"].annotation) == vocab.ASSIGN_SCOPES


# ── what a request may say ───────────────────────────────────────────────────


@pytest.mark.parametrize("model, body", [
    (schemas.TestEnvironmentCreate, {"name": "  ", "type": "test"}),
    (schemas.TestEnvironmentCreate, {"name": "Staging", "type": "lab"}),
    (schemas.TestEnvironmentCreate, {"name": "x" * 101, "type": "test"}),
    (schemas.TestEnvironmentUpdate, {"name": ""}),
    (schemas.TestPlanRunAssign, {"scope": "run"}),                              # nobody has to be said
    (schemas.TestPlanRunAssign, {"scope": "plan", "assignee_id": None}),
    (schemas.TestPlanRunAssign, {"scope": "cases", "assignee_id": "someone"}),
])
def test_what_a_request_may_not_say(model, body):
    with pytest.raises(ValidationError):
        model(**({"project_id": uuid.uuid4()} if model is schemas.TestEnvironmentCreate else {}), **body)


def test_a_name_is_trimmed():
    assert schemas.TestEnvironmentCreate(project_id=uuid.uuid4(), name="  Staging EU ", type="staging").name == "Staging EU"
