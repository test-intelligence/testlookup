"""Ephemeral TLS peers with ASGI requests and the disposable grant schema."""

import asyncio
import ssl
from dataclasses import replace
from hashlib import sha256
from time import time
from urllib.parse import urlencode
from uuid import uuid4

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import text

from app.core import assistant_access as api
from app.core import assistant_bridge as bridge
from app.core import assistant_mtls as tls
from app.core import assistant_routes, credential_context
from app.services.assistant_grants import Denied, READ
from test_assistant_grants_postgres import exchange_fixture, query
from tests.test_assistant_mtls import URI, HOST

pytestmark = pytest.mark.asyncio
pytest_plugins = ("test_assistant_grants_postgres", "tests.test_assistant_mtls")


def handshake(root, name):
    server = tls.context(ca=root / "ca", cert=root / "server", key=root / "server.key", server=True)
    client = tls.context(ca=root / "ca", cert=root / name, key=root / (name + ".key"), server=False)
    a, b = ssl.MemoryBIO(), ssl.MemoryBIO()
    s = server.wrap_bio(a, b, server_side=True)
    c = client.wrap_bio(b, a, server_hostname=HOST)
    for _ in range(10):
        ready = True
        for stream in (c, s):
            try:
                stream.do_handshake()
            except ssl.SSLWantReadError:
                ready = False
        if ready:
            return s
    raise AssertionError("TLS incomplete")


def client(app, stream, host=HOST):
    async def bound(scope, receive, send):
        if stream:
            scope[bridge.STREAM] = stream
        await app(scope, receive, send)

    return httpx.AsyncClient(transport=httpx.ASGITransport(app=bound), base_url="https://" + host)


async def setup(lab, pki, *, admin=True):
    x, state, creds, good = await exchange_fixture(lab, "admin" if admin else "browser")
    pair = await x.redeem(**good)
    root, pins = pki
    work = tls.Workload(URI, pins["good"])
    stream = handshake(root, "good")
    other = handshake(root, "replacement")
    now = int(time())
    sig = bridge.Signing("lab-a", Ed25519PrivateKey.generate())
    key = bridge.Verification(sig.kid, sig.private.public_key(), now - 30, now + 180)
    cfg = api.Policy(
        state["flow"].issuer,
        creds["resource"],
        frozenset({creds["client_id"]}),
        frozenset({URI}),
        1,
        True,
        True,
        False,
    )
    trust = tls.Trust(frozenset({work, tls.Workload(URI, pins["replacement"])}), True, False)
    state.update(ceiling=now + 90, keys=(key,), sig=sig, cfg=cfg, trust=trust)

    async def deadline(a):
        if state.get("outage"):
            raise OSError("provider unavailable")
        return state["ceiling"]

    opts = dict(
        exchange=x,
        deadline=deadline,
        policy=lambda: state["cfg"],
        trust=lambda: state["trust"],
        keys=lambda: state["keys"],
    )
    server = bridge.Bridge(**opts, host=HOST, signing=lambda: state["sig"])
    verifier = bridge.Boundary(**opts, host="api.invalid")
    return server, verifier, pair, creds, state, work, stream, other


async def prepare(server, pair, work):
    return await server.prepare(sha256(pair.access.encode()).digest(), work)


async def release(server, stream, ticket, case="valid"):
    fields = dict(bridge.FORM, subject_token=ticket)
    headers = {"content-type": "application/x-www-form-urlencoded"}
    path = bridge.PATH
    if case in fields:
        fields[case] = "wrong"
    if case == "extra":
        fields["project_id"] = str(uuid4())
    if case == "header":
        headers["x-forwarded-client-cert"] = "fake"
    if case == "bearer":
        headers["authorization"] = "Bearer synthetic"
    if case == "query":
        path += "?client=anything"
    body = urlencode(fields) + ("&scope=x" if case == "duplicate" else "")
    async with client(server, stream) as c:
        return await c.post(path, content=body, headers=headers)


