"""
Async HTTP client for the TestLookup backend.

Handles authentication automatically:
- A network caller's own credential is forwarded as it arrived (an access
  token as ``Authorization: Bearer``, an API key as ``X-API-Key``, an OAuth
  token as ``Authorization: Bearer`` with this server's proof beside it)
- stdio sends ``TESTLOOKUP_API_KEY`` when one is configured; otherwise it
  logs in on the first request and again, once, on a 401
- Falls back to unauthenticated requests if no credentials are set
"""

from __future__ import annotations

import asyncio
import contextvars
import functools
import hashlib
import hmac
import ipaddress
import logging
import re
import time
import uuid
from typing import Any, Optional
from urllib.parse import quote

import httpx

import backend_errors  # type: ignore[import]
import find_api  # type: ignore[import]
from config import resource_url, settings  # type: ignore[import]
from telemetry_context import mark_backend_failure, note_backend_error, outgoing_operation_headers

logger = logging.getLogger("testlookup.mcp.client")

_stdio_access_token: Optional[str] = None
_client: Optional[httpx.AsyncClient] = None
_auth_client: Optional[httpx.AsyncClient] = None
_plain_http_warned = False


# ── Backend paths ─────────────────────────────────────────────────────────────
#
# Tool arguments are free strings chosen by the calling model. Put into a URL
# path as they are, an id such as ``../reviews/<id>/accept?`` sends the request
# to a different backend route than the tool is meant to call. So the request
# helpers below only take a path built by ``path()``, which percent-encodes
# every value, and they check the finished URL once more before sending.

_STATIC_SEGMENT = re.compile(r"^[A-Za-z0-9_\-.]+$")
_PLACEHOLDER = re.compile(r"^\{([A-Za-z_][A-Za-z0-9_]*)\}$")
_REQUEST_ID = re.compile(r"[A-Za-z0-9._:-]{1,128}", re.ASCII)


def backend_request_id(response: httpx.Response) -> str | None:
    """Read only bounded response correlation; it never supplies authorization."""
    raw = response.headers.get("X-Request-ID")
    return raw if isinstance(raw, str) and _REQUEST_ID.fullmatch(raw) else None


try:  # The SDK shows a ToolError / ResourceError message to the caller and hides any other exception's text.
    from mcp.server.mcpserver.exceptions import ResourceError as _ResourceError
    from mcp.server.mcpserver.exceptions import ToolError as _ToolError
except ImportError:  # pragma: no cover - the SDK is always installed where the server runs

    class _ToolError(Exception):  # type: ignore[no-redef]
        pass

    class _ResourceError(Exception):  # type: ignore[no-redef]
        pass


class PathArgumentError(_ToolError, _ResourceError, ValueError):
    """A tool or resource argument cannot be used as part of a backend path.

    The message is written for the caller: it says which argument was refused
    and what to pass instead.
    """


class SearchError(_ToolError):
    """A search that could not be done. The message is written for the caller: what was wrong, and what to do."""


class BackendHTTPError(httpx.HTTPStatusError, _ToolError, _ResourceError):
    """An anticipated SDK error with safe text and the original HTTP response.

    Existing adapters can still catch HTTPStatusError and inspect the response.
    Uncaught read-tool/resource errors retain correlation through the SDK's
    deliberate-error boundary, which otherwise masks unexpected exceptions.
    """


class BackendUnreachable(httpx.TransportError, _ToolError, _ResourceError):
    """Nothing answered at the configured API address.

    A tool error, so a tool that lets it through still tells the caller what
    happened; a transport error, so every ``except httpx.HTTPError`` and
    ``error_payload`` treats it as before. ``original`` is the httpx class name.
    """

    original = "TransportError"


class BackendTimeout(httpx.TimeoutException, _ToolError, _ResourceError):
    """The configured API address did not answer in time. See ``BackendUnreachable``."""

    original = "TimeoutException"


#: The longest configured address a message repeats.
_ADDRESS_SHOWN = 200
_CHECK_THE_ADDRESS = (
    "Check TESTLOOKUP_API_URL: it must be the address of the TestLookup API, not the address of the web page."
)
_NEXT_STEP_UNREACHABLE = f"{_CHECK_THE_ADDRESS} Then run `health_check`."
#: Plain words for the httpx failures that mean "no answer". Fixed text: nothing from the failure itself is shown.
_TRANSPORT_REASONS = {
    "ConnectError": "the connection was refused or the host was not found",
    "ConnectTimeout": "the connection was not accepted in time",
    "ReadTimeout": "the connection was accepted but no answer came in time",
    "WriteTimeout": "the request could not be sent in time",
    "PoolTimeout": "every connection to it was busy",
    "ReadError": "the connection broke before an answer came",
    "WriteError": "the connection broke while the request was sent",
    "CloseError": "the connection did not close cleanly",
    "RemoteProtocolError": "what answered did not speak HTTP, or closed the connection",
    "LocalProtocolError": "the request could not be formed for this address",
    "ProxyError": "the proxy in front of it refused or failed",
    "UnsupportedProtocol": "the address must start with http:// or https://",
}


