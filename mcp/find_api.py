"""Work out the address of the TestLookup API from the address of its web page (issue 990).

People are asked for "the TestLookup address" and enter the one they open in
a browser. Often that is right: the production web server passes ``/api/`` and
``/health/`` on to the API, so the web address is an API address. Two setups
differ, and there the server used to answer every tool with "not the
TestLookup API":

* a web build that calls the API at another origin (``VITE_API_BASE_URL``).
  The build writes that origin into the page's ``connect-src`` policy
  (``frontend/src/lib/cspConnectSources.ts``), so the page itself says where
  the API is;
* the Docker Compose stack, where the page is on port 3000 and the API on port
  8000 of the same machine, and the page's server passes on ``/api`` but not
  ``/health``.

``work_out`` is asked only after a request was answered by something that is
not the API (``client``). It sends no credential, and it accepts an address
only when that address answers the API's public ``/health/version`` probe with
the probe's JSON. Where nothing answers so, it returns ``None`` and the caller
says in one sentence what to enter.

An address the page names is trusted no further than the page is: it must be
``https``, or on the same host as the address that was entered, and an
``https`` address is never exchanged for a plain ``http`` one.
"""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from typing import Optional

import httpx

#: The API's public build-identity probe (``backend/app/routers/health.py``): no sign-in, no dependency checks.
PROBE = "/health/version"
#: What the probe's answer always carries.
PROBE_KEYS = ("status", "service", "version")
#: A route that needs a sign-in. Asked without one, the API refuses in JSON; a web server answers with its page.
SIGNED_IN_ROUTE = "/api/v1/auth/me"
#: The port the Docker Compose stack publishes the API on (``docker-compose.yml``).
COMPOSE_API_PORT = 8000
#: The most of a page that is read to find its policy.
PAGE_BYTES = 256_000
#: The most addresses a page may name that are tried.
HINTS_TRIED = 3

_POLICY_TAG = re.compile(r"<meta\b[^>]*http-equiv\s*=\s*[\"']Content-Security-Policy[\"'][^>]*>", re.IGNORECASE)
_CONTENT = re.compile(r"content\s*=\s*\"([^\"]*)\"", re.IGNORECASE)
_HOST_NAME = re.compile(r"[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?")


@dataclass(frozen=True)
class Found:
    """Where the API is, how that was learned, and whether its health routes answer there."""

    address: str
    how: str
    health_routes: bool = True


def _is_loopback(host: str) -> bool:
    name = (host or "").strip("[]").lower()
    if name == "localhost" or name.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except ValueError:
        return False


def _is_host(host: str) -> bool:
    """A host name or an IP address, and nothing httpx had to escape to read."""
    if _HOST_NAME.fullmatch(host or ""):
        return True
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def _origin(url: httpx.URL) -> str:
    host = f"[{url.host}]" if ":" in url.host else url.host
    port = f":{url.port}" if url.port else ""
    return f"{url.scheme}://{host}{port}"


def _same_machine(first: str, second: str) -> bool:
    return first.lower() == second.lower() or (_is_loopback(first) and _is_loopback(second))


def hinted_origins(page: str, header: str = "") -> list[str]:
    """The ``http(s)`` origins a page's ``connect-src`` policy names, in the order written.

    The policy is read from the page's ``<meta http-equiv="Content-Security-Policy">``
    and from the response header of the same name. ``'self'``, WebSocket
    origins and anything with a wildcard are not addresses to try.
    """
    policies = [header] if header else []
    for tag in _POLICY_TAG.findall(page or ""):
        content = _CONTENT.search(tag)
        if content:
            policies.append(content.group(1))
    found: list[str] = []
    for policy in policies:
        for directive in policy.split(";"):
            words = directive.split()
            if not words or words[0].lower() != "connect-src":
                continue
            for word in words[1:]:
                if not word.lower().startswith(("http://", "https://")) or "*" in word:
                    continue
                try:
                    url = httpx.URL(word)
                except Exception:  # noqa: BLE001 - a source httpx cannot read is not an address to try
                    continue
                if _is_host(url.host) and _origin(url) not in found:
                    found.append(_origin(url))
    return found


def _is_blocked_ip(host: str) -> bool:
    """Block cloud metadata, link-local, multicast, and unspecified IP literals."""
    name = (host or "").strip("[]")
    try:
        addr = ipaddress.ip_address(name)
    except ValueError:
        return False
    return bool(addr.is_link_local or addr.is_unspecified or addr.is_multicast)


