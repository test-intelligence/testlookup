"""Test plan runs: start, edit, close, reopen, record results (TM-5 X1 to X3, X6).

A run holds the plan's cases, each at the version it was started with, and
every result recorded for them. The plan itself shows its newest run
(``test_plan_run_store.mirror_plan``).

* Starting a run copies the plan's items as they stand. Cases added to the
  plan later are offered to an open run (:func:`add_new_cases`).
* A plan started on several environments gets one run for each. They share a
  ``matrix_id``; the plan shows the last of them, its newest run.
* A result is appended, never changed. A failed step makes the result failed,
  unless the tester says in the notes why it is not.
* A closed run takes no results and no edits. Reopening it needs a reason.
* A run without results can be deleted; one with results cannot. The same
  holds for the whole plan (:func:`delete_plan_without_results`).

``PATCH /plans/{id}/items/{item}/execute`` keeps its shape and writes to the
plan's current run (:func:`run_for_a_plan_result`), with the feature on or off,
so no result is missing from the runs when a project turns the feature on.

Stages only; the route commits.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Optional, Sequence

from fastapi import HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.postgres import (
    ManagedTestCase,
    TestCaseVersion,
    TestPlan,
    TestPlanItem,
    TestPlanRun,
    TestPlanRunItem,
    TestPlanRunResult,
    User,
)
from app.services import audit_protection
from app.services import test_environment_vocab as environment_vocab
from app.services import test_management_webhooks as webhooks
from app.services import test_plan_run_vocab as vocab
from app.services import test_signature_service as signatures
from app.services import test_signature_vocab as signature_vocab
from app.services.activity.service import ActorRef, record as record_activity
from app.services.test_baseline_service import project_release, save_first_versions
from app.services.test_environment_service import project_environments
from app.services.test_management_audit_service import audit_event
from app.services.test_management_service import (
    _require_reviewed_pr_version,
    execution_values,
    get_plan_or_404,
    recompute_plan_counts,
)
from app.services.test_plan_run_assignee_service import require_may_record
from app.services.test_plan_run_import_service import import_plan_results, plan_needs_import
from app.services.test_plan_run_store import (
    NewResult,
    PlanCase,
    append_result,
    insert_run,
    insert_run_items,
    latest_run,
    mirror_plan,
    plan_cases,
    run_counts,
)

_ITEM = TestPlanRunItem
FIRST_VERSION_SUMMARY = "The case as it stood when a test plan run first used it"


async def runs_enabled(db: AsyncSession, *, project_id: uuid.UUID, user: Any) -> bool:
    """The ``test_plan_runs`` flag for this project and caller (passes ``db``: no second session)."""
    from app.services import feature_flags  # noqa: PLC0415

    return bool(await feature_flags.is_enabled(vocab.FLAG, db=db, project_id=project_id, user=user))


async def require_runs(db: AsyncSession, project_id: uuid.UUID, user: Any) -> None:
    if not await runs_enabled(db, project_id=project_id, user=user):
        raise HTTPException(status_code=404, detail=vocab.OFF)


async def lock_run(db: AsyncSession, run: TestPlanRun) -> tuple[TestPlan, TestPlanRun]:
    """The run's plan, locked, and the run as it reads under that lock."""
    plan = await get_plan_or_404(db, run.plan_id, for_update=True)
    statement = (
        select(TestPlanRun).where(TestPlanRun.id == run.id)
        .with_for_update().execution_options(populate_existing=True)
    )
    current = (await db.execute(statement)).scalar_one_or_none()
    if current is None:
        raise HTTPException(status_code=404, detail=vocab.NOT_FOUND)
    return plan, current


def _refuse(detail: str) -> HTTPException:
    return HTTPException(status_code=409, detail=detail)


# ── starting ─────────────────────────────────────────────────────────────────


