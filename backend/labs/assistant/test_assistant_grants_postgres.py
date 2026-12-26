"""Opt-in isolated loopback PostgreSQL tests. Never point at an installed instance."""

import asyncio
import importlib.util
import os
import subprocess
from dataclasses import replace
from pathlib import Path
from secrets import token_urlsafe
from uuid import uuid4

import pytest
import pytest_asyncio
from alembic.migration import MigrationContext
from alembic.operations import Operations
from app.models.postgres import Base
from app.services import assistant_grants as g
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

pytestmark = pytest.mark.asyncio
TABLES = Base.metadata.tables
NAMES = (
    "users",
    "projects",
    "project_members",
    "api_keys",
    "access_audit_logs",
    "settings_audit_log",
    "sso_configurations",
    "federated_identities",
)
PATH = Path(__file__).resolve().parents[2] / "migrations/versions/0288_assistant_project_grants.py"
spec = importlib.util.spec_from_file_location("assistant_migration", PATH)
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)


def migrate(c, action):
    with Operations.context(MigrationContext.configure(c)):
        action()


async def query(c, statement, **params):
    return await c.scalar(text(statement), params)


@pytest_asyncio.fixture
async def lab():
    dsn = os.environ.get("TL_GRANT_LAB_DSN")
    if not dsn:
        pytest.skip("requires a disposable TL_GRANT_LAB_DSN")
    url = make_url(dsn)
    assert url.host == "127.0.0.1" and not url.query and url.drivername == "postgresql+asyncpg"
    schema = "grant_lab_" + uuid4().hex
    e = create_async_engine(
        url, connect_args={"server_settings": {"search_path": schema}}, hide_parameters=True
    )
    user, other, a, b = [uuid4() for _ in range(4)]
    try:
        async with e.begin() as c:
            await c.execute(text(f"CREATE SCHEMA {schema}"))
            await c.run_sync(lambda sync: Base.metadata.create_all(sync, tables=[TABLES[k] for k in NAMES]))
            for i, uid in enumerate((user, other)):
                await c.execute(
                    TABLES["users"]
                    .insert()
                    .values(
                        id=uid,
                        email=f"lab{i}@example.invalid",
                        username=f"test{i}",
                        hashed_password="synthetic",
                        role="VIEWER",
                    )
                )
            for i, pid in enumerate((a, b)):
                await c.execute(TABLES["projects"].insert().values(id=pid, name=f"Test{i}", slug=f"test{i}"))
                await c.execute(
                    TABLES["project_members"].insert().values(user_id=user, project_id=pid, role="VIEWER")
                )
            await c.execute(
                TABLES["api_keys"]
                .insert()
                .values(user_id=user, name="fixture", key_hash="x" * 64, key_hint="test")
            )
            await c.execute(TABLES["access_audit_logs"].insert().values(action="fixture"))
            revocation_path = next(PATH.parent.glob("0159_durable_token_revocations.py"))
            spec = importlib.util.spec_from_file_location("token_revocations", revocation_path)
            revocation = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(revocation)
            await c.run_sync(migrate, revocation.upgrade)
            history = await legacy(c)
            await c.run_sync(migrate, migration.upgrade)
        yield e, schema, user, other, a, b, history
    finally:
        async with e.begin() as c:
            await c.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
        await e.dispose()


async def legacy(c):
    # Compare all original rows, including all legacy access events. New
    # assistant lifecycle events are asserted independently.
    rows = []
    for t in NAMES:
        where = " WHERE action NOT LIKE 'assistant.%'" if t == "access_audit_logs" else ""
        rows.append(await query(c, f"SELECT jsonb_agg(to_jsonb(t) ORDER BY id) FROM {t} t" + where))
    return rows


async def bind(c, lab):
    issuer = "https://issuer.invalid"
    link = await g.link_verified(c, user_id=lab[2], issuer=issuer, subject="one", evidence_id=uuid4())
    return g.Binding(lab[2], link, issuer, "one", "consumer", "https://mcp.invalid/mcp", lab[4], 1)


async def pending(c, b):
    ctx = {"session": token_urlsafe(), "transaction": token_urlsafe()}
    return dict(ctx, handle=await g.begin_consent(c, b, **ctx))


async def approve(c, b, ctx=None, provider=None):
    provider = provider or uuid4()
    grant = await g.decide(
        c, b, **(ctx or await pending(c, b)), approve=True, assurance_id=uuid4(), provider_binding=provider
    )
    return {"grant_id": grant, "version": 1, "provider_binding": provider}


async def test_upgrade_downgrade_preserves_legacy(lab):
    async with lab[0].begin() as c:
        assert await legacy(c) == lab[-1]
        await c.run_sync(migrate, migration.downgrade)
        assert await legacy(c) == lab[-1]
        await c.run_sync(migrate, migration.upgrade)
        await approve(c, await bind(c, lab))
        with pytest.raises(DBAPIError, match="preserve link"):
            async with c.begin_nested():
                await c.run_sync(migrate, migration.downgrade)
        assert await legacy(c) == lab[-1]


async def test_link_exact_and_single_owner(lab):
    async with lab[0].begin() as c:
        b = await bind(c, lab)
        with pytest.raises(IntegrityError):
            async with c.begin_nested():
                await g.link_verified(
                    c, user_id=lab[3], issuer=b.issuer, subject=b.subject, evidence_id=uuid4()
                )
        with pytest.raises(g.Denied):
            await pending(c, replace(b, user_id=lab[3]))


async def test_consent_digest_replay_and_decline(lab):
    async with lab[0].begin() as c:
        b = await bind(c, lab)
        ctx = await pending(c, b)
        row = (
            await c.execute(
                text("SELECT handle_digest,session_digest,transaction_digest FROM assistant_consent")
            )
        ).one()
        assert tuple(row) == tuple(g._digest(ctx[k]) for k in ("handle", "session", "transaction"))
        for k in ctx:
            with pytest.raises(g.Denied):
                await approve(c, b, {**ctx, k: token_urlsafe()})
        for bad in (
            replace(b, project_id=lab[5]),
            replace(b, client_id="other"),
            replace(b, policy_version=2),
        ):
            with pytest.raises(g.Denied):
                await approve(c, bad, ctx)
        with pytest.raises(g.Denied):
            await g.decide(c, b, **ctx, approve=True)
        assert await g.decide(c, b, **ctx, approve=False) is None
        with pytest.raises(g.Denied):
            await approve(c, b, ctx)
        assert not await query(c, "SELECT count(*) FROM assistant_oauth_grant")


async def test_switch_is_atomic_and_client_specific(lab):
    async with lab[0].begin() as c:
        b = await bind(c, lab)
        other = replace(b, client_id="independent")
        old = await approve(c, b)
        independent = await approve(c, other)
        new = replace(b, project_id=lab[5])
        ctx = await pending(c, new)
        with pytest.raises(IntegrityError):
            async with c.begin_nested():
                await approve(c, new, ctx, old["provider_binding"])
        assert await g.require_grant(c, b, **old) == b.project_id
        current = await approve(c, new, ctx)
        assert await g.require_grant(c, new, **current) == new.project_id
        assert await g.require_grant(c, other, **independent) == b.project_id
        with pytest.raises(g.Denied):
            await g.require_grant(c, b, **old)
        assert not await g.withdraw(c, owner_id=lab[3], grant_id=current["grant_id"])
        assert await g.withdraw(c, owner_id=b.user_id, grant_id=current["grant_id"])
        with pytest.raises(g.Denied):
            await g.require_grant(c, new, **current)


@pytest.mark.parametrize("admin", [True, False])
async def test_project_boundary(lab, admin):
    async with lab[0].begin() as c:
        b = await bind(c, lab)
        if admin:
            await c.execute(text("UPDATE users SET role='ADMIN'"))
            await c.execute(text("DELETE FROM project_members"))
        proof = await approve(c, b)
        assert await g.require_grant(c, b, **proof) == b.project_id
        for key, val in {
            "user_id": lab[3],
            "link_id": uuid4(),
            "subject": "One",
            "issuer": b.issuer + "/",
            "client_id": "other",
            "project_id": lab[5],
            "resource": b.resource + "/",
            "policy_version": 2,
            "scope": "",
        }.items():
            with pytest.raises(g.Denied):
                await g.require_grant(c, replace(b, **{key: val}), **proof)
        for key, val in (
            ("grant_id", uuid4()),
            ("version", True),
            ("version", 2),
            ("provider_binding", uuid4()),
        ):
            with pytest.raises(g.Denied):
                await g.require_grant(c, b, **{**proof, key: val})


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE users SET is_active=false",
        "UPDATE users SET must_change_password=true",
        "UPDATE users SET is_service_account=true",
        "UPDATE users SET is_synthetic=true",
        "UPDATE users SET erased_at=now()",
        "UPDATE users SET hashed_password='new'",
        "UPDATE users SET mfa_enabled=true",
        "UPDATE users SET role='QA_ENGINEER'",
        "UPDATE projects SET is_active=false",
        "UPDATE projects SET archived_at=now()",
        "UPDATE project_members SET role='TESTER'",
        "DELETE FROM project_members",
        "UPDATE assistant_identity_link SET revoked_at=now()",
        "DELETE FROM projects",
        "DELETE FROM users",
    ],
)
async def test_retirement(lab, change):
    async with lab[0].begin() as c:
        b = await bind(c, lab)
        proof = await approve(c, b)
        await pending(c, b)
        await c.execute(text(change))
        assert not await query(c, "SELECT count(*) FROM assistant_consent")
        assert not await query(c, "SELECT count(*) FROM assistant_oauth_grant WHERE revoked_at IS NULL")
        with pytest.raises(g.Denied):
            await g.require_grant(c, b, **proof)


async def test_noop_lockout_and_membership_restore(lab):
    async with lab[0].begin() as c:
        b = await bind(c, lab)
        proof = await approve(c, b)
        await c.execute(text("UPDATE users SET role=role"))
        await c.execute(text("UPDATE project_members SET role=role"))
        assert await g.require_grant(c, b, **proof) == b.project_id
        await c.execute(text("UPDATE users SET locked_until=now()+interval '1 hour'"))
        with pytest.raises(g.Denied):
            await g.require_grant(c, b, **proof)
        await c.execute(text("UPDATE users SET locked_until=NULL"))
        await c.execute(text("DELETE FROM project_members"))
        with pytest.raises(g.Denied):
            await pending(c, b)
        await c.execute(TABLES["project_members"].insert().values(user_id=b.user_id, project_id=b.project_id))
        with pytest.raises(g.Denied):
            await g.require_grant(c, b, **proof)


async def test_guard(lab):
    async with lab[0].begin() as c:
        b = await bind(c, lab)
        proof = await approve(c, b)
        await pending(c, b)
        for stmt in (
            "UPDATE assistant_consent SET project_id=:x",
            "UPDATE assistant_identity_link SET subject='different',revoked_at=now()",
            "UPDATE assistant_oauth_grant SET project_id=:x,revoked_at=now(),revoke_reason='withdrawn'",
            "UPDATE assistant_oauth_grant SET scope=''",
            "UPDATE assistant_oauth_grant SET version=2",
        ):
            with pytest.raises(IntegrityError):
                async with c.begin_nested():
                    await c.execute(text(stmt), {"x": lab[5]})
        await g.withdraw(c, owner_id=b.user_id, grant_id=proof["grant_id"])
        with pytest.raises(IntegrityError):
            async with c.begin_nested():
                await c.execute(text("UPDATE assistant_oauth_grant SET revoked_at=NULL,revoke_reason=NULL"))


async def test_two_connections_one_consent(lab):
    async with lab[0].begin() as c:
        b = await bind(c, lab)
        ctx = await pending(c, b)

    async def attempt():
        try:
            async with lab[0].begin() as c:
                return await approve(c, b, ctx)
        except g.Denied:
            return None

    results = await asyncio.wait_for(asyncio.gather(attempt(), attempt()), timeout=10)
    assert sum(bool(r) for r in results) == 1


@pytest.mark.parametrize("field", ["project_id", "user_id", "scope", "link_id", "expires_at", "client_id"])
async def test_constraints(lab, field):
    async with lab[0].begin() as c:
        b = await bind(c, lab)
        await approve(c, b)
        params = dict(b.params(), id=uuid4(), assurance=uuid4(), provider=uuid4())
        params.update(client_id="second", expires_at=await query(c, "SELECT now()+interval '1 hour'"))
        params[field] = {"user_id": lab[3], "scope": "", "link_id": uuid4(), "client_id": " "}.get(field)
        with pytest.raises(IntegrityError):
            async with c.begin_nested():
                await c.execute(
                    text("""INSERT INTO assistant_oauth_grant(id,user_id,link_id,scope,project_id,
                    client_id,resource,expires_at,assurance_id,provider_binding,version,policy_version)
                    VALUES (:id,:user_id,:link_id,:scope,:project_id,:client_id,:resource,:expires_at,
                    :assurance,:provider,1,1)"""),
                    params,
                )


async def test_expired_rows(lab):
    async with lab[0].begin() as c:
        b = await bind(c, lab)
        ctx = {key: token_urlsafe() for key in ("session", "transaction", "handle")}
        await c.execute(
            text("""INSERT INTO assistant_consent(user_id,link_id,scope,project_id,
            client_id,resource,created_at,expires_at,policy_version,handle_digest,session_digest,transaction_digest)
            VALUES (:user_id,:link_id,:scope,:project_id,:client_id,:resource,now()-interval '2 minutes',
            now()-interval '1 minute',1,:handle,:session,:transaction)"""),
            dict(b.params(), **{k: g._digest(v) for k, v in ctx.items()}),
        )
        with pytest.raises(g.Denied):
            await approve(c, b, ctx)
        proof = {"grant_id": uuid4(), "provider_binding": uuid4(), "version": 1}
        await c.execute(
            text("""INSERT INTO assistant_oauth_grant(id,user_id,link_id,scope,project_id,
            client_id,resource,created_at,expires_at,assurance_id,provider_binding,version,policy_version)
            VALUES (:grant_id,:user_id,:link_id,:scope,:project_id,:client_id,:resource,now()-interval '2 hours',
            now()-interval '1 hour',:assurance,:provider_binding,1,1)"""),
            dict(b.params(), **proof, assurance=uuid4()),
        )
        with pytest.raises(g.Denied):
            await g.require_grant(c, b, **proof)


