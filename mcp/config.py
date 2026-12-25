"""MCP server configuration, loaded from environment variables and one env file.

The env file is ``.env`` next to ``server.py``, or, when ``TESTLOOKUP_ENV_FILE``
is set, only the file that variable names. It is never looked up in the working
directory: an MCP client starts the stdio server with whatever working directory
it likes (often the workspace the user has open), and a ``.env`` planted there
could point ``TESTLOOKUP_API_URL`` at another host and collect the user's
TestLookup username and password. Real environment variables win over the file.
"""

import os
from pathlib import Path
from typing import Any

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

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
    # Network transports: also accept a TestLookup API key (``qai_...``) as the
    # caller's bearer credential, forwarded to the API as ``X-API-Key``. Off by
    # default: a network caller then needs a TestLookup access token.
    mcp_api_key_auth: bool = False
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


def disabled_tools(configured: Settings | None = None) -> frozenset[str]:
    """The tool names ``TESTLOOKUP_MCP_DISABLED_TOOLS`` lists."""
    raw = (configured or settings).mcp_disabled_tools
    return frozenset(name.strip() for name in raw.split(",") if name.strip())


settings = Settings()
