"""An audit row says which credential made the request that wrote it.

It named the person, not whether they acted in a signed-in session or through
an API key, or through which key. After a key leaks, "everything this key
did" could not be read from the audit log.
"""
from __future__ import annotations

import ast
import uuid

import pytest
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core import credential_context as ctx
from app.models import audit_credential
from app.models.postgres import AccessAuditLog, IdentityEvent, SettingsAuditLog, TestCaseAuditLog, User

AUDIT_MODELS = (SettingsAuditLog, AccessAuditLog, TestCaseAuditLog, IdentityEvent)
_TABLES = [User.__table__, *(model.__table__ for model in AUDIT_MODELS)]


@pytest.fixture
async def db():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:", poolclass=StaticPool, connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(User.metadata.create_all, tables=_TABLES)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


def _rows():
    return [
        SettingsAuditLog(id=uuid.uuid4(), setting_key="smtp_config", action="updated"),
        AccessAuditLog(id=uuid.uuid4(), action="role_changed"),
        TestCaseAuditLog(id=uuid.uuid4(), entity_type="test_case", entity_id=uuid.uuid4(), action="created"),
        IdentityEvent(id=uuid.uuid4(), event_type="login_success", success=True),
    ]


async def _written(db, model):
    return (await db.execute(select(model))).scalars().all()


async def test_a_row_written_in_a_request_made_with_a_key_names_that_key(db):
    key_id = uuid.uuid4()
    ctx.bind(ctx.KIND_API_KEY, key_id)
    db.add_all(_rows())
    await db.flush()
    for model in AUDIT_MODELS:
        (row,) = await _written(db, model)
        assert (row.actor_credential_kind, row.actor_credential_id) == ("api_key", key_id), model.__name__


async def test_a_row_written_in_a_signed_in_session_says_so(db):
    ctx.bind(ctx.KIND_SESSION)
    db.add_all(_rows())
    await db.flush()
    for model in AUDIT_MODELS:
        (row,) = await _written(db, model)
        assert (row.actor_credential_kind, row.actor_credential_id) == ("session", None), model.__name__


async def test_a_row_written_outside_a_request_names_none(db):
    """The worker and scripts bind nothing: empty reads as the system."""
    async def _write():
        db.add_all(_rows())
        await db.flush()

    ctx.REQUEST_CREDENTIAL_CTX.set(None)
    await _write()
    for model in AUDIT_MODELS:
        (row,) = await _written(db, model)
        assert row.actor_credential_kind is None and row.actor_credential_id is None


async def test_a_writer_that_set_the_credential_itself_is_left_alone(db):
    ctx.bind(ctx.KIND_API_KEY, uuid.uuid4())
    db.add(AccessAuditLog(id=uuid.uuid4(), action="role_changed", actor_credential_kind="session"))
    await db.flush()
    (row,) = await _written(db, AccessAuditLog)
    assert (row.actor_credential_kind, row.actor_credential_id) == ("session", None)


def test_every_audit_model_is_stamped_and_registration_is_idempotent():
    import sys

    models = sys.modules[AccessAuditLog.__module__]
    audit_credential.register(models)  # a second registration adds no second listener
    for name in audit_credential.AUDITED_MODEL_NAMES:
        model = getattr(models, name)
        assert event.contains(model, "before_insert", audit_credential._stamp), name
        assert {"actor_credential_kind", "actor_credential_id"} <= set(model.__table__.columns.keys())


def test_each_way_of_authenticating_binds_its_credential():
    import inspect

    from app.core import deps

    calls = [
        call for call in ast.walk(ast.parse(inspect.getsource(deps)))
        if isinstance(call, ast.Call) and ast.unparse(call.func) == "credential_context.bind"
    ]
    bound_credentials = [tuple(ast.unparse(arg) for arg in call.args) for call in calls]
    assert len(calls) == 4
    assert bound_credentials.count(("credential_context.KIND_API_KEY", "api_key.id")) == 2
    assert bound_credentials.count(("credential_context.KIND_SESSION",)) == 1
    assert bound_credentials.count(("credential_context.KIND_OAUTH_GRANT", "grant.id")) == 1
    assert all(
        any(keyword.arg == "user_id" and ast.unparse(keyword.value) in ("user.id", "found.user.id") for keyword in call.keywords)
        for call in calls
    )


def test_a_request_starts_with_no_credential():
    """An audit row written before authentication (a failed sign-in) records none."""
    import inspect

    from app.middleware import telemetry

    assert "REQUEST_CREDENTIAL_CTX.set(None)" in inspect.getsource(telemetry)


def test_the_sealed_digests_are_unchanged():
    """Rows sealed before these columns existed must keep verifying."""
    from app.services import audit_seal

    for table in audit_seal.SEALED_TABLES:
        assert not {"actor_credential_kind", "actor_credential_id"} & set(table.columns), table.name
