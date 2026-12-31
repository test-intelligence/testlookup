"""Tools: login, health_check, whoami."""

from __future__ import annotations

import re
from typing import Any, Optional

import httpx

import backend_errors  # type: ignore[import]
import client as api  # type: ignore[import]
import toolsets  # type: ignore[import]
import untrusted  # type: ignore[import]
from config import disabled_tools, settings  # type: ignore[import]

#: ``health_check``: what an answer other than 200 and 401 most likely means. The API did answer.
_LIKELY_CAUSE = {
    403: (
        "the credential was accepted but may not read the health details, for example an API key without the "
        "`project:read` scope. The API is up; other tools work as far as the credential allows"
    ),
    404: (
        "this address has no health route, so TESTLOOKUP_API_URL probably holds the address of the web page or "
        "of another service. It must be the address of the TestLookup API"
    ),
    422: "the API did not accept the request, which points to an API version this MCP server does not match",
    429: "the API is up and is limiting requests from this caller",
}
_SERVER_FAULT = (
    "the API, or a proxy in front of it, is running but failing. 502, 503 and 504 usually mean the API process "
    "behind the proxy is down or still starting"
)


def _no_health(exc: Exception) -> str:
    """Why ``health_check`` has no health to show: nothing answered, or what answered and how.

    "Backend unreachable" is said only when no answer came at all. An answer
    with a refusing status is reported as an answer, with its likely cause.
    """
    address = api.api_address()
    if api.health_routes_missing() and api.answered_by_a_web_page(exc):
        return (
            f"The TestLookup API answers through {address}, but that address is the web page's: it passes /api on "
            "to the API and not /health, so there is no health to show here. The other tools work. To read the "
            "health, set TESTLOOKUP_API_URL to the API's own address."
        )
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    if isinstance(status, int):
        api.mark_backend_failure()
        cause = _LIKELY_CAUSE.get(status) or (_SERVER_FAULT if status >= 500 else "the API refused the request")
        text = f"The TestLookup API at {address} answered, but not with its health: HTTP {status}. Likely cause: {cause}."
        said = backend_errors.reason(response)
        if said:
            text += f" Its reason: {untrusted.inline(said, limit=backend_errors.REASON_SHOWN)}"
        wait = backend_errors.retry_after_seconds(response) if status == 429 or status >= 500 else None
        if wait is not None:
            text += f" Wait {wait} second{'' if wait == 1 else 's'} and run `health_check` again."
        request_id = api.backend_request_id(response)
        return text + (f" [request_id={request_id}]" if request_id else "")
    if isinstance(exc, httpx.TransportError):
        api.mark_backend_failure()
        if isinstance(exc, (api.BackendUnreachable, api.BackendTimeout)):
            # Already worded by the client for another tool; word it again for this one.
            exc = exc.__cause__ if isinstance(exc.__cause__, httpx.TransportError) else exc
        return f"Backend unreachable: {api.no_answer(exc, reading_health=True)}"
    if isinstance(exc, api.NotTheApi):
        return f"Something answered at {address}, but it is not the TestLookup API: {exc}"
    return f"The health check of {address} failed: {api.error_text(exc)}"


def _render_health(data: dict) -> str:
    """Render a ``/health/details`` payload as a human-readable status block.

    Kept pure (no I/O) so the formatting can be unit-tested without a live
    backend. The endpoint reports per-dependency status under the ``checks``
    key — NOT ``dependencies`` — and each value is a dict shaped like
    ``{"status": "ok", "latency_ms": 3}``, so we surface the nested
    ``status`` rather than stringifying the whole dict. Degrades gracefully
    on a missing/malformed ``checks`` block (no dependency section).
    """
    lines = [
        f"**Status:** {data.get('status', 'unknown')}",
        f"**Version:** {data.get('version', 'unknown')}",
        f"**Environment:** {data.get('env', 'unknown')}",
    ]
    uptime = data.get("uptime_seconds")
    if isinstance(uptime, (int, float)) and not isinstance(uptime, bool):
        lines.append(f"**Uptime:** {int(uptime)}s")
    checks = data.get("checks")
    if isinstance(checks, dict) and checks:
        lines.append("**Dependencies:**")
        for dep_name, dep_info in checks.items():
            dep_status = (
                dep_info.get("status", "unknown")
                if isinstance(dep_info, dict)
                else dep_info
            )
            lines.append(f"  - {dep_name}: {dep_status}")
    return "\n".join(lines)


