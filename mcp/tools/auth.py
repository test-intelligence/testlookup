"""Tools: login, health_check."""

from __future__ import annotations

import client as api  # type: ignore[import]
from config import settings  # type: ignore[import]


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


def register(mcp) -> None:  # noqa: ANN001

    @mcp.tool()
    async def login(username: str, password: str) -> str:
        """
        Authenticate a local stdio session and cache its JWT token.
        Network sessions already carry a request-scoped bearer token and cannot
        use this tool to switch or replace identity.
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
        resp = await _api._get_client().post(
            "/api/v1/auth/login",
            data={"username": username, "password": password},
            headers=_api.outgoing_operation_headers(),
        )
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
        """
        try:
            data = await api.get(api.path("/health/details"))
        except Exception as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status != 401:
                return f"Backend unreachable at {settings.api_url}: {api.error_text(exc)}"
            # /health/details needs a sign-in. Without one the public probes
            # still give the version and the state of the three data stores.
            try:
                data = await api.public_health()
            except Exception as public_exc:
                return f"Backend unreachable at {settings.api_url}: {api.error_text(public_exc)}"
            configured = bool(settings.api_key) or bool(settings.username and settings.password)
            if configured and api._request_access_token() is None:
                # O-16: with credentials configured, a 401 here means they were
                # refused. The probes below are public and say nothing about that.
                return (
                    f"{_render_health(data)}\n**API URL:** {settings.api_url}\n"
                    "**Sign-in:** the configured TestLookup credentials were not accepted (HTTP 401). "
                    "Only the public health probes are shown; other tools will fail until the credentials are corrected. "
                    f"{api.error_text(exc)}"
                )

        return f"{_render_health(data)}\n**API URL:** {settings.api_url}"
