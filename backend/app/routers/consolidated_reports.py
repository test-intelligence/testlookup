"""A signed-in recipient's single email covering several project scopes."""
import asyncio
import logging
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.analytics_errors import analytics_error_contract
from app.core.analytics_read_layer import enforce_rate_limit
from app.core.deps import _api_key_bound_project, require_role
from app.db.postgres import get_db, release_read_connection
from app.models.postgres import Project, User, UserRole
from app.models.viz_contracts import MAX_SUITES, MAX_SUITE_NAME_LENGTH
from app.routers.reports import RELAY_TIMEOUT, _relay_status
from app.services import report_service
from app.services.activity.service import ActorRef, record as record_activity
from app.services.analytics_scope import parse_suite_names
from app.services.notification import egress, email_service, report_content
from app.services.notification.consolidated_mailbox import personal_consolidated_address

router = APIRouter(prefix="/api/v1/reports", tags=["Reports"])
logger = logging.getLogger("routers.consolidated_reports")


class ConsolidatedProjectSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: uuid.UUID
    suites: list[Annotated[str, Field(min_length=1, max_length=MAX_SUITE_NAME_LENGTH)]] = Field(
        default_factory=list, max_length=MAX_SUITES,
        description="Exact effective suite names within this project. An empty list selects all suites.",
    )

    @field_validator("suites")
    @classmethod
    def nonblank_names(cls, values: list[str]) -> list[str]:
        if any(not name.strip() for name in values):
            raise ValueError("A selected suite name cannot be blank.")
        return values


class ConsolidatedReportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    days: int = Field(default=7, strict=True, ge=1, le=90)
    projects: list[ConsolidatedProjectSelection] = Field(min_length=2, max_length=10)

    @field_validator("projects")
    @classmethod
    def distinct_projects(cls, value: list[ConsolidatedProjectSelection]) -> list[ConsolidatedProjectSelection]:
        if len({item.project_id for item in value}) != len(value):
            raise ValueError("Select each project once.")
        return value


class ConsolidatedReportResponse(BaseModel):
    status: Literal["sent"] = "sent"
    sent_to: Literal[1] = 1
    window_days: int


async def _account_scope(
    db: AsyncSession, user_id: uuid.UUID, selection: dict[uuid.UUID, tuple[str, ...]],
) -> tuple[str, dict[uuid.UUID, frozenset[str]]]:
    from app.services.consolidated_email_report import SUPPORTED_SECTIONS

    address = await personal_consolidated_address(db, user_id)
    if not address:
        raise HTTPException(403, detail="A personal account with a unique, deliverable email address is required.")

    choices = await report_content.recipient_sections_batch(db, {(user_id, pid) for pid in selection})
    active = set(await db.scalars(select(Project.id).where(Project.id.in_(selection), Project.is_active.is_(True))))
    if any(pid not in active or (user_id, pid) not in choices for pid in selection):
        raise HTTPException(404, detail="One or more selected projects are unavailable.")
    allowed = {pid: choices[(user_id, pid)] & SUPPORTED_SECTIONS for pid in selection}
    if any(suites and "suites" not in allowed[pid] for pid, suites in selection.items()):
        raise HTTPException(422, detail="Suite details are disabled for a selected project. Choose all suites for that project.")
    included = {pid: sections for pid, sections in allowed.items() if sections}
    if not included:
        raise HTTPException(422, detail="Enable a project, run, results, or suite section in your email report settings.")
    return address, included


@router.post("/email-consolidated", response_model=ConsolidatedReportResponse)
@analytics_error_contract
async def email_consolidated_report(
    request: Request, body: ConsolidatedReportRequest, db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.VIEWER)),
):
    """Email one consolidated report to the caller's account mailbox using current per-project content selections."""
    from app.services.consolidated_email_report import (
        ConsolidatedProjectUnavailable, build_consolidated_report, render_consolidated_email,
    )

    if _api_key_bound_project(current_user) is not None:
        raise HTTPException(403, detail="A project-bound key cannot request a multi-project report.")
    await enforce_rate_limit(request, current_user, route="/api/v1/reports/email-consolidated", limit="5/minute")
    selection = {p.project_id: parse_suite_names(p.suites) for p in body.projects}
    user_id = current_user.id
    address, sections = await _account_scope(db, user_id, selection)
    await release_read_connection(db)
    cfg, _code, reason = await _relay_status()
    if cfg is None:
        raise HTTPException(503, detail=reason)
    try:
        await egress.assert_recipients_allowed_async(email_service.smtp_host(cfg), [address])
    except egress.OfflineEgressBlocked as exc:
        raise HTTPException(503, detail=str(exc)) from None

    try:
        report = await build_consolidated_report(
            db, project_suites={pid: selection[pid] for pid in sections}, sections_by_project=sections, days=body.days,
        )
    except ConsolidatedProjectUnavailable:
        raise HTTPException(404, detail="One or more selected projects are unavailable.") from None
    subject, html, plain = render_consolidated_email(report)
    # The report can take several reads. Apply the current mailbox and topic choices
    # again immediately before releasing the connection for SMTP.
    if (address, sections) != await _account_scope(db, user_id, selection):
        raise HTTPException(409, detail="Your email address or report settings changed. Request the report again.")
    await release_read_connection(db)
    try:
        async with asyncio.timeout(report_service.SEND_TIMEOUT_S):
            await email_service.send_html_email(address, subject, html, text_body=plain, smtp_cfg=cfg)
    except TimeoutError:
        raise HTTPException(504, detail=RELAY_TIMEOUT) from None
    except egress.OfflineEgressBlocked as exc:
        raise HTTPException(503, detail=str(exc)) from None
    except Exception as exc:  # noqa: BLE001 -- SMTP errors can contain credentials or addresses
        logger.warning("Consolidated report delivery failed: %s", type(exc).__name__)
        raise HTTPException(502, detail="The mail relay refused the report.") from None

    try:
        for pid in sections:
            await record_activity(
                db, project_id=pid, event_type="report.emailed", actor=ActorRef.from_user(current_user),
                entity_id=str(pid), entity_type="export", entity_label=f"Consolidated summary, last {body.days} days",
                context={"count": 1, "window_days": body.days},
            )
        await db.commit()
    except SQLAlchemyError as exc:
        # The relay already accepted this message. A history failure cannot undo
        # that handoff; telling the caller to retry may send a second copy.
        await db.rollback()
        logger.warning("Consolidated report accepted but activity write failed: %s", type(exc).__name__)
    return ConsolidatedReportResponse(window_days=body.days)
