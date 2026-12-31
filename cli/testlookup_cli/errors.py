"""CLI error handling — maps HTTP errors to user-friendly messages and exit codes."""
import re
from dataclasses import dataclass

import httpx

_REQUEST_ID = re.compile(r"[A-Za-z0-9._:-]{1,128}", re.ASCII)


def validated_request_id(value: object) -> str | None:
    """Accept the backend's bounded correlation grammar without normalizing it."""
    return value if isinstance(value, str) and _REQUEST_ID.fullmatch(value) else None


def response_request_id(response: object) -> str | None:
    """Read diagnostic response metadata, including case-insensitive test headers."""
    headers = getattr(response, "headers", {})
    if not hasattr(headers, "items"):
        return None
    values = [value for key, value in headers.items() if str(key).lower() == "x-request-id"]
    return validated_request_id(values[0]) if len(values) == 1 else None


def diagnostic_message(message: str, request_id: object = None) -> str:
    request_id = validated_request_id(request_id)
    return f"{message} [request_id={request_id}]" if request_id else message

# Stable exit codes for CI automation
EXIT_SUCCESS = 0
EXIT_ERROR = 1
EXIT_VALIDATION = 2
EXIT_AUTH = 3
EXIT_PERMISSION = 4
EXIT_NOT_FOUND = 5
EXIT_TIMEOUT = 6
#: ``runs timing --fail-on-regression``: the run has duration regressions.
#: Its own code, not 3: 3 is "authentication failed", and a CI job that lets a
#: slowdown through as a warning must not let an expired token through with it.
EXIT_REGRESSION = 7
#: compare-ai --fail-on-verdict-regression: the AI verdict got worse. Its own code: 3 is authentication, 7 is duration regressions.
EXIT_VERDICT_REGRESSION = 8


class CLIError(Exception):
    """Base CLI error with exit code.

    ``status_code`` is the HTTP status behind it, when there was one, so a
    command can word a specific answer (a 429) without parsing the message.
    """
    def __init__(self, message: str, exit_code: int = EXIT_ERROR, status_code: int | None = None, *, request_id: object = None):
        super().__init__(message)
        self.exit_code = exit_code
        self.status_code = status_code
        self.request_id = validated_request_id(request_id)

    def __str__(self) -> str:
        return diagnostic_message(super().__str__(), self.request_id)


def exit_code_for(exc: Exception) -> int:
    """Preserve stable automation codes while generic failures remain code 1."""
    return exc.exit_code if isinstance(exc, CLIError) else EXIT_ERROR


@dataclass(frozen=True)
class SentCredential:
    """What the request that was refused carried, so a 401 can say which credential to fix.

    ``kind`` is ``api_key`` (an ``X-API-Key`` header), ``session`` (the bearer
    token ``auth login`` saved) or ``none``. ``source`` is ``TESTLOOKUP_API_KEY``
    or the saved profile's name (empty for ``none`` when no profile is saved).
    ``tail`` is the last four characters of an API key, the only part of a
    credential that is ever printed.
    """
    kind: str
    source: str = ""
    tail: str = ""


#: The variables a credential can come from (``config.env_credential``).
ENV_CREDENTIAL_VARS = ("TESTLOOKUP_API_KEY", "TESTLOOKUP_TOKEN")

#: Where a person creates an API key in the web app: the Admin page, group Account, item My API keys.
API_KEY_PAGE = "Admin > Account > My API keys"


def _sentence(detail: str) -> str:
    """The server's reason as its own sentence, or ``""``."""
    detail = detail.strip()
    if not detail:
        return ""
    return f" The server said: {detail}" + ("" if detail.endswith((".", "!", "?")) else ".")


def _auth_error_message(detail: str, credential: SentCredential | None) -> str:
    """A 401, worded for the credential that was sent (issue 983).

    A rejected API key, no credentials and an expired session need different
    next steps: a CI job that uses a key cannot run ``auth login``.
    """
    reason = _sentence(detail)
    if credential is None:
        return (
            f"Authentication failed.{reason} Set TESTLOOKUP_API_KEY to a valid API key, "
            "or run 'testlookup auth login'."
        )
    # A credential from the environment carries its variable's name as the source
    # (TESTLOOKUP_API_KEY, or the reporters' TESTLOOKUP_TOKEN); a saved one carries the profile's name.
    from_env = credential.source in ENV_CREDENTIAL_VARS
    if credential.kind == "api_key":
        where = f"in {credential.source}" if from_env else (
            f"saved in profile '{credential.source}'" if credential.source else "in the active profile"
        )
        tail = f" (ending in {credential.tail})" if credential.tail else ""
        use = f"set {credential.source} to it" if from_env else "use it in place of this one"
        return (
            f"Authentication failed. The server rejected the API key {where}{tail}: it is wrong, "
            f"revoked or expired.{reason} Create a key in the web UI under {API_KEY_PAGE}, then {use}."
        )
    if credential.kind == "session" and from_env:
        return (
            f"Authentication failed. The server rejected the token in {credential.source}: it is wrong "
            f"or has expired.{reason} Set TESTLOOKUP_API_KEY to an API key (web UI: {API_KEY_PAGE}), "
            f"or set {credential.source} to a new token."
        )
    if credential.kind == "session":
        whose = f" of profile '{credential.source}'" if credential.source else ""
        return (
            f"Authentication failed. The saved login session{whose} has expired or was ended.{reason} "
            "Run 'testlookup auth login' again."
        )
    if credential.source:
        # A saved profile hides TESTLOOKUP_API_KEY: setting it would change nothing.
        return (
            f"Authentication failed. No credentials were sent: the saved profile '{credential.source}' "
            f"holds none.{reason} Run 'testlookup auth login --profile {credential.source}'."
        )
    return (
        f"Authentication failed. No credentials were sent.{reason} Set TESTLOOKUP_API_KEY to an API key "
        f"(web UI: {API_KEY_PAGE}), or run 'testlookup auth login'."
    )


