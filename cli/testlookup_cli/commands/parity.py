"""CLI parity with the MCP tools (W18 DEV-01): quarantine, Jira defects, investigations.

Each command calls the same endpoint as its MCP tool (``mcp/tools/quarantine.py``,
``defects.py``, ``investigations.py``) and nothing else: the server enforces the
roles and the quarantine workflow flag, the CLI maps its refusals to the stable
exit codes (403 -> 4, 404 -> 5, 422 -> 2). Writes that change what a CI run sees
(approve, release) take ``--reason``, recorded on the audit trail.
"""
from __future__ import annotations

import asyncio
from typing import Any, Optional

import typer

from testlookup_cli import client, options, output, release_resolver
from testlookup_cli.errors import EXIT_VALIDATION, exit_code_for

quarantine_app = typer.Typer(name="quarantine", help="Flaky-test quarantine: list, approve, reject, release.")
defects_app = typer.Typer(name="defects", help="Defects: preview or file a Jira issue for a failure signature.")
jira_app = typer.Typer(name="jira", help="File a failure signature as a Jira issue (or preview it).")
defects_app.add_typer(jira_app, name="jira")
investigations_app = typer.Typer(
    name="investigations",
    help="The Investigator agent's work on a run: start, list, show (for failure clusters and findings, see `deep`).",
)


def _call(coro_fn, profile_name: Optional[str]) -> Any:
    try:
        return asyncio.run(coro_fn())
    except Exception as e:
        output.print_error(str(e))
        raise typer.Exit(exit_code_for(e))


async def _pid(project: Optional[str], profile_name: Optional[str]) -> Optional[str]:
    return await release_resolver.resolve_project(project, profile_name=profile_name)


# ── quarantine ──────────────────────────────────────────────────────────────


@quarantine_app.command("list", epilog=options.examples(
    "testlookup quarantine list -p Payments",
    "testlookup quarantine list -p Payments --live-only --status PROPOSED -o json",
))
def quarantine_list(
    project: str = typer.Option(None, "--project", "-p", envvar="TESTLOOKUP_PROJECT", help="Project id or name."),
    status: str = typer.Option(None, "--status", help="PROPOSED, QUARANTINED, RELEASED, …"),
    live_only: bool = typer.Option(False, "--live-only", help="Hide RELEASED / REJECTED / EXPIRED."),
    limit: int = typer.Option(50, "--limit", help="Rows (cap 500)."),
    output_format: str = options.output(),
    as_json: bool = options.json_flag(),
    legacy_format: Optional[str] = options.format_alias(),
    profile_name: str = options.profile(),
):
    """Quarantine requests — the Flaky › Quarantine tab."""
    output_format = options.resolve_output(output_format, as_json, legacy_format)
    async def go():
        params: dict = {"limit": limit, "live_only": live_only}
        pid = await _pid(project, profile_name)
        if pid:
            params["project_id"] = pid
        if status:
            params["status_filter"] = status
        return await client.request("GET", "/api/v1/quarantine", params=params, profile_name=profile_name)

    rows = _call(go, profile_name) or []
    if output_format != "table":
        output.render(rows, output_format)
        return
    # ``FlakyQuarantineRead`` names the end ``quarantine_expires_at`` and the SLA
    # due date ``stale_at``; ``expires_at`` is the CI manifest's field and is
    # never on these rows, so reading it left the column "-" (D-54).
    table = [{
        "test": r.get("test_name") or r.get("test_fingerprint"), "status": r.get("status"),
        "flip_rate": r.get("flip_rate"), "expires": _day(r.get("quarantine_expires_at")),
        "sla_due": _day(r.get("stale_at")), "id": r.get("id"),
    } for r in rows]
    output.print_table(
        table, ["test", "status", "flip_rate", "expires", "sla_due", "id"], title=f"Quarantine requests ({len(table)})",
    )


def _day(value: Any) -> str:
    """The date part of an ISO timestamp, or "-" when there is none."""
    return str(value)[:10] if value else "-"


_REQUEST_ID_HELP = "Quarantine request id (the id column of `quarantine list`)."


def _quarantine_write(
    path: str, done: str, notes: Optional[str], profile_name: Optional[str], extra: Optional[dict] = None,
    *, output_format: str = "table",
) -> None:
    """``path`` is spelled out by each caller, so the wire-contract guard can check it against the routes."""
    body: dict = dict(extra or {})
    if notes is not None:
        body["notes"] = notes
    row = _call(lambda: client.request("POST", path, json_body=body, profile_name=profile_name), profile_name)
    if output_format in options.STRUCTURED:
        output.print_structured(row, output_format)
        return
    output.print_success(f"{done}: now {row.get('status') if isinstance(row, dict) else row}.")


