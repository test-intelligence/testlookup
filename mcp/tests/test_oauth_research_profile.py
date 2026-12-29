"""In-process protocol tests. All opaque handles and records die with each fixture."""

import asyncio
import json
import sys
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from secrets import token_urlsafe
from time import time
from uuid import uuid4

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mcp.server.auth.middleware.auth_context import get_access_token

import research_profile as r
from tool_annotations import TOOL_HINTS

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


CFG = r.Config(
    "https://mcp.example.invalid",
    "https://issuer.example.invalid",
    "https://ui.example.invalid",
    frozenset({"lab"}),
    1,
)
ON = r.Gates(True, True, False)
HEAD = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
Q = "synthetic-private-needle"
WRITES = [name for name, hints in TOOL_HINTS.items() if not hints.read_only]


class Fixture:
    def __init__(self):
        self.a, self.b = token_urlsafe(32), token_urlsafe(32)
        self.items = {}
        self.rows = {}
        self.seen = []
        self.events = []
        self.flags = ON
        self.mode = ""
        self.enter = asyncio.Event()
        self.resume = asyncio.Event()
        now = int(time())
        for key in (self.a, self.b):
            proof = r.Proof(
                CFG.issuer,
                CFG.resource,
                "lab",
                "subject",
                uuid4(),
                uuid4(),
                uuid4(),
                uuid4(),
                1,
                1,
                "access",
                r.READ,
                True,
                now - 1,
                now - 1,
                now + 90,
            )
            self.items[self.digest(key)] = proof
            self.rows[proof.project] = (
                r.Record(proof.project, uuid4(), 3, 4),
                r.Record(proof.project, uuid4(), 1, 1, uuid4()),
            )

    def digest(self, key):
        return sha256(key.encode()).digest()

    async def lookup(self, digest):
        assert type(digest) is bytes and len(digest) == 32
        if self.mode == "outage":
            raise RuntimeError(Q)
        return self.items.get(digest)

    async def read(self, proof, name, value):
        auth = get_access_token()
        assert auth.token not in (self.a, self.b)
        assert auth.subject == str(proof.user)
        self.seen.append((proof.grant, name))
        if self.mode == "hold" and proof == self.items.get(self.digest(self.a)):
            self.enter.set()
            await self.resume.wait()
        await asyncio.sleep(0)
        rows = self.rows[proof.project]
        if self.mode == "handler":
            raise RuntimeError(Q)
        if self.mode == "mismatch":
            return rows[:1]
        if name == "search":
            return rows
        return tuple(row for row in rows if row.project(CFG.ui, False)["id"] == value)

    async def audit(self, proof, name, outcome, size):
        self.events.append((proof.grant if proof else None, name, outcome, size))
        if self.mode == "lost":
            raise OSError(Q)
        if self.mode == "after":
            self.items.clear()
        if self.mode == "shape":
            for key, item in self.items.items():
                self.items[key] = replace(item, active=1)
        return {"silent": None, "false": False, "truthy": 1}.get(self.mode, True)

    async def rpc(self, method="tools/list", params=None, key=None, headers=None, path="/mcp"):
        msg = {"jsonrpc": "2.0", "id": 1, "method": method}
        if params is not None:
            msg["params"] = params
        h = HEAD.copy()
        if key != "":
            h["Authorization"] = "Bearer " + (key or self.a)
        return await self.client.post(path, json=msg, headers=h | (headers or {}))

    async def call(self, name="search", args=None, **kw):
        return await self.rpc(
            "tools/call", {"name": name, "arguments": {"query": Q} if args is None else args}, **kw
        )


@pytest.fixture
async def f():
    obj = Fixture()
    app = r.create_profile(CFG, lookup=obj.lookup, read=obj.read, audit=obj.audit, gates=lambda: obj.flags)
    obj.app = app
    async with (
        app.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=CFG.origin, trust_env=False
        ) as client,
    ):
        obj.client = client
        yield obj
    assert get_access_token() is None


