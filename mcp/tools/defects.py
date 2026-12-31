"""MCP tools for defects — reads via ``/api/v1/analytics/defects``.

Defects are the output of the defect_commander pipeline and represent
failure clusters promoted into actionable bugs with optional Jira ticket
links. An AI assistant can use these tools to answer "what's open for
this project" and "which defects have the highest severity" without
driving the UI.

``preview_defect`` (PMF US-14.1; called ``create_defect`` until issue 989) shows
what a defect for one failure would say. It files nothing: the backend
assembles the preview, and the tool adds the address of the TestLookup page
where a signed-in person files the defect (US-6.1/US-6.3). That person's own
browser session supplies the authorization and the backend applies
dedup-first semantics.
"""
from __future__ import annotations

import uuid
from typing import Optional
from urllib.parse import urlsplit, urlunsplit

import client as api  # type: ignore[import]
from parameters import DEFECT_STATUSES, DEFECT_TARGETS, DefectStatus, DefectTarget, canonical  # type: ignore[import]
import untrusted  # type: ignore[import]
from config import web_address  # type: ignore[import]

#: The page of the web app that lists failing tests; each row offers "Create Jira issue" (frontend/src/App.tsx).
FAILURES_PAGE = "/failures"


def _review_url(preview: object) -> Optional[str]:
    """The failures page of the TestLookup this API belongs to, from the preview's own link.

    The link is only a locator. It carries no proposal values, credentials, or
    approval proof; the browser flow re-reads the preview and submits under the
    signed-in person's independent application session.
    """
    raw = preview.get("deep_link") if isinstance(preview, dict) else None
    if not isinstance(raw, str):
        return None
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return None
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    if parsed.username is not None or parsed.password is not None:
        return None

    path = parsed.path.rstrip("/")
    if "/runs/" in path:
        base_path = path.split("/runs/", 1)[0]
    elif path.endswith("/failures"):
        base_path = path[: -len("/failures")]
    else:
        return None
    return urlunsplit((parsed.scheme, parsed.netloc, f"{base_path}{FAILURES_PAGE}", "", ""))


def file_defect_url(preview: object) -> Optional[str]:
    """Where a person files the defect: the failures page, or ``None`` when no web address is known.

    ``TESTLOOKUP_WEB_URL`` (the address this server builds every other link
    from) decides; without it the address comes from the link the API put in
    its own preview.
    """
    return f"{web_address()}{FAILURES_PAGE}" if web_address() else _review_url(preview)


def _signature_params(
    fingerprint: Optional[str], cluster_id: Optional[str]
) -> dict:
    """Validate the failure-signature pair: exactly one must be set."""
    if bool(fingerprint) == bool(cluster_id):
        raise ValueError(
            "Provide exactly one of `fingerprint` or `cluster_id` to "
            "identify the failure signature."
        )
    return {"fingerprint": fingerprint} if fingerprint else {"cluster_id": cluster_id}


