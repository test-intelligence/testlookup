"""Release (and project) names -> ids for MCP tools, never by guessing (W18 DEV-05).

The CLI's ``testlookup_cli.release_resolver`` with the same rules: a UUID or
``unattributed`` passes through without a request; otherwise the caller's
releases are listed (one project's when given) and matched on the exact name,
then the exact version, case-insensitively. No match or several matches is an
``UnresolvedName`` whose text lists the closest names or every candidate with
its id, so the agent can ask the user or retry with an id.

Issue 988: every registered tool's project and release arguments go through
here (``name_arguments``, wired once in ``server.py``), so a tool cannot answer
a name with "project_id must be a UUID". A miss always carries ``candidates``:
the closest matches, or the first few the caller can see.
"""
from __future__ import annotations

import difflib
import inspect
import uuid
from collections.abc import Callable
from typing import Any, Optional

import httpx

import client as api  # type: ignore[import]
import untrusted  # type: ignore[import]

UNATTRIBUTED = "unattributed"


#: Parameter names that hold a project, and a release, in any tool. ``tests/test_mcp_names_resolve.py``
#: fails for a tool parameter that looks like one of these and is not listed.
PROJECT_ARGUMENTS = ("project_id", "project")
RELEASE_ARGUMENTS = ("release_id", "release")
#: How many close matches a miss suggests, and how many candidates it lists when nothing is close.
CLOSE_SHOWN = 5
CANDIDATES_SHOWN = 10


class UnresolvedName(Exception):
    """A name that matched nothing, or more than one thing.

    ``kind`` is ``project`` or ``release``, ``wanted`` what was asked for, and
    ``candidates`` what it could have meant: ``{id, name}`` for a project, plus
    ``version``, ``status``, ``project_id`` and ``project_name`` for a release.
    """

    def __init__(self, message: str, *, kind: str = "", wanted: str = "", candidates: Optional[list[dict]] = None,
                 total: Optional[int] = None) -> None:
        super().__init__(message)
        self.kind = kind
        self.wanted = wanted
        self.candidates = list(candidates or [])
        #: How many the caller can see in all, when ``candidates`` is only the first few of them.
        self.total = total


def is_uuid(value: str) -> bool:
    try:
        uuid.UUID(str(value))
        return True
    except (ValueError, TypeError, AttributeError):
        return False


def _close(wanted: str, rows: list[dict], keys: tuple[str, ...]) -> list[dict]:
    """The rows whose ``keys`` are closest to ``wanted``, best first, ignoring case; at most ``CLOSE_SHOWN``."""
    by_text: dict[str, list[dict]] = {}
    for row in rows:
        for key in keys:
            text = str(row.get(key) or "").strip().casefold()
            if text and row not in by_text.setdefault(text, []):
                by_text[text].append(row)
    asked = wanted.strip().casefold()
    texts = difflib.get_close_matches(asked, list(by_text), n=CLOSE_SHOWN, cutoff=0.4)
    texts += [text for text in by_text if asked and (asked in text or text in asked) and text not in texts]
    found: list[dict] = []
    for text in texts:
        found += [row for row in by_text[text] if row not in found]
    return found[:CLOSE_SHOWN]


def _project_candidate(project: dict) -> dict:
    return {"id": str(project.get("id")), "name": project.get("name")}


def _release_candidate(release: dict) -> dict:
    return {
        "id": str(release.get("id")), "name": release.get("name"), "version": release.get("version"),
        "status": release.get("status"), "project_id": release.get("project_id"),
        "project_name": release.get("project_name"),
    }


def _named(candidate: dict) -> str:
    """One candidate in a sentence: a project as ``name (id=...)``, a release with its version, status and project."""
    if "version" not in candidate:
        return f"{candidate.get('name')} (id={candidate.get('id')})"
    return (
        f"{candidate.get('name')} ({candidate.get('version') or 'no version'}, {candidate.get('status') or 'no status'}, "
        f"{candidate.get('project_name') or candidate.get('project_id')}, id={candidate.get('id')})"
    )


