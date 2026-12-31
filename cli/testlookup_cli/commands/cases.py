"""``testlookup cases list|get|history|export`` — read a project's authored test cases (W34 STRAT-11).

``cases create``, ``update`` and ``import`` are in ``case_writes.py``.

Reads the routes the Test Management page reads (``GET /api/v1/test-management/cases``,
``…/cases/{case_id}``, ``…/cases/{case_id}/history`` and the exports under
``…/cases/export/``), so the CLI lists the same cases in the same order
(newest first). The group is ``cases`` because ``tests`` is a run's results.

``--project`` (id or name) is required on ``list`` and ``export``: a non-admin
who names no project gets an empty list from the server, never an error. A page
that has more says so ("N shown of M, more — --all or --page …"): never a silent
cap. ``export`` takes the list's filters except ``--include-archived``, which the
export routes do not read: without ``--status`` the file holds every status, as
the page's export does.

``export --format`` (TM-2): ``xlsx`` is the workbook the page has always exported;
``xlsx-v2``, ``csv`` and ``json`` are the lossless export (every step's expected
result, test data, parameters) that the import reads back. ``export --history``
writes every saved version of the selected cases instead (``csv``, ``xlsx`` or
``json``; the server asks for QA lead). With no ``--format`` the file's extension
decides: ``.csv`` and ``.json`` mean that format, anything else the workbook.

``export --background`` (TM-2 E4): a direct export holds 10,000 cases (50,000
versions). Larger selections are exported by a server job: the command starts
it (``POST …/case-exports/cases`` or ``…/history``), reads it every two
seconds until it settles or ``--timeout`` passes, then streams the file to
``--output``. Without the flag the command switches to the job by itself when
the server answers ``export_too_large``, and says so. The plain workbook
(``xlsx``) is not written in the background: ask for ``xlsx-v2``, ``csv`` or
``json``. Running the command again while the same export (kind, format and
filters) is in progress waits for that one instead of starting another; while a
different one is, the command stops, because that file is not this selection.
"""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path
from typing import Any, Optional

import typer

from testlookup_cli import client, options, output, release_resolver
from testlookup_cli.errors import EXIT_ERROR, EXIT_TIMEOUT, EXIT_VALIDATION, CLIError, exit_code_for

cases_app = typer.Typer(
    name="cases", help="A project's authored test cases (Test Management). For the results inside a run, see `tests`.",
)

#: --all stops after this many pages, and says so.
MAX_PAGES = 50
#: The list route's largest page (``size`` 1-200).
MAX_SIZE = 200
DEFAULT_SIZE = 25
#: The UI prints a case as ``TC-`` and the first six characters of its id.
SHORT_ID = "TC-"
FORMATS = ("table", "json", "yaml")
EXPORT_EXCEL = "/api/v1/test-management/cases/export/excel"
EXPORT_V2 = "/api/v1/test-management/cases/export/v2"
EXPORT_HISTORY = "/api/v1/test-management/cases/history/export"
#: ``cases export --format``: the v1 workbook, then the three lossless formats.
EXPORT_FORMATS = ("xlsx", "xlsx-v2", "csv", "json")
#: ``cases export --history --format``.
HISTORY_FORMATS = ("csv", "xlsx", "json")
#: TM-2 E4: the background exports. ``JOBS`` lists and reads; a kind is started on its own route.
JOBS = "/api/v1/test-management/case-exports"
JOB_START = {
    "cases": "/api/v1/test-management/case-exports/cases",
    "history": "/api/v1/test-management/case-exports/history",
}
#: What a background export of the cases writes (the plain ``xlsx`` workbook is direct only).
BACKGROUND_CASE_FORMATS = ("xlsx-v2", "csv", "json")
BACKGROUND_TIMEOUT_SECONDS = 1800.0
_POLL_SECONDS = 2.0
_TERMINAL = ("succeeded", "failed", "expired")
_sleep = asyncio.sleep          # patched by the tests
PLAIN_WORKBOOK_TOO_LARGE = (
    "The plain workbook (xlsx) holds at most 10,000 cases and is not written in the background. "
    "Use --format xlsx-v2, csv or json: a larger selection is then exported in the background."
)
#: ``list`` and ``export`` take these two filters under one name with one help text.
SUITE_HELP = "Suite name (exact, case-insensitive)."
AI_GENERATED_FLAGS = "--ai-generated/--no-ai-generated"
AI_GENERATED_HELP = "Only the cases marked as AI-generated, or only the others (default: both)."


