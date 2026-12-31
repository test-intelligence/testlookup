"""``testlookup plans list|export`` — a project's test plans and a plan's results as data (TM-2 E3).

``list`` reads ``GET /api/v1/test-management/plans`` (the Plans tab's list). ``export`` writes one row
per plan item (case, version run, result, tester, date, notes, duration) from
``GET /api/v1/test-management/plans/{plan_id}/export/xlsx`` or ``…/csv``: the plan as data, where the
page's Word and PDF exports are the plan as a document.

A plan is named by its id, or (with ``--project``) by its exact name; a name that matches no plan or
several is refused with the candidates (exit 2), never guessed.

``plans run create`` is in ``plan_runs.py``.
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Optional

import typer

from testlookup_cli import client, options, output, release_resolver
from testlookup_cli.errors import EXIT_VALIDATION, CLIError, exit_code_for

plans_app = typer.Typer(name="plans", help="A project's test plans (Test Management).")

PLANS = "/api/v1/test-management/plans"
#: The list route's largest page (``size`` 1-100).
MAX_SIZE = 100
#: A name lookup stops after this many pages (2,000 plans), and says so.
MAX_PAGES = 20
FORMATS = ("table", "json", "yaml")
EXPORT_FORMATS = ("xlsx", "csv")
COLUMNS = ["id", "name", "status", "cases", "executed", "passed", "failed", "blocked"]


def _fail(e: Exception) -> None:
    output.print_error(str(e))
    raise typer.Exit(exit_code_for(e))


def export_format(value: Optional[str], out: Path) -> str:
    """``--format``, else ``csv`` for a ``.csv`` file and the workbook otherwise."""
    if value is None:
        return "csv" if out.suffix.lower() == ".csv" else "xlsx"
    fmt = value.strip().lower()
    if fmt not in EXPORT_FORMATS:
        raise CLIError(f"Unknown export format '{value}'. Use one of: {', '.join(EXPORT_FORMATS)}.", EXIT_VALIDATION)
    return fmt


async def _plans(project_id: str, *, status: Optional[str], profile_name: Optional[str]) -> tuple[list[dict], int, bool]:
    """Every plan of the project, newest first: (plans, the server's total, stopped at the page cap)."""
    items: list[dict] = []
    page, total = 1, 0
    while True:
        params: dict[str, Any] = {"project_id": project_id, "page": page, "size": MAX_SIZE}
        if status:
            params["status"] = status
        body = await client.request("GET", PLANS, params=params, profile_name=profile_name)
        body = body if isinstance(body, dict) else {}
        items += [p for p in body.get("items") or [] if isinstance(p, dict)]
        total = int(body.get("total") or 0)
        if page >= int(body.get("pages") or 0):
            return items, total, False
        if page >= MAX_PAGES:
            return items, total, True
        page += 1


async def resolve_plan(value: str, *, project_id: Optional[str], profile_name: Optional[str]) -> str:
    """A plan id from its id, or from its exact (case-insensitive) name in ``--project``."""
    value = (value or "").strip()
    if release_resolver.is_uuid(value):
        return value
    if not project_id:
        raise CLIError(
            f"'{value}' is not a plan id. Pass the plan's id, or its name with --project.", EXIT_VALIDATION,
        )
    plans, _total, stopped = await _plans(project_id, status=None, profile_name=profile_name)
    hits = [p for p in plans if str(p.get("name") or "").strip().casefold() == value.casefold()]
    if len(hits) == 1:
        return str(hits[0]["id"])
    if hits:
        lines = "\n".join(f"  - {p.get('name')} ({p.get('status')}) {p.get('id')}" for p in hits)
        raise CLIError(f"{len(hits)} plans are called '{value}'. Pass the id:\n{lines}", EXIT_VALIDATION)
    more = f" Only the newest {len(plans)} plans were searched: pass the plan's id." if stopped else ""
    raise CLIError(f"No plan named '{value}' in this project.{more}", EXIT_VALIDATION)


@plans_app.command("list", epilog=options.examples(
    "testlookup plans list -p Payments",
    "testlookup plans list -p Payments --status active -o json",
))
def list_plans(
    project: str = typer.Option(..., "--project", "-p", envvar="TESTLOOKUP_PROJECT", help="Project id or name (required)."),
    status: str = typer.Option(None, "--status", help="Only plans in this status (the server lists the valid ones)."),
    output_format: str = options.output(),
    as_json: bool = options.json_flag(),
    legacy_format: Optional[str] = options.format_alias(),
    profile_name: str = options.profile(),
):
    """The project's test plans, newest first, with their result counts."""
    output_format = options.resolve_output(output_format, as_json, legacy_format)
    if output_format not in FORMATS:
        output.print_error(f"Unknown format '{output_format}'. Use one of: {', '.join(FORMATS)}.")
        raise typer.Exit(EXIT_VALIDATION)

    async def go():
        pid = await release_resolver.resolve_project(project, profile_name=profile_name)
        return await _plans(pid, status=status, profile_name=profile_name)

    try:
        plans, total, stopped = asyncio.run(go())
    except Exception as e:
        _fail(e)
    if output_format != "table":
        output.render({"items": plans, "total": total, "stopped": stopped}, output_format)
        return
    rows = [{"id": p.get("id"), "name": p.get("name"), "status": p.get("status"),
             "cases": p.get("total_cases"), "executed": p.get("executed_cases"), "passed": p.get("passed_cases"),
             "failed": p.get("failed_cases"), "blocked": p.get("blocked_cases")} for p in plans]
    output.print_table(rows, COLUMNS, title=f"Test plans ({len(rows)} of {total})")
    if stopped:
        output.print_warning(f"{len(rows)} shown of {total}: the list stops at {MAX_PAGES} pages. Narrow it with --status.")


@plans_app.command("export", epilog=options.examples(
    "testlookup plans export \"Regression 2026.10\" -p Payments --out-file plan.xlsx",
    "testlookup plans export <plan-id> --out-file plan.csv --format csv -o json",
))
def export_plan(
    plan: str = typer.Argument(..., help="Plan id, or its exact name (needs --project)."),
    out_file: Optional[Path] = options.out_file(),
    project: str = typer.Option(None, "--project", "-p", envvar="TESTLOOKUP_PROJECT", help="Project id or name (needed for a plan name)."),
    file_format: str = typer.Option(
        None, "--format", "-f", metavar=options.metavar(EXPORT_FORMATS),
        help="The format of the file. Default: csv for a .csv file, else the workbook.",
    ),
    profile_name: str = options.profile(),
    output_format: str = options.output(file_alias=True),
    as_json: bool = options.json_flag(),
):
    """A plan's results as data: one row per item with the case, the version run, the result, the tester,
    the date, the notes and the duration."""
    out, output_format = options.resolve_out_file(out_file, output_format, as_json)

    async def go():
        fmt = export_format(file_format, out)
        pid = await release_resolver.resolve_project(project, profile_name=profile_name)
        plan_id = await resolve_plan(plan, project_id=pid, profile_name=profile_name)
        return fmt, await client.download(f"{PLANS}/{plan_id}/export/{fmt}", profile_name=profile_name)

    try:
        fmt, data = asyncio.run(go())
    except Exception as e:
        _fail(e)
    out.write_bytes(data)
    if output_format in options.STRUCTURED:
        output.print_structured({"file": str(out), "bytes": len(data), "format": fmt}, output_format)
        return
    output.print_success(f"Saved {len(data)} bytes of plan results ({fmt}) to {out}.")