def _suggestions(rows: list[dict], close: list[dict], what: str, lister: str) -> tuple[str, list[dict], Optional[int]]:
    """The end of a "No ... named" message, the candidates it names, and the total when they are a first few."""
    if close:
        return f" Closest: {', '.join(_named(c) for c in close)}. `{lister}` lists them all.", close, None
    if not rows:
        return f" This credential sees no {what}s.", [], 0
    first = rows[:CANDIDATES_SHOWN]
    count = f"the first {len(first)} of {len(rows)}" if len(rows) > len(first) else f"all {len(rows)}"
    return (
        f" Nothing is close. The {what}s this credential can see ({count}): {', '.join(_named(c) for c in first)}. "
        f"`{lister}` lists them all.",
        first, len(rows),
    )


def _items(body: Any) -> list[dict]:
    if isinstance(body, dict):
        body = body.get("items", [])
    return [r for r in body if isinstance(r, dict)] if isinstance(body, list) else []


def match_release(name: str, releases: list[dict]) -> dict:
    wanted = name.strip().casefold()
    hits = [r for r in releases if str(r.get("name") or "").strip().casefold() == wanted]
    hits = hits or [r for r in releases if str(r.get("version") or "").strip().casefold() == wanted]
    if len(hits) == 1:
        return hits[0]
    if hits:
        choices = "; ".join(
            f"{r.get('name')} ({r.get('version') or 'no version'}, {r.get('status') or 'no status'}, "
            f"{r.get('project_name') or r.get('project_id')}) id={r.get('id')}"
            for r in hits
        )
        raise UnresolvedName(
            f"{len(hits)} releases are called '{name}': {choices}. Pass one id, or a project_id.",
            kind="release", wanted=name, candidates=[_release_candidate(r) for r in hits],
        )
    rows = [_release_candidate(r) for r in releases]
    ending, candidates, total = _suggestions(rows, _close(name, rows, ("name", "version")), "release", "list_releases")
    raise UnresolvedName(f"No release named '{name}'.{ending}", kind="release", wanted=name, candidates=candidates,
                         total=total)


async def resolve_project(value: Optional[str]) -> Optional[str]:
    if not value or is_uuid(value):
        return value
    projects = _items(await api.get(api.path("/api/v1/projects")))
    hits = [p for p in projects if str(p.get("name") or "").strip().casefold() == value.strip().casefold()]
    if len(hits) == 1:
        return str(hits[0]["id"])
    if hits:
        raise UnresolvedName(
            f"{len(hits)} projects are called '{value}': {', '.join(str(p['id']) for p in hits)}. Pass one id.",
            kind="project", wanted=value, candidates=[_project_candidate(p) for p in hits],
        )
    rows = [_project_candidate(p) for p in projects]
    ending, candidates, total = _suggestions(rows, _close(value, rows, ("name",)), "project", "list_projects")
    raise UnresolvedName(f"No project named '{value}'.{ending}", kind="project", wanted=value, candidates=candidates,
                         total=total)


async def resolve_releases(values: Optional[list[str]], project_id: Optional[str] = None) -> Optional[list[str]]:
    if not values:
        return values
    if all(is_uuid(v) or str(v).strip().casefold() == UNATTRIBUTED for v in values):
        return [v if is_uuid(v) else UNATTRIBUTED for v in values]
    releases = _items(await api.get(api.path("/api/v1/releases"), params={"project_id": project_id} if project_id else None))
    return [
        v if is_uuid(v) else UNATTRIBUTED if str(v).strip().casefold() == UNATTRIBUTED else str(match_release(v, releases)["id"])
        for v in values
    ]


async def resolve_release(value: str, project_id: Optional[str] = None) -> str:
    return (await resolve_releases([value], project_id))[0]


def unresolved_payload(exc: UnresolvedName) -> dict:
    """The tools' error shape (``{ok: false, status_code, detail}``) for a name that did not resolve.

    ``candidates`` holds what the name could have meant, each with its id, so
    the caller can retry without another tool call.
    """
    payload = {
        "ok": False,
        "status_code": 400,
        "detail": str(exc),
        "code": "unresolved_name",
        "content_notice": untrusted.DATA_NOTICE,
    }
    candidates = getattr(exc, "candidates", None)
    if candidates:
        payload["candidates"] = candidates
        if getattr(exc, "total", None) and exc.total > len(candidates):
            payload["candidates_total"] = exc.total
    return payload


def _candidate_id(value: object) -> str:
    """A candidate's id for a markdown line: bare when it is the UUID it should be, marked as data otherwise."""
    return f"`{value}`" if is_uuid(str(value)) else untrusted.short(value)


