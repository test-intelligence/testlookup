"""Shared HTTP client — handles auth injection, retries, and error mapping."""
import ipaddress
import os
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from typing import Any, Optional

from testlookup_cli import output
from testlookup_cli.config import SOURCE_DEFAULT, get_profile, save_profile
from testlookup_cli.errors import (
    CLIError, SentCredential, map_http_error, map_connection_error, response_request_id, url_scheme_error,
    EXIT_AUTH, EXIT_ERROR,
)


_MAX_BODY_SNIPPET = 160
#: Fields named from a 422 that lists several.
_MAX_FIELD_ERRORS = 5


def _field_errors(detail: Any) -> str:
    """A request-validation answer as text: ``title: String should have at least 3 characters``.

    FastAPI answers 422 with a list of ``{"loc", "msg", "input", ...}``. Printed as it
    is, the reason was somewhere inside a Python list; ``input`` also repeats
    what was sent. ``""`` when ``detail`` is not such a list.
    """
    if not isinstance(detail, list) or not detail:
        return ""
    said = []
    for error in detail[:_MAX_FIELD_ERRORS]:
        if not isinstance(error, dict) or not isinstance(error.get("msg"), str):
            return ""
        where = ".".join(str(part) for part in error.get("loc") or [] if part not in ("body", "query", "path"))
        reason = error["msg"].removeprefix("Value error, ")
        said.append(f"{where}: {reason}" if where else reason)
    more = len(detail) - len(said)
    return "; ".join(said) + (f"; and {more} more" if more else "")


def _error_body_snippet(resp: httpx.Response) -> str:
    """A short, readable fragment of a non-JSON error body.

    Errors that never reach the application have no ``detail`` field, because
    nothing in the app produced them. A reverse proxy answers instead, in plain
    text — and that text is usually the entire diagnosis.

    Found by fault injection: scaling Redis to zero made every backend replica
    fail its ``/health/ready`` probe, Kubernetes pulled them from the Service,
    and Traefik answered ``503 no available server``. The CLI reported
    ``Server error (503).`` and dropped the only words that explained it. The
    operator is then told the server erred, but not that there was no server.

    HTML pages are skipped — dumping a proxy's error page into a terminal is
    noise, not information — and the text is collapsed and capped so a long
    body cannot swamp the message.
    """
    try:
        body = (resp.text or "").strip()
    except Exception:  # a streamed/consumed body has no .text
        return ""
    if not body or body.startswith("<"):
        return ""
    body = " ".join(body.split())
    if len(body) > _MAX_BODY_SNIPPET:
        body = body[:_MAX_BODY_SNIPPET].rstrip() + "…"
    return body


def read_detail(resp: httpx.Response) -> tuple[str, Any, str]:
    """An error answer's reason as ``(text, raw detail, sentence)``; never raises.

    ``text`` is what to print: a structured refusal's own sentence, else a 422
    list worded field by field (:func:`_field_errors`), else the ``detail`` as
    text, else a snippet of a non-JSON body. ``sentence`` is set only for the
    first of those. One reader for every command (``upload`` printed the raw
    Python list of a 422; issue 983).
    """
    detail = ""
    raw_detail: Any = None
    sentence = ""
    try:
        payload = resp.json()
        if isinstance(payload, dict):
            raw_detail = payload.get("detail")
            # A structured refusal ``{"code", "message"}`` (W22 retention, W24
            # project export / import) is a complete sentence written for the
            # person: it is printed as it is (no "Server error (409)." prefix,
            # never a dict repr); the exit code is still the status's.
            if isinstance(raw_detail, dict) and isinstance(raw_detail.get("message"), str):
                sentence = raw_detail["message"]
            detail = sentence or _field_errors(raw_detail) or str(raw_detail or "")
    except Exception:
        pass
    if not detail:
        detail = _error_body_snippet(resp)
    return str(detail), raw_detail, sentence