def _fail(e: Exception) -> None:
    output.print_error(str(e))
    raise typer.Exit(exit_code_for(e))


def _check_format(output_format: str) -> None:
    if output_format not in FORMATS:
        output.print_error(f"Unknown format '{output_format}'. Use one of: {', '.join(FORMATS)}.")
        raise typer.Exit(EXIT_VALIDATION)


def short_id(case_id: Any) -> str:
    """``TC-1A2B3C``, as the Test Management page prints a case."""
    return f"{SHORT_ID}{str(case_id or '')[:6].upper()}"


def list_params(
    *,
    project_id: str,
    statuses: Optional[list[str]] = None,
    test_types: Optional[list[str]] = None,
    priorities: Optional[list[str]] = None,
    suite: Optional[str] = None,
    search: Optional[str] = None,
    owner: Optional[str] = None,
    automation: Optional[str] = None,
    requirement: Optional[str] = None,
    ai_generated: Optional[bool] = None,
    include_archived: bool = False,
    page: int = 1,
    size: int = DEFAULT_SIZE,
) -> dict:
    """``cases list``'s query string, with the REST names; an unused option is
    not sent (the route's own default applies). ``ai_generated=False`` is a
    filter too, so only ``None`` is left out."""
    params: dict[str, Any] = {"project_id": project_id, "page": page, "size": size}
    if statuses:
        params["status"] = list(statuses)
    if test_types:
        params["test_type"] = list(test_types)
    if priorities:
        params["priority"] = list(priorities)
    if suite:
        params["suite_name"] = suite
    if search:
        params["search"] = search
    if owner:
        params["owner"] = owner
    if automation:
        params["automation"] = automation
    if requirement:
        params["requirement"] = requirement
    if ai_generated is not None:
        params["ai_generated"] = ai_generated
    if include_archived:
        params["include_archived"] = True
    return params


def export_params(
    *,
    project_id: str,
    statuses: Optional[list[str]] = None,
    test_types: Optional[list[str]] = None,
    priorities: Optional[list[str]] = None,
    suite: Optional[str] = None,
    search: Optional[str] = None,
    owner: Optional[str] = None,
    automation: Optional[str] = None,
    requirement: Optional[str] = None,
    ai_generated: Optional[bool] = None,
) -> dict:
    """``cases export``'s query string (a background export sends the same filters
    in its body): the list's filters, as every export route reads them. They read
    no ``include_archived`` (FastAPI would drop it without a word)."""
    params: dict[str, Any] = {"project_id": project_id}
    if statuses:
        params["status"] = list(statuses)
    if test_types:
        params["test_type"] = list(test_types)
    if priorities:
        params["priority"] = list(priorities)
    if suite:
        params["suite_name"] = suite
    if search:
        params["search"] = search
    if owner:
        params["owner"] = owner
    if automation:
        params["automation"] = automation
    if requirement:
        params["requirement"] = requirement
    if ai_generated is not None:
        params["ai_generated"] = ai_generated
    return params


def export_format(value: Optional[str], out: Path, *, history: bool) -> str:
    """The file format of ``cases export``: ``--format``, else what the file's extension says.

    An unknown value is refused here with the list (exit 2), before any request.
    """
    allowed = HISTORY_FORMATS if history else EXPORT_FORMATS
    if value is None:
        suffix = out.suffix.lower()
        if suffix in (".csv", ".json"):
            return suffix[1:]
        return "xlsx" if suffix == ".xlsx" or not history else "csv"
    fmt = value.strip().lower()
    if fmt not in allowed:
        what = "--history takes" if history else "Use"
        raise CLIError(f"Unknown export format '{value}'. {what} one of: {', '.join(allowed)}.", EXIT_VALIDATION)
    return fmt