def _same_site(first: str, second: str) -> bool:
    """True when ``first`` and ``second`` are the same host, both loopback,
    or share the same registrable domain (e.g. app.example.com and api.example.com).
    Prevents a web page's CSP from redirecting credentials to an unrelated third-party host.
    """
    if _same_machine(first, second):
        return True
    a = (first or "").strip("[]").lower().rstrip(".")
    b = (second or "").strip("[]").lower().rstrip(".")
    # IP literals only match themselves (already checked by _same_machine).
    for host in (a, b):
        try:
            ipaddress.ip_address(host)
            return False
        except ValueError:
            pass
    a_parts = a.split(".")
    b_parts = b.split(".")
    if len(a_parts) < 2 or len(b_parts) < 2:
        return False
    return a_parts[-2:] == b_parts[-2:]


def allowed(given: httpx.URL, candidate: httpx.URL) -> bool:
    """Whether a key entered for ``given`` may be sent to ``candidate``.

    Never from ``https`` to plain ``http``. Plain ``http`` at all only on the
    machine the entered address names. Cross-site origins and link-local/metadata
    IPs are refused so a web page cannot redirect credentials to a third party.
    """
    if candidate.scheme not in ("http", "https") or not _is_host(candidate.host):
        return False
    if _is_blocked_ip(candidate.host) and not _same_machine(given.host, candidate.host):
        return False
    if given.scheme == "https" and candidate.scheme != "https":
        return False
    if candidate.scheme == "http" and not _same_machine(given.host, candidate.host):
        return False
    if not _is_loopback(given.host) and not _same_site(given.host, candidate.host):
        return False
    return True


def _at(address: str, route: str) -> httpx.URL:
    url = httpx.URL(address)
    return url.copy_with(path=url.path.rstrip("/") + route, query=None, fragment=None)


def _is_json(response: httpx.Response) -> bool:
    kind = (response.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    return kind == "application/json" or kind.endswith("+json")


async def is_the_api(http: httpx.AsyncClient, address: str) -> bool:
    """Whether ``address`` answers the API's public version probe with the probe's JSON."""
    try:
        response = await http.get(_at(address, PROBE))
        if response.status_code != 200 or not _is_json(response):
            return False
        body = response.json()
    except (httpx.HTTPError, ValueError):
        return False
    return isinstance(body, dict) and all(isinstance(body.get(key), str) for key in PROBE_KEYS)


async def passes_on_api_routes(http: httpx.AsyncClient, address: str) -> bool:
    """Whether ``address`` hands ``/api`` to an API: a route that needs a sign-in refuses in JSON."""
    try:
        response = await http.get(_at(address, SIGNED_IN_ROUTE))
        if response.status_code not in (401, 403) or not _is_json(response):
            return False
        body = response.json()
    except (httpx.HTTPError, ValueError):
        return False
    return isinstance(body, dict) and "detail" in body


async def _page(http: httpx.AsyncClient, address: str) -> tuple[str, str]:
    """The start of the page at ``address`` and its policy header; empty when it is not a page."""
    try:
        async with http.stream("GET", _at(address, "/")) as response:
            kind = (response.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
            if response.status_code != 200 or kind != "text/html":
                return "", ""
            read = b""
            async for chunk in response.aiter_bytes():
                read += chunk
                if len(read) >= PAGE_BYTES:
                    break
            return read[:PAGE_BYTES].decode("utf-8", "replace"), response.headers.get("content-security-policy", "")
    except httpx.HTTPError:
        return "", ""


async def work_out(
    given: str, *, timeout: float = 5.0, transport: Optional[httpx.AsyncBaseTransport] = None
) -> Optional[Found]:
    """Where the API is, for the address that was entered; ``None`` when no address answers as the API.

    No credential is sent. Redirects are not followed: an address that sends
    the request elsewhere has not answered as the API.
    """
    try:
        start = httpx.URL(given)
    except Exception:  # noqa: BLE001 - an address httpx cannot read cannot be corrected
        return None
    if start.scheme not in ("http", "https") or not _is_host(start.host):
        return None
    entered = str(start).rstrip("/")

    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout), follow_redirects=False, transport=transport) as http:
        if await is_the_api(http, entered):
            return Found(entered, "as entered")

        page, header = await _page(http, entered)
        candidates: list[tuple[str, str]] = [
            (origin, "the address the web page calls its API at")
            for origin in hinted_origins(page, header)[:HINTS_TRIED]
        ]
        if start.port != COMPOSE_API_PORT:
            host = f"[{start.host}]" if ":" in start.host else start.host
            candidates.append((
                f"{start.scheme}://{host}:{COMPOSE_API_PORT}",
                f"port {COMPOSE_API_PORT} of the same host, where Docker Compose puts the API",
            ))
        tried: set[str] = {_origin(start)}
        for address, how in candidates:
            if address in tried or not allowed(start, httpx.URL(address)):
                continue
            tried.add(address)
            if await is_the_api(http, address):
                return Found(address, how)

        if await passes_on_api_routes(http, entered):
            return Found(entered, "the web address passes /api on to the API", health_routes=False)
    return None
