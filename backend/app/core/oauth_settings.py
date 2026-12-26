"""Reading and checking the ``MCP_OAUTH_*`` settings.

OAuth sign-in lets an assistant (ChatGPT, Claude) connect to the MCP server as
a person who approved it in their browser. It is a new way to obtain a
credential, so it is off by default, closed when first switched on (no client
and no redirect address is accepted until the operator lists it), and refused
at start-up when it is switched on half-configured.

Every function takes the settings object, so this module does not import
``app.core.config`` (which calls :func:`startup_refusals`).
See ``docs/architecture/mcp-oauth-design.md``.
"""
from __future__ import annotations

from ipaddress import ip_address
from typing import Any, Optional
from urllib.parse import SplitResult, urlsplit

#: What a connection may be given, in the order the consent page shows it.
#: ``project:admin`` and ``stream:write`` are deliberately absent.
GRANTABLE_SCOPES: tuple[str, ...] = ("project:read", "project:write", "ai")
#: Every connection has this one: without it no read tool works at all.
BASE_SCOPE = "project:read"

MIN_RESOURCE_SECRET_LENGTH = 32

#: How every OAuth access token starts. Here so that the credential checks can
#: tell one from a session token without loading the OAuth service.
ACCESS_PREFIX = "tlat_"


def _listed(value: Optional[str]) -> list[str]:
    """The entries of a comma-separated setting, in order, without blanks or repeats."""
    entries = (part.strip() for part in (value or "").split(","))
    return list(dict.fromkeys(entry for entry in entries if entry))


def is_loopback_host(host: Optional[str]) -> bool:
    """``localhost`` or a loopback address: this machine, and nothing else."""
    name = (host or "").strip("[]").lower()
    if name == "localhost":
        return True
    try:
        return ip_address(name).is_loopback
    except ValueError:
        return False


def split_url(url: str) -> Optional[SplitResult]:
    """``url`` split, or ``None`` when it is not an absolute URL with a usable host and port."""
    if any(ch.isspace() or ord(ch) < 32 or ch == "\\" for ch in url):
        return None
    try:
        parts = urlsplit(url)
        parts.port  # noqa: B018 - raises ValueError for a port that is not a number in range
    except ValueError:
        return None
    return parts if parts.scheme and parts.hostname else None


def canonical_resource(url: str) -> str:
    """One spelling per MCP server address: lower-case scheme and host, no trailing slash."""
    parts = split_url(url.strip())
    if parts is None:
        return url.strip()
    return f"{parts.scheme.lower()}://{parts.netloc.lower()}{parts.path.rstrip('/')}"


def issuer(settings: Any) -> str:
    """The authorization server's name, compared as an exact string wherever it appears."""
    return str(settings.PUBLIC_BASE_URL or "").strip().rstrip("/")


def resources(settings: Any) -> list[str]:
    """The MCP servers a token may be issued for."""
    return [canonical_resource(entry) for entry in _listed(settings.MCP_OAUTH_RESOURCES)]


def client_id_hosts(settings: Any) -> frozenset[str]:
    """The hosts whose client metadata documents are accepted."""
    return frozenset(entry.lower().rstrip(".") for entry in _listed(settings.MCP_OAUTH_CLIENT_ID_HOSTS))


def redirect_uris(settings: Any) -> frozenset[str]:
    """The redirect addresses that may receive a sign-in, compared as exact strings."""
    return frozenset(_listed(settings.MCP_OAUTH_REDIRECT_URIS))


def offered_scopes(settings: Any) -> tuple[str, ...]:
    """The scopes a connection may get here. Never wider than :data:`GRANTABLE_SCOPES`, whatever is set."""
    allowed = set(_listed(settings.MCP_OAUTH_SCOPES))
    return tuple(scope for scope in GRANTABLE_SCOPES if scope in allowed)


def proof_keys(settings: Any) -> list[str]:
    """The current proof secret, then the one before a rotation when it is set."""
    return [
        value for value in (settings.MCP_OAUTH_RESOURCE_SECRET, settings.MCP_OAUTH_RESOURCE_SECRET_PREVIOUS) if value
    ]


def _address_refusal(name: str, value: str, *, path_allowed: bool, loopback_http: bool = True) -> Optional[str]:
    parts = split_url(value)
    if parts is None:
        return f"{name} is not an absolute URL: {value!r}"
    secure = parts.scheme.lower() == "https"
    local = loopback_http and parts.scheme.lower() == "http" and is_loopback_host(parts.hostname)
    if not (secure or local):
        return f"{name} must use https: {value!r}"
    if parts.username is not None or parts.password is not None or parts.query or parts.fragment or "?" in value or "#" in value:
        return f"{name} must not carry a user name, a query or a fragment: {value!r}"
    if "*" in value:
        return f"{name} must name one address, not a pattern: {value!r}"
    if not path_allowed and parts.path not in ("", "/"):
        return f"{name} must not have a path when MCP_OAUTH_ENABLED is on: {value!r}"
    return None