async def test_pre_revocation_restore_requires_fresh_link(lab, tmp_path):
    """Restore a pre-withdrawal snapshot into the fixture's own random schema."""
    if os.environ.get("TL_GRANT_RESTORE_LAB") != "1":
        pytest.skip("requires local pg_dump and pg_restore and disposable cluster")
    e, schema, *_ = lab
    url = e.url
    flags = ["-h", "127.0.0.1", "-p", str(url.port), "-U", url.username, "-d", url.database, "-w"]
    env = {"PGPASSWORD": url.password, "PATH": os.environ["PATH"]}
    archive = str(tmp_path / "lab.dump")
    async with e.begin() as c:
        b = await bind(c, lab)
        proof = await approve(c, b)
        ctx = await pending(c, b)
    await asyncio.to_thread(
        subprocess.run,
        ["pg_dump", *flags, "-Fc", "-n", schema, "-f", archive],
        env=env,
        check=True,
        timeout=20,
    )
    async with e.begin() as c:
        assert await g.withdraw(c, owner_id=b.user_id, grant_id=proof["grant_id"])
    async with e.begin() as c:
        with pytest.raises(g.Denied):
            await g.require_grant(c, b, **proof)
        await c.execute(text(f"DROP SCHEMA {schema} CASCADE"))
    await e.dispose()
    try:
        await asyncio.to_thread(
            subprocess.run,
            ["pg_restore", *flags, "--single-transaction", archive],
            env=env,
            check=True,
            timeout=20,
        )
    finally:
        Path(archive).unlink(missing_ok=True)
    async with e.begin() as c:
        assert await query(c, "SELECT count(*) FROM assistant_oauth_grant WHERE revoked_at IS NULL") == 1
        await g.invalidate_restored_authority(c)
        await g.invalidate_restored_authority(c)
    async with e.begin() as c:
        assert await legacy(c) == lab[-1]
        assert await query(c, "SELECT revoke_reason FROM assistant_oauth_grant") == "restore"
        assert not await query(c, "SELECT count(*) FROM assistant_consent")
        with pytest.raises(g.Denied):
            await g.require_grant(c, b, **proof)
        with pytest.raises(g.Denied):
            await approve(c, b, ctx)
        fresh = await bind(c, lab)
        assert fresh.link_id != b.link_id
        assert await g.require_grant(c, fresh, **await approve(c, fresh)) == b.project_id


async def test_metadata_matches_migration(lab):
    from alembic.autogenerate import compare_metadata
    from sqlalchemy import inspect

    def compare(sync):
        def include(obj, name, kind, reflected, compare_to):
            return kind != "table" or name.startswith("assistant_")

        ctx = MigrationContext.configure(sync, opts={"include_object": include, "compare_type": True})
        assert not compare_metadata(ctx, Base.metadata)
        inspector = inspect(sync)
        for name in ("assistant_consent", "assistant_oauth_grant", "assistant_identity_link"):
            checks = [v for v in TABLES[name].constraints if v.__class__.__name__ == "CheckConstraint"]
            assert len(inspector.get_check_constraints(name)) == len(checks)

    async with lab[0].begin() as c:
        await c.run_sync(compare)


async def test_missing_guard_denies_storage(lab):
    async with lab[0].begin() as c:
        b = await bind(c, lab)
        proof = await approve(c, b)
        await c.execute(text("ALTER TABLE project_members DISABLE TRIGGER retire_assistant_delete"))
        with pytest.raises(g.Denied):
            await g.require_grant(c, b, **proof)
        with pytest.raises(g.Denied):
            await pending(c, b)


async def test_erasure_scrubs_mapping_and_limits_cascade(lab):
    async with lab[0].begin() as c:
        b = await bind(c, lab)
        await approve(c, b)
        other = await g.link_verified(
            c, user_id=lab[3], issuer=b.issuer, subject="another", evidence_id=uuid4()
        )
        await c.execute(text("UPDATE users SET erased_at=now() WHERE id=:id"), {"id": b.user_id})
        assert await query(c, "SELECT id FROM assistant_identity_link") == other
        assert not await query(c, "SELECT count(*) FROM assistant_oauth_grant")
        with pytest.raises(g.Denied):
            await bind(c, lab)


async def test_project_revocation_does_not_affect_other_client_project(lab):
    async with lab[0].begin() as c:
        a = await bind(c, lab)
        b = replace(a, project_id=lab[5], client_id="other")
        x = await approve(c, a)
        y = await approve(c, b)
        await c.execute(text("UPDATE projects SET is_active=false WHERE id=:id"), {"id": a.project_id})
        await c.execute(text("UPDATE projects SET is_active=true WHERE id=:id"), {"id": a.project_id})
        with pytest.raises(g.Denied):
            await g.require_grant(c, a, **x)
        assert await g.require_grant(c, b, **y) == b.project_id


async def test_pending_tabs_cannot_restore_authority(lab):
    async with lab[0].begin() as c:
        a = await bind(c, lab)
        b = replace(a, project_id=lab[5])
        different = replace(a, client_id="separate")
        keep = await pending(c, different)
        stale = await pending(c, b)
        proof = await approve(c, a)
        with pytest.raises(g.Denied):
            await approve(c, b, stale)
        stale = await pending(c, b)
        assert await g.withdraw(c, owner_id=a.user_id, grant_id=proof["grant_id"])
        with pytest.raises(g.Denied):
            await approve(c, b, stale)
        assert await approve(c, different, keep)


async def test_fresh_recheck_observes_other_worker(lab):
    async with lab[0].begin() as c:
        b = await bind(c, lab)
        proof = await approve(c, b)
    async with lab[0].connect() as reader:
        async with reader.begin():
            assert await g.require_grant(reader, b, **proof) == b.project_id
        async with lab[0].begin() as writer:
            assert await g.withdraw(writer, owner_id=b.user_id, grant_id=proof["grant_id"])
        async with reader.begin():
            with pytest.raises(g.Denied):
                await g.require_grant(reader, b, **proof)