async def test_metadata_and_challenge(f):
    for path in (r.ROOT, r.META):
        res = await f.client.get(
            path, headers={"Forwarded": "host=wrong.invalid", "X-Forwarded-Host": "wrong.invalid"}
        )
        assert res.status_code == 200
        doc = res.json()
        assert doc["resource"] == CFG.resource and doc["authorization_servers"] == [CFG.issuer]
        assert doc["scopes_supported"] == [r.READ] and doc["bearer_methods_supported"] == ["header"]
        assert "wrong.invalid" not in res.text
    for method in ("initialize", "tools/list", "tools/call"):
        res = await f.rpc(method, key="")
        assert res.status_code == 401 and res.headers["cache-control"] == "no-store"
        assert (
            res.headers["www-authenticate"]
            == f'Bearer resource_metadata="{CFG.origin}{r.META}", scope="{r.READ}"'
        )


async def test_contract(f):
    init = await f.rpc(
        "initialize",
        {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "fixture", "version": "0"},
        },
    )
    assert init.status_code == 200
    caps = init.json()["result"]["capabilities"]
    assert "tools" in caps and "resources" not in caps and "prompts" not in caps
    res = await f.rpc()
    assert res.status_code == 200
    tools = res.json()["result"]["tools"]
    assert [t["name"] for t in tools] == ["search", "fetch"]
    for item, field, limit in zip(tools, ("query", "id"), (512, 80), strict=True):
        assert item["inputSchema"] == {
            "type": "object",
            "additionalProperties": False,
            "properties": {field: {"type": "string", "minLength": 1, "maxLength": limit}},
            "required": [field],
        }
        assert item["outputSchema"]["additionalProperties"] is False
        assert item["_meta"]["securitySchemes"] == [{"type": "oauth2", "scopes": [r.READ]}]
        assert item["annotations"] == {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        }
    # TM-8 added three test-management writes, each approved in the browser, and two reads, and
    # ChatGPT's research features a ``search`` and a ``fetch`` of its own. Keep the native
    # catalogue pinned while the isolated profile remains search/fetch.
    assert len(WRITES) == 23 and len(TOOL_HINTS) == 90
    assert {name: TOOL_HINTS[name].read_only for name in (
        "list_pull_requests", "get_pr_draft_status", "request_pr_drafts"
    )} == {"list_pull_requests": True, "get_pr_draft_status": True, "request_pr_drafts": False}


def success(res):
    assert res.status_code == 200 and len(res.content) <= 32768
    data = res.json()["result"]
    assert not data.get("isError", False) and len(data["content"]) == 1
    assert data["structuredContent"] == json.loads(data["content"][0]["text"])
    return data["structuredContent"]


async def test_records(f, caplog):
    result = success(await f.call())
    assert set(result) == {"results"} and len(result["results"]) == 2
    for row in result["results"]:
        assert set(row) == {"id", "title", "url"} and row["url"].startswith(CFG.ui + "/runs/")
        assert row["url"].endswith(row["id"].split(":")[1])
        detail = success(await f.call("fetch", {"id": row["id"]}))
        assert set(detail) == {"id", "title", "url", "text"} and detail == row | {"text": detail["text"]}
        denied = await f.call("fetch", {"id": row["id"]}, key=f.b)
        assert denied.json()["result"]["isError"] and row["id"] not in denied.text
    assert [event[2] for event in f.events] == ["authorized", "authorized", "denied", "authorized", "denied"]
    for secret in (Q, f.a, f.b):
        assert secret not in caplog.text + repr(f.events)


@pytest.mark.parametrize(
    "name", WRITES + ["list_pull_requests", "get_pr_draft_status", "global_search", "fetch_url", "unknown"]
)
async def test_no_legacy_calls(f, name):
    args = None
    if name in {"list_pull_requests", "get_pr_draft_status", "request_pr_drafts"}:
        # Valid native arguments (including a write-approval handle) must still
        # be refused here; an input-validation failure would not prove isolation.
        proof = f.items[f.digest(f.a)]
        args = {"project_id": str(proof.project)}
        if name != "list_pull_requests":
            args["change_request_id"] = str(uuid4())
        if name == "request_pr_drafts":
            args.update(snapshot_id=str(uuid4()), revision=1, approval_id=str(uuid4()))
    assert (await f.call(name, args)).status_code == 400
    assert not f.seen
    assert success(await f.call())["results"]