def api_address(address: Optional[str] = None) -> str:
    """The API address in use (or ``address``) as a message may show it: scheme, host, port and path.

    Never the user name or password an address can hold, and never a query string.
    """
    try:
        url = httpx.URL(settings.api_url if address is None else address)
    except Exception:  # noqa: BLE001 - an address httpx cannot read is described, not repeated
        return "the address in TESTLOOKUP_API_URL"
    if not url.host:
        return "the address in TESTLOOKUP_API_URL"
    host = f"[{url.host}]" if ":" in url.host else url.host
    port = f":{url.port}" if url.port else ""
    scheme = f"{url.scheme}://" if url.scheme else ""
    return f"{scheme}{host}{port}{url.path.rstrip('/')}"[:_ADDRESS_SHOWN]


def no_answer(exc: httpx.TransportError, *, reading_health: bool = False) -> httpx.TransportError:
    """The deliberate tool error for a request nothing answered, written for the caller.

    One sentence for what happened, the reason in plain words, and the next
    step. The address is the configured one without credentials; nothing else
    of the failure is repeated. ``health_check`` passes ``reading_health``: it
    is not told to run itself, and it changed nothing.
    """
    if isinstance(exc, (BackendUnreachable, BackendTimeout)):
        return exc
    name = type(exc).__name__
    reason = _TRANSPORT_REASONS.get(name, "the request failed before any answer")
    if "CERTIFICATE_VERIFY_FAILED" in str(exc):
        reason = "its TLS certificate was not trusted"
    timed_out = isinstance(exc, httpx.TimeoutException)
    message = (
        f"The TestLookup API at {api_address()} did not answer{' in time' if timed_out else ''} "
        f"({name}: {reason}). {_CHECK_THE_ADDRESS if reading_health else _NEXT_STEP_UNREACHABLE}"
    )
    if timed_out and not reading_health and not isinstance(exc, httpx.ConnectTimeout):
        message += (
            " If this call changes something, it may or may not have been applied: "
            "read the record back before repeating it."
        )
    request = getattr(exc, "_request", None)
    deliberate = (BackendTimeout if timed_out else BackendUnreachable)(message, request=request)
    deliberate.original = name
    return deliberate


def brief_error(exc: Exception) -> str:
    """A few words for a part of a result that could not be read: the status, or that nothing answered."""
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code}"
    if isinstance(exc, httpx.TransportError):
        name = getattr(exc, "original", None) or type(exc).__name__
        return f"{name}: the TestLookup API did not answer; check TESTLOOKUP_API_URL and run `health_check`"
    return type(exc).__name__


async def _answered(sending: Any) -> httpx.Response:
    """Await one request; a failure to get any answer becomes ``no_answer``'s tool error.

    Every request helper sends through here, so a tool that lets the failure
    through shows the caller this text and not the SDK's "Error executing tool".
    """
    try:
        return await sending
    except httpx.TransportError as exc:
        raise no_answer(exc) from exc


class NotTheApi(httpx.DecodingError, _ToolError, _ResourceError, ValueError):
    """Something answered at the configured address, but not with the API's JSON.

    The usual cause is TESTLOOKUP_API_URL holding the address people open in a
    browser: the web server answers every path with its page. Still a
    ``ValueError``, as the JSON error it replaces was.
    """