# ── whoami ───────────────────────────────────────────────────────────────────
#
# Every line of the answer is either something the TestLookup API returned for this connection's
# own credential, or a setting of this MCP server. Nothing is inferred: where the API does not say
# (it has no route that names the calling key), the answer says that it does not. No key, token or
# password is shown, and neither is the key's hint (its first characters).

#: The API's scope names (``backend/app/core/deps.py``), and what a key that lists only some of them cannot do.
_READ_SCOPES = ("project:read", "project:admin")
_WRITE_SCOPES = ("project:write", "project:admin")
#: Every scope a key can be created with. One of these is shown as it is; any other text is shown as untrusted.
_KNOWN_SCOPES = frozenset({
    "project:admin", "project:write", "project:read", "stream:write", "ai", "testcase:write", "testplan:execute",
})


_TIMESTAMP = re.compile(r"\d{4}-\d\d-\d\d(T\d\d:\d\d(:\d\d(\.\d+)?)?(Z|[+-]\d\d:\d\d)?)?")


def _when(value: Any, missing: str) -> str:
    """A date or timestamp of the API's as it is; anything else in that field as untrusted text."""
    if isinstance(value, str) and _TIMESTAMP.fullmatch(value):
        return value
    return untrusted.short(value, limit=40, missing=missing)


def _scopes(values: list[str]) -> str:
    return ", ".join(value if value in _KNOWN_SCOPES else untrusted.short(value, limit=64) for value in values)


def _refusal(exc: Exception) -> str:
    """Why the API gave no answer, in one clause: its status and its own reason, or that nothing answered."""
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    if isinstance(status, int):
        said = backend_errors.reason(response)
        reason = f": {untrusted.inline(said, limit=backend_errors.REASON_SHOWN)}" if said else ""
        return f"HTTP {status}{reason}"
    if isinstance(exc, httpx.TransportError):
        return f"nothing answered at {api.api_address()}"
    if isinstance(exc, api.NotTheApi):
        return f"what answered at {api.api_address()} is not the TestLookup API"
    return type(exc).__name__


def _calling_key() -> Optional[str]:
    """The API key this request signs in with, if it signs in with one. Used only to find its row; never shown."""
    token = api._request_access_token()
    if token is not None:
        return token if api.is_api_key(token) else None
    return settings.api_key or None


def _signed_in_with() -> str:
    token = api._request_access_token()
    if token is not None:
        return "an API key sent by the caller" if api.is_api_key(token) else "the caller's own access token"
    if settings.api_key:
        return "the API key in TESTLOOKUP_API_KEY"
    if settings.username:
        return "the user name and password in TESTLOOKUP_USERNAME and TESTLOOKUP_PASSWORD"
    return "nothing: no credential is configured"


def _names(values: Any) -> str:
    listed = [untrusted.short(value, limit=64) for value in values or [] if value]
    return ", ".join(listed) if listed else "none"


def _key_lines(key: str, rows: Any) -> list[str]:
    """What the API's own list of keys says about the calling key. The list carries each key's first characters."""
    mine = [
        row for row in rows if isinstance(row, dict) and isinstance(row.get("key_hint"), str)
        and row["key_hint"].rstrip(".") and key.startswith(row["key_hint"].rstrip("."))
    ] if isinstance(rows, list) else []
    if len(mine) != 1:
        why = "none of the listed keys matches it" if not mine else "more than one listed key could be it"
        return [f"**API key:** the API lists this account's keys, and {why}, so its scopes are not shown."]
    row = mine[0]
    scopes = [scope for scope in row.get("scopes") or [] if isinstance(scope, str)]
    lines = [f"**API key:** {untrusted.inline(row.get('name'), limit=100, missing='(no name)')}"]
    if not scopes:
        lines.append("**Key scopes:** none listed, which the API treats as full access: the key may do what the account's role allows.")
    else:
        lines.append(f"**Key scopes:** {_scopes(scopes)}. A key with scopes may do only what they list.")
        if not set(scopes) & set(_READ_SCOPES):
            lines.append("  - It has no `project:read` scope, so the API refuses the read tools (403).")
        if not set(scopes) & set(_WRITE_SCOPES):
            lines.append("  - It has neither `project:write` nor `project:admin`, so the API refuses most writes (403).")
    bound = row.get("project_id")
    lines.append(
        f"**Key bound to project:** `{untrusted.short(bound, limit=64)}`. The API refuses it in any other project."
        if bound else "**Key bound to project:** none: it works in every project the account can reach."
    )
    lines.append(f"**Key expires:** {_when(row.get('expires_at'), missing='never')}")
    return lines