@pytest.mark.parametrize(
    "change",
    [
        {"issuer": CFG.issuer + "/"},
        {"audience": CFG.resource + "/"},
        {"audience": CFG.resource.upper()},
        {"audience": [CFG.resource]},
        {"kind": "refresh"},
        {"kind": "id"},
        {"active": 1},
        {"active": False},
        {"version": True},
        {"binding": None},
        {"project": None},
        {"grant": None},
        {"user": None},
        {"client": "other"},
        {"subject": " "},
        {"expires": 1},
        {"issued": True},
        {"not_before": 4000000000},
        {"policy_version": True},
        {"policy_version": 2},
        {"version": 2},
    ],
)
async def test_invalid_proof(f, change):
    digest = f.digest(f.a)
    f.items[digest] = replace(f.items[digest], **change)
    res = await f.call()
    assert (
        res.status_code == 401 and 'error="invalid_token"' in res.headers["WWW-Authenticate"] and not f.seen
    )


@pytest.mark.parametrize("scope", ["", r.READ + " write", "admin"])
async def test_scope(f, scope):
    digest = f.digest(f.a)
    f.items[digest] = replace(f.items[digest], scope=scope)
    res = await f.call()
    assert res.status_code == 403 and 'error="insufficient_scope"' in res.headers["WWW-Authenticate"]
    assert not f.seen


@pytest.mark.parametrize("key", ["a.b.c", "native-api-key", "x" * 43, "token token"])
async def test_no_fallback(f, key, monkeypatch):
    monkeypatch.setenv("TESTLOOKUP_API_KEY", key)
    monkeypatch.setenv("TESTLOOKUP_MCP_API_KEY_AUTH", "true")
    monkeypatch.setenv("TESTLOOKUP_TOKEN", key)
    assert (await f.call(key=key)).status_code == 401 and not f.seen


@pytest.mark.parametrize(
    "path",
    [
        "/mcp/",
        "/mcp?project_id=A",
        "/m%63p",
        "/sse",
        "/messages",
        "/health",
        "/authorize",
        "/register",
        r.META + "/",
    ],
)
async def test_no_aliases(f, path):
    assert (await f.rpc(path=path)).status_code == 404


@pytest.mark.parametrize(
    "header",
    [
        "origin",
        "cookie",
        "x-api-key",
        "x-user-id",
        "x-project-id",
        "x-forwarded-client-cert",
        "mcp-session-id",
        "x-testlookup-user",
    ],
)
async def test_mixed(f, header):
    assert (await f.rpc(headers={header: "https://wrong.invalid"})).status_code == 403
    assert (await f.client.get(r.META, headers={header: "https://wrong.invalid"})).status_code == 403


async def test_transport(f):
    assert (await f.rpc(headers={"Host": "evil.invalid"})).status_code == 421
    assert (await f.client.get(r.META, headers={"Host": "evil.invalid"})).status_code == 421
    assert (await f.client.get("/mcp")).status_code == 405
    h = list(HEAD.items()) + [("Authorization", "Bearer " + f.a)]
    assert (await f.client.post("/mcp", json={}, headers=h + h[-1:])).status_code == 401
    assert (await f.client.post("/mcp", headers=h, content=b"Z" * 16385)).status_code == 413
    assert (
        await f.client.post(
            "/mcp", headers=h, content=b'{"method":"tools/list","method":"ping","id":1,"jsonrpc":"2.0"}'
        )
    ).status_code == 400


@pytest.mark.parametrize(
    "args",
    [
        {},
        {"query": " "},
        {"query": "abc\n"},
        {"query": []},
        {"query": "x" * 513},
        {"query": "q", "project_id": "A"},
    ],
)
async def test_search_input(f, args):
    assert (await f.call(args=args)).status_code == 400 and not f.seen


@pytest.mark.parametrize(
    "rid",
    [
        "",
        "run:abc",
        "release:11111111-1111-4111-8111-111111111111",
        "https://evil.invalid",
        "test:%2f",
        "run:" + "0" * 32,
    ],
)
async def test_fetch_input(f, rid):
    assert (await f.call("fetch", {"id": rid})).status_code == 400 and not f.seen


