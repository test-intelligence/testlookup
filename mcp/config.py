"""MCP server configuration, loaded from environment variables and one env file.

The env file is ``.env`` next to ``server.py``, or, when ``TESTLOOKUP_ENV_FILE``
is set, only the file that variable names. It is never looked up in the working
directory: an MCP client starts the stdio server with whatever working directory
it likes (often the workspace the user has open), and a ``.env`` planted there
could point ``TESTLOOKUP_API_URL`` at another host and collect the user's
TestLookup username and password. Real environment variables win over the file.
"""

import ipaddress
import os
from pathlib import Path
from typing import Any
from urllib.parse import SplitResult, urlsplit

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

#: The most characters one tool result or resource holds, unless the operator says otherwise. Claude Code, the
#: strictest client that documents a number, moves a longer text to a file instead of showing it to the model.
DEFAULT_MAX_RESULT_CHARS = 50_000
#: Less than this leaves no room for a result's start, its end and the statement that it was cut.
MIN_MAX_RESULT_CHARS = 10_000

#: The directory that holds ``server.py`` (and this file).
SERVER_DIR = Path(__file__).resolve().parent
ENV_FILE_VARIABLE = "TESTLOOKUP_ENV_FILE"


def env_file() -> Path:
    """The one env file the server reads; it does not have to exist.

    A relative ``TESTLOOKUP_ENV_FILE`` is taken from the server's directory,
    not from the working directory.
    """
    named = os.environ.get(ENV_FILE_VARIABLE, "").strip()
    if not named:
        return SERVER_DIR / ".env"
    chosen = Path(named).expanduser()
    return chosen if chosen.is_absolute() else SERVER_DIR / chosen


