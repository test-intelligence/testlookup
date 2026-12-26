"""Disposable PostgreSQL checks for terminal writes, recovery and native writer privileges."""

import os
from uuid import uuid4

import pytest
from app.services import assistant_grants as grants
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from test_assistant_grants_postgres import approve, bind, exchange_fixture, lab, pending, query  # noqa: F401

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize(
    ("target", "event"),
    [
        ("assistant_protocol_receipt", "UPDATE"),
        ("assistant_consent", "DELETE"),
        ("assistant_oauth_grant", "UPDATE"),
        ("assistant_identity_link", "UPDATE"),
    ],
)
@pytest.mark.parametrize("mode", ["restore", "audit"])
async def test_restore_rejects_silent_survivors(lab, target, event, mode):  # noqa: F811
    """A successful SQL command can leave every matched row unchanged."""
    engine = lab[0]
    incident = uuid4()

    async def invalidate(db):
        if mode == "audit":
            await grants.recover_after_audit_failure(db, operator_id=lab[3], incident_id=incident)
        else:
            await grants.invalidate_restored_authority(db)

    async with engine.begin() as db:
        binding = await bind(db, lab)
        proof = await approve(db, binding)
        await pending(db, binding)
        await db.execute(
            text("""INSERT INTO assistant_protocol_receipt (digest,context_digest,kind,expires_at)
            VALUES (:digest,:context,'pending',statement_timestamp()+interval '1 minute')"""),
            {"digest": os.urandom(32), "context": os.urandom(32)},
        )
        await db.execute(
            text("""CREATE FUNCTION suppress_change() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RETURN NULL; END $$""")
        )
        await db.execute(
            text(
                f"CREATE TRIGGER ignore_row BEFORE {event} ON {target} FOR EACH ROW EXECUTE FUNCTION suppress_change()"
            )
        )
        if mode == "audit":
            await db.execute(text("UPDATE users SET role='ADMIN' WHERE id=:u"), {"u": lab[3]})
            await query(db, "SELECT nextval('assistant_audit_fault')")
    with pytest.raises(grants.Denied):
        async with engine.begin() as db:
            await invalidate(db)
    async with engine.begin() as db:
        assert await query(db, "SELECT count(*) FROM assistant_protocol_receipt WHERE spent_at IS NULL") == 1
        assert await query(db, "SELECT count(*) FROM assistant_consent") == 1
        assert await query(db, "SELECT count(*) FROM assistant_disconnect WHERE queued_at IS NULL") == 1
        assert await query(db, "SELECT count(*) FROM access_audit_logs WHERE action='assistant.revoked'") == 0
        await db.execute(text(f"DROP TRIGGER ignore_row ON {target}"))
        if mode == "audit":
            with pytest.raises(OSError):
                await grants.require_audit_ready(db)
            assert (
                await query(
                    db, "SELECT count(*) FROM access_audit_logs WHERE action='assistant.audit_recovered'"
                )
                == 0
            )
        await invalidate(db)
        if mode == "restore":
            await invalidate(db)
    async with engine.begin() as db:
        assert (
            await query(db, "SELECT count(*) FROM assistant_protocol_receipt WHERE spent_at IS NOT NULL") == 1
        )
        await grants.require_audit_ready(db)
        assert await query(
            db, "SELECT count(*) FROM access_audit_logs WHERE action='assistant.audit_recovered'"
        ) == int(mode == "audit")
        assert await query(db, "SELECT count(*) FROM assistant_consent") == 0
        assert await query(db, "SELECT count(*) FROM assistant_disconnect WHERE queued_at IS NOT NULL") == 1
        assert await query(db, "SELECT count(*) FROM access_audit_logs WHERE action='assistant.revoked'") == 1
        with pytest.raises(grants.Denied):
            await grants.require_grant(db, binding, **proof)


@pytest.mark.parametrize("kind", ["access", "refresh"])
async def test_spending_must_preserve_protocol_binding(lab, kind):  # noqa: F811
    issuer, _, creds, code = await exchange_fixture(lab, "browser")
    pair = await issuer.redeem(**code)
    source = await issuer.resolve(pair.access)
    async with lab[0].begin() as db:
        for change in (
            "grant_id=gen_random_uuid()",
            "digest=sha256(digest)",
            "context_digest=sha256(context_digest)",
            "expires_at=expires_at-interval '1 second'",
            "created_at=created_at+interval '1 second'",
            "kind='code'",
        ):
            with pytest.raises(IntegrityError, match="immutable protocol receipt"):
                async with db.begin_nested():
                    await db.execute(
                        text(
                            f"UPDATE assistant_protocol_receipt SET spent_at=clock_timestamp(),{change} WHERE kind=:kind"
                        ),
                        {"kind": kind},
                    )
    rotated = await issuer.redeem(**creds, refresh=pair.refresh)
    assert await issuer.resolve(rotated.access) == source
    async with lab[0].begin() as db:
        with pytest.raises(IntegrityError, match="immutable protocol receipt"):
            async with db.begin_nested():
                await db.execute(
                    text(
                        "UPDATE assistant_protocol_receipt SET spent_at=NULL WHERE kind=:kind AND spent_at IS NOT NULL"
                    ),
                    {"kind": kind},
                )
    with pytest.raises(grants.Denied):
        await issuer.resolve(pair.access)