async def _items_to_run(db: AsyncSession, plan: TestPlan, *, save_versions: bool) -> list[PlanCase]:
    """The plan's cases; with ``save_versions`` one from before version history gets its first saved version."""
    cases = await plan_cases(db, plan)
    if len(cases) > vocab.MAX_ITEMS:
        raise HTTPException(status_code=422, detail=vocab.TOO_MANY.format(count=f"{len(cases):,}"))
    if save_versions and any(item.case.current and not item.case.recorded for item in cases):
        await save_first_versions(db, [item.case for item in cases], summary=FIRST_VERSION_SUMMARY)
        cases = await plan_cases(db, plan)
    return cases


async def _import_older_results(db: AsyncSession, plan: TestPlan) -> None:
    """Every write to a plan's runs brings in the results no run holds yet, so their order is kept."""
    if await plan_needs_import(db, plan.id):
        await import_plan_results(db, plan)


async def start_runs(
    db: AsyncSession, plan_id: uuid.UUID, actor: User, *, name: Optional[str] = None,
    release_id: Optional[uuid.UUID] = None, build: Optional[str] = None,
    environment_ids: Sequence[uuid.UUID] = (),
) -> list[TestPlanRun]:
    """A new run of the plan, or one for each environment. The plan then shows the last of them.

    Results from before runs go into a run of their own first.
    """
    plan = await get_plan_or_404(db, plan_id, for_update=True)
    release = await project_release(db, plan.project_id, release_id)
    environments = await project_environments(db, plan.project_id, environment_ids)
    cases = await _items_to_run(db, plan, save_versions=True)
    if not cases:
        raise HTTPException(status_code=422, detail=vocab.PLAN_EMPTY)
    if len(cases) * len(environments) > vocab.MAX_ITEMS:
        raise HTTPException(status_code=422, detail=environment_vocab.TOO_MANY_RUNS.format(
            count=f"{len(cases):,}", environments=len(environments),
        ))
    await _import_older_results(db, plan)
    newest = await latest_run(db, plan.id)
    first = newest.number + 1 if newest else 1
    matrix_id = uuid.uuid4() if len(environments) > 1 else None
    started: list[TestPlanRun] = []
    for number, environment in enumerate(environments or [None], start=first):
        run = await insert_run(
            db, plan, number=number, name=name or f"Run {number}", source=vocab.PERSON,
            created_by_id=actor.id, release=release, build=build, environment=environment, matrix_id=matrix_id,
        )
        await insert_run_items(db, run, cases)
        await audit_event(
            db, "test_plan_run", run.id, plan.project_id, "created", actor,
            new_values=_facts(plan, run, test_cases=len(cases)),
            details=f"\"{run.name}\" of plan \"{plan.name}\" started{_on(run)} with {_cases(len(cases))}",
        )
        await _feed(db, plan, run, "test_plan_run.created", actor, count=len(cases))
        started.append(run)
    await mirror_plan(db, plan, started[-1])
    return started


async def add_new_cases(db: AsyncSession, run: TestPlanRun, actor: User) -> int:
    """Add the cases the plan gained since the run was started. Answers how many."""
    plan, run = await lock_run(db, run)
    if run.state == vocab.CLOSED:
        raise _refuse(vocab.CLOSED_NO_EDIT.format(name=run.name))
    held = set((await db.execute(select(_ITEM.test_case_id).where(_ITEM.run_id == run.id))).scalars().all())
    new = [item for item in await _items_to_run(db, plan, save_versions=True) if item.case.case_id not in held]
    if not new:
        return 0
    await insert_run_items(db, run, new)
    await audit_event(
        db, "test_plan_run", run.id, plan.project_id, "cases_added", actor,
        new_values=_facts(plan, run, added=len(new)),
        details=f"{_cases(len(new))} added to \"{run.name}\" from its plan",
    )
    return len(new)


# ── the run itself ───────────────────────────────────────────────────────────


def _cases(number: int) -> str:
    return "1 test case" if number == 1 else f"{number} test cases"


