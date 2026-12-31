"""Auth commands — login, logout, whoami, and the saved profiles."""
import asyncio
import os
import sys
from typing import Any, Optional

import typer
from rich.prompt import Prompt

from testlookup_cli import client, config, options, output
from testlookup_cli.errors import API_KEY_PAGE, EXIT_AUTH, EXIT_PERMISSION, EXIT_VALIDATION, CLIError, exit_code_for

auth_app = typer.Typer(name="auth", help="Authenticate with TestLookup", epilog=options.ENVIRONMENT_HELP)
profiles_app = typer.Typer(name="profiles", help="The profiles saved on this machine: list them, choose one, delete one.")
auth_app.add_typer(profiles_app)

#: ``--api-key -``: read the key from standard input, or ask for it on a terminal.
FROM_INPUT = "-"
API_KEY_HELP = (
    "An API key to save to the profile. '-' reads it from standard input, or asks for it "
    "(hidden) on a terminal. It is checked against the server and never printed."
)


def is_interactive() -> bool:
    """True when a person can be asked: standard input is a terminal."""
    return sys.stdin.isatty()


def read_api_key(value: Optional[str]) -> Optional[str]:
    """The API key a command was given: the option's value, standard input for ``-``, or a hidden prompt.

    The key is never echoed, not by the prompt and not by any message. A key
    typed as the option's value is visible in the process list, so that gets
    the same warning as ``--password``.
    """
    if value is None:
        return None
    if value != FROM_INPUT:
        output.print_warning(
            "--api-key puts the key on the command line, where other users of this machine and CI logs "
            "can see it. Use `--api-key -` to read it from standard input or to be asked for it."
        )
        return value.strip() or None
    if is_interactive():
        return typer.prompt("API key", hide_input=True).strip() or None
    # One line, as --password-stdin: the line ending is not part of the key.
    return sys.stdin.readline().strip() or None


def unsaved_profile(name: str, url: str, api_key: str) -> dict[str, Any]:
    """A profile for a request made before anything is saved (``init``, ``auth login --api-key``)."""
    return {"name": name, "url": url, "auth_type": "api_key", "api_key": api_key}


def check_api_key(name: str, url: str, api_key: str) -> Optional[list[dict[str, Any]]]:
    """Ask the server for the projects with ``api_key``; ``None`` when the key is good but may not list them.

    Raises :class:`CLIError` when the server refuses the key (exit 3, with a
    message that names no part of the key) or cannot be reached.
    """
    try:
        data = asyncio.run(client.request("GET", "/api/v1/projects", profile=unsaved_profile(name, url, api_key)))
    except CLIError as error:
        if error.exit_code == EXIT_PERMISSION:
            return None  # the key was accepted; listing projects is outside its scope
        if error.exit_code == EXIT_AUTH:
            raise CLIError(
                f"The server at {url} rejected this API key: it is wrong, revoked or expired. "
                f"Create a key in the web app under {API_KEY_PAGE}.",
                EXIT_AUTH, request_id=error.request_id,
            ) from None
        raise
    items = data if isinstance(data, list) else (data or {}).get("items", [])
    return [item for item in items if isinstance(item, dict)]


def _kept_default_project(name: str, url: str) -> dict[str, Any]:
    """The default project of the saved profile ``name``, kept when a new login is for the same server."""
    saved = config.get_saved_profile(name) or {}
    if saved.get("url", "").rstrip("/") != url.rstrip("/"):
        return {}
    return {field: saved[field] for field in ("default_project", "default_project_name") if saved.get(field)}