@pytest.mark.parametrize("case", ["retire", "audit_denied", "usage_missing"])
async def test_native_membership_writer_role(lab, case):  # noqa: F811
    """Explicitly opt in only through the private cluster launcher. DDL rolls back."""
    engine, schema, _, _, project, _, _ = lab
    if os.getenv("TL_GRANT_RESTORE_LAB") != "1" or engine.url.username != "grant_lab":
        pytest.skip("requires synthetic PostgreSQL cluster owner")
    role = "tl_retire_" + uuid4().hex
    async with engine.connect() as db:
        transaction = await db.begin()
        try:
            binding = await bind(db, lab)
            await approve(db, binding)
            await pending(db, binding)
            await db.execute(
                text(f"CREATE ROLE {role} NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT")
            )
            for privilege in (
                f"USAGE ON SCHEMA {schema}",
                "DELETE,SELECT (project_id) ON project_members",
                "SELECT (id) ON users,projects",
                "DELETE,SELECT (user_id,project_id,link_id) ON assistant_consent",
                "SELECT (user_id,project_id,link_id,revoked_at), UPDATE (revoked_at,revoke_reason) ON assistant_oauth_grant",
                "SELECT (provider_binding,queued_at), UPDATE (queued_at) ON assistant_disconnect",
                "SELECT ON SEQUENCE assistant_audit_fault",
            ):
                await db.execute(text(f"GRANT {privilege} TO {role}"))
            if case != "usage_missing":
                await db.execute(text(f"GRANT USAGE ON SEQUENCE assistant_audit_fault TO {role}"))
            if case != "audit_denied":
                await db.execute(text(f"GRANT INSERT ON access_audit_logs TO {role}"))
            await db.execute(text(f"SET LOCAL ROLE {role}"))
            assert await query(db, "SELECT current_user") == role
            for forbidden in (
                "ALTER SEQUENCE assistant_audit_fault RESTART WITH 1",
                "UPDATE assistant_oauth_grant SET project_id=gen_random_uuid()",
                "TRUNCATE assistant_disconnect",
                "DELETE FROM access_audit_logs",
                "DELETE FROM assistant_consent_replay",
            ):
                with pytest.raises(DBAPIError) as failure:
                    async with db.begin_nested():
                        await db.execute(text(forbidden))
                assert failure.value.orig.sqlstate == "42501"
            if case == "usage_missing":
                with pytest.raises(OSError):
                    await grants.require_audit_ready(db)
                return
            await grants.require_audit_ready(db)
            remove = text("DELETE FROM project_members WHERE project_id=:pid")
            if case == "audit_denied":
                with pytest.raises(DBAPIError) as failure:
                    async with db.begin_nested():
                        await db.execute(remove, {"pid": project})
                assert failure.value.orig.sqlstate == "42501"
                with pytest.raises(OSError):
                    await grants.require_audit_ready(db)
            else:
                await db.execute(remove, {"pid": project})
                await grants.require_audit_ready(db)
            await db.execute(text("RESET ROLE"))
            retired = int(case == "retire")
            assert (
                await query(db, "SELECT count(*) FROM project_members WHERE project_id=:p", p=project)
                == 1 - retired
            )
            assert await query(db, "SELECT count(*) FROM assistant_consent") == 1 - retired
            assert (
                await query(db, "SELECT count(*) FROM assistant_oauth_grant WHERE revoke_reason='authority'")
                == retired
            )
            assert (
                await query(db, "SELECT count(*) FROM assistant_disconnect WHERE queued_at IS NOT NULL")
                == retired
            )
            assert (
                await query(db, "SELECT count(*) FROM access_audit_logs WHERE action='assistant.revoked'")
                == retired
            )
        finally:
            await transaction.rollback()
            assert not await query(db, "SELECT EXISTS(SELECT FROM pg_roles WHERE rolname=:role)", role=role)