def map_http_error(
    status_code: int, detail: str = "", *, request_id: object = None, credential: SentCredential | None = None,
) -> CLIError:
    """Map an HTTP status code to a CLIError with appropriate exit code.

    ``credential`` says what the refused request carried; only a 401 uses it.
    """
    error = _http_error(status_code, detail, credential)
    error.status_code = status_code
    error.request_id = validated_request_id(request_id)
    return error


def _http_error(status_code: int, detail: str, credential: SentCredential | None = None) -> CLIError:
    if status_code == 401:
        return CLIError(_auth_error_message(detail, credential), EXIT_AUTH)
    if status_code == 403:
        return CLIError(f"Permission denied. {detail}".strip(), EXIT_PERMISSION)
    if status_code == 404:
        return CLIError(f"Not found. {detail}".strip(), EXIT_NOT_FOUND)
    if status_code in (400, 422):
        return CLIError(f"Validation error. {detail}".strip(), EXIT_VALIDATION)
    if status_code == 409 and detail:
        # A refusal, not a server fault: the detail is the whole reason ("Test case has changed since …").
        return CLIError(detail, EXIT_ERROR)
    if status_code == 408 or status_code == 504:
        return CLIError(f"Request timed out. {detail}".strip(), EXIT_TIMEOUT)
    return CLIError(f"Server error ({status_code}). {detail}".strip(), EXIT_ERROR)


#: Added to "Cannot reach the server" when nothing is configured (issue 983):
#: the URL in the message is the built-in default, which the user never typed.
#: Two lines, each under 80 characters, so a narrow terminal does not re-wrap them.
SETUP_HINT = (
    "\nNo server is configured, so the default URL was used. Set TESTLOOKUP_URL and"
    "\nTESTLOOKUP_API_KEY, or run 'testlookup auth login --url <url>'."
)


def url_scheme_error(url: str) -> CLIError:
    """A server URL without ``http://`` or ``https://``: nothing can be sent to it."""
    shown = url.strip()
    example = f"https://{shown}" if shown and "://" not in shown else "https://testlookup.example.com"
    return CLIError(
        f"The server URL '{shown}' is not a full address: it must start with https:// or http://. "
        f"Give the full address, for example 'testlookup auth login --url {example}', "
        "or set TESTLOOKUP_URL to it.",
        EXIT_VALIDATION,
    )


def map_connection_error(exc: Exception, base_url: str = "", *, unconfigured: bool = False) -> CLIError:
    """Map a low-level transport failure to a friendly, actionable CLIError.

    These fire *before* any HTTP response exists — the server is down, the URL
    is wrong, DNS does not resolve, or the request timed out — so
    ``map_http_error`` (which needs a status code) never sees them. Without this
    a fresh self-hoster whose server is not up yet, or who mistyped the URL,
    gets a bare ``[Errno 111] Connection refused`` (or an empty message) at the
    highest-friction moment of adoption instead of a hint about what to do.

    Timeouts keep the dedicated ``EXIT_TIMEOUT`` code (matching the 408/504
    mapping in ``map_http_error``); every other transport failure is a plain
    ``EXIT_ERROR``.

    ``unconfigured`` says the URL is the built-in default (no saved profile,
    no ``TESTLOOKUP_URL``): the message then ends with a two-line setup hint.
    A URL with no scheme is said as that, not as an unreachable server.
    """
    if isinstance(exc, httpx.UnsupportedProtocol):
        return url_scheme_error(base_url)
    where = f" at {base_url}" if base_url else ""
    hint = SETUP_HINT if unconfigured else ""
    if isinstance(exc, httpx.TimeoutException):
        return CLIError(
            f"Request to the TestLookup server{where} timed out — it may be "
            f"overloaded or still starting up.{hint}",
            EXIT_TIMEOUT,
        )
    return CLIError(
        f"Cannot reach the TestLookup server{where}. Is it running? "
        "Check the URL with 'testlookup auth login --url <url>' "
        f"(or the TESTLOOKUP_URL env var).{hint}",
        EXIT_ERROR,
    )
