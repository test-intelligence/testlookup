"""``testlookup audit verify|verify-export`` — do the audit records still match their signatures (TM-4 A4)?

``verify`` asks the deployment to read its audit records again and compare them
with the signed checkpoints, waits for the answer and prints every stretch that
no longer matches (the check of **Admin > Security & access > Audit dashboard**; administrator only).
``verify-export`` checks a downloaded audit trail on this computer: nothing is
uploaded and no request is made.

Exit codes of both (stable, for a scheduled job):

* ``0`` — everything matches.
* ``1`` — something was changed, removed or added.
* ``2`` — there is no answer: the file cannot be read, the check did not
  finish, or there are no signed checkpoints yet (they are off by default). A
  refused sign-in keeps ``3``, a missing permission ``4`` and a time-out ``6``.
"""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any, NoReturn, Optional

import typer

from testlookup_cli import audit_verify, client, options, output
from testlookup_cli.errors import EXIT_ERROR, EXIT_TIMEOUT, CLIError, exit_code_for

audit_app = typer.Typer(name="audit", help="Check the audit records against their signed checkpoints, or an exported audit trail offline.")

EXIT_MATCHES = 0
EXIT_CHANGED = 1
EXIT_NO_ANSWER = 2

INTEGRITY = "/api/v1/admin/maintenance/audit-integrity"
POLL_SECONDS = 2.0
WAIT_SECONDS = 1800.0
NO_CHECKPOINTS = (
    "there are no signed checkpoints to compare the records with. "
    "Set AUDIT_SEAL_ENABLED=true for the API and the worker, restart both and check again after an hour."
)
#: What each table holds, in words.
TABLE_WORDS = {
    "settings_audit_log": "changes of settings",
    "access_audit_logs": "changes of access",
    "test_case_audit_logs": "changes in test management",
    "identity_events": "sign-ins",
    "test_signatures": "signatures",
}


def _no_answer(message: str) -> NoReturn:
    typer.echo(f"NO ANSWER: {message}", err=True)
    raise typer.Exit(EXIT_NO_ANSWER)


async def _checked(timeout: float, profile_name: Optional[str]) -> dict[str, Any]:
    """Start a check (or join the one at work) and read it until it has an answer."""
    state = await client.request("POST", f"{INTEGRITY}/check", profile_name=profile_name, json_body={})
    until = time.monotonic() + timeout
    while state.get("running"):
        if time.monotonic() >= until:
            raise CLIError(f"The check has not finished after {timeout:g} seconds. It goes on at the server.", EXIT_TIMEOUT)
        await asyncio.sleep(POLL_SECONDS)
        state = await client.request("GET", INTEGRITY, profile_name=profile_name)
    return state


def _table_lines(table: dict[str, Any]) -> list[str]:
    words = TABLE_WORDS.get(table["table"], table["table"])
    covered = f"{table['entries_covered']:,} entries in {table['checkpoints']:,} checkpoints"
    if not table["problem_count"]:
        return [f"OK: {words}: {covered} match, {table['entries_not_yet_covered']:,} newer entries are not covered yet"]
    problems = "1 problem" if table["problem_count"] == 1 else f"{table['problem_count']:,} problems"
    lines = [f"CHANGED: {words}: {problems} in {covered}"]
    for item in table["problems"]:
        lines.append(f"  {item.get('from') or 'the start'} to {item.get('to') or '?'} (checkpoint {item['seq']}): {item['message']}")
    if table["problem_count"] > len(table["problems"]):
        lines.append(f"  and {table['problem_count'] - len(table['problems']):,} more")
    return lines


@audit_app.command("verify", epilog=options.examples(
    "testlookup audit verify",
    "testlookup audit verify --timeout 600 --json",
))
def verify(
    timeout: float = typer.Option(WAIT_SECONDS, "--timeout", help="Seconds to wait for the answer (default 1800)."),
    output_format: str = options.output(),
    as_json: bool = options.json_flag(),
    profile_name: str = options.profile(),
) -> None:
    """Compare the deployment's audit records with their signed checkpoints. Administrator only."""
    output_format = options.resolve_output(output_format, as_json)
    try:
        state = asyncio.run(_checked(timeout, profile_name))
    except Exception as e:  # noqa: BLE001 - every failure is a sentence and an exit code
        output.print_error(str(e))
        code = exit_code_for(e)
        # 1 means "changed" here, never "something else went wrong".
        raise typer.Exit(EXIT_NO_ANSWER if code == EXIT_ERROR else code)
    found = state.get("last")
    if state.get("error") or not found:
        _no_answer(state.get("error") or "the check has not run")
    if found["intact"] and not any(table["checkpoints"] for table in found["tables"]):
        _no_answer(NO_CHECKPOINTS)
    if output_format == "json":
        typer.echo(json.dumps(found, indent=2))
    elif output_format == "yaml":
        output.print_yaml(found)
    else:
        for table in found["tables"]:
            for line in _table_lines(table):
                typer.echo(line)
    raise typer.Exit(EXIT_MATCHES if found["intact"] else EXIT_CHANGED)


@audit_app.command("verify-export", epilog=options.examples(
    "testlookup audit verify-export audit-export.json",
    "testlookup audit verify-export audit-export.json --public-key public-key.pem --json",
))
def verify_export(
    file: Path = typer.Argument(..., help="The JSON file from Test Management > Audit > Export."),
    public_key: Optional[Path] = typer.Option(
        None, "--public-key", help="The deployment's Ed25519 public key (PEM), the one that verifies its compliance packs.",
    ),
    output_format: str = options.output(),
    as_json: bool = options.json_flag(),
) -> None:
    """Check an exported audit trail on this computer. With --public-key, also who wrote it."""
    output_format = options.resolve_output(output_format, as_json)
    try:
        data = file.read_bytes()
        pem = public_key.read_text(encoding="ascii") if public_key is not None else None
        result = audit_verify.verify_export(data, public_key_pem=pem)
    except OSError as exc:
        _no_answer(f"could not read {exc.filename or file}: {exc.strerror or exc}")
    except (audit_verify.NotAnAuditExport, audit_verify.PublicKeyError, UnicodeDecodeError) as exc:
        _no_answer(str(exc))

    problems: list[str] = []
    signature = result["signature"]
    if not result["entries_match"]:
        problems.append(f"the export had {result['entries_listed']:,} entries and the file holds {result['entries']:,}"
                        if isinstance(result["entries_listed"], int) and result["entries"] != result["entries_listed"]
                        else "an entry was changed after the export")
    if signature == "invalid":
        problems.append("the signature does not match the file")
    elif signature == "unknown_key":
        problems.append(f"the file is signed with key {result['signing_key_id']}, not with --public-key")
    elif signature == "unsigned" and pem is not None:
        problems.append("the file carries no signature to check against --public-key")
    if output_format == "json":
        typer.echo(json.dumps({**result, "verified": not problems}, indent=2))
    elif output_format == "yaml":
        output.print_yaml({**result, "verified": not problems})
    elif problems:
        for problem in problems:
            typer.echo(f"CHANGED: {problem}")
    else:
        said = {
            "valid": f"signature valid (key {result['signing_key_id']})",
            "not_checked": "signature not checked (no --public-key)",
            "unsigned": "the file is not signed, so it proves only that it is complete",
        }[signature]
        typer.echo(f"OK: {result['entries']:,} entries match; {said}")
    raise typer.Exit(EXIT_CHANGED if problems else EXIT_MATCHES)
