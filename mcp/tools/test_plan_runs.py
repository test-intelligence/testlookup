"""Tools: list_test_plans, get_test_plan_run — a project's test plans and what a run of one holds (TM-8 W2).

Read-only. An assistant needs them to record a result: ``record_test_result``
(``tools/test_management_writes.py``) takes the id of the run and the id of the
case in it, and these print both. They read the routes the Test Management page
reads (``GET /api/v1/test-management/plans``, ``…/plans/{plan_id}/runs``,
``…/plan-runs/{plan_run_id}`` and ``…/plan-runs/{plan_run_id}/items``).
"""
from __future__ import annotations

from typing import Any, Optional

import client as api  # type: ignore[import]
from parameters import PLAN_ITEM_STATUSES, PLAN_STATUSES, PlanItemStatus, PlanStatus, canonical  # type: ignore[import]
import release_resolver  # type: ignore[import]
import untrusted  # type: ignore[import]
from tools.test_management import _cell, _fixed_cell, short_id

PLAN_FIELDS = ("id", "name", "status", "version", "total_cases", "executed_cases", "passed_cases", "failed_cases",
               "blocked_cases", "planned_end_date", "updated_at")
ITEM_FIELDS = ("id", "test_case_id", "case_title", "case_version", "current_version", "suite_name", "status",
               "result_count", "executed_by_name", "executed_at", "notes", "assigned_to_name")
MAX_PLANS = 100
MAX_ITEMS = 100


def plans_markdown(items: list[dict], total: int, page: int, pages: int) -> str:
    if not items:
        return "No test plans match."
    lines = [f"## Test plans, page {page}/{pages} ({total} total)\n",
             "| Plan | Status | Cases | Executed | Passed | Failed | Blocked | ID |",
             "|---|---|---|---|---|---|---|---|"]
    lines += [
        f"| {_cell(p.get('name'))} | {_fixed_cell(p.get('status'))} | {_fixed_cell(p.get('total_cases'))} "
        f"| {_fixed_cell(p.get('executed_cases'))} | {_fixed_cell(p.get('passed_cases'))} "
        f"| {_fixed_cell(p.get('failed_cases'))} | {_fixed_cell(p.get('blocked_cases'))} | `{p.get('id')}` |"
        for p in items
    ]
    lines.append("\n*Use `get_test_plan_run` with a plan's ID for its newest run and the test cases in it.*")
    return "\n".join(untrusted.with_notice(lines))


def run_markdown(run: dict, items: list[dict], total: int, page: int, pages: int) -> str:
    counts = run.get("counts") or {}
    said = ", ".join(f"{counts.get(key, 0)} {key.replace('_', ' ')}" for key in
                     ("passed", "failed", "blocked", "skipped", "not_run"))
    lines = [f"## {_cell(run.get('name'))} ({_fixed_cell(run.get('state'))})",
             f"- **Plan:** {_cell(run.get('plan_name'))}",
             f"- **Results:** {said}, of {_fixed_cell(counts.get('total'))}",
             f"- **Build:** {_cell(run.get('build'))} · **Release:** {_cell(run.get('release_name'))} · "
             f"**Environment:** {_cell(run.get('environment_name'))}",
             f"- **Run ID:** `{run.get('id')}`"]
    if not items:
        lines.append("\nNo test case in this run matches.")
        return "\n".join(untrusted.with_notice(lines))
    lines += [f"\n### Test cases, page {page}/{pages} ({total} total)",
              "| Case | Title | Version | Result | Recorded | By | Item ID |", "|---|---|---|---|---|---|---|"]
    lines += [
        f"| {short_id(i.get('test_case_id'))} | {_cell(i.get('case_title'))} | {_fixed_cell(i.get('case_version'))} "
        f"| {_fixed_cell(i.get('status'))} | {_fixed_cell(i.get('result_count'))} | {_cell(i.get('executed_by_name'))} "
        f"| `{i.get('id')}` |"
        for i in items
    ]
    return "\n".join(untrusted.with_notice(lines))


