"""Authenticate GitLab MR deliveries. Only an explicit legacy key permits a plain token."""

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from typing import Literal

from starlette.datastructures import Headers

from app.models.postgres import GitLabIntegration
from app.services.change_hosts import https_base, gitlab_repository

Mode = Literal["signed", "legacy"]


def binding(row: GitLabIntegration) -> str:
    identity = ["gitlab", str(row.id), row.base_url.rstrip("/"), row.project_path]
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


def generate(mode: Mode) -> str:
    if mode == "legacy":
        return secrets.token_hex(32)
    return "whsec_" + base64.b64encode(secrets.token_bytes(32)).decode("ascii")


def _sign(secret: str, identifier: str, timestamp: str, raw: bytes) -> str:
    key = base64.b64decode(secret.removeprefix("whsec_"), validate=True)
    if len(key) != 32:
        raise ValueError("Invalid signing key.")
    payload = f"{identifier}.{timestamp}.".encode("ascii") + raw
    return "v1," + base64.b64encode(hmac.digest(key, payload, "sha256")).decode("ascii")


def _single(headers: Headers, key: str) -> str:
    values = headers.getlist(key)
    return values[0] if len(values) == 1 else ""


def verified_id(secret: str | None, headers: Headers, raw: bytes) -> str | None:
    """Authenticate exact bytes before parsing. Never downgrade on missing or bad signatures."""
    if not secret:
        return None
    if secret.startswith("whsec_"):
        identifier = _single(headers, "webhook-id")
        stamp = _single(headers, "webhook-timestamp")
        supplied = _single(headers, "webhook-signature")
        if (
            not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", identifier)
            or not re.fullmatch(r"[0-9]{1,12}", stamp)
            or abs(int(time.time()) - int(stamp)) > 300
            or not 0 < len(supplied) <= 512
            or not supplied.isascii()
        ):
            return None
        try:
            expected = _sign(secret, identifier, stamp, raw)
        except ValueError:
            return None
        return (
            identifier
            if any(hmac.compare_digest(s, expected) for s in supplied.split())
            else None
        )
    if (
        any(
            k in headers
            for k in ("webhook-id", "webhook-signature", "webhook-timestamp")
        )
        or not re.fullmatch("[0-9a-f]{64}", secret)
        or not hmac.compare_digest(
            _single(headers, "x-gitlab-token").encode(), secret.encode()
        )
    ):
        return None
    # Older installations lack an idempotency key. Exact redeliveries share a hash.
    return _single(headers, "idempotency-key")[:128] or hashlib.sha256(raw).hexdigest()


def matches(row: GitLabIntegration, payload: dict) -> bool:
    """Require the target project and canonical MR URL even with a valid secret."""
    try:
        project, attrs = payload["project"], payload["object_attributes"]
        ref, number = project["path_with_namespace"], attrs["iid"]
        return (
            type(project["id"]) is int
            and project["id"] > 0
            and type(attrs["target_project_id"]) is int
            and project["id"] == attrs["target_project_id"]
            and gitlab_repository(ref) == ref
            and not ref.isdecimal()
            and row.project_path in (ref, str(project["id"]))
            and attrs["url"]
            == f"{https_base(row.base_url)}/{ref}/-/merge_requests/{number}"
            and type(number) is int
            and 0 < number < 2**63
        )
    except ValueError, KeyError, TypeError, AttributeError:
        return False


def check_ping(row: GitLabIntegration, secret: str | None) -> bool:
    if not row.enabled or not secret:
        return False
    identifier, stamp, raw = "local", str(int(time.time())), b"{}"
    if secret.startswith("whsec_"):
        try:
            signature = _sign(secret, identifier, stamp, raw)
        except ValueError:
            return False
        headers = Headers(
            {
                "webhook-id": identifier,
                "webhook-timestamp": stamp,
                "webhook-signature": signature,
            }
        )
    else:
        headers = Headers({"x-gitlab-token": secret})
    return bool(verified_id(secret, headers, raw))
