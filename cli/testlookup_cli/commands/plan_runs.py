"""``testlookup plans run create`` and ``testlookup results record`` — run a test plan from a script (TM-8 W1).

``plans run create`` starts a run with every case of the plan, each at the
version the plan names (else its current one). ``results record`` records what
one case of a run did. Both call the routes the Test plans tab calls. Neither
closes or reopens a run: a person does that on the page.

An API key with the scope ``testplan:execute`` can do exactly these two things
(with ``project:read`` to look up names); it cannot edit a plan or a case.
"""
from __future__ import annotations

import asyncio
from typing import Any, Optional

import typer

from testlookup_cli import client, options, output, release_resolver
from testlookup_cli.commands.cases import SHORT_ID, _check_format, _fail, short_id
from testlookup_cli.commands.plans import plans_app, resolve_plan
from testlookup_cli.errors import EXIT_VALIDATION, CLIError

run_app = typer.Typer(name="run", help="Runs of a test plan.")
plans_app.add_typer(run_app, name="run")
results_app = typer.Typer(name="results", help="Results of a test plan run.")

ENVIRONMENTS = "/api/v1/test-management/environments"
#: The items route's largest page.
MAX_SIZE = 200
MAX_PAGES = 50


async def resolve_environments(
    values: Optional[list[str]], *, project_id: Optional[str], plan_id: str, profile_name: Optional[str],
) -> list[str]:
    """Environment ids from ids or exact names of the plan's project; one list request however many names."""
    if not values:
        return []
    if all(release_resolver.is_uuid(value) for value in values):
        return list(values)
    if not project_id:
        plan = await client.request("GET", f"/api/v1/test-management/plans/{plan_id}", profile_name=profile_name)
        project_id = str(plan["project_id"])
    body = await client.request("GET", ENVIRONMENTS, params={"project_id": project_id}, profile_name=profile_name)
    known = {str(e.get("name")).strip().casefold(): str(e["id"]) for e in body.get("items") or []}
    names = ", ".join(sorted(str(e.get("name")) for e in body.get("items") or [])) or "none"
    found = []
    for value in values:
        match = value if release_resolver.is_uuid(value) else known.get(value.strip().casefold())
        if match is None:
            raise CLIError(f"No environment named '{value}' in this project. It has: {names}.", EXIT_VALIDATION)
        found.append(match)
    return found


@run_app.command("create", epilog=options.examples(
    "testlookup plans run create \"Regression 2026.10\" -p Payments --build 512",
    "testlookup plans run create <plan-id> --environment staging --environment prod -o json",
))
def create_run(
    plan: str = typer.Argument(..., help="Plan id, or its exact name (needs --project)."),
    project: str = typer.Option(None, "--project", "-p", envvar="TESTLOOKUP_PROJECT", help="Project id or name (needed for a plan name)."),
    name: str = typer.Option(None, "--name", help='Default: "Run 3", from its number.'),
    build: str = typer.Option(None, "--build", help="The build that is tested."),
    release: str = typer.Option(None, "--release", help="Release id, name or version."),
    environments: list[str] = typer.Option(
        None, "--environment", "-e", help="Environment id or name. Repeatable: one run is started for each.",
    ),
    output_format: str = options.output(),
    as_json: bool = options.json_flag(),
    legacy_format: Optional[str] = options.format_alias(),
    profile_name: str = options.profile(),
):
    """Start a run of a test plan. The plan then shows this run; the runs before it stay."""
    output_format = options.resolve_output(output_format, as_json, legacy_format)
    _check_format(output_format)

    async def go() -> dict:
        pid = await release_resolver.resolve_project(project, profile_name=profile_name)
        plan_id = await resolve_plan(plan, project_id=pid, profile_name=profile_name)
        body: dict[str, Any] = {name: value for name, value in (("name", run_name), ("build", build)) if value}
        if release:
            body["release_id"] = await release_resolver.resolve_release(release, project_id=pid, profile_name=profile_name)
        wanted = await resolve_environments(environments, project_id=pid, plan_id=plan_id, profile_name=profile_name)
        if wanted:
            body["environment_ids"] = wanted
        return await client.request(
            "POST", f"/api/v1/test-management/plans/{plan_id}/runs", json_body=body, profile_name=profile_name,
        )

    run_name = name
    try:
        run = asyncio.run(go())
    except Exception as e:
        _fail(e)
    if output_format != "table":
        output.render(run, output_format)
        return
    total = (run.get("counts") or {}).get("total")
    cases = f"{total} test {'case' if total == 1 else 'cases'}"
    started = [str(one) for one in run.get("started") or [run.get("id")]]
    if len(started) == 1:
        output.print_success(f"Started {run.get('name')} of {run.get('plan_name')} with {cases}. Run id: {started[0]}")
        return
    output.print_success(f"Started {len(started)} runs of {run.get('plan_name')}, each with {cases}. Run ids:")
    for one in started:
        typer.echo(one)


def parse_step_results(values: Optional[list[str]]) -> list[dict]:
    """``--step`` values: ``2:failed`` or ``2:failed:The button was missing``."""
    steps = []
    for value in values or []:
        number, _, rest = value.partition(":")
        status, _, note = rest.partition(":")
        if not number.strip().isdecimal() or not status.strip():
            raise CLIError(
                f"'{value}' is not a step result. Write the step's number and its result, for example "
                '--step 2:failed or --step "2:failed:The button was missing".', EXIT_VALIDATION,
            )
        step: dict[str, Any] = {"step_number": int(number), "status": status.strip().lower()}
        if note.strip():
            step["note"] = note.strip()
        steps.append(step)
    return steps


