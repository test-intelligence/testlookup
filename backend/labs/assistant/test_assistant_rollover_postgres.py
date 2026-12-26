"""Check live trust across concurrent synthetic workloads on the disposable schema."""

import asyncio
from dataclasses import replace

import pytest
from app.core import assistant_access as api
from app.core import assistant_bridge as bridge
from app.core import assistant_routes, credential_context
from app.services import assistant_audit
from app.services.assistant_grants import Denied
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_assistant_bridge_postgres import client, prepare, release, setup
from test_assistant_grants_postgres import lab  # noqa: F401
from tests.test_assistant_mtls import pki  # noqa: F401

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize(
    "case", ["key", "trust", "offline", "registry", "same_id", "expiry", "allow", "status", "timeout"]
)
async def test_read_during_audit(lab, pki, monkeypatch, case):  # noqa: F811
    server, verifier, pair, _, state, work, stream, _ = await setup(lab, pki)
    issued = await release(server, stream, await prepare(server, pair, work))
    assert issued.status_code == 200
    called = []

    async def read(scope, value):
        called.append(scope.action)
        return b'{"only":"fixture"}'

    original = assistant_audit.decision

    async def audit(db, **kwargs):
        await original(db, **kwargs)
        if kwargs["outcome"] != "authorized":
            return
        if case == "status":
            state["active"] = False
        if case == "timeout":
            state["outage"] = True
        if case == "key":
            state["keys"] = ()
        if case == "trust":
            state["trust"] = replace(state["trust"], allowed=frozenset())
        if case == "offline":
            state["offline"] = True
        if case == "registry":
            state["reg"] = replace(state["reg"], issuer="https://other.invalid")
        if case == "same_id":
            state["keys"] = (replace(state["keys"][0], public=Ed25519PrivateKey.generate().public_key()),)
        if case == "expiry":
            monkeypatch.setattr(bridge, "time", lambda: state["keys"][0].end + 1)

    monkeypatch.setattr(assistant_audit, "decision", audit)
    app = assistant_routes.research_app(
        engine=lab[0], policy=server.policy, verify=verifier.verify, search=read, fetch=read
    )
    async with client(app, stream, "api.invalid") as c:
        result = await c.get(
            api.ROOT + "search?q=synthetic",
            headers={"authorization": "Bearer " + issued.json()["access_token"]},
        )
    assert called == ["search"] and credential_context.current() is None
    assert result.status_code == {"allow": 200, "timeout": 503}.get(case, 403)
    assert ("fixture" in result.text) == (case == "allow")


@pytest.mark.parametrize("case", ["inactive", "unavailable", "deadline", "cancel", "valid"])
async def test_exchange_during_commit(lab, pki, monkeypatch, case):  # noqa: F811
    server, _, pair, _, state, work, stream, _ = await setup(lab, pki)
    ticket = await prepare(server, pair, work)
    original = bridge._audit

    async def audit(*args):
        await original(*args)
        if args[2] != "authorized":
            return
        if case == "inactive":
            state["active"] = False
        if case == "unavailable":
            state["outage"] = True
        if case == "deadline":
            state["ceiling"] = int(bridge.time()) + 5
        if case == "cancel":
            raise asyncio.CancelledError

    monkeypatch.setattr(bridge, "_audit", audit)
    if case == "cancel":
        with pytest.raises(asyncio.CancelledError):
            await release(server, stream, ticket)
    else:
        result = await release(server, stream, ticket)
        assert result.status_code == {"valid": 200, "unavailable": 503}.get(case, 403)
        assert ("access_token" in result.text) == (case == "valid")
    assert (await release(server, stream, ticket)).status_code == 401


@pytest.mark.parametrize(
    "case", ["overlap", "retire_key", "retire_leaf", "provider_lost", "provider_unavailable", "cancel"]
)
async def test_live_rollover_batch(lab, pki, case):  # noqa: F811
    server, verifier, pair, _, state, work, stream, replacement = await setup(lab, pki)
    original_key = state["keys"][0]
    sig = bridge.Signing("lab-b", Ed25519PrivateKey.generate())
    next_key = replace(original_key, kid=sig.kid, public=sig.private.public_key())
    peer = next(w for w in state["trust"].allowed if w != work)

    async def issue(w, s):
        response = await release(server, s, await prepare(server, pair, w))
        assert response.status_code == 200
        return {"authorization": "Bearer " + response.json()["access_token"]}

    old = await issue(work, stream)
    state.update(keys=(original_key, next_key), sig=sig)
    new = await issue(peer, replacement)
    entered = asyncio.Event()
    resume = asyncio.Event()
    calls = []

    async def read(scope, value):
        calls.append(scope.grant_id)
        if len(calls) == 10:
            entered.set()
        await resume.wait()
        assert credential_context.current() == ("assistant_delegated", scope.grant_id)
        return b'{"only":"fixture"}'

    app = assistant_routes.research_app(
        engine=lab[0], policy=server.policy, verify=verifier.verify, search=read, fetch=read
    )

    async def call(is_new):
        async with client(app, replacement if is_new else stream, "api.invalid") as c:
            try:
                return await c.get(api.ROOT + "search?q=synthetic", headers=new if is_new else old)
            finally:
                assert credential_context.current() is None

    tasks = [asyncio.create_task(call(i % 2)) for i in range(10)]
    try:
        await asyncio.wait_for(entered.wait(), 8)
        if case == "retire_key":
            state["keys"] = (next_key,)
        if case == "retire_leaf":
            state["trust"] = replace(state["trust"], allowed=frozenset({peer}))
        if case == "provider_lost":
            state["active"] = False
        if case == "provider_unavailable":
            state["outage"] = True
        if case == "cancel":
            for task in tasks[::2]:
                task.cancel()
        resume.set()
        results = await asyncio.gather(*tasks, return_exceptions=True)
        assert len(set(calls)) == 1 and len(calls) == 10
        for i, result in enumerate(results):
            if case == "cancel" and not i % 2:
                assert isinstance(result, asyncio.CancelledError)
                continue
            expected = 403 if not i % 2 and case in ("retire_leaf", "retire_key") else 200
            expected = {"provider_lost": 403, "provider_unavailable": 503}.get(case, expected)
            assert result.status_code == expected and ("fixture" in result.text) == (expected == 200)
        state.update(active=True, outage=False)
        assert (await call(True)).status_code == 200
    finally:
        resume.set()
        await asyncio.gather(*tasks, return_exceptions=True)


async def test_foreign_process_identity(lab, pki, monkeypatch):  # noqa: F811
    import os

    server, _, pair, _, _, work, stream, _ = await setup(lab, pki)
    ticket = await prepare(server, pair, work)
    pid = os.getpid()
    with monkeypatch.context() as m:
        m.setattr(os, "getpid", lambda: pid + 1)
        with pytest.raises(Denied):
            await prepare(server, pair, work)
        result = await release(server, stream, ticket)
        assert result.status_code == 403 and not result.content
    assert (await release(server, stream, ticket)).status_code == 200