def _host_refusal(value: str) -> Optional[str]:
    bare = value.lower().rstrip(".")
    labels = bare.split(".")
    usable = len(labels) >= 2 and all(
        label and not label.startswith("-") and not label.endswith("-")
        and all(ch.isascii() and (ch.isalnum() or ch == "-") for ch in label)
        for label in labels
    )
    if usable:
        try:
            ip_address(bare)
        except ValueError:
            return None
    return f"MCP_OAUTH_CLIENT_ID_HOSTS takes host names such as chatgpt.com, not {value!r}"


def _proof_secret_refusals(settings: Any, is_placeholder: Any) -> list[str]:
    found: list[str] = []
    current = settings.MCP_OAUTH_RESOURCE_SECRET
    if is_placeholder(current) or len(current) < MIN_RESOURCE_SECRET_LENGTH:
        found.append(f"MCP_OAUTH_RESOURCE_SECRET must be a real value of at least {MIN_RESOURCE_SECRET_LENGTH} characters")
    previous = settings.MCP_OAUTH_RESOURCE_SECRET_PREVIOUS
    if previous and (is_placeholder(previous) or len(previous) < MIN_RESOURCE_SECRET_LENGTH):
        found.append(
            "MCP_OAUTH_RESOURCE_SECRET_PREVIOUS must be empty or a real value of at least "
            f"{MIN_RESOURCE_SECRET_LENGTH} characters"
        )
    if current and current in (settings.JWT_SECRET_KEY, settings.APP_SECRET_KEY):
        # The MCP server holds this value. It must not be able to sign sessions or decrypt stored secrets with it.
        found.append("MCP_OAUTH_RESOURCE_SECRET must differ from JWT_SECRET_KEY and APP_SECRET_KEY")
    return found


def startup_refusals(settings: Any, is_placeholder: Any) -> list[str]:
    """Why the process must not start with OAuth sign-in configured this way. Empty while it is off."""
    if not settings.MCP_OAUTH_ENABLED:
        return []
    found: list[Optional[str]] = []
    if settings.DEMO_MODE:
        found.append("MCP_OAUTH_ENABLED cannot be combined with DEMO_MODE: everyone shares the demo account")
    if not str(settings.PUBLIC_BASE_URL or "").strip():
        found.append("PUBLIC_BASE_URL must be set when MCP_OAUTH_ENABLED is on: it names the authorization server")
    else:
        found.append(_address_refusal("PUBLIC_BASE_URL", str(settings.PUBLIC_BASE_URL).strip(), path_allowed=False))
    listed_resources = _listed(settings.MCP_OAUTH_RESOURCES)
    if not listed_resources:
        found.append("MCP_OAUTH_RESOURCES must name the MCP server's public address")
    found += [_address_refusal("MCP_OAUTH_RESOURCES", entry, path_allowed=True) for entry in listed_resources]
    found += _proof_secret_refusals(settings, is_placeholder)
    found += [_host_refusal(entry) for entry in _listed(settings.MCP_OAUTH_CLIENT_ID_HOSTS)]
    # A loopback redirect has its own switch, so that it is never turned on by one entry in a list.
    found += [
        _address_refusal("MCP_OAUTH_REDIRECT_URIS", entry, path_allowed=True, loopback_http=False)
        for entry in _listed(settings.MCP_OAUTH_REDIRECT_URIS)
    ]
    scopes = _listed(settings.MCP_OAUTH_SCOPES)
    unknown = [scope for scope in scopes if scope not in GRANTABLE_SCOPES]
    if unknown:
        found.append(f"MCP_OAUTH_SCOPES can hold {', '.join(GRANTABLE_SCOPES)}; not {', '.join(unknown)}")
    if BASE_SCOPE not in scopes:
        found.append(f"MCP_OAUTH_SCOPES must include {BASE_SCOPE}")
    for name, low, high in (
        ("MCP_OAUTH_ACCESS_TOKEN_MINUTES", 1, 1440),
        ("MCP_OAUTH_REFRESH_TOKEN_DAYS", 1, 365),
        ("MCP_OAUTH_GRANT_MAX_DAYS", 1, 365),
    ):
        if not low <= int(getattr(settings, name)) <= high:
            found.append(f"{name} must be between {low} and {high}")
    return [entry for entry in found if entry]
