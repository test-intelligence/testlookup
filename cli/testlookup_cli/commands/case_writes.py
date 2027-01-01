"""``testlookup cases create|update|import`` — write a project's authored test cases (TM-8 W1).

They call the routes the Test Management page calls, so the same rules hold: a
new case is a draft, an edit names the version it was made on and is refused
(exit 1, with the server's reason) when somebody else changed the case since,
and nothing here reviews, approves or deletes a case.

``--file`` takes one case as JSON, which is what ``cases get -o json`` prints:
read a case, edit the file, pass it to ``update``. The file's ``version`` is
then the version the edit is checked against. Options win over the file.

``update`` reads the case and sends only the fields that differ, so a field the
file merely repeats is not written again. ``import`` checks the whole file
first and imports nothing when a row cannot be saved, unless ``--partial``
says to import the rest. A file too large for a direct import goes through a
server job (``case_import_job``).
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Optional

import typer

from testlookup_cli import client, options, output, release_resolver
from testlookup_cli.commands import case_import_mapping as mappings
from testlookup_cli.commands.case_import_job import DIRECT_MAX_BYTES, TIMEOUT_SECONDS, background_import
from testlookup_cli.commands.cases import _check_format, _detail, _fail, cases_app, resolve_case, short_id
from testlookup_cli.errors import EXIT_VALIDATION, CLIError

CASES = "/api/v1/test-management/cases"
IMPORT = "/api/v1/test-management/cases/import"
#: What the create and update routes take (``backend/tests/regression/test_test_management_clients_wire.py``).
WRITABLE = (
    "title", "description", "objective", "preconditions", "steps", "parameters", "expected_result", "test_data",
    "test_type", "priority", "severity", "feature_area", "suite_name", "tags", "estimated_duration_minutes",
    "is_automated", "automation_status", "assignee_id", "folder_id", "custom_fields", "file_ids",
    "external_ref",
)
#: What ``cases get -o json`` also prints. In a ``--file`` these are left alone; ``version`` is read.
READ_ONLY = (
    "source", "owner", "latest_run_id", "latest_test_case_id", "canonical_test_case_id", "id", "project_id",
    "test_suite_id", "folder_path", "cloned_from_id", "cloned_from_version", "cloned_from_title",
    "custom_field_people", "shared_steps", "files", "status", "version", "allowed_actions",
    "lifecycle_state_changed_at", "approved_at", "approved_by_id", "needs_update_reason", "deprecation_reason",
    "deprecated_at", "deprecated_by_id", "archived_at", "archived_by_id", "ai_generated", "ai_quality_score",
    "ai_review_notes", "author_id", "draft_author", "reviewer_id", "review_required", "pr_review_reason",
    "reason_required_actions", "edited_after_approval", "edited_since_approval_version", "test_fingerprint",
    "last_executed_at", "last_execution_status", "created_at", "updated_at",
)
#: ``--step "Open the cart => It lists two items"``
EXPECTED = "=>"
#: The ``format`` a report has for a Gherkin feature file.
GHERKIN = "gherkin"
#: Folders whose feature files are not the project's own; the server leaves them out of a ``.zip`` too.
NOT_OWN_FOLDERS = ("node_modules", "__MACOSX")
NO_FEATURE_IN_FOLDER = "The folder has no .feature file."
#: = the server's limits for the feature files of one import.
FEATURES_MAX_BYTES = 20 * 1024 * 1024
FEATURES_MAX_FILES = 20_000
FEATURES_TOO_LARGE = "The feature files come to more than 20 MB together. Import them in parts."
FEATURES_TOO_MANY = "There are more than 20,000 feature files. Import them in parts."
#: Rows named on the terminal; ``-o json`` has every row.
MAX_ROWS_SHOWN = 50
#: A longer value is not shown beside the name of its field.
MAX_VALUE_SHOWN = 60
NOT_IMPORTED = ("invalid", "conflict")


def parse_steps(values: Optional[list[str]]) -> Optional[list[dict]]:
    """``--step`` values, in order: the action, then what is expected after ``=>``."""
    if not values:
        return None
    steps = []
    for place, value in enumerate(values, 1):
        action, _, expected = value.partition(EXPECTED)
        step: dict[str, Any] = {"step_number": place, "action": action.strip()}
        if expected.strip():
            step["expected_result"] = expected.strip()
        steps.append(step)
    return steps


def read_case_file(source: str) -> tuple[dict[str, Any], Optional[int]]:
    """(the fields to write, the version the file was read at) from a JSON file, or ``-`` for standard input."""
    where = "standard input" if source == "-" else source
    try:
        text = sys.stdin.read() if source == "-" else Path(source).read_text(encoding="utf-8-sig")
    except OSError as error:
        raise CLIError(f"Cannot read {where}: {error.strerror or error}.", EXIT_VALIDATION) from None
    except UnicodeDecodeError:
        raise CLIError(f"{where} is not UTF-8 text.", EXIT_VALIDATION) from None
    try:
        body = json.loads(text)
    except ValueError as error:
        raise CLIError(f"{where} is not JSON: {error}.", EXIT_VALIDATION) from None
    if not isinstance(body, dict):
        raise CLIError(f"{where} must hold one test case, as `testlookup cases get <case> -o json` prints it.", EXIT_VALIDATION)
    unknown = sorted(set(body) - set(WRITABLE) - set(READ_ONLY) - {"expected_version"})
    if unknown and "id" in body and "version" in body:
        # `cases get` of a newer server: what this CLI does not know is not written back.
        output.print_warning(f"Not sent, because this version of the CLI does not know it: {', '.join(unknown)}.")
    elif unknown:
        raise CLIError(
            f"{where} has fields a test case does not have: {', '.join(unknown)}. It can have: {', '.join(WRITABLE)}.",
            EXIT_VALIDATION,
        )
    version = body.get("expected_version", body.get("version"))
    if version is not None and (isinstance(version, bool) or not isinstance(version, int)):
        raise CLIError(f"The version in {where} is not a number.", EXIT_VALIDATION)
    fields = {name: body[name] for name in WRITABLE if name in body}
    if isinstance(fields.get("steps"), list):
        fields["steps"] = [
            {"step_number": place, **step} if isinstance(step, dict) else step
            for place, step in enumerate(fields["steps"], 1)
        ]
    return fields, version


def _without_nulls(value: Any) -> Any:
    if isinstance(value, dict):
        return {name: _without_nulls(part) for name, part in value.items() if part is not None}
    return [_without_nulls(part) for part in value] if isinstance(value, list) else value


def changed_fields(fields: dict[str, Any], case: dict[str, Any]) -> dict[str, Any]:
    """The fields whose value is not the case's own. A left-out and an empty part of a step read the same."""
    return {
        name: value for name, value in fields.items()
        if _without_nulls(value) != _without_nulls(case.get(name))
    }