@quarantine_app.command("approve", epilog=options.examples(
    "testlookup quarantine approve <request-id> --reason \"Flaky since the 2026.10 upgrade\"",
    "testlookup quarantine approve <request-id> --reason \"Tracked in PAY-812\" --days 14 -o json",
))
def quarantine_approve(
    request_id: str = typer.Argument(..., help=_REQUEST_ID_HELP),
    reason: str = typer.Option(..., "--reason", help="Why (recorded on the audit trail)."),
    days: int = typer.Option(None, "--days", help="Quarantine length in days, 1-90 (server default when omitted)."),
    profile_name: str = options.profile(),
    output_format: str = options.output(),
    as_json: bool = options.json_flag(),
):
    """Quarantine the test (QA lead)."""
    output_format = options.resolve_output(output_format, as_json)
    _quarantine_write(f"/api/v1/quarantine/{request_id}/approve", f"Approved quarantine request {request_id}", reason, profile_name,
                      {"quarantine_duration_days": days} if days else None, output_format=output_format)


@quarantine_app.command("reject", epilog=options.examples(
    "testlookup quarantine reject <request-id>",
    "testlookup quarantine reject <request-id> --reason \"Fixed in build 512\" -o json",
))
def quarantine_reject(
    request_id: str = typer.Argument(..., help=_REQUEST_ID_HELP),
    reason: str = typer.Option(None, "--reason", help="Why (recorded on the audit trail)."),
    profile_name: str = options.profile(),
    output_format: str = options.output(),
    as_json: bool = options.json_flag(),
):
    """Keep the test in rotation (QA lead)."""
    output_format = options.resolve_output(output_format, as_json)
    _quarantine_write(f"/api/v1/quarantine/{request_id}/reject", f"Rejected quarantine request {request_id}", reason, profile_name,
                      output_format=output_format)


@quarantine_app.command("release", epilog=options.examples(
    "testlookup quarantine release <request-id> --reason \"Root cause fixed\"",
    "testlookup quarantine release <request-id> --reason \"Root cause fixed\" --json",
))
def quarantine_release(
    request_id: str = typer.Argument(..., help=_REQUEST_ID_HELP),
    reason: str = typer.Option(..., "--reason", help="Why the quarantine ends early (recorded)."),
    profile_name: str = options.profile(),
    output_format: str = options.output(),
    as_json: bool = options.json_flag(),
):
    """End an active quarantine early (QA lead)."""
    output_format = options.resolve_output(output_format, as_json)
    _quarantine_write(f"/api/v1/quarantine/{request_id}/release", f"Released quarantine request {request_id}", reason, profile_name,
                      output_format=output_format)


# ── defects jira ────────────────────────────────────────────────────────────


def _signature(fingerprint: Optional[str], cluster_id: Optional[str]) -> dict:
    if bool(fingerprint) == bool(cluster_id):
        output.print_error("Pass exactly one of --fingerprint or --cluster.")
        raise typer.Exit(EXIT_VALIDATION)
    return {"fingerprint": fingerprint} if fingerprint else {"cluster_id": cluster_id}


@jira_app.command("preview", epilog=options.examples(
    "testlookup defects jira preview -p Payments --fingerprint <fingerprint>",
    "testlookup defects jira preview -p Payments --cluster <cluster-id> --json",
))
def jira_preview(
    project: str = typer.Option(..., "--project", "-p", envvar="TESTLOOKUP_PROJECT", help="Project id or name."),
    fingerprint: str = typer.Option(None, "--fingerprint", help="Test fingerprint of the failure."),
    cluster_id: str = typer.Option(None, "--cluster", help="Failure-cluster id."),
    output_format: str = options.output(),
    as_json: bool = options.json_flag(),
    profile_name: str = options.profile(),
):
    """What would be filed (summary, description, duplicate check) — nothing is created."""
    output_format = options.resolve_output(output_format, as_json)
    sig = _signature(fingerprint, cluster_id)

    async def go():
        pid = await _pid(project, profile_name)
        return await client.request("GET", f"/api/v1/projects/{pid}/defects/jira/preview", params=sig, profile_name=profile_name)

    body = _call(go, profile_name)
    if output_format in options.STRUCTURED or not isinstance(body, dict):
        output.print_structured(body, output_format)
        return
    output.render({k: body.get(k) for k in ("summary", "duplicate_of", "dedup", "issue_type", "jira_project_key") if k in body}, "table")