def _on(run: TestPlanRun) -> str:
    return f" on {run.environment_name}" if run.environment_name else ""


def _facts(plan: TestPlan, run: TestPlanRun, **more: Any) -> dict[str, Any]:
    """The run as its audit rows keep it."""
    facts = {"plan": plan.name, "run": run.name, "number": run.number, "release": run.release_name,
             "build": run.build, "environment": run.environment_name}
    return {key: value for key, value in {**facts, **more}.items() if value is not None}


async def _feed(
    db: AsyncSession, plan: TestPlan, run: TestPlanRun, event_type: str, actor: User, **context: Any,
) -> None:
    await record_activity(
        db, project_id=plan.project_id, event_type=event_type, actor=ActorRef.from_user(actor),
        entity_id=run.id, entity_label=run.name, context={"plan": plan.name, **context},
    )


def _shown(run: TestPlanRun) -> dict[str, Optional[str]]:
    return {"name": run.name, "release": run.release_name, "build": run.build, "environment": run.environment_name}


async def update_run(db: AsyncSession, run: TestPlanRun, changes: dict[str, Any], actor: User) -> TestPlanRun:
    """Change the name, release, build or environment of an open run. Only the fields that were sent."""
    plan, run = await lock_run(db, run)
    if run.state == vocab.CLOSED:
        raise _refuse(vocab.CLOSED_NO_EDIT.format(name=run.name))
    before = _shown(run)
    if changes.get("name"):
        run.name = changes["name"]
    if "build" in changes:
        run.build = changes["build"]
    if "release_id" in changes:
        release = await project_release(db, plan.project_id, changes["release_id"])
        run.release_id, run.release_name = (release.id, release.name) if release else (None, None)
    if "environment_id" in changes:
        chosen = [changes["environment_id"]] if changes["environment_id"] else []
        environments = await project_environments(db, plan.project_id, chosen)
        run.environment_id, run.environment_name = (
            (environments[0].id, environments[0].name) if environments else (None, None)
        )
    after = _shown(run)
    changed = [key for key in after if after[key] != before[key]]
    if changed:
        await audit_event(
            db, "test_plan_run", run.id, plan.project_id, "updated", actor,
            old_values={key: before[key] for key in changed}, new_values={key: after[key] for key in changed},
            details=f"\"{run.name}\" of plan \"{plan.name}\": {', '.join(changed)} changed",
        )
    return run


async def close_run(
    db: AsyncSession, run: TestPlanRun, actor: User, *, expected_digest: Optional[str] = None,
    signing: Optional[signatures.Signing] = None,
) -> TestPlanRun:
    """Make the run's results final. ``expected_digest`` (``sign_off_facts``) refuses results the caller has not seen."""
    plan, run = await lock_run(db, run)
    if run.state == vocab.CLOSED:
        raise _refuse(vocab.ALREADY_CLOSED.format(name=run.name))
    await signatures.require_signature(db, plan.project_id, signing, actor)
    await _import_older_results(db, plan)
    if expected_digest is not None and expected_digest != await _content(db, run):
        raise _refuse(signature_vocab.RUN_CHANGED)
    counts = (await run_counts(db, [run.id]))[run.id]
    run.state = vocab.CLOSED
    run.closed_by_id = actor.id
    run.closed_at = datetime.now(timezone.utc)
    await audit_event(
        db, "test_plan_run", run.id, plan.project_id, "closed", actor, new_values=_facts(plan, run, **counts),
        details=f"\"{run.name}\" of plan \"{plan.name}\" closed: {counts['total'] - counts['not_run']} of "
                f"{counts['total']} run, {counts['failed']} failed",
    )
    await _feed(db, plan, run, "test_plan_run.closed", actor)
    await webhooks.plan_run_closed(db, plan, run, counts)
    await signatures.sign(
        db, signing, actor, project_id=plan.project_id, entity_type=signature_vocab.PLAN_RUN, entity_id=run.id,
        label=f"{run.name}, {plan.name}", action=signature_vocab.CLOSE,
    )
    return run


