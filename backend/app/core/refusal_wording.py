"""The sentences the API's shared refusals are written in (issue 983).

Three things live here, used by the auth dependencies (``app.core.deps``),
the permission matrix (``app.core.permissions``) and the exception handlers
(``app.core.analytics_errors``):

* the name a person reads for a role. A refusal used to print the stored
  value ("Requires at least QA_LEAD role"); it now prints the name the web
  app shows for that role, and ``tests/test_shared_error_sentences.py`` holds
  the two lists to the same names;
* the sentence for a role that is too low: what is needed, and who can change
  it;
* one plain sentence per status for a refusal raised with no reason of its
  own. ``HTTPException(403)`` answers "Forbidden", a route that does not exist
  answers "Not Found", and an unexpected error answered "Internal Server
  Error". None of those says what happened or what to do next, so the shared
  handler replaces a bare status phrase with the sentence here.

What does not change: the status code, the headers, every ``code`` and field
path, and what a refusal reveals. A 404 raised to hide a record from a caller
who may not see it gets the same sentence as an address that does not exist,
so the two still cannot be told apart.
"""

from __future__ import annotations

import http
from collections.abc import Iterable

from starlette.exceptions import HTTPException as StarletteHTTPException

from app.models.postgres import UserRole

#: The name shown for each role. The same names as ``ROLE_INFO`` in
#: ``frontend/src/content/roles.ts``.
ROLE_LABELS: dict[UserRole, str] = {
    UserRole.VIEWER: "Viewer",
    UserRole.TESTER: "Tester",
    UserRole.QA_ENGINEER: "QA Engineer",
    UserRole.QA_LEAD: "QA Lead",
    UserRole.ADMIN: "Admin",
    UserRole.RELEASE_MANAGER: "Release Manager",
    UserRole.PROJECT_MANAGER: "Project Manager",
    UserRole.PRODUCT_MANAGER: "Product Manager",
    UserRole.DEVELOPER: "Developer",
    UserRole.AGENT: "AI Agent",
}

#: How every role-too-low sentence begins. ``is_role_refusal`` reads it back.
_ROLE_NEEDED_START = "This needs the "


def role_label(role: UserRole | str) -> str:
    """The name a person reads for ``role``; an unknown value comes back as it was given."""
    try:
        return ROLE_LABELS[role if isinstance(role, UserRole) else UserRole(str(role))]
    except (KeyError, ValueError):
        return str(role)


def role_needed_detail(floor: UserRole, *, in_project: bool = False, to: str | None = None) -> str:
    """The 403 sentence for a caller whose role is below ``floor``.

    ``to`` names the action when the route has one ("submit test results").
    """
    higher = "" if floor == UserRole.ADMIN else " or higher"
    where = " in this project" if in_project else ""
    action = f" to {to}" if to else ""
    ask = (
        "Your role in this project is lower; ask a project QA lead or an administrator to raise it."
        if in_project
        else "Ask an administrator to change your role."
    )
    return f"{_ROLE_NEEDED_START}{role_label(floor)} role{higher}{where}{action}. {ask}"


def role_labels(roles: Iterable[UserRole | str], *, last: str = "or") -> str:
    """The names of ``roles`` as a person lists them: "QA Lead or Admin", "Viewer, Tester or QA Engineer"."""
    names = [role_label(role) for role in roles]
    if len(names) < 2:
        return "".join(names)
    return f"{', '.join(names[:-1])} {last} {names[-1]}"


def is_role_refusal(detail: object) -> bool:
    """Whether ``detail`` is a sentence :func:`role_needed_detail` wrote."""
    return isinstance(detail, str) and detail.startswith(_ROLE_NEEDED_START) and " role" in detail


#: The caller's stored role is not one this version knows (a row written by a newer or older release).
ROLE_NOT_RECOGNISED_DETAIL = (
    "Your account has a role this server does not recognise, so the request was refused. "
    "Ask an administrator to set your role again."
)

#: A session token that is malformed, forged, expired or revoked. One sentence for all four on purpose:
#: telling them apart would tell a caller holding a stolen token which of them it is.
SESSION_NOT_ACCEPTED_DETAIL = (
    "This sign-in was not accepted: the session has ended or the access token is not valid. Sign in again."
)

ACCOUNT_DEACTIVATED_DETAIL = "This account has been deactivated. Ask an administrator to turn it back on."

API_KEY_OWNER_DEACTIVATED_DETAIL = (
    "The account that owns this API key has been deactivated. Ask an administrator to turn the account "
    "back on, or use a key that belongs to an active account."
)