def _options(**values: Any) -> dict[str, Any]:
    return {name: value for name, value in values.items() if value is not None}


def _named(case: dict[str, Any]) -> str:
    return f"{short_id(case.get('id'))} \"{case.get('title')}\""


# The options that ``create`` and ``update`` share.
_TITLE = typer.Option(None, "--title", help="3 to 500 characters.")
_STEP = typer.Option(None, "--step", help='Repeatable, in order: "action => expected result" (the expected result may be left out).')
_OBJECTIVE = typer.Option(None, "--objective", help="What the case shows.")
_DESCRIPTION = typer.Option(None, "--description", help="Anything else worth knowing.")
_PRECONDITIONS = typer.Option(None, "--preconditions", help="What must be true before step 1.")
_EXPECTED = typer.Option(None, "--expected-result", help="The outcome of the case as a whole.")
_DATA = typer.Option(None, "--test-data", help="The data to use.")
_TYPE = typer.Option(None, "--type", help="Test type, e.g. functional, regression.")
_PRIORITY = typer.Option(None, "--priority", help="critical, high, medium, low (or P0-P3).")
_SEVERITY = typer.Option(None, "--severity", help="Severity, e.g. critical, major, minor.")
_AREA = typer.Option(None, "--feature-area", help="The part of the product it covers.")
_SUITE = typer.Option(None, "--suite", help="Suite name; the suite is made when the project has none of that name.")
_TAG = typer.Option(None, "--tag", help="Repeatable.")
_MINUTES = typer.Option(None, "--duration", help="Estimated duration in minutes.")
_FILE = typer.Option(None, "--file", "-f", help="One case as JSON, as `cases get -o json` prints it; - reads standard input.")
_FORMAT = options.output()
_JSON = options.json_flag()
_LEGACY_FORMAT = options.format_alias()
_PROFILE = options.profile()


