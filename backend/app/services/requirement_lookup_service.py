"""The title and status of a requirement, read from the project's tracker (TM-7 R3).

Off until a QA lead chooses Jira, GitHub or GitLab for the project. Then a
requirement whose key names an issue there gets that issue's title, status and
address: ``PAY-12`` in the Jira project the TestLookup project is bound to,
``#12`` / ``GH-12`` / ``owner/repo#12`` in its GitHub repository, ``#12`` /
``GL-12`` / ``group/project#12`` in its GitLab project. Any other key is left
alone.

It only reads, through the connections other features use, and never in offline
mode. The address is checked before each run, because it is configurable and
receives the connection's credential. Nothing here holds a database session
while it waits for the tracker: ``resolve_target`` returns plain values.
"""
from __future__ import annotations

import base64
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Optional
from urllib.parse import quote

import httpx
import structlog
from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.http_client import create_integration_http_client, json_body
from app.models.postgres import Project, Requirement, User
from app.services import requirement_vocab as vocab
from app.services.defect_jira_service import jira_browse_url, jira_key_scope, resolve_jira_config
from app.services.defect_status import parse_jira_key
from app.services.github_urls import github_html_root
from app.services.requirement_service import clean_title
from app.services.test_management_audit_service import audit_event
from app.services.url_safety import IntegrationScope, egress_block_reason

logger = structlog.get_logger(__name__)
_R = Requirement
_TIMEOUT = httpx.Timeout(10.0)
_NUMBER = r"(?P<number>[1-9]\d{0,8})"
_GITHUB_KEY = re.compile(rf"(?:GH-|(?P<path>[\w.-]+/[\w.-]+)?#){_NUMBER}", re.IGNORECASE)
_GITLAB_KEY = re.compile(rf"(?:GL-|(?P<path>[\w.-]+(?:/[\w.-]+)+)?#){_NUMBER}", re.IGNORECASE)


class LookupUnavailable(RuntimeError):
    """Nothing can be looked up; the message says why and is safe to show."""


class LookupStopped(RuntimeError):
    """The tracker stopped answering: the rest of this run is left for the next one."""


@dataclass(frozen=True)
class Target:
    """Where a project's keys are looked up, as plain values. The headers carry the credential."""
    tracker: str
    scope: IntegrationScope
    api: str                                        # what an issue's id is appended to
    params: dict[str, str]
    place: str                                      # the Jira project key, or the repository's path
    headers: dict[str, str] = field(repr=False, default_factory=dict)
    jira: dict[str, Any] = field(repr=False, default_factory=dict)

    @property
    def name(self) -> str:
        return vocab.TRACKER_NAMES[self.tracker]


@dataclass(frozen=True)
class Answer:
    title: Optional[str] = None
    status: Optional[str] = None
    url: Optional[str] = None
    error: Optional[str] = None


# ── where ────────────────────────────────────────────────────────────────────


def _jira_root(cfg: dict[str, Any]) -> Optional[str]:
    """``https://{domain}`` when the configured domain is one a link can be made from, else None."""
    link = jira_browse_url(cfg, "AA-1")
    return link.removesuffix("/browse/AA-1") if link else None


async def _jira_ready(db: AsyncSession, project_id: uuid.UUID) -> tuple[dict[str, Any], str]:
    cfg = await resolve_jira_config(db)
    if not (cfg.get("enabled") and cfg.get("email") and cfg.get("api_token") and _jira_root(cfg)):
        raise LookupUnavailable(vocab.JIRA_OFF)
    # No person asks here, so only the project's own Jira project is read, or the instance's default one.
    bound = (await jira_key_scope(db, project_id, None, cfg=cfg)).bound_key
    if bound is None:
        raise LookupUnavailable(vocab.JIRA_NO_KEY)
    return cfg, bound


async def _github_row(db: AsyncSession, project_id: uuid.UUID) -> Any:
    from app.services import github_checks_service  # noqa: PLC0415

    row = await github_checks_service.get_integration(db, project_id)
    if row is None or not row.enabled:
        raise LookupUnavailable(vocab.GITHUB_OFF)
    return row


