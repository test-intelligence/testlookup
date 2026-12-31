"""Search command — global search across entities."""
import asyncio

import typer

from testlookup_cli import client, options, output, release_resolver
from testlookup_cli.errors import exit_code_for

#: The entity types the server searches.
ENTITY_TYPES = ("test_case", "test_run", "suite", "defect", "flaky_test", "release")

search_app = typer.Typer(
    name="search", help="Search across TestLookup", invoke_without_command=True,
    epilog=options.examples(
        "testlookup search \"login timeout\"",
        "testlookup search checkout -p Payments --types test_case,defect -o json",
    ),
)


@search_app.callback(invoke_without_command=True)
def search(
    query: str = typer.Argument(..., help="Search query"),
    entity_types: str = typer.Option(
        None, "--types", help="Comma-separated entity types: " + ", ".join(ENTITY_TYPES) + ". Default: all of them.",
    ),
    project: str = typer.Option(None, "--project", "-p", envvar="TESTLOOKUP_PROJECT", help="Project id or name"),
    page: int = typer.Option(1, "--page", help="Page number, from 1."),
    size: int = typer.Option(20, "--size", help="Results per page."),
    profile_name: str = options.profile(),
    output_format: str = options.output(),
    as_json: bool = options.json_flag(),
):
    """Search tests, runs, suites, defects, and more."""
    output_format = options.resolve_output(output_format, as_json)
    params: dict = {"q": query, "page": page, "size": size}
    if entity_types:
        params["entity_types"] = entity_types

    try:
        if project:
            params["project_id"] = asyncio.run(release_resolver.project_id_for(project, profile_name=profile_name))
        data = asyncio.run(client.request("GET", "/api/v1/search/global", params=params, profile_name=profile_name))
        items = data.get("items", [])
        exact = data.get("counts_are_exact", True)
        if data.get("result_status") == "partial":
            failed = ", ".join(data.get("failed_entity_types", []))
            detail = f" Unavailable sources: {failed}." if failed else ""
            output.print_warning(f"Search totals are lower bounds.{detail}")
        output.render(
            items, output_format,
            columns=["entity_type", "title", "subtitle", "relevance_score", "navigation_url"],
            title=f'Search: "{query}" ({data.get("total", 0)}{"+" if not exact else ""} results)',
        )
    except Exception as e:
        output.print_error(str(e))
        raise typer.Exit(exit_code_for(e))
