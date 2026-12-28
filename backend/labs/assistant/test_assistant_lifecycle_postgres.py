"""Disposable loopback PostgreSQL only. Exercise real upgrades and lifecycle services."""

import asyncio
import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from secrets import token_urlsafe
from unittest.mock import AsyncMock
from uuid import uuid4

import asyncpg
import pytest
from alembic.script import ScriptDirectory
from app.core.token_revocation import revoke_all_user_tokens
from app.models.postgres import Base, User
from app.services import assistant_grants as grants
from app.services import cache_service
from app.services import project_reset_service as resets
from app.services import subject_erasure_service as erasure
from app.services import subject_export_service as exports
from app.services.subject_rights_job_service import create_erasure_job
from sqlalchemy import column, table, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

pytestmark = pytest.mark.asyncio
ROOT = Path(__file__).resolve().parents[2]
TABLES = Base.metadata.tables


async def migrate(url, revision):
    env = {**os.environ, "DATABASE_URL": url.render_as_string(hide_password=False)}
    await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-sB", "-m", "alembic", "upgrade", revision],
        cwd=ROOT,
        env=env,
        timeout=150,
        check=True,
    )


def add(name, /, **values):
    """Insert these columns only. A model's defaults can name a column that an older revision does not have."""
    values = {"id": uuid4(), **values}
    return table(name, *(column(key, TABLES[name].c[key].type) for key in values)).insert().values(values)


async def seed(c, uid, other, a, b):
    for i, user in enumerate((uid, other)):
        await c.execute(
            add(
                "users",
                id=user,
                username=f"lab{i}",
                email=f"lab{i}@example.invalid",
                role="VIEWER" if not i else "ADMIN",
                hashed_password="fixture",
            )
        )
    for index, project in enumerate((a, b)):
        await c.execute(add("projects", id=project, name=f"project{index}", slug=f"project{index}"))
        await c.execute(add("project_members", project_id=project, user_id=uid, role="VIEWER"))
    await c.execute(add("api_keys", user_id=uid, name="fixture", key_hash="k" * 64, key_hint="hint"))
    await c.execute(add("access_audit_logs", action="fixture"))


async def legacy(c):
    rows = {}
    for name in ("users", "projects", "project_members", "access_audit_logs", "api_keys"):
        found = await c.scalars(text(f"SELECT to_jsonb(t)::text FROM {name} t ORDER BY id"))
        rows[name] = [json.loads(row) for row in found]
    return rows


def assert_kept(old, new):
    """Every row and value from before the upgrade is still there. A later revision may add columns, not change any."""
    assert all(old.values())
    for name, rows in old.items():
        assert len(new[name]) == len(rows), name
        for before, after in zip(rows, new[name], strict=True):
            assert {key: after.get(key, "column removed") for key in before} == before, name


async def authorize(c, b):
    ctx = {"session": token_urlsafe(), "transaction": token_urlsafe()}
    h = await grants.begin_consent(c, b, **ctx)
    provider = uuid4()
    gid = await grants.decide(
        c, b, handle=h, **ctx, approve=True, provider_binding=provider, assurance_id=uuid4()
    )
    return {"grant_id": gid, "provider_binding": provider, "version": 1}


