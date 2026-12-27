"""Disposable SDK through TLS and real PostgreSQL. No public port or assistant client."""

import asyncio
import json
from contextvars import Context, ContextVar
from uuid import UUID, uuid4

import httpx
import pytest
import research_profile as profile
from app.core import assistant_access as api
from app.core import assistant_exchange, assistant_routes, credential_context
from app.services import assistant_audit
from app.services import assistant_grants as grants
from app.services.assistant_grants import Denied
from mcp.server.auth.middleware.auth_context import get_access_token
from sqlalchemy import text
from test_assistant_bridge_postgres import setup
from test_assistant_grants_postgres import TABLES, approve
from test_assistant_wire_postgres import wire

# The SDK profile is copied outside the checkout; register both shared fixtures.
pytest_plugins = ("test_assistant_grants_postgres", "tests.test_assistant_mtls")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case",
    [
        "read",
        "overlap",
        "peer_cutoff",
        "peer_cancel",
        "refresh",
        "revoked",
        "after_api",
        "after_audit",
        "rotation",
        "audit_loss",
        "wrong_project",
        "api_pin",
        "offline",
        "parallel",
        "disabled",
        "outage",
        "membership",
    ],
)
async def test_sdk_through_bridge(lab, pki, case):
    server, verifier, pair, creds, state, workload, _, _ = await setup(lab, pki)
    await exercise(lab, pki, case, server, verifier, pair, creds, state, workload)