def register(mcp) -> None:  # noqa: ANN001

    @mcp.tool()
    async def list_test_plans(
        project_id: str,
        status: Optional[PlanStatus] = None,
        page: int = 1,
        size: int = 25,
    ) -> dict:
        """
        A project's test plans (Test Management), newest first, with how many
        of each plan's cases have a result in its newest run. Read-only.

        Args:
            project_id: Project id or exact project name.
            status: One plan status, e.g. in_progress. Without it every plan.
            page: Page number (from 1, default 1).
            size: Plans per page (1-100, default 25).

        Returns {ok, project_id, summary, items, total, page, pages, more}.
        """
        status = canonical(status, PLAN_STATUSES)
        try:
            pid = await release_resolver.resolve_project(project_id)
        except release_resolver.UnresolvedName as exc:
            payload = release_resolver.unresolved_payload(exc)
            payload["content_notice"] = untrusted.DATA_NOTICE
            return payload
        except Exception as exc:
            return api.error_payload(exc)
        page = max(1, int(page))
        params = {"project_id": pid, "status": status, "page": page, "size": max(1, min(int(size), MAX_PLANS))}
        try:
            body = await api.get(api.path("/api/v1/test-management/plans"), params=params)
        except Exception as exc:
            return api.error_payload(exc)
        body = body if isinstance(body, dict) else {}
        items = [{key: plan.get(key) for key in PLAN_FIELDS} for plan in body.get("items") or [] if isinstance(plan, dict)]
        total, pages = body.get("total", 0) or 0, body.get("pages", 0) or 0
        return {"ok": True, "content_notice": untrusted.DATA_NOTICE, "project_id": pid,
                "summary": plans_markdown(items, total, page, pages), "items": items,
                "total": total, "page": page, "pages": pages, "more": page < pages}

    @mcp.tool()
    async def get_test_plan_run(
        plan_id: Optional[str] = None,
        plan_run_id: Optional[str] = None,
        status: Optional[PlanItemStatus] = None,
        search: Optional[str] = None,
        page: int = 1,
        size: int = 50,
    ) -> dict:
        """
        One run of a test plan and the test cases in it, each with its result
        and the item id that record_test_result takes. Read-only. A run keeps
        the version of each case it was started with.

        Args:
            plan_id: The plan's id (from list_test_plans): reads its newest run.
            plan_run_id: A run's id, to read that run instead.
            status: Only cases with this result: not_run, passed, failed,
                blocked or skipped.
            search: Text in the case title.
            page: Page number (from 1, default 1).
            size: Test cases per page (1-100, default 50).

        Returns {ok, summary, run, items, total, page, pages, more}. A plan
        that was never run answers {ok: false, code: "no_run"}: a person
        starts a run on the plan's page or with `testlookup plans run create`.
        """
        status = canonical(status, PLAN_ITEM_STATUSES)
        if not plan_id and not plan_run_id:
            return {"ok": False, "status_code": 400, "code": "nothing_named",
                    "detail": "Pass plan_id (from list_test_plans) or plan_run_id."}
        try:
            if not plan_run_id:
                runs = await api.get(
                    api.path("/api/v1/test-management/plans/{plan_id}/runs", plan_id=api.uuid_id(plan_id)),
                    params={"page": 1, "size": 1},
                )
                newest = ((runs if isinstance(runs, dict) else {}).get("items") or [None])[0]
                if not isinstance(newest, dict):
                    return {"ok": False, "code": "no_run", "detail": "This test plan was never run."}
                plan_run_id = str(newest.get("id"))
            page = max(1, int(page))
            run = await api.get(
                api.path("/api/v1/test-management/plan-runs/{plan_run_id}", plan_run_id=api.uuid_id(plan_run_id))
            )
            body = await api.get(
                api.path("/api/v1/test-management/plan-runs/{plan_run_id}/items", plan_run_id=api.uuid_id(plan_run_id)),
                params={"status": status, "search": search, "page": page, "size": max(1, min(int(size), MAX_ITEMS))},
            )
        except Exception as exc:
            return api.error_payload(exc)
        run = run if isinstance(run, dict) else {}
        body = body if isinstance(body, dict) else {}
        items: list[dict[str, Any]] = [
            {key: item.get(key) for key in ITEM_FIELDS} for item in body.get("items") or [] if isinstance(item, dict)
        ]
        total, pages = body.get("total", 0) or 0, body.get("pages", 0) or 0
        return {"ok": True, "content_notice": untrusted.DATA_NOTICE,
                "summary": run_markdown(run, items, total, page, pages), "run": run, "items": items,
                "total": total, "page": page, "pages": pages, "more": page < pages}