async def _gitlab_ready(db: AsyncSession, project_id: uuid.UUID) -> Any:
    from app.services import gitlab_integration_service as gitlab  # noqa: PLC0415

    if not await gitlab._post_allowed(db, project_id=project_id):
        raise LookupUnavailable(vocab.GITLAB_OFF)
    target = await gitlab.load_gitlab_target(db, project_id)
    if target.reason == "no_token":
        raise LookupUnavailable(vocab.NO_TOKEN.format(name="GitLab"))
    if target.reason or not target.pat or not target.base_url or not target.project_path:
        raise LookupUnavailable(vocab.GITLAB_OFF)
    return target


async def unavailable_reason(db: AsyncSession, project_id: uuid.UUID, tracker: str) -> Optional[str]:
    """Why this tracker cannot be chosen, or None. Reads the settings only; nothing is contacted."""
    if settings.AI_OFFLINE_MODE:
        return vocab.OFFLINE
    try:
        if tracker == vocab.JIRA:
            await _jira_ready(db, project_id)
        elif tracker == vocab.GITHUB:
            await _github_row(db, project_id)
        else:
            await _gitlab_ready(db, project_id)
    except LookupUnavailable as exc:
        return str(exc)
    return None


async def resolve_target(db: AsyncSession, project_id: uuid.UUID, tracker: str) -> Target:
    """Everything a run needs, or ``LookupUnavailable``. A GitHub App's token exchange closes the session first."""
    if settings.AI_OFFLINE_MODE:
        raise LookupUnavailable(vocab.OFFLINE)
    if tracker == vocab.JIRA:
        cfg, bound = await _jira_ready(db, project_id)
        login = base64.b64encode(f"{cfg['email']}:{cfg['api_token']}".encode()).decode()
        target = Target(
            tracker=tracker, scope=IntegrationScope.JIRA, api=f"{_jira_root(cfg)}/rest/api/3/issue/",
            params={"fields": "summary,status"}, place=bound, headers={"Authorization": f"Basic {login}"},
            jira={"domain": cfg["domain"]},
        )
    elif tracker == vocab.GITHUB:
        from app.services.github_target import resolve_github_target  # noqa: PLC0415

        await _github_row(db, project_id)
        found = (await resolve_github_target(db, project_id, check_gate=False, release_before_http=True)).target
        if found is None:
            raise LookupUnavailable(vocab.NO_TOKEN.format(name="GitHub"))
        target = Target(
            tracker=tracker, scope=IntegrationScope.GITHUB, api=f"{found.api_base}/repos/{found.repo}/issues/",
            params={}, place=found.repo, headers={"Authorization": f"Bearer {found.pat}"},
        )
    else:
        from app.services import gitlab_integration_service as gitlab  # noqa: PLC0415

        project = await _gitlab_ready(db, project_id)
        target = Target(
            tracker=tracker, scope=IntegrationScope.GITLAB,
            api=f"{gitlab._api_root(project.base_url)}/projects/{gitlab._project_ref(project.project_path)}/issues/",
            params={}, place=project.project_path, headers={"PRIVATE-TOKEN": project.pat},
        )
    return target


def issue_of(target: Target, key_norm: str) -> Optional[str]:
    """The issue this requirement key names in the project's tracker, or None: then it is not looked up."""
    if target.tracker == vocab.JIRA:
        key = parse_jira_key(key_norm)
        return key if key and key.rsplit("-", 1)[0] == target.place.upper() else None
    pattern = _GITHUB_KEY if target.tracker == vocab.GITHUB else _GITLAB_KEY
    found = pattern.fullmatch(key_norm)
    if found is None or (found["path"] and found["path"].lower() != target.place.lower()):
        return None
    return found["number"]


# ── asking ───────────────────────────────────────────────────────────────────


def _address(value: Any, root: str) -> Optional[str]:
    """The issue's address, only when it is on the tracker's own site."""
    text = str(value or "")
    return text if text.startswith(f"{root}/") and len(text) <= vocab.URL_MAX else None


def _text(value: Any, limit: int) -> Optional[str]:
    return (clean_title(value) or "")[:limit] or None if isinstance(value, str) else None


def _part(body: dict[str, Any], name: str) -> dict[str, Any]:
    found = body.get(name)
    return found if isinstance(found, dict) else {}