def export_request(fmt: str, params: dict, *, history: bool) -> tuple[str, dict]:
    """(route, query) for one export: the v1 workbook takes no ``format``."""
    if history:
        return EXPORT_HISTORY, {**params, "format": fmt}
    if fmt == "xlsx":
        return EXPORT_EXCEL, dict(params)
    return EXPORT_V2, {**params, "format": fmt}


def _now() -> float:
    return time.monotonic()


def _detail(error: Exception) -> dict:
    """The structured ``detail`` of a refusal (``{code, message, …}``), or ``{}``."""
    detail = getattr(error, "detail", None)
    return detail if isinstance(detail, dict) else {}


def _filters(params: dict) -> dict:
    """The export's own filters: its query without the project."""
    return {name: value for name, value in params.items() if name != "project_id"}


def job_body(fmt: str, params: dict) -> dict:
    """A background export's request body: the format and the export's own filters (the project rides the query)."""
    return {"format": fmt, **_filters(params)}


def selection(filters: Any) -> dict:
    """Filters in the form two exports are compared in: no blank value (a job keeps none), repeated values in any
    order, a suite's name in any capitals (as the server matches it)."""
    kept: dict[str, Any] = {}
    for name, value in (filters if isinstance(filters, dict) else {}).items():
        if isinstance(value, bool):         # False is a filter too
            kept[name] = value
        elif isinstance(value, (list, tuple)):
            values = sorted({str(item) for item in value if str(item).strip()})
            if values:
                kept[name] = values
        elif value is not None and str(value).strip():
            kept[name] = str(value).strip().lower() if name == "suite_name" else str(value)
    return kept


def _said(filters: Any) -> str:
    """Filters as an error names them: ``status=approved|draft, ai_generated=false``, or ``none``."""
    said = []
    for name, value in selection(filters).items():
        if isinstance(value, bool):
            value = "true" if value else "false"
        elif isinstance(value, list):
            value = "|".join(value)
        said.append(f"{name}={value}")
    return ", ".join(said) or "none"


def _rows(job: dict) -> str:
    count = int(job.get("row_count") or 0)
    noun = ("version", "versions") if job.get("kind") == "history" else ("case", "cases")
    return f"{count:,} {noun[0] if count == 1 else noun[1]}"


async def background_export(
    fmt: str, params: dict, out: Path, *, history: bool, timeout: float, profile_name: Optional[str],
) -> tuple[int, dict]:
    """Export through a server job: start it (or wait for the same one already running), read it until it
    settles, stream the file to ``out``. Returns (bytes written, the finished job)."""
    kind = "history" if history else "cases"
    if kind == "cases" and fmt not in BACKGROUND_CASE_FORMATS:
        raise CLIError(PLAIN_WORKBOOK_TOO_LARGE, EXIT_VALIDATION)
    try:
        job = await client.request(
            "POST", JOB_START[kind], params={"project_id": params["project_id"]}, json_body=job_body(fmt, params),
            profile_name=profile_name,
        )
    except CLIError as error:
        running = _detail(error)
        if running.get("code") != "export_running" or not running.get("job_id"):
            raise
        job = await client.request("GET", f"{JOBS}/{running['job_id']}", profile_name=profile_name)
        if not isinstance(job, dict) or (job.get("kind"), job.get("format")) != (kind, fmt):
            raise CLIError(
                f"Another export of this project is in progress ({(job or {}).get('kind')}, {(job or {}).get('format')}). "
                "Wait for it to finish, then run this again.",
                EXIT_ERROR,
            ) from error
        if selection(job.get("filters")) != selection(_filters(params)):
            raise CLIError(
                f"Another export of this project is in progress with different filters ({_said(job.get('filters'))}), "
                "so its file is not this selection. Wait for it to finish, then run this again.",
                EXIT_ERROR,
            ) from error
        output.print_warning("The same export is already in progress: waiting for it.")
    job = job if isinstance(job, dict) else {}
    job_id = job.get("id")
    if not job_id:
        raise CLIError("The server did not say which export it started.", EXIT_ERROR)
    deadline = _now() + max(0.0, timeout)
    while job.get("status") not in _TERMINAL:
        if _now() >= deadline:
            raise CLIError(
                f"The export is still being prepared after {int(timeout)} seconds (export {job_id}). "
                "Run the same command again to keep waiting for it.",
                EXIT_TIMEOUT,
            )
        await _sleep(_POLL_SECONDS)
        read = await client.request("GET", f"{JOBS}/{job_id}", profile_name=profile_name)
        job = read if isinstance(read, dict) else {}
    if job.get("status") != "succeeded":
        raise CLIError(str(job.get("error") or "The export did not finish. Start it again."), EXIT_ERROR)
    written = await client.download_to_file(f"{JOBS}/{job_id}/download", out, profile_name=profile_name)
    return written, job