def _raise_for_status(resp: httpx.Response, credential: Optional[SentCredential] = None) -> None:
    """Map a >=400 response to a ``CLIError``, surfacing the server's ``detail``.

    ``credential`` (:func:`sent_credential`) lets a 401 say which credential
    was refused instead of one sentence for every case.

    Both ``request`` and ``download`` route their status-error path through this
    one helper so they cannot drift. The ``detail`` is what turns a bare
    ``Not found.`` into an actionable message — a wrong run id, a project the key
    can't reach, a report asked for before its run completed — at exactly the
    moment a self-hoster needs to know *why* the call failed. A non-JSON or
    non-object error body falls back to a trimmed snippet of the raw body
    (:func:`_error_body_snippet`) — see there for why that matters.
    """
    if resp.status_code < 400:
        return
    detail, raw_detail, sentence = read_detail(resp)
    mapped = map_http_error(resp.status_code, str(detail), credential=credential)
    raise APIError(sentence or str(mapped), mapped.exit_code, resp.status_code, detail=raw_detail, request_id=response_request_id(resp))


def _json_body(resp: httpx.Response) -> Any:
    """The JSON body of a successful answer, or a ``CLIError`` saying it is not JSON.

    A wrong URL often reaches a web server that answers 200 with an HTML page:
    the web app's ``index.html``, which its nginx serves for any unknown path,
    or a proxy's login page. ``resp.json()`` then raised ``JSONDecodeError``,
    which no command catches, so ``testlookup doctor`` (the command meant for a
    slightly wrong URL) printed a traceback (D-117).
    """
    try:
        return resp.json()
    except ValueError:
        content_type = (resp.headers.get("content-type") or "").split(";")[0].strip() or "unknown"
        raise CLIError(
            f"The server answered {resp.status_code} with a {content_type} page that is not JSON. The URL may "
            "point at the web app or a proxy rather than the TestLookup API; check the "
            "profile URL (testlookup auth login --url <url>) or TESTLOOKUP_URL.",
            request_id=response_request_id(resp),
        ) from None


class APIError(CLIError):
    """A ``CLIError`` from an HTTP answer that keeps the server's raw ``detail``.

    Same message and exit code as ``map_http_error``; ``detail`` lets a command
    act on a structured refusal (``projects export`` follows the running job a
    409 ``export_running`` names) without parsing the message.
    """

    def __init__(self, message: str, exit_code: int, status_code: int, *, detail: Any = None, request_id: object = None):
        super().__init__(message, exit_code, status_code, request_id=request_id)
        self.detail = detail


def is_plain_http_to_another_host(base_url: str) -> bool:
    """True for an ``http://`` URL whose host is not this machine.

    Loopback is ``localhost``, a name ending in ``.localhost``, ``127.0.0.0/8``
    and ``::1``: nothing leaves the machine, so plain HTTP is fine there.
    """
    try:
        parts = urlsplit(base_url or "")
        host = (parts.hostname or "").lower()
    except ValueError:
        return False
    if parts.scheme.lower() != "http" or not host:
        return False
    if host == "localhost" or host.endswith(".localhost"):
        return False
    try:
        return not ipaddress.ip_address(host).is_loopback
    except ValueError:
        return True


#: Hosts already warned about, so one command prints the warning once.
_plain_http_warned: set[str] = set()


def warn_if_plain_http(base_url: str) -> None:
    """Warn (once per host, on stderr) before a credential goes out over plain HTTP.

    A warning, not a refusal: an internal network without TLS still works.
    """
    if not is_plain_http_to_another_host(base_url):
        return
    host = (urlsplit(base_url).hostname or "").lower()
    if host in _plain_http_warned:
        return
    _plain_http_warned.add(host)
    output.print_warning(
        f"Sending credentials to {host} over plain HTTP: anyone on the network "
        "path can read them. Use an https:// URL."
    )


