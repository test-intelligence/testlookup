"""CLI error handling — maps HTTP errors to user-friendly messages and exit codes."""
import re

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


def map_http_error(status_code: int, detail: str = "", *, request_id: object = None) -> CLIError:
    """Map an HTTP status code to a CLIError with appropriate exit code."""
    error = _http_error(status_code, detail)
    error.status_code = status_code
    error.request_id = validated_request_id(request_id)
    return error


def _http_error(status_code: int, detail: str) -> CLIError:
    if status_code == 401:
        return CLIError(f"Authentication failed. Run 'testlookup auth login' first. {detail}".strip(), EXIT_AUTH)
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


def map_connection_error(exc: Exception, base_url: str = "") -> CLIError:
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
    """
    where = f" at {base_url}" if base_url else ""
    if isinstance(exc, httpx.TimeoutException):
        return CLIError(
            f"Request to the TestLookup server{where} timed out — it may be "
            "overloaded or still starting up.",
            EXIT_TIMEOUT,
        )
    return CLIError(
        f"Cannot reach the TestLookup server{where}. Is it running? "
        "Check the URL with 'testlookup auth login --url <url>' "
        "(or the TESTLOOKUP_URL env var).",
        EXIT_ERROR,
    )
