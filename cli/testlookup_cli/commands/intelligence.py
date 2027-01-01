"""Intelligence commands — show, refresh, history (= ``testlookup ai-history``)."""
import asyncio
import functools

import typer

from testlookup_cli import client, options, output
from testlookup_cli.commands.ai_history import AI_HISTORY_EXAMPLES, ai_history
from testlookup_cli.errors import exit_code_for

intelligence_app = typer.Typer(name="intelligence", help="Run intelligence and AI analysis")


@intelligence_app.command("show", epilog=options.examples(
    "testlookup intelligence show <run-id>",
    "testlookup intelligence show <run-id> -o json",
))
def show(
    run_id: str = typer.Argument(..., help="Run ID"),
    profile_name: str = options.profile(),
    output_format: str = options.output(),
    as_json: bool = options.json_flag(),
):
    """Show run intelligence summary."""
    output_format = options.resolve_output(output_format, as_json)
    try:
        data = asyncio.run(client.request("GET", f"/api/v1/runs/{run_id}/intelligence", profile_name=profile_name))
        if output_format in options.STRUCTURED:
            output.print_structured(data, output_format)
        else:
            run = data.get("run", {})
            # Every value below comes from the server (the summary from an AI
            # model fed with ingested text): output.safe() prints it as text.
            safe = output.safe
            output.console.print(f"\n[bold]Run Intelligence — Build {safe(run.get('build_number', '?'))}[/]")
            output.console.print(f"  Status: {safe(run.get('status', '?'))}  |  Pass Rate: {run.get('pass_rate', 0):.1f}%  |  Failed: {safe(run.get('failed_tests', 0))}")

            decision = data.get("release_decision")
            if decision:
                output.console.print(f"  Release: [bold]{safe(decision.get('recommendation', '?'))}[/]  (risk: {safe(decision.get('risk_score', '?'))}/100)")

            summary = data.get("structured_summary", {})
            if summary and summary.get("executive_summary"):
                output.console.print(f"\n[dim]Executive Summary:[/]\n  {safe(str(summary['executive_summary'])[:300])}")

            deep = data.get("deep_pipeline_status", {})
            if deep and deep.get("status") != "never_run":
                output.console.print(f"\n  Deep Analysis: {safe(deep.get('status', '?'))} ({safe(deep.get('completed_at', 'in progress'))})")

            output.console.print()
        # E8.4: review state + AI disclaimer on stderr, so --output json stays pipeable.
        output.print_review_notice(data)
    except Exception as e:
        output.print_error(str(e))
        raise typer.Exit(exit_code_for(e))


@intelligence_app.command("refresh", epilog=options.examples(
    "testlookup intelligence refresh <run-id>",
    "testlookup intelligence refresh <run-id> -o json",
))
def refresh(
    run_id: str = typer.Argument(..., help="Run ID"),
    profile_name: str = options.profile(),
    output_format: str = options.output(),
    as_json: bool = options.json_flag(),
):
    """Force refresh the intelligence snapshot."""
    output_format = options.resolve_output(output_format, as_json)
    try:
        data = asyncio.run(client.request("POST", f"/api/v1/runs/{run_id}/intelligence/refresh", profile_name=profile_name))
        if output_format in options.STRUCTURED:
            # The server's answer when it sent one, else the fact itself: always one document.
            output.print_structured(data if data else {"run_id": run_id, "refreshed": True}, output_format)
            return
        output.print_success(f"Intelligence refreshed for run {run_id}")
    except Exception as e:
        output.print_error(str(e))
        raise typer.Exit(exit_code_for(e))


# AIH-07: ``testlookup intelligence history <run>`` is ``testlookup ai-history``. One name is
# shown (issue 991): this one still works, is left out of help, and says on stderr which name help shows
# (stdout stays what ``ai-history`` prints).
@functools.wraps(ai_history)
def _history_alias(*args, **kwargs):
    options.note("`intelligence history` is another name of `ai-history`: use `testlookup ai-history`.")
    return ai_history(*args, **kwargs)


intelligence_app.command("history", hidden=True, epilog=AI_HISTORY_EXAMPLES)(_history_alias)