def _login_with_api_key(name: str, url: Optional[str], profile_name: Optional[str], given: str) -> None:
    api_key = read_api_key(given)
    if not api_key:
        raise typer.BadParameter("No API key was given.", param_hint="'--api-key'")
    if not url:
        try:
            resolved = config.get_profile(profile_name)
        except config.UnknownProfileError:
            resolved = {"source": config.SOURCE_DEFAULT}
        if resolved.get("source") == config.SOURCE_DEFAULT:
            raise typer.BadParameter(
                "Say which server the key is for: --url <url>, or set TESTLOOKUP_URL.", param_hint="'--url'",
            )
        url = resolved.get("url")
    try:
        projects = check_api_key(name, url, api_key)
    except CLIError as e:
        output.print_error(str(e))
        raise typer.Exit(exit_code_for(e))
    config.save_profile(name, {"url": url, "auth_type": "api_key", "api_key": api_key, **_kept_default_project(name, url)})
    config.set_active_profile(name)
    seen = "" if projects is None else f" It can read {len(projects)} project{'' if len(projects) == 1 else 's'}."
    output.print_success(f"Saved the API key to profile '{name}' ({url}). The server accepted it.{seen}")


@auth_app.command(epilog=options.examples(
    "testlookup auth login --url https://testlookup.example.com",
    "testlookup auth login --url https://testlookup.example.com -u ci --password-stdin",
    "testlookup auth login --url https://testlookup.example.com --api-key - --profile ci",
))
def login(
    url: str = typer.Option(None, "--url", help="TestLookup server URL (defaults to TESTLOOKUP_URL / active profile)"),
    username: str = typer.Option(None, "--username", "-u", help="Username (prompted if omitted)"),
    password: str = typer.Option(
        None, "--password", "-p",
        help=(
            "Password. Discouraged: other users of this machine and CI logs can "
            "see the command line. Use --password-stdin, or omit both to be prompted."
        ),
    ),
    password_stdin: bool = typer.Option(
        False, "--password-stdin",
        help="Read the password from stdin (needs --username), e.g. `printenv TL_PASSWORD | testlookup auth login -u ci --password-stdin`.",
    ),
    api_key: str = typer.Option(None, "--api-key", help=API_KEY_HELP + " Use it in place of a username and password."),
    profile_name: str = typer.Option(None, "--profile", help="Profile name to save as"),
):
    """Log in to TestLookup and save credentials to a profile.

    With a username and password the profile holds a login session. With
    --api-key it holds the key, so a shell or a build agent needs no
    TESTLOOKUP_API_KEY variable.
    """
    if api_key is not None:
        if username or password or password_stdin:
            raise typer.BadParameter("Give --api-key, or a username and password, not both.", param_hint="'--api-key'")
        _login_with_api_key(profile_name or config.get_active_profile_name(), url, profile_name, api_key)
        return
    if password_stdin:
        if password:
            raise typer.BadParameter("Give --password or --password-stdin, not both.")
        if not username:
            raise typer.BadParameter(
                "--password-stdin needs --username: stdin carries the password, "
                "so the username cannot be prompted for."
            )
        # One line, as `docker login --password-stdin`: the line ending is not
        # part of the password.
        password = sys.stdin.read().rstrip("\r\n")
        if not password:
            raise typer.BadParameter("No password on stdin. Pipe it in, or omit --password-stdin to be prompted.")
    elif password:
        output.print_warning(
            "--password puts the password on the command line, where other users "
            "of this machine and CI logs can see it. Use --password-stdin or the prompt."
        )
    if not username:
        username = Prompt.ask("Username")
    if not password:
        password = Prompt.ask("Password", password=True)

    name = profile_name or config.get_active_profile_name()
    # Resolve like every other command does. Hardcoding localhost here meant
    # TESTLOOKUP_URL was honoured everywhere except the one command that
    # establishes the session.
    unconfigured = False
    if not url:
        try:
            resolved = config.get_profile(profile_name)
        except config.UnknownProfileError:
            # This is the command that creates the profile: a name that is not
            # saved yet is the normal case, and it starts from the default URL.
            resolved = {"url": config.DEFAULT_URL, "source": config.SOURCE_DEFAULT}
        url = resolved.get("url")
        unconfigured = resolved.get("source") == config.SOURCE_DEFAULT

    try:
        data = asyncio.run(client.login(url, username, password, unconfigured=unconfigured))
    except CLIError as e:
        # The code says what failed: 3 a refused login, 1 an unreachable or
        # failing server, 6 a timeout, 2 a URL that is not one (issue 983).
        output.print_error(str(e))
        raise typer.Exit(exit_code_for(e))
    except Exception as e:
        output.print_error(str(e))
        raise typer.Exit(EXIT_AUTH)

    profile = {
        "url": url,
        "auth_type": "jwt",
        "access_token": data.get("access_token"),
        "refresh_token": data.get("refresh_token"),
        **_kept_default_project(name, url),
    }
    config.save_profile(name, profile)
    config.set_active_profile(name)
    output.print_success(f"Logged in as {username} (profile: {name})")