@cases_app.command("create", epilog=options.examples(
    "testlookup cases create -p Payments --title \"Refund a card payment\" --step \"Open the order => The order page shows\" --priority high",
    "testlookup cases create -p Payments --file case.json -o json",
))
def create_case(
    project: str = typer.Option(..., "--project", "-p", envvar="TESTLOOKUP_PROJECT", help="Project id or name (required)."),
    title: str = _TITLE,
    steps: list[str] = _STEP,
    objective: str = _OBJECTIVE,
    description: str = _DESCRIPTION,
    preconditions: str = _PRECONDITIONS,
    expected_result: str = _EXPECTED,
    test_data: str = _DATA,
    test_type: str = _TYPE,
    priority: str = _PRIORITY,
    severity: str = _SEVERITY,
    feature_area: str = _AREA,
    suite: str = _SUITE,
    tags: list[str] = _TAG,
    duration: int = _MINUTES,
    file: str = _FILE,
    output_format: str = _FORMAT,
    as_json: bool = _JSON,
    legacy_format: Optional[str] = _LEGACY_FORMAT,
    profile_name: str = _PROFILE,
):
    """Add a test case to the project's library. It is a draft until a person approves it."""
    output_format = options.resolve_output(output_format, as_json, legacy_format)
    _check_format(output_format)

    async def go() -> dict:
        from_file, _version = read_case_file(file) if file else ({}, None)
        body = {name: value for name, value in from_file.items() if value is not None}
        body |= _options(
            title=title, steps=parse_steps(steps), objective=objective, description=description,
            preconditions=preconditions, expected_result=expected_result, test_data=test_data, test_type=test_type,
            priority=priority, severity=severity, feature_area=feature_area, suite_name=suite, tags=tags or None,
            estimated_duration_minutes=duration,
        )
        if not body.get("title"):
            raise CLIError("A test case needs a title: pass --title, or --file with one.", EXIT_VALIDATION)
        body["project_id"] = await release_resolver.resolve_project(project, profile_name=profile_name)
        return await client.request("POST", CASES, json_body=body, profile_name=profile_name)

    try:
        case = asyncio.run(go())
    except Exception as e:
        _fail(e)
    if output_format != "table":
        output.render(case, output_format)
        return
    output.print_success(f"Created {_named(case)} as a {case.get('status')}. Id: {case.get('id')}")


@cases_app.command("update", epilog=options.examples(
    "testlookup cases update TC-42 -p Payments --priority critical --summary \"Raised after the outage\"",
    "testlookup cases update <case-id> --file case.json --expected-version 3 -o json",
))
def update_case(
    case_id: str = typer.Argument(..., help="Case id, or its TC- short id (needs --project)."),
    project: str = typer.Option(None, "--project", "-p", envvar="TESTLOOKUP_PROJECT", help="Project id or name (needed for a TC- short id)."),
    expected_version: int = typer.Option(
        None, "--expected-version", min=1,
        help="The version your edit is based on; refused when the case is at another one. "
             "Default: the file's version, else the version the case is at now.",
    ),
    summary: str = typer.Option(None, "--summary", help="One line for the case's history: what changed and why."),
    title: str = _TITLE,
    steps: list[str] = typer.Option(None, "--step", help='Repeatable, in order: "action => expected result". Replaces every step.'),
    objective: str = _OBJECTIVE,
    description: str = _DESCRIPTION,
    preconditions: str = _PRECONDITIONS,
    expected_result: str = _EXPECTED,
    test_data: str = _DATA,
    test_type: str = _TYPE,
    priority: str = _PRIORITY,
    severity: str = _SEVERITY,
    feature_area: str = _AREA,
    suite: str = _SUITE,
    tags: list[str] = typer.Option(None, "--tag", help="Repeatable. Replaces every tag."),
    duration: int = _MINUTES,
    file: str = _FILE,
    output_format: str = _FORMAT,
    as_json: bool = _JSON,
    legacy_format: Optional[str] = _LEGACY_FORMAT,
    profile_name: str = _PROFILE,
):
    """Edit a test case. The edit is saved as its next version; the earlier versions stay."""
    output_format = options.resolve_output(output_format, as_json, legacy_format)
    _check_format(output_format)

    async def go() -> tuple[dict, int]:
        fields, file_version = read_case_file(file) if file else ({}, None)
        fields |= _options(
            title=title, steps=parse_steps(steps), objective=objective, description=description,
            preconditions=preconditions, expected_result=expected_result, test_data=test_data, test_type=test_type,
            priority=priority, severity=severity, feature_area=feature_area, suite_name=suite, tags=tags or None,
            estimated_duration_minutes=duration,
        )
        if not fields:
            raise CLIError("Name what to change, for example --priority high, or pass --file.", EXIT_VALIDATION)
        pid = await release_resolver.resolve_project(project, profile_name=profile_name)
        cid = await resolve_case(case_id, project_id=pid, profile_name=profile_name)
        path = f"/api/v1/test-management/cases/{cid}"
        case = await client.request("GET", path, profile_name=profile_name)
        base = expected_version or file_version or case["version"]
        body = changed_fields(fields, case)
        if not body and base == case["version"]:
            return case, base
        # An edit that was made on an older version goes to the server even when nothing differs any more:
        # the refusal says which version the case is at.
        body = (body or fields) | {"expected_version": base} | _options(change_summary=summary)
        try:
            return await client.request("PATCH", path, json_body=body, profile_name=profile_name), base
        except CLIError as error:
            if error.status_code == 409 and base != case["version"]:
                raise CLIError(
                    f"{str(error.args[0]).rstrip('.')}. The case is at version {case['version']}; this edit was made on version {base}.",
                    error.exit_code, error.status_code, request_id=error.request_id,
                ) from error
            raise

    try:
        case, base = asyncio.run(go())
    except Exception as e:
        _fail(e)
    if output_format != "table":
        output.render(case, output_format)
        return
    if case.get("version") == base:
        output.print_success(f"Nothing to change: {_named(case)} already reads like this, at version {base}.")
        return
    output.print_success(f"Saved {_named(case)} as version {case.get('version')}.")


