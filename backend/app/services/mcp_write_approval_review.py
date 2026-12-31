"""What a person reads on the approval page (issue 984): the request in words, with names in place of ids.

The approval row holds the action, the canonical arguments (mostly ids), the project id and the credential that
proposed it. This module turns them into:

* ``summary``: one sentence, for example "Quarantine test checkout_total_is_rounded in project Storefront for 14 days";
* ``target`` / ``target_kind``: what the action is about, by name;
* ``changes``: the rows of the before and after table (``field``, ``before``, ``after``);
* ``requested_by`` / ``requested_at``: the account, the key or connected assistant it used, and when.

Every name is read here, from the database, by the ids in the stored arguments and inside the approval's own project.
A name the assistant sent is never shown as the name of something: it can only appear as a proposed value, in the
"after" column. The caller (``load_for_review``) has already checked that the reader holds the action's role in the
project, so nothing here is shown to someone who could not open the target.

Arguments of the older actions are checked for their keys and ids only, so a value may have any JSON type. Nothing
here does arithmetic on one: a value is turned into text, and a request that cannot be described specifically falls
back to a generic sentence and one row per argument.
"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import credential_context
from app.models.postgres import (
    AIAnalysis,
    AgentConfig,
    ApiKey,
    ChangeRequest,
    ChangeSnapshot,
    FlakyQuarantineRequest,
    ManagedTestCase,
    McpWriteApproval,
    OAuthClient,
    OAuthGrant,
    Project,
    ProjectMember,
    Release,
    TestCase,
    TestPlan,
    TestPlanRun,
    TestPlanRunItem,
    TestRun,
    User,
)
from app.services import mcp_test_management_writes as test_management_writes

#: The longest value shown in a table cell. The whole value is in the raw data.
MAX_VALUE_CHARS = 2000
#: The longest name inside the sentence.
MAX_NAME_CHARS = 160

Change = dict[str, Optional[str]]


@dataclass
class Described:
    summary: str
    target: Optional[str] = None
    target_kind: Optional[str] = None
    changes: list[Change] = field(default_factory=list)


# ── values as text ────────────────────────────────────────────────────────────


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def as_text(value: Any) -> Optional[str]:
    """A stored or proposed value as a person reads it; ``None`` when there is none."""
    if value is None or value == "" or value == [] or value == {}:
        return None
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        return _clip(value, MAX_VALUE_CHARS)
    if isinstance(value, list) and all(isinstance(item, (str, int, float)) and not isinstance(item, bool) for item in value):
        return _clip(", ".join(str(item) for item in value), MAX_VALUE_CHARS)
    return _clip(json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False, default=str), MAX_VALUE_CHARS)


def _words(code: Any) -> Optional[str]:
    """``PRODUCT_BUG`` / ``recheck_scheduled`` as "Product bug" / "Recheck scheduled"."""
    text = as_text(code)
    if text is None:
        return None
    spaced = text.replace("_", " ").replace(".", " ").strip()
    return (spaced[:1].upper() + spaced[1:].lower()) if spaced else None


def _on_off(value: Any) -> Optional[str]:
    return ("On" if value else "Off") if isinstance(value, bool) else as_text(value)


def _count(value: Any, one: str, many: str) -> Optional[str]:
    """"14 days" / "1 day"; a value that is not a whole number is shown as it was sent."""
    if isinstance(value, int) and not isinstance(value, bool):
        return f"{value} {one if value == 1 else many}"
    text = as_text(value)
    return f"{text} {many}" if text is not None else None


def _name(value: Any, fallback: str) -> str:
    text = as_text(value)
    return _clip(" ".join(text.split()), MAX_NAME_CHARS) if text else fallback


def _quoted(value: Any, fallback: str) -> str:
    text = as_text(value)
    return f"“{_clip(' '.join(text.split()), MAX_NAME_CHARS)}”" if text else fallback


def _change(label: str, before: Any, after: Any) -> Change:
    return {"field": label, "before": as_text(before), "after": as_text(after)}


def _given(arguments: dict[str, Any], key: str, label: str, before: Any = None) -> list[Change]:
    """A row for an optional value, only when the request carries it."""
    return [_change(label, before, arguments[key])] if arguments.get(key) is not None else []


def _id(arguments: dict[str, Any], name: str) -> uuid.UUID:
    from app.services.mcp_write_approval_service import _uuid  # noqa: PLC0415 - it imports this module

    return _uuid(arguments, name)


def _person(full_name: Optional[str], username: Optional[str]) -> str:
    return full_name or username or "Someone whose account was removed"


def _run_label(build_number: Any, branch: Any) -> str:
    label = _name(build_number, "with no build number")
    return f"{label} ({_name(branch, '')})" if branch else label


def _test(name: Any, fingerprint: Any) -> str:
    return _name(name, f"with fingerprint {_name(fingerprint, 'unknown')}")


# ── one describer per action ──────────────────────────────────────────────────


async def _quarantine_request(db: AsyncSession, row: McpWriteApproval, arguments: dict[str, Any]) -> Any:
    return (await db.execute(
        select(FlakyQuarantineRequest).where(
            FlakyQuarantineRequest.id == _id(arguments, "request_id"),
            FlakyQuarantineRequest.project_id == row.project_id,
        )
    )).scalar_one_or_none()


async def _quarantine_approve(db: AsyncSession, row: McpWriteApproval, a: dict[str, Any], project: str) -> Optional[Described]:
    from app.services.flaky_quarantine_service import _DEFAULT_QUARANTINE_DAYS  # noqa: PLC0415 - a heavy module

    request = await _quarantine_request(db, row, a)
    if request is None:
        return None
    test = _test(request.test_name, request.test_fingerprint)
    # The length the write itself uses: the proposed one, else the request's own, else the default.
    days = a.get("quarantine_duration_days") or request.quarantine_duration_days or _DEFAULT_QUARANTINE_DAYS
    length = _count(days, "day", "days")
    return Described(
        f"Quarantine test {test} in project {project} for {length}",
        target=test, target_kind="Test",
        changes=[
            _change("Status", _words(request.status), "Quarantined"),
            _change("Quarantine length", None, length),
            _change("Counts towards the release gate", "Yes", "No, until the quarantine ends"),
            *_given(a, "notes", "Notes", request.reviewer_notes),
        ],
    )


async def _quarantine_reject(db: AsyncSession, row: McpWriteApproval, a: dict[str, Any], project: str) -> Optional[Described]:
    request = await _quarantine_request(db, row, a)
    if request is None:
        return None
    test = _test(request.test_name, request.test_fingerprint)
    return Described(
        f"Reject the request to quarantine test {test} in project {project}",
        target=test, target_kind="Test",
        changes=[
            _change("Status", _words(request.status), "Rejected. The test stays in normal rotation"),
            *_given(a, "notes", "Notes", request.reviewer_notes),
        ],
    )


async def _quarantine_release(db: AsyncSession, row: McpWriteApproval, a: dict[str, Any], project: str) -> Optional[Described]:
    request = await _quarantine_request(db, row, a)
    if request is None:
        return None
    test = _test(request.test_name, request.test_fingerprint)
    return Described(
        f"Release test {test} from quarantine in project {project}",
        target=test, target_kind="Test",
        changes=[
            _change("Status", _words(request.status), "Released. The test counts again"),
            *_given(a, "reason", "Reason"),
        ],
    )


async def _quarantine_promote(db: AsyncSession, row: McpWriteApproval, a: dict[str, Any], project: str) -> Optional[Described]:
    candidates = a.get("candidates")
    if not isinstance(candidates, list) or not candidates or not all(isinstance(item, dict) for item in candidates):
        return None
    ids = [_id(item, "request_id") for item in candidates]
    requests = (await db.execute(
        select(FlakyQuarantineRequest)
        .where(FlakyQuarantineRequest.id.in_(ids), FlakyQuarantineRequest.project_id == row.project_id)
        .order_by(FlakyQuarantineRequest.test_name, FlakyQuarantineRequest.id)
    )).scalars().all()
    if len(requests) != len(set(ids)):
        return None
    tests = [_test(request.test_name, request.test_fingerprint) for request in requests]
    changes = [
        _change(
            test,
            f"{_words(request.status)}, {_count(request.consecutive_passes, 'pass', 'passes')} in a row",
            "Released. The test counts again",
        )
        for test, request in zip(tests, requests)
    ]
    if len(tests) == 1:
        return Described(
            f"Release test {tests[0]} from quarantine in project {project}",
            target=tests[0], target_kind="Test", changes=changes,
        )
    return Described(
        f"Release {len(tests)} tests from quarantine in project {project}",
        target=f"{len(tests)} tests that kept passing", target_kind="Tests", changes=changes,
    )


async def _classification_correct(db: AsyncSession, row: McpWriteApproval, a: dict[str, Any], project: str) -> Optional[Described]:
    found = (await db.execute(
        select(AIAnalysis.failure_category, AIAnalysis.root_cause_summary, TestCase.test_name, TestCase.test_fingerprint)
        .join(TestCase, TestCase.id == AIAnalysis.test_case_id)
        .join(TestRun, TestRun.id == TestCase.test_run_id)
        .where(AIAnalysis.id == _id(a, "analysis_id"), TestRun.project_id == row.project_id)
    )).one_or_none()
    if found is None:
        return None
    test = _test(found.test_name, found.test_fingerprint)
    old, new = _words(found.failure_category), _words(a.get("corrected_category"))
    sentence = (
        f"Change the failure category of test {test} in project {project} from {old} to {new}"
        if old and new else f"Correct the failure category of test {test} in project {project}"
    )
    return Described(
        sentence, target=test, target_kind="Test",
        changes=[
            _change("Failure category", old, new),
            *_given(a, "corrected_root_cause", "Root cause", found.root_cause_summary),
            *_given(a, "comment", "Comment"),
        ],
    )


_OUTCOME_WORDS = {"fixed": "worked", "not_fixed": "did not work", "reverted": "was reverted"}


async def _classification_outcome(db: AsyncSession, row: McpWriteApproval, a: dict[str, Any], project: str) -> Optional[Described]:
    fingerprint = a.get("fingerprint")
    if not isinstance(fingerprint, str):
        return None
    found = (await db.execute(
        select(TestCase.test_name)
        .join(AIAnalysis, AIAnalysis.test_case_id == TestCase.id)
        .join(TestRun, TestRun.id == TestCase.test_run_id)
        .where(TestRun.project_id == row.project_id, TestCase.test_fingerprint == fingerprint)
        .order_by(AIAnalysis.created_at.desc())
        .limit(1)
    )).one_or_none()
    if found is None:
        return None
    test = _test(found.test_name, fingerprint)
    outcome = a.get("outcome")
    said = _OUTCOME_WORDS.get(outcome) if isinstance(outcome, str) else None
    sentence = (
        f"Record that the fix for test {test} in project {project} {said}"
        if said else f"Record a fix outcome for test {test} in project {project}"
    )
    return Described(
        sentence, target=test, target_kind="Test",
        changes=[
            _change("Fix outcome", None, _words(outcome)),
            *_given(a, "reference", "Reference"),
            *_given(a, "comment", "Comment"),
        ],
    )


async def _member_name(db: AsyncSession, project_id: uuid.UUID, user_id: Optional[uuid.UUID]) -> Optional[str]:
    """The name of a member of this project; ``None`` for anyone else, whose name this page must not give away."""
    if user_id is None:
        return None
    found = (await db.execute(
        select(User.full_name, User.username)
        .join(ProjectMember, ProjectMember.user_id == User.id)
        .where(User.id == user_id, ProjectMember.project_id == project_id)
        .limit(1)
    )).one_or_none()
    return _person(found.full_name, found.username) if found is not None else None


_NOT_A_MEMBER = "An account that is not a member of this project"


async def _failure_assign(db: AsyncSession, row: McpWriteApproval, a: dict[str, Any], project: str) -> Optional[Described]:
    found = (await db.execute(
        select(TestCase.test_name, TestCase.test_fingerprint, TestCase.assigned_to_user_id)
        .join(TestRun, TestRun.id == TestCase.test_run_id)
        .where(TestCase.id == _id(a, "test_case_id"), TestRun.project_id == row.project_id)
    )).one_or_none()
    if found is None:
        return None
    test = _test(found.test_name, found.test_fingerprint)
    now = "Nobody"
    if found.assigned_to_user_id is not None:
        now = await _member_name(db, row.project_id, found.assigned_to_user_id) or _NOT_A_MEMBER
    after = await _member_name(db, row.project_id, _id(a, "new_assignee_user_id")) or _NOT_A_MEMBER
    to = after if after != _NOT_A_MEMBER else "an account that is not a member of this project"
    return Described(
        f"Assign the failure of test {test} in project {project} to {to}",
        target=test, target_kind="Test", changes=[_change("Assigned to", now, after)],
    )


async def _transition_policy(db: AsyncSession, row: McpWriteApproval, a: dict[str, Any], project: str) -> Optional[Described]:
    from app.services.notification_transitions import get_effective_policy  # noqa: PLC0415 - a heavy module

    policy = await get_effective_policy(db, row.project_id)

    def events(value: Any) -> Optional[str]:
        if not isinstance(value, (list, tuple)):
            return as_text(value)
        return ", ".join(str(_words(event)) for event in value) or "None"

    rows = [
        ("per_run_events_enabled", "Notify on every run", _on_off, policy.per_run_events_enabled),
        ("transitions_enabled", "Notify on state changes", _on_off, policy.transitions_enabled),
        ("enabled_events", "State changes sent", events, list(policy.enabled_events)),
        ("consecutive_failure_threshold", "Failed runs in a row before “Test newly failing”", as_text,
         policy.consecutive_failure_threshold),
    ]
    return Described(
        f"Change the notification policy of project {project}",
        target="Notification policy", target_kind="Setting",
        changes=[
            {"field": label, "before": show(current), "after": show(a[key])}
            for key, label, show, current in rows if key in a
        ],
    )


async def _release(db: AsyncSession, row: McpWriteApproval, arguments: dict[str, Any]) -> Any:
    return (await db.execute(
        select(Release.name, Release.version, Release.status)
        .where(Release.id == _id(arguments, "release_id"), Release.project_id == row.project_id)
    )).one_or_none()


def _release_label(release: Any) -> str:
    name = _name(release.name, "with no name")
    return f"{name} ({_name(release.version, '')})" if release.version and release.version != release.name else name


async def _compliance_generate(db: AsyncSession, row: McpWriteApproval, a: dict[str, Any], project: str) -> Optional[Described]:
    from app.services.compliance_pack_service import DEFAULT_RETENTION_DAYS  # noqa: PLC0415 - a heavy module

    release = await _release(db, row, a)
    if release is None:
        return None
    label = _release_label(release)
    kept = (
        _count(a["retention_days"], "day", "days") if a.get("retention_days") is not None
        else f"{DEFAULT_RETENTION_DAYS} days (the default, about 7 years)"
    )
    return Described(
        f"Generate a compliance pack for release {label} in project {project}",
        target=label, target_kind="Release",
        changes=[
            _change("Compliance pack", None, "A new pack is made from this release"),
            _change("Kept for", None, kept),
            *_given(a, "notes", "Notes"),
        ],
    )


async def _release_evaluate(db: AsyncSession, row: McpWriteApproval, a: dict[str, Any], project: str) -> Optional[Described]:
    release = await _release(db, row, a)
    if release is None:
        return None
    label = _release_label(release)
    return Described(
        f"Evaluate the release gate of release {label} in project {project}",
        target=label, target_kind="Release",
        changes=[
            _change("Release gate result", "The last saved result", "Worked out again now and saved"),
            _change("Release status", _words(release.status), _words(release.status)),
        ],
    )


async def _run(db: AsyncSession, row: McpWriteApproval, run_id: uuid.UUID) -> Any:
    return (await db.execute(
        select(TestRun.build_number, TestRun.branch, TestRun.status)
        .where(TestRun.id == run_id, TestRun.project_id == row.project_id)
    )).one_or_none()


async def _report_share(db: AsyncSession, row: McpWriteApproval, a: dict[str, Any], project: str) -> Optional[Described]:
    run = await _run(db, row, _id(a, "run_id"))
    if run is None:
        return None
    label = _run_label(run.build_number, run.branch)
    length = _count(a.get("expiry_days"), "day", "days")
    return Described(
        f"Create a public link to the report of run {label} in project {project}"
        + (f", valid for {length}" if length else ""),
        target=f"Run {label}", target_kind="Run",
        changes=[
            _change(
                "Public link", "None from this request",
                f"Anyone who has the link can read the report{f' for {length}' if length else ''}, without signing in",
            ),
            *_given(a, "layout", "Report layout"),
        ],
    )


async def _agent_invoke(db: AsyncSession, row: McpWriteApproval, a: dict[str, Any], project: str) -> Optional[Described]:
    run = await _run(db, row, _id(a, "test_run_id"))
    if run is None:
        return None
    label = _run_label(run.build_number, run.branch)
    agent = _name(_words(a.get("agent_id")), "an agent")
    configured = (await db.execute(
        select(AgentConfig.mode, AgentConfig.enabled)
        .where(AgentConfig.project_id == row.project_id, AgentConfig.agent_id == str(a.get("agent_id")))
    )).one_or_none()
    return Described(
        f"Run the agent {agent} on run {label} in project {project}",
        target=f"Run {label}", target_kind="Run",
        changes=[
            _change("Agent run", None, f"{agent} runs once on this run. It can spend the project's budget"),
            *_given(a, "mode", "Mode", configured.mode if configured is not None else None),
            *_given(a, "config_overrides", "Settings for this run only"),
            *_given(a, "payload", "Input"),
        ],
    )


async def _pr_drafts_request(db: AsyncSession, row: McpWriteApproval, a: dict[str, Any], project: str) -> Optional[Described]:
    found = (await db.execute(
        select(
            ChangeRequest.number, ChangeRequest.title, ChangeRequest.repository,
            ChangeSnapshot.state, ChangeSnapshot.attempt, ChangeSnapshot.head_sha,
        )
        .join(ChangeSnapshot, ChangeSnapshot.change_request_id == ChangeRequest.id)
        .where(
            ChangeRequest.id == _id(a, "change_request_id"),
            ChangeRequest.project_id == row.project_id,
            ChangeSnapshot.id == _id(a, "snapshot_id"),
        )
    )).one_or_none()
    if found is None:
        return None
    pull_request = f"#{found.number} {_quoted(found.title, '')}".strip()
    return Described(
        f"Ask for new draft tests for pull request {pull_request} in project {project}",
        target=f"{pull_request} in {_name(found.repository, 'an unnamed repository')}", target_kind="Pull request",
        changes=[
            _change(
                "Draft tests", f"Attempt {found.attempt}: {_words(found.state)}",
                "A new attempt is started. It can spend the project's budget",
            ),
            _change("Commit", str(found.head_sha)[:12], str(found.head_sha)[:12]),
        ],
    )


def _field_label(key: str) -> str:
    return _words(key) or key


async def _case_create(db: AsyncSession, row: McpWriteApproval, a: dict[str, Any], project: str) -> Optional[Described]:
    return Described(
        f"Create a draft test case {_quoted(a.get('title'), 'with no title')} in project {project}",
        target="A new test case. It is saved as a draft.", target_kind="Test case",
        changes=[_change(_field_label(key), None, value) for key, value in a.items() if key != "project_id"],
    )


async def _case_update(db: AsyncSession, row: McpWriteApproval, a: dict[str, Any], project: str) -> Optional[Described]:
    case = (await db.execute(
        select(ManagedTestCase)
        .where(ManagedTestCase.id == _id(a, "case_id"), ManagedTestCase.project_id == row.project_id)
    )).scalar_one_or_none()
    if case is None:
        return None
    short = test_management_writes.short_id(case.id)
    not_content = {"case_id", "expected_version", "change_summary"}
    return Described(
        f"Edit test case {short} {_quoted(case.title, '')} in project {project}".replace("  ", " "),
        target=f"{short} {case.title} (version {case.version}, {case.status})", target_kind="Test case",
        changes=[
            *[_change(_field_label(key), getattr(case, key, None), a[key]) for key in sorted(set(a) - not_content)],
            *_given(a, "change_summary", "Note for the history"),
        ],
    )


async def _plan_run_result(db: AsyncSession, row: McpWriteApproval, a: dict[str, Any], project: str) -> Optional[Described]:
    found = (await db.execute(
        select(TestPlanRunItem, TestPlanRun.name, TestPlan.name)
        .join(TestPlanRun, TestPlanRun.id == TestPlanRunItem.run_id)
        .join(TestPlan, TestPlan.id == TestPlanRun.plan_id)
        .where(
            TestPlanRunItem.id == _id(a, "run_item_id"),
            TestPlanRun.id == _id(a, "plan_run_id"),
            TestPlanRun.project_id == row.project_id,
        )
    )).one_or_none()
    if found is None:
        return None
    item, run_name, plan_name = found
    case = f"{test_management_writes.short_id(item.test_case_id)} {_quoted(item.case_title, '')}".strip()
    where = f"in run {_quoted(run_name, 'with no name')} of plan {_quoted(plan_name, 'with no name')}, project {project}"
    result = _words(a.get("status"))
    sentence = (
        f"Record the result {result} for test case {case} {where}"
        if result else f"Record step results for test case {case} {where}"
    )
    recorded = item.result_count if isinstance(item.result_count, int) else 0
    return Described(
        sentence,
        # The same words as ``mcp_test_management_writes.describe``: one name for one thing.
        target=f"{test_management_writes.short_id(item.test_case_id)} {item.case_title} "
               f"(version {item.case_version}) in {run_name} of {plan_name}",
        target_kind="Test case",
        changes=[
            *_given(a, "status", "Result", _words(item.status)),
            _change("Results recorded", recorded, recorded + 1),
            *_given(a, "notes", "Notes"),
            *_given(a, "duration_minutes", "Minutes taken"),
            *_given(a, "steps", "Step results"),
        ],
    )


Describer = Callable[[AsyncSession, McpWriteApproval, dict[str, Any], str], Awaitable[Optional[Described]]]

#: One per action of ``ACTION_SPECS``. An action missing here still gets the generic sentence and table.
DESCRIBERS: dict[str, Describer] = {
    "pr_drafts.request": _pr_drafts_request,
    "quarantine.approve": _quarantine_approve,
    "quarantine.reject": _quarantine_reject,
    "quarantine.release": _quarantine_release,
    "quarantine.promote": _quarantine_promote,
    "classification.correct": _classification_correct,
    "classification.outcome": _classification_outcome,
    "failure.assign": _failure_assign,
    "notifications.transition_policy": _transition_policy,
    "compliance.generate": _compliance_generate,
    "agent.invoke": _agent_invoke,
    "release.evaluate": _release_evaluate,
    "report.share": _report_share,
    "case.create": _case_create,
    "case.update": _case_update,
    "plan_run.record_result": _plan_run_result,
}


def generic(title: str, arguments: dict[str, Any], project: str) -> Described:
    """Readable without knowing the action: its title, the project, and one row per value the request carries."""
    return Described(
        f"{title} in project {project}",
        changes=[_change(_field_label(key), None, value) for key, value in sorted(arguments.items())],
    )


async def describe(db: AsyncSession, row: McpWriteApproval, title: str) -> dict[str, Any]:
    """The sentence, the target and the before and after rows of one approval, for a reader who may review it."""
    from app.services.mcp_write_approval_service import ApprovalRefused  # noqa: PLC0415 - it imports this module

    project_name = (
        await db.execute(select(Project.name).where(Project.id == row.project_id))
    ).scalar_one_or_none()
    project = _name(project_name, "with no name")
    arguments = row.arguments if isinstance(row.arguments, dict) else {}
    described: Optional[Described] = None
    describer = DESCRIBERS.get(row.action)
    if arguments and describer is not None:
        try:
            described = await describer(db, row, arguments, project)
        except (ApprovalRefused, KeyError, TypeError, ValueError, AttributeError):
            # A value of an unexpected shape, or an id that is not one: say it generically, never fail the page.
            described = None
    if described is None:
        described = generic(title, arguments, project)
    return {
        "project_name": project_name,
        "summary": described.summary,
        "target": described.target,
        "target_kind": described.target_kind,
        "changes": described.changes,
    }


async def requested_by(db: AsyncSession, row: McpWriteApproval) -> dict[str, Any]:
    """Who asked: the account, and the key or connected assistant the request came through."""
    account = (await db.execute(
        select(User.full_name, User.username).where(User.id == row.proposed_by_id)
    )).one_or_none()
    kind, credential_id = row.proposer_credential_kind, row.proposer_credential_id
    via = "its own sign-in to TestLookup"
    client: Optional[str] = None
    if kind == credential_context.KIND_API_KEY:
        client = (await db.execute(
            select(ApiKey.name).where(ApiKey.id == credential_id, ApiKey.user_id == row.proposed_by_id)
        )).scalar_one_or_none() if credential_id is not None else None
        via = f"the API key {_quoted(client, '')}" if client else "an API key"
    elif kind == credential_context.KIND_OAUTH_GRANT:
        client = (await db.execute(
            select(OAuthClient.name)
            .join(OAuthGrant, OAuthGrant.client_pk == OAuthClient.id)
            .where(OAuthGrant.id == credential_id, OAuthGrant.user_id == row.proposed_by_id)
        )).scalar_one_or_none() if credential_id is not None else None
        via = f"the connected assistant {_quoted(client, '')}" if client else "a connected assistant"
    return {
        "name": _person(account.full_name, account.username) if account is not None else _person(None, None),
        "username": account.username if account is not None else None,
        "credential_kind": kind,
        "client_name": client,
        "via": via,
    }
