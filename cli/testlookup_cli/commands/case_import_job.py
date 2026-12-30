"""``testlookup cases import`` for a file too large for a direct import (TM-1 I3).

The server stores the file and a worker checks it, then imports it, 200 rows at
a time. This module starts that job, reads it every two seconds until it
settles, and returns what a direct import answers, so the command prints both
the same way. An import that is still going when ``--timeout`` passes goes on
without the command.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional, Sequence

from testlookup_cli import client
from testlookup_cli.commands import case_import_mapping as mappings
from testlookup_cli.commands import cases
from testlookup_cli.errors import EXIT_ERROR, EXIT_TIMEOUT, EXIT_VALIDATION, CLIError

JOBS = "/api/v1/test-management/case-imports"
#: The direct import takes this much; a larger file is not sent twice.
DIRECT_MAX_BYTES = 5 * 1024 * 1024
TIMEOUT_SECONDS = 1800.0
ROWS_PAGE = 500
LIVE = ("queued", "running")
#: A check that ends with one of these found something wrong with the file.
FILE_ERRORS = ("too_many_rows", "workbook_too_large", "file_refused", "import_no_title_column")
_REPORT_FIELDS = ("project_id", "file_name", "format", "mode", "apply_status", "headers", "mapping_report", "new_folders",
                  "new_folders_count", "summary")


async def _settled(job: Any, deadline: float, profile_name: Optional[str]) -> dict:
    """The job once nothing works on it any more, or as it was when the time was up."""
    job = job if isinstance(job, dict) else {}
    if not job.get("id"):
        raise CLIError("The server did not say which import it started.", EXIT_ERROR)
    while job.get("status") in LIVE and cases._now() < deadline:
        await cases._sleep(cases._POLL_SECONDS)
        read = await client.request("GET", f"{JOBS}/{job['id']}", profile_name=profile_name)
        job = read if isinstance(read, dict) else {}
    return job


async def _rows(job_id: str, outcome: Optional[str], most: Optional[int], profile_name: Optional[str]) -> list[dict]:
    """The job's rows (``outcome``: only those), at most ``most``."""
    rows: list[dict] = []
    after: Optional[int] = 0
    while after is not None and (most is None or len(rows) < most):
        params: dict[str, Any] = {"limit": min(ROWS_PAGE, most - len(rows)) if most else ROWS_PAGE, "after": after}
        if outcome:
            params["outcome"] = outcome
        page = await client.request("GET", f"{JOBS}/{job_id}/rows", params=params, profile_name=profile_name)
        page = page if isinstance(page, dict) else {}
        rows += page.get("rows") or []
        after = page.get("next_after")
    return rows


async def _report(job: dict, outcomes: Optional[Sequence[str]], most: int, profile_name: Optional[str]) -> dict:
    """What ``POST /cases/import`` would answer. ``outcomes`` None: every row; else the first ``most`` of each."""
    if outcomes is None:
        rows = await _rows(job["id"], None, None, profile_name)
    else:
        rows = [row for one in outcomes for row in await _rows(job["id"], one, most, profile_name)]
        rows.sort(key=lambda row: int(row.get("row") or 0))
    check = job.get("kind") == "check"
    return {**{name: job.get(name) for name in _REPORT_FIELDS}, "dry_run": check, "background": True,
            "import_id": None if check else job["id"], "rows": rows}


async def background_import(
    file: Path, *, project_id: str, mode: str, apply_status: bool, dry_run: bool, partial: bool, every_row: bool,
    shown: int, timeout: float, profile_name: Optional[str], fields: Optional[dict[str, str]] = None,
) -> dict:
    """Check ``file`` in the background and, unless ``dry_run`` or a row cannot be saved, import it. ``fields``: its mapping."""
    deadline = cases._now() + max(0.0, timeout)
    job = await _settled(
        await client.upload_file(
            JOBS, file, fields or {}, profile_name=profile_name, content_type="application/octet-stream", timeout=TIMEOUT_SECONDS,
            params={"project_id": project_id, "mode": mode, **({"apply_status": "true"} if apply_status else {})},
        ), deadline, profile_name,
    )

    async def discard() -> None:
        await client.request("POST", f"{JOBS}/{job['id']}/cancel", profile_name=profile_name)

    if job.get("status") in LIVE:
        await discard()
        raise CLIError(
            f"The file is still being checked after {int(timeout)} seconds, so nothing was imported. "
            "Run the command again with a longer --timeout.", EXIT_TIMEOUT,
        )
    if job.get("status") != "checked":
        said = str(job.get("error") or "The check of the file did not finish. Run the command again.")
        if job.get("error_code") == mappings.NO_TITLE:
            said = " ".join(filter(None, (said, mappings.missing_title(job))))
        raise CLIError(said, EXIT_VALIDATION if job.get("error_code") in FILE_ERRORS else EXIT_ERROR)

    problems = ("invalid", "conflict")
    summary = job.get("summary") or {}
    if dry_run or (not partial and any(summary.get(one) for one in problems)):
        changes = ("update", *(("create",) if apply_status else ())) if dry_run else ()
        report = await _report(job, None if every_row else (*problems, *changes), shown, profile_name)
        await discard()                         # nobody applies this check later
        return report

    job = await _settled(
        await client.request("POST", f"{JOBS}/{job['id']}/apply", profile_name=profile_name), deadline, profile_name,
    )
    if job.get("status") in LIVE:
        raise CLIError(
            f"The import is still in progress after {int(timeout)} seconds (import {job['id']}). It goes on without "
            "this command: Import on the Test cases page lists it, with its result.", EXIT_TIMEOUT,
        )
    if job.get("status") != "succeeded":
        cancelled = "The import was cancelled. " if job.get("status") == "cancelled" else ""
        raise CLIError(f"{cancelled}{job.get('error') or ''}".strip() or "The import did not finish.", EXIT_ERROR)
    return await _report(job, None if every_row else problems, shown, profile_name)
