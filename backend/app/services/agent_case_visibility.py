"""Request-local ORM visibility for registered project agents."""

from uuid import UUID
from fastapi import HTTPException, Request
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import ORMExecuteState, with_loader_criteria

from app.models.postgres import ManagedTestCase


# This list is intentionally narrow. Match the registered handler, never the
# URL supplied by the caller. Direct auth dependencies, downloads and streams
# without a reviewed endpoint have no access to a protected project.
_SAFE = {
    ("app.routers.auth", "get_me"),
    ("app.routers.change_requests", "list_pull_requests"),
    ("app.routers.change_requests", "draft_status"),
    ("app.routers.change_requests", "generate_again"),
    ("app.routers.mcp_write_approvals", "propose_write"),
    ("app.routers.mcp_write_approvals", "approval_status"),
    ("app.routers.mcp_write_approvals", "consume_write"),
    ("app.routers.mcp_write_approvals", "record_execution"),
}


async def require_safe_access(
    db: AsyncSession, project: UUID | None, request: Request | None = None
) -> None:
    endpoint = request.scope.get("endpoint") if request else None
    if endpoint and (endpoint.__module__, endpoint.__name__) in _SAFE:
        return
    # Check the table directly so the agent ORM filter cannot mask this policy decision.
    cases = ManagedTestCase.__table__.c
    protected = (
        select(cases.id)
        .where(
            cases.project_id == project,
            cases.hidden_from_agents.is_(True),
        )
        .exists()
    )
    if not project or await db.scalar(select(protected)):
        raise HTTPException(
            403, "This project limits agents to draft requests and progress."
        )


def _filter_cases(state: ORMExecuteState) -> None:
    if state.is_select:
        # Apply to direct gets, lists, aliases and joins. A condition here also
        # covers the ordinary case API used by the existing MCP library tools.
        state.statement = state.statement.options(
            with_loader_criteria(
                ManagedTestCase,
                lambda case: (
                    case.hidden_from_agents.is_(False)
                    & (
                        case.pr_draft_decision.is_(None)
                        | (case.pr_draft_decision == "accepted")
                    )
                ),
                include_aliases=True,
            )
        )


def restrict_agent_reads(db: AsyncSession) -> None:
    """The authentication session is request-scoped. Never install a global filter."""
    session = db.sync_session
    if not event.contains(session, "do_orm_execute", _filter_cases):
        event.listen(session, "do_orm_execute", _filter_cases)