def server_lines() -> list[str]:
    """This MCP server's own settings: read-only mode, the toolsets, the tools switched off. No request is made."""
    loaded, _ = toolsets.read(settings.mcp_toolsets)
    off = sorted(disabled_tools() & toolsets.offered(toolsets.TOOLSETS))
    lines = [
        "### This MCP server",
        "**Read-only mode:** " + (
            "on. Every tool call that would change something in TestLookup is refused before it is sent, "
            "whatever the account may do (TESTLOOKUP_MCP_READ_ONLY)."
            if settings.mcp_read_only else "off. A write is sent, and the API decides."
        ),
        "**Toolsets loaded:** " + ", ".join(f"`{name}` ({len(toolsets.TOOLSETS[name])} tools)" for name in loaded),
    ]
    missing = [name for name in toolsets.TOOLSETS if name not in loaded]
    if missing:
        lines.append("**Toolsets not loaded** (their tools are not listed and cannot be called):")
        lines += [
            f"  - `{name}` ({len(toolsets.TOOLSETS[name])} tools): {toolsets.SUMMARIES[name]}. "
            f"To load it: {toolsets.setting_for(loaded, name)}"
            for name in missing
        ]
        lines.append(
            f"  The person who runs this MCP server changes {toolsets.SETTING} in its configuration "
            f"({toolsets.SETTING}={toolsets.ALL} loads every tool) and restarts it."
        )
    else:
        lines.append("**Toolsets not loaded:** none")
    lines.append(
        f"**Tools switched off:** {', '.join(f'`{name}`' for name in off)} ({toolsets.DISABLED_SETTING})"
        if off else "**Tools switched off:** none"
    )
    lines.append(f"**API address:** {api.api_address()}{api.address_note()}")
    return lines


