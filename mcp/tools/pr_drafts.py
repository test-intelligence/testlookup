"""Read progress and request a pinned draft attempt through the existing browser handoff."""

from __future__ import annotations

from typing import Optional
from uuid import UUID

import client as api
import write_approval

_PROGRESS = ("snapshot_id", "revision", "attempt", "state", "draft_count", "hidden_passed", "hidden_failed")
_LIST = ("id", "provider", "number", "state", "snapshot_state", "draft_count")


def register(mcp) -> None:  # noqa: ANN001
    @mcp.tool()
    async def list_pull_requests(project_id: str, offset: int = 0, limit: int = 25) -> dict:
        """List tracked changes and draft counts in a project by project UUID.

        Pass an item's id to get_pr_draft_status. No case or failure text is returned.

        Args:
            project_id: The project's full id (from list_projects).
            offset: How many changes to skip, for the next page (default 0).
            limit: How many changes to return, 1 to 100 (default 25).
        """
        try:
            body = await api.get(
                api.path("/api/v1/projects/{project_id}/change-requests", project_id=api.uuid_id(project_id)),
                params={"offset": max(0, offset), "limit": min(100, max(1, limit))},
            )
            return {
                "ok": True,
                "total": body["total"],
                "items": [{field: item[field] for field in _LIST} for item in body["items"]],
            }
        except Exception as exc:
            return api.error_payload(exc)

    @mcp.tool()
    async def get_pr_draft_status(project_id: str, change_request_id: str) -> dict:
        """
        The drafting progress of one tracked pull request, as counts and handles only: the current
        `snapshot_id` and `revision`, the attempt number, the drafting `state`, the number of drafts waiting
        for a decision (`draft_count`), and how many hidden tests passed and failed. No test, case or
        failure text is returned.

        Use it before `request_pr_drafts`, which takes `snapshot_id` and `revision` exactly as returned
        here, and after it to see whether the drafting has finished. `list_pull_requests` gives the state
        and draft count of every tracked pull request in the project.

        `project_id` is a project's id from `list_projects`; `change_request_id` is an item's `id` from
        `list_pull_requests`.

        Args:
            project_id: The project's full id (from list_projects).
            change_request_id: The tracked change's full id (an item's id from list_pull_requests).
        """
        try:
            status = await api.get(api.path(
                "/api/v1/projects/{project_id}/change-requests/{change_request_id}/status",
                project_id=api.uuid_id(project_id), change_request_id=api.uuid_id(change_request_id),
            ))
            return {"ok": True, **{field: status[field] for field in _PROGRESS}}
        except Exception as exc:
            return api.error_payload(exc)

    @mcp.tool()
    async def request_pr_drafts(
        project_id: str, change_request_id: str, snapshot_id: str, revision: int,
        approval_id: Optional[str] = None,
    ) -> dict:
        """Request another draft attempt for an eligible open PR. This can spend project budget.

        Copy snapshot_id and revision from get_pr_draft_status. The first call returns
        a browser review link. Repeat the same arguments with the returned approval_id
        after a person approves. The review lasts about 5 minutes from the first call:
        the approval and the repeated call must both happen within that time.
        This tool cannot accept, reject or activate tests.

        Args:
            project_id: The project's full id (from list_projects).
            change_request_id: The tracked change's full id (an item's id from list_pull_requests).
            snapshot_id: The snapshot to draft from, copied from get_pr_draft_status.
            revision: The revision number, copied from the same get_pr_draft_status answer.
            approval_id: The approval id the first call returned. Leave out on the first call.
        """
        try:
            target = {"project_id": str(UUID(project_id)), "change_request_id": str(UUID(change_request_id))}
            payload = {"snapshot_id": str(UUID(snapshot_id)), "revision": revision}
            result = await write_approval.approved(
                action="pr_drafts.request",
                arguments={**target, **payload},
                approval_id=approval_id,
                dispatch=lambda approval_headers: api.post(
                    api.path(
                        "/api/v1/projects/{project_id}/change-requests/{change_request_id}/generate",
                        project_id=api.uuid_id(project_id), change_request_id=api.uuid_id(change_request_id),
                    ),
                    json_body=payload,
                    extra_headers=approval_headers,
                ),
            )
            if write_approval.is_handoff(result):
                return result
            return {"ok": True, "state": result["state"], "attempt": result["attempt"]}
        except Exception as exc:
            return api.error_payload(exc)