@pytest.mark.parametrize(
    "mode", ["outage", "lost", "silent", "false", "truthy", "after", "handler", "mismatch"]
)
async def test_completion(f, mode):
    f.mode = mode
    res = await f.call("fetch", {"id": "run:" + str(uuid4())})
    assert Q not in res.text and "structuredContent" not in res.text
    if mode in ("handler", "mismatch"):
        assert res.json()["result"]["isError"]
    else:
        assert res.status_code == (401 if mode == "after" else 503)


@pytest.mark.parametrize(
    "flags", [r.Gates(), replace(ON, offline=True), replace(ON, export_enabled=False), replace(ON, enabled=1)]
)
async def test_gates(f, flags):
    f.flags = flags
    assert (await f.call()).status_code == 404 and (await f.client.get(r.META)).status_code == 404


@pytest.mark.parametrize("case", ["revoke", "substitute", "offline", "cancel"])
async def test_interleaving(f, case):
    f.mode = "hold"
    task = asyncio.create_task(f.call())
    await asyncio.wait_for(f.enter.wait(), 2)
    digest = f.digest(f.a)
    other = success(await f.call(key=f.b))
    assert len(other["results"]) == 2
    if case == "revoke":
        del f.items[digest]
    if case == "substitute":
        f.items[digest] = f.items[f.digest(f.b)]
    if case == "offline":
        f.flags = r.Gates()
    if case == "cancel":
        task.cancel()
    f.resume.set()
    if case == "cancel":
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        res = await task
        assert res.status_code in (401, 503) and "structuredContent" not in res.text
    f.flags = ON
    assert success(await f.call(key=f.b)) == other and get_access_token() is None


@pytest.mark.parametrize("case", ["foreign", "duplicate", "too_many", "negative", "bool", "broken", "url"])
async def test_reject_bad_projection(f, case):
    who = f.items[f.digest(f.a)]
    row = f.rows[who.project][0]
    extra = {
        "foreign": (row, f.rows[f.items[f.digest(f.b)].project][0]),
        "duplicate": (row, row),
        "too_many": tuple(replace(row, run=uuid4()) for _ in range(21)),
        "negative": (replace(row, passed=-1),),
        "bool": (replace(row, total=True),),
        "broken": (replace(row, passed=7),),
        "url": ({"url": "https://wrong.invalid"},),
    }
    f.rows[who.project] = extra[case]
    res = await f.call()
    assert res.json()["result"]["isError"] is True and "structuredContent" not in res.text
    assert f.events[-1][2] == "denied"
    assert str(row.run) not in res.text


async def test_after_audit_malformed(f):
    f.mode = "shape"
    res = await f.call()
    assert res.status_code == 401 and not res.content


async def test_parallel_requests(f):
    keys = [f.a, f.b] * 20
    responses = await asyncio.gather(*(f.call(key=k) for k in keys))
    for key, res in zip(keys, responses, strict=True):
        project = f.items[f.digest(key)].project
        assert success(res)["results"] == [x.project(CFG.ui, False) for x in f.rows[project]]
    assert len(f.events) == 40 and get_access_token() is None


@pytest.mark.parametrize(
    "method", ["resources/list", "prompts/list", "resources/read", "tools/unknown", "completion/complete"]
)
async def test_other_methods(f, method):
    assert (await f.rpc(method)).status_code == 400 and not f.seen


@pytest.mark.parametrize("method", ["server/discover", "tools/list", "tools/call"])
async def test_current_wire(f, method):
    version = "2026-07-28"
    headers = {"MCP-Protocol-Version": version, "Mcp-Method": method}
    params = {
        "_meta": {
            "io.modelcontextprotocol/protocolVersion": version,
            "io.modelcontextprotocol/clientCapabilities": {},
        }
    }
    if method == "tools/call":
        headers["Mcp-Name"] = "search"
        params.update(name="search", arguments={"query": Q})
    res = await f.rpc(method, params, headers=headers)
    assert res.status_code == 200 and "result" in res.json()
    if method == "tools/call":
        assert len(success(res)["results"]) == 2
    if method == "tools/list":
        assert {x["name"] for x in res.json()["result"]["tools"]} == {"search", "fetch"}
    if method == "server/discover":
        data = res.json()["result"]
        assert data["_meta"]["io.modelcontextprotocol/serverInfo"]["name"] == "TestLookup research"
        assert version in data["supportedVersions"] and "tools" in data["capabilities"]


