"""``testlookup ci-verdict`` — gate CI on REAL failures only (US-5.2).

Fetches a run's failed/broken tests plus the project's quarantine manifest
and exits 0 when every failure is a currently-quarantined test (a test the
flaky detector flagged but nobody quarantined still counts as a real failure) — so flaky tests stop blocking merges with zero test-code changes.

Exit-code contract (stable, for CI):

* ``0`` — no real failures. Quarantined failures don't block.
* ``1`` — at least one real (non-quarantined) failure; with ``--strict``,
  ANY failure including quarantined ones.
* ``2`` — API/network error, or the run didn't finish within
  ``--timeout-seconds``. **Fails CLOSED by default**: a broken TestLookup
  must never silently green a build. Teams that prefer availability over
  strictness can pass ``--fail-open`` (exit 0 with a loud warning on
  infrastructure errors).
* ``2`` — also when the run cannot be judged: it is still in progress
  (its failures may not have arrived), it holds zero tests (nothing was
  ingested), it has results whose status the server could not interpret, the
  server rejected some of its results at ingest, or the server closed it as
  STOPPED. ``--fail-open`` does not change this; ``--allow-partial`` judges
  the run as it is now.

Matching: failures are matched against the manifest primarily by test
fingerprint (``sha256(class_name::test_name)[:16]``, recomputed
client-side); when that misses, an exact ``(test_name, suite_name)`` tuple
match is used as a fallback.
"""
from __future__ import annotations

import asyncio
import time
from asyncio import timeout as request_deadline
from collections import Counter
from typing import Optional

import typer

from testlookup_cli import client, options, output, release_resolver
from testlookup_cli.errors import CLIError
from testlookup_cli.verdict_logic import (
    EXIT_INFRA_ERROR,
    FAILURE_STATUSES,
    build_verdict,
    partition_failures,
)

# Run statuses that mean "still executing" — everything else is terminal.
# The backend's run status is ``LaunchStatus`` (backend/app/models/postgres.py):
# IN_PROGRESS, then PASSED, FAILED or STOPPED. ``RUNNING`` is not a backend
# status; it stays here so a server that ever sends it is waited on, not judged.
_IN_PROGRESS_STATUSES = {"IN_PROGRESS", "RUNNING"}


class RunNotReadyError(Exception):
    """The run was read, but a verdict on it now could green a failing build."""


def _refuse_a_run_that_is_not_ready(run_id: str, run: dict) -> None:
    """Refuse a run that is still in progress, holds zero tests, or is not gradable.

    Neither has a failed test *yet*, so without this the gate would answer
    "no real failures" and exit 0 for a build whose results have not arrived,
    or whose upload the server rejected.
    """
    status = str(run.get("status", "")).upper()
    if status in _IN_PROGRESS_STATUSES:
        raise RunNotReadyError(
            f"Run {run_id} is still in progress (status {status}), so its "
            "failures may not have arrived yet. Pass --timeout-seconds N to "
            "wait for it to finish, or --allow-partial to judge it as it is now."
        )
    # Only a count the server reports as zero is refused; a payload without
    # the field is judged from its failures as before.
    if run.get("total_tests") == 0:
        raise RunNotReadyError(
            f"Run {run_id} has no tests (status {status or 'unknown'}), so there "
            "is nothing to judge. Check that the results were ingested, or pass "
            "--allow-partial to accept an empty run."
        )
    # A run the server itself does not grade green must not read as "no real
    # failures" here. This command only asks for FAILED and BROKEN tests, so
    # results it cannot see as failures would pass silently: a result whose
    # status the server could not interpret (stored UNKNOWN), a result the
    # server rejected at ingest, and a run it closed as STOPPED (nothing
    # executed, or not every result was interpretable).
    unknown = _reported_count(run, "unknown_tests")
    if unknown:
        raise RunNotReadyError(
            f"Run {run_id} has {unknown} result(s) whose status the server could "
            "not interpret, so they are neither passed nor failed. Fix the "
            "reporter's status values, or pass --allow-partial to ignore them."
        )
    rejected = _reported_count(run, "ingestion_rejected_tests")
    if run.get("ingestion_complete") is False or rejected:
        raise RunNotReadyError(
            f"Run {run_id} is incomplete: the server rejected "
            f"{rejected or 'some'} result(s) at ingest, and a rejected result may "
            "be a failure. Re-upload the results, or pass --allow-partial to "
            "judge what was stored."
        )
    if status == "STOPPED":
        raise RunNotReadyError(
            f"Run {run_id} ended as STOPPED, which the server does not grade as "
            "passed (nothing executed, or the run was stopped). Pass "
            "--allow-partial to judge the failures it does hold."
        )