@auth_app.command(epilog=options.examples("testlookup auth logout", "testlookup auth logout --profile staging"))
def logout(
    profile_name: str = typer.Option(None, "--profile", help="Profile to clear"),
):
    """End the server session and remove the profile's stored credentials.

    Removes the access token, the refresh token and a stored API key, and
    keeps the profile's URL. A profile that is not saved (the credentials come
    from TESTLOOKUP_API_KEY) has nothing on disk to remove, and nothing is written.
    """
    name = profile_name or config.get_active_profile_name()
    profile = config.get_saved_profile(name)
    if profile is None:
        # Never save here: get_profile() would hand back the environment's API
        # key, and saving it would put a key on disk that was never stored.
        note = (
            " TESTLOOKUP_API_KEY is set in the environment; unset it there to stop using it."
            if os.environ.get("TESTLOOKUP_API_KEY") else ""
        )
        output.print_warning(f"No saved credentials for profile {name}: nothing was removed.{note}")
        return

    session_ended = False
    if profile.get("access_token") or profile.get("refresh_token"):
        try:
            asyncio.run(client.logout(
                profile.get("url", ""), profile.get("access_token"), profile.get("refresh_token"),
            ))
            session_ended = True
        except Exception as e:  # noqa: BLE001 - best effort: the local cleanup always runs
            output.print_warning(
                f"Could not end the session on the server ({e}). The stored tokens are "
                "removed from this machine, but the session stays valid on the server "
                "until it expires."
            )

    labels = {"access_token": "access token", "refresh_token": "refresh token", "api_key": "API key"}
    removed = [label for field, label in labels.items() if profile.pop(field, None)]
    config.save_profile(name, profile)

    if not removed:
        output.print_success(f"Logged out (profile: {name}). It held no stored credentials.")
        return
    output.print_success(f"Logged out (profile: {name}). Removed from this machine: {', '.join(removed)}.")
    if session_ended:
        output.print_success("The session was ended on the server.")
    if "API key" in removed:
        output.print_warning(
            "The API key is still valid on the server. Revoke it with "
            f"`testlookup keys revoke <id>` or in the web app ({API_KEY_PAGE}) if it should stop working."
        )


@auth_app.command(epilog=options.examples("testlookup auth whoami", "testlookup auth whoami --profile staging -o json"))
def whoami(
    profile_name: str = typer.Option(None, "--profile", help="Profile to inspect"),
    output_format: str = options.output(),
    as_json: bool = options.json_flag(),
):
    """Show the currently active profile and authentication state.

    Exits 3 when the profile holds no credentials, so a script can ask
    "am I signed in?" by the exit code; the profile is still printed.
    """
    output_format = options.resolve_output(output_format, as_json)
    name = profile_name or config.get_active_profile_name()
    try:
        profile = config.get_profile(profile_name)
    except CLIError as e:
        output.print_error(str(e))
        raise typer.Exit(exit_code_for(e))

    info = {
        "profile": name,
        "url": profile.get("url", "—"),
        "auth_type": profile.get("auth_type", "—"),
        "authenticated": bool(profile.get("access_token") or profile.get("api_key")),
    }
    if profile.get("default_project"):
        info["default_project"] = profile.get("default_project_name") or profile["default_project"]
    output.render(info, output_format)
    if not info["authenticated"]:
        # A saved profile hides TESTLOOKUP_API_KEY, so only an unsaved one is told to set it.
        step = (
            "Set TESTLOOKUP_API_KEY to an API key, or run 'testlookup auth login'."
            if profile.get("source") else f"Run 'testlookup auth login --profile {name}'."
        )
        output.print_error(f"Not signed in: profile '{name}' holds no credentials. {step}")
        raise typer.Exit(EXIT_AUTH)


