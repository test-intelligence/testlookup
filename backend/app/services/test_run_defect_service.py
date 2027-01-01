"""Defects from a failed result of a test plan run (TM-5 X7).

A person who runs the plan raises a defect from the result that failed, or
links one that is already open. The text is filled in from the case, its steps
with their outcomes, and the names of the attached files.

Raising follows the same rules as promoting a failure cluster
(``action_policy.check_defect_promotion_policy``): a severe defect, or one that
goes to Jira, waits for a QA lead in the Inbox, and the Jira issue is filed
when it is approved. A person who may not create defects in the project on
their own (a tester) can still raise one: it always waits for that approval.

A defect can be on several results, and a result can have several defects.
Only the link belongs to the result: the defect is changed on the Defects page.

Stages only; the route commits.
"""
from __future__ import annotations

import uuid
from typing import Any, Iterable, Optional, Sequence

from fastapi import HTTPException
from sqlalchemy import func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.metrics import defect_promotions_total
from app.core.permissions import Permission
from app.models.postgres import (
    Defect,
    FailureCategory,
    ManagedTestCase,
    TestPlan,
    TestPlanRun,
    TestPlanRunItem,
    TestPlanRunResult,
    TestPlanRunResultDefect,
    TestPlanRunStepResult,
    User,
    UserRole,
)
from app.services import defect_jira_service as jira
from app.services import test_plan_run_vocab as vocab
from app.services.action_policy import ActionStatus, check_defect_promotion_policy
from app.services.activity.service import ActorRef, record as record_activity
from app.services.defect_status import ACTIVE_STATUSES, STATUS_LABELS
from app.services.defect_triage_service import defect_label
from app.services.sql_utils import like_contains
from app.services.test_evidence_service import files_of_results, result_of_run
from app.services.test_management_audit_service import audit_event
from app.services.test_plan_run_assignee_service import name_column, records_for_others
from app.services.test_plan_run_service import lock_run, version_steps

_LINK = TestPlanRunResultDefect

TITLE_MAX, DESCRIPTION_MAX, COMPONENT_MAX = 255, 10_000, 255
#: Open defects offered for linking.
LINKABLE_MAX = 20

#: The Defects page's words for ``defects.severity``.
SEVERITIES = {"P0": "CRITICAL", "P1": "HIGH", "P2": "MEDIUM", "P3": "LOW"}
_PRIORITIES = {severity: priority for priority, severity in SEVERITIES.items()}
#: What a case of each severity suggests for a defect in it.
_SUGGESTED = {"blocker": "P0", "critical": "P1", "major": "P2", "minor": "P3", "trivial": "P3"}

NOT_FAILED = "Only a failed result can have a defect."
DEFECT_NOT_FOUND = "This defect is not in the project."
DEFECT_CLOSED = "This defect is {status}. Link one that is still open, or create a new one."
ALREADY_LINKED = "This defect is already linked to the result."
NOT_LINKED = "This defect is not linked to the result."
SAME_TITLE = "This result already has an open defect with this title."
NO_JIRA = "Jira is not set up, so no Jira issue can be created."
NO_JIRA_OFFLINE = "Offline mode is on, so no Jira issue can be created."
NO_JIRA_PROJECT = "This project has no Jira project, so no Jira issue can be created."
NOT_YOUR_LINK = "Only the person who linked this defect, a QA engineer or a QA lead can remove the link."
BY_A_TESTER = "Created by a person without the QA engineer role"


def _refuse(status: int, sentence: str) -> HTTPException:
    return HTTPException(status_code=status, detail=sentence)


