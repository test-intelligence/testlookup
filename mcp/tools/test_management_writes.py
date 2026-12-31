"""Tools: create_draft_test_case, propose_test_case_edit, record_test_result (TM-8 W2).

Each asks first (``write_approval``): the first call only returns a page where a
signed-in person reads the exact values and approves them with a second factor.
The same call with that ``approval_id`` then saves them. TestLookup saves a new
case as a draft whatever is asked, keeps ``ai`` as the source of the version,
and refuses the write when the case or the run changed since the review. No tool
here reviews, approves, deletes or closes anything.
"""
from __future__ import annotations

from typing import Any, Optional

import client as api  # type: ignore[import]
from parameters import CASE_PRIORITIES, CASE_PRIORITY_ALIASES, PLAN_RESULTS, CasePriority, PlanResult, canonical  # type: ignore[import]
import release_resolver  # type: ignore[import]
import untrusted  # type: ignore[import]
import write_approval  # type: ignore[import]
from tools.test_management import short_id

CASE_FIELDS = ("id", "title", "status", "version", "priority", "test_type", "suite_name")


def numbered(steps: Optional[list[dict]]) -> Optional[list[dict]]:
    """``steps`` with a ``step_number`` on each, counted from 1 where it is left out."""
    if steps is None:
        return None
    return [{"step_number": place, **step} for place, step in enumerate(steps, 1)]


def given(**values: Any) -> dict[str, Any]:
    """What the caller named: an argument left out is not sent, so it changes nothing."""
    return {name: value for name, value in values.items() if value is not None}


def _saved_case(action: str, case: Any) -> dict[str, Any]:
    case = case if isinstance(case, dict) else {}
    return {"ok": True, "action": action, "content_notice": untrusted.DATA_NOTICE, "short_id": short_id(case.get("id")),
            "case": {key: case.get(key) for key in CASE_FIELDS}}


