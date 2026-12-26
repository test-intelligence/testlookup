"""Request-local ORM visibility for registered project agents."""

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import ORMExecuteState, with_loader_criteria

from app.models.postgres import ManagedTestCase


def _filter_cases(state: ORMExecuteState) -> None:
    if state.is_select:
        # Apply to direct gets, lists, aliases and joins. A condition here also
        # covers the ordinary case API used by the existing MCP library tools.
        state.statement = state.statement.options(
            with_loader_criteria(
                ManagedTestCase,
                lambda case: (
                    case.pr_draft_decision.is_(None)
                    | (case.pr_draft_decision == "accepted")
                ),
                include_aliases=True,
            )
        )


def restrict_agent_reads(db: AsyncSession) -> None:
    """The authentication session is request-scoped. Never install a global filter."""
    session = db.sync_session
    if not event.contains(session, "do_orm_execute", _filter_cases):
        event.listen(session, "do_orm_execute", _filter_cases)