async def _newest_run(plan: str, *, project_id: Optional[str], profile_name: Optional[str]) -> str:
    plan_id = await resolve_plan(plan, project_id=project_id, profile_name=profile_name)
    body = await client.request(
        "GET", f"/api/v1/test-management/plans/{plan_id}/runs", params={"page": 1, "size": 1}, profile_name=profile_name,
    )
    runs = body.get("items") or []
    if not runs:
        raise CLIError("This test plan was never run. Start a run with `testlookup plans run create`.", EXIT_VALIDATION)
    return str(runs[0]["id"])


async def find_item(run_id: str, case: str, *, profile_name: Optional[str]) -> dict:
    """The one test case of the run that ``case`` names, by its id or its ``TC-`` short id."""
    wanted = case.strip().lower()
    whole = release_resolver.is_uuid(wanted)
    prefix = wanted.removeprefix(SHORT_ID.lower())
    if not whole and (prefix == wanted or not prefix):
        raise CLIError(
            f"'{case}' is not a case id: pass the case's id, or its {SHORT_ID} short id as the UI shows it.", EXIT_VALIDATION,
        )
    hits, page = [], 1
    while True:
        body = await client.request(
            "GET", f"/api/v1/test-management/plan-runs/{run_id}/items", params={"page": page, "size": MAX_SIZE},
            profile_name=profile_name,
        )
        for item in body.get("items") or []:
            if str(item.get("test_case_id")).lower().startswith(prefix):
                hits.append(item)
        if (whole and hits) or page >= int(body.get("pages") or 0) or page >= MAX_PAGES:
            break
        page += 1
    if len(hits) == 1:
        return hits[0]
    if hits:
        lines = "\n".join(f"  - {i.get('case_title')} {i.get('test_case_id')}" for i in hits)
        raise CLIError(f"{len(hits)} cases of this run start with {case.upper()}. Pass the full id:\n{lines}", EXIT_VALIDATION)
    raise CLIError(f"{case} is not in this run. A case that was added to the plan later is in its next run.", EXIT_VALIDATION)


@results_app.command("record", epilog=options.examples(
    "testlookup results record --run <run-id> --case TC-42 --status passed",
    "testlookup results record --plan \"Regression 2026.10\" -p Payments --case TC-42 --step \"2:failed:Total is wrong\" --duration 5",
))
def record_result(
    case: str = typer.Option(..., "--case", "-c", help="The test case: its id, or its TC- short id."),
    run: str = typer.Option(None, "--run", help="The run's id, as `plans run create` prints it."),
    plan: str = typer.Option(None, "--plan", help="Instead of --run: a plan's id or name, for its newest run."),
    project: str = typer.Option(None, "--project", "-p", envvar="TESTLOOKUP_PROJECT", help="Project id or name (needed for a plan name)."),
    status: str = typer.Option(
        None, "--status", "-s", metavar="[passed|failed|blocked|skipped]", help="The result. May be left out when --step says it.",
    ),
    notes: str = typer.Option(None, "--notes", help="What was seen."),
    duration: int = typer.Option(None, "--duration", min=0, help="Minutes it took."),
    steps: list[str] = typer.Option(None, "--step", help='Repeatable: "2:failed" or "2:failed:What was seen".'),
    output_format: str = options.output(),
    as_json: bool = options.json_flag(),
    legacy_format: Optional[str] = options.format_alias(),
    profile_name: str = options.profile(),
):
    """Record a result for one test case of a run. Results recorded before it stay.

    The exit code says whether the result was saved, not whether the test passed."""
    output_format = options.resolve_output(output_format, as_json, legacy_format)
    _check_format(output_format)

    async def go() -> tuple[dict, dict]:
        if bool(run) == bool(plan):
            raise CLIError("Pass --run with a run's id, or --plan for the plan's newest run.", EXIT_VALIDATION)
        body: dict[str, Any] = {"steps": parse_step_results(steps)} if steps else {}
        for field, value in (("status", status and status.strip().lower()), ("notes", notes), ("duration_minutes", duration)):
            if value is not None:
                body[field] = value
        if run and not release_resolver.is_uuid(run):
            raise CLIError(f"'{run}' is not a run id. For the newest run of a plan pass --plan.", EXIT_VALIDATION)
        pid = await release_resolver.resolve_project(project, profile_name=profile_name)
        run_id = run or await _newest_run(plan, project_id=pid, profile_name=profile_name)
        item = await find_item(run_id, case, profile_name=profile_name)
        item_id = item["id"]
        saved = await client.request(
            "POST", f"/api/v1/test-management/plan-runs/{run_id}/items/{item_id}/results", json_body=body,
            profile_name=profile_name,
        )
        return item, saved

    try:
        item, saved = asyncio.run(go())
    except Exception as e:
        _fail(e)
    if output_format != "table":
        output.render(saved, output_format)
        return
    said = saved if isinstance(saved, dict) else {}
    output.print_success(
        f"Recorded {said.get('status')} for {short_id(item.get('test_case_id'))} \"{item.get('case_title')}\"."
    )