@pytest.mark.parametrize(
    "scenario",
    [
        "positive",
        "no_profile",
        "malformed_allowlist",
        "malformed_workloads",
        "malformed_proof",
        "offline",
        "no_export",
        "external",
        "unknown_client",
        "upstream_expired",
        "invalid_scope",
        "unknown_workload",
        "wrong_certificate",
        "upstream_inactive",
        "assurance_lost",
        "wrong_issuer",
        "wrong_audience",
        "wrong_type",
        "too_long",
        "future",
        "expired",
        "boolean_exp",
        "switch_proof",
        "revoked",
        "membership_lost",
        "lost_provider",
        "kill_switch",
        "policy_changed",
        "wrong_project",
        "wrong_resource",
        "wrong_version",
        "outage",
        "overrides",
        "cross_route",
        "concurrent",
    ],
)
async def test_internal_research_guard(lab, scenario):
    from time import time

    from app.core import assistant_access as access
    from fastapi import Depends, FastAPI, Request
    from httpx import ASGITransport, AsyncClient

    e = lab[0]
    async with e.begin() as c:
        if scenario == "wrong_project":
            await c.execute(text("UPDATE users SET role='ADMIN'"))
            await c.execute(text("DELETE FROM project_members"))
        b = await bind(c, lab)
        receipt = await approve(c, b)
        other = replace(b, project_id=lab[5], client_id="independent")
        second = await approve(c, other)
    cfg = access.Policy(
        b.issuer,
        b.resource,
        frozenset({b.client_id, other.client_id}),
        frozenset({"synthetic"}),
        1,
        enabled=True,
        export_enabled=True,
        offline=False,
    )
    now = int(time())
    valid = access.VerifiedDelegation(
        binding=b,
        **receipt,
        jti=uuid4(),
        issuer=access.BRIDGE,
        audience=access.API,
        token_type="assistant_delegation",
        issued=now,
        expires=now + 50,
        upstream_expires=now + 180,
        workload="synthetic",
        peer_thumbprint="A" * 43,
        confirmation="A" * 43,
        upstream_active=True,
        assurance_current=True,
    )
    alternate = replace(valid, binding=other, jti=uuid4(), **second)
    changes = {
        "wrong_project": {"binding": replace(b, project_id=other.project_id)},
        "wrong_version": {"version": 2},
        "wrong_resource": {"binding": replace(b, resource=b.resource + "/")},
        "external": {"issuer": b.issuer, "audience": b.resource, "token_type": "Bearer"},
        "unknown_client": {"binding": replace(b, client_id="unknown")},
        "invalid_scope": {"binding": replace(b, scope="project:write")},
        "unknown_workload": {"workload": "other"},
        "wrong_certificate": {"confirmation": "B" * 43},
        "upstream_inactive": {"upstream_active": False},
        "assurance_lost": {"assurance_current": False},
        "wrong_issuer": {"issuer": "native"},
        "wrong_audience": {"audience": "api"},
        "wrong_type": {"token_type": "refresh"},
        "too_long": {"expires": now + 61},
        "future": {"issued": now + 10},
        "expired": {"expires": now},
        "boolean_exp": {"expires": True},
        "upstream_expired": {"upstream_expires": now - 1},
    }
    if scenario == "malformed_allowlist":
        cfg = replace(cfg, clients="other-" + b.client_id)
    if scenario == "malformed_workloads":
        cfg = replace(cfg, workloads="other-synthetic")
    if scenario == "offline":
        cfg = replace(cfg, offline=True)
    if scenario == "no_export":
        cfg = replace(cfg, export_enabled=False)
    if scenario == "no_profile":
        cfg = access.Policy(b.issuer, b.resource, cfg.clients, cfg.workloads, 1)
    checks = []
    calls = []

    async def verify(request):
        checks.append(1)
        await asyncio.sleep(0)
        if scenario == "malformed_proof":
            return {"audience": access.API}
        if scenario == "outage":
            raise TimeoutError("private upstream failure")
        if scenario == "lost_provider" and len(checks) > 1:
            raise g.Denied
        if scenario == "switch_proof" and len(checks) > 1:
            return alternate
        if request.headers["authorization"] == "Bearer synthetic-two":
            return alternate
        if request.headers["authorization"] != "Bearer synthetic-one":
            raise g.Denied
        return replace(valid, **changes.get(scenario, {}))

    dependency = access.research_dependency(engine=e, policy=lambda: cfg, verify=verify)
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)

    validated = Depends(dependency)

    # Register a catch-all in this test only to prove the guard refuses accidental routings.
    @app.api_route("/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def endpoint(request: Request, authorized=validated):
        nonlocal cfg
        scope, recheck = authorized
        calls.append(scope.action)
        if scenario == "revoked":
            async with e.begin() as c:
                await g.withdraw(c, owner_id=b.user_id, grant_id=valid.grant_id)
        if scenario == "membership_lost":
            async with e.begin() as c:
                await c.execute(text("DELETE FROM project_members WHERE project_id=:p"), {"p": b.project_id})
        if scenario == "kill_switch":
            cfg = replace(cfg, export_enabled=False)
        if scenario == "policy_changed":
            cfg = replace(cfg, version=2)
        await recheck(request_id=uuid4(), size=12)
        return {"project": str(scope.project_id), "action": scope.action}

    search = access.ROOT + "search?q=lab"
    fetch = access.ROOT + "records/run/" + str(uuid4())
    auth = {"Authorization": "Bearer synthetic-one"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://internal.invalid") as client:
        if scenario == "positive":
            for path, action in (
                (search, "search"),
                (fetch, "fetch"),
                (fetch.replace("/run/", "/test/"), "fetch"),
            ):
                res = await client.get(path, headers=auth)
                assert res.status_code == 200 and res.json() == {
                    "project": str(b.project_id),
                    "action": action,
                }
            assert len(checks) == 6
        elif scenario == "concurrent":
            requests = [
                client.get(search, headers=auth if i % 2 else {"authorization": "Bearer synthetic-two"})
                for i in range(10)
            ]
            results = await asyncio.gather(*requests)
            assert all(
                res.status_code == 200
                and res.json()["project"] == str(b.project_id if i % 2 else other.project_id)
                for i, res in enumerate(results)
            )
            assert len(checks) == 20
        elif scenario == "cross_route":
            for path in (
                "/api/v1/auth/login",
                "/api/v1/api-keys",
                "/api/v1/assistant-grants",
                "/internal/assistant/token-exchange",
                "/api/v1/admin",
                "/mcp",
                "/api/v1/approvals",
                fetch.replace("/run/", "/release/"),
                fetch.replace("/run/", "/defect/"),
                fetch.replace("/run/", "/%72un/"),
                access.ROOT + "records/run/guess",
            ):
                assert (await client.get(path, headers=auth)).status_code == 403
            for method in ("POST", "PUT", "PATCH", "DELETE"):
                assert (await client.request(method, search, headers=auth)).status_code == 403
            assert not checks and not calls
        elif scenario == "overrides":
            assert (await client.request("GET", search, headers=auth, content=b"override")).status_code == 403
            for hdr in (
                "X-Project-Id",
                "X-API-Key",
                "Cookie",
                "X-User-Id",
                "X-Forwarded-Client-Cert",
                "X-Grant-Id",
                "X-TestLookup-Project",
            ):
                assert (await client.get(search, headers={**auth, hdr: "foreign"})).status_code == 403
            for path in (
                search + "&q=another",
                search + "&project_id=other",
                search + "&record=true",
                fetch + "?filter=all",
                access.ROOT + "search?q=" + ("x" * 513),
                access.ROOT + "search?q=%00",
            ):
                assert (await client.get(path, headers=auth)).status_code == 403
            for hdrs in ([], [("Authorization", "Basic test")], list(auth.items()) * 2):
                assert (await client.get(search, headers=hdrs)).status_code == 403
            assert not checks and not calls
        else:
            res = await client.get(search, headers=auth)
            if scenario == "outage":
                assert res.status_code == 503 and res.json() == {"detail": "Authority unavailable"}
            else:
                assert res.status_code == 403 and res.json() == {"detail": "Access denied"}
            if scenario in (
                "switch_proof",
                "lost_provider",
                "membership_lost",
                "revoked",
                "kill_switch",
                "policy_changed",
            ):
                assert calls == ["search"]
            else:
                assert not calls


@pytest.mark.parametrize(
    "case",
    [
        "parallel",
        "cancel",
        "pool_reuse",
        "routes",
        "native",
        "revoke_pending",
        "audit_fault_pending",
        "switch_user",
        "verifier_error",
        "non_buffered",
        "oversize",
        "completion_error",
        "mixed_session",
        "untrusted_proof",
        "suppressed_audit",
        "verifier_exception",
    ],
)
async def test_private_app(lab, case, monkeypatch, caplog):
    import logging
    from uuid import UUID

    caplog.set_level(logging.INFO, logger="testlookup.assistant.decision")
    from time import time
    from app.core import assistant_access as access, credential_context as ctx, deps, security
    from app.core.assistant_routes import research_app
    from fastapi import HTTPException
    from httpx import ASGITransport, AsyncClient
    from sqlalchemy.ext.asyncio import AsyncSession

    root = access.ROOT
    engine, schema, alice, bob, a, b, _ = lab
    async with engine.begin() as db:
        await db.execute(text("DELETE FROM project_members WHERE project_id=:b"), {"b": b})
        await db.execute(TABLES["project_members"].insert().values(user_id=bob, project_id=b, role="VIEWER"))
        left = await bind(db, lab)
        right = replace(
            left,
            user_id=bob,
            link_id=await g.link_verified(
                db, user_id=bob, issuer=left.issuer, subject="two", evidence_id=uuid4()
            ),
            subject="two",
            project_id=b,
        )
        now = int(time())

        async def issue(binding):
            return access.VerifiedDelegation(
                binding=binding,
                **await approve(db, binding),
                jti=uuid4(),
                issuer=access.BRIDGE,
                audience=access.API,
                token_type="assistant_delegation",
                issued=now,
                expires=now + 55,
                upstream_expires=now + 120,
                workload="mock",
                peer_thumbprint="A" * 43,
                confirmation="A" * 43,
                upstream_active=True,
                assurance_current=True,
            )

        one, two = await issue(left), await issue(right)
    cfg = access.Policy(
        left.issuer, left.resource, frozenset([left.client_id]), frozenset(["mock"]), 1, True, True, False
    )
    pool = create_async_engine(
        engine.url,
        connect_args={"server_settings": {"search_path": schema}},
        pool_size=1,
        max_overflow=0,
        hide_parameters=True,
    )
    alice_hdr = {"Authorization": "Bearer local-one"}
    bob_hdr = {"Authorization": "Bearer local-two"}
    active = asyncio.Event()
    resume = asyncio.Event()
    calls = []
    if case in ("completion_error", "suppressed_audit"):
        async with engine.begin() as c:
            statement = "RAISE EXCEPTION 'offline audit';" if case == "completion_error" else "RETURN NULL;"
            await c.execute(
                text(
                    f"CREATE FUNCTION refuse_event() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN {statement} END $$"
                )
            )
            await c.execute(
                text(
                    "CREATE TRIGGER refuse_event BEFORE INSERT ON access_audit_logs FOR EACH ROW EXECUTE FUNCTION refuse_event()"
                )
            )

    async def outcomes():
        async with engine.begin() as c:
            return (
                await c.execute(
                    text("""SELECT actor_user_id,action,after_value,actor_credential_kind,
              actor_credential_id FROM access_audit_logs WHERE action IN ('assistant.search','assistant.fetch','assistant.request')
              ORDER BY created_at""")
                )
            ).all()

    async def successes():
        return [r for r in await outcomes() if r.after_value["outcome"] == "authorized"]

    proofs = {"Bearer local-one": one, "Bearer local-two": two}

    async def verify(request):
        if case == "verifier_exception":
            raise ValueError("private verification failure")
        if case == "verifier_error":
            raise TimeoutError("secret upstream response")
        if case == "untrusted_proof":
            return replace(one, version=True)
        try:
            return proofs[request.headers["authorization"]]
        except KeyError:
            raise g.Denied from None

    async def read(scope, query=None):
        assert ctx.current() == (ctx.KIND_DELEGATED, scope.grant_id)
        assert ctx.scope_digest() is None
        calls.append(scope)
        if (
            case in ("cancel", "revoke_pending", "switch_user", "audit_fault_pending")
            and scope.user_id == alice
        ):
            active.set()
            await resume.wait()
        if case == "non_buffered":
            return iter([b"never"])
        if case == "oversize":
            return b"x" * 32769
        await asyncio.sleep(0)
        assert (scope.user_id, scope.project_id, scope.grant_id) in {
            (alice, a, one.grant_id),
            (bob, b, two.grant_id),
        }
        assert not hasattr(scope, "token") and not hasattr(scope, "request")
        return b'{"row":"left"}' if scope.user_id == alice else b'{"row":"right"}'

    app = research_app(engine=pool, policy=lambda: cfg, verify=verify, search=read, fetch=read)
    path = root + "search?q=synthetic-private-text"
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="https://local.invalid", timeout=8
        ) as client:

            async def send(headers):
                return await client.get(path, headers=headers)

            if case in ("parallel", "pool_reuse"):
                headers = [alice_hdr, bob_hdr] * 8
                results = (
                    await asyncio.gather(*(send(h) for h in headers))
                    if case == "parallel"
                    else [await send(h) for h in headers]
                )
                assert [r.json()["row"] for r in results] == ["left", "right"] * 8
                assert all(r.headers["cache-control"] == "no-store" for r in results)
                assert len(await successes()) == 16
            elif case in ("cancel", "revoke_pending", "switch_user", "audit_fault_pending"):
                task = asyncio.create_task(send(alice_hdr))
                await asyncio.wait_for(active.wait(), 5)
                assert (await send(bob_hdr)).json() == {"row": "right"}
                if case == "cancel":
                    task.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await task
                else:
                    if case == "switch_user":
                        proofs["Bearer local-one"] = two
                    elif case == "audit_fault_pending":
                        async with engine.begin() as db:
                            await db.execute(text("SELECT nextval('assistant_audit_fault')"))
                    else:
                        async with engine.begin() as db:
                            assert await g.withdraw(db, owner_id=alice, grant_id=one.grant_id)
                    resume.set()
                    response = await asyncio.wait_for(task, 5)
                    assert response.status_code == (503 if case == "audit_fault_pending" else 403)
                    assert b"left" not in response.content
                assert [s.actor_user_id for s in await successes()] == [bob]
                if case == "audit_fault_pending":
                    assert (await send(bob_hdr)).status_code == 503
                else:
                    assert (await send(bob_hdr)).json() == {"row": "right"}
            elif case == "routes":
                assert {(r.path, tuple(r.methods)) for r in app.routes} == {
                    (root + "search", ("GET",)),
                    (root + "records/{kind}/{record_id}", ("GET",)),
                }
                for url in (
                    "/docs",
                    "/openapi.json",
                    "/api/v1/auth/login",
                    "/mcp",
                    "/api/v1/assistant-grants",
                    root + "search/",
                ):
                    assert (await client.get(url, headers=alice_hdr)).status_code == 404
                assert (await client.post(path, headers=bob_hdr)).status_code == 405
                assert not calls
                res = await client.get(root + "records/test/" + str(uuid4()), headers=bob_hdr)
                assert res.json() == {"row": "right"} and (await successes())[0].action == "assistant.fetch"
            elif case == "native":
                monkeypatch.setattr(security.settings, "JWT_SECRET_KEY", token_urlsafe(48))
                native = security.create_access_token(alice)
                assert security.decode_token(native, expected_type="access")["sub"] == str(alice)
                for token in [native, "lab-key", token_urlsafe()]:
                    assert (await send({"Authorization": "Bearer " + token})).status_code == 403
                async with AsyncSession(pool) as session:
                    for token in ("local-one", "local-two"):
                        with pytest.raises(HTTPException) as failure:
                            await deps.get_current_user(db=session, token=token)
                        assert failure.value.status_code == 401
                assert not calls
            elif case == "mixed_session":
                sentinel = ctx.REQUEST_CREDENTIAL_CTX.set((ctx.KIND_SESSION, None))
                try:
                    assert (await send(alice_hdr)).status_code == 403
                    assert ctx.current() == (ctx.KIND_SESSION, None)
                    assert not calls
                finally:
                    ctx.REQUEST_CREDENTIAL_CTX.reset(sentinel)
            else:
                res = await send(alice_hdr)
                assert res.status_code == (
                    503
                    if case
                    in ("completion_error", "verifier_error", "suppressed_audit", "verifier_exception")
                    else 403
                )
                assert b"left" not in res.content and b"private" not in res.content
                assert not await successes()
        assert ctx.current() is None
        rows = await outcomes()
        decisions = [r for r in caplog.records if r.name == "testlookup.assistant.decision"]
        assert decisions
        for item in decisions:
            assert item.getMessage() == "assistant_read_decision" and not item.args and item.exc_info is None
            assert item.operation in ("request", "search", "fetch")
            assert item.elapsed_bucket in ("lt100ms", "lt1s", "ge1s")
            assert UUID(item.decision_id).version == 4
            assert not any(
                part in str(item.__dict__)
                for part in (
                    "synthetic-private-text",
                    "local-one",
                    "local-two",
                    "Bearer",
                    "private storage",
                    "private verification",
                    str(alice),
                    str(bob),
                    str(one.grant_id),
                    str(two.grant_id),
                )
            )
        if case in ("completion_error", "suppressed_audit"):
            assert all(r.decision == "audit_unavailable" and r.levelno == logging.WARNING for r in decisions)
        else:
            assert {(r.decision_id, r.decision) for r in decisions} == {
                (r.after_value["request_id"], r.after_value["outcome"]) for r in rows
            }
        assert len({r.after_value["request_id"] for r in rows}) == len(rows)
        assert not any(
            part in str(rows)
            for part in ("synthetic-private-text", "local-one", "local-two", "Bearer", "private storage")
        )
        if case in ("completion_error", "suppressed_audit"):
            assert not rows
        else:
            assert rows
        if case == "cancel":
            assert any(r.after_value["outcome"] == "cancelled" and r.actor_user_id == alice for r in rows)
        if case in ("native", "untrusted_proof"):
            assert all(r.actor_user_id is None and r.actor_credential_id is None for r in rows)
        for row in await successes():
            assert row.actor_credential_kind == ctx.KIND_DELEGATED
            assert row.actor_credential_id == (one.grant_id if row.actor_user_id == alice else two.grant_id)
            assert row.after_value["grant_id"] == str(row.actor_credential_id)
        assert pool.pool.checkedout() == 0
    finally:
        resume.set()
        await pool.dispose()


async def test_lifecycle_feed_and_integrity(lab):
    from types import SimpleNamespace
    from hashlib import sha256
    from app.models.postgres import AccessAuditLog
    from app.services import audit_dashboard_service as dashboard, audit_seal
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession

    e = lab[0]
    async with e.begin() as db:
        b = await bind(db, lab)
        declined = await pending(db, b)
        assert await g.decide(db, b, **declined, approve=False) is None
        consent = await pending(db, b)
        proof = await approve(db, b, consent)
        assert await g.withdraw(db, owner_id=b.user_id, grant_id=proof["grant_id"])
        assert not await g.withdraw(db, owner_id=b.user_id, grant_id=proof["grant_id"])
    async with AsyncSession(e) as db:
        events = (
            await db.scalars(select(AccessAuditLog).where(AccessAuditLog.action.like("assistant.%")))
        ).all()
        assert len(events) == 4
        by_action = {row.action: row for row in events}
        assert set(by_action) == {
            "assistant.linked",
            "assistant.consent_declined",
            "assistant.granted",
            "assistant.revoked",
        }
        event = by_action["assistant.granted"]
        assert event.actor_user_id == b.user_id and event.project_id == b.project_id
        assert event.actor_credential_kind == "oauth_grant" and event.actor_credential_id == proof["grant_id"]
        assert event.after_value["grant_id"] == str(proof["grant_id"])
        assert event.after_value["client_digest"] == sha256(b.client_id.encode()).hexdigest()
        expected_binding = sha256(f"{b.user_id}/{b.project_id}".encode()).hexdigest()
        for action in ("assistant.granted", "assistant.consent_declined", "assistant.revoked"):
            assert by_action[action].after_value["binding_digest"] == expected_binding
        assert by_action["assistant.revoked"].after_value["reason"] == "withdrawn"
        table = next(t for t in audit_seal.SEALED_TABLES if t.model is AccessAuditLog)
        assert "after_value" in table.columns
        clone = SimpleNamespace(**{key: getattr(event, key) for key in table.columns})
        clone.after_value = {**event.after_value, "grant_id": str(uuid4())}
        assert audit_seal.row_digest(table, event) != audit_seal.row_digest(table, clone)
        allowed = await dashboard.query_unified_audit(
            db, category="access", allowed_project_ids={b.project_id}
        )
        assert allowed["total"] == 3
        assert all(item["project_id"] == str(b.project_id) for item in allowed["items"])
        denied = await dashboard.query_unified_audit(
            db, category="access", project_id=b.project_id, allowed_project_ids={lab[5]}
        )
        assert denied["total"] == 0 and not denied["items"]
        csv, rows, total = await dashboard.export_audit(db, category="access", project_id=b.project_id)
        assert rows == total == 3 and "oauth_grant" in csv and str(proof["grant_id"]) in csv
        for secret in [
            *consent.values(),
            *declined.values(),
            str(proof["provider_binding"]),
            b.issuer,
            b.resource,
            b.client_id,
        ]:
            assert secret not in csv


@pytest.mark.parametrize("action", ["link", "approve", "decline", "withdraw", "authority"])
async def test_no_lifecycle_change_without_audit_receipt(lab, action):
    e = lab[0]
    async with e.begin() as db:
        b = await bind(db, lab)
        old = await approve(db, b)
        pending_consent = await pending(db, b)
        await db.execute(
            text(
                "CREATE FUNCTION suppress_event() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RETURN NULL; END $$"
            )
        )
        await db.execute(
            text(
                "CREATE TRIGGER suppress_event BEFORE INSERT ON access_audit_logs FOR EACH ROW EXECUTE FUNCTION suppress_event()"
            )
        )
    with pytest.raises((DBAPIError, OSError), match="missing assistant audit receipt"):
        async with e.begin() as db:
            if action == "link":
                await g.link_verified(
                    db, user_id=b.user_id, issuer=b.issuer, subject="another", evidence_id=uuid4()
                )
            elif action == "approve":
                await approve(db, b, pending_consent)
            elif action == "decline":
                await g.decide(db, b, **pending_consent, approve=False)
            elif action == "withdraw":
                await g.withdraw(db, owner_id=b.user_id, grant_id=old["grant_id"])
            else:
                await db.execute(text("DELETE FROM project_members WHERE project_id=:p"), {"p": b.project_id})
    async with e.begin() as db:
        # The failed transaction still leaves the original row intact. The
        # separate circuit must now deny use even after the sink is repaired.
        assert (
            await query(db, "SELECT id FROM assistant_oauth_grant WHERE revoked_at IS NULL")
            == old["grant_id"]
        )
        if action == "decline":
            assert await g.require_grant(db, b, **old) == b.project_id
        else:
            with pytest.raises(OSError, match="recovery required"):
                await g.require_grant(db, b, **old)
        assert await query(db, "SELECT count(*) FROM assistant_identity_link") == 1
        assert await query(db, "SELECT count(*) FROM assistant_consent") == 1
        assert await query(db, "SELECT count(*) FROM assistant_oauth_grant") == 1

        if action == "authority":
            assert (
                await query(db, "SELECT count(*) FROM project_members WHERE project_id=:p", p=b.project_id)
                == 1
            )
            await db.execute(text("DROP TRIGGER suppress_event ON access_audit_logs"))
    if action == "authority":
        # After repair the failed writer must explicitly retry. No resurrection.
        async with e.begin() as db:
            await db.execute(text("DELETE FROM project_members WHERE project_id=:p"), {"p": b.project_id})
        async with e.begin() as db:
            await db.execute(
                TABLES["project_members"]
                .insert()
                .values(user_id=b.user_id, project_id=b.project_id, role="VIEWER")
            )
            with pytest.raises(OSError, match="recovery required"):
                await g.require_grant(db, b, **old)
            assert await query(db, "SELECT count(*) FROM assistant_consent") == 0
            assert (
                await query(
                    db,
                    """SELECT count(*) FROM access_audit_logs
                WHERE action='assistant.revoked' AND actor_credential_id=:id
                AND actor_user_id IS NULL AND target_user_id=:uid
                AND after_value->>'reason'='authority'""",
                    id=old["grant_id"],
                    uid=b.user_id,
                )
                == 1
            )


@pytest.mark.parametrize(
    "table,trigger",
    [
        ("assistant_oauth_grant", "audit_assistant_grant"),
        ("assistant_identity_link", "audit_assistant_link"),
    ],
)
async def test_audit_guards_are_required(lab, table, trigger):
    async with lab[0].begin() as db:
        b = await bind(db, lab)
        old = await approve(db, b)
        await db.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER {trigger}"))
        with pytest.raises(g.Denied):
            await g.require_grant(db, b, **old)
        with pytest.raises(g.Denied):
            await g.withdraw(db, owner_id=b.user_id, grant_id=old["grant_id"])
        with pytest.raises(g.Denied):
            await g.invalidate_restored_authority(db)
        with pytest.raises(g.Denied):
            await pending(db, b)


async def test_historical_digest_survives_migration_and_assistant_events(lab):
    from app.services import audit_seal
    from app.models.postgres import AccessAuditLog

    table = next(t for t in audit_seal.SEALED_TABLES if t.model is AccessAuditLog)
    assert table.columns == ("id", "actor_name", "action", "before_value", "after_value", "created_at")

    async def historical(db):
        row = (await db.execute(text("SELECT * FROM access_audit_logs WHERE action='fixture'"))).one()
        return audit_seal.row_digest(table, row)

    async with lab[0].begin() as db:
        await db.run_sync(migrate, migration.downgrade)
        before = await historical(db)
        await db.run_sync(migrate, migration.upgrade)
        b = await bind(db, lab)
        proof = await approve(db, b)
        assert await g.withdraw(db, owner_id=b.user_id, grant_id=proof["grant_id"])
    async with lab[0].begin() as db:
        assert await historical(db) == before


@pytest.mark.parametrize(
    "case", ["anonymous", "opaque", "viewer", "lead", "admin_key", "admin", "inactive", "temporary"]
)
async def test_assistant_audit_operator_http(lab, case):
    """Exercise the native audit router, never mount it on the delegated app."""
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient
    from sqlalchemy.ext.asyncio import AsyncSession
    from app.core import deps
    from app.db.postgres import get_db
    from app.models.postgres import User, UserRole
    from app.routers.audit_dashboard import router

    engine, _, owner, operator, a, b, _ = lab
    async with engine.begin() as db:
        left = await bind(db, lab)
        first = await approve(db, left)
        right = replace(left, project_id=b, client_id="synthetic-other")
        second = await approve(db, right)
        await db.execute(
            TABLES["project_members"].insert().values(user_id=operator, project_id=a, role="QA_LEAD")
        )
    app = FastAPI()
    app.include_router(router)

    async def session():
        async with AsyncSession(engine) as db:
            yield db

    async def identity():
        # Only replace credential resolution. Exercise active-account, role,
        # key binding, scope resolution, actual PostgreSQL query and projection.
        async with AsyncSession(engine) as db:
            actor = await db.get(User, operator)
            db.expunge(actor)
        actor.role = {"lead": UserRole.QA_LEAD, "viewer": UserRole.VIEWER}.get(case, UserRole.ADMIN)
        actor.is_active = case != "inactive"
        actor.must_change_password = case == "temporary"
        deps._bind_credential_kind(
            actor, deps.CREDENTIAL_KIND_API_KEY if case == "admin_key" else deps.CREDENTIAL_KIND_JWT
        )
        if case == "admin_key":
            deps._bind_api_key_project(actor, a)
        return actor

    app.dependency_overrides[get_db] = session
    if case not in ("anonymous", "opaque"):
        app.dependency_overrides[deps.get_current_user_or_api_key] = identity
    headers = {"Authorization": "Bearer " + token_urlsafe(32)} if case == "opaque" else {}
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="https://app.example.invalid",
        headers=headers,
        trust_env=False,
    ) as client:
        prefix = "/api/v1/audit-dashboard/"
        res = await client.get(prefix + "export", params={"category": "access", "project_id": str(a)})
        if case == "admin":
            assert res.status_code == 200 and res.headers["x-audit-export-rows"] == "1"
            assert str(first["grant_id"]) in res.text and "oauth_grant" in res.text
            assert str(second["grant_id"]) not in res.text
            assert all(
                str(x) not in res.text for x in (first["provider_binding"], left.client_id, left.issuer)
            )
        else:
            assert res.status_code == (401 if case in ("anonymous", "opaque") else 403)
            assert str(first["grant_id"]) not in res.text and "content-disposition" not in res.headers
        if case in ("lead", "admin_key"):
            feed = await client.get(prefix + "events", params={"category": "access"})
            assert feed.status_code == 200 and feed.json()["total"] == 1
            assert str(first["grant_id"]) in feed.text and str(second["grant_id"]) not in feed.text
            denied = await client.get(prefix + "events", params={"category": "access", "project_id": str(b)})
            assert denied.status_code == 403 and str(second["grant_id"]) not in denied.text