async def test_sdk_session(f):
    import httpx2
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async with (
        httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=f.app),
            trust_env=False,
            headers={"Authorization": "Bearer " + f.a},
        ) as http,
        streamable_http_client(CFG.resource, http_client=http) as streams,
        ClientSession(streams[0], streams[1]) as session,
    ):
        await session.initialize()
        assert {t.name for t in (await session.list_tools()).tools} == {"search", "fetch"}
        out = await session.call_tool("search", {"query": Q})
        assert not out.is_error and len(out.structured_content["results"]) == 2


async def test_default_closed():
    async def unavailable(*args):
        raise AssertionError("no work while disabled")

    app = r.create_profile(CFG, lookup=unavailable, read=unavailable, audit=unavailable)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url=CFG.origin, trust_env=False
    ) as c:
        assert (await c.get(r.META)).status_code == 404
        assert (await c.post("/mcp", json={})).status_code == 404


async def test_unbound_denials_have_no_actor(f):
    assert (await f.call(key="")).status_code == 401
    assert (await f.call(key="x" * 43)).status_code == 401
    assert f.events == [(None, "protocol", "denied", 0)] * 2
    assert (await f.call("login")).status_code == 400
    assert f.events[-1] == (f.items[f.digest(f.a)].grant, "protocol", "denied", 0)
    assert not f.seen


@pytest.mark.parametrize("mode", ["silent", "lost", "false", "truthy", "after"])
async def test_egress_requires_committed_audit(f, mode):
    f.mode = mode
    res = await f.call()
    assert res.status_code == (401 if mode == "after" else 503) and not res.content
    assert len(f.events) == 1 and f.events[0][2] == "authorized"
    assert f.seen and f.events[0][3] > 0


@pytest.mark.parametrize("which", ["mcp-method", "mcp-name", "mcp-param-project-id"])
async def test_conflicting_route_headers(f, which):
    res = await f.call(headers={which: "login"})
    assert res.status_code in (400, 403) and not f.seen


@pytest.mark.parametrize(
    "field,value",
    [
        ("issuer", "http://issuer.example.invalid"),
        ("origin", "https://host.example.invalid/"),
        ("ui", "https://user@ui.example.invalid"),
        ("ui", CFG.origin),
        ("issuer", CFG.origin),
        ("policy_version", True),
        ("clients", frozenset()),
        ("clients", frozenset({"*"})),
    ],
)
async def test_invalid_config(field, value):
    with pytest.raises(ValueError):
        replace(CFG, **{field: value})


async def test_http_only():
    async def unavailable(*args):
        raise AssertionError("should not dispatch")

    app = r.create_profile(CFG, lookup=unavailable, read=unavailable, audit=unavailable)
    messages = []

    async def send(msg):
        messages.append(msg)

    await app({"type": "websocket"}, unavailable, send)
    assert messages == [{"type": "websocket.close", "code": 1008}]


async def test_reject_native_format_before_opaque_lookup(f, monkeypatch):
    monkeypatch.setenv("TESTLOOKUP_MCP_API_KEY_AUTH", "true")
    f.mode = "outage"
    key = "qai_" + token_urlsafe(32)
    monkeypatch.setenv("TESTLOOKUP_API_KEY", key)
    assert (await f.call(key=key)).status_code == 401 and not f.seen


async def test_revocation_between_search_and_fetch(f):
    row = success(await f.call())["results"][0]
    f.items.pop(f.digest(f.a))
    res = await f.call("fetch", {"id": row["id"]})
    assert res.status_code == 401 and len(f.seen) == 1
    assert success(await f.call(key=f.b))["results"][0]["id"] != row["id"]