@jira_app.command("create", epilog=options.examples(
    "testlookup defects jira create -p Payments --fingerprint <fingerprint>",
    "testlookup defects jira create -p Payments --cluster <cluster-id> --jira-project PAY --issue-type Bug --json",
))
def jira_create(
    project: str = typer.Option(..., "--project", "-p", envvar="TESTLOOKUP_PROJECT", help="Project id or name."),
    fingerprint: str = typer.Option(None, "--fingerprint", help="Test fingerprint of the failure."),
    cluster_id: str = typer.Option(None, "--cluster", help="Failure-cluster id."),
    target: str = typer.Option("jira", "--target", help="jira (file an issue) or webhook (emit defect.create_requested)."),
    issue_type: str = typer.Option(None, "--issue-type", help="Jira issue type (server default Bug)."),
    jira_project_key: str = typer.Option(None, "--jira-project", help="Jira project key (else the configured default)."),
    assignee: str = typer.Option(None, "--assignee", help="Who the issue is assigned to, as Jira names them."),
    comment: str = typer.Option(None, "--comment", help="An extra comment on the issue."),
    output_format: str = options.output(),
    as_json: bool = options.json_flag(),
    profile_name: str = options.profile(),
):
    """File the failure signature (a recurring one adds to the existing issue)."""
    output_format = options.resolve_output(output_format, as_json)
    sig = _signature(fingerprint, cluster_id)
    body = {**sig, "target": target, "issue_type": issue_type, "jira_project_key": jira_project_key,
            "assignee": assignee, "extra_comment": comment}

    async def go():
        pid = await _pid(project, profile_name)
        return await client.request("POST", f"/api/v1/projects/{pid}/defects/jira",
                                    json_body={k: v for k, v in body.items() if v is not None}, profile_name=profile_name)

    result = _call(go, profile_name)
    if output_format in options.STRUCTURED or not isinstance(result, dict):
        output.print_structured(result, output_format)
        return
    output.print_success(f"Defect {result.get('status') or 'requested'}: {result.get('external_key') or result.get('issue_key') or result.get('id') or ''}".strip())


# ── investigations ──────────────────────────────────────────────────────────


@investigations_app.command("start", epilog=options.examples(
    "testlookup investigations start <run-id>",
    "testlookup investigations start <run-id> --json",
))
def investigations_start(
    run_id: str = typer.Argument(..., help="Run id."),
    output_format: str = options.output(),
    as_json: bool = options.json_flag(),
    profile_name: str = options.profile(),
):
    """Start the Investigator agent on a run (it works in the background). Read it with `investigations show`."""
    output_format = options.resolve_output(output_format, as_json)
    body = _call(lambda: client.request("POST", f"/api/v1/runs/{run_id}/investigations", profile_name=profile_name), profile_name)
    if output_format in options.STRUCTURED:
        output.print_structured(body, output_format)
        return
    output.print_success(f"Investigation {body.get('id') if isinstance(body, dict) else ''} started ({body.get('status') if isinstance(body, dict) else 'queued'}). Follow it with `testlookup investigations show <id>`.")


@investigations_app.command("list", epilog=options.examples(
    "testlookup investigations list -p Payments",
    "testlookup investigations list -p Payments --limit 50 -o json",
))
def investigations_list(
    project: str = typer.Option(..., "--project", "-p", envvar="TESTLOOKUP_PROJECT", help="Project id or name."),
    limit: int = typer.Option(20, "--limit", help="1-100."),
    output_format: str = options.output(),
    as_json: bool = options.json_flag(),
    legacy_format: Optional[str] = options.format_alias(),
    profile_name: str = options.profile(),
):
    """A project's investigations, newest first."""
    output_format = options.resolve_output(output_format, as_json, legacy_format)
    async def go():
        pid = await _pid(project, profile_name)
        return await client.request("GET", f"/api/v1/projects/{pid}/investigations",
                                    params={"limit": max(1, min(limit, 100)), "offset": 0}, profile_name=profile_name)

    body = _call(go, profile_name) or {}
    items = body.get("items", []) if isinstance(body, dict) else body
    if output_format != "table":
        output.render(items, output_format)
        return
    rows = [{"id": i.get("id"), "run": i.get("run_id"), "status": i.get("status"),
             "cause": (i.get("primary_cause") or "-") if isinstance(i.get("primary_cause"), str) else (i.get("primary_cause") or {}).get("summary", "-"),
             "started": i.get("started_at") or i.get("created_at")} for i in items]
    output.print_table(rows, ["id", "run", "status", "cause", "started"], title=f"Investigations ({len(rows)})")


@investigations_app.command("show", epilog=options.examples(
    "testlookup investigations show <investigation-id>",
    "testlookup investigations show <investigation-id> -o json",
))
def investigations_show(
    investigation_id: str = typer.Argument(..., help="Investigation id (from `investigations start` or `investigations list`)."),
    output_format: str = options.output(),
    as_json: bool = options.json_flag(),
    legacy_format: Optional[str] = options.format_alias(),
    profile_name: str = options.profile(),
):
    """One investigation: status, primary cause, confidence, evidence."""
    output_format = options.resolve_output(output_format, as_json, legacy_format)
    body = _call(lambda: client.request("GET", f"/api/v1/investigations/{investigation_id}", profile_name=profile_name), profile_name)
    if output_format != "table" or not isinstance(body, dict):
        output.render(body, output_format if output_format != "table" else "json")
        return
    output.render({k: body.get(k) for k in ("id", "run_id", "status", "primary_cause", "confidence", "started_at", "completed_at") if k in body}, "table")