async def _pages(params: dict, *, fetch_all: bool, profile_name: Optional[str]) -> dict:
    """One page, or (``fetch_all``) every page up to ``MAX_PAGES``."""
    params = dict(params)
    items: list[dict] = []
    total, pages, fetched, stopped = 0, 0, 0, False
    page = int(params.get("page") or 1)
    while True:
        params["page"] = page
        body = await client.request("GET", "/api/v1/test-management/cases", params=params, profile_name=profile_name)
        body = body if isinstance(body, dict) else {}
        items += [c for c in body.get("items") or [] if isinstance(c, dict)]
        total, pages = int(body.get("total") or 0), int(body.get("pages") or 0)
        fetched += 1
        if page >= pages or not fetch_all:
            break
        if fetched >= MAX_PAGES:
            stopped = True
            break
        page += 1
    return {"items": items, "total": total, "pages": pages,
            "next_page": page + 1 if page < pages else None, "stopped": stopped}


async def resolve_case(value: str, *, project_id: Optional[str], profile_name: Optional[str]) -> str:
    """A case id from its id, or from the ``TC-`` short id the UI prints.

    A short id is searched in the project's cases (archived included) and must
    match exactly one case id by prefix; none or several is an error naming
    the candidates (exit 2), never a guess.
    """
    value = (value or "").strip()
    if release_resolver.is_uuid(value):
        return value
    if not value.upper().startswith(SHORT_ID) or not value[len(SHORT_ID):]:
        raise CLIError(
            f"'{value}' is not a case id: pass the case's id, or its {SHORT_ID} short id as the UI shows it.",
            EXIT_VALIDATION,
        )
    if not project_id:
        raise CLIError(f"A {SHORT_ID} short id needs --project: it is looked up in that project's cases.", EXIT_VALIDATION)
    prefix = value[len(SHORT_ID):].lower()
    params = list_params(project_id=project_id, search=value, include_archived=True, size=MAX_SIZE)
    found = await _pages(params, fetch_all=True, profile_name=profile_name)
    hits = [c for c in found["items"] if str(c.get("id") or "").lower().startswith(prefix)]
    if len(hits) == 1:
        return str(hits[0]["id"])
    if hits:
        lines = "\n".join(f"  - {short_id(c.get('id'))} {c.get('title')} ({c.get('status')}) {c.get('id')}" for c in hits)
        raise CLIError(f"{len(hits)} cases start with {value.upper()}. Pass the full id:\n{lines}", EXIT_VALIDATION)
    raise CLIError(
        f"No case {value.upper()} in this project (a deprecated case needs its full id).", EXIT_VALIDATION,
    )


def _automated(c: dict) -> str:
    return "yes" if c.get("is_automated") else "no"