async def lifecycle(engine, uid, other, a, b, monkeypatch):
    issuer = "https://issuer.invalid"
    async with engine.begin() as c:
        link = await grants.link_verified(c, user_id=uid, issuer=issuer, subject="lab", evidence_id=uuid4())

        def binding(project, client):
            return grants.Binding(
                uid, link, issuer, "lab", client, "https://research.invalid/mcp", project, 1
            )

        first, second = binding(a, "first"), binding(b, "second")
        x, y = await authorize(c, first), await authorize(c, second)
        await grants.begin_consent(c, first, session=token_urlsafe(), transaction=token_urlsafe())
        await c.execute(
            TABLES["retention_holds"].insert().values(project_id=a, entity_type="project", reason="fixture")
        )
    bump = AsyncMock()
    monkeypatch.setattr(cache_service, "bump_analytics_epoch", bump)

    async def reset(mode):
        async with AsyncSession(engine, expire_on_commit=False) as db:
            await resets.reset_project(
                db, project_id=a, mode=mode, confirmation_name="project0", actor_id=other
            )

    with pytest.raises(resets.ResetBlockedByHold):
        await reset("full")
    assert not bump.called
    async with engine.begin() as c:
        assert await grants.require_grant(c, first, **x) == a
        await c.execute(text("DELETE FROM retention_holds"))
    for mode in ("full", "runs"):
        await reset(mode)
        async with engine.begin() as c:
            with pytest.raises(grants.Denied):
                await grants.require_grant(c, first, **x)
            assert await grants.require_grant(c, second, **y) == b
            assert not await c.scalar(text("SELECT count(*) FROM assistant_consent"))
            x = await authorize(c, first)
    assert bump.await_count == 2
    async with engine.begin() as c:
        assert await c.scalar(text("SELECT count(*) FROM settings_audit_log WHERE action='reset'")) == 2
        await grants.begin_consent(c, first, session=token_urlsafe(), transaction=token_urlsafe())
        await grants.link_verified(c, user_id=other, issuer=issuer, subject="unrelated", evidence_id=uuid4())
    # All real export statements. Only the Redis recent-search member uses a synthetic fixture.
    monkeypatch.setattr(
        exports, "recent_searches_member", AsyncMock(return_value=b'{"available":true,"searches":[]}')
    )
    async with AsyncSession(engine, expire_on_commit=False) as db:
        user = await db.get(User, uid)
        stats = {}
        members = {name: data async for name, data in exports.iter_members(db, subject=user, stats=stats)}
        rows = [
            json.loads(line)
            for name, data in members.items()
            if name.endswith(".jsonl")
            for line in data.splitlines()
            if json.loads(line).get("_location", "").startswith("assistant_")
        ]
        audit_rows = [
            json.loads(line)
            for name, data in members.items()
            if name.endswith(".jsonl")
            for line in data.splitlines()
            if str(json.loads(line).get("action", "")).startswith("assistant.")
        ]
        assert audit_rows
        for row in audit_rows:
            assert not row.get("actor_credential_id")
            assert set(row["after_value"]) <= {"outcome", "reason", "policy_version"}
        assert len(rows) == 5
        for row in rows:
            if row["_location"] == "assistant_identity_link.user_id":
                assert set(row) == {"_location", "linked_at", "revoked_at"}
            else:
                assert row["_location"] == "assistant_oauth_grant.user_id"
                assert set(row) == {"_location", "scope", "created_at", "expires_at", "revoked_at"}
        assert stats["locations"]["assistant_identity_link.user_id"] == 1
        assert stats["locations"]["assistant_oauth_grant.user_id"] == 4
        assert "assistant_consent.user_id" not in stats["locations"]
    # A rollback must not detach the grant. Commit and repeat to cover the cutoff UPSERT.
    async with AsyncSession(engine) as db:
        await revoke_all_user_tokens(uid, db)
        await db.rollback()
    for _ in range(2):
        async with engine.begin() as c:
            assert await grants.require_grant(c, first, **x) == a
        async with AsyncSession(engine) as db:
            await revoke_all_user_tokens(uid, db)
            await db.commit()
        async with engine.begin() as c:
            with pytest.raises(grants.Denied):
                await grants.require_grant(c, first, **x)
            assert not await c.scalar(text("SELECT count(*) FROM assistant_consent"))
            x = await authorize(c, first)
    monkeypatch.setattr(erasure, "rewrite_retrain_keys", AsyncMock(return_value={}))
    async with AsyncSession(engine, expire_on_commit=False) as db:
        user = await db.get(User, uid)
        job = await create_erasure_job(db, subject=user, actor=await db.get(User, other))
        user.is_active = False
        await db.flush()
        counts = await erasure.run_postgres_phase(db, job_id=job.id, now=datetime.now(UTC))
        assert counts["assistant_identity_link.user_id"] == 1
        assert counts["assistant_oauth_grant.user_id"] == 6
        await db.commit()
    async with engine.begin() as c:
        assert await c.scalar(text("SELECT user_id FROM assistant_identity_link")) == other
        assert not await c.scalar(text("SELECT count(*) FROM assistant_oauth_grant"))
        assert await c.scalar(text("SELECT count(*) FROM access_audit_logs WHERE action='fixture'")) == 1


@pytest.mark.parametrize("upgrade", [False, True], ids=["empty", "seeded"])
async def test_full_migration_chain(upgrade, monkeypatch):
    dsn = os.environ.get("TL_GRANT_LAB_DSN")
    if not dsn or os.environ.get("TL_GRANT_RESTORE_LAB") != "1":
        pytest.skip("requires disposable loopback lab and PostgreSQL extensions")
    url = make_url(dsn)
    assert (
        url.host == "127.0.0.1"
        and not url.query
        and url.database == "postgres"
        and url.username == "grant_lab"
    )
    assert url.drivername == "postgresql+asyncpg" and url.port
    maintenance = await asyncpg.connect(
        host=url.host, port=url.port, user=url.username, password=url.password, database=url.database
    )
    name = "assistant_lab_" + uuid4().hex
    target = url.set(database=name)
    engine = create_async_engine(target, hide_parameters=True)
    ids = tuple(uuid4() for _ in range(4))
    await maintenance.execute(f"CREATE DATABASE {name}")
    try:
        if upgrade:
            await migrate(target, "0306")
            async with engine.begin() as c:
                await seed(c, *ids)
                old = await legacy(c)
        await migrate(target, "head")
        async with engine.begin() as c:
            head = ScriptDirectory(str(ROOT / "migrations")).get_current_head()
            assert await c.scalar(text("SELECT version_num FROM alembic_version")) == head
            await grants.require_storage(c)
            if upgrade:
                assert_kept(old, await legacy(c))
            else:
                await seed(c, *ids)
        await lifecycle(engine, *ids, monkeypatch)
    finally:
        await engine.dispose()
        await maintenance.execute(f"DROP DATABASE {name} WITH (FORCE)")
        await maintenance.close()