def register(mcp) -> None:  # noqa: ANN001

    @mcp.tool()
    async def create_draft_test_case(
        project_id: str,
        title: str,
        steps: Optional[list[dict]] = None,
        objective: Optional[str] = None,
        description: Optional[str] = None,
        preconditions: Optional[str] = None,
        expected_result: Optional[str] = None,
        test_data: Optional[str] = None,
        test_type: Optional[str] = None,
        priority: Optional[CasePriority] = None,
        severity: Optional[str] = None,
        feature_area: Optional[str] = None,
        suite_name: Optional[str] = None,
        tags: Optional[list[str]] = None,
        estimated_duration_minutes: Optional[int] = None,
        approval_id: Optional[str] = None,
    ) -> dict:
        """
        SIDE EFFECT after approval: adds a test case to a project's Test
        Management library, as a DRAFT. A person reviews and approves the case
        in TestLookup before it can be run as approved.

        The first call saves nothing. It returns a review_url: a signed-in
        person reads the exact values there and approves them. Then make the
        same call again with the approval_id. Needs a QA engineer's access.

        Args:
            project_id: Project id or exact project name.
            title: 3 to 500 characters.
            steps: In order, each {"action": "...", "expected_result": "..."}
                (expected_result may be left out).
            objective: What the case shows.
            description: Anything else worth knowing.
            preconditions: What must be true before step 1.
            expected_result: The outcome of the case as a whole.
            test_data: The data to use. Never a password, key or token.
            test_type: Default functional.
            priority: critical, high, medium (default) or low.
            severity: Default major.
            feature_area: The part of the product it covers.
            suite_name: The suite to put it in; made when it does not exist.
            tags: Short labels.
            estimated_duration_minutes: Whole minutes.
            approval_id: The approved handoff id from the first call.
                The review lasts about 5 minutes from the first call: the person must
                approve and this call must be repeated within that time.
        """
        priority = canonical(priority, CASE_PRIORITIES, CASE_PRIORITY_ALIASES)
        try:
            pid = await release_resolver.resolve_project(project_id)
        except release_resolver.UnresolvedName as exc:
            payload = release_resolver.unresolved_payload(exc)
            payload["content_notice"] = untrusted.DATA_NOTICE
            return payload
        except Exception as exc:
            return api.error_payload(exc)
        body = given(
            project_id=pid, title=title, steps=numbered(steps), objective=objective, description=description,
            preconditions=preconditions, expected_result=expected_result, test_data=test_data, test_type=test_type,
            priority=priority, severity=severity, feature_area=feature_area, suite_name=suite_name, tags=tags,
            estimated_duration_minutes=estimated_duration_minutes,
        )
        try:
            case = await write_approval.approved(
                action="case.create",
                arguments=body,
                approval_id=approval_id,
                dispatch=lambda approval_headers: api.post(
                    api.path("/api/v1/test-management/cases"), json_body=body, extra_headers=approval_headers,
                ),
            )
        except Exception as exc:
            return api.error_payload(exc)
        return case if write_approval.is_handoff(case) else _saved_case("created", case)

    @mcp.tool()
    async def propose_test_case_edit(
        case_id: str,
        expected_version: int,
        change_summary: Optional[str] = None,
        title: Optional[str] = None,
        steps: Optional[list[dict]] = None,
        objective: Optional[str] = None,
        description: Optional[str] = None,
        preconditions: Optional[str] = None,
        expected_result: Optional[str] = None,
        test_data: Optional[str] = None,
        test_type: Optional[str] = None,
        priority: Optional[CasePriority] = None,
        severity: Optional[str] = None,
        feature_area: Optional[str] = None,
        suite_name: Optional[str] = None,
        tags: Optional[list[str]] = None,
        estimated_duration_minutes: Optional[int] = None,
        approval_id: Optional[str] = None,
    ) -> dict:
        """
        SIDE EFFECT after approval: edits an authored test case. The edit is
        saved as the case's next version; the earlier versions stay, and its
        status does not change.

        Read the case first (get_managed_test_case) and pass its version. The
        first call saves nothing: it returns a review_url where a signed-in
        person reads the new values beside the current ones and approves them.
        Then make the same call again with the approval_id. When somebody
        edited the case in between, nothing is saved: read it again. Needs a
        QA engineer's access.

        Args:
            case_id: The case's full id (from list_managed_test_cases).
            expected_version: The version you read.
            change_summary: One line for the case's history: what changed and why.
            title: New title, 3 to 500 characters. Like every field below: leave out to keep the current value.
            steps: The whole new list of steps, each {"action": "...", "expected_result": "..."}.
                It replaces every step, so send the steps that stay as well.
            objective: New text for what the case shows.
            description: New text for anything else worth knowing.
            preconditions: New text for what must be true before step 1.
            expected_result: New outcome of the case as a whole.
            test_data: New data to use. Never a password, key or token.
            test_type: New test type, a short lower-case word such as functional.
            priority: New priority: critical, high, medium or low.
            severity: New severity, a short lower-case word such as major.
            feature_area: New part of the product the case covers.
            suite_name: The suite to move it to; made when it does not exist.
            tags: The whole new list of short labels.
            estimated_duration_minutes: New estimate of how long one execution takes, in minutes.
            approval_id: The approved handoff id from the first call.
                The review lasts about 5 minutes from the first call: the person must
                approve and this call must be repeated within that time.
        """
        priority = canonical(priority, CASE_PRIORITIES, CASE_PRIORITY_ALIASES)
        changes = given(
            expected_version=expected_version, change_summary=change_summary, title=title, steps=numbered(steps),
            objective=objective, description=description, preconditions=preconditions,
            expected_result=expected_result, test_data=test_data, test_type=test_type, priority=priority,
            severity=severity, feature_area=feature_area, suite_name=suite_name, tags=tags,
            estimated_duration_minutes=estimated_duration_minutes,
        )
        try:
            case = await write_approval.approved(
                action="case.update",
                arguments={"case_id": case_id, **changes},
                approval_id=approval_id,
                dispatch=lambda approval_headers: api.patch(
                    api.path("/api/v1/test-management/cases/{case_id}", case_id=api.uuid_id(case_id)),
                    json_body=changes,
                    extra_headers=approval_headers,
                ),
            )
        except Exception as exc:
            return api.error_payload(exc)
        return case if write_approval.is_handoff(case) else _saved_case("edited", case)

    @mcp.tool()
    async def record_test_result(
        plan_run_id: str,
        run_item_id: str,
        status: Optional[PlanResult] = None,
        notes: Optional[str] = None,
        duration_minutes: Optional[int] = None,
        steps: Optional[list[dict]] = None,
        approval_id: Optional[str] = None,
    ) -> dict:
        """
        SIDE EFFECT after approval: records a result for one test case in a run
        of a test plan. Results recorded before it stay.

        Both ids come from get_test_plan_run. The first call records nothing:
        it returns a review_url where a signed-in person reads the exact result
        and approves it. Then make the same call again with the approval_id.
        Record only what was really tested. Needs a QA engineer's access; a
        closed run takes no results.

        Args:
            plan_run_id: The run's id.
            run_item_id: The item id of the test case in that run.
            status: passed, failed, blocked or skipped. May be left out when
                `steps` say it.
            notes: What was seen; needed when a step failed and the result is
                not failed.
            duration_minutes: Whole minutes.
            steps: Step results, each {"step_number": 1, "status": "passed",
                "note": "..."}, numbered as in the case's version in the run.
            approval_id: The approved handoff id from the first call.
                The review lasts about 5 minutes from the first call: the person must
                approve and this call must be repeated within that time.
        """
        status = canonical(status, PLAN_RESULTS)
        result = given(status=status, notes=notes, duration_minutes=duration_minutes, steps=steps)
        try:
            item = await write_approval.approved(
                action="plan_run.record_result",
                arguments={"plan_run_id": plan_run_id, "run_item_id": run_item_id, **result},
                approval_id=approval_id,
                dispatch=lambda approval_headers: api.post(
                    api.path(
                        "/api/v1/test-management/plan-runs/{plan_run_id}/items/{run_item_id}/results",
                        plan_run_id=api.uuid_id(plan_run_id), run_item_id=api.uuid_id(run_item_id),
                    ),
                    json_body=result,
                    extra_headers=approval_headers,
                ),
            )
        except Exception as exc:
            return api.error_payload(exc)
        if write_approval.is_handoff(item):
            return item
        item = item if isinstance(item, dict) else {}
        return {"ok": True, "action": "recorded", "content_notice": untrusted.DATA_NOTICE, "plan_run_id": plan_run_id,
                "run_item_id": run_item_id, "case_title": item.get("case_title"), "status": item.get("status"),
                "result_count": item.get("result_count")}