@pytest.mark.parametrize("case", ["success", "rollback", "no_receipt", "nonadmin", "inactive", "contention"])
async def test_audit_circuit_recovery(lab, case):
    engine, _, owner, operator, project, other, _ = lab
    async with engine.begin() as db:
        if case != "nonadmin":
            await db.execute(
                text("UPDATE users SET role='ADMIN', is_active=:active WHERE id=:id"),
                {"active": case != "inactive", "id": operator},
            )
        binding = await bind(db, lab)
        old = await approve(db, binding)
        second = replace(binding, project_id=other, client_id="other")
        unaffected = await approve(db, second)
        ticket = await pending(db, binding)
        await db.execute(
            text("""CREATE FUNCTION refuse_retirement() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RAISE EXCEPTION 'unavailable audit'; END $$""")
        )
        await db.execute(
            text("""CREATE TRIGGER refuse_retirement BEFORE INSERT ON access_audit_logs
            FOR EACH ROW WHEN (NEW.action='assistant.revoked') EXECUTE FUNCTION refuse_retirement()""")
        )
    with pytest.raises(DBAPIError, match="unavailable audit"):
        async with engine.begin() as db:
            await db.execute(text("DELETE FROM project_members WHERE project_id=:p"), {"p": project})
    async with engine.begin() as db:
        await db.execute(text("DROP TRIGGER refuse_retirement ON access_audit_logs"))
        assert await query(db, "SELECT count(*) FROM project_members WHERE project_id=:p", p=project) == 1
        if case == "no_receipt":
            await db.execute(
                text("""CREATE FUNCTION ignore_recovery() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN RETURN NULL; END $$""")
            )
            await db.execute(
                text("""CREATE TRIGGER ignore_recovery BEFORE INSERT ON access_audit_logs
                FOR EACH ROW WHEN (NEW.action='assistant.audit_recovered') EXECUTE FUNCTION ignore_recovery()""")
            )
    # A separate connection still sees the stop after transaction rollback and sink repair.
    async with engine.begin() as db:
        with pytest.raises(OSError):
            await g.require_grant(db, binding, **old)
        with pytest.raises(OSError):
            await g.require_grant(db, second, **unaffected)
        with pytest.raises(OSError):
            await pending(db, binding)
        with pytest.raises(OSError):
            await approve(db, binding, ticket)
        with pytest.raises(OSError):
            await g.link_verified(
                db, user_id=owner, issuer=binding.issuer, subject="another", evidence_id=uuid4()
            )
        # Revocation is still available while blocked.
        await db.execute(text("DELETE FROM project_members WHERE project_id=:p"), {"p": project})
    incident = uuid4()

    async def repair():
        async with engine.begin() as db:
            await g.recover_after_audit_failure(db, operator_id=operator, incident_id=incident)
            if case == "rollback":
                raise RuntimeError("rollback requested")

    if case == "success":
        await repair()
        async with engine.begin() as db:
            await g.require_audit_ready(db)
            assert await query(db, "SELECT count(*) FROM assistant_consent") == 0
            assert (
                await query(db, "SELECT count(*) FROM assistant_identity_link WHERE revoked_at IS NULL") == 0
            )
            assert await query(db, "SELECT count(*) FROM assistant_oauth_grant WHERE revoked_at IS NULL") == 0
            assert (
                await query(
                    db,
                    "SELECT revoke_reason FROM assistant_oauth_grant WHERE id=:gid",
                    gid=unaffected["grant_id"],
                )
                == "audit_fault"
            )
            with pytest.raises(g.Denied):
                await g.require_grant(db, second, **unaffected)
            assert await query(
                db,
                "SELECT after_value->>'incident_id' FROM access_audit_logs WHERE action='assistant.audit_recovered'",
            ) == str(incident)
        with pytest.raises(g.Denied):
            await repair()
        return
    if case == "contention":
        async with engine.begin() as reader:
            await reader.execute(text("SELECT 1 FROM assistant_consent LIMIT 1"))
            with pytest.raises(DBAPIError):
                await repair()
    else:
        with pytest.raises(RuntimeError if case == "rollback" else g.Denied):
            await repair()
    async with engine.begin() as db:
        with pytest.raises(OSError):
            await g.require_audit_ready(db)
        assert (
            await query(db, "SELECT count(*) FROM access_audit_logs WHERE action='assistant.audit_recovered'")
            == 0
        )
        assert await query(db, "SELECT count(*) FROM assistant_oauth_grant WHERE revoked_at IS NULL") == 1


@pytest.mark.parametrize(
    "case", ["hold", "expired", "released", "other_project", "missing", "altered", "rollback", "cutoff"]
)
async def test_custody_without_signing(lab, case):
    """Real stream projection, project hold predicate and pruning in the keyless lab."""
    import json
    from datetime import datetime, UTC, timedelta
    from sqlalchemy import delete, select, update
    from sqlalchemy.ext.asyncio import AsyncSession
    from app.core.assistant_access import ReadScope
    from app.models.postgres import (
        AccessAuditLog as Log,
        AuditCheckpoint,
        AuditStreamCursor,
        AuditPruning,
        RetentionHold,
    )
    from app.services import assistant_audit, audit_seal, audit_stream, retention_hold_service

    engine, _, owner, _, project, other, _ = lab
    now = datetime.now(UTC)
    cutoff = now - timedelta(days=365)
    request = uuid4()
    async with engine.begin() as db:
        tables = [
            TABLES[n]
            for n in ("audit_checkpoints", "audit_prunings", "retention_holds", "compliance_signing_keys")
        ]
        await db.run_sync(lambda conn: Base.metadata.create_all(conn, tables=tables))
        b = await bind(db, lab)
        proof = await approve(db, b)
        other_proof = await approve(db, replace(b, project_id=other, client_id="other-client"))
        scope = ReadScope(owner, project, proof["grant_id"], b.client_id, b.policy_version, "search")
        await assistant_audit.decision(db, scope=scope, request_id=request, outcome="authorized", size=400)
        await assistant_audit.decision(db, scope=None, request_id=uuid4(), outcome="denied")
        await db.execute(
            update(Log).where(Log.action.like("assistant.%")).values(created_at=cutoff - timedelta(days=1))
        )
        if case == "cutoff":
            await db.execute(update(Log).where(Log.action == "assistant.search").values(created_at=cutoff))
        if case in ("hold", "expired", "released", "other_project"):
            await db.execute(
                RetentionHold.__table__.insert().values(
                    project_id=other if case == "other_project" else project,
                    entity_type="project",
                    reason="synthetic preservation",
                    expires_at=now if case == "expired" else None,
                    released_at=now if case == "released" else None,
                    release_reason="synthetic release" if case == "released" else None,
                )
            )

    table = next(t for t in audit_seal.SEALED_TABLES if t.model is Log)
    stream = next(s for s in audit_stream.STREAMS if s.model is Log)
    async with AsyncSession(engine) as db, db.begin():
        cursor = AuditStreamCursor(table_name=stream.name, last_at=cutoff - timedelta(days=2))
        batch = await audit_stream._next_rows(db, stream, cursor, upto=cutoff)
        assert len(batch) == 5
        cursor.last_at, cursor.last_id = batch[1].created_at, batch[1].id
        assert await audit_stream._next_rows(db, stream, cursor, upto=cutoff) == batch[2:]
        docs = [audit_stream.event_document(row) for row in batch]
        wire = json.dumps(docs, sort_keys=True)
        for secret in (
            b.issuer,
            b.client_id,
            b.resource,
            str(proof["provider_binding"]),
            str(other_proof["provider_binding"]),
        ):
            assert secret not in wire
        read = next(item for item in docs if item["action"] == "assistant.search")
        assert read["actor_credential_id"] == str(proof["grant_id"])
        assert read["actor_credential_kind"] == "assistant_delegated"
        assert read["after_value"]["request_id"] == str(request)
        assert set(read["after_value"]) == {
            "request_id",
            "outcome",
            "credential_kind",
            "grant_id",
            "policy_version",
            "client_digest",
            "binding_digest",
            "size_bucket",
        }
        fields = dict(
            table_name=table.name,
            seq=1,
            window_start=None,
            window_end=cutoff,
            row_count=len(batch),
            rows_sum=audit_seal._hex(sum(audit_seal.row_digest(table, row) for row in batch)),
            prev_hash=None,
        )
        # Deliberately unsigned. The actual custody verifier must report it.
        db.add(
            AuditCheckpoint(**fields, hash=audit_seal.checkpoint_hash(**fields), key_id="none", signature="")
        )
    expected = {"signature_invalid"}
    async with AsyncSession(engine) as db:
        # Same project, strict cutoff and hold anti-join used for access audit by retention_service.
        criteria = (
            Log.project_id == project,
            Log.created_at < cutoff,
            retention_hold_service.project_not_held(project, now=now),
        )
        if case == "missing":
            await db.execute(delete(Log).where(*criteria))
            expected.add("rows_missing")
        elif case == "altered":
            await db.execute(update(Log).where(*criteria).values(after_value={"outcome": "changed"}))
            expected.add("rows_altered")
        else:
            count = 0 if case == "hold" else 1 if case == "cutoff" else 2
            assert await audit_seal.record_pruning(db, Log, *criteria) == count
            assert (await db.execute(delete(Log).where(*criteria))).rowcount == count
            if case == "rollback":
                await db.rollback()
            elif count:
                expected.add("pruning_unsigned")
        await db.commit()
    async with AsyncSession(engine) as db:
        verification = await audit_seal._verify_table(db, table, {})
        assert {x["problem"] for x in verification["problems"]} == expected
        assert bool(await db.scalar(select(AuditPruning.id))) == ("pruning_unsigned" in expected)
        remaining = (await db.scalars(select(Log).where(Log.action.like("assistant.%")))).all()
        assert any(x.actor_credential_id == other_proof["grant_id"] for x in remaining)
        assert sum(x.project_id is None for x in remaining) == 2
        assert sum(x.project_id == project for x in remaining) == (
            2 if case in ("hold", "rollback", "altered") else 1 if case == "cutoff" else 0
        )