def _json_body(response: httpx.Response) -> Any:
    """The JSON body of an accepted answer, or ``NotTheApi`` when it is not JSON. The body is never repeated."""
    try:
        return response.json()
    except ValueError as exc:
        kind = (response.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
        looks = "a web page" if kind == "text/html" else "not JSON"
        raise NotTheApi(
            f"{api_address()} answered HTTP {response.status_code}, but the answer was {looks}, so it is not the "
            f"TestLookup API. {_NEXT_STEP_UNREACHABLE}",
            request=getattr(response, "_request", None),
        ) from exc


def _credential_kind() -> str:
    """How this request is signed in, for a 401's advice. Never the credential itself."""
    if _request_access_token() is not None:
        return backend_errors.NETWORK_CALLER
    if settings.api_key:
        return backend_errors.CONFIGURED_KEY
    if settings.username:
        return backend_errors.CONFIGURED_LOGIN
    return backend_errors.NO_CREDENTIAL


def refusal_text(response: httpx.Response) -> str:
    """What happened, the API's reason, the next step and the request id (``backend_errors``)."""
    return backend_errors.refusal_text(
        response, request_id=backend_request_id(response), credential=_credential_kind()
    )


def _raise_for_status(response: httpx.Response) -> None:
    try:
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        note_backend_error()
        raise BackendHTTPError(refusal_text(response), request=exc.request, response=response) from None


# ── The web address in place of the API address (issue 990) ──────────────────
#
# People enter the address they open TestLookup at. When what answers there is
# a web page, the API it belongs to is looked for once (``find_api``), without
# any credential, and used from then on.

#: What TESTLOOKUP_API_URL held, once another address is in use; ``None`` while the configured one is.
_entered_api_url: Optional[str] = None
#: How the address in use was learned, in words, for ``health_check`` and ``whoami``.
_address_found_how: Optional[str] = None
#: True when the address passes ``/api`` on to the API but not ``/health``.
_health_routes_missing = False
#: When the API was last looked for and not found (``time.monotonic``), so a wrong address is not searched on every call.
_address_searched_at: Optional[float] = None
#: How long a failed search stands.
ADDRESS_SEARCH_EVERY_SECONDS = 60.0
#: How many times the address in use has changed. A request that failed before a change is simply sent again.
_address_changes = 0
#: One search at a time: a second request that meets the web page waits for the first one's answer.
_address_search = asyncio.Lock()
#: Clients built for an address no longer in use. Kept open: a request sent before the change may still be reading.
_retired_clients: list[httpx.AsyncClient] = []

#: The one sentence for an address that is not the API's and from which the API's could not be worked out.
WHAT_TO_ENTER = (
    "The API's address could not be worked out from it: set TESTLOOKUP_API_URL (the \"TestLookup address\" "
    "field of the Claude Desktop extension) to the address of the TestLookup API, which for Docker Compose on "
    "this computer is http://localhost:8000."
)


def entered_address() -> Optional[str]:
    """The address TESTLOOKUP_API_URL holds when the server uses another one; ``None`` otherwise. No credentials."""
    return None if _entered_api_url is None else api_address(_entered_api_url)


def address_note() -> str:
    """" (worked out from ...)" for the line that shows the API address; empty when it is the configured one."""
    entered = entered_address()
    if entered is None:
        return ""
    return f" (worked out from {entered} in TESTLOOKUP_API_URL: {_address_found_how})"


def health_routes_missing() -> bool:
    """Whether the address in use is a web address that passes on ``/api`` but not ``/health``."""
    return _health_routes_missing


def answered_by_a_web_page(exc: Exception) -> bool:
    """Whether a request was answered by something that is not the API: a page, or a web server's own 404/405."""
    if isinstance(exc, NotTheApi):
        return True
    response = getattr(exc, "response", None)
    if not isinstance(exc, BackendHTTPError) or response is None or response.status_code not in (404, 405):
        return False
    kind = (response.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    return kind == "text/html"


def _use_address(found: find_api.Found) -> None:
    """Send every later request to ``found``. The clients built for the old address are set aside, not closed."""
    global _client, _auth_client, _entered_api_url, _address_found_how, _plain_http_warned, _health_routes_missing
    global _address_changes
    if _entered_api_url is None:
        _entered_api_url = settings.api_url
    _address_found_how = found.how
    _health_routes_missing = False
    settings.api_url = found.address
    _plain_http_warned = False
    _retired_clients.extend(old for old in (_client, _auth_client) if old is not None and not old.is_closed)
    _client = _auth_client = None
    _address_changes += 1


async def _address_corrected(exc: Exception, sent_after: int) -> bool:
    """After an answer that was not the API's: find the API and switch to it. True when the request can be repeated.

    ``sent_after`` is ``_address_changes`` as it was when the request was
    sent: if the address has changed since, another request already found
    the API and this one only has to be repeated.

    False when there is nothing to correct. When the search ran and found no
    API, the error raised says what to enter. A network caller's credential
    is only ever sent to the configured address, so nothing is looked for then.
    """
    if not settings.mcp_find_api_address or not answered_by_a_web_page(exc):
        return False
    if _request_access_token() is not None:
        return False
    async with _address_search:
        return await _search_for_the_api(exc, sent_after)


async def _search_for_the_api(exc: Exception, sent_after: int) -> bool:
    global _address_searched_at, _health_routes_missing
    if _address_changes != sent_after:
        return True
    now = time.monotonic()
    if _address_searched_at is not None and now - _address_searched_at < ADDRESS_SEARCH_EVERY_SECONDS:
        return False
    was = api_address()
    found = await find_api.work_out(settings.api_url, timeout=settings.auth_timeout)
    if found is not None and found.address.rstrip("/") != settings.api_url.rstrip("/"):
        _use_address(found)
        logger.warning(
            "TESTLOOKUP_API_URL holds %s, which answers with a web page. The TestLookup API was found at %s (%s) "
            "and is used from now on. Set TESTLOOKUP_API_URL to that address to skip this search.",
            was, api_address(), found.how,
        )
        return True
    _address_searched_at = now
    if found is not None and not found.health_routes:
        # The web address hands /api to the API: every tool but the health details works through it.
        _health_routes_missing = True
        return False
    if found is not None:
        return False
    what_happened = str(exc)
    for advice in (_NEXT_STEP_UNREACHABLE, _CHECK_THE_ADDRESS, backend_errors.WEB_PAGE_HINT):
        what_happened = what_happened.replace(advice, "").rstrip()
    raise NotTheApi(f"{what_happened} {WHAT_TO_ENTER}", request=getattr(exc, "_request", None)) from exc


def _on_the_api(*, repeat: bool):
    """Wrap a request helper: an answer from a web page starts the search for the API it belongs to.

    A read is sent again to the address found. A request that changes
    something is not: the caller is told that the page answered it, that
    nothing was changed, and to repeat it.
    """

    def wrap(send):
        @functools.wraps(send)
        async def sending(*args: Any, **kwargs: Any) -> Any:
            sent_after = _address_changes
            try:
                return await send(*args, **kwargs)
            except (NotTheApi, BackendHTTPError) as exc:
                if not await _address_corrected(exc, sent_after):
                    raise
                if not repeat:
                    raise NotTheApi(
                        f"{entered_address()} answered this request with a web page, so nothing was changed. The "
                        f"TestLookup API was found at {api_address()} and is used from now on: repeat this call.",
                        request=getattr(exc, "_request", None),
                    ) from exc
            return await send(*args, **kwargs)

        return sending

    return wrap


class ApiPath(str):
    """A backend path built by ``path()``; the only kind the request helpers send.

    ``prefix`` is the fixed text of the template before its first value.
    """

    prefix: str

    def __new__(cls, value: str, prefix: str) -> "ApiPath":
        obj = super().__new__(cls, value)
        obj.prefix = prefix
        return obj


class _UuidSegment:
    __slots__ = ("value",)

    def __init__(self, value: object) -> None:
        self.value = value


def uuid_id(value: object) -> _UuidSegment:
    """Mark a ``path()`` value that the backend route declares as a UUID."""
    return _UuidSegment(value)


def _shown(value: object) -> str:
    text = repr(str(value))
    return text if len(text) <= 60 else text[:57] + "...'"


def _encode_segment(name: str, value: object) -> str:
    if isinstance(value, _UuidSegment):
        try:
            return str(uuid.UUID(str(value.value).strip()))
        except (ValueError, AttributeError, TypeError):
            raise PathArgumentError(
                f"{name} must be a UUID such as 123e4567-e89b-12d3-a456-426614174000, "
                f"but got {_shown(value.value)}. Pass the id exactly as a list or search tool returned it."
            ) from None
    text = "" if value is None else str(value)
    if text.strip() in ("", ".", ".."):
        raise PathArgumentError(
            f"{name} must not be empty, '.' or '..' (got {_shown(text)}). "
            "Pass the id or key exactly as a list tool returned it."
        )
    return quote(text, safe="")


def path(template: str, /, **values: object) -> ApiPath:
    """Build a backend path from a fixed template and caller-supplied values.

    ``path("/api/v1/runs/{run_id}/tests", run_id=uuid_id(run_id))``

    The template is a literal: fixed segments plus ``{name}`` placeholders, each
    a whole segment. Every value is percent-encoded with ``quote(value,
    safe="")``, so ``/``, ``?``, ``#`` and ``%`` in it stay inside its own
    segment; an empty value, ``.`` and ``..`` are refused. Wrap a value in
    ``uuid_id()`` when the backend route takes a UUID: anything else is refused
    here with a message the caller can act on, before any request is sent.
    """
    if not isinstance(template, str) or not template.startswith("/") or template.startswith("//"):
        raise ValueError(f"path template must start with a single '/': {template!r}")
    used: list[str] = []
    built: list[str] = []
    prefix_parts: list[str] = []
    for part in template[1:].split("/"):
        placeholder = _PLACEHOLDER.match(part)
        if placeholder:
            name = placeholder.group(1)
            if name not in values:
                raise ValueError(f"path template {template!r} needs a value for {name!r}")
            if name in used:
                raise ValueError(f"path template {template!r} repeats {name!r}")
            used.append(name)
            built.append(_encode_segment(name, values[name]))
        elif _STATIC_SEGMENT.match(part) and part not in (".", ".."):
            built.append(part)
            if not used:
                prefix_parts.append(part)
        else:
            raise ValueError(
                f"path template {template!r} has a segment that is neither fixed text nor a "
                f"{{name}} placeholder: {part!r}. Pass values as keyword arguments, never inside the template."
            )
    extra = sorted(set(values) - set(used))
    if extra:
        raise ValueError(f"path template {template!r} has no placeholder for {extra}")
    prefix = "/" + "/".join(prefix_parts) + ("/" if used else "")
    return ApiPath("/" + "/".join(built), prefix)


def _checked_path(client: Any, target: object) -> ApiPath:
    """Refuse anything but a ``path()`` result whose final URL stays under its fixed prefix."""
    if not isinstance(target, ApiPath):
        raise TypeError(
            "The backend client only sends paths built with client.path(template, **values). "
            f"Got a plain {type(target).__name__}: {str(target)[:80]!r}."
        )
    text = str(target)
    inside = (
        text.startswith(target.prefix)
        and not text.startswith("//")
        and not any(ch in text for ch in "?#\\")
        and not any(segment in ("", ".", "..") for segment in text[1:].split("/"))
    )
    if inside and isinstance(client, httpx.AsyncClient):
        # What httpx will really send: the base URL joined with the path.
        final = client.build_request("GET", text).url
        base = client.base_url
        base_path = base.raw_path.split(b"?", 1)[0].rstrip(b"/")
        inside = (
            (final.scheme, final.host, final.port) == (base.scheme, base.host, base.port)
            and final.raw_path == base_path + text.encode("ascii")
            and final.raw_path.startswith(base_path + target.prefix.encode("ascii"))
        )
    if not inside:
        raise PathArgumentError(
            f"Refused to send the request: its path would leave {target.prefix!r}. "
            "Pass ids exactly as a list or search tool returned them."
        )
    return target


def _is_loopback(host: str) -> bool:
    name = (host or "").strip("[]").lower()
    if name == "localhost" or name.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except ValueError:
        return False


def warn_if_credentials_leave_in_plain_http() -> None:
    """Log once per process when a login would send the password unencrypted off this machine."""
    global _plain_http_warned
    if _plain_http_warned:
        return
    try:
        url = httpx.URL(settings.api_url)
    except Exception:  # noqa: BLE001 - a malformed URL fails later, with httpx's own message
        return
    if url.scheme == "http" and not _is_loopback(url.host):
        _plain_http_warned = True
        logger.warning(
            "TESTLOOKUP_API_URL is plain http to %s, which is not this machine: the TestLookup "
            "username and password, or the API key, are sent unencrypted and anyone on the network path "
            "can read them. Use an https:// URL. (This warning is logged once per process.)",
            url.host,
        )


def _get_client() -> httpx.AsyncClient:
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(
            base_url=settings.api_url,
            timeout=httpx.Timeout(settings.request_timeout),
        )
    return _client


def _get_auth_client() -> httpx.AsyncClient:
    """Return a bounded, short-timeout client for public authentication paths."""
    global _auth_client
    if _auth_client is None or _auth_client.is_closed:
        _auth_client = httpx.AsyncClient(
            base_url=settings.api_url,
            timeout=httpx.Timeout(settings.auth_timeout),
            limits=httpx.Limits(
                max_connections=settings.auth_max_connections,
                max_keepalive_connections=min(20, settings.auth_max_connections),
            ),
        )
    return _auth_client


@_on_the_api(repeat=True)
async def authenticate() -> Optional[str]:
    """Login for the single-client stdio transport and cache its access token."""
    global _stdio_access_token
    if not settings.username or not settings.password:
        return None

    client = _get_client()
    warn_if_credentials_leave_in_plain_http()
    # Backend expects OAuth2 form-encoded data, not JSON
    resp = await _answered(client.post(
        "/api/v1/auth/login",
        data={"username": settings.username, "password": settings.password},
        headers=outgoing_operation_headers(),
    ))
    _raise_for_status(resp)
    _stdio_access_token = access_token_from_login(_json_body(resp))
    return _stdio_access_token


class LoginNeedsSecondFactor(RuntimeError):
    """The password was accepted but the account needs a second factor (TL-QA-23)."""


def access_token_from_login(body: Any) -> str:
    """The access token of a login answer, or ``LoginNeedsSecondFactor`` with a plain reason.

    The sign-in route has three 200 shapes; two of them (``mfa_required``,
    ``mfa_enrollment_required``) carry no access token. Reading the key blind
    raised ``KeyError: 'access_token'`` out of every tool of such an account.
    """
    body = body if isinstance(body, dict) else {}
    token = body.get("access_token")
    if isinstance(token, str) and token:
        return token
    if body.get("mfa_enrollment_required"):
        raise LoginNeedsSecondFactor(
            "this workspace requires multi-factor authentication and the account has not set it up. "
            "Enrol in the web UI first; a password alone cannot sign this account in here."
        )
    if body.get("mfa_required"):
        raise LoginNeedsSecondFactor(
            "the account has multi-factor authentication, which this password login cannot complete. "
            "Connect over the network transport with that account's own TestLookup bearer token instead."
        )
    raise LoginNeedsSecondFactor("the sign-in answer carried no access token.")


def _request_access_token() -> Optional[str]:
    """Return the SDK-validated token for the current network request, if any."""
    try:
        from mcp.server.auth.middleware.auth_context import get_access_token

        access = get_access_token()
    except (ImportError, LookupError):
        return None
    return access.token if access is not None else None


# ── API keys ──────────────────────────────────────────────────────────────────
#
# A TestLookup API key is ``qai_`` followed by 43 url-safe characters
# (``backend/app/routers/api_keys.py``), and the API takes it only in the
# ``X-API-Key`` header: sent as ``Authorization: Bearer`` it is refused as a
# malformed access token. An assistant connector can only send its credential
# as a bearer value, so the server recognises the prefix and moves the key to
# the header the API reads. Nothing else about the key is decided here: whose
# it is, whether it expired, its project and its scopes are the API's answer.

#: How every TestLookup API key starts. ``tests/test_mcp_api_key_auth.py`` holds this to the backend's.
API_KEY_PREFIX = "qai_"
API_KEY_HEADER = "X-API-Key"


def is_api_key(credential: str) -> bool:
    """Whether a network caller's bearer value is treated as a TestLookup API key.

    Only with ``TESTLOOKUP_MCP_API_KEY_AUTH`` on. With it off the value is
    checked as an access token, which a key can never pass.
    """
    return bool(settings.mcp_api_key_auth) and credential.startswith(API_KEY_PREFIX)


def caller_credential_headers(credential: str) -> dict[str, str]:
    """The header a network caller's credential travels to the API in.

    One function for checking the credential and for every request made with
    it, so a credential is never verified in one header and used in another.
    """
    if is_api_key(credential):
        return {API_KEY_HEADER: credential}
    if is_oauth_token(credential):
        return {"Authorization": f"Bearer {credential}", **resource_proof_headers(credential)}
    return {"Authorization": f"Bearer {credential}"}


# ── OAuth tokens ──────────────────────────────────────────────────────────────
#
# A token an assistant got by signing a person in is good at this server and
# nowhere else. The API therefore takes one only together with a proof that
# this server sent it: an HMAC over the time, this server's address and the
# token, keyed by a secret the two share. ``backend/app/services/oauth/proof.py``
# checks it, and ``tests/test_mcp_oauth_resource.py`` holds the two to one format.

#: How every OAuth access token starts.
OAUTH_TOKEN_PREFIX = "tlat_"
RESOURCE_HEADER = "X-MCP-Resource"
RESOURCE_PROOF_HEADER = "X-MCP-Resource-Proof"
#: What a token signs to make its mark in the proof; the same bytes as in the API.
TOKEN_MARK_LABEL = b"testlookup-mcp-resource-proof"


def is_oauth_token(credential: str) -> bool:
    """Whether a network caller's bearer value is treated as an OAuth token: only with ``TESTLOOKUP_MCP_OAUTH`` on."""
    return bool(settings.mcp_oauth) and credential.startswith(OAUTH_TOKEN_PREFIX)


def resource_proof_headers(token: str) -> dict[str, str]:
    """This server's address, and the proof that it is the one sending ``token``, made for this request."""
    resource = resource_url(settings)
    sent_at = int(time.time())
    mark = hmac.new(token.encode("utf-8"), TOKEN_MARK_LABEL, hashlib.sha256).hexdigest()
    message = f"v1\n{sent_at}\n{resource}\n{mark}"
    mac = hmac.new(settings.mcp_resource_secret.encode("utf-8"), message.encode("utf-8"), hashlib.sha256).hexdigest()
    return {RESOURCE_HEADER: resource, RESOURCE_PROOF_HEADER: f"v1,t={sent_at},mac={mac}"}


async def introspect_oauth_token(token: str) -> Optional[dict[str, Any]]:
    """Ask the API what an OAuth token is worth now, or ``None``. Asked on every request, like the other two."""
    try:
        resp = await _get_auth_client().post(
            "/api/v1/oauth/introspect", data={"token": token}, headers=resource_proof_headers(token)
        )
    except httpx.HTTPError:
        return None
    if resp.status_code != 200:
        # A refused token is answered with 200 and "active": false, so this is the set-up, not the caller.
        logger.warning(
            "The TestLookup API did not accept this MCP server's question about an OAuth token (HTTP %s). Check that "
            "MCP_OAUTH_ENABLED is on there, that MCP_OAUTH_RESOURCES lists %s, that both sides have the same "
            "resource secret, and that the clocks agree.",
            resp.status_code, resource_url(settings),
        )
        return None
    try:
        answer = resp.json()
    except ValueError:
        return None
    return answer if isinstance(answer, dict) else None


async def verify_bearer_token(token: str) -> Optional[dict[str, Any]]:
    """Ask the backend to validate a network caller without using fallback auth."""
    return await _verified_profile({"Authorization": f"Bearer {token}"})


async def verify_api_key(api_key: str) -> Optional[dict[str, Any]]:
    """Ask the backend whose API key this is: no fallback, and no cache.

    ``GET /api/v1/auth/me`` checks the key's hash, its expiry and its owner, and
    a scoped key needs ``project:read`` to pass. Asked on every request, like an
    access token, so a revoked key stops working at once.
    """
    return await _verified_profile({API_KEY_HEADER: api_key})


async def _verified_profile(credential_headers: dict[str, str]) -> Optional[dict[str, Any]]:
    try:
        resp = await _get_auth_client().get("/api/v1/auth/me", headers=credential_headers)
    except httpx.HTTPError:
        return None
    if resp.status_code != 200:
        return None
    try:
        profile = resp.json()
    except ValueError:
        return None
    return profile if isinstance(profile, dict) else None


async def backend_ready() -> bool:
    """Check the authentication authority used by network MCP handshakes."""
    try:
        response = await _get_auth_client().get("/health/ready")
    except httpx.HTTPError:
        return False
    return response.status_code == 200


@_on_the_api(repeat=True)
async def public_health() -> dict[str, Any]:
    """Version and readiness from the two public probes, with no credential.

    ``/health/ready`` answers 503 with the same body when a data store is
    down, so that status is read, not raised.
    """
    client = _get_client()
    merged: dict[str, Any] = {}
    for probe in (path("/health/version"), path("/health/ready")):
        resp = await _answered(client.get(_checked_path(client, probe), headers=outgoing_operation_headers()))
        if resp.status_code not in (200, 503):
            _raise_for_status(resp)
        body = _json_body(resp)
        if isinstance(body, dict):
            merged.update(body)
    return merged


async def _auth_context() -> tuple[dict[str, str], bool]:
    """Return headers plus whether their credential is fixed.

    Fixed means a 401 is final: a network caller's own credential, or the API
    key stdio was configured with. Only the stdio password login is repeated.
    """
    request_token = _request_access_token()
    if request_token is not None:
        return {**outgoing_operation_headers(), **caller_credential_headers(request_token)}, True

    if settings.api_key:
        # stdio with a configured key: nothing to log in to and nothing to renew.
        warn_if_credentials_leave_in_plain_http()
        return {**outgoing_operation_headers(), API_KEY_HEADER: settings.api_key}, True

    global _stdio_access_token
    if _stdio_access_token is None and settings.username:
        await authenticate()
    headers = (
        {"Authorization": f"Bearer {_stdio_access_token}"}
        if _stdio_access_token
        else {}
    )
    return {**outgoing_operation_headers(), **headers}, False


async def _auth_headers() -> dict[str, str]:
    headers, _ = await _auth_context()
    return headers


def _clean_params(params: Optional[dict]) -> Optional[dict]:
    """Strip None values so they are not sent as query params."""
    if not params:
        return None
    return {k: v for k, v in params.items() if v is not None}


def _with_extra_headers(headers: dict[str, str], extra_headers: Optional[dict]) -> dict:
    """HTTP header names are case-insensitive; credentials remain auth-owned."""
    protected = {"authorization", "x-api-key", *(name.lower() for name in headers)}
    extras = {name: value for name, value in (extra_headers or {}).items() if name.lower() not in protected}
    return {**extras, **headers}


@_on_the_api(repeat=True)
async def get(path: ApiPath, params: Optional[dict] = None) -> Any:
    client = _get_client()
    path = _checked_path(client, path)
    headers, caller_scoped = await _auth_context()
    resp = await _answered(client.get(path, params=_clean_params(params), headers=headers))

    if resp.status_code == 401 and not caller_scoped and settings.username:
        global _stdio_access_token
        _stdio_access_token = None
        headers, _ = await _auth_context()
        resp = await _answered(client.get(path, params=_clean_params(params), headers=headers))

    _raise_for_status(resp)
    _last_total.set(_header_total(resp))
    return _json_body(resp)


#: ``X-Total-Count`` of this task's most recent ``get`` (a bare-list route's
#: number of matches), or ``None`` when the answer carried none.
_last_total: contextvars.ContextVar[Optional[int]] = contextvars.ContextVar("testlookup_last_total", default=None)


def _header_total(resp: httpx.Response) -> Optional[int]:
    raw = resp.headers.get("X-Total-Count")
    return int(raw) if raw is not None and raw.isdigit() else None


async def get_with_total(path: ApiPath, params: Optional[dict] = None) -> tuple[Any, Optional[int]]:
    """``get``, plus the ``X-Total-Count`` the route sent (``None`` when it sent none).

    For routes whose body is a bare list cut at a limit: the header is how
    many rows matched, so a tool can say "50 of 120" instead of counting its page.
    """
    _last_total.set(None)
    body = await get(path, params)
    return body, _last_total.get()


class ReadOnlyMode(_ToolError, RuntimeError):
    """A write was asked for while ``TESTLOOKUP_MCP_READ_ONLY`` is on.

    A tool error, because the SDK replaces the message of any other exception
    a tool lets through with "Error executing tool ...".
    """


#: POSTs that only read: ``(prefix of the path, its ending)``. Verifying a
#: compliance pack checks its signature and stores nothing.
READ_ONLY_POSTS: tuple[tuple[str, str], ...] = (("/api/v1/compliance-packs/", "/verify"),)


def _refuse_write_in_read_only(method: str, path: object) -> None:
    """Refuse a changing request before it is sent when the server is read-only.

    Enforced here, on the four helpers every tool sends a write through, so a
    tool does not have to remember it and a new tool cannot forget it.
    """
    if not settings.mcp_read_only:
        return
    text = str(path)
    if method == "POST" and any(text.startswith(start) and text.endswith(end) for start, end in READ_ONLY_POSTS):
        return
    raise ReadOnlyMode(
        "This TestLookup MCP server is read-only (TESTLOOKUP_MCP_READ_ONLY, or Read only in the settings of the "
        "Claude Desktop extension): nothing was sent and nothing was changed. Ask whoever runs the server, or make "
        "the change in TestLookup."
    )


@_on_the_api(repeat=False)
async def post(
    path: ApiPath,
    json_body: Optional[dict] = None,
    params: Optional[dict] = None,
    extra_headers: Optional[dict] = None,
) -> Any:
    """POST with the caller's auth. ``extra_headers`` (e.g. Idempotency-Key)
    are sent too, but can never override the auth headers."""
    _refuse_write_in_read_only("POST", path)
    client = _get_client()
    path = _checked_path(client, path)
    headers, caller_scoped = await _auth_context()
    resp = await _answered(client.post(
        path, json=json_body, params=_clean_params(params), headers=_with_extra_headers(headers, extra_headers),
    ))

    if resp.status_code == 401 and not caller_scoped and settings.username:
        global _stdio_access_token
        _stdio_access_token = None
        headers, _ = await _auth_context()
        resp = await _answered(client.post(
            path, json=json_body, params=_clean_params(params), headers=_with_extra_headers(headers, extra_headers),
        ))

    _raise_for_status(resp)
    # Handle 204 No Content responses (empty body) gracefully.
    if resp.status_code == 204 or not resp.content:
        return None
    return _json_body(resp)


@_on_the_api(repeat=False)
async def patch(
    path: ApiPath,
    json_body: Optional[dict] = None,
    extra_headers: Optional[dict] = None,
) -> Any:
    """PATCH helper — identical 401-retry semantics as ``post``."""
    _refuse_write_in_read_only("PATCH", path)
    client = _get_client()
    path = _checked_path(client, path)
    headers, caller_scoped = await _auth_context()
    resp = await _answered(client.patch(
        path, json=json_body, headers=_with_extra_headers(headers, extra_headers)
    ))

    if resp.status_code == 401 and not caller_scoped and settings.username:
        global _stdio_access_token
        _stdio_access_token = None
        headers, _ = await _auth_context()
        resp = await _answered(client.patch(
            path, json=json_body, headers=_with_extra_headers(headers, extra_headers)
        ))

    _raise_for_status(resp)
    if resp.status_code == 204 or not resp.content:
        return None
    return _json_body(resp)


@_on_the_api(repeat=False)
async def put(
    path: ApiPath,
    json_body: Optional[dict] = None,
    extra_headers: Optional[dict] = None,
) -> Any:
    """PUT helper — used by config upserts (feature flags, quotas)."""
    _refuse_write_in_read_only("PUT", path)
    client = _get_client()
    path = _checked_path(client, path)
    headers, caller_scoped = await _auth_context()
    resp = await _answered(client.put(
        path, json=json_body, headers=_with_extra_headers(headers, extra_headers)
    ))

    if resp.status_code == 401 and not caller_scoped and settings.username:
        global _stdio_access_token
        _stdio_access_token = None
        headers, _ = await _auth_context()
        resp = await _answered(client.put(
            path, json=json_body, headers=_with_extra_headers(headers, extra_headers)
        ))

    _raise_for_status(resp)
    if resp.status_code == 204 or not resp.content:
        return None
    return _json_body(resp)


def error_text(exc: Exception) -> str:
    """One line for a tool that answers in text: the backend's reason, never the request URL.

    ``str(exc)`` on an HTTP error is httpx's status line plus the backend URL,
    and leaves out the ``detail`` that says why (a 409's state conflict, a
    403's missing role). This keeps the status and the reason.
    """
    payload = error_payload(exc)
    status = payload.get("status_code")
    detail = payload.get("detail")
    if isinstance(detail, (dict, list)):
        detail = str(detail)[:500]
    if status:
        text = f"HTTP {status}" + (f": {detail}" if detail else "")
        if isinstance(exc, BackendHTTPError):
            # A refusal this client raised: add what to do about it (issue 983).
            said = backend_errors.reason(exc.response)
            step = backend_errors.next_step(status, said, payload.get("retry_after_seconds"), _credential_kind())
            text += f"{'' if text.endswith(('.', '!', '?')) else '.'} Next step: {step}"
        return text + (f" [request_id={payload['request_id']}]" if payload.get("request_id") else "")
    said = " ".join(str(part) for part in (payload.get("error"), detail) if part)
    return said or type(exc).__name__


def error_payload(exc: Exception) -> dict[str, Any]:
    """Normalize an HTTP/client error into a structured result dict.

    Write tools return dicts (never bare strings) so agents can branch on
    ``ok`` and surface the backend's ``detail`` message — which carries the
    server-side RBAC verdict (403), state-machine conflicts (409), and
    validation errors (422) — instead of a stack trace.
    """
    payload: dict[str, Any] = {"ok": False, "error": str(exc)}
    if isinstance(exc, ReadOnlyMode):
        payload["code"] = "read_only"
    if isinstance(exc, httpx.HTTPError):
        mark_backend_failure()
    if isinstance(exc, httpx.TimeoutException):
        # TL-QA-22: httpx timeouts have an empty message, so this read
        # ``error: ""``. A timed-out write may still have been applied.
        payload.update(
            code="timeout",
            # ``BackendTimeout`` already says where, why and what to check.
            error=str(exc) if isinstance(exc, BackendTimeout)
            else f"The TestLookup API did not answer in time ({type(exc).__name__}).",
            detail="No answer was received. If this was a write it may or may not have been applied: "
            "read the record back before retrying.",
        )
    elif isinstance(exc, httpx.TransportError):
        payload.update(
            code="unreachable",
            error=str(exc) or f"The TestLookup API could not be reached ({type(exc).__name__}).",
        )
    if isinstance(exc, httpx.HTTPStatusError):
        payload["status_code"] = exc.response.status_code
        request_id = backend_request_id(exc.response)
        if request_id:
            payload["request_id"] = request_id
        if exc.response.status_code == 429 or exc.response.status_code >= 500:
            wait = backend_errors.retry_after_seconds(exc.response)
            if wait is not None:
                payload["retry_after_seconds"] = wait
        try:
            detail = exc.response.json().get("detail")
        except Exception:
            detail = exc.response.text[:500] or None
        if detail is not None:
            payload["detail"] = detail
    return payload


@_on_the_api(repeat=False)
async def delete(path: ApiPath) -> None:
    """DELETE helper — most endpoints return 204 No Content."""
    _refuse_write_in_read_only("DELETE", path)
    client = _get_client()
    path = _checked_path(client, path)
    headers, caller_scoped = await _auth_context()
    resp = await _answered(client.delete(path, headers=headers))

    if resp.status_code == 401 and not caller_scoped and settings.username:
        global _stdio_access_token
        _stdio_access_token = None
        headers, _ = await _auth_context()
        resp = await _answered(client.delete(path, headers=headers))

    _raise_for_status(resp)
    return None