def _reported_count(run: dict, field: str) -> int:
    """A non-negative count the server reported, or 0 when the field is absent or not a number."""
    value = run.get(field)
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0
_POLL_INTERVAL_SECONDS = 5.0
_PAGE_SIZE = 200


async def _fetch_run(run_id: str, profile_name: Optional[str]) -> dict:
    return await client.request(
        "GET", f"/api/v1/runs/{run_id}", profile_name=profile_name
    )


class EvidenceError(Exception):
    """A reachable run lacks evidence required for an authoritative verdict."""

    def __init__(self, reason: str, message: str):
        self.reason = reason
        super().__init__(message)


async def _run_project(run: dict, run_id: str, project: str | None, profile_name: str | None) -> str:
    stored = run.get("project_id")
    if isinstance(stored, str) and stored.strip():
        if project is not None and project.casefold() != stored.casefold():
            raise EvidenceError("project_mismatch", "The requested project differs from the run's owner.")
        return stored
    if not project:
        raise EvidenceError("project_unknown", "The run omitted its project ID; pass --project explicitly to verify membership.")

    # Older detail responses can omit ownership. The authenticated run list
    # filters by project and days=0 includes historical runs. A supplied ID
    # alone cannot select a quarantine policy.
    page = 1
    while True:
        try:
            data = await client.request("GET", "/api/v1/runs", profile_name=profile_name,
                                        params={"project_id": project, "days": 0, "page": page, "size": 200})
        except CLIError as exc:
            raise EvidenceError("project_unknown", "The server could not verify run membership.") from exc
        items = data.get("items") if isinstance(data, dict) else None
        if not isinstance(items, list) or not items:
            break
        for item in items:
            if isinstance(item, dict) and item.get("id") == run_id:
                owner = item.get("project_id")
                if owner is None or (isinstance(owner, str) and owner.casefold() == project.casefold()):
                    return project
                raise EvidenceError("project_mismatch", "The scoped run listing reports a different owner.")
        pages = data.get("pages")
        if type(pages) is not int or page >= pages:
            break
        page += 1
    raise EvidenceError("project_unknown", "The run was not found in the project's authorized run list.")


def _require_projection(run: dict) -> None:
    projection = run.get("result_projection")
    if projection is None:
        # Legacy live test listings merge Redis and PostgreSQL. Even equal
        # aggregate and listing counts cannot establish that anything is durable.
        if run.get("trigger_source") == "live_stream" or run.get("ingestion_source") not in ("file", "sdk", "upload"):
            raise EvidenceError("projection_unknown", "The server did not report durable projection for this run.")
        if any(type(run.get(k)) is not int or run[k] < 0 for k in ("failed_tests", "broken_tests")):
            raise EvidenceError("projection_unknown", "The batch run lacks authoritative failure counts.")
        return
    if not isinstance(projection, dict):
        raise EvidenceError("projection_unknown", "The server returned an unrecognized projection.")
    if projection.get("complete") is not True or any(
        type(projection.get(bucket)) is not int or projection[bucket] < 0
        or projection[bucket] != run.get(bucket + "_tests")
        for bucket in ("total", "failed", "broken")
    ):
        raise EvidenceError("projection_incomplete", "Persisted result counts do not yet match the run.")


async def _fetch_failures(run_id: str, profile_name: Optional[str]) -> list[dict]:
    """All FAILED + BROKEN test cases for the run (paginated)."""
    failures: list[dict] = []
    for status in FAILURE_STATUSES:
        page = 1
        while True:
            data = await client.request(
                "GET",
                f"/api/v1/runs/{run_id}/tests",
                params={"status": status, "page": page, "size": _PAGE_SIZE},
                profile_name=profile_name,
            )
            items = data.get("items", []) if isinstance(data, dict) else data
            failures.extend(items)
            pages = data.get("pages", 1) if isinstance(data, dict) else 1
            if page >= (pages or 1) or not items:
                break
            page += 1
    return failures


def _require_matching_failures(run: dict, failures: list[dict]) -> None:
    counts = Counter(row.get("status") for row in failures)
    expected = {status: run.get(status.lower() + "_tests") for status in FAILURE_STATUSES}
    ids = [row["id"] for row in failures if row.get("id")]
    if (counts != Counter(expected) or len(ids) != len(set(ids))
            or (str(run.get("status", "")).upper() == "FAILED" and not failures)):
        raise EvidenceError("projection_incomplete", "Listed failures do not match the authoritative run counts.")


