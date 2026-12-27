"""Standard Webhooks and legacy GitLab tokens are mutually exclusive."""

import base64
import hmac

import pytest
from starlette.datastructures import Headers

from app.services import gitlab_webhook_auth as hooks

RAW = b'{"note": "example"}'
KEY = bytes(range(32))
SECRET = "whsec_" + base64.b64encode(KEY).decode()


def signed(stamp, raw=RAW):
    data = b"evt_1." + stamp.encode() + b"." + raw
    sig = base64.b64encode(hmac.digest(KEY, data, "sha256")).decode()
    return {
        "webhook-id": "evt_1",
        "webhook-timestamp": stamp,
        "webhook-signature": f"v1,{sig}",
    }


def test_exact_bytes_and_timestamp(monkeypatch):
    monkeypatch.setattr(hooks.time, "time", lambda: 3000)
    headers = signed("3001")
    assert hooks.verified_id(SECRET, Headers(headers), RAW) == "evt_1"
    assert not hooks.verified_id(SECRET, Headers(headers), RAW + b" ")
    for stamp in ("2699", "3301", "abc", "0" * 200):
        assert not hooks.verified_id(SECRET, Headers(signed(stamp)), RAW)
    assert not hooks.verified_id(
        SECRET, Headers(headers | {"webhook-id": "evt_2"}), RAW
    )
    dup = Headers(headers).mutablecopy()
    dup.append("webhook-signature", "v1,other")
    assert not hooks.verified_id(SECRET, dup, RAW)
    assert not hooks.verified_id("whsec_!", Headers(headers), RAW)


@pytest.mark.parametrize("secret", [None, "", "secret", "x" * 64, SECRET])
def test_no_downgrade(secret):
    assert not hooks.verified_id(secret, Headers({"x-gitlab-token": secret or ""}), RAW)


def test_plain_accepts_only_explicit_legacy():
    token = hooks.generate("legacy")
    headers = {"x-gitlab-token": token}
    assert hooks.verified_id(token, Headers(headers), RAW)
    assert not hooks.verified_id(token, Headers(headers | signed("123")), RAW)
    assert not hooks.verified_id(token, Headers({"x-gitlab-token": "other"}), RAW)