class Settings(BaseSettings):
    # TestLookup backend
    api_url: str = "http://localhost:8000"
    username: str = ""
    password: str = ""
    # stdio only: a TestLookup API key, sent as ``X-API-Key`` in place of the
    # username and password login. Never used as a network identity.
    api_key: str = ""

    # HTTP client
    request_timeout: float = 120.0  # seconds; AI analysis can take 60+s
    auth_timeout: float = 5.0
    auth_max_connections: int = 50

    # DNS-rebinding protection for network transports. Values are comma-separated
    # exact hosts/origins; ``:*`` is supported for local ephemeral ports.
    mcp_allowed_hosts: str = "127.0.0.1:*,localhost:*,[::1]:*"
    mcp_allowed_origins: str = ""
    # Read-only mode: every request that would change something in TestLookup
    # is refused before it is sent, whichever tool makes it.
    mcp_read_only: bool = False
    # Comma-separated tool names that are not registered at all.
    mcp_disabled_tools: str = ""
    # When the address in ``api_url`` answers with a web page, look for the API
    # it belongs to (find_api.py) and use that. Off: only the configured
    # address is ever asked, and a wrong one is reported.
    mcp_find_api_address: bool = True
    # Which named sets of tools are offered (toolsets.py): core, triage,
    # test-management, admin, separated by commas, or all. Empty: core.
    mcp_toolsets: str = ""
    # The most characters one tool result or resource may hold. A longer one is
    # cut and says so (``result_size``). 0 switches the limit off.
    mcp_max_result_chars: int = DEFAULT_MAX_RESULT_CHARS
    # The address people open TestLookup at in their browser, for the links in
    # ``search`` and ``fetch`` results. Empty: ``mcp_oauth_issuer``, which is
    # the same address, and no links when that is empty too. An address nobody
    # could open gives no links and a warning at start; it is not worth
    # refusing to serve everything else.
    web_url: str = ""
    # Network transports: also accept a TestLookup API key (``qai_...``) as the
    # caller's bearer credential, forwarded to the API as ``X-API-Key``. Off by
    # default: a network caller then needs a TestLookup access token.
    mcp_api_key_auth: bool = False
    # Network transports: let an assistant sign a person in through their
    # browser (OAuth). The API must have MCP_OAUTH_ENABLED on, and the three
    # values below are needed: this server's public ``/mcp`` address, the
    # authorization server's name exactly as the API states it, and the secret
    # both sides share (MCP_OAUTH_RESOURCE_SECRET on the API).
    mcp_oauth: bool = False
    mcp_resource_url: str = ""
    mcp_oauth_issuer: str = ""
    mcp_resource_secret: str = ""
    otlp_logs_endpoint: str = ""
    otlp_traces_endpoint: str = ""
    otlp_metrics_endpoint: str = ""
    telemetry_trace_sample_ratio: float = Field(default=1.0, ge=0.0, le=1.0)
    telemetry_environment: str = "production"

    model_config = SettingsConfigDict(
        env_prefix="TESTLOOKUP_",
        # No relative default here: pydantic-settings resolves a relative
        # ``env_file`` against the working directory. ``__init__`` passes the
        # resolved path instead.
        env_file=None,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    def __init__(self, **values: Any) -> None:
        values.setdefault("_env_file", env_file())
        super().__init__(**values)

    @field_validator("mcp_max_result_chars")
    @classmethod
    def _room_for_a_statement(cls, value: int) -> int:
        if value != 0 and value < MIN_MAX_RESULT_CHARS:
            raise ValueError(
                f"TESTLOOKUP_MCP_MAX_RESULT_CHARS must be 0 (no limit) or at least {MIN_MAX_RESULT_CHARS}"
            )
        return value


def disabled_tools(configured: Settings | None = None) -> frozenset[str]:
    """The tool names ``TESTLOOKUP_MCP_DISABLED_TOOLS`` lists."""
    raw = (configured or settings).mcp_disabled_tools
    return frozenset(name.strip() for name in raw.split(",") if name.strip())


MIN_RESOURCE_SECRET_LENGTH = 32


def _split(url: str) -> SplitResult | None:
    try:
        parts = urlsplit(url)
        parts.port  # noqa: B018 - raises ValueError for a port that is not a number in range
    except ValueError:
        return None
    return parts if parts.scheme and parts.hostname else None


def canonical_url(url: str) -> str:
    """One spelling per address: lower-case scheme and host, no trailing slash.

    The API compares the address as an exact string and spells it the same way
    (``canonical_resource`` in ``backend/app/core/oauth_settings.py``).
    """
    parts = _split(url.strip())
    if parts is None:
        return url.strip()
    return f"{parts.scheme.lower()}://{parts.netloc.lower()}{parts.path.rstrip('/')}"


def resource_url(configured: Settings | None = None) -> str:
    """This server's own public address: what an OAuth token must have been issued for."""
    return canonical_url((configured or settings).mcp_resource_url)


def oauth_issuer(configured: Settings | None = None) -> str:
    """The authorization server's name, spelled as the API spells it (``issuer`` in the same backend module)."""
    return (configured or settings).mcp_oauth_issuer.strip().rstrip("/")


def web_address(configured: Settings | None = None) -> str:
    """Where people open TestLookup in a browser, without a trailing slash; empty when there is no usable address."""
    configured = configured or settings
    address = (configured.web_url.strip() or configured.mcp_oauth_issuer.strip()).rstrip("/")
    parts = _split(address)
    usable = parts is not None and parts.scheme.lower() in ("http", "https") and not any(mark in address for mark in "@?#, ")
    return address if usable else ""


def _is_this_machine(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _address_refusal(name: str, value: str) -> str | None:
    parts = _split(value.strip())
    if parts is None or "," in value:
        return f"{name} must be one full public address, for example https://mcp.example.com/mcp"
    if parts.scheme.lower() != "https" and not (parts.scheme.lower() == "http" and _is_this_machine(parts.hostname or "")):
        return f"{name} must use https"
    if parts.username is not None or parts.password is not None or parts.query or parts.fragment:
        return f"{name} must not carry a user name, a query or a fragment"
    return None


def oauth_refusals(configured: Settings) -> list[str]:
    """Why the server must not start with OAuth sign-in configured this way. Empty while it is off."""
    if not configured.mcp_oauth:
        return []
    found = [
        _address_refusal("TESTLOOKUP_MCP_RESOURCE_URL", configured.mcp_resource_url),
        _address_refusal("TESTLOOKUP_MCP_OAUTH_ISSUER", configured.mcp_oauth_issuer),
        f"TESTLOOKUP_MCP_RESOURCE_SECRET must have at least {MIN_RESOURCE_SECRET_LENGTH} characters"
        if len(configured.mcp_resource_secret) < MIN_RESOURCE_SECRET_LENGTH else None,
    ]
    return [refusal for refusal in found if refusal]


settings = Settings()
