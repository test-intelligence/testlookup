"""Verify the public transport boundary independently of the database."""

from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.routers import github_deliveries as hooks
from app.services.github_webhook_auth import signature

pytestmark = pytest.mark.asyncio


def request(parts, headers=()):
    chunks = iter(parts)

    async def receive():
        part = next(chunks)
        return {"type": "http.request", "body": part, "more_body": part is not parts[-1]}

    return Request({"type": "http", "method": "POST", "headers": list(headers)}, receive)


@pytest.fixture
def limiter(monkeypatch):
    redis = AsyncMock()
    redis.incr.return_value = 1
    monkeypatch.setattr(hooks.redis_client, "get_redis", lambda: redis)
    return redis


async def test_chunked_body_is_limited_without_relying_on_content_length(limiter, monkeypatch):
    monkeypatch.setattr(hooks, "MAX_BODY", 5)
    assert await hooks._read(request([b"  ", b"{}\n"])) == b"  {}\n"
    with pytest.raises(HTTPException) as error:
        await hooks._read(request([b"   ", b"{}\n"]))
    assert error.value.status_code == 413
    limiter.expire.assert_awaited()


@pytest.mark.parametrize("length", [b"-1", b"not a number", b"9" * 9999])
async def test_bad_content_length_is_rejected_before_reading(limiter, length):
    with pytest.raises(HTTPException) as error:
        await hooks._read(request([], [(b"content-length", length)]))
    assert error.value.status_code == 400


async def test_unauthenticated_json_is_never_parsed_or_logged(monkeypatch, limiter):
    body = b'{"title":"sensitive example text"}'
    secret = "test-only-webhook-password"
    monkeypatch.setattr(hooks.github_auth, "app_webhook_secret", AsyncMock(return_value=secret))
    monkeypatch.setattr(hooks.json, "loads", lambda *args: pytest.fail("parsed unverified body"))
    logs = []
    monkeypatch.setattr(hooks.log, "warning", lambda msg, **fields: logs.append((msg, fields)))
    valid = (b"x-hub-signature-256", signature(secret, body).encode())
    for headers in [[], [valid, valid], [(valid[0], signature(secret, body + b" ").encode())]]:
        req = request([body], [*headers, (b"x-github-event", b"pull_request")])
        with pytest.raises(HTTPException) as exc:
            await hooks.github_app_delivery(req, AsyncMock())
        assert exc.value.status_code == 401
    assert logs == [("github_delivery_refused", {"reason": "signature"})] * 3
