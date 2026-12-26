"""Separate disposable interpreters sharing a loopback lab schema, never an external issuer."""

import asyncio
import json
import os
import re
import sys
from contextlib import asynccontextmanager
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from time import time

import pytest
from app.core import assistant_access as api
from app.core import assistant_bridge as bridge
from app.core import assistant_exchange as issuer
from app.core import assistant_mtls as tls
from app.core import credential_context
from app.services.assistant_consent import Enrollment
from app.services.assistant_grants import Denied
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from test_assistant_bridge_postgres import HOST, URI, handshake, prepare, release, setup
from test_assistant_grants_postgres import lab  # noqa: F401
from tests.test_assistant_mtls import pki  # noqa: F401


async def worker():
    # Only the isolated launcher supplies the ephemeral database. No MCP access
    # or refresh handle, user password or signing key crosses the process pipe.
    url = make_url(os.environ["TL_GRANT_LAB_DSN"])
    assert os.environ["TL_GRANT_RESTORE_LAB"] == "1" and url.host == "127.0.0.1"
    assert not url.query and url.drivername == "postgresql+asyncpg"
    args = json.loads(input())
    assert re.fullmatch("grant_lab_[0-9a-f]{32}", args["schema"])
    engine = create_async_engine(
        url, connect_args={"server_settings": {"search_path": args["schema"]}}, hide_parameters=True
    )
    try:
        policy = Enrollment(**args["policy"])
        reg = issuer.Registration(policy, args["issuer"], bytes.fromhex(args["registration"]))
        proof = api.Policy(
            policy.issuer,
            policy.resource,
            frozenset({policy.client_id}),
            frozenset({URI}),
            1,
            True,
            True,
            False,
        )
        peer = tls.Workload(URI, args["pin"])
        stream = handshake(Path(args["dir"]), "good")
        trust = tls.Trust(frozenset({peer}), True, False)
        now = int(time())
        signing = bridge.Signing("worker", Ed25519PrivateKey.generate())
        key = bridge.Verification(signing.kid, signing.private.public_key(), now - 1, now + 180)

        async def active(a):
            return (
                str(a.grant) == args["grant"]
                and str(a.binding.project_id) == args["project"]
                and str(a.binding.user_id) == args["user"]
            )

        async def deadline(a):
            return now + 120 if await active(a) else None

        adapter = issuer.Exchange(
            engine=engine, registration=lambda: reg, active=active, offline=lambda: False
        )
        server = bridge.Bridge(
            exchange=adapter,
            deadline=deadline,
            policy=lambda: proof,
            trust=lambda: trust,
            keys=lambda: (key,),
            host=HOST,
            signing=lambda: signing,
        )
        print("ready", flush=True)
        for line in sys.stdin:
            command = json.loads(line)
            if command == "stop":
                break
            if command == "prepare":
                try:
                    ticket = await server.prepare(bytes.fromhex(args["index"]), peer)
                    status = 200
                except Denied:
                    status = 403
            else:
                response = await release(server, stream, ticket if command == "issue" else command["ticket"])
                status = response.status_code
                assert ("access_token" in response.text) == (status == 200)
            assert credential_context.current() is None
            print(status, flush=True)
    finally:
        await engine.dispose()


@asynccontextmanager
async def fresh(config):
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-sB",
        str(Path(__file__).resolve()),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )

    async def action(command):
        process.stdin.write(json.dumps(command).encode() + b"\n")
        await process.stdin.drain()
        result = await asyncio.wait_for(process.stdout.readline(), 25)
        assert result in {b"ready\n", b"200\n", b"401\n", b"403\n"}
        return result.strip()

    try:
        assert await action(config) == b"ready"
        yield action
    finally:
        if process.returncode is None:
            process.stdin.close()
            try:
                await asyncio.wait_for(process.wait(), 8)
            except TimeoutError:
                process.kill()
                await process.wait()
                raise
        assert process.returncode == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["handoff", "restart", "revocation", "rotation"])
async def test_worker_lifecycle(lab, pki, case):  # noqa: F811
    server, _, pair, creds, state, peer, stream, _ = await setup(lab, pki)
    authority = await server.exchange.resolve(pair.access)
    reg = state["reg"]
    config = {
        "dir": str(pki[0]),
        "pin": peer.thumbprint,
        "schema": lab[1],
        "policy": asdict(reg.enrollment),
        "issuer": reg.issuer,
        "registration": reg.client_digest.hex(),
        "user": str(lab[2]),
        "grant": str(authority.grant),
        "project": str(lab[4]),
        "index": sha256(pair.access.encode()).hexdigest(),
    }
    async with fresh(config) as child:
        assert await child("prepare") == b"200"
        if case == "handoff":
            ticket = await prepare(server, pair, peer)
            assert await child({"ticket": ticket}) == b"401"
            assert (await release(server, stream, ticket)).status_code == 200
            assert await child("issue") == b"200"
            assert await child("issue") == b"401"
        elif case == "revocation":
            await server.exchange.disconnect(
                client_id=creds["client_id"], secret=creds["secret"], refresh=pair.refresh
            )
        elif case == "rotation":
            rotated = await server.exchange.redeem(**creds, refresh=pair.refresh)
            assert await server.exchange.resolve(rotated.access) == authority
        if case in ("revocation", "rotation"):
            assert await child("issue") == b"403"
            assert await child("prepare") == b"403"
    if case == "restart":
        async with fresh(config) as restarted:
            assert await restarted("prepare") == b"200"
            assert await restarted("issue") == b"200"
            assert await restarted("issue") == b"401"
    assert credential_context.current() is None


if __name__ == "__main__":
    asyncio.run(worker())
