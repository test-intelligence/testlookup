"""Single-request TLS loopback fixture. Never register this as a product listener."""

import asyncio
import json
from urllib.parse import urlencode

import h11
import jwt
import pytest
from app.core import assistant_access as api
from app.core import assistant_bridge as bridge
from app.core import assistant_mtls as tls
from app.core import assistant_routes, security
from test_assistant_bridge_postgres import HOST, prepare, setup
from test_assistant_grants_postgres import lab  # noqa: F401
from tests.test_assistant_mtls import pki  # noqa: F401

API_HOST = "api.invalid"


async def events(conn, reader):
    while True:
        event = conn.next_event()
        if event is h11.NEED_DATA:
            conn.receive_data(await reader.read(4096))
        elif isinstance(event, h11.EndOfMessage):
            return
        else:
            assert isinstance(event, (h11.Request, h11.Response, h11.Data))
            yield event


async def wire(root, app, *, exchange=False, ticket=None, token=None, peer="good", injected=False):
    """A distinct server key, socket and HTTP/1.1 request for each leg."""
    name, host = ("server", HOST) if exchange else ("api", API_HOST)
    listener = tls.context(ca=root / "ca", cert=root / name, key=root / (name + ".key"), server=True)
    caller = tls.context(ca=root / "ca", cert=root / peer, key=root / (peer + ".key"), server=False)
    tasks = []

    async def serve(reader, writer):
        try:
            conn = h11.Connection(h11.SERVER)
            body = bytearray()
            async for event in events(conn, reader):
                if isinstance(event, h11.Request):
                    request = event
                else:
                    body.extend(event.data)
            path, _, query = request.target.partition(b"?")
            scope = {
                "type": "http",
                "asgi": {"version": "3.0"},
                "http_version": "1.1",
                "method": request.method.decode(),
                "scheme": "https",
                "path": path.decode(),
                "query_string": query,
                "raw_path": path,
                "headers": list(request.headers),
                bridge.STREAM: writer.get_extra_info("ssl_object"),
            }

            async def receive():
                return {"type": "http.request", "body": bytes(body), "more_body": False}

            async def send(message):
                if message["type"] == "http.response.start":
                    writer.write(
                        conn.send(h11.Response(status_code=message["status"], headers=message["headers"]))
                    )
                else:
                    assert message["type"] == "http.response.body" and not message.get("more_body")
                    writer.write(conn.send(h11.Data(data=message["body"])))
                    writer.write(conn.send(h11.EndOfMessage()))
                await writer.drain()

            await app(scope, receive, send)
        finally:
            writer.close()
            await writer.wait_closed()

    def accepted(reader, writer):
        tasks.append(asyncio.create_task(serve(reader, writer)))

    async with asyncio.timeout(10):
        server = await asyncio.start_server(accepted, "127.0.0.1", 0, ssl=listener, ssl_handshake_timeout=3)
        async with server:
            try:
                port = server.sockets[0].getsockname()[1]
                reader, writer = await asyncio.open_connection(
                    "127.0.0.1", port, ssl=caller, server_hostname=host
                )
                try:
                    conn = h11.Connection(h11.CLIENT)
                    headers = [("host", host), ("connection", "close")]
                    if injected:
                        headers.append(("x-forwarded-client-cert", "untrusted"))
                    if exchange:
                        method, target = "POST", bridge.PATH
                        body = urlencode(dict(bridge.FORM, subject_token=ticket)).encode()
                        headers.extend(
                            [
                                ("content-type", "application/x-www-form-urlencoded"),
                                ("content-length", str(len(body))),
                            ]
                        )
                    else:
                        method, target, body = "GET", api.ROOT + "search?q=fixture", b""
                        headers.append(("authorization", "Bearer " + token))
                    writer.write(conn.send(h11.Request(method=method, target=target, headers=headers)))
                    writer.write(conn.send(h11.Data(data=body)))
                    writer.write(conn.send(h11.EndOfMessage()))
                    await writer.drain()
                    reply = bytearray()
                    async for event in events(conn, reader):
                        if isinstance(event, h11.Response):
                            status = event.status_code
                        else:
                            reply.extend(event.data)
                    return status, bytes(reply)
                finally:
                    writer.close()
                    await writer.wait_closed()
            finally:
                server.close()
                await asyncio.gather(*tasks)
                assert len(tasks) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case",
    [
        "read",
        "other_leaf",
        "other_handoff",
        "forwarded",
        "api_header",
        "offline",
        "rotate",
        "native",
        "wrong_worker",
        "expiry",
    ],
)
async def test_tls_delegation(lab, pki, case, monkeypatch):  # noqa: F811
    server, verifier, pair, creds, state, work, _, _ = await setup(lab, pki)
    root = pki[0]
    ticket = await prepare(server, pair, work)
    if case == "wrong_worker":
        server = bridge.Bridge(
            exchange=server.exchange,
            deadline=server.deadline,
            policy=server.policy,
            trust=server.trust,
            keys=server.keys,
            host=server.host,
            signing=server.signing,
        )
    if case == "expiry":
        now = bridge.monotonic()
        monkeypatch.setattr(bridge, "monotonic", lambda: now + 11)
    status, data = await wire(
        root,
        server,
        exchange=True,
        ticket=ticket,
        peer="replacement" if case == "other_handoff" else "good",
        injected=case == "forwarded",
    )
    if case in ("other_handoff", "forwarded", "wrong_worker", "expiry"):
        assert not data and status == (401 if case in ("wrong_worker", "expiry") else 403)
        return
    assert status == 200 and pair.access.encode() not in data and pair.refresh.encode() not in data
    token = json.loads(data)["access_token"]
    if case == "native":
        for expected in ("access", "refresh", None):
            with pytest.raises(jwt.PyJWTError):
                security.decode_token(token, expected)
        return
    if case == "offline":
        state["offline"] = True
    if case == "rotate":
        await server.exchange.redeem(**creds, refresh=pair.refresh)
    reads = []

    async def search(scope, query):
        assert scope.user_id == lab[2] and scope.project_id == lab[4] and query == "fixture"
        reads.append(scope.action)
        return b'{"fixture":true}'

    async def unused(scope):
        raise AssertionError

    app = assistant_routes.research_app(
        engine=lab[0], policy=server.policy, verify=verifier.verify, search=search, fetch=unused
    )
    status, data = await wire(
        root,
        app,
        token=token,
        peer="replacement" if case == "other_leaf" else "good",
        injected=case == "api_header",
    )
    if case == "read":
        assert status == 200 and json.loads(data) == {"fixture": True} and reads == ["search"]
    else:
        assert status == 403 and b"fixture" not in data and not reads