async def exercise(lab, pki, case, server, verifier, pair, creds, state, workload, revoke=None):
    engine = lab[0]
    run = uuid4()
    cfg = profile.Config(
        creds["resource"].removesuffix("/mcp"),
        state["reg"].issuer,
        "https://ui.invalid",
        frozenset({creds["client_id"]}),
        1,
    )
    assert cfg.resource == creds["resource"]
    flags = profile.Gates(case != "disabled", True, False)
    local = ContextVar("lab_source", default=None)
    events, reads = [], []

    other_run = uuid4()
    overlap = case in {"overlap", "peer_cutoff", "peer_cancel"}
    entered, resume = asyncio.Event(), asyncio.Event()
    if overlap:
        # Seed a second viewer with a distinct grant in the same schema and registration.
        first = await server.exchange.resolve(pair.access)
        async with engine.begin() as db:
            config = await db.scalar(text("SELECT id FROM sso_configurations"))
            identity = uuid4()
            await db.execute(
                TABLES["project_members"].insert().values(user_id=lab[3], project_id=lab[5], role="VIEWER")
            )
            await db.execute(
                TABLES["federated_identities"]
                .insert()
                .values(
                    id=identity,
                    user_id=lab[3],
                    sso_config_id=config,
                    external_id="subject-two",
                    external_email="lab1@example.invalid",
                )
            )
            link = await grants.link_verified(
                db,
                user_id=lab[3],
                issuer=first.binding.issuer,
                subject="subject-two",
                evidence_id=uuid4(),
                source=grants.Federation(UUID(bytes=config.bytes), identity, "native-app"),
            )
            binding = grants.Binding(
                lab[3],
                link,
                first.binding.issuer,
                "subject-two",
                creds["client_id"],
                creds["resource"],
                lab[5],
                1,
            )
            result = await approve(db, binding)
            second = assistant_exchange.Authority(binding, result["grant_id"], result["provider_binding"])
            other = await assistant_exchange._mint(db, state["reg"], second.grant, "access")

        async def active(a):
            return a in (first, second)

        server.exchange.active = active

    async def transport(*args, **kwargs):
        # Do not inherit even a synthetic SDK principal in the loopback listener.
        return await asyncio.create_task(wire(*args, **kwargs), context=Context())

    async def lookup(digest):
        try:
            async with engine.begin() as db:
                source = await server._source(db, assistant_exchange.access_index(digest), workload)
        except Denied:
            return None
        a = source.authority
        b = a.binding
        proof = profile.Proof(
            state["reg"].issuer,
            b.resource,
            b.client_id,
            str(b.user_id),
            b.user_id,
            b.project_id,
            a.grant,
            a.provider,
            1,
            b.policy_version,
            "access",
            b.scope,
            True,
            source.issued,
            source.issued,
            source.expires,
        )
        local.set((digest, proof))
        return proof

    async def search(scope, query):
        assert query == "fixture" and local.get() is None and get_access_token() is None
        is_other = overlap and scope.user_id == lab[3]
        assert (scope.user_id, scope.project_id) == ((lab[3], lab[5]) if is_other else (lab[2], lab[4]))
        assert credential_context.current() == ("assistant_delegated", scope.grant_id)
        reads.append(scope.grant_id)
        return json.dumps(
            {
                "project": str(lab[5] if case == "wrong_project" else scope.project_id),
                "run": str(other_run if is_other else run),
            }
        ).encode()

    async def unused(scope):
        raise AssertionError

    api_app = assistant_routes.research_app(
        engine=engine, policy=server.policy, verify=verifier.verify, search=search, fetch=unused
    )

    async def disconnect():
        await server.exchange.disconnect(
            client_id=creds["client_id"], secret=creds["secret"], refresh=pair.refresh
        )

    async def read(proof, name, value):
        digest, current = local.get()
        assert current == proof and name == "search" and value == "fixture"
        assert get_access_token().token not in (pair.access, pair.refresh)
        ticket = await server.prepare(digest, workload)
        status, body = await transport(pki[0], server, exchange=True, ticket=ticket)
        assert status == 200 and pair.access.encode() not in body
        delegation = json.loads(body)["access_token"]
        code, body = await transport(
            pki[0], api_app, token=delegation, peer="replacement" if case == "api_pin" else "good"
        )
        if code != 200:
            assert code == 403 and not reads
            raise ValueError
        if case == "sdk_mid":
            await revoke()
        if case == "after_api":
            await disconnect()
        if case == "rotation":
            await server.exchange.redeem(**creds, refresh=pair.refresh)
        if case == "membership":
            async with engine.begin() as db:
                await db.execute(text("DELETE FROM project_members WHERE project_id=:pid"), {"pid": lab[4]})
        if overlap and proof.user == lab[2]:
            entered.set()
            await resume.wait()
            assert local.get() == (digest, proof) and get_access_token().subject == str(proof.user)
        row = json.loads(body)
        return (profile.Record(UUID(row["project"]), UUID(row["run"]), 1, 1),)

    async def audit(proof, name, outcome, size):
        events.append(outcome)
        if case == "audit_loss":
            return False
        scope = None
        if proof and name == "search":
            scope = api.ReadScope(
                proof.user, proof.project, proof.grant, proof.client, proof.policy_version, name
            )
        async with engine.begin() as db:
            await assistant_audit.decision(db, scope=scope, request_id=uuid4(), size=size, outcome=outcome)
        if case == "after_audit":
            await disconnect()
        return True

    sdk = profile.create_profile(cfg, lookup=lookup, read=read, audit=audit, gates=lambda: flags)

    async def request_scope(scope, receive, send):
        marker = local.set(None)
        try:
            await sdk(scope, receive, send)
        finally:
            local.reset(marker)

    async def rpc(handle):
        headers = {"Authorization": "Bearer " + handle, "Accept": "application/json, text/event-stream"}
        response = await client.post(
            "/mcp",
            headers=headers,
            json={
                "jsonrpc": "2.0",
                "method": "tools/call",
                "params": {"name": "search", "arguments": {"query": "fixture"}},
                "id": 1,
            },
        )
        assert local.get() is None and credential_context.current() is None and get_access_token() is None
        assert all(raw not in response.text for raw in (pair.access, pair.refresh, creds["secret"]))
        return response

    if case == "revoked":
        await disconnect()
    if case == "offline":
        state["offline"] = True
    if case == "outage":
        state["outage"] = True
    async with (
        sdk.lifespan_context(sdk),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=request_scope), base_url=cfg.origin, trust_env=False
        ) as client,
    ):
        if overlap:
            task = asyncio.create_task(rpc(pair.access))
            try:
                await asyncio.wait_for(entered.wait(), 5)
                peer = await rpc(other)
                assert peer.status_code == 200 and str(other_run) in peer.text and str(run) not in peer.text
                if case == "peer_cutoff":
                    await disconnect()
                if case == "peer_cancel":
                    task.cancel()
                resume.set()
                if case == "peer_cancel":
                    with pytest.raises(asyncio.CancelledError):
                        await task
                    assert "cancelled" in events
                else:
                    completed = await task
                    assert completed.status_code == (401 if case == "peer_cutoff" else 200)
                    assert (str(run) in completed.text) == (case == "overlap") and str(
                        other_run
                    ) not in completed.text
                retry = await rpc(other)
                assert str(other_run) in retry.text and str(run) not in retry.text
                assert reads == [first.grant, second.grant, second.grant]
            finally:
                resume.set()
                if not task.done():
                    task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            return
        if case == "parallel":
            results = await asyncio.gather(
                rpc(pair.refresh), rpc(pair.access), rpc(pair.access), rpc(pair.refresh)
            )
            assert [r.status_code for r in results] == [401, 200, 200, 401]
            assert [str(run) in r.text for r in results] == [False, True, True, False]
            assert len(reads) == 2 and sorted(events) == ["authorized"] * 2 + ["denied"] * 2
            return
        if case in ("sdk", "sdk_mid", "sdk_refresh"):
            outcome = await rpc(pair.access)
            if case == "sdk_mid":
                assert outcome.status_code == 401 and str(run) not in outcome.text
            else:
                assert outcome.status_code == 200 and str(run) in outcome.text
                if case == "sdk_refresh":
                    rotated = await server.exchange.redeem(**creds, refresh=pair.refresh)
                    fresh = await rpc(rotated.access)
                    assert fresh.status_code == 200 and str(run) in fresh.text
                    old = await rpc(pair.access)
                    assert old.status_code == 401 and str(run) not in old.text
                await revoke()
            blocked = await rpc(rotated.access if case == "sdk_refresh" else pair.access)
            assert blocked.status_code == 401 and str(run) not in blocked.text
            assert len(reads) == (2 if case == "sdk_refresh" else 1) and len(set(reads)) == 1
            return
        response = await rpc(pair.refresh if case == "refresh" else pair.access)
    assert response.headers["cache-control"] == "no-store"
    if case == "read":
        assert response.status_code == 200 and response.json()["result"]["structuredContent"]["results"][0][
            "id"
        ] == "run:" + str(run)
        assert len(reads) == 1 and events == ["authorized"]
    else:
        assert str(run) not in response.text and "structuredContent" not in response.text
        if case in ("wrong_project", "api_pin"):
            assert (
                response.status_code == 200 and response.json()["result"]["isError"] and events == ["denied"]
            )
        else:
            assert response.status_code == {"disabled": 404, "outage": 503, "audit_loss": 503}.get(case, 401)
        assert len(reads) == int(
            case in ("wrong_project", "after_api", "after_audit", "rotation", "membership", "audit_loss")
        )