async def consent_context(lab):
    from app.services import assistant_consent as ac

    async with lab[0].begin() as c:
        b = await bind(c, lab)
        now = await query(c, "SELECT floor(extract(epoch from clock_timestamp()))::bigint")
    redirect = "https://client.invalid/callback"
    return (
        ac.Enrollment(b.issuer, b.client_id, redirect, b.resource, 1, enabled=True),
        ac.VerifiedTransaction(b, uuid4(), uuid4(), redirect, token_urlsafe(32), "S256", now + 180),
        ac.NativeProof(b.user_id, token_urlsafe(32), uuid4(), now, now + 240, True),
    )


@pytest.mark.parametrize(
    "change",
    [
        "disabled",
        "redirect",
        "issuer",
        "resource",
        "scope",
        "pkce",
        "encoding",
        "expired",
        "user",
        "mfa",
        "mfa_type",
        "old",
        "future",
        "session_expired",
        "policy_type",
        "subject",
    ],
)
async def test_consent_core_admission(lab, change):
    from app.services import assistant_consent as ac

    p, t, n = await consent_context(lab)
    b = t.binding
    p = replace(
        p,
        **{
            "disabled": dict(enabled=False),
            "issuer": dict(issuer=b.issuer + "/other"),
            "policy_type": dict(policy_version=True),
        }.get(change, {}),
    )
    b = replace(
        b,
        **{
            "scope": dict(scope="other"),
            "resource": dict(resource=b.resource + "/other"),
            "subject": dict(subject="unknown"),
        }.get(change, {}),
    )
    t = replace(
        t,
        binding=b,
        **{
            "redirect": dict(redirect=p.redirect + "/other"),
            "pkce": dict(method="plain"),
            "expired": dict(expires_at=n.authenticated_at),
            "encoding": dict(challenge="A" * 42 + "B"),
        }.get(change, {}),
    )
    n = replace(
        n,
        **{
            "user": dict(user_id=lab[3]),
            "mfa": dict(mfa_verified=False),
            "mfa_type": dict(mfa_verified=1),
            "old": dict(authenticated_at=n.authenticated_at - 300),
            "future": dict(authenticated_at=n.authenticated_at + 60),
            "session_expired": dict(expires_at=n.authenticated_at),
        }.get(change, {}),
    )
    with pytest.raises(g.Denied):
        async with lab[0].begin() as c:
            await ac.prepare(c, p, t, n)
    async with lab[0].begin() as c:
        assert await query(c, "SELECT count(*) FROM assistant_consent") == 0


@pytest.mark.parametrize(
    "change",
    [
        "project",
        "client",
        "callback",
        "challenge",
        "transaction",
        "provider",
        "assurance",
        "session",
        "csrf",
        "handle",
        "approve",
        "policy",
        "membership",
        "disabled",
        "mfa",
        "expiry",
    ],
)
async def test_consent_core_submission(lab, change):
    from app.services import assistant_consent as ac

    p, t, n = await consent_context(lab)
    async with lab[0].begin() as c:
        form = await ac.prepare(c, p, t, n)
        if change == "membership":
            await c.execute(text("DELETE FROM project_members WHERE project_id=:id"), dict(id=lab[4]))
    b = replace(
        t.binding,
        **{
            "project": dict(project_id=lab[5]),
            "client": dict(client_id="other"),
            "policy": dict(policy_version=2),
        }.get(change, {}),
    )
    t = replace(
        t,
        binding=b,
        **{
            "callback": dict(redirect="https://other.invalid/callback"),
            "challenge": dict(challenge=token_urlsafe(32)),
            "transaction": dict(transaction_id=uuid4()),
            "provider": dict(provider_binding=uuid4()),
            "expiry": dict(expires_at=t.expires_at + 1),
        }.get(change, {}),
    )
    p = replace(
        p,
        client_id=b.client_id,
        policy_version=b.policy_version,
        redirect=t.redirect,
        enabled=change != "disabled",
    )
    n = replace(
        n,
        **{
            "session": dict(session=token_urlsafe(32)),
            "assurance": dict(assurance_id=uuid4()),
            "mfa": dict(mfa_verified=False),
        }.get(change, {}),
    )
    with pytest.raises(g.Denied):
        async with lab[0].begin() as c:
            await ac.submit(
                c,
                p,
                t,
                n,
                handle=token_urlsafe(32) if change == "handle" else form.handle,
                csrf=token_urlsafe(32) if change == "csrf" else form.csrf,
                approve=1 if change == "approve" else True,
            )
    async with lab[0].begin() as c:
        assert await query(c, "SELECT count(*) FROM assistant_oauth_grant") == 0


@pytest.mark.parametrize("approve_choice", [True, False])
async def test_consent_core_one_winner(lab, approve_choice):
    from app.services import assistant_consent as ac

    p, t, n = await consent_context(lab)
    async with lab[0].begin() as c:
        f = await ac.prepare(c, p, t, n)
        assert (f.client_id, f.project_id, f.resource, f.scope) == (p.client_id, lab[4], p.resource, g.READ)
        row = str(await query(c, "SELECT row_to_json(x) FROM assistant_consent x"))
        for value in (
            n.session,
            f.handle,
            f.csrf,
            t.challenge,
            str(t.transaction_id),
            str(t.provider_binding),
        ):
            assert value not in row and value not in repr((n, t, p, f))
    with pytest.raises(IntegrityError):
        async with lab[0].begin() as c:
            await ac.prepare(c, p, t, n)

    async def respond(choice):
        try:
            async with lab[0].begin() as c:
                return await ac.submit(c, p, t, n, handle=f.handle, csrf=f.csrf, approve=choice)
        except g.Denied:
            return "denied"

    outcomes = await asyncio.gather(respond(approve_choice), respond(approve_choice))
    assert outcomes.count("denied") == 1
    assert await respond(not approve_choice) == "denied"
    winner = next(x for x in outcomes if x != "denied")
    async with lab[0].begin() as c:
        assert await query(c, "SELECT count(*) FROM assistant_consent") == 0
        assert await query(c, "SELECT count(*) FROM assistant_oauth_grant") == int(approve_choice)
        if approve_choice:
            assert (
                await g.require_grant(
                    c, t.binding, grant_id=winner, version=1, provider_binding=t.provider_binding
                )
                == lab[4]
            )
        else:
            assert winner is None
            assert (
                await query(
                    c, "SELECT count(*) FROM access_audit_logs WHERE action='assistant.consent_declined'"
                )
                == 1
            )


@pytest.mark.parametrize(
    "end", ["approval", "refusal", "withdrawal", "replacement", "expired", "membership", "restore"]
)
async def test_persistent_consent_claim(lab, end):
    from app.services import assistant_consent as ac

    p, t, n = await consent_context(lab)
    e = lab[0]
    async with e.begin() as c:
        if end == "expired":
            await c.execute(
                text("""INSERT INTO assistant_consent(user_id,link_id,scope,project_id,
                client_id,resource,created_at,expires_at,policy_version,handle_digest,session_digest,transaction_digest)
                VALUES (:user_id,:link_id,:scope,:project_id,:client_id,:resource,now()-interval '2 minutes',
                now()-interval '1 minute',1,:handle,:session,:transaction)"""),
                dict(
                    t.binding.params(),
                    handle=os.urandom(32),
                    session=os.urandom(32),
                    transaction=g._digest(t.transaction_id.hex),
                ),
            )
        else:
            f = await ac.prepare(c, p, t, n)
    async with e.begin() as c:
        if end == "expired":
            fresh = await pending(c, t.binding)
            assert await g.purge_expired_consent(c, limit=1) == 1
            assert await g.purge_expired_consent(c) == 0
            assert await query(c, "SELECT handle_digest FROM assistant_consent") == g._digest(fresh["handle"])
        elif end == "replacement":
            await approve(c, replace(t.binding, project_id=lab[5]))
        elif end == "membership":
            await c.execute(text("DELETE FROM project_members WHERE project_id=:pid"), {"pid": lab[4]})
            await c.execute(
                TABLES["project_members"].insert().values(user_id=lab[2], project_id=lab[4], role="VIEWER")
            )
        elif end == "restore":
            await g.invalidate_restored_authority(c)
            t = replace(t, binding=await bind(c, lab))
        else:
            gid = await ac.submit(c, p, t, n, handle=f.handle, csrf=f.csrf, approve=end != "refusal")
            if end == "withdrawal":
                assert await g.withdraw(c, owner_id=n.user_id, grant_id=gid)
    await e.dispose()
    async with e.begin() as c:
        digest = g._digest(t.transaction_id.hex)
        assert not await query(
            c, "SELECT count(*) FROM assistant_consent WHERE transaction_digest=:d", d=digest
        )
        assert (
            await c.execute(
                text("SELECT * FROM assistant_consent_replay WHERE transaction_digest=:d"), {"d": digest}
            )
        ).one() == (digest,)
    for changed in [t, replace(t, binding=replace(t.binding, project_id=lab[5]), provider_binding=uuid4())]:
        with pytest.raises(IntegrityError) as err:
            async with e.begin() as c:
                await ac.prepare(c, p, changed, n)
        assert err.value.orig.sqlstate == "23505"
    async with e.begin() as c:
        assert await ac.prepare(c, p, replace(t, transaction_id=uuid4(), provider_binding=uuid4()), n)


async def test_concurrent_claim_after_rollback(lab):
    from app.services import assistant_consent as ac

    p, t, n = await consent_context(lab)
    with pytest.raises(RuntimeError, match="abort"):
        async with lab[0].begin() as c:
            await ac.prepare(c, p, t, n)
            raise RuntimeError("abort")

    async def race():
        try:
            async with lab[0].begin() as c:
                return await ac.prepare(c, p, t, n)
        except IntegrityError as exc:
            assert exc.orig.sqlstate == "23505"
            return None

    results = await asyncio.gather(*(race() for _ in range(5)))
    assert results.count(None) == 4
    async with lab[0].begin() as c:
        assert await query(c, "SELECT count(*) FROM assistant_consent_replay") == 1
        assert await query(c, "SELECT count(*) FROM assistant_consent") == 1


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE assistant_consent_replay SET transaction_digest=transaction_digest",
        "DELETE FROM assistant_consent_replay",
        "TRUNCATE assistant_consent_replay CASCADE",
    ],
)
async def test_claim_immutable_after_erasure(lab, change):
    async with lab[0].begin() as c:
        b = await bind(c, lab)
        await pending(c, b)
        await c.execute(text("DELETE FROM assistant_identity_link"))
        assert not await query(c, "SELECT count(*) FROM assistant_consent")
        with pytest.raises(IntegrityError, match="immutable transaction record"):
            async with c.begin_nested():
                await c.execute(text(change))
        assert await query(c, "SELECT count(*) FROM assistant_consent_replay") == 1
        with pytest.raises(DBAPIError, match="preserve consent replay history"):
            async with c.begin_nested():
                await c.run_sync(migrate, migration.downgrade)


@pytest.mark.parametrize(
    "table,guard",
    [
        ("assistant_consent", "claim_assistant_transaction"),
        ("assistant_consent_replay", "preserve_assistant_transactions"),
    ],
)
async def test_claim_guard_required(lab, table, guard):
    async with lab[0].begin() as c:
        b = await bind(c, lab)
        proof = await approve(c, b)
        await c.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER {guard}"))
        with pytest.raises(g.Denied):
            await pending(c, b)
        with pytest.raises(g.Denied):
            await g.require_grant(c, b, **proof)