async def _content(db: AsyncSession, run: TestPlanRun) -> Optional[str]:
    return await signatures.content_digest(db, signature_vocab.PLAN_RUN, run.id)


async def sign_off_facts(db: AsyncSession, run: TestPlanRun) -> dict[str, Any]:
    """What a person closing the run signs: its counts, and the digest that closing it is checked against."""
    return {**(await run_counts(db, [run.id]))[run.id], "content_digest": await _content(db, run)}


async def _open_again(db: AsyncSession, plan: TestPlan, run: TestPlanRun, actor: User, reason: str) -> None:
    run.state = vocab.OPEN
    run.closed_by_id = run.closed_at = None
    await audit_event(
        db, "test_plan_run", run.id, plan.project_id, "reopened", actor, new_values=_facts(plan, run),
        reason=reason, details=f"\"{run.name}\" of plan \"{plan.name}\" reopened: {reason}",
    )


async def reopen_run(db: AsyncSession, run: TestPlanRun, reason: str, actor: User) -> TestPlanRun:
    plan, run = await lock_run(db, run)
    if run.state != vocab.CLOSED:
        raise _refuse(vocab.NOT_CLOSED.format(name=run.name))
    await _open_again(db, plan, run, actor, reason)
    await _feed(db, plan, run, "test_plan_run.reopened", actor, reason=reason)
    return run


async def delete_empty_run(db: AsyncSession, run: TestPlanRun, actor: User) -> None:
    """Remove a run nothing was recorded in. The plan then shows the run before it."""
    plan, run = await lock_run(db, run)
    recorded = await db.scalar(select(func.sum(_ITEM.result_count)).where(_ITEM.run_id == run.id))
    if recorded:
        raise _refuse(vocab.HAS_RESULTS.format(name=run.name))
    await audit_event(
        db, "test_plan_run", run.id, plan.project_id, "deleted", actor, old_values=_facts(plan, run),
        details=f"\"{run.name}\" of plan \"{plan.name}\" deleted: it had no results",
    )
    await db.execute(delete(_ITEM).where(_ITEM.run_id == run.id))
    await db.execute(delete(TestPlanRun).where(TestPlanRun.id == run.id))
    newest = await latest_run(db, plan.id)
    if newest is not None:
        await mirror_plan(db, plan, newest)


async def delete_plan_without_results(db: AsyncSession, plan_id: uuid.UUID, actor: User) -> None:
    """Remove a plan nothing was ever recorded in, with its items, versions and empty runs (TM-8 W4).

    409 for a plan with a result: in its current run, in an earlier one, or
    from before runs. Such a plan is archived instead. Every way to record a
    result locks the plan first, so none can arrive between this check and the
    delete: it waits, and then finds no plan.
    """
    plan = await get_plan_or_404(db, plan_id, for_update=True)
    recorded = await db.scalar(
        select(func.sum(_ITEM.result_count)).join(TestPlanRun, TestPlanRun.id == _ITEM.run_id)
        .where(TestPlanRun.plan_id == plan.id)
    )
    if recorded or await plan_needs_import(db, plan.id):
        instead = "" if plan.status == "archived" else vocab.ARCHIVE_INSTEAD
        raise _refuse(vocab.PLAN_HAS_RESULTS.format(name=plan.name) + instead)
    names = (
        await db.scalars(select(TestPlanRun.name).where(TestPlanRun.plan_id == plan.id).order_by(TestPlanRun.number))
    ).all()
    await audit_event(
        db, "test_plan", plan.id, plan.project_id, "deleted", actor,
        old_values={
            "name": plan.name, "status": plan.status, "version": plan.version, "test_cases": plan.total_cases,
            "runs": list(names),
        },
        details=f"Test plan '{plan.name}' deleted: it had no results",
    )
    # The database removes the plan's items, versions and runs with it, and
    # empties the link of a baseline or a clone made from it.
    async with audit_protection.removing(db, "plan_deleted"):
        await db.execute(delete(TestPlan).where(TestPlan.id == plan.id))