#: The three ways an API key is refused before anything else is asked. Each starts with what happened, as
#: it always did, and now ends with the next step (issue 1075). ``e2e-runner/live/conftest.py`` and the
#: guide's troubleshooting page hold the same words; ``tests/test_api_key_and_scope_sentences.py`` keeps
#: them together.
_NEW_API_KEY_STEP = (
    "Create a new key under Admin → Account → My API keys, or ask whoever gave you this one for a new key."
)
API_KEY_INVALID_DETAIL = (
    "Invalid API key. Check that the whole key was sent in the X-API-Key header. If it was, the key no "
    "longer exists: create a new one under Admin → Account → My API keys."
)
API_KEY_INACTIVE_DETAIL = (
    f"API key is inactive. It was revoked or turned off and cannot be used again. {_NEW_API_KEY_STEP}"
)
API_KEY_EXPIRED_DETAIL = f"API key has expired. {_NEW_API_KEY_STEP}"

#: How every scope refusal ends: the next step, in the words the web app uses for making a key.
SCOPE_NEXT_STEP = "Create an API key that has that scope, or sign in and use your session instead of a key."
SCOPE_NEXT_STEP_ONE_OF = "Create an API key that has one of them, or sign in and use your session instead of a key."

#: The caller is signed in but is not a member of the project the request names. The sentence the
#: project guards in ``app.core.deps`` already use.
NO_PROJECT_ACCESS_DETAIL = "You do not have access to this project"

#: What the last-resort handler answers. The request id is beside it in the body and in ``X-Request-ID``.
SERVER_ERROR_DETAIL = (
    "The server had an error and could not finish this request. Try again in a moment; if it happens "
    "again, tell whoever runs TestLookup and give them the id of this request."
)

#: One sentence per status, for a refusal that was raised with no reason of its own.
PLAIN_BY_STATUS: dict[int, str] = {
    400: "The server could not read this request. Check what was sent and try again.",
    401: "This request carries no sign-in. Sign in, or send an API key in the X-API-Key header.",
    403: "You are not allowed to do this. Ask an administrator of the project for access.",
    404: (
        "Nothing was found at this address. Check the link and the id; a record you may not see "
        "reads the same as one that does not exist."
    ),
    405: "This address does not accept this kind of request. Check the HTTP method.",
    409: "This conflicts with the record as it is now. Read it again, then retry.",
    413: "This request is larger than the server accepts. Send a smaller one.",
    415: "The server cannot read this kind of content. Send the format this address accepts.",
    422: "The server did not accept the values sent. Check them and try again.",
    429: "Too many requests. Wait a moment, then try again.",
    503: "The server cannot do this right now. Try again in a moment.",
}

#: What a route that does not exist answers, and so what a 404 raised to hide a record answers too.
NOT_FOUND_DETAIL = PLAIN_BY_STATUS[404]

#: Texts that only repeat the status: every HTTP reason phrase, and the short forms a handler tends to type.
BARE_PHRASES: frozenset[str] = frozenset(
    {status.phrase.casefold() for status in http.HTTPStatus if status.value >= 400}
    | {
        "access denied",
        "bad request",
        "denied",
        "error",
        "failed",
        "insufficient permissions",
        "invalid",
        "invalid request",
        "not allowed",
        "not authenticated",
        "not authorized",
        "not permitted",
        "permission denied",
        "request failed",
        "unauthenticated",
        # The names these statuses had before Python 3.13 renamed them: a route may still type them.
        "payload too large",
        "request entity too large",
        "request-uri too long",
        "requested range not satisfiable",
        "unprocessable entity",
    }
)


def is_bare_phrase(text: object) -> bool:
    """Whether ``text`` only repeats a status ("Forbidden", "Not found.", "access denied")."""
    return isinstance(text, str) and text.strip().rstrip(".!").strip().casefold() in BARE_PHRASES


def plain_status_sentence(status_code: int) -> str:
    """What happened and the next step for ``status_code``, when the refusal gave no reason."""
    known = PLAIN_BY_STATUS.get(status_code)
    if known:
        return known
    if status_code >= 500:
        return SERVER_ERROR_DETAIL
    return f"The request was refused (HTTP {status_code}). Check it and try again."


def with_plain_detail(exc: StarletteHTTPException) -> StarletteHTTPException:
    """``exc`` itself, or a copy whose bare status phrase is replaced by a sentence.

    A copy, never a change to ``exc``: a module may raise one exception object
    more than once. Only a 4xx or 5xx whose ``detail`` is a bare phrase is
    replaced; a ``detail`` that is a sentence, a list or an object is left as
    it was raised.
    """
    if exc.status_code < 400 or not is_bare_phrase(exc.detail):
        return exc
    return StarletteHTTPException(
        status_code=exc.status_code,
        detail=plain_status_sentence(exc.status_code),
        headers=getattr(exc, "headers", None),
    )
