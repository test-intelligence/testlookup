"""What a refused request tells the caller: what happened, the API's reason, the next step.

``client._raise_for_status`` used to say only "TestLookup API returned HTTP
403". The API's own ``detail`` (which scope a key lacks, which values a
parameter takes, how long to wait) was dropped, so the caller had nothing to
act on.

The reason is text the API wrote, and it can quote project and test names. It
is therefore shown between the untrusted-content marks, on one line and cut to
``REASON_SHOWN`` characters. Only the ``detail`` of a JSON answer is shown:
never another field, never a body that is not JSON (a proxy's error page), and
never the request's address. Everything outside the marks is this server's own
fixed wording.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Optional

import httpx

import untrusted

#: The most characters of the API's reason one message repeats.
REASON_SHOWN = 400
#: The most entries of a validation list one message repeats.
FIELDS_SHOWN = 5
#: The longest wait a ``Retry-After`` may ask for before it is left out as implausible.
LONGEST_WAIT_SECONDS = 86_400
#: Every API-key scope the API names (``backend/app/core/deps.py``). Only one of these is ever repeated
#: outside the marks, so the API's text cannot put words of its own into the next step.
KNOWN_SCOPES = (
    "project:admin",
    "project:write",
    "project:read",
    "stream:write",
    "testcase:write",
    "testplan:execute",
    "ai",
)
_SCOPE_WORD = re.compile(r"[a-z]+(?::[a-z]+)?")

#: How the caller's credential reached this server: decides what a 401 advises.
NETWORK_CALLER = "network"
CONFIGURED_KEY = "api_key"
CONFIGURED_LOGIN = "login"
NO_CREDENTIAL = "none"

_WHAT = {
    401: "the credential was missing, expired or rejected",
    403: "the request was understood but is not allowed",
    404: "nothing was found for that id",
    409: "the record is not in a state that allows this",
    422: "a value was refused",
    429: "too many requests",
}
_SIGN_IN = {
    NETWORK_CALLER: (
        "Reconnect the MCP client with a current TestLookup access token or API key; this server only "
        "forwards the credential the connection sent."
    ),
    CONFIGURED_KEY: (
        "The API key in TESTLOOKUP_API_KEY was not accepted (mistyped, expired or revoked). Create a key in "
        "TestLookup under Admin → Account → My API keys (a Streaming API key cannot read), set TESTLOOKUP_API_KEY "
        "and restart this server."
    ),
    CONFIGURED_LOGIN: (
        "The sign-in with TESTLOOKUP_USERNAME and TESTLOOKUP_PASSWORD was not accepted or has expired. "
        "Correct the two variables and restart this server, or call `login`."
    ),
    NO_CREDENTIAL: (
        "No credential is configured. Set TESTLOOKUP_API_KEY (or TESTLOOKUP_USERNAME and "
        "TESTLOOKUP_PASSWORD) and restart this server, or call `login`."
    ),
}


def _one_line(value: Any) -> str:
    return " ".join(str(value).split())


def _compact(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, separators=(", ", ": "), default=str)
    except (TypeError, ValueError):
        return _one_line(value)


def validation_text(entries: list[Any]) -> str:
    """A 422 validation list in one line: each field and its message, with the allowed values.

    ``[{"loc": ["query", "status"], "msg": "Input should be 'open' or 'closed'", "ctx": {"expected": ...}}]``
    becomes ``query.status: Input should be 'open' or 'closed'``. When the
    message does not already hold what ``ctx.expected`` lists, that is added.
    """
    parts: list[str] = []
    for entry in entries[:FIELDS_SHOWN]:
        if not isinstance(entry, dict):
            parts.append(_one_line(entry))
            continue
        where = ".".join(str(step) for step in entry.get("loc") or [] if step is not None)
        said = _one_line(entry.get("msg") or entry.get("message") or entry.get("type") or "refused")
        context = entry.get("ctx") if isinstance(entry.get("ctx"), dict) else {}
        expected = context.get("expected")
        if expected is not None and _one_line(expected) not in said:
            said += f" (allowed: {_one_line(expected)})"
        parts.append(f"{where}: {said}" if where else said)
    if len(entries) > FIELDS_SHOWN:
        parts.append(f"and {len(entries) - FIELDS_SHOWN} more")
    return "; ".join(part for part in parts if part)


def reason(response: httpx.Response) -> Optional[str]:
    """The API's ``detail`` as one line of plain text, or ``None`` when the answer carries none.

    Not marked and not cut: ``refusal_text`` does both. A body that is not a
    JSON object gives ``None``, so a proxy's error page is never repeated.
    """
    try:
        body = response.json()
    except Exception:  # noqa: BLE001 - any body that is not JSON has no reason to read
        return None
    if not isinstance(body, dict):
        return None
    detail = body.get("detail")
    if isinstance(detail, list):
        said = validation_text(detail)
    elif isinstance(detail, dict):
        message = next((detail[key] for key in ("message", "detail", "error") if isinstance(detail.get(key), str)), None)
        said = _one_line(message) if message else _compact(detail)
        if message and detail.get("allowed") is not None:
            said += f" (allowed: {_compact(detail['allowed'])})"
    elif detail is None or isinstance(detail, bool):
        return None
    else:
        said = _one_line(detail)
    if said and body.get("allowed") is not None and not isinstance(detail, list):
        # An analytics refusal names the parameter and what it takes beside ``detail`` (VIZ-210).
        param = body.get("param")
        said += f" (allowed{f' for {_one_line(param)}' if isinstance(param, str) else ''}: {_compact(body['allowed'])})"
    return said or None


def retry_after_seconds(response: httpx.Response) -> Optional[int]:
    """How long ``Retry-After`` asks to wait, in whole seconds; ``None`` when absent or not believable."""
    raw = (response.headers.get("Retry-After") or "").strip()
    if not raw:
        return None
    if raw.isascii() and raw.isdigit() and len(raw) <= 6:
        seconds = int(raw)
    else:
        try:
            when = parsedate_to_datetime(raw)
        except (TypeError, ValueError):
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        seconds = int((when - datetime.now(timezone.utc)).total_seconds())
    return seconds if 0 <= seconds <= LONGEST_WAIT_SECONDS else None


def _wait_text(seconds: Optional[int]) -> str:
    if seconds is None:
        return "Wait a little"
    return f"Wait {seconds} second{'' if seconds == 1 else 's'}"


def named_scope(said: Optional[str]) -> Optional[str]:
    """The first known API-key scope the API's reason names, or ``None``.

    Only in a reason that speaks of a scope at all, so the word "ai" in another sentence is not taken for one.
    """
    text = said or ""
    if "scope" not in text.lower():
        return None
    return next((word for word in _SCOPE_WORD.findall(text) if word in KNOWN_SCOPES), None)


def next_step(status: int, said: Optional[str], wait: Optional[int], credential: str) -> str:
    """One line of this server's own wording for what to do about ``status``."""
    if status == 401:
        return _SIGN_IN.get(credential, _SIGN_IN[NO_CREDENTIAL])
    if status == 403:
        scope = named_scope(said)
        if scope:
            return (
                f"The API key needs the scope `{scope}`. Create a key that has it under Admin → Account → "
                "My API keys, or sign in as a person whose role allows this."
            )
        return (
            "Your role in this project, or your API key's scopes, do not cover this. Ask a project "
            "administrator for the role, or use an API key with the scope the reason names."
        )
    if status == 404:
        return (
            "Check the id: call the matching list tool (`list_projects`, `list_test_runs`, `list_releases`, ...) "
            "and pass the id exactly as it is returned. An id you may not see reads the same as one that does not exist."
        )
    if status == 409:
        return "Read the record back to see its current state before trying again."
    if status == 422:
        return "Correct the argument the reason names and call the tool again."
    if status == 429:
        return f"{_wait_text(wait)}, then call the tool again."
    if status >= 500:
        again = f"{_wait_text(wait)} and try again" if wait is not None else "Try again shortly"
        return (
            f"This is a fault on the TestLookup side, not in your arguments. {again}; run `health_check`, and if "
            "it continues give the request id to whoever runs TestLookup."
        )
    return "Check the arguments and try again."


#: Added when the refusal is an HTML page: the address is then usually the web UI's, not the API's.
WEB_PAGE_HINT = (
    "The answer was a web page, not the API's JSON: check that TESTLOOKUP_API_URL is the address of the "
    "TestLookup API, not the address of the web page."
)


def _is_web_page(response: httpx.Response) -> bool:
    kind = (response.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    return kind == "text/html"


def refusal_text(response: httpx.Response, *, request_id: Optional[str], credential: str) -> str:
    """The whole message for a refused request. It still starts "TestLookup API returned HTTP <code>"."""
    status = response.status_code
    what = _WHAT.get(status) or ("the server failed" if status >= 500 else None)
    said = reason(response)
    wait = retry_after_seconds(response) if status == 429 or status >= 500 else None
    message = f"TestLookup API returned HTTP {status}" + (f" ({what})." if what else ".")
    if said:
        shown = said if len(said) <= REASON_SHOWN else said[: REASON_SHOWN - 1] + "…"
        message += f" Reason: {untrusted.inline(shown)}"
    message += f" Next step: {next_step(status, said, wait, credential)}"
    if said is None and _is_web_page(response):
        message += f" {WEB_PAGE_HINT}"
    if request_id:
        message += f" [request_id={request_id}]"
    return message