def _where(report: dict, row: dict) -> str:
    """``Row 7``; ``Line 7`` of a Gherkin feature file, whose rows are scenarios; file and line of several of them."""
    if row.get("source_file"):
        return f"{row['source_file']}, line {row['source_line']}" if row.get("source_line") else str(row["source_file"])
    return f"{'Line' if report.get('format') == GHERKIN else 'Row'} {row.get('row')}"


def feature_files_in(folder: Path) -> list[Path]:
    """The folder's own feature files, wherever they are under it.

    Not the ones in ``node_modules`` or in a folder that starts with a dot: those
    folders are not looked into. A link is not followed, to a folder or to a file:
    what is sent is what the folder holds, not what it points at."""
    found = []
    for at, folders, names in os.walk(folder, followlinks=False):
        folders[:] = [name for name in folders if not name.startswith(".") and name not in NOT_OWN_FOLDERS]
        for name in names:
            path = Path(at) / name
            if name.lower().endswith(".feature") and not name.startswith(".") and path.is_file() and not path.is_symlink():
                found.append(path)
    return sorted(found, key=lambda path: path.relative_to(folder).as_posix())


def pack_folder(folder: Path, into: Path) -> Path:
    """The folder's feature files as ``<folder>.zip`` in ``into``, each under its path in the folder: one upload."""
    files = feature_files_in(folder)
    if not files:
        raise CLIError(NO_FEATURE_IN_FOLDER, EXIT_VALIDATION)
    if len(files) > FEATURES_MAX_FILES:
        raise CLIError(FEATURES_TOO_MANY, EXIT_VALIDATION)
    if sum(path.stat().st_size for path in files) > FEATURES_MAX_BYTES:
        raise CLIError(FEATURES_TOO_LARGE, EXIT_VALIDATION)
    archive = into / f"{folder.resolve().name or 'features'}.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as packed:
        for path in files:
            packed.write(path, path.relative_to(folder).as_posix())
    return archive


def _row_count(report: dict, number: int) -> str:
    """``2 rows``; ``2 scenarios`` of one feature file. Of several files a row can be a whole file that was not read."""
    several = any(row.get("source_file") for row in report.get("rows") or [])
    if report.get("format") == GHERKIN and not several:
        return _count(number, "scenario", "scenarios")
    return _count(number, "row", "rows")


def _import_problems(report: dict) -> list[str]:
    """One line per row that was not, or would not be, imported because of what it holds."""
    lines = []
    for row in report.get("rows") or []:
        if row.get("outcome") in NOT_IMPORTED:
            why = " ".join(str(reason) for reason in row.get("reasons") or []) or str(row.get("outcome"))
            title = f" ({row.get('title')})" if row.get("title") else ""
            lines.append(f"{_where(report, row)}{title}: {why}")
    return lines