@pytest.mark.parametrize(
    "case",
    [
        "list",
        "page",
        "withdraw",
        "other_admin",
        "recheck",
        "cutoff",
        "disabled",
        "expired",
        "mfa",
        "old",
        "unavailable",
        "missing_origin",
        "origin",
        "duplicate_origin",
        "cross_site",
        "csrf",
        "duplicate_csrf",
        "same_secret",
        "bearer",
        "key",
        "query",
        "wrong_method",
        "mixed_host",
        "encoded",
        "no_identity",
        "changed_policy",
        "temporary",
        "agent",
        "audit_fault",
        "race",
    ],
)
async def test_owner_boundary(lab, case):
    import httpx
    from app.core.assistant_owner import Browser, owner_app, API, PAGE

    e = lab[0]
    _, tx, n = await consent_context(lab)
    b = replace(tx.binding, client_id="client<blocked>")
    async with e.begin() as c:
        grant = await approve(c, b)
        await c.execute(text("UPDATE users SET role='ADMIN' WHERE id=:uid"), {"uid": lab[3]})
        second_link = await g.link_verified(
            c, user_id=lab[3], issuer=b.issuer, subject="two", evidence_id=uuid4()
        )
        other = replace(b, user_id=lab[3], subject="two", link_id=second_link, project_id=lab[5])
        independent = await approve(c, other)
        if case == "cutoff":
            await c.execute(
                text(
                    "INSERT INTO auth_token_revocations(jti,user_id,valid_from) VALUES('fixture',:id,clock_timestamp())"
                ),
                {"id": n.user_id},
            )
        if case == "temporary":
            await c.execute(
                text("UPDATE users SET must_change_password=true WHERE id=:id"), {"id": n.user_id}
            )
        if case == "agent":
            await c.execute(text("UPDATE users SET is_service_account=true WHERE id=:id"), {"id": n.user_id})
        if case == "audit_fault":
            await c.execute(
                text("""CREATE FUNCTION suppress_audit() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN RETURN NULL; END $$""")
            )
            await c.execute(
                text("""CREATE TRIGGER no_audit BEFORE INSERT ON access_audit_logs
                FOR EACH ROW EXECUTE FUNCTION suppress_audit()""")
            )
    csrf = token_urlsafe(32)
    identity = replace(
        n,
        **{
            "other_admin": dict(user_id=lab[3]),
            "expired": dict(expires_at=n.authenticated_at),
            "old": dict(authenticated_at=n.authenticated_at - 301),
            "mfa": dict(mfa_verified=False),
            "same_secret": dict(session=csrf),
        }.get(case, {}),
    )
    count = 0

    async def auth(request):
        nonlocal count
        count += 1
        if case == "unavailable":
            raise OSError("not for client")
        if case == "no_identity" or (case == "recheck" and count > 1):
            return None
        return Browser(identity, csrf)

    opts = {} if case == "disabled" else {"enabled": lambda: case != "changed_policy" or count == 0}
    app = owner_app(engine=e, host="app.invalid", authenticate=auth, **opts)
    origin = "https://app.invalid"
    path = f"{API}/{grant['grant_id']}/revoke"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url=origin, follow_redirects=False
    ) as client:
        if case in ("list", "page"):
            r = await client.get(PAGE if case == "page" else API)
            assert r.status_code == 200
            assert str(independent["grant_id"]) not in r.text and str(lab[5]) not in r.text
            for hidden in [
                str(grant["provider_binding"]),
                str(b.link_id),
                str(n.user_id),
                n.session,
                b.issuer,
            ]:
                assert hidden not in r.text
            if case == "list":
                assert len(r.json()) == 1 and r.json()[0]["id"] == str(grant["grant_id"])
                assert set(r.json()[0]) == {"id", "client_id", "scope", "project_id", "expires_at"}
                assert csrf not in r.text
            else:
                assert "<blocked>" not in r.text and "&lt;blocked&gt;" in r.text
                assert (
                    csrf in r.text
                    and path in r.text
                    and "frame-ancestors 'none'" in r.headers["content-security-policy"]
                )
        else:
            body = "csrf=" + (token_urlsafe(32) if case == "csrf" else csrf)
            if case == "duplicate_csrf":
                body += "&" + body
            headers = [("content-type", "application/x-www-form-urlencoded")]
            if case != "missing_origin":
                headers.append(("origin", origin if case != "origin" else "https://other.invalid"))
            headers += dict(
                duplicate_origin=[("origin", origin)],
                bearer=[("authorization", "Bearer synthetic")],
                key=[("x-api-key", "synthetic")],
                cross_site=[("sec-fetch-site", "cross-site")],
                mixed_host=[("host", "other.invalid")],
            ).get(case, [])
            if case == "query":
                path += "?override=1"
            if case == "encoded":
                path = path.replace("revoke", "%72evoke")

            async def send():
                return await client.request(
                    "GET" if case == "wrong_method" else "POST", path, content=body, headers=headers
                )

            if case == "race":
                r, second = await asyncio.gather(send(), send())
                assert second.status_code == 303
            else:
                r = await send()
            if case in ("withdraw", "other_admin", "race"):
                assert r.status_code == 303 and r.headers["location"] == PAGE
                assert (await send()).status_code == 303
                if case == "other_admin":
                    assert str(grant["grant_id"]) not in (await client.get(API)).text
            else:
                assert r.status_code == {"disabled": 404, "audit_fault": 503, "unavailable": 503}.get(
                    case, 403
                )
            assert not r.content
        assert r.headers["cache-control"] == "no-store"
    async with e.begin() as c:
        if case == "audit_fault":
            assert await query(c, "SELECT is_called FROM assistant_audit_fault")
        else:
            assert await g.require_grant(c, other, **independent) == lab[5]
        changed = case in ("withdraw", "race")
        assert await query(
            c, "SELECT count(*) FROM assistant_oauth_grant WHERE revoke_reason='withdrawn'"
        ) == int(changed)
        assert await query(
            c,
            "SELECT count(*) FROM access_audit_logs WHERE action='assistant.revoked' AND after_value->>'reason'='withdrawn' AND actor_user_id=:id",
            id=lab[2],
        ) == int(changed)
        if changed:
            with pytest.raises(g.Denied):
                await g.require_grant(c, b, **grant)


async def test_consent_after_global_cutoff(lab):
    from app.services import assistant_consent as ac

    p, t, n = await consent_context(lab)
    async with lab[0].begin() as c:
        await c.execute(
            text(
                "INSERT INTO auth_token_revocations(jti,user_id,valid_from) VALUES('fixture',:id,clock_timestamp())"
            ),
            {"id": n.user_id},
        )
    with pytest.raises(g.Denied):
        async with lab[0].begin() as c:
            await ac.prepare(c, p, t, n)


async def oidc_fixture(lab):
    cfg, identity = uuid4(), uuid4()
    async with lab[0].begin() as c:
        await c.execute(
            TABLES["sso_configurations"]
            .insert()
            .values(
                id=cfg,
                display_name="Synthetic",
                is_active=True,
                provider_type="OIDC",
                oidc_issuer="https://issuer.invalid",
                oidc_client_id="native-app",
                link_existing_accounts_by_email=True,
            )
        )
        await c.execute(
            TABLES["federated_identities"]
            .insert()
            .values(
                id=identity,
                user_id=lab[2],
                sso_config_id=cfg,
                external_id="subject-one",
                external_email="lab0@example.invalid",
            )
        )
    return g.Federation(cfg, identity, "native-app")


async def oidc_link(c, lab, source):
    link = await g.link_verified(
        c,
        user_id=lab[2],
        issuer="https://issuer.invalid",
        subject="subject-one",
        evidence_id=uuid4(),
        source=source,
    )
    return g.Binding(
        lab[2],
        link,
        "https://issuer.invalid",
        "subject-one",
        "consumer",
        "https://mcp.invalid/mcp",
        lab[4],
        1,
    )


@pytest.mark.parametrize(
    "case",
    ["issuer", "subject", "configuration", "identity", "login_client", "owner", "inactive", "no_guard"],
)
async def test_exact_existing_federation(lab, case):
    source = await oidc_fixture(lab)
    values = dict(user_id=lab[2], issuer="https://issuer.invalid", subject="subject-one")
    values.update(
        dict(
            issuer=dict(issuer="https://issuer.invalid/"),
            subject=dict(subject="SUBJECT-ONE"),
            owner=dict(user_id=lab[3]),
        ).get(case, {})
    )
    source = replace(
        source,
        **dict(
            configuration=dict(config_id=uuid4()),
            identity=dict(identity_id=uuid4()),
            login_client=dict(login_client="other"),
        ).get(case, {}),
    )
    async with lab[0].begin() as c:
        if case == "inactive":
            await c.execute(text("UPDATE sso_configurations SET is_active=false"))
        if case == "no_guard":
            await c.execute(
                text("ALTER TABLE federated_identities DISABLE TRIGGER assistant_federation_delete")
            )
        with pytest.raises(g.Denied):
            await g.link_verified(c, **values, evidence_id=uuid4(), source=source)
        assert not await query(c, "SELECT count(*) FROM assistant_identity_link")
        assert await query(c, "SELECT count(*) FROM users") == 2
        assert await query(c, "SELECT count(*) FROM federated_identities") == 1


@pytest.mark.parametrize(
    "case",
    [
        "remove",
        "replace",
        "move",
        "subject",
        "config",
        "issuer",
        "client",
        "enforcement",
        "roles",
        "reactivate",
        "noop",
        "profile",
        "rollback",
    ],
)
async def test_federation_lifecycle(lab, case):
    source = await oidc_fixture(lab)
    async with lab[0].begin() as c:
        b = await oidc_link(c, lab, source)
        proof = await approve(c, b)
        await pending(c, b)
        independent = await bind(c, lab)
        independent = replace(independent, client_id="independent")
        other = await approve(c, independent)
    sql = {
        "remove": "DELETE FROM federated_identities",
        "replace": "UPDATE federated_identities SET id=gen_random_uuid()",
        "move": "UPDATE federated_identities SET user_id=:other",
        "subject": "UPDATE federated_identities SET external_id='subject-two'",
        "config": "DELETE FROM sso_configurations",
        "issuer": "UPDATE sso_configurations SET oidc_issuer='https://other.invalid'",
        "client": "UPDATE sso_configurations SET oidc_client_id='other'",
        "enforcement": "UPDATE sso_configurations SET enforcement_mode='SSO_REQUIRED'",
        "roles": """UPDATE sso_configurations SET role_mapping='{"group":"VIEWER"}'""",
        "reactivate": "UPDATE sso_configurations SET is_active=false",
        "noop": "UPDATE sso_configurations SET oidc_client_id=oidc_client_id",
        "profile": "UPDATE federated_identities SET external_display_name='new name'",
        "rollback": "DELETE FROM federated_identities",
    }
    async with lab[0].begin() as c:
        await c.execute(text(sql[case]), {"other": lab[3]})
        if case == "reactivate":
            await c.execute(text("UPDATE sso_configurations SET is_active=true"))
        elif case == "rollback":
            await c.rollback()
    async with lab[0].begin() as c:
        assert await g.require_grant(c, independent, **other) == lab[4]
        if case in ("noop", "profile", "rollback"):
            assert await g.require_grant(c, b, **proof) == lab[4]
            assert await query(c, "SELECT count(*) FROM assistant_consent") == 1
        else:
            with pytest.raises(g.Denied):
                await g.require_grant(c, b, **proof)
            assert not await query(c, "SELECT count(*) FROM assistant_consent")
            assert (
                await query(
                    c, "SELECT revoke_reason FROM assistant_oauth_grant WHERE id=:id", id=proof["grant_id"]
                )
                == "authority"
            )
            assert (
                await query(c, "SELECT count(*) FROM access_audit_logs WHERE action='assistant.unlinked'")
                == 1
            )


async def browser_fixture(lab, case):
    import httpx
    from app.core.assistant_link import Flow, consent_app
    from app.services.assistant_consent import Enrollment, NativeProof

    source = await oidc_fixture(lab)
    async with lab[0].begin() as c:
        now = await query(c, "SELECT floor(extract(epoch from clock_timestamp()))::bigint")
        await c.execute(
            text("CREATE TABLE lab_decisions (tx uuid PRIMARY KEY, grant_id uuid, project_id uuid NOT NULL)")
        )
        await c.execute(text("UPDATE projects SET name='A <script>test</script>' WHERE id=:p"), {"p": lab[4]})
        await c.execute(TABLES["projects"].insert().values(id=uuid4(), name="Foreign", slug="foreign"))
        if case == "admin":
            await c.execute(text("UPDATE users SET role='ADMIN' WHERE id=:u"), {"u": lab[2]})
        if case == "locked":
            await c.execute(text("UPDATE users SET locked_until=now()+interval '1 hour'"))
        if case == "archived":
            await c.execute(text("UPDATE projects SET archived_at=now() WHERE id=:p"), {"p": lab[4]})
    p = Enrollment(
        "https://issuer.invalid",
        "consumer",
        "https://app.invalid/callback",
        "https://mcp.invalid/mcp",
        1,
        case != "disabled",
    )
    n = NativeProof(lab[2], token_urlsafe(32), uuid4(), now, now + 260, case != "mfa")
    f = Flow(
        n,
        uuid4().hex,
        source,
        p.issuer,
        "subject-one",
        uuid4(),
        uuid4(),
        uuid4(),
        p.client_id,
        p.resource,
        g.READ,
        p.redirect,
        "S256",
        token_urlsafe(32),
        now + 220,
        token_urlsafe(32),
    )
    f = replace(
        f,
        **dict(
            subject=dict(subject="lab0@example.invalid"),
            issuer=dict(issuer="https://other.invalid"),
            pairwise=dict(subject="other-sub"),
            client=dict(client_id="other"),
            redirect=dict(redirect=p.redirect + "/"),
            method=dict(method="plain"),
            expired=dict(expires=now),
            resource=dict(resource=p.resource + "/"),
            scope=dict(scope="write"),
            wrong_user=dict(native=replace(n, user_id=lab[3])),
            jti=dict(native_jti="bad"),
            login_client=dict(mapping=replace(source, login_client="other")),
        ).get(case, {}),
    )
    state = {"flow": f, "offline": False, "count": 0}

    async def resolve(db, request):
        state["count"] += 1
        if case == "unavailable":
            raise OSError("fixture")
        if case == "changed" and state["count"] == 2:
            return replace(f, subject="other")
        if await query(db, "SELECT 1 FROM lab_decisions WHERE tx=:tx", tx=f.transaction):
            raise g.Denied
        return state["flow"]

    async def finish(db, tx, grant):
        await db.execute(
            text("INSERT INTO lab_decisions VALUES(:tx,:grant,:project)"),
            dict(tx=tx.transaction_id, grant=grant, project=tx.binding.project_id),
        )
        if case == "outage":
            raise OSError("fixture")
        if case == "switch_off":
            state["offline"] = True
        return case != "no_receipt"

    opts = {} if case == "offline" else {"offline": lambda: state["offline"]}
    app = consent_app(
        engine=lab[0], host="app.invalid", enrollment=lambda: p, resolve=resolve, finish=finish, **opts
    )
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://app.invalid", follow_redirects=False
    )
    return client, state


@pytest.mark.parametrize(
    "case",
    [
        "offline",
        "disabled",
        "subject",
        "issuer",
        "pairwise",
        "client",
        "redirect",
        "method",
        "expired",
        "scope",
        "resource",
        "wrong_user",
        "login_client",
        "jti",
        "locked",
        "mfa",
        "changed",
        "unavailable",
        "bearer",
        "key",
        "query",
        "wrong_host",
    ],
)
async def test_browser_admission(lab, case):
    from app.core.assistant_link import PATH

    client, state = await browser_fixture(lab, case)
    async with client:
        headers = dict(
            bearer={"authorization": "Bearer synthetic"},
            key={"x-api-key": "synthetic"},
            wrong_host={"host": "other.invalid"},
        ).get(case, {})
        r = await client.get(PATH + ("?client=x" if case == "query" else ""), headers=headers)
        assert r.status_code == dict(offline=404, disabled=404, unavailable=503).get(case, 403)
        assert not r.content and r.headers["cache-control"] == "no-store"
    async with lab[0].begin() as c:
        assert not await query(c, "SELECT count(*) FROM assistant_identity_link")
        assert await query(c, "SELECT count(*) FROM users") == 2


