"""The MCP write-approval gate against a real (in-memory SQLite) database.

``tests/regression/test_mcp_write_approval_boundary.py`` pins the pure halves
(receipts, canonical arguments, the browser-credential rule) with fakes. This
module drives the SQL halves end to end with the real ORM models:

* ``resolve_project_and_state`` / ``_lock_target_state`` — every action
  resolves the OWNING project from the target row (never from the caller's
  word), a supplied ``project_id`` that does not own the target is refused, an
  inactive project or a missing target is refused, and the state digest moves
  when the reviewed target moves;
* ``propose`` / ``load_for_proposer`` / ``load_for_review`` / ``decide`` —
  only a member holding the action's role in the target's project may propose
  or review; a reviewer must be a separate browser session; a decided proposal
  cannot be decided again; an expired one cannot be decided; a failed factor
  leaves it pending;
* the full chain propose → approve → consume → enforce_execution.

The schema is every ``Base.metadata`` table re-declared loosely (columns only:
no CHECK / FK / index / server default, JSONB as JSON) because several of the
real CHECKs use PostgreSQL regex operators SQLite cannot parse. Statements
still compile against the real ``Base`` tables. SQLite ignores ``FOR UPDATE``,
so the lock tests assert on the statements issued, not on blocking.

The second factor is replaced at the narrowest seam (``load_totp_secret`` /
``verify_totp``) as in the boundary regression; the failure path runs the real
``load_policy`` / ``register_failed_attempt``.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import Column, MetaData, Table, select, update
from sqlalchemy import types as sqltypes
from sqlalchemy.dialects import sqlite
from sqlalchemy.dialects.sqlite import DATETIME as SQLITE_DATETIME
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core import credential_context
from app.models.postgres import (
    AgentConfig,
    AIAnalysis,
    Base,
    FlakyQuarantineRequest,
    McpWriteApproval,
    NotificationTransitionPolicy,
    Project,
    ProjectMember,
    Release,
    SettingsAuditLog,
    TestCase as CaseRow,
    TestRun as RunRow,
    User,
    UserRole,
)
from app.services import mcp_write_approval_service as approvals

Refused = approvals.ApprovalRefused


# ── a loose SQLite copy of the schema ─────────────────────────────────────────


class _AwareDateTime(SQLITE_DATETIME):
    """SQLite drops the zone; the service compares with aware ``now``."""

    def result_processor(self, dialect, coltype):  # noqa: D102
        inner = super().result_processor(dialect, coltype)

        def process(value):
            parsed = inner(value) if inner is not None else value
            if isinstance(parsed, datetime) and parsed.tzinfo is None:
                return parsed.replace(tzinfo=timezone.utc)
            return parsed

        return process


def _loose_metadata() -> MetaData:
    metadata = MetaData()
    dialect = sqlite.dialect()
    for name, source in Base.metadata.tables.items():
        columns = []
        for column in source.columns:
            kind = column.type
            try:
                kind.compile(dialect=dialect)
            except Exception:  # noqa: BLE001 - JSONB has no SQLite DDL
                kind = sqltypes.JSON()
            columns.append(
                Column(column.name, kind, primary_key=column.primary_key, nullable=True)
            )
        Table(name, metadata, *columns)
    return metadata


@pytest.fixture
async def maker():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    dialect = engine.sync_engine.dialect
    dialect.colspecs = {**dialect.colspecs, sqltypes.DateTime: _AwareDateTime}
    async with engine.begin() as conn:
        await conn.run_sync(_loose_metadata().create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


# ── the world: two tenants and their people ───────────────────────────────────

FINGERPRINT = "fp-checkout-login"


@dataclass
class World:
    project_a: uuid.UUID
    project_b: uuid.UUID
    project_off: uuid.UUID
    lead: uuid.UUID  # QA_LEAD in A: the proposer
    reviewer: uuid.UUID  # QA_LEAD in A, MFA enrolled
    outsider: uuid.UUID  # QA_LEAD in B only
    engineer: uuid.UUID  # QA_ENGINEER in A (below every QA_LEAD action)
    run_a: uuid.UUID
    run_b: uuid.UUID
    run_off: uuid.UUID
    case_a: uuid.UUID
    analysis_a: uuid.UUID
    release_a: uuid.UUID
    quarantine_a: uuid.UUID
    quarantine_a2: uuid.UUID
    quarantine_b: uuid.UUID


def _user(name: str, role: UserRole) -> User:
    return User(
        id=uuid.uuid4(),
        email=f"{name}@example.org",
        username=name,
        full_name=name.title(),
        hashed_password="x",
        role=role.value,
        is_active=True,
        mfa_enabled=True,
        failed_login_attempts=0,
    )


@pytest.fixture
async def world(maker) -> World:
    t0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
    a, b, off = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    lead, reviewer = _user("lena", UserRole.QA_LEAD), _user("rita", UserRole.QA_LEAD)
    outsider, engineer = (
        _user("otto", UserRole.QA_LEAD),
        _user("eric", UserRole.QA_ENGINEER),
    )
    run_a, run_b, run_off = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    case_a, analysis_a, release_a = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    qa, qa2, qb = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    async with maker() as db:
        db.add_all(
            [
                Project(id=a, name="A", slug="a", is_active=True),
                Project(id=b, name="B", slug="b", is_active=True),
                Project(id=off, name="Off", slug="off", is_active=False),
                lead,
                reviewer,
                outsider,
                engineer,
            ]
        )
        db.add_all(
            [
                ProjectMember(
                    id=uuid.uuid4(),
                    user_id=lead.id,
                    project_id=a,
                    role=UserRole.QA_LEAD.value,
                ),
                ProjectMember(
                    id=uuid.uuid4(),
                    user_id=reviewer.id,
                    project_id=a,
                    role=UserRole.QA_LEAD.value,
                ),
                ProjectMember(
                    id=uuid.uuid4(),
                    user_id=outsider.id,
                    project_id=b,
                    role=UserRole.QA_LEAD.value,
                ),
                ProjectMember(
                    id=uuid.uuid4(),
                    user_id=engineer.id,
                    project_id=a,
                    role=UserRole.QA_ENGINEER.value,
                ),
                RunRow(id=run_a, project_id=a, status="completed", updated_at=t0),
                RunRow(id=run_b, project_id=b, status="completed", updated_at=t0),
                RunRow(id=run_off, project_id=off, status="completed", updated_at=t0),
                CaseRow(
                    id=case_a,
                    test_run_id=run_a,
                    test_fingerprint=FINGERPRINT,
                    test_name="login",
                    status="failed",
                    triage_status="new",
                    updated_at=t0,
                ),
                AIAnalysis(
                    id=analysis_a,
                    test_case_id=case_a,
                    failure_category="product_bug",
                    created_at=t0,
                ),
                Release(
                    id=release_a,
                    project_id=a,
                    name="R1",
                    status="planned",
                    is_active=True,
                    updated_at=t0,
                ),
                FlakyQuarantineRequest(
                    id=qa,
                    project_id=a,
                    test_fingerprint="fp-1",
                    test_name="t1",
                    status="active",
                    consecutive_passes=5,
                    ready_to_promote=True,
                    updated_at=t0,
                ),
                FlakyQuarantineRequest(
                    id=qa2,
                    project_id=a,
                    test_fingerprint="fp-2",
                    test_name="t2",
                    status="active",
                    consecutive_passes=3,
                    ready_to_promote=False,
                    updated_at=t0,
                ),
                FlakyQuarantineRequest(
                    id=qb,
                    project_id=b,
                    test_fingerprint="fp-b",
                    test_name="tb",
                    status="active",
                    consecutive_passes=5,
                    ready_to_promote=True,
                    updated_at=t0,
                ),
            ]
        )
        await db.commit()
    return World(
        project_a=a,
        project_b=b,
        project_off=off,
        lead=lead.id,
        reviewer=reviewer.id,
        outsider=outsider.id,
        engineer=engineer.id,
        run_a=run_a,
        run_b=run_b,
        run_off=run_off,
        case_a=case_a,
        analysis_a=analysis_a,
        release_a=release_a,
        quarantine_a=qa,
        quarantine_a2=qa2,
        quarantine_b=qb,
    )


def as_mcp_key(key_id: uuid.UUID) -> None:
    credential_context.bind(
        credential_context.KIND_API_KEY, key_id, scope_identity=f"key:{key_id}"
    )


def as_browser(session: str) -> None:
    credential_context.bind(
        credential_context.KIND_SESSION, None, scope_identity=f"session:{session}"
    )


@pytest.fixture(autouse=True)
def _unbound():
    credential_context.REQUEST_CREDENTIAL_CTX.set(None)
    credential_context.REQUEST_CREDENTIAL_SCOPE_CTX.set(None)
    yield


def share_args(world: World, **extra: Any) -> dict[str, Any]:
    return {
        "run_id": str(world.run_a),
        "expiry_days": 7,
        "layout": "executive",
        **extra,
    }


async def _code(awaitable) -> tuple[str, int]:
    with pytest.raises(Refused) as caught:
        await awaitable
    return caught.value.code, caught.value.status_code


# ── resolve_project_and_state: tenant ownership comes from the target row ─────


async def test_report_share_resolves_the_owning_project_and_tracks_state(maker, world):
    async with maker() as db:
        first = await approvals.resolve_project_and_state(
            db, "report.share", share_args(world)
        )
        again = await approvals.resolve_project_and_state(
            db, "report.share", share_args(world)
        )
        assert first == again
        assert first[0] == world.project_a
        await db.execute(
            update(RunRow).where(RunRow.id == world.run_a).values(status="running")
        )
        moved = await approvals.resolve_project_and_state(
            db, "report.share", share_args(world)
        )
    assert moved[0] == world.project_a
    assert moved[1] != first[1]


@pytest.mark.parametrize(
    ("action", "arguments"),
    [
        ("report.share", {"run_id": None}),
        ("quarantine.approve", {"request_id": None}),
        ("quarantine.release", {"request_id": None}),
        ("failure.assign", {"test_case_id": None}),
        ("release.evaluate", {"release_id": None}),
        ("compliance.generate", {"release_id": None}),
        ("agent.invoke", {"test_run_id": None, "agent_id": "triage"}),
        ("classification.correct", {"analysis_id": None, "fingerprint": FINGERPRINT}),
    ],
)
async def test_an_unknown_target_is_not_found(maker, world, action, arguments):
    filled = {
        key: (str(uuid.uuid4()) if value is None else value)
        for key, value in arguments.items()
    }
    async with maker() as db:
        assert await _code(approvals.resolve_project_and_state(db, action, filled)) == (
            "target_not_found",
            404,
        )


async def test_a_supplied_project_that_does_not_own_the_target_is_refused(maker, world):
    async with maker() as db:
        invoke = {
            "agent_id": "triage",
            "test_run_id": str(world.run_a),
            "project_id": str(world.project_b),
        }
        assert await _code(
            approvals.resolve_project_and_state(db, "agent.invoke", invoke)
        ) == (
            "project_mismatch",
            409,
        )
        correct = {
            "analysis_id": str(world.analysis_a),
            "fingerprint": FINGERPRINT,
            "project_id": str(world.project_b),
        }
        assert await _code(
            approvals.resolve_project_and_state(db, "classification.correct", correct)
        ) == (
            "project_mismatch",
            409,
        )
        # The same arguments naming the owning project resolve.
        invoke["project_id"] = str(world.project_a)
        project_id, _ = await approvals.resolve_project_and_state(
            db, "agent.invoke", invoke
        )
    assert project_id == world.project_a


async def test_a_target_in_an_inactive_project_is_refused(maker, world):
    async with maker() as db:
        arguments = {
            "run_id": str(world.run_off),
            "expiry_days": 7,
            "layout": "executive",
        }
        assert await _code(
            approvals.resolve_project_and_state(db, "report.share", arguments)
        ) == (
            "project_not_found",
            404,
        )


async def test_quarantine_decisions_resolve_from_the_request_row(maker, world):
    arguments = {"request_id": str(world.quarantine_a)}
    async with maker() as db:
        project_id, digest = await approvals.resolve_project_and_state(
            db, "quarantine.approve", arguments
        )
        assert project_id == world.project_a
        other, _ = await approvals.resolve_project_and_state(
            db,
            "quarantine.reject",
            {"request_id": str(world.quarantine_b)},
        )
        assert other == world.project_b
        await db.execute(
            update(FlakyQuarantineRequest)
            .where(FlakyQuarantineRequest.id == world.quarantine_a)
            .values(consecutive_passes=6)
        )
        _, moved = await approvals.resolve_project_and_state(
            db, "quarantine.approve", arguments
        )
    assert moved != digest


async def test_classification_correct_needs_the_analysis_fingerprint(maker, world):
    async with maker() as db:
        right = {"analysis_id": str(world.analysis_a), "fingerprint": FINGERPRINT}
        project_id, _ = await approvals.resolve_project_and_state(
            db, "classification.correct", right
        )
        assert project_id == world.project_a
        wrong = {"analysis_id": str(world.analysis_a), "fingerprint": "fp-someone-else"}
        assert await _code(
            approvals.resolve_project_and_state(db, "classification.correct", wrong)
        ) == (
            "target_not_found",
            404,
        )


async def test_classification_outcome_is_scoped_to_the_supplied_project(maker, world):
    async with maker() as db:
        own = {
            "project_id": str(world.project_a),
            "fingerprint": FINGERPRINT,
            "outcome": "fixed",
        }
        project_id, digest = await approvals.resolve_project_and_state(
            db, "classification.outcome", own
        )
        assert project_id == world.project_a
        # The fingerprint exists only in A: naming B finds nothing (no cross-tenant read).
        other = {**own, "project_id": str(world.project_b)}
        assert await _code(
            approvals.resolve_project_and_state(db, "classification.outcome", other)
        ) == (
            "target_not_found",
            404,
        )
        for broken in (
            {"fingerprint": FINGERPRINT},
            {"project_id": str(world.project_a), "fingerprint": 7},
        ):
            assert await _code(
                approvals.resolve_project_and_state(
                    db, "classification.outcome", broken
                )
            ) == (
                "target_invalid",
                422,
            )
        # A newer analysis of the same fingerprint is the reviewed state.
        newer_case = uuid.uuid4()
        db.add_all(
            [
                CaseRow(
                    id=newer_case,
                    test_run_id=world.run_a,
                    test_fingerprint=FINGERPRINT,
                    test_name="login",
                ),
                AIAnalysis(
                    id=uuid.uuid4(),
                    test_case_id=newer_case,
                    failure_category="infra",
                    created_at=datetime(2026, 12, 2, tzinfo=timezone.utc),
                ),
            ]
        )
        await db.flush()
        _, moved = await approvals.resolve_project_and_state(
            db, "classification.outcome", own
        )
    assert moved != digest


async def test_failure_assign_resolves_through_the_run(maker, world):
    arguments = {
        "test_case_id": str(world.case_a),
        "new_assignee_user_id": str(world.reviewer),
    }
    async with maker() as db:
        project_id, digest = await approvals.resolve_project_and_state(
            db, "failure.assign", arguments
        )
        assert project_id == world.project_a
        await db.execute(
            update(CaseRow)
            .where(CaseRow.id == world.case_a)
            .values(assigned_to_user_id=world.lead)
        )
        _, moved = await approvals.resolve_project_and_state(
            db, "failure.assign", arguments
        )
    assert moved != digest


async def test_transition_policy_state_is_the_default_until_a_row_exists(maker, world):
    arguments = {"project_id": str(world.project_a), "transitions_enabled": True}
    async with maker() as db:
        project_id, default = await approvals.resolve_project_and_state(
            db,
            "notifications.transition_policy",
            arguments,
        )
        assert project_id == world.project_a
        assert default == approvals._digest(["default"])
        db.add(
            NotificationTransitionPolicy(
                id=uuid.uuid4(),
                project_id=world.project_a,
                transitions_enabled=False,
                per_run_events_enabled=True,
                enabled_events=["new_failure"],
                consecutive_failure_threshold=3,
            )
        )
        await db.flush()
        _, stored = await approvals.resolve_project_and_state(
            db, "notifications.transition_policy", arguments
        )
        assert stored != default
        assert await _code(
            approvals.resolve_project_and_state(
                db,
                "notifications.transition_policy",
                {"transitions_enabled": True},
            )
        ) == ("project_id_invalid", 422)
        assert await _code(
            approvals.resolve_project_and_state(
                db,
                "notifications.transition_policy",
                {"project_id": str(uuid.uuid4())},
            )
        ) == ("project_not_found", 404)


@pytest.mark.parametrize("action", ["compliance.generate", "release.evaluate"])
async def test_release_actions_resolve_from_the_release(maker, world, action):
    async with maker() as db:
        project_id, digest = await approvals.resolve_project_and_state(
            db,
            action,
            {"release_id": str(world.release_a)},
        )
        assert project_id == world.project_a
        await db.execute(
            update(Release)
            .where(Release.id == world.release_a)
            .values(status="released")
        )
        _, moved = await approvals.resolve_project_and_state(
            db, action, {"release_id": str(world.release_a)}
        )
    assert moved != digest


async def test_agent_config_is_read_from_the_runs_own_project(maker, world):
    arguments = {"agent_id": "triage", "test_run_id": str(world.run_a)}
    async with maker() as db:
        project_id, default = await approvals.resolve_project_and_state(
            db, "agent.invoke", arguments
        )
        assert project_id == world.project_a
        # Another tenant's config for the same agent does not move A's snapshot.
        db.add(
            AgentConfig(
                id=uuid.uuid4(),
                project_id=world.project_b,
                agent_id="triage",
                enabled=False,
                mode="manual",
                config_version=9,
            )
        )
        await db.flush()
        assert await approvals.resolve_project_and_state(
            db, "agent.invoke", arguments
        ) == (project_id, default)
        db.add(
            AgentConfig(
                id=uuid.uuid4(),
                project_id=world.project_a,
                agent_id="triage",
                enabled=True,
                mode="auto",
                config_version=1,
            )
        )
        await db.flush()
        _, configured = await approvals.resolve_project_and_state(
            db, "agent.invoke", arguments
        )
    assert configured != default


def _candidate(
    request_id: uuid.UUID,
    name: str,
    fingerprint: str,
    passes: int,
    status: str = "active",
):
    return {
        "request_id": str(request_id),
        "test_name": name,
        "fingerprint": fingerprint,
        "status": status,
        "consecutive_passes": passes,
    }


async def test_bulk_promotion_checks_every_candidate(maker, world):
    good = _candidate(world.quarantine_a, "t1", "fp-1", 5)
    project = str(world.project_a)
    async with maker() as db:
        project_id, _ = await approvals.resolve_project_and_state(
            db,
            "quarantine.promote",
            {"project_id": project, "candidates": [good]},
        )
        assert project_id == world.project_a

        async def refused(
            candidates: Any, project_id: str = project
        ) -> tuple[str, int]:
            return await _code(
                approvals.resolve_project_and_state(
                    db,
                    "quarantine.promote",
                    {"project_id": project_id, "candidates": candidates},
                )
            )

        assert await refused([]) == ("candidates_required", 422)
        assert await refused("all") == ("candidates_required", 422)
        assert await refused([good, good]) == ("candidates_invalid", 422)
        assert await refused([good, "x"]) == ("candidates_invalid", 422)
        # Another tenant's request cannot ride along in A's promotion.
        assert await refused(
            [good, _candidate(world.quarantine_b, "tb", "fp-b", 5)]
        ) == ("target_not_found", 404)
        assert await refused(
            [_candidate(world.quarantine_a, "t1", "fp-1", 5)], str(world.project_b)
        ) == (
            "target_not_found",
            404,
        )
        assert await refused([_candidate(uuid.uuid4(), "t1", "fp-1", 5)]) == (
            "target_not_found",
            404,
        )
        # What the reviewer saw must still be true, and the request must be ready.
        assert await refused([_candidate(world.quarantine_a, "t1", "fp-1", 4)]) == (
            "approval_target_drifted",
            409,
        )
        assert await refused(
            [_candidate(world.quarantine_a, "t1", "fp-1", 5, "expired")]
        ) == (
            "approval_target_drifted",
            409,
        )
        assert await refused([_candidate(world.quarantine_a2, "t2", "fp-2", 3)]) == (
            "approval_target_drifted",
            409,
        )


async def test_an_unsupported_action_is_refused(maker, world):
    async with maker() as db:
        assert await _code(
            approvals.resolve_project_and_state(db, "project.delete", {})
        ) == (
            "action_not_supported",
            422,
        )
        assert await _code(approvals._lock_target_state(db, "project.delete", {})) == (
            "action_not_supported",
            422,
        )


# ── _lock_target_state: the locked rows are the reviewed rows ─────────────────


class _Spy:
    """Records every statement the session executes."""

    def __init__(self, db):
        self.db, self.statements = db, []

    async def execute(self, statement, *args, **kwargs):
        self.statements.append(statement)
        return await self.db.execute(statement, *args, **kwargs)


def _locked_tables(statements: list[Any]) -> list[str]:
    tables = []
    for statement in statements:
        if getattr(statement, "_for_update_arg", None) is None:
            continue
        tables.append(statement.columns_clause_froms[0].name)
    return tables


def _lock_cases(world: World) -> list[tuple[str, dict[str, Any], list[str]]]:
    return [
        (
            "quarantine.approve",
            {"request_id": str(world.quarantine_a)},
            ["flaky_quarantine_requests"],
        ),
        (
            "quarantine.promote",
            {
                "project_id": str(world.project_a),
                "candidates": [_candidate(world.quarantine_a, "t1", "fp-1", 5)],
            },
            ["flaky_quarantine_requests"],
        ),
        (
            "classification.correct",
            {"analysis_id": str(world.analysis_a), "fingerprint": FINGERPRINT},
            ["ai_analysis", "test_cases"],
        ),
        (
            "classification.outcome",
            {"project_id": str(world.project_a), "fingerprint": FINGERPRINT},
            ["ai_analysis"],
        ),
        ("failure.assign", {"test_case_id": str(world.case_a)}, ["test_cases"]),
        (
            "notifications.transition_policy",
            {"project_id": str(world.project_a)},
            ["projects", "notification_transition_policies"],
        ),
        ("compliance.generate", {"release_id": str(world.release_a)}, ["releases"]),
        ("release.evaluate", {"release_id": str(world.release_a)}, ["releases"]),
        (
            "agent.invoke",
            {
                "agent_id": "triage",
                "test_run_id": str(world.run_a),
                "project_id": str(world.project_a),
            },
            ["test_runs", "agent_configs"],
        ),
        ("report.share", share_args(world), ["test_runs"]),
    ]


async def test_for_update_locks_the_target_rows_then_resolves_the_same_answer(
    maker, world
):
    for action, arguments, tables in _lock_cases(world):
        async with maker() as db:
            unlocked = await approvals.resolve_project_and_state(db, action, arguments)
            spy = _Spy(db)
            locked = await approvals.resolve_project_and_state(
                spy, action, arguments, for_update=True
            )
        assert locked == unlocked, action
        assert unlocked[0] == world.project_a, action
        assert _locked_tables(spy.statements) == tables, action


async def test_lock_refuses_malformed_or_missing_targets(maker, world):
    async with maker() as db:
        lock = approvals._lock_target_state
        assert await _code(lock(db, "quarantine.promote", {"candidates": "all"})) == (
            "candidates_invalid",
            422,
        )
        assert await _code(lock(db, "quarantine.promote", {"candidates": ["x"]})) == (
            "candidates_invalid",
            422,
        )
        assert await _code(
            lock(db, "classification.correct", {"analysis_id": str(uuid.uuid4())})
        ) == (
            "target_not_found",
            404,
        )
        assert await _code(lock(db, "report.share", {"run_id": "not-a-uuid"})) == (
            "run_id_invalid",
            422,
        )


# ── the lifecycle: propose, load, decide ──────────────────────────────────────


async def _people(db, world: World) -> SimpleNamespace:
    return SimpleNamespace(
        **{
            name: await db.get(User, getattr(world, name))
            for name in ("lead", "reviewer", "outsider", "engineer")
        }
    )


async def _propose(maker, world: World, key_id: uuid.UUID, **extra: Any) -> uuid.UUID:
    as_mcp_key(key_id)
    async with maker() as db:
        lead = await db.get(User, world.lead)
        row = await approvals.propose(
            db, action="report.share", arguments=share_args(world, **extra), user=lead
        )
        await db.commit()
        return row.id


@pytest.fixture
def factor(monkeypatch):
    """A valid TOTP for anyone, counted."""
    verify = MagicMock(return_value=123)
    monkeypatch.setattr(
        approvals.mfa_service,
        "load_totp_secret",
        AsyncMock(return_value=SimpleNamespace(usable=True, secret="seed")),
    )
    monkeypatch.setattr(approvals.mfa_service, "verify_totp", verify)
    return verify


async def _audit_actions(db, approval_id: uuid.UUID) -> list[str]:
    """The audit events of one approval, sorted (``created_at`` is a server default SQLite leaves empty)."""
    rows = await db.execute(
        select(SettingsAuditLog.action).where(
            SettingsAuditLog.setting_key == f"mcp_approval:{approval_id}"
        )
    )
    return sorted(rows.scalars())


async def test_propose_binds_project_arguments_and_credential(maker, world):
    key_id = uuid.uuid4()
    stale = uuid.uuid4()
    async with maker() as db:
        db.add(
            McpWriteApproval(
                id=stale,
                project_id=world.project_a,
                action="report.share",
                arguments={"run_id": "old"},
                argument_digest="a" * 64,
                state_digest="b" * 64,
                proposed_by_id=world.lead,
                proposer_credential_kind="api_key",
                proposer_scope_digest="c" * 64,
                status="pending",
                expires_at=datetime.now(timezone.utc) - timedelta(minutes=1),
            )
        )
        await db.commit()
    approval_id = await _propose(maker, world, key_id, run_id=str(world.run_a).upper())

    async with maker() as db:
        row = await db.get(McpWriteApproval, approval_id)
        assert row.status == "pending"
        assert row.project_id == world.project_a
        assert row.arguments == share_args(world)  # the uuid is canonical (lower case)
        assert (
            row.argument_digest
            == approvals.canonical_arguments("report.share", share_args(world))[1]
        )
        assert (
            row.state_digest
            == (
                await approvals.resolve_project_and_state(
                    db, "report.share", row.arguments
                )
            )[1]
        )
        assert row.proposed_by_id == world.lead
        assert row.proposer_credential_kind == credential_context.KIND_API_KEY
        assert row.proposer_credential_id == key_id
        assert row.proposer_scope_digest == credential_context.scope_digest()
        assert row.approved_by_id is None
        remaining = row.expires_at - datetime.now(timezone.utc)
        assert timedelta(minutes=4) < remaining <= approvals.APPROVAL_TTL
        assert await _audit_actions(db, approval_id) == ["proposed"]
        # Proposing swept the abandoned proposal's tenant payload.
        assert (await db.get(McpWriteApproval, stale)).arguments == {}


@pytest.mark.parametrize("who", ["outsider", "engineer"])
async def test_only_a_role_holder_in_the_targets_project_may_propose(maker, world, who):
    as_mcp_key(uuid.uuid4())
    async with maker() as db:
        people = await _people(db, world)
        assert await _code(
            approvals.propose(
                db,
                action="report.share",
                arguments=share_args(world),
                user=getattr(people, who),
            )
        ) == ("action_not_authorized", 403)
        assert (await db.execute(select(McpWriteApproval.id))).first() is None


async def test_propose_without_a_bound_credential_fails_closed(maker, world):
    async with maker() as db:
        lead = await db.get(User, world.lead)
        assert await _code(
            approvals.propose(
                db,
                action="report.share",
                arguments=share_args(world),
                user=lead,
            )
        ) == ("credential_scope_unavailable", 401)


async def test_only_the_proposing_credential_can_load_its_proposal(maker, world):
    key_id = uuid.uuid4()
    approval_id = await _propose(maker, world, key_id)
    async with maker() as db:
        people = await _people(db, world)
        as_mcp_key(key_id)
        assert (
            await approvals.load_for_proposer(
                db, approval_id, people.lead, for_update=True
            )
        ).id == approval_id
        not_found = ("approval_not_found", 404)
        assert (
            await _code(approvals.load_for_proposer(db, approval_id, people.reviewer))
            == not_found
        )
        assert (
            await _code(approvals.load_for_proposer(db, uuid.uuid4(), people.lead))
            == not_found
        )
        as_mcp_key(uuid.uuid4())  # the same person through another key
        assert (
            await _code(approvals.load_for_proposer(db, approval_id, people.lead))
            == not_found
        )
        as_browser("lead-web")
        assert (
            await _code(approvals.load_for_proposer(db, approval_id, people.lead))
            == not_found
        )


async def test_review_needs_the_role_in_the_proposals_project_and_a_browser(
    maker, world
):
    approval_id = await _propose(maker, world, uuid.uuid4())
    async with maker() as db:
        people = await _people(db, world)
        as_browser("rita-web")
        assert (
            await approvals.load_for_review(db, approval_id, people.reviewer)
        ).id == approval_id
        assert await _code(
            approvals.load_for_review(db, approval_id, people.outsider)
        ) == (
            "action_not_authorized",
            403,
        )
        assert await _code(
            approvals.load_for_review(db, approval_id, people.engineer)
        ) == (
            "action_not_authorized",
            403,
        )
        assert await _code(
            approvals.load_for_review(db, uuid.uuid4(), people.reviewer)
        ) == (
            "approval_not_found",
            404,
        )
        as_mcp_key(uuid.uuid4())
        assert await _code(
            approvals.load_for_review(db, approval_id, people.reviewer)
        ) == (
            "browser_session_required",
            403,
        )


async def test_review_from_the_proposing_session_is_refused(maker, world):
    as_browser("lena-web")
    async with maker() as db:
        lead = await db.get(User, world.lead)
        row = await approvals.propose(
            db, action="report.share", arguments=share_args(world), user=lead
        )
        await db.commit()
        reviewer = await db.get(User, world.reviewer)
        # Even another eligible person cannot decide from the proposer's own credential scope.
        assert await _code(approvals.load_for_review(db, row.id, reviewer)) == (
            "independent_browser_session_required",
            403,
        )


async def test_approve_records_the_reviewer_and_their_scope(maker, world, factor):
    approval_id = await _propose(maker, world, uuid.uuid4())
    as_browser("rita-web")
    async with maker() as db:
        reviewer = await db.get(User, world.reviewer)
        row = await approvals.decide(
            db,
            approval_id=approval_id,
            decision="approved",
            user=reviewer,
            code="123456",
        )
        await db.commit()
        assert row.status == "approved"
        assert row.approved_by_id == world.reviewer
        assert row.approved_scope_digest == credential_context.scope_digest()
        assert row.approved_scope_digest != row.proposer_scope_digest
        assert row.approved_at is not None
        assert row.arguments == share_args(world)
        assert reviewer.mfa_last_used_step == 123
        assert await _audit_actions(db, approval_id) == ["approved", "proposed"]
    factor.assert_called_once()


@pytest.mark.parametrize("first", ["approved", "rejected"])
async def test_a_decided_proposal_cannot_be_decided_again(maker, world, factor, first):
    approval_id = await _propose(maker, world, uuid.uuid4())
    as_browser("rita-web")
    async with maker() as db:
        reviewer = await db.get(User, world.reviewer)
        await approvals.decide(
            db, approval_id=approval_id, decision=first, user=reviewer, code="1"
        )
        await db.commit()
        for second in ("approved", "rejected"):
            assert await _code(
                approvals.decide(
                    db,
                    approval_id=approval_id,
                    decision=second,
                    user=reviewer,
                    code="1",
                )
            ) == ("approval_already_decided", 409)
        row = await db.get(McpWriteApproval, approval_id)
        assert row.status == first


async def test_reject_needs_no_factor_and_drops_the_payload(maker, world, factor):
    approval_id = await _propose(maker, world, uuid.uuid4())
    as_browser("rita-web")
    async with maker() as db:
        reviewer = await db.get(User, world.reviewer)
        row = await approvals.decide(
            db, approval_id=approval_id, decision="rejected", user=reviewer
        )
        assert row.status == "rejected"
        assert row.arguments == {}
        assert row.approved_by_id is None and row.approved_at is None
    factor.assert_not_called()


async def test_an_expired_proposal_cannot_be_decided(maker, world, factor):
    approval_id = await _propose(maker, world, uuid.uuid4())
    async with maker() as db:
        await db.execute(
            update(McpWriteApproval)
            .where(McpWriteApproval.id == approval_id)
            .values(expires_at=datetime.now(timezone.utc) - timedelta(seconds=1))
        )
        await db.commit()
    as_browser("rita-web")
    async with maker() as db:
        reviewer = await db.get(User, world.reviewer)
        assert await _code(
            approvals.decide(
                db,
                approval_id=approval_id,
                decision="approved",
                user=reviewer,
                code="1",
            )
        ) == ("approval_expired", 410)
        assert (await db.get(McpWriteApproval, approval_id)).status == "pending"
    factor.assert_not_called()


async def test_a_wrong_factor_leaves_the_proposal_pending(maker, world, factor):
    factor.return_value = None
    approval_id = await _propose(maker, world, uuid.uuid4())
    as_browser("rita-web")
    async with maker() as db:
        reviewer = await db.get(User, world.reviewer)
        assert await _code(
            approvals.decide(
                db,
                approval_id=approval_id,
                decision="approved",
                user=reviewer,
                code="000000",
            )
        ) == ("approval_factor_invalid", 401)
        row = await db.get(McpWriteApproval, approval_id)
        assert row.status == "pending" and row.approved_by_id is None
        assert reviewer.failed_login_attempts == 1


async def test_a_reviewer_outside_the_project_cannot_decide(maker, world, factor):
    approval_id = await _propose(maker, world, uuid.uuid4())
    as_browser("otto-web")
    async with maker() as db:
        outsider = await db.get(User, world.outsider)
        assert await _code(
            approvals.decide(
                db,
                approval_id=approval_id,
                decision="approved",
                user=outsider,
                code="1",
            )
        ) == ("action_not_authorized", 403)
        row = await db.get(McpWriteApproval, approval_id)
        assert row.status == "pending" and row.approved_by_id is None
    factor.assert_not_called()


async def test_the_proposer_may_approve_from_a_separate_browser_session(
    maker, world, factor
):
    """Pinned design: the gate is human-in-the-loop (a separate web session + a fresh
    factor), not four-eyes. The person whose key proposed may approve it in the browser."""
    approval_id = await _propose(maker, world, uuid.uuid4())
    as_browser("lena-web")
    async with maker() as db:
        lead = await db.get(User, world.lead)
        row = await approvals.decide(
            db, approval_id=approval_id, decision="approved", user=lead, code="1"
        )
    assert row.status == "approved" and row.approved_by_id == world.lead


async def test_full_chain_executes_once_and_clears_the_payload(maker, world, factor):
    key_id = uuid.uuid4()
    approval_id = await _propose(maker, world, key_id)
    as_browser("rita-web")
    async with maker() as db:
        reviewer = await db.get(User, world.reviewer)
        await approvals.decide(
            db, approval_id=approval_id, decision="approved", user=reviewer, code="1"
        )
        await db.commit()

    as_mcp_key(key_id)
    async with maker() as db:
        lead = await db.get(User, world.lead)
        row = await approvals.load_for_proposer(db, approval_id, lead)
        receipt = approvals.public_status(row, include_receipt=True)["receipt"]
        consumed = await approvals.consume(
            db,
            approval_id=approval_id,
            action="report.share",
            arguments=share_args(world),
            receipt=receipt,
            user=lead,
        )
        assert consumed.status == "consumed"
        await db.commit()
        executed = await approvals.enforce_execution(
            db,
            approval_id=approval_id,
            action="report.share",
            arguments=share_args(world),
            user=lead,
        )
        assert executed.status == "executed" and executed.arguments == {}
        await db.commit()
        assert await _code(
            approvals.enforce_execution(
                db,
                approval_id=approval_id,
                action="report.share",
                arguments=share_args(world),
                user=lead,
            )
        ) == ("approval_replayed", 409)
        assert await _audit_actions(db, approval_id) == sorted(
            ["proposed", "approved", "consumed", "executed", "replayed"]
        )


async def test_consume_refuses_a_target_that_moved_after_approval(maker, world, factor):
    key_id = uuid.uuid4()
    approval_id = await _propose(maker, world, key_id)
    as_browser("rita-web")
    async with maker() as db:
        reviewer = await db.get(User, world.reviewer)
        await approvals.decide(
            db, approval_id=approval_id, decision="approved", user=reviewer, code="1"
        )
        await db.execute(
            update(RunRow).where(RunRow.id == world.run_a).values(status="running")
        )
        await db.commit()
    as_mcp_key(key_id)
    async with maker() as db:
        lead = await db.get(User, world.lead)
        row = await approvals.load_for_proposer(db, approval_id, lead)
        assert await _code(
            approvals.consume(
                db,
                approval_id=approval_id,
                action="report.share",
                arguments=share_args(world),
                receipt=approvals._receipt(row),
                user=lead,
            )
        ) == ("approval_target_drifted", 409)
        assert (await db.get(McpWriteApproval, approval_id)).status == "approved"