def register(mcp) -> None:  # noqa: ANN001

    @mcp.tool()
    async def list_defects(
        project_id: str,
        resolution_status: Optional[DefectStatus] = None,
        limit: int = 20,
    ) -> str:
        """
        A project's defects with what a triage needs for each: title or test name, failure category, status,
        Jira ticket and Jira status, severity, priority, suite, release, AI confidence and the dates it was
        opened and resolved. One answer holds up to `limit` defects (100 at most) and says how many there are.

        Use it to review or follow up defects. `get_defects` reads the same defects as a paged table with
        fewer columns, and is the one that pages past 100. `preview_defect` prepares a new defect.

        `project_id` is a project's id or exact name from `list_projects`.

        Args:
            project_id: The project id or exact project name to scope the listing.
            resolution_status: Optional filter — one of OPEN, IN_PROGRESS,
                RESOLVED, INVALID, or ACTIVE (OPEN and IN_PROGRESS together).
                Default returns all statuses.
            limit: Max rows to return (default 20, cap 100).
        """
        resolution_status = canonical(resolution_status, DEFECT_STATUSES)
        params = {
            "project_id": project_id,
            "resolution_status": resolution_status,
            "page": 1,
            "size": min(max(1, limit), 100),
        }
        data = await api.get(api.path("/api/v1/analytics/defects"), params=params)
        items = (data or {}).get("items", [])
        if not items:
            return f"No defects found for project `{project_id}` with the given filter."

        lines = [
            f"## Defects — project `{project_id}`"
            + (f" ({resolution_status})" if resolution_status else ""),
            f"_Showing {len(items)} of {data.get('total', len(items))}_\n",
        ]
        # Render only fields ``/api/v1/analytics/defects`` actually returns:
        # among them the title, severity and priority a person entered (O-12).
        # A defect filed by hand has no test, so its title is its name.
        for d in items:
            status = d.get("resolution_status") or "OPEN"
            category = d.get("failure_category") or "UNKNOWN"
            jira = d.get("jira_ticket_id")
            jira_url = d.get("jira_ticket_url")
            if jira and jira_url:
                jira_note = f" · Jira: [{jira}]({jira_url})"
            elif jira:
                jira_note = f" · Jira: `{jira}`"
            else:
                jira_note = " · Jira: unlinked"
            name = untrusted.inline(d.get("title") or d.get("test_name"), limit=120, missing="Untitled defect")
            lines.append(f"- **{name}** · {category} · status `{status}`{jira_note}")
            detail = []
            if d.get("title") and d.get("test_name"):
                detail.append(f"test {untrusted.inline(d['test_name'], limit=80)}")
            if d.get("severity"):
                detail.append(f"severity {untrusted.short(d['severity'])}")
            if d.get("priority"):
                detail.append(f"priority {untrusted.short(d['priority'])}")
            if d.get("suite_name"):
                detail.append(f"suite {untrusted.inline(d['suite_name'])}")
            confidence = d.get("ai_confidence_score")
            if confidence is not None:
                detail.append(f"AI confidence {confidence}%")
            if d.get("created_at"):
                detail.append(f"opened {str(d['created_at'])[:10]}")
            if d.get("resolved_at"):
                detail.append(f"resolved {str(d['resolved_at'])[:10]}")
            if d.get("release_name"):
                detail.append(f"release {untrusted.inline(d['release_name'])}")
            if d.get("jira_status"):
                detail.append(f"Jira status `{untrusted.short(d['jira_status'])}`")
            if d.get("external_status_conflict"):
                detail.append("Jira status conflicts with TestLookup")
            if detail:
                lines.append("  - " + " · ".join(detail))
        return "\n".join(untrusted.with_notice(lines))

    # ── Preview only (PMF US-14.1) ─────────────────────────────────────────

    @mcp.tool()
    async def preview_defect(
        project_id: str,
        fingerprint: Optional[str] = None,
        cluster_id: Optional[str] = None,
        target: DefectTarget = "jira",
        issue_type: str = "Bug",
        jira_project_key: Optional[str] = None,
        assignee: Optional[str] = None,
        extra_comment: Optional[str] = None,
        confirm_not_filed: bool = False,
    ) -> dict:
        """
        Show what a defect for one failure would say, and where a person files
        it. This tool files nothing: no Jira issue, no webhook, no link and no
        comment. Do not tell the person a defect was filed.

        Returns {ok, filed: false, preview, proposal, file_defect_url,
        how_to_file, note}. `preview` is what the API assembled for the
        failure: summary, description, the failing test, its occurrences, and
        `existing_defect` when an open defect is already linked to the same
        failure. `proposal` repeats the values you asked for, for the person to
        compare. `file_defect_url` is the TestLookup page where a signed-in
        person files the defect (null when this server does not know the web
        address): give it to the person together with `how_to_file`.

        Use it after a failure is understood and before asking a person to
        file a defect. To list defects that already exist use `list_defects`.

        Args:
            project_id: Project id or exact project name (from `list_projects`).
            fingerprint: The failing test's fingerprint, as `get_test_case`,
                `get_top_failing_tests` and `get_flaky_tests` print it. Give
                exactly one of `fingerprint` and `cluster_id`.
            cluster_id: A failure cluster's id, as `get_failure_clusters`
                prints it. Give exactly one of `fingerprint` and `cluster_id`.
            target: Where the person is asked to file it: "jira" (a Jira issue)
                or "webhook" (the project's outbound webhook). Shown for
                comparison; the person chooses the target when filing.
            issue_type: Jira issue type to suggest (default "Bug"). Shown for
                comparison only.
            jira_project_key: Jira project key to suggest, for example "SHOP".
                Shown for comparison only; TestLookup limits the person to the
                keys allowed for this project.
            assignee: Jira accountId to suggest as assignee. Shown for
                comparison only.
            extra_comment: Extra context to suggest for the description. Shown
                for comparison only.
            confirm_not_filed: true adds "confirm_not_filed" to the proposal,
                for a person who is asked to confirm that an earlier attempt
                with an unknown outcome did not file. Never acted on here.
        """
        target = canonical(target, DEFECT_TARGETS)
        try:
            sig = _signature_params(fingerprint, cluster_id)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}

        try:
            preview = await api.get(
                api.path(
                    "/api/v1/projects/{project_id}/defects/jira/preview",
                    project_id=api.uuid_id(project_id),
                ),
                params=sig,
            )
            normalized_project_id = str(uuid.UUID(str(project_id).strip()))
        except Exception as exc:
            return api.error_payload(exc)

        body = {
            **sig,
            "target": target,
            "issue_type": issue_type,
            "jira_project_key": jira_project_key,
            "assignee": assignee,
            "extra_comment": extra_comment,
            "confirm_not_filed": True if confirm_not_filed else None,
        }
        normalized_body = {k: v for k, v in body.items() if v is not None}
        url = file_defect_url(preview)
        how_to_file = (
            "Sign in to TestLookup, choose this project in the top bar, open Failures, find the failing test and "
            "choose Create Jira issue. TestLookup shows its own preview there: compare it with this one and submit. "
            "The link only opens the page; it approves nothing."
        )
        return {
            "ok": True,
            "filed": False,
            "write_performed": False,
            "status": "pending_human_review",
            # The preview's summary and description are built from the failing test's output.
            "content_notice": untrusted.DATA_NOTICE,
            "preview": preview,
            "proposal": {"project_id": normalized_project_id, **normalized_body},
            "file_defect_url": url,
            "how_to_file": how_to_file,
            # The same address and words under the names this result had as ``create_defect``.
            "review": {
                "url": url,
                "reference": {"project_id": normalized_project_id, **sig},
                "instructions": how_to_file,
            },
            "note": (
                "Nothing was filed: no Jira issue and no webhook. This tool only previews; "
                "client elicitation or an automated acceptance cannot authorize the write. "
                + (f"A person files the defect at {url}." if url else
                   "This server does not know TestLookup's web address (TESTLOOKUP_WEB_URL), so there is no link: "
                   "the person opens TestLookup and its Failures page.")
            ),
        }