@cases_app.command("list", epilog=options.examples(
    "testlookup cases list -p Payments",
    "testlookup cases list -p Payments --status approved --priority high --all -o json",
))
def list_cases(
    project: str = typer.Option(..., "--project", "-p", envvar="TESTLOOKUP_PROJECT", help="Project id or name (required)."),
    statuses: list[str] = typer.Option(None, "--status", help="Repeatable lifecycle state: draft, review_requested, under_review, approved, active, rejected, needs_update, deprecated, archived."),
    test_types: list[str] = typer.Option(None, "--type", help="Repeatable test type, e.g. functional, regression."),
    priorities: list[str] = typer.Option(None, "--priority", help="Repeatable: critical, high, medium, low (or P0-P3)."),
    suite: str = typer.Option(None, "--suite", help=SUITE_HELP),
    search: str = typer.Option(None, "--search", help="Title, description, tags, a TC- id prefix, or a requirement key."),
    owner: str = typer.Option(None, "--owner", help="'me' or a user id."),
    automation: str = typer.Option(None, "--automation", metavar="[automated|not_automated]", help="Only cases that are, or are not, automated."),
    requirement: str = typer.Option(None, "--requirement", help="Only cases linked to this requirement key."),
    ai_generated: Optional[bool] = typer.Option(None, AI_GENERATED_FLAGS, help=AI_GENERATED_HELP),
    include_archived: bool = typer.Option(False, "--include-archived", help="Also list archived cases (deprecated ones need --status deprecated)."),
    page: int = typer.Option(1, "--page", help="Page to read (from 1)."),
    size: int = typer.Option(None, "--size", help=f"Cases per page (1-{MAX_SIZE}; default {DEFAULT_SIZE}, or {MAX_SIZE} with --all)."),
    fetch_all: bool = typer.Option(False, "--all", help=f"Read every page from --page on (stops after {MAX_PAGES} pages, and says so)."),
    output_format: str = options.output(),
    as_json: bool = options.json_flag(),
    legacy_format: Optional[str] = options.format_alias(),
    profile_name: str = options.profile(),
):
    """The project's authored cases, newest first — the Test Management list."""
    output_format = options.resolve_output(output_format, as_json, legacy_format)
    _check_format(output_format)
    size = size if size is not None else (MAX_SIZE if fetch_all else DEFAULT_SIZE)
    if not 1 <= size <= MAX_SIZE or page < 1:
        output.print_error(f"--size takes 1-{MAX_SIZE} and --page 1 or more.")
        raise typer.Exit(EXIT_VALIDATION)

    async def go() -> dict:
        pid = await release_resolver.resolve_project(project, profile_name=profile_name)
        params = list_params(
            project_id=pid, statuses=statuses, test_types=test_types, priorities=priorities, suite=suite,
            search=search, owner=owner, automation=automation, requirement=requirement, ai_generated=ai_generated,
            include_archived=include_archived, page=page, size=size,
        )
        return await _pages(params, fetch_all=fetch_all, profile_name=profile_name)

    try:
        found = asyncio.run(go())
    except Exception as e:
        _fail(e)
    items, nxt = found["items"], found["next_page"]
    if output_format != "table":
        output.render({"items": items, "total": found["total"], "pages": found["pages"], "next_page": nxt}, output_format)
        return
    # The short id the UI prints (``cases get TC-… -p …`` resolves it); -o json carries every field.
    rows = [{"case": short_id(c.get("id")), "title": c.get("title"), "status": c.get("status"),
             "priority": c.get("priority"), "suite": c.get("suite_name") or "-", "owner": c.get("owner") or "-"}
            for c in items]
    output.print_table(rows, ["case", "title", "status", "priority", "suite", "owner"],
                       title=f"Test cases ({len(rows)} of {found['total']})")
    if nxt:
        note = f"stopped after {MAX_PAGES} pages" if found["stopped"] else "more cases"
        output.print_warning(f"{len(rows)} shown of {found['total']}, {note} — pass --all, or --page {nxt}")


def _case_lines(c: dict) -> list[str]:
    """One case as text: its fields, preconditions, steps and expected result."""
    lines = [f"{short_id(c.get('id'))}  {c.get('title')}",
             f"  status     {c.get('status')} (version {c.get('version')})",
             f"  priority   {c.get('priority')}   type {c.get('test_type')}   severity {c.get('severity')}",
             f"  suite      {c.get('suite_name') or '-'}",
             *([f"  external   {c['external_ref']}"] if c.get("external_ref") else []),
             f"  owner      {c.get('owner') or '-'}",
             f"  automated  {_automated(c)} ({c.get('automation_status') or '-'})",
             f"  tags       {', '.join(str(t) for t in c.get('tags') or []) or '-'}",
             f"  id         {c.get('id')}"]
    for label, key in (("Objective", "objective"), ("Preconditions", "preconditions")):
        if c.get(key):
            lines.append(f"{label}: {c.get(key)}")
    steps = [s for s in c.get("steps") or [] if isinstance(s, dict)]
    lines.append("Steps" if steps else "Steps: (none)")
    for s in steps:
        expected = f"  -> {s.get('expected_result')}" if s.get("expected_result") else ""
        lines.append(f"  {s.get('step_number')}. {s.get('action')}{expected}")
    if c.get("expected_result"):
        lines.append(f"Expected result: {c.get('expected_result')}")
    return lines