# ── results ──────────────────────────────────────────────────────────────────


async def version_steps(db: AsyncSession, item: TestPlanRunItem) -> Optional[list[dict[str, Any]]]:
    """The steps of the version the item is run at, in order; None when that version was never saved.

    A case from before version history has no saved row; while it is still at
    that version, the case itself reads the same.
    """
    saved = (
        await db.execute(
            select(TestCaseVersion.id, TestCaseVersion.steps)
            .where(TestCaseVersion.test_case_id == item.test_case_id, TestCaseVersion.version == item.case_version)
        )
    ).first()
    if saved is None:
        saved = (
            await db.execute(
                select(ManagedTestCase.id, ManagedTestCase.steps)
                .where(ManagedTestCase.id == item.test_case_id,
                       func.coalesce(ManagedTestCase.version, 1) == item.case_version)
            )
        ).first()
    if saved is None:
        return None
    return [step for step in (saved.steps or []) if isinstance(step, dict)]


async def _checked_steps(
    db: AsyncSession, item: TestPlanRunItem, sent: Sequence[tuple[int, str, Optional[str]]],
) -> list[tuple[int, str, Optional[str]]]:
    """The step outcomes, each for a step the version has, once."""
    if not sent:
        return []
    steps = await version_steps(db, item)
    if steps is None:
        raise HTTPException(status_code=422, detail=vocab.STEPS_NOT_RECORDED.format(version=item.case_version))
    seen: set[int] = set()
    for number, _status, _note in sent:
        if not 1 <= number <= len(steps):
            raise HTTPException(
                status_code=422, detail=vocab.STEP_UNKNOWN.format(number=number, version=item.case_version),
            )
        if number in seen:
            raise HTTPException(status_code=422, detail=vocab.STEP_TWICE.format(number=number))
        seen.add(number)
    return sorted(sent)


async def checked_result(
    db: AsyncSession, item: TestPlanRunItem, project_id: uuid.UUID, actor: User, *,
    status: Optional[str], notes: Optional[str], steps: Sequence[tuple[int, str, Optional[str]]],
) -> tuple[str, list[tuple[int, str, Optional[str]]]]:
    """The result's status and step outcomes, once ``actor`` may record them on this item; 403 or 422 otherwise."""
    await require_may_record(db, item, project_id, actor)
    # A later approval or a change to the plan pin cannot authorize the
    # earlier case version at which this run was started.
    await _require_reviewed_pr_version(db, item.test_case_id, item.case_version)
    checked = await _checked_steps(db, item, steps)
    outcome = status or vocab.status_from_steps(step_status for _number, step_status, _note in checked)
    if outcome is None:
        raise HTTPException(status_code=422, detail=vocab.RESULT_NEEDED)
    a_step_failed = any(step_status == vocab.FAILED for _number, step_status, _note in checked)
    if a_step_failed and outcome != vocab.FAILED and not notes:
        raise HTTPException(status_code=422, detail=vocab.FAILED_STEP_NEEDS_NOTE)
    return outcome, checked