def unresolved_text(exc: UnresolvedName) -> str:
    """The same miss for a tool that answers in markdown. Every name in it is marked as copied text."""
    kind = getattr(exc, "kind", "") or "name"
    candidates = getattr(exc, "candidates", None) or []
    lister = "list_releases" if kind == "release" else "list_projects"
    asked = untrusted.inline(getattr(exc, "wanted", ""), limit=80, missing="(empty)")
    if not candidates:
        return "\n".join(untrusted.with_notice([
            f"No {kind} named {asked}, and this credential sees no {kind}s. Call `{lister}` to check.",
        ]))
    exact = all(str(c.get("name") or "").strip().casefold() == str(exc.wanted).strip().casefold() for c in candidates)
    total = getattr(exc, "total", None)
    if exact:
        heading = f"{len(candidates)} {kind}s are called {asked}. Pass the id of the one you mean:"
    elif total:
        shown = f"the first {len(candidates)} of {total}" if total > len(candidates) else f"all {total}"
        heading = f"No {kind} named {asked}, and nothing is close. The {kind}s this credential can see ({shown}):"
    else:
        heading = f"No {kind} named {asked}. Closest:"
    lines = [heading]
    for candidate in candidates:
        line = f"- {untrusted.inline(candidate.get('name'), limit=120, missing='(unnamed)')}: id {_candidate_id(candidate.get('id'))}"
        if "version" in candidate:
            line += (
                f", version {untrusted.short(candidate.get('version'), missing='none')}, "
                f"{untrusted.short(candidate.get('status'), missing='no status')}, project "
                f"{untrusted.inline(candidate.get('project_name') or candidate.get('project_id'), limit=120)}"
            )
        lines.append(line)
    lines += ["", f"Pass one of these ids, or an exact name. `{lister}` lists them all."]
    return "\n".join(untrusted.with_notice(lines))


# ── Every tool's project and release arguments (issue 988) ───────────────────


def _miss(exc: UnresolvedName, returns: str) -> Any:
    """A name that did not resolve, in the shape the tool itself answers in."""
    if "dict" in returns:
        return unresolved_payload(exc)
    if returns == "str":
        return unresolved_text(exc)
    from mcp.types import CallToolResult, TextContent

    return CallToolResult(content=[TextContent(type="text", text=unresolved_text(exc))], is_error=True)


def name_arguments(function: Callable[..., Any], annotations: Any = None) -> Optional[Callable[..., Any]]:
    """What ``untrusted.MarkedTools`` passes each call of ``function`` through, or ``None`` when it names nothing.

    ``await resolve(args, kwargs)`` gives ``(args, kwargs, None)`` with every
    project and release name replaced by its id, or ``(args, kwargs, result)``
    with the result to return in place of calling the tool: the miss, with its
    candidates. An id (and ``unattributed``) passes through with no request.

    A tool that changes something is left alone while the server is read-only:
    its write is refused before anything is sent, and a lookup first would
    make "nothing was sent" untrue.
    """
    signature = inspect.signature(function)
    projects = [name for name in signature.parameters if name in PROJECT_ARGUMENTS]
    releases = [name for name in signature.parameters if name in RELEASE_ARGUMENTS]
    if not projects and not releases:
        return None
    read_only_tool = getattr(annotations, "read_only_hint", None) is True
    returns = str(signature.return_annotation)

    async def resolve(args: tuple, kwargs: dict) -> tuple[tuple, dict, Any]:
        if api.settings.mcp_read_only and not read_only_tool:
            return args, kwargs, None
        try:
            bound = signature.bind(*args, **kwargs)
        except TypeError:
            return args, kwargs, None  # the call itself is wrong: let the tool say so
        values = bound.arguments
        try:
            project_id = None
            for name in projects:
                if isinstance(values.get(name), str) and values[name].strip():
                    values[name] = project_id = await resolve_project(values[name])
            for name in releases:
                value = values.get(name)
                if isinstance(value, str) and value.strip():
                    values[name] = await resolve_release(value, project_id)
                elif isinstance(value, list) and value and all(isinstance(item, str) for item in value):
                    values[name] = await resolve_releases(value, project_id)
        except UnresolvedName as exc:
            return args, kwargs, _miss(exc, returns)
        except httpx.HTTPError as exc:
            if "dict" not in returns:
                raise  # a tool error with its own text: the caller reads why the lookup failed
            return args, kwargs, api.error_payload(exc)
        return bound.args, bound.kwargs, None

    return resolve