# ── Saved profiles (issue 987) ────────────────────────────────────────────────


def _profile_row(profile: dict[str, Any]) -> dict[str, Any]:
    """What ``auth profiles list`` shows of a profile: never a key or a token, only which kind it holds."""
    holds = "api key" if profile.get("api_key") else ("login" if profile.get("access_token") else "none")
    return {
        "name": profile.get("name"),
        "active": bool(profile.get("active")),
        "url": profile.get("url") or "",
        "credentials": holds,
        "default_project": profile.get("default_project_name") or profile.get("default_project") or "",
    }


def _saved_or_exit(name: str) -> dict[str, Any]:
    profile = config.get_saved_profile(name)
    if profile is None:
        known = sorted(p["name"] for p in config.list_profiles())
        listed = f"Saved profiles: {', '.join(known)}." if known else "No profiles are saved."
        output.print_error(f"Profile '{name}' is not saved. {listed}")
        raise typer.Exit(EXIT_VALIDATION)
    return profile


@profiles_app.command("list", epilog=options.examples("testlookup auth profiles list", "testlookup auth profiles list -o json"))
def profiles_list(
    output_format: str = options.output(),
    as_json: bool = options.json_flag(),
):
    """The saved profiles: name, server, which credentials each holds, and which one is active.

    No key and no token is printed, in any format.
    """
    output_format = options.resolve_output(output_format, as_json)
    rows = [_profile_row(profile) for profile in config.list_profiles()]
    if output_format in options.STRUCTURED:
        output.print_structured(rows, output_format)
        return
    if not rows:
        output.print_warning("No profiles are saved. Run 'testlookup init' or 'testlookup auth login --url <url>'.")
        return
    shown = [{**row, "active": "*" if row["active"] else ""} for row in rows]
    output.render(shown, "table", columns=["name", "active", "url", "credentials", "default_project"], title="Profiles")
    if os.environ.get("TESTLOOKUP_PROFILE"):
        output.print_warning("TESTLOOKUP_PROFILE is set: it chooses the profile, whatever is marked active here.")


@profiles_app.command("use", epilog=options.examples("testlookup auth profiles use staging"))
def profiles_use(
    name: str = typer.Argument(..., help="The saved profile to make active."),
):
    """Make a saved profile the active one: commands without --profile use it."""
    profile = _saved_or_exit(name)
    config.set_active_profile(name)
    output.print_success(f"Active profile: {name} ({profile.get('url') or 'no server address'}).")
    if os.environ.get("TESTLOOKUP_PROFILE") and os.environ["TESTLOOKUP_PROFILE"] != name:
        output.print_warning(
            f"TESTLOOKUP_PROFILE is set to '{os.environ['TESTLOOKUP_PROFILE']}' and wins over the active profile. "
            "Unset it to use this one."
        )


@profiles_app.command("delete", epilog=options.examples(
    "testlookup auth profiles delete staging", "testlookup auth profiles delete staging --yes",
))
def profiles_delete(
    name: str = typer.Argument(..., help="The saved profile to delete."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation"),
):
    """Delete a saved profile from this machine, with the credentials it holds.

    The server is not told: a login session ends by `auth logout` (run it
    first), and an API key stays valid until it is revoked.
    """
    profile = _saved_or_exit(name)
    if not yes and not typer.confirm(f"Delete profile {name}?"):
        raise typer.Abort()
    was_active = config.get_saved_profile() is not None and config.get_active_profile_name() == name
    config.delete_profile(name)
    output.print_success(f"Deleted profile {name} from this machine.")
    if was_active and not os.environ.get("TESTLOOKUP_PROFILE"):
        config.clear_active_profile()
        output.print_warning(
            "It was the active profile; none is active now. Choose one with 'testlookup auth profiles use <name>'."
        )
    if profile.get("api_key"):
        output.print_warning(
            f"Its API key is still valid on the server. Revoke it with `testlookup keys revoke <id>` "
            f"or in the web app ({API_KEY_PAGE}) if it should stop working."
        )
    elif profile.get("access_token") or profile.get("refresh_token"):
        output.print_warning("Its login session was not ended on the server; it stays valid until it expires.")