@cases_app.command("get", epilog=options.examples(
    "testlookup cases get TC-42 -p Payments",
    "testlookup cases get <case-id> -o json",
))
def get_case(
    case_id: str = typer.Argument(..., help="Case id, or its TC- short id (needs --project)."),
    project: str = typer.Option(None, "--project", "-p", envvar="TESTLOOKUP_PROJECT", help="Project id or name (needed for a TC- short id)."),
    output_format: str = options.output(),
    as_json: bool = options.json_flag(),
    legacy_format: Optional[str] = options.format_alias(),
    profile_name: str = options.profile(),
):
    """One authored case with its steps."""
    output_format = options.resolve_output(output_format, as_json, legacy_format)
    _check_format(output_format)

    async def go():
        pid = await release_resolver.resolve_project(project, profile_name=profile_name)
        cid = await resolve_case(case_id, project_id=pid, profile_name=profile_name)
        return await client.request("GET", f"/api/v1/test-management/cases/{cid}", profile_name=profile_name)

    try:
        case = asyncio.run(go())
    except Exception as e:
        _fail(e)
    if output_format != "table" or not isinstance(case, dict):
        output.render(case, output_format if output_format != "table" else "json")
        return
    clean = output.encodable(sys.stdout)
    typer.echo("\n".join(clean(line) for line in _case_lines(case)))


@cases_app.command("history", epilog=options.examples(
    "testlookup cases history TC-42 -p Payments",
    "testlookup cases history <case-id> -o json",
))
def case_history(
    case_id: str = typer.Argument(..., help="Case id, or its TC- short id (needs --project)."),
    project: str = typer.Option(None, "--project", "-p", envvar="TESTLOOKUP_PROJECT", help="Project id or name (needed for a TC- short id)."),
    output_format: str = options.output(),
    as_json: bool = options.json_flag(),
    legacy_format: Optional[str] = options.format_alias(),
    profile_name: str = options.profile(),
):
    """The case's saved versions, newest first (at most 100)."""
    output_format = options.resolve_output(output_format, as_json, legacy_format)
    _check_format(output_format)

    async def go():
        pid = await release_resolver.resolve_project(project, profile_name=profile_name)
        cid = await resolve_case(case_id, project_id=pid, profile_name=profile_name)
        return await client.request("GET", f"/api/v1/test-management/cases/{cid}/history", profile_name=profile_name)

    try:
        versions = asyncio.run(go())
    except Exception as e:
        _fail(e)
    versions = versions if isinstance(versions, list) else []
    if output_format != "table":
        output.render(versions, output_format)
        return
    rows = [{"version": v.get("version"), "when": str(v.get("created_at") or "-")[:16].replace("T", " "),
             "change": v.get("change_type"),
             "by": v.get("changed_by_name") or "-", "status": v.get("status"),
             "fields": ", ".join(v.get("changed_fields") or []) or "-", "summary": v.get("change_summary") or "-"}
            for v in versions if isinstance(v, dict)]
    output.print_table(rows, ["version", "when", "change", "by", "status", "fields", "summary"],
                       title=f"Case history ({len(rows)})")