def _build_headers(profile: dict) -> dict[str, str]:
    """Build auth headers from the active profile."""
    auth_type = profile.get("auth_type", "jwt")
    headers: dict[str, str] = {}
    if auth_type == "api_key" and profile.get("api_key"):
        headers = {"X-API-Key": profile["api_key"]}
    elif profile.get("access_token"):
        headers = {"Authorization": f"Bearer {profile['access_token']}"}
    if headers:
        warn_if_plain_http(profile.get("url", ""))
    return headers


def _connection_error(exc: Exception, base_url: str, profile: dict) -> CLIError:
    """``map_connection_error``, with the setup hint when ``profile`` is the unconfigured default."""
    return map_connection_error(exc, base_url, unconfigured=profile.get("source") == SOURCE_DEFAULT)


#: An API key shorter than this is never echoed, not even its last four characters.
_MIN_KEY_LENGTH_FOR_TAIL = 12


def sent_credential(profile: dict, headers: dict[str, str]) -> SentCredential:
    """What ``headers`` carried, read from the headers themselves, and where it came from.

    The headers are the truth about what was sent: ``_build_headers`` sends an
    API key only for an ``api_key`` profile that has one, else the access token
    ``auth login`` saved, else nothing. A profile that is not saved (``source``
    is set by ``config.get_profile``) took its key from ``TESTLOOKUP_API_KEY``,
    or from ``TESTLOOKUP_TOKEN`` (``credential_var`` then names it).
    """
    names = {str(name).lower() for name in headers}
    saved_name = "" if profile.get("source") else str(profile.get("name") or "")
    variable = str(profile.get("credential_var") or "TESTLOOKUP_API_KEY") if profile.get("source") else ""
    if "x-api-key" in names:
        key = str(profile.get("api_key") or "")
        tail = key[-4:] if len(key) >= _MIN_KEY_LENGTH_FOR_TAIL else ""
        return SentCredential("api_key", variable or saved_name, tail)
    if "authorization" in names:
        # A bearer token from TESTLOOKUP_TOKEN is not a saved login: name the variable.
        return SentCredential("session", variable if profile.get("credential_var") else saved_name)
    return SentCredential("none", saved_name)


async def request(
    method: str,
    path: str,
    *,
    profile_name: Optional[str] = None,
    params: Optional[dict] = None,
    json_body: Optional[dict] = None,
    timeout: float = 30.0,
    raise_for_status: bool = True,
    profile: Optional[dict] = None,
) -> Any:
    """Make an authenticated HTTP request to the TestLookup API.

    ``profile`` is for a server address and key that are not saved yet
    (``testlookup init``, ``auth login --api-key`` check them before saving);
    every other caller names the profile and it is loaded here.

    ``raise_for_status`` defaults to ``True`` — a >=400 response maps to a
    ``CLIError`` via :func:`_raise_for_status`. Pass ``False`` for an endpoint
    whose error status carries a *body worth reading*: ``GET /health/ready``
    answers ``503`` with a per-dependency ``checks`` object naming which of
    PostgreSQL / MongoDB / Redis is down. Collapsing that to ``"Server error
    (503)."`` throws away the one thing the caller needs, so ``health`` reads the
    body instead and decides the exit code itself. A non-JSON error body (e.g. a
    reverse proxy's HTML 502) still maps to a clean ``CLIError`` rather than
    crashing on ``resp.json()``.
    """
    if profile is None:
        profile = get_profile(profile_name)
    base_url = profile.get("url", "http://localhost:8000").rstrip("/")
    url = f"{base_url}{path}"
    headers = _build_headers(profile)

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.request(method, url, headers=headers, params=params, json=json_body)

            # Auto-refresh JWT on 401 if refresh token available
            if resp.status_code == 401 and profile.get("auth_type") == "jwt" and profile.get("refresh_token"):
                refreshed = await _try_refresh(client, base_url, profile, profile_name)
                if refreshed:
                    headers = _build_headers(profile)
                    resp = await client.request(method, url, headers=headers, params=params, json=json_body)

            if raise_for_status:
                _raise_for_status(resp, sent_credential(profile, headers))
            elif resp.status_code >= 400:
                # Keep an expected error body (a 503 /health/ready naming the
                # down dependency) instead of raising, but a non-JSON error body
                # still becomes a clean CLIError rather than crashing below.
                try:
                    return resp.json()
                except Exception:
                    _raise_for_status(resp, sent_credential(profile, headers))
                    raise

            if resp.status_code == 204:
                return None
            return _json_body(resp)
    except httpx.RequestError as exc:
        # Server unreachable / DNS failure / client-side timeout — no HTTP
        # response ever arrived, so map_http_error can't classify it. Surface an
        # actionable hint instead of a raw transport traceback.
        raise _connection_error(exc, base_url, profile) from exc