@pytest.mark.parametrize(
    "case",
    [
        "approve",
        "admin",
        "decline",
        "race",
        "archived",
        "unknown",
        "unchecked",
        "other_origin",
        "null_origin",
        "duplicate",
        "session",
        "nonce",
        "client_override",
        "replayed_start",
        "csrf",
        "tamper",
        "different_jti",
        "revoked_jti",
        "membership",
        "unlinked",
        "outage",
        "no_receipt",
        "switch_off",
        "swap",
        "malformed",
    ],
)
async def test_browser_project_consent(lab, case):
    import re
    from app.core.assistant_link import PATH

    client, state = await browser_fixture(lab, case)
    f = state["flow"]

    def hidden(page, key):
        return re.search(f'name="{key}" value="([A-Za-z0-9_-]{{43}})"', page.text)[1]

    async def post(body):
        return await client.post(
            PATH,
            content=body,
            headers={
                "origin": "null"
                if case == "null_origin"
                else "https://other.invalid"
                if case == "other_origin"
                else "https://app.invalid",
                "content-type": "application/x-www-form-urlencoded",
            },
        )

    async with client:
        start = await client.get(PATH)
        assert start.status_code == 200 and "Foreign" not in start.text and "<script>" not in start.text
        assert ("&lt;script&gt;" in start.text) == (case != "archived")
        assert "frame-ancestors 'none'" in start.headers["content-security-policy"]
        for secret in [
            f.native_jti,
            f.subject,
            f.nonce,
            f.native.session,
            str(f.provider),
            str(f.mapping.identity_id),
            f.challenge,
        ]:
            assert secret not in start.text
        selection = (
            "start=" + hidden(start, "start") + "&project=" + str(uuid4() if case == "unknown" else lab[4])
        )
        if case != "unchecked":
            selection += "&link=yes"
        if case == "duplicate":
            selection += "&project=" + str(lab[5])
        if case == "nonce":
            state["flow"] = replace(f, nonce=token_urlsafe(32))
        if case == "client_override":
            selection += "&client_id=other"
        if case == "malformed":
            selection += "&bad=%01"
        review = await post(selection)
        if case in (
            "archived",
            "unknown",
            "unchecked",
            "other_origin",
            "null_origin",
            "duplicate",
            "nonce",
            "client_override",
            "malformed",
        ):
            assert review.status_code == 403
            async with lab[0].begin() as c:
                assert not await query(c, "SELECT count(*) FROM assistant_identity_link")
                assert not await query(c, "SELECT count(*) FROM assistant_consent_replay")
            return
        assert review.status_code == 200 and str(lab[4]) in review.text and str(lab[5]) not in review.text
        assert "<script>" not in review.text and "30 days" in review.text
        if case == "replayed_start":
            assert (await post(selection)).status_code == 403
        body = (
            "handle="
            + hidden(review, "handle")
            + "&csrf="
            + (token_urlsafe(32) if case == "csrf" else hidden(review, "csrf"))
        )
        body += "&decision=" + ("decline" if case == "decline" else "approve")
        if case == "tamper":
            body += "&project=" + str(lab[5])
        if case == "session":
            state["flow"] = replace(f, native=replace(f.native, session=token_urlsafe(32)))
        if case == "swap":
            state["flow"] = replace(f, transaction=uuid4())
        if case == "different_jti":
            state["flow"] = replace(f, native_jti=uuid4().hex)
        async with lab[0].begin() as c:
            assert not await query(c, "SELECT count(*) FROM assistant_oauth_grant")
            if case == "revoked_jti":
                await c.execute(
                    text("INSERT INTO auth_token_revocations(jti) VALUES(:jti)"), {"jti": f.native_jti}
                )
            if case == "unlinked":
                await c.execute(text("DELETE FROM federated_identities"))
            if case == "membership":
                await c.execute(text("DELETE FROM project_members WHERE project_id=:p"), {"p": lab[4]})
        if case == "race":
            results = await asyncio.gather(post(body), post(body))
            assert sorted(r.status_code for r in results) == [200, 403]
            reply = next(r for r in results if r.status_code == 200)
        else:
            reply = await post(body)
        ok = case in ("approve", "decline", "admin", "race", "replayed_start")
        assert reply.status_code == (200 if ok else 503 if case == "outage" else 403)
        if ok:
            assert ("Access declined" if case == "decline" else "Access approved") in reply.text
            assert (await post(body)).status_code == 403
        else:
            assert not reply.content
    async with lab[0].begin() as c:
        assert await query(c, "SELECT count(*) FROM lab_decisions") == int(ok)
        allowed = ok and case != "decline"
        assert await query(c, "SELECT count(*) FROM assistant_oauth_grant") == int(allowed)
        if allowed:
            gid = await query(c, "SELECT grant_id FROM lab_decisions")
            link = await query(c, "SELECT id FROM assistant_identity_link")
            b = g.Binding(lab[2], link, f.issuer, f.subject, f.client_id, f.resource, lab[4], 1)
            args = dict(grant_id=gid, version=1, provider_binding=f.provider)
            assert await g.require_grant(c, b, **args) == lab[4]
            with pytest.raises(g.Denied):
                await g.require_grant(c, replace(b, project_id=lab[5]), **args)


async def exchange_fixture(lab, case):
    import httpx
    import re
    from hashlib import sha256
    from urllib.parse import urlsplit, parse_qs
    from app.core import assistant_exchange as x
    from app.core.assistant_link import PATH
    from app.services.assistant_consent import Enrollment

    unused, state = await browser_fixture(lab, "admin" if case == "admin" else "browser")
    await unused.aclose()
    verifier, secret = token_urlsafe(48), token_urlsafe(32)
    f = replace(state["flow"], challenge=x._challenge(verifier))
    p = Enrollment(f.issuer, f.client_id, f.redirect, f.resource, 1, True)
    reg = x.Registration(p, "https://auth.invalid", sha256(secret.encode()).digest())
    original = x.Session(f, token_urlsafe(32))
    state.update(reg=reg, current=original, active=True)

    async def active(a):
        assert type(a) is x.Authority
        assert a.binding.project_id == lab[4] and a.binding.user_id == lab[2] and a.provider == f.provider
        if state.get("flip"):
            state["offline"] = True
        return state["active"]

    async def load(db, request):
        return state["current"]

    opts = dict(engine=lab[0], registration=lambda: state["reg"], active=active)
    adapter = x.Exchange(**opts, offline=lambda: state["offline"])
    async with lab[0].begin() as c:
        with pytest.raises(g.Denied):
            await x.Exchange(**opts).begin(c, original)
        await adapter.begin(c, original)
        with pytest.raises(g.Denied):
            await adapter.begin(c, original)
    app = adapter.browser(host="app.invalid", load=load)

    def hidden(page, key):
        assert page.status_code == 200
        return re.search(f'name="{key}" value="([A-Za-z0-9_-]{{43}})"', page.text)[1]

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://app.invalid",
        headers={"origin": "https://app.invalid"},
    ) as client:
        page = await client.get(PATH)
        review = await client.post(
            PATH, data=dict(start=hidden(page, "start"), project=str(lab[4]), link="yes")
        )
        data = dict(
            handle=hidden(review, "handle"),
            csrf=hidden(review, "csrf"),
            decision="decline" if case == "decline" else "approve",
        )
        if case == "state":
            state["current"] = replace(original, state=token_urlsafe(32))
        if case == "nonce":
            state["current"] = replace(original, flow=replace(f, nonce=token_urlsafe(32)))
        if case == "issuer":
            state["reg"] = replace(reg, issuer="https://alt.invalid")
        if case == "rollback":
            async with lab[0].begin() as c:
                await c.execute(
                    text("""CREATE FUNCTION fail_commit() RETURNS trigger LANGUAGE plpgsql AS $$
                    BEGIN RAISE EXCEPTION 'abort'; END $$""")
                )
                await c.execute(
                    text("""CREATE CONSTRAINT TRIGGER lab_failure AFTER INSERT ON assistant_protocol_receipt
                    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fail_commit()""")
                )
        if case == "restore":
            async with lab[0].begin() as c:
                await g.invalidate_restored_authority(c)
        result = await client.post(PATH, data=data)
        assert not result.content and result.headers["cache-control"] == "no-store"
        if case in ("state", "nonce", "issuer", "rollback", "restore"):
            assert result.status_code == (503 if case == "rollback" else 403)
            assert "location" not in result.headers
            async with lab[0].begin() as c:
                assert not await query(c, "SELECT count(*) FROM assistant_oauth_grant")
                assert not await query(c, "SELECT count(*) FROM assistant_protocol_receipt WHERE kind='code'")
            return
        assert result.status_code == 303 and result.headers["referrer-policy"] == "no-referrer"
        url = urlsplit(result.headers["location"])
        assert url._replace(query="").geturl() == p.redirect
        params = parse_qs(url.query, strict_parsing=True, keep_blank_values=True)
        assert params.pop("state") == [original.state] and params.pop("iss") == [reg.issuer]
        replay = await client.post(PATH, data=data)
        assert replay.status_code == 403 and "location" not in replay.headers
        if case == "decline":
            assert params == dict(error=["access_denied"])
            async with lab[0].begin() as c:
                assert not await query(c, "SELECT count(*) FROM assistant_oauth_grant")
            return
        assert list(params) == ["code"] and len(params["code"]) == 1
        creds = dict(client_id=f.client_id, secret=secret, resource=f.resource, scope=f.scope)
        return (
            adapter,
            state,
            creds,
            dict(creds, code=params["code"][0], verifier=verifier, redirect=f.redirect),
        )


@pytest.mark.parametrize("case", ["state", "nonce", "issuer", "rollback", "restore", "decline"])
async def test_exchange_callback(lab, case):
    assert await exchange_fixture(lab, case) is None


@pytest.mark.parametrize(
    "case",
    [
        "client_id",
        "secret",
        "resource",
        "scope",
        "redirect",
        "code",
        "verifier",
        "mixed",
        "removed",
        "policy",
        "rotated",
        "inactive",
        "offline",
        "flip",
        "malformed",
    ],
)
async def test_exchange_exact_binding(lab, case):
    x, s, creds, good = await exchange_fixture(lab, case)
    bad = good.copy()
    reg = s["reg"]
    if case in good:
        bad[case] = token_urlsafe(32)
    elif case == "mixed":
        bad["refresh"] = token_urlsafe(32)
    elif case == "malformed":
        bad["verifier"] = "a" * 42
    elif case == "rotated":
        s["reg"] = replace(reg, client_digest=bytes(32))
    elif case in ("removed", "policy"):
        s["reg"] = replace(
            reg, enrollment=replace(reg.enrollment, enabled=case != "removed", policy_version=2)
        )
    elif case == "inactive":
        s["active"] = False
    else:
        s[case] = True
    with pytest.raises(g.Denied):
        await x.redeem(**bad)
    s.update(active=True, offline=False, reg=reg, flip=False)
    pair = await x.redeem(**good)
    assert (await x.resolve(pair.access)).binding.project_id == lab[4]


@pytest.mark.parametrize(
    "case",
    [
        "admin",
        "disconnect",
        "membership",
        "withdraw",
        "inactive",
        "replay",
        "audit",
        "tamper",
        "lock",
        "policy",
    ],
)
async def test_exchange_lineage(lab, case):
    x, s, creds, good = await exchange_fixture(lab, case)
    first = await x.redeem(**good)
    a = await x.resolve(first.access)
    for wrong in (first.refresh, good["code"], token_urlsafe(32)):
        with pytest.raises(g.Denied):
            await x.resolve(wrong)
    for key in creds:
        with pytest.raises(g.Denied):
            await x.redeem(**dict(creds, refresh=first.refresh, **{key: token_urlsafe(32)}))
    if case == "audit":
        async with lab[0].begin() as c:
            await c.execute(
                text("""CREATE FUNCTION suppress_receipt() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN RETURN NULL; END $$""")
            )
            await c.execute(
                text("""CREATE TRIGGER lab_suppress BEFORE INSERT ON access_audit_logs
                FOR EACH ROW EXECUTE FUNCTION suppress_receipt()""")
            )
        with pytest.raises(DBAPIError):
            await x.redeem(**creds, refresh=first.refresh)
        async with lab[0].begin() as c:
            assert await query(c, "SELECT is_called FROM assistant_audit_fault")
            assert await query(c, "SELECT count(*) FROM assistant_protocol_receipt WHERE kind='access'") == 1
        with pytest.raises(OSError):
            await x.resolve(first.access)
        return
    if case == "tamper":
        with pytest.raises(IntegrityError):
            async with lab[0].begin() as c:
                await c.execute(
                    text("""UPDATE assistant_protocol_receipt SET spent_at=clock_timestamp(),
                    context_digest=digest WHERE kind='refresh'""")
                )
    second = await x.redeem(**creds, refresh=first.refresh)
    assert second.access != first.access and second.refresh != first.refresh
    assert await x.resolve(second.access) == a
    with pytest.raises(g.Denied):
        await x.resolve(first.access)
    async with lab[0].begin() as c:
        assert (
            await query(
                c,
                """SELECT count(*) FROM access_audit_logs WHERE action='assistant.issued'
            AND actor_credential_kind='oauth_grant' AND actor_credential_id=:id AND project_id=:p""",
                id=a.grant,
                p=lab[4],
            )
            == 2
        )
        saved = await query(
            c, """SELECT string_agg(row_to_json(r)::text,'') FROM assistant_protocol_receipt r"""
        )
        for raw in (
            first.access,
            first.refresh,
            second.access,
            second.refresh,
            good["code"],
            good["secret"],
            good["verifier"],
            s["current"].state,
        ):
            assert raw not in saved and raw not in repr(second)
        if case == "withdraw":
            assert await g.withdraw(c, owner_id=lab[2], grant_id=a.grant)
        elif case == "membership":
            await c.execute(text("DELETE FROM project_members WHERE project_id=:p"), dict(p=lab[4]))
        elif case == "lock":
            await c.execute(text("UPDATE users SET locked_until=clock_timestamp()+interval '1 hour'"))
    if case == "disconnect":
        for _ in range(2):
            await x.disconnect(client_id=creds["client_id"], secret=creds["secret"], refresh=second.refresh)
    elif case == "replay":
        with pytest.raises(g.Denied):
            await x.redeem(**creds, refresh=first.refresh)
    elif case == "inactive":
        s["active"] = False
    elif case == "policy":
        s["reg"] = replace(s["reg"], enrollment=replace(s["reg"].enrollment, policy_version=2))
    elif case in ("admin", "tamper"):
        async with lab[0].begin() as c:
            with pytest.raises(g.Denied):
                await g.require_grant(
                    c,
                    replace(a.binding, project_id=lab[5]),
                    grant_id=a.grant,
                    version=1,
                    provider_binding=a.provider,
                )
        return
    with pytest.raises(g.Denied):
        await x.resolve(second.access)
    with pytest.raises(g.Denied):
        await x.redeem(**creds, refresh=second.refresh)