def register(mcp) -> None:  # noqa: ANN001

    @mcp.tool()
    async def login(username: str, password: str) -> str:
        """
        Authenticate a local stdio session and cache its JWT token.
        Network sessions already carry a request-scoped bearer token and cannot
        use this tool to switch or replace identity.

        Args:
            username: The account's TestLookup user name, as typed on the sign-in page.
            password: The account's password. It is sent to the TestLookup API only and is not stored.
        """
        import client as _api  # local import so we can mutate stdio state
        if _api._request_access_token() is not None:
            return (
                "Login is available only over the local stdio transport. "
                "Network MCP sessions must reconnect with their own TestLookup bearer token."
            )
        if settings.api_key:
            return (
                "This server signs in with the API key in TESTLOOKUP_API_KEY, so there is no session to "
                "log in to. To sign in with a username and password instead, remove the key from the "
                "server's configuration and restart it."
            )
        _api._stdio_access_token = None

        _api.warn_if_credentials_leave_in_plain_http()
        # Backend expects OAuth2 form-encoded data, not JSON
        resp = await _api._answered(_api._get_client().post(
            "/api/v1/auth/login",
            data={"username": username, "password": password},
            headers=_api.outgoing_operation_headers(),
        ))
        if resp.status_code != 200:
            _api.mark_backend_failure()
            request_id = _api.backend_request_id(resp)
            suffix = f" [request_id={request_id}]" if request_id else ""
            return f"Login failed (HTTP {resp.status_code}): {resp.text}{suffix}"

        data = resp.json()
        try:
            _api._stdio_access_token = _api.access_token_from_login(data)
        except _api.LoginNeedsSecondFactor as exc:
            return f"Login not completed: {exc}"
        return (
            f"Logged in as **{username}**.\n"
            f"Token expires in: {data.get('expires_in', 'unknown')}s\n"
            f"Token type: {data.get('token_type', 'bearer')}"
        )

    @mcp.tool()
    async def health_check() -> str:
        """
        Verify that the TestLookup backend is reachable and return its status,
        version, environment, uptime, and per-dependency health.

        "Backend unreachable" means nothing answered at TESTLOOKUP_API_URL. When the
        backend answered with a refusal (403, 404, 422, 429, 5xx) the result says that
        it answered, with the status and the likely cause. When TESTLOOKUP_API_URL holds
        the address of the web page and the API was found from it, the API URL line
        shows both addresses.
        """
        try:
            data = await api.get(api.path("/health/details"))
        except Exception as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status != 401:
                return _no_health(exc)
            # /health/details needs a sign-in. Without one the public probes
            # still give the version and the state of the three data stores.
            try:
                data = await api.public_health()
            except Exception as public_exc:
                return _no_health(public_exc)
            configured = bool(settings.api_key) or bool(settings.username and settings.password)
            if configured and api._request_access_token() is None:
                # O-16: with credentials configured, a 401 here means they were
                # refused. The probes below are public and say nothing about that.
                return (
                    f"{_render_health(data)}\n**API URL:** {api.api_address()}\n"
                    "**Sign-in:** the configured TestLookup credentials were not accepted (HTTP 401). "
                    "Only the public health probes are shown; other tools will fail until the credentials are corrected. "
                    f"{api.error_text(exc)}"
                )

        return f"{_render_health(data)}\n**API URL:** {api.api_address()}{api.address_note()}"

    @mcp.tool()
    async def whoami(project_id: Optional[str] = None) -> str:
        """
        Who this connection signs in to TestLookup as, and what it may do: the account and its role, the
        permissions the API grants it, the API key's scopes and the project the key is bound to, whether
        this MCP server is read-only, which toolsets are loaded and which tools are switched off.
        Read-only. No key, token or password is shown.

        Use it first in a session, and again when a tool is refused (403), is refused as read-only, or is
        missing from the tool list: the answer says whether the cause is the account's role, the key's
        scopes, read-only mode, a toolset that is not loaded or a tool that is switched off, and what
        changes it. To learn whether the API is reachable and healthy, use `health_check` instead.

        Args:
            project_id: Also report the account's role and permissions in this project (id or exact name,
                from `list_projects`). Leave out for the account-wide answer.
        """
        lines = ["## Who am I", f"**Signed in with:** {_signed_in_with()}"]
        try:
            profile = await api.get(api.path("/api/v1/auth/me"))
        except Exception as exc:  # noqa: BLE001 - the server's own settings below are still worth showing
            profile = None
            if isinstance(getattr(getattr(exc, "response", None), "status_code", None), int):
                lines.append(
                    f"**Account:** not shown. The TestLookup API did not accept this sign-in ({_refusal(exc)}). "
                    "Until it does, the other tools are refused the same way."
                )
            else:
                lines.append(
                    f"**Account:** not shown, because the TestLookup API gave no usable answer ({_refusal(exc)}). "
                    "`health_check` says more about reaching it."
                )
        if isinstance(profile, dict):
            name = untrusted.inline(profile.get("username"), limit=100, missing="(no user name)")
            more = [untrusted.inline(profile.get(key), limit=200) for key in ("full_name", "email") if profile.get(key)]
            lines.append(f"**Account:** {name}" + (f" ({', '.join(more)})" if more else ""))
            lines.append(f"**Role:** {untrusted.short(profile.get('role'), missing='not reported')}")
            if profile.get("is_active") is False:
                lines.append("**Account state:** deactivated")
            if profile.get("must_change_password"):
                lines.append("**Account state:** the password must be changed in TestLookup before the API accepts more.")
            try:
                granted = await api.get(api.path("/api/v1/me/permissions"), params={"project_id": project_id})
            except Exception as exc:  # noqa: BLE001
                granted = None
                lines.append(f"**Permissions:** not reported by the API ({_refusal(exc)}).")
            if isinstance(granted, dict):
                if granted.get("additional_roles"):
                    lines.append(f"**Additional roles:** {_names(granted['additional_roles'])}")
                if project_id:
                    lines.append(
                        f"**In project `{untrusted.short(granted.get('project_id') or project_id, limit=64)}`:** "
                        f"role {untrusted.short(granted.get('project_role'), missing='none (not a member)')}"
                        + (f", additional roles {_names(granted['project_additional_roles'])}"
                           if granted.get("project_additional_roles") else "")
                    )
                where = "in this project" if project_id else "account-wide; pass `project_id` for one project"
                lines.append(f"**May read** ({where}): {_names(granted.get('read_permissions'))}")
                lines.append(f"**May write** ({where}): {_names(granted.get('write_permissions'))}")
                conditional = granted.get("conditional")
                if isinstance(conditional, dict) and conditional:
                    lines.append(
                        "**Only under a condition the API checks per item:** "
                        + "; ".join(f"{untrusted.short(key, limit=64)} ({_names(value)})" for key, value in conditional.items())
                    )
            key = _calling_key()
            if key:
                try:
                    lines += _key_lines(key, await api.get(api.path("/api/v1/keys")))
                except Exception as exc:  # noqa: BLE001
                    lines.append(
                        f"**API key:** its scopes and project are not shown: the API did not list this account's "
                        f"keys ({_refusal(exc)}). It lists them for a QA engineer and above."
                    )
            else:
                lines.append("**API key:** none. This connection does not sign in with an API key, so no key scopes apply.")
        lines += ["", *server_lines()]
        if settings.mcp_read_only:
            lines.append("Read-only mode comes first: with it on, nothing listed under \"May write\" can be done through this server.")
        return "\n".join(untrusted.with_notice(lines))