def _change_text(change: dict) -> str:
    """``Priority: medium -> high``; only the name of a field whose change is more than a short value."""
    label = str(change.get("label") or change.get("field"))
    before, after = change.get("before"), change.get("after")
    if before is None and after is None:
        return label
    sides = [", ".join(map(str, side)) if isinstance(side, list) else "" if side is None else str(side) for side in (before, after)]
    if any(len(side) > MAX_VALUE_SHOWN or "\n" in side for side in sides):
        return label
    return f"{label}: {sides[0] or 'nothing'} -> {sides[1] or 'nothing'}"


def _import_changes(report: dict) -> list[str]:
    """One line for each case the file would change, or would add with a status of its own."""
    lines = []
    for row in report.get("rows") or []:
        if row.get("outcome") == "update":
            what = "; ".join(map(_change_text, row.get("changes") or [])) or ", ".join(row.get("changed_fields") or [])
        elif row.get("outcome") == "create" and row.get("new_status"):
            what = f"added as {row['new_status']}"
        else:
            continue
        lines.append(f"{_where(report, row)} ({row.get('title')}): {what}")
    return lines


def _count(number: Any, one: str, many: str) -> str:
    return f"{int(number or 0):,} {one if number == 1 else many}"


@cases_app.command("import", epilog=options.examples(
    "testlookup cases import cases.csv -p Payments --dry-run",
    "testlookup cases import cases.xlsx -p Payments --map \"Case name=Title\" --map-value \"Priority:Must have=high\"",
    "testlookup cases import cases.csv -p Payments --update --partial -o json",
    "testlookup cases import testrail-export.xml -p Payments --update",
    "testlookup cases import zephyr-scale-export.xml -p Payments --dry-run",
    "testlookup cases import xray-export.xml -p Payments --dry-run",
    "testlookup cases import qtest-export.xlsx -p Payments --update",
))
def import_cases(
    file: Path = typer.Argument(
        ..., exists=True, readable=True,
        help="A .csv, .xlsx or Gherkin .feature file, the .xml export of TestRail, Zephyr Scale or Xray, or the .xlsx export of qTest, "
             "as the page's Import takes it; "
             "or a folder of feature files, or a .zip of them.",
    ),
    project: str = typer.Option(..., "--project", "-p", envvar="TESTLOOKUP_PROJECT", help="Project id or name (required)."),
    update: bool = typer.Option(
        False, "--update",
        help="Also update the case that a row's ID column names, when its Version column is the case's version. "
             "A scenario of a feature file, or a case of a TestRail, Zephyr Scale, Xray or qTest export, updates the case that an earlier "
             "import made of it. "
             "Without it every row is a new case.",
    ),
    apply_status: bool = typer.Option(
        False, "--apply-status",
        help="Also give each case the status in the file's Status column, without a review. Administrators only; "
             "for a move from another tool. The audit trail records it for each case.",
    ),
    columns: Optional[list[str]] = typer.Option(
        None, "--map", metavar="COLUMN=NAME",
        help="Read a column of the file as a TestLookup column: --map \"Case name=Title\". Leave the name empty to leave "
             "the column out. Repeat it for each column.",
    ),
    values: Optional[list[str]] = typer.Option(
        None, "--map-value", metavar="COLUMN:VALUE=VALUE",
        help="Read a priority or a type of the file as one of TestLookup's: --map-value \"Priority:Must have=high\". Repeatable.",
    ),
    mapping: Optional[str] = typer.Option(
        None, "--mapping", help="Start from the import mapping that the project saved under this name. --map and --map-value win over it.",
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Check the file and say what would happen; save nothing."),
    partial: bool = typer.Option(
        False, "--partial", help="Import the rows that can be saved even when others cannot. Default: all or nothing.",
    ),
    background: bool = typer.Option(
        False, "--background",
        help="Import through a server job and wait for it: up to 50,000 rows and 50 MB. "
             "Used by itself for a file above 2,000 rows or 5 MB (feature files: 1 MB).",
    ),
    timeout: float = typer.Option(TIMEOUT_SECONDS, "--timeout", help="Seconds to wait for a background import (default 1800)."),
    output_format: str = _FORMAT,
    as_json: bool = _JSON,
    legacy_format: Optional[str] = _LEGACY_FORMAT,
    profile_name: str = _PROFILE,
):
    """Import test cases from a CSV or Excel file, an export of TestRail, Zephyr Scale, Xray or qTest, or Gherkin feature files (one, a folder or a .zip). New cases are drafts unless --apply-status is given; a row whose case the project already has is skipped."""
    output_format = options.resolve_output(output_format, as_json, legacy_format)
    _check_format(output_format)
    upload = file                                          # a folder is sent as one .zip of its feature files

    async def send(pid: str, read_by: dict[str, str], *, check_only: bool) -> dict:
        report = await client.upload_file(
            IMPORT, upload, read_by, profile_name=profile_name, content_type="application/octet-stream",
            params={"project_id": pid, "dry_run": "true" if check_only else "false", "mode": "upsert" if update else "create",
                    **({"apply_status": "true"} if apply_status else {})},
        )
        return report if isinstance(report, dict) else {}

    async def go() -> dict:
        given = mappings.parse(columns, values)
        pid = await release_resolver.resolve_project(project, profile_name=profile_name)
        read_by = await mappings.form_of(given, mapping, project_id=pid, profile_name=profile_name)
        if not background and upload.stat().st_size <= DIRECT_MAX_BYTES:
            try:
                return await direct(pid, read_by)
            except CLIError as error:
                detail = _detail(error)
                hint = mappings.missing_title(detail) if detail.get("code") == mappings.NO_TITLE else None
                if hint:
                    raise CLIError(f"{error.args[0]} {hint}", error.exit_code, error.status_code, request_id=error.request_id) from error
                if detail.get("code") != "import_too_large":
                    raise
        if not background:
            output.print_warning("The file is too large for a direct import: importing it in the background.")
        return await background_import(
            upload, project_id=pid, mode="upsert" if update else "create", apply_status=apply_status, dry_run=dry_run,
            partial=partial, every_row=output_format != "table", shown=MAX_ROWS_SHOWN + 1, timeout=timeout,
            profile_name=profile_name, fields=read_by,
        )

    async def direct(pid: str, read_by: dict[str, str]) -> dict:
        report = await send(pid, read_by, check_only=True)
        if dry_run or (_import_problems(report) and not partial):
            return report
        return await send(pid, read_by, check_only=False)

    try:
        with tempfile.TemporaryDirectory() as scratch:
            if file.is_dir():
                upload = pack_folder(file, Path(scratch))
            report = asyncio.run(go())
    except Exception as e:
        _fail(e)
    summary, problems = report.get("summary") or {}, _import_problems(report)
    checked = bool(report.get("dry_run"))
    # A background import reads only the rows that are printed; its summary counts them all.
    problem_count = max(len(problems), sum(int(summary.get(one) or 0) for one in NOT_IMPORTED))
    if output_format != "table":
        output.render(report, output_format)
    else:
        for read_as in (mappings.whose_export(report), mappings.read_under_another_name(report), mappings.read_as_another_word(report)):
            if read_as:
                typer.echo(output.encodable(sys.stdout)(read_as))
        if unread := mappings.unread_columns(report):
            output.print_warning(unread)
    for line in problems[:MAX_ROWS_SHOWN]:
        output.print_warning(line)
    if problem_count > MAX_ROWS_SHOWN:
        output.print_warning(f"and {problem_count - MAX_ROWS_SHOWN:,} more rows: -o json lists every one.")
    if output_format == "table" and dry_run:
        changes, clean = _import_changes(report), output.encodable(sys.stdout)
        for line in changes[:MAX_ROWS_SHOWN]:
            typer.echo(clean(line))
        if len(changes) > MAX_ROWS_SHOWN:
            typer.echo(f"and {'' if report.get('background') else f'{len(changes) - MAX_ROWS_SHOWN:,} '}more rows with changes: -o json lists every one.")
    if output_format == "table" and (dry_run or not checked):
        added, edited = (summary.get("create"), summary.get("update")) if checked else (summary.get("created"), summary.get("updated"))
        said = [_count(added, "case", "cases") + (" to add" if checked else " added")]
        if update:
            said += [f"{int(edited or 0):,} {'to update' if checked else 'updated'}", f"{int(summary.get('unchanged') or 0):,} unchanged"]
        if summary.get("duplicate"):
            said.append(f"{int(summary['duplicate']):,} already in the project")
        (output.print_warning if problems else output.print_success)(f"{file.name}: {', '.join(said)}.")
    if problems and not (partial and not checked):
        what = _row_count(report, problem_count)
        output.print_error(
            f"{what} cannot be imported." if dry_run
            else f"Nothing was imported: {what} cannot be saved. Correct the file, or pass --partial to import the rest." if checked
            else f"{what} changed while the file was being imported and {'was' if problem_count == 1 else 'were'} not saved."
        )
        raise typer.Exit(EXIT_VALIDATION)