def _read(target: Target, issue: str, body: dict[str, Any]) -> Answer:
    if target.tracker == vocab.JIRA:
        fields = _part(body, "fields")
        return Answer(
            title=_text(fields.get("summary"), 500), status=_text(_part(fields, "status").get("name"), 100),
            url=jira_browse_url(target.jira, issue),
        )
    if target.tracker == vocab.GITHUB:
        if body.get("pull_request"):
            return Answer(error=vocab.PULL_REQUEST.format(issue=f"#{issue}"))
        root = github_html_root(target.api.split("/repos/", 1)[0])
        return Answer(
            title=_text(body.get("title"), 500), status=_text(body.get("state"), 100),
            url=_address(body.get("html_url"), root),
        )
    return Answer(
        title=_text(body.get("title"), 500), status=_text(body.get("state"), 100),
        url=_address(body.get("web_url"), target.api.split("/api/v4/", 1)[0]),
    )


def client_for(target: Target) -> httpx.AsyncClient:
    """The deployment's integration client: its TLS policy, and the address check again when a socket opens."""
    client: httpx.AsyncClient = create_integration_http_client(scope=target.scope, timeout=_TIMEOUT)
    return client


async def check_address(target: Target) -> None:
    if await egress_block_reason(target.api, scope=target.scope):
        raise LookupUnavailable(vocab.HOST_REFUSED.format(name=target.name))


async def ask(client: httpx.AsyncClient, target: Target, issue: str) -> Answer:
    """One issue. ``LookupStopped`` when asking for the next one makes no sense."""
    try:
        response = await client.get(
            f"{target.api}{quote(issue, safe='')}", params=target.params,
            headers={"Accept": "application/json", "User-Agent": "TestLookup/1.0", **target.headers},
        )
    except httpx.HTTPError as exc:
        raise LookupStopped(vocab.NOT_ANSWERED.format(name=target.name, what=type(exc).__name__)) from None
    code = response.status_code
    if code == 429 or (code == 403 and (
        response.headers.get("x-ratelimit-remaining") == "0" or "retry-after" in response.headers
    )):
        raise LookupStopped(vocab.SLOW_DOWN.format(name=target.name))
    if code in (401, 403):
        raise LookupStopped(vocab.SIGN_IN_REFUSED.format(name=target.name, status=code))
    if code in (301, 404, 410):         # 301: the issue was moved to a repository this project is not bound to
        shown = issue if target.tracker == vocab.JIRA else f"#{issue}"
        return Answer(error=vocab.NO_ISSUE.format(name=target.name, issue=shown))
    body = json_body(response, dict) if code == 200 else None
    if not body:
        raise LookupStopped(vocab.NOT_ANSWERED.format(name=target.name, what=f"HTTP {code}"))
    return _read(target, issue, body)


# ── what to ask for, and keeping it ──────────────────────────────────────────


async def due_keys(
    db: AsyncSession, project_id: uuid.UUID, target: Target, *, now: datetime, everything: bool = False,
) -> list[tuple[uuid.UUID, str]]:
    """``(requirement, issue)`` to ask for now: the never asked first, then the oldest answers."""
    statement = select(_R.id, _R.key_norm).where(_R.project_id == project_id, _R.status == vocab.ACTIVE)
    if not everything:
        statement = statement.where(or_(
            _R.tracker_checked_at.is_(None), _R.tracker_checked_at < now - timedelta(hours=vocab.LOOKUP_REFRESH_HOURS),
        ))
    rows = (await db.execute(statement.order_by(_R.tracker_checked_at.asc().nulls_first(), _R.key_norm))).all()
    asked = [(row.id, issue_of(target, row.key_norm)) for row in rows]
    return [(row_id, issue) for row_id, issue in asked if issue is not None][:vocab.LOOKUPS_PER_RUN]


def _tracker_is(project_id: uuid.UUID, tracker: str) -> Any:
    return select(Project.id).where(Project.id == project_id, Project.requirement_tracker == tracker).exists()


async def keep(
    db: AsyncSession, project_id: uuid.UUID, tracker: str, answers: list[tuple[uuid.UUID, Answer]], *, now: datetime,
) -> None:
    """Save the answers, unless the project looks elsewhere by now. They are no change of the requirement."""
    for row_id, answer in answers:
        await db.execute(
            update(_R).where(_R.id == row_id, _R.project_id == project_id, _tracker_is(project_id, tracker)).values(
                tracker=tracker, tracker_title=answer.title, tracker_status=answer.status, tracker_url=answer.url,
                tracker_error=answer.error, tracker_checked_at=now, updated_at=_R.updated_at,
            ).execution_options(synchronize_session=False)
        )


