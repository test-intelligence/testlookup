"""Deep analysis commands — start, status, clusters, findings."""
import asyncio

import typer

from testlookup_cli import client, options, output
from testlookup_cli.errors import exit_code_for

deep_app = typer.Typer(
    name="deep",
    help="The deep analysis of a run: failure clusters and findings (for the Investigator agent, see `investigations`)",
)


@deep_app.command("start", epilog=options.examples(
    "testlookup deep start <run-id>",
    "testlookup deep start <run-id> -o json",
))
def start(
    run_id: str = typer.Argument(..., help="Run ID"),
    profile_name: str = options.profile(),
    output_format: str = options.output(),
    as_json: bool = options.json_flag(),
):
    """Queue the deep analysis of a run. Read it with `deep status`, `deep clusters` and `deep findings`."""
    output_format = options.resolve_output(output_format, as_json)
    try:
        data = asyncio.run(client.request("POST", f"/api/v1/deep-investigate/{run_id}", json_body={"mode": "deep"}, profile_name=profile_name))
        if output_format in options.STRUCTURED:
            output.print_structured(data, output_format)
            return
        output.print_success(f"Deep analysis queued: {data.get('message', 'OK')}")
        if data.get("task_id"):
            output.console.print(f"  Task ID: {output.safe(data['task_id'])}")
    except Exception as e:
        output.print_error(str(e))
        raise typer.Exit(exit_code_for(e))


@deep_app.command("status", epilog=options.examples(
    "testlookup deep status <run-id>",
    "testlookup deep status <run-id> -o json",
))
def status(
    run_id: str = typer.Argument(..., help="Run ID"),
    profile_name: str = options.profile(),
    output_format: str = options.output(),
    as_json: bool = options.json_flag(),
):
    """Check deep analysis pipeline status."""
    output_format = options.resolve_output(output_format, as_json)
    try:
        data = asyncio.run(client.request("GET", f"/api/v1/agents/runs/{run_id}/pipeline-status", params={"workflow_type": "deep"}, profile_name=profile_name))
        output.render(data, output_format)
    except Exception as e:
        output.print_error(str(e))
        raise typer.Exit(exit_code_for(e))


@deep_app.command("clusters", epilog=options.examples(
    "testlookup deep clusters <run-id>",
    "testlookup deep clusters <run-id> --json",
))
def clusters(
    run_id: str = typer.Argument(..., help="Run ID"),
    profile_name: str = options.profile(),
    output_format: str = options.output(),
    as_json: bool = options.json_flag(),
):
    """List failure clusters from deep analysis."""
    output_format = options.resolve_output(output_format, as_json)
    try:
        data = asyncio.run(client.request("GET", f"/api/v1/deep-investigate/{run_id}/clusters", profile_name=profile_name))
        items = data if isinstance(data, list) else data.get("items", [])
        output.render(items, output_format, columns=["cluster_id", "label", "size", "representative_error"], title="Failure Clusters")
    except Exception as e:
        output.print_error(str(e))
        raise typer.Exit(exit_code_for(e))


@deep_app.command("findings", epilog=options.examples(
    "testlookup deep findings <run-id>",
    "testlookup deep findings <run-id> -o yaml",
))
def findings(
    run_id: str = typer.Argument(..., help="Run ID"),
    profile_name: str = options.profile(),
    output_format: str = options.output(),
    as_json: bool = options.json_flag(),
):
    """List the findings of the deep analysis."""
    output_format = options.resolve_output(output_format, as_json)
    try:
        data = asyncio.run(client.request("GET", f"/api/v1/deep-investigate/{run_id}/findings", profile_name=profile_name))
        items = data if isinstance(data, list) else data.get("items", [])
        output.render(items, output_format, columns=["cluster_id", "failure_category", "severity", "root_cause_summary"], title="Deep Findings")
    except Exception as e:
        output.print_error(str(e))
        raise typer.Exit(exit_code_for(e))