@pytest.mark.parametrize(
    "case",
    [
        "valid",
        "raw",
        "refresh",
        "other_cert",
        "no_cert",
        "grant_type",
        "scope",
        "resource",
        "subject_token_type",
        "extra",
        "duplicate",
        "query",
        "bearer",
        "header",
        "offline",
        "export",
        "inactive",
        "provider",
        "mismatch",
        "ambiguous",
        "rotated",
        "deadline",
        "audit",
        "race",
        "stream_race",
        "short",
        "key_end",
        "pin_removed",
        "wrong_digest",
    ],
)
async def test_bridge_exchange(lab, pki, case):
    server, _, pair, creds, state, work, stream, other = await setup(lab, pki)
    if case == "wrong_digest":
        for value in (b"bad", sha256(pair.refresh.encode()).digest(), sha256(b"unused").digest()):
            with pytest.raises(Denied):
                await server.prepare(value, work)
        return
    if case == "short":
        state["ceiling"] = int(time()) + 12
    if case == "key_end":
        state["keys"] = (replace(state["keys"][0], end=int(time()) + 13),)
    ticket = await prepare(server, pair, work)
    if case == "raw":
        ticket = pair.access
    if case == "refresh":
        ticket = pair.refresh
    if case == "other_cert":
        stream = other
    if case == "no_cert":
        stream = None
    if case == "offline":
        state["offline"] = True
    if case == "export":
        state["cfg"] = replace(state["cfg"], export_enabled=False)
    if case == "inactive":
        state["active"] = False
    if case == "provider":
        state["outage"] = True
    if case == "deadline":
        state["ceiling"] = int(time())
    if case == "mismatch":
        state["sig"] = bridge.Signing("lab-a", Ed25519PrivateKey.generate())
    if case == "ambiguous":
        state["keys"] *= 2
    if case == "rotated":
        await server.exchange.redeem(**creds, refresh=pair.refresh)
    if case == "pin_removed":
        state["trust"] = replace(state["trust"], allowed=frozenset())
    if case == "audit":
        async with lab[0].begin() as db:
            await db.execute(
                text("""CREATE FUNCTION suppress_exchange() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN RETURN NULL; END $$""")
            )
            await db.execute(
                text("""CREATE TRIGGER suppress_exchange BEFORE INSERT ON access_audit_logs
               FOR EACH ROW EXECUTE FUNCTION suppress_exchange()""")
            )
    if case == "stream_race":
        # Start a slow request, prune the queue, then consume its ticket before EOF.
        body = urlencode(dict(bridge.FORM, subject_token=ticket)).encode()

        async def interrupted():
            yield body[:5]
            await prepare(server, pair, work)
            assert (await release(server, stream, ticket)).status_code == 200
            yield body[5:]

        headers = {"content-type": "application/x-www-form-urlencoded", "content-length": str(len(body))}
        async with client(server, stream) as c:
            slow = await c.post(bridge.PATH, content=interrupted(), headers=headers)
        assert slow.status_code == 401
        return
    if case == "race":
        replies = await asyncio.gather(*(release(server, stream, ticket) for _ in range(4)))
        assert sorted(r.status_code for r in replies) == [200, 401, 401, 401]
        return
    response = await release(server, stream, ticket, case)
    assert response.headers["cache-control"] == "no-store"
    if case in ("valid", "short", "key_end"):
        assert response.status_code == 200
        result = response.json()
        assert result["scope"] == READ and 0 < result["expires_in"] <= {"short": 12, "key_end": 13}.get(
            case, 60
        )
        assert "refresh_token" not in result and pair.access not in response.text
        assert (await release(server, stream, ticket)).status_code == 401
    else:
        if case in ("raw", "refresh", "no_cert"):
            assert response.status_code == 401 and "www-authenticate" in response.headers
        else:
            assert response.status_code == (503 if case in ("provider", "audit") else 403)
        assert not response.content
    async with lab[0].begin() as db:
        audit = await query(
            db,
            "SELECT string_agg(row_to_json(t)::text,'') FROM access_audit_logs t WHERE action='assistant.exchange'",
        )
        if case != "audit":
            assert audit and all(s not in audit for s in (pair.access, pair.refresh, ticket, creds["secret"]))
        else:
            assert audit is None