def _clip(text: Optional[str], length: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= length else text[:length - 1].rstrip() + "…"


async def _failed_result(
    db: AsyncSession, run: TestPlanRun, result_id: uuid.UUID,
) -> tuple[TestPlanRunResult, TestPlanRunItem]:
    result, item = await result_of_run(db, run, result_id)
    if result.status != vocab.FAILED:
        raise _refuse(409, NOT_FAILED)
    return result, item


async def _creates_alone(db: AsyncSession, project_id: uuid.UUID, actor: User) -> bool:
    from app.core.deps import holds_role_for_project_write  # noqa: PLC0415

    return await holds_role_for_project_write(
        db, actor, project_id, UserRole.QA_ENGINEER, permission=Permission.DEFECT_CREATE,
    )


async def _jira_project(db: AsyncSession, project_id: uuid.UUID, actor: User) -> tuple[Optional[str], Optional[str]]:
    """The Jira project an issue would be filed under, or the reason none can be."""
    config = await jira.resolve_jira_config(db)
    reason = jira.availability_reason(config)
    if reason:
        return None, NO_JIRA_OFFLINE if reason == "offline_mode" else NO_JIRA
    key = (await jira.jira_key_scope(db, project_id, actor, cfg=config)).bound_key
    return (key, None) if key else (None, NO_JIRA_PROJECT)


# ── what the form starts with ────────────────────────────────────────────────


async def draft(db: AsyncSession, run: TestPlanRun, result_id: uuid.UUID, actor: User) -> dict[str, Any]:
    """The defect as the failed result describes it."""
    result, item = await _failed_result(db, run, result_id)
    plan_name = await db.scalar(select(TestPlan.name).where(TestPlan.id == run.plan_id))
    case = await db.get(ManagedTestCase, item.test_case_id)
    steps = await version_steps(db, item) if result.case_version in (None, item.case_version) else None
    outcomes = (
        await db.execute(
            select(TestPlanRunStepResult).where(TestPlanRunStepResult.result_id == result.id)
            .order_by(TestPlanRunStepResult.step_number)
        )
    ).scalars().all()
    files = (await files_of_results(db, [result.id])).get(result.id, [])
    project_key, no_jira = await _jira_project(db, run.project_id, actor)
    failed = [step.step_number for step in outcomes if step.status == vocab.FAILED]
    return {
        "title": _title(item.case_title, failed),
        "description": _description(run, str(plan_name or ""), item, result, case, steps, outcomes, files),
        "severity": _SUGGESTED.get(str(getattr(case, "severity", "") or "").lower(), "P2"),
        "component": _clip(getattr(case, "feature_area", None), COMPONENT_MAX) or None,
        "jira_project_key": project_key, "jira_refusal": no_jira,
        "always_reviewed": not await _creates_alone(db, run.project_id, actor),
    }


def _title(case_title: str, failed: Sequence[int]) -> str:
    where = ""
    if len(failed) == 1:
        where = f": step {failed[0]} failed"
    elif failed:
        where = f": steps {', '.join(str(number) for number in failed[:5])} failed"
    return _clip(case_title, TITLE_MAX - len(where)) + where


def _description(
    run: TestPlanRun, plan_name: str, item: TestPlanRunItem, result: TestPlanRunResult,
    case: Optional[ManagedTestCase], steps: Optional[list[dict[str, Any]]],
    outcomes: Sequence[TestPlanRunStepResult], files: Sequence[dict[str, Any]],
) -> str:
    """Plain text: what was run and where, the steps with their outcomes, the notes and the files. No names of people."""
    version = result.case_version or item.case_version
    head = [f"Test case: {item.case_title} (version {version})", f"Run: {run.name} of the test plan {plan_name}"]
    head += [
        f"{label}: {value}" for label, value in
        (("Release", run.release_name), ("Build", run.build), ("Environment", run.environment_name)) if value
    ]
    parts = ["\n".join(head)]
    found = {step.step_number: step for step in outcomes}
    if steps:
        parts.append("\n".join(["Steps:", *(_step(n, step, found.get(n)) for n, step in enumerate(steps, start=1))]))
    elif found:
        parts.append("\n".join(["Steps:", *(_step(number, {}, step) for number, step in found.items())]))
    expected = (getattr(case, "expected_result", None) or "").strip()
    if expected and not any(step.status == vocab.FAILED for step in outcomes) and version == item.case_version:
        parts.append(f"Expected result: {expected}")
    if (result.notes or "").strip():
        parts.append(f"Notes:\n{result.notes}")
    if files:
        parts.append("Files on the result: " + ", ".join(str(file["file_name"]) for file in files))
    text = "\n\n".join(parts)
    return text if len(text) <= DESCRIPTION_MAX else text[:DESCRIPTION_MAX - 1] + "…"


def _step(number: int, step: dict[str, Any], outcome: Optional[TestPlanRunStepResult]) -> str:
    text = f"{number}. {str(step.get('action') or '').strip() or f'Step {number}'}"
    if outcome is None:
        return text
    text += f" ({outcome.status})"
    if outcome.status == vocab.FAILED and str(step.get("expected_result") or "").strip():
        text += f"\n   Expected: {str(step['expected_result']).strip()}"
    if (outcome.note or "").strip():
        text += f"\n   Note: {str(outcome.note).strip()}"
    return text


# ── the defects a result can be linked to ────────────────────────────────────


def defects_of_case(test_case_id: uuid.UUID) -> Any:
    """The ids of the defects linked to a result of this case, in any run."""
    return (
        select(_LINK.defect_id)
        .join(TestPlanRunResult, TestPlanRunResult.id == _LINK.result_id)
        .join(TestPlanRunItem, TestPlanRunItem.id == TestPlanRunResult.run_item_id)
        .where(TestPlanRunItem.test_case_id == test_case_id)
    )


async def linkable(
    db: AsyncSession, run: TestPlanRun, result_id: uuid.UUID, search: Optional[str] = None,
) -> list[dict[str, Any]]:
    """Open defects of the project that are not on the result yet: this case's first, then the newest."""
    _result, item = await _failed_result(db, run, result_id)
    same_case = Defect.id.in_(defects_of_case(item.test_case_id))
    statement = (
        select(Defect, same_case.label("same_case"))
        .where(
            Defect.project_id == run.project_id, Defect.resolution_status.in_(ACTIVE_STATUSES),
            Defect.id.not_in(select(_LINK.defect_id).where(_LINK.result_id == result_id)),
        )
        .order_by(same_case.desc(), Defect.created_at.desc(), Defect.id).limit(LINKABLE_MAX)
    )
    if (search or "").strip():
        wanted = like_contains(str(search).strip())
        statement = statement.where(or_(
            Defect.title.ilike(wanted, escape="\\"), Defect.jira_ticket_id.ilike(wanted, escape="\\"),
        ))
    return [
        {**_facts(defect), "same_case": bool(same)} for defect, same in (await db.execute(statement)).all()
    ]


def _facts(defect: Defect) -> dict[str, Any]:
    return {
        "id": defect.id, "title": defect.title or "Untitled defect",
        "severity": _PRIORITIES.get(str(defect.severity or "").upper()),
        "status": defect.resolution_status, "waits_for_review": _waits(defect),
        "jira_key": defect.jira_ticket_id, "jira_url": defect.jira_ticket_url,
    }


def _waits(defect: Defect) -> bool:
    return defect.approval_status == ActionStatus.PENDING_REVIEW.value and defect.resolution_status in ACTIVE_STATUSES


async def defects_of_results(
    db: AsyncSession, result_ids: Iterable[uuid.UUID],
) -> dict[uuid.UUID, list[dict[str, Any]]]:
    """The defects of each result, in the order they were linked."""
    wanted = list(result_ids)
    if not wanted:
        return {}
    rows = (
        await db.execute(
            select(_LINK, Defect, name_column(User).label("linked_by"))
            .join(Defect, Defect.id == _LINK.defect_id).outerjoin(User, User.id == _LINK.linked_by_id)
            .where(_LINK.result_id.in_(wanted)).order_by(_LINK.linked_at, _LINK.defect_id)
        )
    ).all()
    found: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for link, defect, linked_by in rows:
        found.setdefault(link.result_id, []).append({
            **_facts(defect), "linked_by_id": link.linked_by_id, "linked_by_name": linked_by,
            "linked_at": link.linked_at,
        })
    return found


# ── raising and linking ──────────────────────────────────────────────────────


async def create(
    db: AsyncSession, run: TestPlanRun, result_id: uuid.UUID, actor: User, *,
    title: str, description: Optional[str], severity: str, component: Optional[str], file_in_jira: bool,
) -> Defect:
    """Raise a defect from the result. In Jira it is filed once a QA lead approves it."""
    plan, run = await lock_run(db, run)
    _result, item = await _failed_result(db, run, result_id)
    title = _clip(title, TITLE_MAX)
    await _refuse_same_title(db, result_id, title)
    project_key: Optional[str] = None
    if file_in_jira:
        project_key, refusal = await _jira_project(db, run.project_id, actor)
        if refusal:
            raise _refuse(409, refusal)
    stored_severity = SEVERITIES[severity]
    policy = await check_defect_promotion_policy(
        db, project_id=str(run.project_id), severity=stored_severity, has_jira_key=project_key is not None,
    )
    reasons = list(policy["policy_reasons"])
    if not await _creates_alone(db, run.project_id, actor):
        reasons.insert(0, BY_A_TESTER)
    waits = bool(reasons) or bool(policy["requires_approval"])
    approval = ActionStatus.PENDING_REVIEW.value if waits else ActionStatus.APPROVED.value
    defect_id = uuid.uuid4()
    defect = Defect(
        id=defect_id, project_id=run.project_id, title=title,
        description=(description or "").strip()[:DESCRIPTION_MAX] or None,
        severity=stored_severity, failure_category=FailureCategory.PRODUCT_BUG,
        component=_clip(component, COMPONENT_MAX) or None, release_id=run.release_id, resolution_status="OPEN",
        promotion_source=jira.FROM_PLAN_RUN, approval_status=approval,
        # Its own signature: another failure of the same case is another defect, and gets another issue.
        signature_fingerprint=f"plan-run:{defect_id}",
        policy_evaluation={
            **policy, "initial_status": approval, "requires_approval": waits, "policy_reasons": reasons,
            "jira_project_key": project_key, "source_plan_run_id": str(run.id), "source_result_id": str(result_id),
            "proposed_by_user_id": str(actor.id),
        },
    )
    db.add(defect)
    await db.flush()
    await _add_link(db, plan, run, item, result_id, defect, actor, created=True)
    defect_promotions_total.labels(result="pending_review" if waits else "local_only").inc()
    return defect


async def _refuse_same_title(db: AsyncSession, result_id: uuid.UUID, title: str) -> None:
    """The button pressed twice, or two people at once: the plan's lock lets one of them in first."""
    same = await db.scalar(
        select(literal(1)).select_from(_LINK).join(Defect, Defect.id == _LINK.defect_id)
        .where(_LINK.result_id == result_id, func.lower(Defect.title) == title.lower(),
               Defect.resolution_status.in_(ACTIVE_STATUSES)).limit(1)
    )
    if same:
        raise _refuse(409, SAME_TITLE)


async def link(
    db: AsyncSession, run: TestPlanRun, result_id: uuid.UUID, defect_id: uuid.UUID, actor: User,
) -> Defect:
    """Put an open defect of the project on the result."""
    plan, run = await lock_run(db, run)
    _result, item = await _failed_result(db, run, result_id)
    defect = await db.get(Defect, defect_id)
    if defect is None or defect.project_id != run.project_id:
        raise _refuse(404, DEFECT_NOT_FOUND)
    if await db.get(_LINK, (result_id, defect_id)) is not None:
        raise _refuse(409, ALREADY_LINKED)
    if defect.resolution_status not in ACTIVE_STATUSES:
        status = str(defect.resolution_status or "").upper()
        raise _refuse(409, DEFECT_CLOSED.format(status=STATUS_LABELS.get(status, "closed").lower()))
    await _add_link(db, plan, run, item, result_id, defect, actor, created=False)
    return defect


async def _add_link(
    db: AsyncSession, plan: TestPlan, run: TestPlanRun, item: TestPlanRunItem, result_id: uuid.UUID,
    defect: Defect, actor: User, *, created: bool,
) -> None:
    db.add(_LINK(result_id=result_id, defect_id=defect.id, linked_by_id=actor.id))
    await db.flush()
    label = defect_label(defect)
    await audit_event(
        db, "test_plan_item" if item.plan_item_id is not None else "test_plan_run_item",
        item.plan_item_id or item.id, plan.project_id, "defect_created" if created else "defect_linked", actor,
        new_values=_audited(result_id, defect),
        details=f"Defect \"{label}\" {'created from' if created else 'linked to'} a failed result of "
                f"\"{item.case_title[:200]}\" in \"{run.name}\" of plan \"{plan.name[:200]}\"",
    )
    await record_activity(
        db, project_id=plan.project_id,
        event_type="defect.created_from_result" if created else "defect.linked_to_result",
        actor=ActorRef.from_user(actor), entity_id=defect.id, entity_label=label, entity_type="defect",
        release_id=run.release_id, context={"test_case": item.case_title[:200], "run": run.name},
    )


def _audited(result_id: uuid.UUID, defect: Defect) -> dict[str, Any]:
    return {
        "result_id": str(result_id), "defect_id": str(defect.id), "title": defect.title,
        "severity": defect.severity, "approval_status": defect.approval_status,
    }


async def unlink(
    db: AsyncSession, run: TestPlanRun, result_id: uuid.UUID, defect_id: uuid.UUID, actor: User,
) -> None:
    """Take a defect off the result; the defect itself stays."""
    plan, run = await lock_run(db, run)
    _result, item = await result_of_run(db, run, result_id)
    row, defect = await db.get(_LINK, (result_id, defect_id)), await db.get(Defect, defect_id)
    if row is None or defect is None:
        raise _refuse(404, NOT_LINKED)
    if row.linked_by_id != actor.id and not await records_for_others(db, run.project_id, actor):
        raise _refuse(403, NOT_YOUR_LINK)
    await audit_event(
        db, "test_plan_item" if item.plan_item_id is not None else "test_plan_run_item",
        item.plan_item_id or item.id, plan.project_id, "defect_unlinked", actor,
        old_values=_audited(result_id, defect),
        details=f"Defect \"{defect_label(defect)}\" taken off a result of \"{item.case_title[:200]}\" in "
                f"\"{run.name}\" of plan \"{plan.name[:200]}\"",
    )
    await db.delete(row)