async def download(
    path: str,
    *,
    profile_name: Optional[str] = None,
    params: Optional[dict] = None,
    timeout: float = 60.0,
) -> bytes:
    """Download binary content (e.g., PDF reports)."""
    profile = get_profile(profile_name)
    base_url = profile.get("url", "http://localhost:8000").rstrip("/")
    url = f"{base_url}{path}"
    headers = _build_headers(profile)

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.get(url, headers=headers, params=params)
            _raise_for_status(resp, sent_credential(profile, headers))
            return resp.content
    except httpx.RequestError as exc:
        raise _connection_error(exc, base_url, profile) from exc


_STREAM_CHUNK = 1024 * 1024


async def download_to_file(
    path: str,
    dest: Path,
    *,
    profile_name: Optional[str] = None,
    timeout: float = 300.0,
) -> int:
    """Stream a binary answer to ``dest`` in chunks; returns the bytes written.

    ``download`` returns the whole body (fine for a PDF); a 50 MB project
    export is streamed instead (W24). The bytes go to ``<dest>.part`` and are
    renamed onto ``dest`` only once complete, so a failed or interrupted
    download never leaves a truncated ZIP behind under the real name. A >= 400
    answer is read whole (it is a small JSON refusal) and mapped like every
    other call.
    """
    profile = get_profile(profile_name)
    base_url = profile.get("url", "http://localhost:8000").rstrip("/")
    url = f"{base_url}{path}"
    headers = _build_headers(profile)
    partial = dest.with_name(dest.name + ".part")
    written = 0
    try:
        async with httpx.AsyncClient(timeout=timeout) as http:
            async with http.stream("GET", url, headers=headers) as resp:
                if resp.status_code >= 400:
                    await resp.aread()
                    _raise_for_status(resp, sent_credential(profile, headers))
                with open(partial, "wb") as fh:
                    async for chunk in resp.aiter_bytes(_STREAM_CHUNK):
                        fh.write(chunk)
                        written += len(chunk)
        os.replace(partial, dest)
    except httpx.RequestError as exc:
        raise _connection_error(exc, base_url, profile) from exc
    finally:
        if partial.exists():
            partial.unlink()
    return written


async def upload_file(
    path: str,
    file: Path,
    fields: dict[str, str],
    *,
    profile_name: Optional[str] = None,
    timeout: float = 300.0,
    params: Optional[dict] = None,
    content_type: str = "application/zip",
) -> Any:
    """``multipart/form-data`` POST of one file plus text ``fields``; returns the JSON body.

    The file is re-opened for the one retry an expired JWT earns (a retry must
    send the whole file again), like ``upload``'s ingest path.
    """
    profile = get_profile(profile_name)
    base_url = profile.get("url", "http://localhost:8000").rstrip("/")
    url = f"{base_url}{path}"
    headers = _build_headers(profile)
    try:
        async with httpx.AsyncClient(timeout=timeout) as http:
            for attempt in (1, 2):
                with open(file, "rb") as fh:
                    resp = await http.post(
                        url, headers=headers, params=params, data=fields,
                        files={"file": (file.name, fh, content_type)},
                    )
                if (
                    attempt == 1 and resp.status_code == 401 and profile.get("auth_type") == "jwt"
                    and profile.get("refresh_token") and await _try_refresh(http, base_url, profile, profile_name)
                ):
                    headers = _build_headers(profile)
                    continue
                break
            _raise_for_status(resp, sent_credential(profile, headers))
            return _json_body(resp)
    except httpx.RequestError as exc:
        raise _connection_error(exc, base_url, profile) from exc