@pytest.mark.parametrize(
    "case",
    [
        "valid",
        "fetch",
        "raw",
        "refresh",
        "ticket",
        "bad_signature",
        "wrong_key",
        "wrong_kid",
        "issuer",
        "audience",
        "array",
        "cnf",
        "workload",
        "subject",
        "project",
        "grant",
        "policy",
        "scope",
        "added",
        "typ",
        "header",
        "boolean",
        "oversize",
        "lifetime",
        "future",
        "expired",
        "receipt",
        "new_cert",
        "no_cert",
        "withdrawn",
        "rotated",
        "offline",
        "unavailable",
        "lost_issuer",
        "key_retired",
        "key_overlap",
        "mid_rotation",
        "mid_membership",
        "mid_provider",
        "mid_policy",
        "mid_pin",
        "mid_key",
        "override",
        "parallel",
        "cancel",
    ],
)
async def test_bridge_research(lab, pki, case):
    server, verifier, pair, creds, state, work, stream, other = await setup(lab, pki)
    source = await server.exchange.resolve(pair.access)
    ticket = await prepare(server, pair, work)
    issued = await release(server, stream, ticket)
    assert issued.status_code == 200
    token = issued.json()["access_token"]
    signing = state["sig"]
    claims = jwt.decode(
        token, signing.private.public_key(), algorithms=["EdDSA"], issuer=api.BRIDGE, audience=api.API
    )
    assert claims["project_id"] == str(lab[4]) and claims["grant_id"] == str(source.grant)
    assert claims["cnf"] == {"x5t#S256": work.thumbprint} and claims["exp"] - claims["iat"] <= 60
    assert all(
        raw not in str(claims)
        for raw in (pair.access, pair.refresh, ticket, creds["secret"], source.binding.subject)
    )
    changes = {
        "issuer": {"iss": "https://auth.invalid"},
        "audience": {"aud": creds["resource"]},
        "array": {"aud": [api.API]},
        "cnf": {"x5t#S256": "wrong"},
        "workload": {"workload": "elsewhere"},
        "subject": {"sub": str(lab[3])},
        "project": {"project_id": str(lab[5])},
        "grant": {"grant_id": str(uuid4())},
        "policy": {"policy_version": 2},
        "scope": {"scope": "write"},
        "added": {"roles": ["admin"]},
        "typ": {"typ": "access"},
        "boolean": {"grant_version": True},
        "lifetime": {"exp": claims["iat"] + 61},
        "future": {"nbf": claims["iat"] + 90},
        "expired": {"exp": claims["iat"]},
        "receipt": {"receipt": "a" * 64},
    }
    if case in changes or case in ("wrong_key", "wrong_kid", "header"):
        token = jwt.encode(
            claims | changes.get(case, {}),
            Ed25519PrivateKey.generate() if case == "wrong_key" else signing.private,
            algorithm="EdDSA",
            headers={
                "kid": "other" if case == "wrong_kid" else signing.kid,
                "typ": "JWT" if case == "header" else "tl-assistant+jwt",
            },
        )
    if case == "bad_signature":
        prefix, sig = token.rsplit(".", 1)
        token = prefix + "." + ("A" if sig[0] != "A" else "B") + sig[1:]
    token = {"raw": pair.access, "refresh": pair.refresh, "ticket": ticket, "oversize": "X" * 5000}.get(
        case, token
    )
    if case == "new_cert":
        stream = other
    if case == "no_cert":
        stream = None
    if case == "withdrawn":
        await server.exchange.disconnect(
            client_id=creds["client_id"], secret=creds["secret"], refresh=pair.refresh
        )
    if case == "rotated":
        await server.exchange.redeem(**creds, refresh=pair.refresh)
    if case == "offline":
        state["offline"] = True
    if case == "unavailable":
        state["outage"] = True
    if case == "lost_issuer":
        state["active"] = False
    if case == "key_retired":
        state["keys"] = ()
    if case == "key_overlap":
        state["keys"] += (
            replace(state["keys"][0], kid="lab-b", public=Ed25519PrivateKey.generate().public_key()),
        )
    hits = []

    async def read(scope, value=None):
        assert value == (None if case == "fetch" else "synthetic")
        hits.append(scope)
        assert credential_context.current() == ("assistant_delegated", source.grant)
        assert scope.project_id == lab[4] and scope.grant_id == source.grant and scope.user_id == lab[2]
        if case == "mid_rotation":
            await server.exchange.redeem(**creds, refresh=pair.refresh)
        if case == "mid_membership":
            async with lab[0].begin() as db:
                await db.execute(text("DELETE FROM project_members WHERE project_id=:p"), dict(p=lab[4]))
        if case == "mid_provider":
            state["active"] = False
        if case == "mid_policy":
            state["cfg"] = replace(state["cfg"], enabled=False)
        if case == "mid_pin":
            state["trust"] = replace(state["trust"], allowed=frozenset())
        if case == "mid_key":
            state["keys"] = ()
        if case == "cancel":
            raise asyncio.CancelledError
        await asyncio.sleep(0)
        assert credential_context.current() == ("assistant_delegated", source.grant)
        return b'{"fixture":true}'

    app = assistant_routes.research_app(
        engine=lab[0], policy=server.policy, verify=verifier.verify, search=read, fetch=read
    )
    headers = {"authorization": "Bearer " + token}
    if case == "override":
        headers["x-project-id"] = str(lab[5])
    path = api.ROOT + ("records/run/" + str(uuid4()) if case == "fetch" else "search?q=synthetic")
    async with client(app, stream, "api.invalid") as c:
        if case == "cancel":
            with pytest.raises(asyncio.CancelledError):
                await c.get(path, headers=headers)
            assert credential_context.current() is None
            return
        if case == "parallel":
            replies = await asyncio.gather(
                *(
                    c.get(path, headers=headers if i % 2 else {"authorization": "Bearer " + pair.access})
                    for i in range(6)
                )
            )
            assert [r.status_code for r in replies] == [403, 200] * 3 and len(hits) == 3
            return
        result = await c.get(path, headers=headers)
    assert credential_context.current() is None
    if case in ("valid", "fetch", "key_overlap"):
        assert result.status_code == 200 and result.json() == {"fixture": True} and len(hits) == 1
    else:
        assert result.status_code == (503 if case == "unavailable" else 403)
        assert "fixture" not in result.text and token not in result.text
        assert len(hits) == int(case.startswith("mid_"))
