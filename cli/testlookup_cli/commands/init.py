"""``testlookup init`` — from a server address and an API key to a saved profile (issue 987).

A new user had to export two variables in every shell, run ``projects list``
to find an id, and pass ``--project`` to every upload. ``init`` does that
once: it takes the address and a key (options, the environment, or questions
on a terminal), checks them against the server, lists the projects the key
can read, and saves a profile with a default project. It ends with the next
command to run.

No secret is printed: not the key, not a part of it, in any outcome.
"""
from __future__ import annotations

from typing import Any, Optional

import typer

from testlookup_cli import config, options, output
from testlookup_cli.commands import auth
from testlookup_cli.errors import API_KEY_PAGE, EXIT_NOT_FOUND, EXIT_VALIDATION, CLIError, exit_code_for

INIT_EXAMPLES = options.examples(
    "testlookup init",
    "testlookup init --url https://testlookup.example.com --api-key - --project Payments",
    "testlookup init --url https://testlookup.example.com --profile staging",
)

NEXT_STEP = "Next: testlookup upload <report file or directory>"


def _ask_url() -> str:
    return typer.prompt("Server address (for example https://testlookup.example.com)").strip()


def _settings(url: Optional[str], api_key: Optional[str]) -> tuple[str, str]:
    """The address and the key: the options, else the environment, else (on a terminal) a question each.

    Off a terminal nothing can be asked, so every value that is still missing
    is named in one message with its option and its variable.
    """
    url = (url or "").strip() or config.env_url()[0]
    key = auth.read_api_key(api_key) if api_key is not None else None
    if key is None and api_key is None:
        key = config.env_credential()[0]
    interactive = auth.is_interactive()
    if not url and interactive:
        url = _ask_url()
    if not key and interactive and api_key is None:
        key = auth.read_api_key(auth.FROM_INPUT)
    missing = []
    if not url:
        missing.append("  --url (or TESTLOOKUP_URL): the server address, for example https://testlookup.example.com.")
    if not key:
        missing.append(
            f"  --api-key (or TESTLOOKUP_API_KEY): an API key. Create one in the web app under {API_KEY_PAGE}; "
            "`--api-key -` reads it from standard input."
        )
    if missing:
        output.print_error("init needs:\n" + "\n".join(missing))
        raise typer.Exit(EXIT_VALIDATION)
    return url.rstrip("/"), key


def _match(projects: list[dict[str, Any]], wanted: str) -> Optional[dict[str, Any]]:
    """The project ``wanted`` names: by id, else by name or slug without regard to case; None when none or several do."""
    for project in projects:
        if str(project.get("id")) == wanted:
            return project
    low = wanted.strip().lower()
    found = [p for p in projects if low in (str(p.get("name") or "").lower(), str(p.get("slug") or "").lower())]
    return found[0] if len(found) == 1 else None


def _choose(projects: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """Ask which project is the default; an empty answer chooses none."""
    while True:
        answer = typer.prompt("Default project (number or name; empty for none)", default="", show_default=False).strip()
        if not answer:
            return None
        if answer.isdigit() and 1 <= int(answer) <= len(projects):
            return projects[int(answer) - 1]
        chosen = _match(projects, answer)
        if chosen is not None:
            return chosen
        output.print_warning(f"'{answer}' is not one of the projects above.")


def _print_projects(projects: list[dict[str, Any]]) -> None:
    for number, project in enumerate(projects, start=1):
        typer.echo(output.plain(f"  {number}. {project.get('name')}  ({project.get('id')})"))


def init(
    url: Optional[str] = typer.Option(
        None, "--url", help="The server address. Default: TESTLOOKUP_URL; asked for on a terminal.",
    ),
    api_key: Optional[str] = typer.Option(
        None, "--api-key", help=auth.API_KEY_HELP + " Default: TESTLOOKUP_API_KEY; asked for on a terminal.",
    ),
    project: Optional[str] = typer.Option(
        None, "--project", "-p", envvar="TESTLOOKUP_PROJECT",
        help="The project to save as the default: its id or name. Default: the only project, or asked for on a terminal.",
    ),
    profile_name: Optional[str] = typer.Option(
        None, "--profile", help="The profile to save. Default: TESTLOOKUP_PROFILE, else the active profile.",
    ),
):
    """Set this machine up: check a server address and an API key, choose a default project, save a profile.

    On a terminal it asks for what was not given. In a script every value
    comes from an option or a variable and nothing is asked. The key is
    checked against the server before anything is saved, and is never printed.
    """
    name = profile_name or config.get_active_profile_name()
    address, key = _settings(url, api_key)
    try:
        projects = auth.check_api_key(name, address, key)
    except CLIError as e:
        output.print_error(str(e))
        raise typer.Exit(exit_code_for(e))

    output.print_success(f"Connected to {address}. The server accepted the API key.")
    chosen: Optional[dict[str, Any]] = None
    if projects is None:
        output.print_warning("This key may not list projects, so no default project is saved: pass --project to upload.")
    elif not projects:
        output.print_warning("This key can read no project yet. Create one in the web app, then run init again.")
    else:
        typer.echo(f"Projects this key can read ({len(projects)}):")
        _print_projects(projects)
        if project:
            chosen = _match(projects, project)
            if chosen is None:
                output.print_error(f"Project '{project}' is not one of them (or the name fits more than one). Nothing was saved.")
                raise typer.Exit(EXIT_NOT_FOUND)
        elif len(projects) == 1:
            chosen = projects[0]
        elif auth.is_interactive():
            chosen = _choose(projects)

    profile: dict[str, Any] = {"url": address, "auth_type": "api_key", "api_key": key}
    if chosen is not None:
        profile["default_project"] = str(chosen.get("id"))
        profile["default_project_name"] = str(chosen.get("name") or "")
    config.save_profile(name, profile)
    config.set_active_profile(name)

    output.print_success(f"Saved profile '{name}' and made it the active one.")
    if chosen is not None:
        output.print_success(f"Default project: {chosen.get('name')} ({chosen.get('id')}).")
        typer.echo(NEXT_STEP)
    else:
        if projects:
            output.print_warning(
                "No default project was saved: there are several. Run init again with --project <name>, "
                "or name the project on each upload."
            )
        typer.echo(f"{NEXT_STEP} --project <id or name>")