async def _fetch_manifest(project_id: str, profile_name: Optional[str]) -> dict:
    return await client.request(
        "GET",
        f"/api/v1/projects/{project_id}/quarantine/manifest",
        profile_name=profile_name,
    )


async def _read_verdict_inputs(
    run_id: str, project: str | None, profile_name: str | None,
    *, wait: bool, allow_partial: bool,
) -> tuple[str, list[dict]]:
    run = await _fetch_run(run_id, profile_name)
    project_id = await _run_project(run, run_id, project, profile_name)
    executing = str(run.get("status", "")).upper() in _IN_PROGRESS_STATUSES
    if executing and wait:
        raise EvidenceError("run_in_progress", "The run is still executing.")
    if not allow_partial:
        _refuse_a_run_that_is_not_ready(run_id, run)

    # --allow-partial retains in-progress and empty batch snapshot behavior.
    # A closed live run always requires a durable projection.
    live = run.get("ingestion_source") == "live" or run.get("trigger_source") == "live_stream"
    check_projection = not executing and (live or run.get("total_tests") != 0)
    if check_projection:
        _require_projection(run)
    failures = await _fetch_failures(run_id, profile_name)
    if check_projection:
        _require_matching_failures(run, failures)
    return project_id, failures


async def _gather(
    run_id: str,
    project: Optional[str],
    timeout_seconds: int,
    profile_name: Optional[str],
    allow_partial: bool = False,
) -> tuple[list[dict], dict]:
    wait = timeout_seconds > 0
    deadline = time.monotonic() + timeout_seconds
    pending = None
    try:
        async with request_deadline(timeout_seconds if wait else None):
            while True:
                try:
                    project_id, failures = await _read_verdict_inputs(
                        run_id, project, profile_name, wait=wait, allow_partial=allow_partial
                    )
                    break
                except EvidenceError as exc:
                    if not wait or exc.reason not in ("run_in_progress", "projection_incomplete"):
                        raise
                    pending = exc
                except CLIError as exc:
                    if pending is not None:
                        # A failed recheck cannot convert known missing evidence into a pass.
                        raise pending from exc
                    raise
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError
                await asyncio.sleep(min(_POLL_INTERVAL_SECONDS, remaining))
    except TimeoutError as exc:
        if pending and pending.reason == "projection_incomplete":
            raise EvidenceError("projection_timeout", f"Timed out waiting for durable results after {timeout_seconds}s.") from exc
        if pending and pending.reason == "run_in_progress":
            raise EvidenceError("run_timeout", f"Run {run_id} still in progress after {timeout_seconds}s (failing CLOSED).") from exc
        raise EvidenceError("run_timeout", f"The run verdict wait exceeded {timeout_seconds}s.") from exc
    manifest = await _fetch_manifest(project_id, profile_name)
    owner = manifest.get("project_id") if isinstance(manifest, dict) else None
    if owner is not None and (not isinstance(owner, str) or owner.casefold() != project_id.casefold()):
        raise EvidenceError("project_mismatch", "The quarantine manifest reports a different project.")
    return failures, manifest


# D-55: three columns, so a CI log at 80 characters keeps each row on its own lines; ``class_name`` stays
# in ``-o json`` (the matching uses it, the reader rarely needs it to find the test).
_FAILURE_COLUMNS = ["test_name", "suite_name", "status"]


def _render_table(real: list[dict], quarantined: list[dict], strict: bool) -> None:
    if real:
        output.print_table(real, _FAILURE_COLUMNS, title="REAL failures (blocking)")
    if quarantined:
        output.print_table(
            quarantined,
            _FAILURE_COLUMNS + ["matched_by"],
            title="QUARANTINED failures (suppressed)",
        )
    total = len(real) + len(quarantined)
    if total == 0:
        output.print_success("No failed or broken tests in this run.")
    elif not real and not strict:
        output.print_success(
            f"All {total} failure(s) are quarantined (known-flaky) — not blocking."
        )
    elif not real and strict:
        output.print_error(
            f"--strict: {len(quarantined)} quarantined failure(s) still block."
        )
    else:
        output.print_error(
            f"{len(real)} REAL failure(s) ({len(quarantined)} quarantined suppressed)."
        )


def _project_id(project: Optional[str], profile_name: Optional[str]) -> Optional[str]:
    """``--project`` as an id: an id passes through, a name is looked up (issue 988).

    A name nobody has, or one two projects share, is refused as missing
    evidence (exit 2, whatever ``--fail-open`` says): a mistyped project must
    never read as "TestLookup is down, let the build through". A lookup that
    could not be made at all is an API error like any other.
    """
    try:
        return asyncio.run(release_resolver.project_id_for(project, profile_name=profile_name))
    except release_resolver.ProjectLookupError as exc:
        raise EvidenceError(exc.reason, exc.args[0]) from exc