async def finish(db: AsyncSession, project_id: uuid.UUID, tracker: str, *, now: datetime, error: Optional[str]) -> None:
    await db.execute(
        update(Project).where(Project.id == project_id, Project.requirement_tracker == tracker).values(
            requirement_tracker_checked_at=now, requirement_tracker_error=error[:200] if error else None,
            updated_at=Project.updated_at,
        ).execution_options(synchronize_session=False)
    )


async def tracker_of(db: AsyncSession, project_id: uuid.UUID) -> Optional[str]:
    found: Optional[str] = await db.scalar(select(Project.requirement_tracker).where(Project.id == project_id))
    return found


async def projects_to_look_up(db: AsyncSession) -> list[uuid.UUID]:
    """The active projects that look their requirements up, the one that waited longest first."""
    statement = select(Project.id).where(
        Project.is_active.is_(True), Project.requirement_tracker.isnot(None),
    ).order_by(Project.requirement_tracker_checked_at.asc().nulls_first(), Project.id)
    return list((await db.execute(statement)).scalars().all())


# ── the project's setting ────────────────────────────────────────────────────


async def lookup_settings(db: AsyncSession, project_id: uuid.UUID) -> dict[str, Any]:
    """A ``RequirementLookupSettings`` body."""
    project = (
        await db.execute(
            select(Project.requirement_tracker, Project.requirement_tracker_checked_at, Project.requirement_tracker_error)
            .where(Project.id == project_id)
        )
    ).one()
    asked, missing = (
        await db.execute(
            select(func.count(), func.count().filter(_R.tracker_error.isnot(None)))
            .where(_R.project_id == project_id, _R.status == vocab.ACTIVE, _R.tracker_checked_at.isnot(None))
        )
    ).one()
    reasons = {tracker: await unavailable_reason(db, project_id, tracker) for tracker in vocab.TRACKERS}
    return {
        "project_id": project_id, "tracker": project.requirement_tracker,
        "checked_at": project.requirement_tracker_checked_at, "error": project.requirement_tracker_error,
        "looked_up": int(asked), "not_found": int(missing),
        "trackers": [
            {"tracker": tracker, "name": vocab.TRACKER_NAMES[tracker], "available": reason is None, "reason": reason}
            for tracker, reason in reasons.items()
        ],
    }


def _name(tracker: Optional[str]) -> str:
    return vocab.TRACKER_NAMES[tracker] if tracker else "nowhere"


async def choose_tracker(db: AsyncSession, project_id: uuid.UUID, tracker: Optional[str], actor: User) -> bool:
    """Look the project's keys up in ``tracker`` from now on, or nowhere; False when that is how it is already.

    What another tracker answered is removed. Stages only; the route commits.
    """
    before = await db.scalar(
        select(Project.requirement_tracker).where(Project.id == project_id).with_for_update()
    )
    if before == tracker:
        return False
    await db.execute(
        update(Project).where(Project.id == project_id).values(
            requirement_tracker=tracker, requirement_tracker_checked_at=None, requirement_tracker_error=None,
        ).execution_options(synchronize_session=False)
    )
    await db.execute(
        update(_R).where(_R.project_id == project_id, _R.tracker.isnot(None)).values(
            tracker=None, tracker_title=None, tracker_status=None, tracker_url=None, tracker_error=None,
            tracker_checked_at=None, updated_at=_R.updated_at,
        ).execution_options(synchronize_session=False)
    )
    await audit_event(
        db, "project", project_id, project_id, "requirement_look_up_changed", actor,
        old_values={"look_up_in": _name(before)}, new_values={"look_up_in": _name(tracker)},
        details=f"Requirements are looked up in {_name(tracker)}" if tracker else "Requirements are no longer looked up",
    )
    return True


def queue_lookup(project_id: uuid.UUID) -> bool:
    """Queue a look-up of the project's keys; False when the task queue is down (the hourly one does it later)."""
    try:
        from app.worker.tasks import look_up_requirements  # noqa: PLC0415

        look_up_requirements.apply_async(kwargs={"project_id": str(project_id)})
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("requirement_lookup_not_queued", project_id=str(project_id), error_type=type(exc).__name__)
        return False