# ── W30 ADM-05 phase 2: the parted import upload (files over 50 MB, up to 2 GB) ──
# Every path is written IN FULL (tests/regression/test_cli_and_mcp_wire_contract.py reads the literals).


async def start_upload(start: dict[str, Any], *, profile_name: Optional[str] = None) -> Any:
    """``POST /api/v1/project-imports/uploads`` — 201 a new ``uploading`` job, or 200 the token's existing job."""
    return await request("POST", "/api/v1/project-imports/uploads", json_body=start, profile_name=profile_name)


async def upload_part(
    job_id: str,
    part: int,
    data: bytes,
    sha256: str,
    *,
    profile_name: Optional[str] = None,
    timeout: float = 300.0,
) -> Any:
    """``PUT …/parts/{part}``: one raw ``application/octet-stream`` body (≤ 32 MB) with ``X-Part-Sha256``.

    The caller reads ONE part from disk at a time, so the CLI never holds more
    than one part in memory. An expired JWT earns one retry with the same bytes.
    """
    profile = get_profile(profile_name)
    base_url = profile.get("url", "http://localhost:8000").rstrip("/")
    path = f"/api/v1/project-imports/uploads/{job_id}/parts/{part}"
    url = f"{base_url}{path}"
    try:
        async with httpx.AsyncClient(timeout=timeout) as http:
            for attempt in (1, 2):
                headers = {
                    **_build_headers(profile),
                    "Content-Type": "application/octet-stream",
                    "X-Part-Sha256": sha256,
                }
                resp = await http.put(url, headers=headers, content=data)
                if (
                    attempt == 1 and resp.status_code == 401 and profile.get("auth_type") == "jwt"
                    and profile.get("refresh_token") and await _try_refresh(http, base_url, profile, profile_name)
                ):
                    continue
                break
            _raise_for_status(resp, sent_credential(profile, headers))
            return _json_body(resp)
    except httpx.RequestError as exc:
        raise _connection_error(exc, base_url, profile) from exc


async def complete_upload(job_id: str, *, profile_name: Optional[str] = None) -> Any:
    """``POST …/complete`` — 202 the job ``queued`` (200 when it already was); 409 names missing parts."""
    return await request(
        "POST", f"/api/v1/project-imports/uploads/{job_id}/complete", profile_name=profile_name,
    )


async def _try_refresh(client: httpx.AsyncClient, base_url: str, profile: dict, profile_name: Optional[str]) -> bool:
    """Attempt to refresh the JWT access token."""
    try:
        resp = await client.post(
            f"{base_url}/api/v1/auth/refresh",
            json={"refresh_token": profile["refresh_token"]},
        )
        if resp.status_code == 200:
            data = resp.json()
            profile["access_token"] = data["access_token"]
            if data.get("refresh_token"):
                profile["refresh_token"] = data["refresh_token"]
            name = profile_name or profile.get("name", "default")
            save_profile(name, profile)
            return True
    except Exception:
        pass
    return False


async def logout(base_url: str, access_token: Optional[str], refresh_token: Optional[str] = None) -> None:
    """End the session on the server: ``POST /api/v1/auth/logout``.

    The server revokes the access token and every refresh token of the user,
    so a refresh token copied from ``profiles.json`` earlier stops working.
    An access token that has already expired is refused with 401; the refresh
    token is then traded once for a new access token so the session can still
    be ended. Raises ``CLIError`` when the server could not be told.
    """
    base = (base_url or "").rstrip("/")
    warn_if_plain_http(base)
    try:
        async with httpx.AsyncClient(timeout=15.0) as http:
            resp = None
            if access_token:
                resp = await http.post(
                    f"{base}/api/v1/auth/logout",
                    headers={"Authorization": f"Bearer {access_token}"},
                )
            if (resp is None or resp.status_code == 401) and refresh_token:
                refreshed = await http.post(
                    f"{base}/api/v1/auth/refresh", json={"refresh_token": refresh_token},
                )
                new_token = refreshed.json().get("access_token") if refreshed.status_code == 200 else None
                if new_token:
                    resp = await http.post(
                        f"{base}/api/v1/auth/logout",
                        headers={"Authorization": f"Bearer {new_token}"},
                    )
                elif resp is None:
                    resp = refreshed
            if resp is None:
                raise CLIError("No token to end the session with", EXIT_AUTH)
            _raise_for_status(resp)
    except httpx.RequestError as exc:
        raise map_connection_error(exc, base) from exc