def ci_verdict(
    # Positional like every other run command (``runs get <id>``, ``tests list
    # <id>``); ``--run`` stays for the pipelines already written with it (D-124).
    run_arg: str | None = typer.Argument(
        None, metavar="[RUN_ID]", help="Run ID to compute the verdict for (or --run)",
    ),
    run_option: str | None = typer.Option(
        None, "--run", help="Run ID to compute the verdict for (same as the RUN_ID argument)",
    ),
    project: Optional[str] = typer.Option(
        None, "--project", "-p",
        help="Project id or name. Assert that the run belongs to this project before using its quarantine manifest",
    ),
    strict: bool = typer.Option(
        False, "--strict",
        help="Exit 1 on ANY failure, including quarantined ones",
    ),
    fail_open: bool = typer.Option(
        False, "--fail-open",
        help=(
            "On API/network errors exit 0 with a loud warning instead of 2. "
            "Default is fail-CLOSED: a broken TestLookup must not green a build."
        ),
    ),
    timeout_seconds: int = typer.Option(
        0, "--timeout-seconds",
        help=(
            "Wait up to N seconds for run completion and durable result projection "
            "(polls every 5s). Default 0 = do not wait: a run that is still "
            "in progress exits 2 unless --allow-partial is given."
        ),
    ),
    allow_partial: bool = typer.Option(
        False, "--allow-partial",
        help=(
            "Judge the run as it is now even when it is still in progress or "
            "holds zero tests. Without it both exit 2: failures that have not "
            "arrived yet must not green a build."
        ),
    ),
    profile_name: Optional[str] = options.profile(),
    output_format: str = options.output(),
    as_json: bool = options.json_flag(),
):
    """Exit 0 when the only failures in a run are quarantined tests.

    Matches the run's FAILED/BROKEN tests against the project's quarantine
    manifest — primarily by test fingerprint (sha256(class::name)[:16],
    recomputed client-side), falling back to an exact (test_name, suite_name)
    tuple match. Exit codes: 0 = no real failures, 1 = real failures
    (or --strict + any failure), 2 = API error / run-completion timeout
    (fail-closed; see --fail-open), and 2 = the run is still in progress or
    holds zero tests (see --allow-partial).
    """
    output_format = options.resolve_output(output_format, as_json)
    if run_arg and run_option and run_arg != run_option:
        # A CI gate must not guess which of two runs it was asked about.
        raise typer.BadParameter(
            f"two different runs given: RUN_ID {run_arg!r} and --run {run_option!r}; pass one.",
            param_hint="RUN_ID / --run",
        )
    run_id = run_option or run_arg
    if not run_id:
        raise typer.BadParameter("give the run as RUN_ID or --run <run-id>.", param_hint="RUN_ID / --run")
    try:
        project = _project_id(project, profile_name)
        failures, manifest = asyncio.run(
            _gather(run_id, project, timeout_seconds, profile_name, allow_partial)
        )
    except EvidenceError as exc:
        if output_format in options.STRUCTURED:
            output.print_structured({"verdict": "unavailable", "reason": exc.reason,
                                     "message": str(exc), "exit_code": EXIT_INFRA_ERROR}, output_format)
        output.print_error(f"ci-verdict refused ({exc.reason}): {exc}")
        raise typer.Exit(EXIT_INFRA_ERROR)
    except RunNotReadyError as exc:
        # Not an infrastructure error: TestLookup answered, the run is not
        # ready. --fail-open must not turn this into a pass.
        output.print_error(f"ci-verdict refused: {exc}")
        raise typer.Exit(EXIT_INFRA_ERROR)
    except Exception as exc:  # noqa: BLE001 — verdict must map ALL errors to the contract
        if fail_open:
            output.print_warning(
                f"ci-verdict could not reach TestLookup ({exc}) — "
                "--fail-open is set, so NOT blocking this build. "
                "Failures were NOT checked against the quarantine manifest."
            )
            raise typer.Exit(0)
        output.print_error(
            f"ci-verdict failed: {exc} (failing CLOSED — pass --fail-open to override)"
        )
        raise typer.Exit(EXIT_INFRA_ERROR)

    entries = manifest.get("entries", []) if isinstance(manifest, dict) else []
    real, quarantined = partition_failures(failures, entries)
    verdict = build_verdict(real, quarantined, strict=strict)

    if output_format in options.STRUCTURED:
        output.print_structured(verdict, output_format)
    else:
        _render_table(real, quarantined, strict)

    raise typer.Exit(verdict["exit_code"])
