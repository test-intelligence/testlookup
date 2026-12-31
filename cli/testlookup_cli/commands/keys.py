"""API key commands — create, list, revoke."""
import asyncio

import typer

from testlookup_cli import client, options, output
from testlookup_cli.errors import exit_code_for

keys_app = typer.Typer(name="keys", help="Manage API keys")


@keys_app.command("create", epilog=options.examples(
    "testlookup keys create --name ci-upload",
    "testlookup keys create --name ci-upload -o json",
))
def create(
    name: str = typer.Option(..., "--name", "-n", help="Key name/description"),
    profile_name: str = options.profile(),
    output_format: str = options.output(),
    as_json: bool = options.json_flag(),
):
    """Create a new personal API key. The key is shown once: save it when it is printed."""
    output_format = options.resolve_output(output_format, as_json)
    try:
        data = asyncio.run(client.request("POST", "/api/v1/keys", json_body={"name": name}, profile_name=profile_name))
        if output_format in options.STRUCTURED:
            output.print_structured(data, output_format)
        else:
            output.print_success("API key created")
            output.console.print(f"\n  [bold yellow]Raw Key (shown once):[/] {output.safe(data.get('raw_key', '???'))}")
            output.console.print(f"  Key Hint: {output.safe(data.get('key_hint', '???'))}")
            output.console.print(f"  ID: {output.safe(data.get('id', '???'))}\n")
            output.print_warning("Save this key now — it cannot be retrieved again.")
    except Exception as e:
        output.print_error(str(e))
        raise typer.Exit(exit_code_for(e))


@keys_app.command("list", epilog=options.examples(
    "testlookup keys list",
    "testlookup keys list -o json",
))
def list_keys(
    profile_name: str = options.profile(),
    output_format: str = options.output(),
    as_json: bool = options.json_flag(),
):
    """List your API keys."""
    output_format = options.resolve_output(output_format, as_json)
    try:
        data = asyncio.run(client.request("GET", "/api/v1/keys", profile_name=profile_name))
        items = data if isinstance(data, list) else data.get("items", [])
        output.render(items, output_format, columns=["id", "key_hint", "name", "is_active", "created_at", "expires_at"], title="API Keys")
    except Exception as e:
        output.print_error(str(e))
        raise typer.Exit(exit_code_for(e))


@keys_app.command("revoke", epilog=options.examples(
    "testlookup keys revoke <key-id>",
    "testlookup keys revoke <key-id> --yes -o json",
))
def revoke(
    key_id: str = typer.Argument(..., help="Key ID to revoke"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation"),
    profile_name: str = options.profile(),
    output_format: str = options.output(),
    as_json: bool = options.json_flag(),
):
    """Revoke an API key."""
    output_format = options.resolve_output(output_format, as_json)
    if not yes:
        confirm = typer.confirm(f"Revoke API key {key_id}?")
        if not confirm:
            raise typer.Abort()
    try:
        asyncio.run(client.request("DELETE", f"/api/v1/keys/{key_id}", profile_name=profile_name))
        if output_format in options.STRUCTURED:
            output.print_structured({"id": key_id, "revoked": True}, output_format)
            return
        output.print_success(f"API key {key_id} revoked")
    except Exception as e:
        output.print_error(str(e))
        raise typer.Exit(exit_code_for(e))