def _retry_wait(resp: httpx.Response) -> str:
    """``Wait 30 seconds`` from a ``Retry-After`` in seconds; a general wait when the server gave none."""
    headers = getattr(resp, "headers", None) or {}
    try:
        seconds = int(float(str(headers.get("Retry-After", "")).strip()))
    except (ValueError, AttributeError, OverflowError):
        seconds = 0
    if seconds > 0:
        return f"Wait {seconds} second{'' if seconds == 1 else 's'}"
    return "Wait a few minutes"


def _login_error(resp: httpx.Response, base_url: str) -> CLIError:
    """Why ``auth login`` was refused: a wrong password, a limit and a server fault read differently (issue 983)."""
    status = resp.status_code
    reason = read_detail(resp)[0].strip()
    said = f" The server said: {reason}" + ("" if reason.endswith((".", "!", "?")) else ".") if reason else ""
    request_id = response_request_id(resp)
    if status == 401:
        return CLIError(
            "Login failed: the username or password is wrong. Check them and run 'testlookup auth login' again.",
            EXIT_AUTH, status, request_id=request_id,
        )
    if status == 429:
        return CLIError(
            f"Login failed: too many login attempts.{said} {_retry_wait(resp)}, then run "
            "'testlookup auth login' again. Your username and password were not checked.",
            EXIT_ERROR, status, request_id=request_id,
        )
    if status >= 500:
        return CLIError(
            f"Login failed: the TestLookup server at {base_url} had an error (HTTP {status}).{said} "
            "Your username and password were not checked. Try again in a moment; if it keeps failing, "
            "run 'testlookup health' or ask whoever runs the server.",
            EXIT_ERROR, status, request_id=request_id,
        )
    if status == 403:
        return CLIError(
            f"Login failed: the server refused this account.{said} Ask a TestLookup administrator.",
            EXIT_AUTH, status, request_id=request_id,
        )
    return CLIError(
        f"Login failed: {base_url} did not accept the login request (HTTP {status}).{said} "
        "Check that the URL is the TestLookup API and not the web app or another service.",
        EXIT_AUTH, status, request_id=request_id,
    )


async def login(base_url: str, username: str, password: str, *, unconfigured: bool = False) -> dict:
    """Authenticate and return tokens.

    Raises ``CLIError``: the connection message every command uses when the
    server cannot be reached (``unconfigured`` adds the setup hint), a URL with
    no scheme before anything is sent, else :func:`_login_error`.
    """
    base = (base_url or "").strip().rstrip("/")
    try:
        parts = urlsplit(base)
        full = parts.scheme.lower() in ("http", "https") and bool(parts.hostname)
    except ValueError:
        full = False
    if not full:
        raise url_scheme_error(base)
    warn_if_plain_http(base)
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            # The endpoint is OAuth2PasswordRequestForm — form-encoded only.
            # Posting json= returns 422, which this function then reported as
            # "check username and password", blaming the user for a protocol
            # mismatch.
            resp = await client.post(
                f"{base}/api/v1/auth/login",
                data={"username": username, "password": password},
            )
    except httpx.RequestError as exc:
        raise map_connection_error(exc, base, unconfigured=unconfigured) from exc
    if resp.status_code != 200:
        raise _login_error(resp, base)
    return _json_body(resp)