async def record_run_result(
    db: AsyncSession, run: TestPlanRun, run_item_id: uuid.UUID, actor: User, *,
    status: Optional[str], notes: Optional[str] = None, duration_minutes: Optional[int] = None,
    steps: Sequence[tuple[int, str, Optional[str]]] = (),
) -> TestPlanRunItem:
    """Append a result to one item of the run. Without a ``status`` it follows from the steps."""
    plan, run = await lock_run(db, run)
    if run.state == vocab.CLOSED:
        raise _refuse(vocab.RUN_CLOSED.format(name=run.name))
    await _import_older_results(db, plan)
    statement = (
        select(_ITEM).where(_ITEM.id == run_item_id, _ITEM.run_id == run.id).execution_options(populate_existing=True)
    )
    item = (await db.execute(statement)).scalar_one_or_none()
    if item is None:
        raise HTTPException(status_code=404, detail=vocab.ITEM_NOT_FOUND)
    outcome, checked = await checked_result(
        db, item, plan.project_id, actor, status=status, notes=notes, steps=steps,
    )
    await _write_result(
        db, plan, run, item, actor, steps=checked,
        status=outcome, notes=notes, duration_minutes=duration_minutes,
    )
    return item


async def _write_result(
    db: AsyncSession, plan: TestPlan, run: TestPlanRun, item: TestPlanRunItem, actor: User, *,
    status: str, notes: Optional[str], duration_minutes: Optional[int],
    steps: Sequence[tuple[int, str, Optional[str]]],
) -> None:
    """The result, its audit row, its feed row and, for the plan's current run, the plan item that shows it."""
    recorded_at = datetime.now(timezone.utc)
    newest = await latest_run(db, plan.id)
    shown_on: Optional[TestPlanItem] = None
    if newest is not None and newest.id == run.id and item.plan_item_id is not None:
        shown_on = (
            await db.execute(
                select(TestPlanItem).where(TestPlanItem.id == item.plan_item_id)
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
    old_values = execution_values(shown_on) if shown_on is not None else {"execution_status": item.status}
    new_values: dict[str, Any] = {
        "execution_status": status, "execution_notes": notes, "actual_duration_minutes": duration_minutes,
        "executed_by_id": str(actor.id), "executed_at": recorded_at.isoformat(),
    }
    if steps:
        new_values["failed_steps"] = [number for number, step_status, _note in steps if step_status == vocab.FAILED]
    audit_id = await audit_event(
        db, "test_plan_item" if item.plan_item_id is not None else "test_plan_run_item",
        item.plan_item_id or item.id, plan.project_id, "executed", actor,
        old_values=old_values, new_values=new_values, details=_result_details(plan, run, item, status),
    )
    await append_result(db, item, NewResult(
        status=status, recorded_at=recorded_at, recorded_by_id=actor.id, notes=notes,
        duration_minutes=duration_minutes, case_version=item.case_version, audit_log_id=audit_id, steps=steps,
    ))
    if shown_on is not None:
        shown_on.execution_status = status
        shown_on.executed_by_id = actor.id
        shown_on.executed_at = recorded_at
        shown_on.execution_notes = notes
        shown_on.actual_duration_minutes = duration_minutes
        shown_on.executed_case_version = item.case_version
        await recompute_plan_counts(db, plan)
    await _feed_result(db, plan, run, item, status, actor)


def _result_details(plan: TestPlan, run: TestPlanRun, item: TestPlanRunItem, status: str) -> str:
    return f"\"{item.case_title[:200]}\" {status} in \"{run.name}\"{_on(run)} of plan \"{plan.name[:200]}\""


async def _feed_result(
    db: AsyncSession, plan: TestPlan, run: TestPlanRun, item: TestPlanRunItem, status: str, actor: User,
) -> None:
    await record_activity(
        db, project_id=plan.project_id, event_type="test_plan_run.result_recorded", actor=ActorRef.from_user(actor),
        entity_id=item.test_case_id, entity_label=item.case_title,
        context={"result": status, "run": run.name, "plan": plan.name},
    )


# ── the v1 route: a result recorded on the plan ──────────────────────────────


async def run_for_a_plan_result(db: AsyncSession, plan: TestPlan, actor: User) -> tuple[TestPlanRun, bool]:
    """The run a result recorded on the plan goes into, and whether the project has the feature on.

    The caller holds the plan's row lock and has not changed the plan item
    yet. A plan without a run gets one: its older results as "Imported
    results", or "Run 1". A closed current run refuses the result while the
    feature is on. With it off nobody can open a run, so the result opens the
    closed one again and the audit trail says so.
    """
    enabled = await runs_enabled(db, project_id=plan.project_id, user=actor)
    await _import_older_results(db, plan)
    run = await latest_run(db, plan.id)
    if run is None:
        run = await insert_run(db, plan, number=1, name="Run 1", source=vocab.RESULT, created_by_id=actor.id)
        await insert_run_items(db, run, await _items_to_run(db, plan, save_versions=enabled))
    elif run.state == vocab.CLOSED:
        if enabled:
            raise _refuse(vocab.RUN_CLOSED.format(name=run.name))
        await _open_again(db, plan, run, actor, vocab.OPENED_BY_A_RESULT)
    return run, enabled


async def add_plan_result(
    db: AsyncSession, plan: TestPlan, run: TestPlanRun, item: TestPlanItem, actor: User, *,
    audit_id: Optional[uuid.UUID], enabled: bool,
) -> None:
    """Append the result just recorded on a plan item to the plan's current run.

    A case the plan gained since the run was started is added to the run
    first. The result names the version it ran against, which is the plan
    item's, also where the run was started with an older one. With the feature
    off nobody can see or change an assignment, so none holds a result back.
    """
    ran = await _run_item_of(db, plan, run, item)
    if enabled:
        await require_may_record(db, ran, plan.project_id, actor)
    await append_result(db, ran, NewResult(
        status=item.execution_status, recorded_at=item.executed_at or datetime.now(timezone.utc),
        recorded_by_id=actor.id, notes=item.execution_notes, duration_minutes=item.actual_duration_minutes,
        case_version=item.executed_case_version, audit_log_id=audit_id,
    ))
    if enabled:
        await _feed_result(db, plan, run, ran, item.execution_status, actor)


async def _run_item_of(
    db: AsyncSession, plan: TestPlan, run: TestPlanRun, item: TestPlanItem,
) -> TestPlanRunItem:
    statement = (
        select(_ITEM).where(_ITEM.run_id == run.id, _ITEM.test_case_id == item.test_case_id)
        .execution_options(populate_existing=True)
    )
    found = (await db.execute(statement)).scalar_one_or_none()
    if found is None:
        await insert_run_items(db, run, [one for one in await plan_cases(db, plan) if one.plan_item_id == item.id])
        found = (await db.execute(statement)).scalar_one()
    if found.plan_item_id != item.id:
        found.plan_item_id = item.id     # taken out of the plan and put back since
    return found


async def keep_results_of(db: AsyncSession, plan: TestPlan, leaving: Sequence[TestPlanItem]) -> None:
    """Before items leave the plan: a result only the item holds goes into a run first, where it stays.

    The caller holds the plan's row.
    """
    if any(item.execution_status in vocab.RESULT_STATUSES for item in leaving):
        await _import_older_results(db, plan)


async def show_the_current_run(db: AsyncSession, plan: TestPlan, actor: User) -> None:
    """After cases were added to the plan: one its current run already holds shows that run's result again.

    Only with the feature on; off, a case put back into a plan is not run, as before.
    """
    if not await runs_enabled(db, project_id=plan.project_id, user=actor):
        return
    newest = await latest_run(db, plan.id)
    if newest is not None:
        await mirror_plan(db, plan, newest)


async def results_of(db: AsyncSession, item: TestPlanRunItem) -> list[Any]:
    """The item's results with who recorded each, newest first."""
    result = TestPlanRunResult
    return list((
        await db.execute(
            select(result, func.coalesce(func.nullif(User.full_name, ""), User.username).label("recorded_by"))
            .outerjoin(User, User.id == result.recorded_by_id)
            .where(result.run_item_id == item.id)
            .order_by(result.number.desc()).limit(vocab.RESULTS_LIMIT)
        )
    ).all())