@cases_app.command("export", epilog=options.examples(
    "testlookup cases export -p Payments --out-file cases.xlsx",
    "testlookup cases export -p Payments --out-file cases.json --format json --status approved",
    "testlookup cases export -p Payments --out-file history.csv --history -o json",
))
def export_cases(
    project: str = typer.Option(..., "--project", "-p", envvar="TESTLOOKUP_PROJECT", help="Project id or name (required)."),
    out_file: Optional[Path] = options.out_file(),
    file_format: str = typer.Option(
        None, "--format", "-f",
        help="xlsx (the page's workbook) | xlsx-v2 | csv | json (lossless: every step's expected result, test data, "
             "parameters; the import reads them back). With --history: csv | xlsx | json. "
             "Default: by the file's extension (.csv, .json), else the workbook.",
    ),
    history: bool = typer.Option(
        False, "--history",
        help="Write every saved version of the selected cases (what changed, who, when) instead of the cases. Needs QA lead.",
    ),
    statuses: list[str] = typer.Option(None, "--status", help="Repeatable lifecycle state (default: every status, deprecated and archived included)."),
    test_types: list[str] = typer.Option(None, "--type", help="Repeatable test type."),
    priorities: list[str] = typer.Option(None, "--priority", help="Repeatable: critical, high, medium, low (or P0-P3)."),
    suite: str = typer.Option(None, "--suite", help=SUITE_HELP),
    search: str = typer.Option(None, "--search", help="As on `cases list`."),
    owner: str = typer.Option(None, "--owner", help="'me' or a user id."),
    automation: str = typer.Option(None, "--automation", metavar="[automated|not_automated]", help="Only cases that are, or are not, automated."),
    requirement: str = typer.Option(None, "--requirement", help="Only cases linked to this requirement key."),
    ai_generated: Optional[bool] = typer.Option(None, AI_GENERATED_FLAGS, help=AI_GENERATED_HELP),
    background: bool = typer.Option(
        False, "--background",
        help="Export through a server job and wait for it: for more than 10,000 cases (50,000 versions with --history). "
             "Formats: xlsx-v2 | csv | json (with --history: csv | xlsx | json). Used by itself when the selection is too large.",
    ),
    timeout: float = typer.Option(
        BACKGROUND_TIMEOUT_SECONDS, "--timeout", help="Seconds to wait for a background export (default 1800).",
    ),
    profile_name: str = options.profile(),
    output_format: str = options.output(file_alias=True),
    as_json: bool = options.json_flag(),
):
    """The project's cases as a file (the page's Export), or their version history. Without --status: every status."""
    out, output_format = options.resolve_out_file(out_file, output_format, as_json)

    async def go():
        fmt = export_format(file_format, out, history=history)
        if background and not history and fmt not in BACKGROUND_CASE_FORMATS:
            raise CLIError(PLAIN_WORKBOOK_TOO_LARGE, EXIT_VALIDATION)
        pid = await release_resolver.resolve_project(project, profile_name=profile_name)
        params = export_params(
            project_id=pid, statuses=statuses, test_types=test_types, priorities=priorities, suite=suite,
            search=search, owner=owner, automation=automation, requirement=requirement, ai_generated=ai_generated,
        )
        if not background:
            path, query = export_request(fmt, params, history=history)
            try:
                return fmt, await client.download(path, params=query, profile_name=profile_name), None
            except CLIError as error:
                if _detail(error).get("code") != "export_too_large":
                    raise
                if history or fmt in BACKGROUND_CASE_FORMATS:      # else background_export refuses the plain workbook
                    output.print_warning("The selection is too large for a direct export: exporting it in the background.")
        written, job = await background_export(
            fmt, params, out, history=history, timeout=timeout, profile_name=profile_name,
        )
        return fmt, written, job

    try:
        fmt, data, job = asyncio.run(go())
    except Exception as e:
        _fail(e)
    what = "test case history" if history else "test cases"
    structured = output_format in options.STRUCTURED
    if job is not None:
        if structured:
            output.print_structured({"file": str(out), "bytes": data, "format": fmt, "job": job}, output_format)
            return
        output.print_success(f"Saved {data} bytes of {what} ({fmt}, {_rows(job)}) to {out}.")
        return
    out.write_bytes(data)
    if not data:
        output.print_warning("The server answered an empty file: the project is not in your scope.")
    if structured:
        output.print_structured({"file": str(out), "bytes": len(data), "format": fmt}, output_format)
        return
    output.print_success(f"Saved {len(data)} bytes of {what} ({fmt}) to {out}.")
