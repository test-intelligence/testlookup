"""Run commands — list, get, timing."""
import asyncio
import sys

import typer
from rich.console import Console

from testlookup_cli import client, options, output, release_resolver, timing_render
from testlookup_cli.errors import EXIT_REGRESSION, EXIT_VALIDATION, exit_code_for

runs_app = typer.Typer(name="runs", help="Inspect test runs")

#: ``runs timing``'s formats (the body is the REST body; there is no CSV here:
#: the per-test file is ``GET /api/v1/runs/{run_id}/timing.csv``).
#: The statuses of a run, as the server stores them.
RUN_STATUSES = ("IN_PROGRESS", "PASSED", "FAILED", "STOPPED")
DEFAULT_SLOWEST = 10
MAX_SLOWEST = 100


@runs_app.command("list", epilog=options.examples(
    "testlookup runs list -p Payments",
    "testlookup runs list -p Payments --status FAILED --days 7 -o json",
))
def list_runs(
    project: str = typer.Option(None, "--project", "-p", envvar="TESTLOOKUP_PROJECT", help="Project id or name"),
    status: str = options.choice_option(None, "--status", "-s", values=RUN_STATUSES, help="Only runs with this status (any letter case)."),
    days: int = typer.Option(
        30, "--days", min=0, max=365, help="Runs from the last N days; 0 = all time (the API's default is 30)",
    ),
    page: int = typer.Option(1, "--page", help="Page number, from 1."),
    size: int = typer.Option(20, "--size", help="Runs per page."),
    profile_name: str = options.profile(),
    output_format: str = options.output(),
    as_json: bool = options.json_flag(),
):
    """List test runs from the last 30 days (--days; 0 = all time)."""
    output_format = options.resolve_output(output_format, as_json)
    # D-121: the window used to be the API's unstated 30 days, with no way to
    # ask for all time; it is sent, and the table title names it.
    params: dict = {"page": page, "size": size, "days": days}
    if status:
        params["status"] = status

    try:
        if project:
            params["project_id"] = asyncio.run(release_resolver.project_id_for(project, profile_name=profile_name))
        data = asyncio.run(client.request("GET", "/api/v1/runs", params=params, profile_name=profile_name))
        items = data.get("items", []) if isinstance(data, dict) else data
        total = data.get("total") if isinstance(data, dict) else None
        window = "all time" if days == 0 else f"last {days} day{'' if days == 1 else 's'}"
        count = f"{total} total, " if isinstance(total, int) else ""
        output.render(
            items, output_format,
            columns=["id", "build_number", "branch", "status", "pass_rate", "total_tests", "failed_tests", "created_at"],
            title=f"Test Runs ({count}{window})",
        )
    except Exception as e:
        output.print_error(str(e))
        raise typer.Exit(exit_code_for(e))


@runs_app.command("get", epilog=options.examples(
    "testlookup runs get <run-id>",
    "testlookup runs get <run-id> -o json",
))
def get_run(
    run_id: str = typer.Argument(..., help="Run ID"),
    profile_name: str = options.profile(),
    output_format: str = options.output(),
    as_json: bool = options.json_flag(),
):
    """Get run details."""
    output_format = options.resolve_output(output_format, as_json)
    try:
        data = asyncio.run(client.request("GET", f"/api/v1/runs/{run_id}", profile_name=profile_name))
        output.render(data, output_format)
    except Exception as e:
        output.print_error(str(e))
        raise typer.Exit(exit_code_for(e))


def timing_params(*, slowest: int, output_format: str) -> dict:
    """The query string. The table draws no timeline, so it asks for one bar
    instead of the default 2,000; ``json`` asks for the route's defaults and
    prints the REST body verbatim."""
    params: dict = {"slowest": slowest}
    if output_format == "table":
        params["timeline_limit"] = 1
    return params


@runs_app.command("timing", epilog=options.examples(
    "testlookup runs timing <run-id>",
    "testlookup runs timing <run-id> --slowest 25 --fail-on-regression",
    "testlookup runs timing <run-id> --json",
))
def run_timing(
    run_id: str = typer.Argument(..., help="Run ID"),
    slowest: int = typer.Option(
        DEFAULT_SLOWEST, "--slowest", "-n", help=f"How many slowest tests to list (1-{MAX_SLOWEST})."
    ),
    fail_on_regression: bool = typer.Option(
        False, "--fail-on-regression",
        help=f"Exit {EXIT_REGRESSION} when the run has duration regressions (a slower test or suite). "
        "For CI: without it slowness never changes the exit code.",
    ),
    output_format: str = options.output(),
    as_json: bool = options.json_flag(),
    profile_name: str = options.profile(),
):
    """How long a run took and where the time went: wall clock, summed test
    time, parallelism, the suites, the slowest tests and the run's duration
    regressions. A figure the test report did not carry is "not reported",
    never 0."""
    output_format = options.resolve_output(output_format, as_json)
    if not 1 <= slowest <= MAX_SLOWEST:
        output.print_error(f"--slowest must be 1-{MAX_SLOWEST}, got {slowest}.")
        raise typer.Exit(EXIT_VALIDATION)
    try:
        body = asyncio.run(client.request(
            "GET", f"/api/v1/runs/{run_id}/timing",
            params=timing_params(slowest=slowest, output_format=output_format),
            profile_name=profile_name,
        ))
    except Exception as e:
        output.print_error(str(e))
        raise typer.Exit(exit_code_for(e))

    if output_format in options.STRUCTURED:
        output.print_structured(body, output_format)
    else:
        # Off a terminal there is no colour to draw; the legacy-Windows
        # renderer (which narrows the width by one) is not wanted, so one body
        # renders the same everywhere (as ``analytics trends`` does).
        console = Console(highlight=False, legacy_windows=None if sys.stdout.isatty() else False)
        console.print(timing_render.run_timing_view(
            body,
            slowest=slowest,
            separator=output._glyph(" · ", " | ", sys.stdout),
            times=output._glyph("×", "x", sys.stdout),
            clean=output.encodable(sys.stdout),
        ))

    if fail_on_regression:
        findings = body.get("duration_findings") if isinstance(body, dict) else None
        if timing_render.has_duration_findings(findings):
            output.print_warning("The run has duration regressions (--fail-on-regression).")
            raise typer.Exit(EXIT_REGRESSION)
        if not isinstance(findings, dict) or findings.get("measured") is False:
            reason = findings.get("reason") if isinstance(findings, dict) else None
            output.print_warning(
                "Duration regressions could not be judged for this run"
                + (f" ({reason})" if reason else "")
                + "; --fail-on-regression does not fail on that."
            )