@pytest.mark.parametrize("case", ["code", "refresh"])
async def test_exchange_race(lab, case):
    from app.core.assistant_exchange import Pair

    x, s, creds, params = await exchange_fixture(lab, case)
    if case == "refresh":
        params = dict(creds, refresh=(await x.redeem(**params)).refresh)
    results = await asyncio.gather(*(x.redeem(**params) for _ in range(4)), return_exceptions=True)
    assert sum(type(r) is g.Denied for r in results) == 3
    (pair,) = [r for r in results if type(r) is Pair]
    with pytest.raises(g.Denied):
        await x.resolve(pair.access)
    with pytest.raises(g.Denied):
        await x.redeem(**creds, refresh=pair.refresh)
    async with lab[0].begin() as c:
        assert await query(c, "SELECT count(*) FROM assistant_oauth_grant WHERE revoke_reason='replay'") == 1


@pytest.mark.parametrize(
    "case",
    [
        "withdraw",
        "replace",
        "membership",
        "cascade",
        "restore",
        "race",
        "offline",
        "unavailable",
        "retry",
        "rollback",
        "guard",
        "reuse",
    ],
)
async def test_disconnect_outbox(lab, case):
    from app.services import assistant_disconnect as queue

    engine = lab[0]
    async with engine.begin() as c:
        b = await bind(c, lab)
        proof = await approve(c, b)
    provider = proof["provider_binding"]
    seen = []

    async def revoke(ref):
        assert ref == provider
        seen.append(ref)
        if case == "unavailable":
            raise OSError("lab outage")
        return case != "retry" or len(seen) > 1

    opts = dict(engine=engine, revoke=revoke, offline=lambda: False)
    assert await queue.deliver_one(**opts) is False
    assert seen == []
    if case == "rollback":
        with pytest.raises(RuntimeError):
            async with engine.begin() as c:
                assert await g.withdraw(c, owner_id=lab[2], grant_id=proof["grant_id"])
                raise RuntimeError
        assert await queue.deliver_one(**opts) is False
        async with engine.begin() as c:
            assert await g.require_grant(c, b, **proof) == lab[4]
        return
    async with engine.begin() as c:
        if case == "replace":
            await approve(c, replace(b, project_id=lab[5]))
        elif case == "membership":
            await c.execute(text("DELETE FROM project_members WHERE project_id=:p"), dict(p=lab[4]))
        elif case in ("cascade", "reuse"):
            await c.execute(text("DELETE FROM assistant_identity_link WHERE id=:i"), dict(i=b.link_id))
        elif case == "restore":
            await g.invalidate_restored_authority(c)
        else:
            assert await g.withdraw(c, owner_id=lab[2], grant_id=proof["grant_id"])
    async with engine.begin() as c:
        with pytest.raises(g.Denied):
            await g.require_grant(c, b, **proof)
    if case == "guard":
        with pytest.raises(IntegrityError):
            async with engine.begin() as c:
                await c.execute(text("UPDATE assistant_disconnect SET confirmed_at=clock_timestamp()"))
        with pytest.raises(DBAPIError):
            async with engine.begin() as c:
                await c.execute(text("DELETE FROM assistant_disconnect"))
    if case == "reuse":
        with pytest.raises(IntegrityError):
            async with engine.begin() as c:
                await approve(c, await bind(c, lab), provider=provider)
    if case == "offline":
        with pytest.raises(g.Denied):
            await queue.deliver_one(engine=engine, revoke=revoke)
        assert not seen
    if case in ("retry", "unavailable"):
        with pytest.raises(g.Denied if case == "retry" else OSError):
            await queue.deliver_one(**opts)
        assert await queue.deliver_one(**opts) is False
        async with engine.begin() as c:
            lease = await query(c, "SELECT lease_id FROM assistant_disconnect WHERE confirmed_at IS NULL")
        assert lease and seen == [provider]
        with pytest.raises(g.Denied):
            await queue._confirm(engine, provider, uuid4())
        if case == "unavailable":
            return
        # Wait for real database lease expiry, including a stale acknowledgement.
        await asyncio.sleep(30.1)
        with pytest.raises(g.Denied):
            await queue._confirm(engine, provider, lease)
    if case == "race":
        winners = await asyncio.gather(*(queue.deliver_one(**opts) for _ in range(5)))
        assert sorted(winners) == [False] * 4 + [True]
    else:
        assert await queue.deliver_one(**opts) is True
    assert await queue.deliver_one(**opts) is False
    assert seen == [provider] * (2 if case == "retry" else 1)
    async with engine.begin() as c:
        assert await query(c, "SELECT count(*) FROM assistant_disconnect WHERE confirmed_at IS NOT NULL") == 1
        assert not await query(c, "SELECT count(*) FROM assistant_disconnect WHERE lease_id IS NOT NULL")


async def native_pair(lab, assurance="mfa"):
    """Exercise existing primitives on a private schema. No login router or real user."""
    from app.core import security
    from app.services import mfa_service as mfa
    from app.services import refresh_token_service as sessions
    from sqlalchemy.ext.asyncio import AsyncSession
    import pyotp

    user = lab[2]
    password = token_urlsafe(32)
    seed = mfa.generate_totp_secret()
    async with lab[0].begin() as c:
        await c.run_sync(lambda sync: TABLES["refresh_token_records"].create(sync))
        await c.execute(
            text("""UPDATE users SET hashed_password=:password,has_local_password=true,
            mfa_enabled=true,mfa_enrolled_at=clock_timestamp() WHERE id=:uid"""),
            dict(password=security.get_password_hash(password), uid=user),
        )
        record = (
            await c.execute(
                text("""SELECT hashed_password,mfa_last_used_step FROM users
                 WHERE id=:uid FOR UPDATE"""),
                dict(uid=user),
            )
        ).one()
        assert security.verify_password(password, record.hashed_password)
        code = pyotp.TOTP(seed).now()
        step = mfa.verify_totp(seed, code, record.mfa_last_used_step)
        assert step is not None and mfa.verify_totp(seed, code, step) is None
        await c.execute(
            text("UPDATE users SET mfa_last_used_step=:step WHERE id=:uid"), dict(step=step, uid=user)
        )
    marker = sessions.CURRENT_SESSION_ID.set(None)
    try:
        async with AsyncSession(lab[0]) as db, db.begin():
            refresh = await sessions.issue_refresh_token(
                db, user, authentication_assurance=security.AuthenticationAssurance(assurance)
            )
            family = sessions.CURRENT_SESSION_ID.get()
            access = security.create_access_token(user, session_id=family)
    finally:
        sessions.CURRENT_SESSION_ID.reset(marker)
    return dict(access=access, refresh=refresh, browser_nonce=token_urlsafe(32))


@pytest.mark.parametrize(
    "case",
    [
        "valid",
        "password",
        "sso",
        "missing_sid",
        "wrong_family",
        "other_user",
        "swapped",
        "bad_nonce",
        "tampered",
        "access_logout",
        "session_logout",
        "step",
        "cutoff",
        "disabled",
        "reset",
        "rotation",
        "expired",
        "replayed",
        "unenrolled",
        "idle",
    ],
)
async def test_native_receipt(lab, case, monkeypatch):
    from app.core import assistant_native as native
    from app.core import security

    monkeypatch.setattr(security.settings, "JWT_SECRET_KEY", token_urlsafe(48))
    args = await native_pair(lab, case if case in ("password", "sso") else "mfa")
    if case == "missing_sid":
        args["access"] = security.create_access_token(lab[2])
    if case in ("other_user", "wrong_family"):
        args["access"] = security.create_access_token(
            lab[3] if case == "other_user" else lab[2],
            session_id=security.decode_token(args["access"])["sid"] if case == "other_user" else uuid4(),
        )
    if case == "swapped":
        args["access"], args["refresh"] = args["refresh"], args["access"]
    if case == "bad_nonce":
        args["browser_nonce"] = "bad"
    if case == "tampered":
        args["refresh"] = "x" + args["refresh"]
    async with lab[0].begin() as c:
        if case in (
            "password",
            "sso",
            "missing_sid",
            "wrong_family",
            "other_user",
            "swapped",
            "bad_nonce",
            "tampered",
        ):
            with pytest.raises(g.Denied):
                await native.attest(c, **args)
            return
        receipt = await native.attest(c, **args)
        assert all(s not in repr(receipt) for s in args.values())
        proof = await native.current(c, receipt)
        assert proof.user_id == lab[2] and proof.mfa_verified is True
        if case == "valid":
            return
        monkeypatch.setattr(security.settings, "SESSION_IDLE_TIMEOUT_MINUTES", 5)
        sql = {
            "idle": "UPDATE refresh_token_records SET last_used_at=clock_timestamp()-interval '2 days'",
            "access_logout": "INSERT INTO auth_token_revocations(jti) VALUES(:jti)",
            "session_logout": "UPDATE refresh_token_records SET revoked_at=clock_timestamp()",
            "step": "UPDATE users SET mfa_last_used_step=mfa_last_used_step+1",
            "cutoff": "INSERT INTO auth_token_revocations(jti,user_id,valid_from) VALUES('cut',:uid,clock_timestamp())",
            "disabled": "UPDATE users SET is_active=false",
            "reset": "UPDATE users SET must_change_password=true",
            "rotation": "UPDATE refresh_token_records SET rotated_to_id=gen_random_uuid()",
            "expired": "UPDATE refresh_token_records SET expires_at=clock_timestamp()",
            "replayed": "UPDATE refresh_token_records SET replay_detected=true",
            "unenrolled": "UPDATE users SET mfa_enabled=false",
        }[case]
        await c.execute(text(sql), dict(jti=receipt.access_jti, uid=lab[2]))
        with pytest.raises(g.Denied):
            await native.current(c, receipt)


@pytest.mark.parametrize(
    "case",
    [
        "active",
        "wrong_project",
        "wrong_grant",
        "wrong_policy",
        "wrong_consumer",
        "wrong_marker",
        "wrong_subject",
        "wrong_broker",
        "wrong_issuer",
        "wrong_resource",
        "wrong_scope",
        "expired",
        "boolean_expiry",
        "numeric_active",
        "disabled",
        "storage_outage",
        "stopped",
        "missing",
    ],
)
async def test_bound_provider_status(lab, case):
    from app.core.assistant_provider import Status, grant_status
    from app.core.assistant_exchange import Authority
    import time

    x, state, creds, good = await exchange_fixture(lab, "browser")
    pair = await x.redeem(**good)
    a = await x.resolve(pair.access)
    b = a.binding
    status = Status(
        a, b.issuer, b.subject, "broker", b.resource, a.provider.hex, b.scope, int(time.time()) + 60, True
    )
    change = {
        "wrong_project": {"authority": replace(a, binding=replace(b, project_id=lab[5]))},
        "wrong_grant": {"authority": replace(a, grant=uuid4())},
        "wrong_policy": {"authority": replace(a, binding=replace(b, policy_version=2))},
        "wrong_consumer": {"authority": replace(a, binding=replace(b, client_id="other"))},
        "wrong_marker": {"marker": uuid4().hex},
        "wrong_subject": {"subject": "other"},
        "wrong_broker": {"broker": b.client_id},
        "wrong_issuer": {"issuer": b.issuer + "/"},
        "wrong_resource": {"resource": b.resource + "/"},
        "wrong_scope": {"scope": "write"},
        "expired": {"expires": int(time.time())},
        "boolean_expiry": {"expires": True},
        "numeric_active": {"active": 1},
    }
    calls = []

    async def inspect_family(ref):
        assert type(a) is Authority and ref == a.provider
        calls.append(ref)
        if case == "storage_outage":
            raise OSError("unavailable")
        return None if case == "missing" else replace(status, **change.get(case, {}))

    opts = {} if case == "disabled" else {"offline": lambda: case == "stopped" and bool(calls)}
    x.active = grant_status(
        inspect_family=inspect_family, issuer=b.issuer, broker="broker", resource=b.resource, **opts
    )
    if case == "active":
        assert await x.resolve(pair.access) == a
        fresh = await x.redeem(**creds, refresh=pair.refresh)
        assert await x.resolve(fresh.access) == a
        assert len(calls) == 3
        return
    failure = OSError if case == "storage_outage" else g.Denied
    with pytest.raises(failure):
        await x.resolve(pair.access)
    with pytest.raises(failure):
        await x.redeem(**creds, refresh=pair.refresh)
    assert len(calls) == {"disabled": 0, "stopped": 1}.get(case, 2)


@pytest.mark.parametrize("kind", ["code", "access", "refresh"])
async def test_protocol_receipt_expiration(lab, kind):
    # The database clock is authoritative. Shorten only this fixture's TTL on insert.
    async with lab[0].begin() as c:
        await c.execute(
            text("""CREATE FUNCTION lab_clock() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN IF NEW.kind=TG_ARGV[0] THEN
                NEW.expires_at:=NEW.created_at+interval '1 second';
            END IF; RETURN NEW; END $$""")
        )
        await c.execute(
            text(f"""CREATE TRIGGER lab_deadline BEFORE INSERT ON assistant_protocol_receipt
            FOR EACH ROW EXECUTE FUNCTION lab_clock('{kind}')""")
        )
    x, state, creds, good = await exchange_fixture(lab, "browser")
    if kind != "code":
        pair = await x.redeem(**good)
    async with lab[0].begin() as c:
        await c.execute(
            text("""SELECT pg_sleep(greatest(extract(epoch FROM expires_at-clock_timestamp()),0))
                 FROM assistant_protocol_receipt WHERE kind=:kind"""),
            dict(kind=kind),
        )
        assert await query(
            c,
            "SELECT expires_at<=clock_timestamp() FROM assistant_protocol_receipt WHERE kind=:kind",
            kind=kind,
        )
    with pytest.raises(g.Denied):
        if kind == "code":
            await x.redeem(**good)
        elif kind == "access":
            await x.resolve(pair.access)
        else:
            await x.redeem(**creds, refresh=pair.refresh)
