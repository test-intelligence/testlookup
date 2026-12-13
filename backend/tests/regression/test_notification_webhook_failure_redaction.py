"""Webhook failures retain diagnostics without retaining bearer URLs."""
from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

pytest.importorskip("sqlalchemy")

from app.core import http_client  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.models.postgres import NotificationChannel, NotificationEventType  # noqa: E402
from app.services import notification_routing  # noqa: E402
from app.services.notification import egress, manager, slack_service, teams_service  # noqa: E402
from app.services.notification.egress import (  # noqa: E402
    OfflineEgressBlocked,
    OutboundDeliveryError,
    safe_outbound_failure,
    sanitize_outbound_url,
)


SECRET_URL = (
    "https://operator:path-secret@custom.example.test:8443/"
    "hooks/bearer-path-secret?unknown_key=query-secret#fragment-secret"
)


def _http_error(url: str = SECRET_URL) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", url)
    response = httpx.Response(403, request=request)
    return httpx.HTTPStatusError(
        f"Forbidden while posting to {url}", request=request, response=response
    )


@pytest.mark.parametrize(
    ("url", "origin"),
    [
        (SECRET_URL, "https://custom.example.test:8443"),
        ("https://custom.example.test:443/path?secret=yes", "https://custom.example.test"),
        ("http://user:pw@[2001:db8::1]:8080/hook#secret", "http://[2001:db8::1]:8080"),
        ("https://[broken/path-secret", "[unavailable]"),
    ],
)
def test_outbound_url_sanitizer_keeps_only_the_origin(url, origin):
    assert sanitize_outbound_url(url) == origin


def test_http_failure_detail_contains_only_safe_diagnostics():
    failure = safe_outbound_failure("slack", SECRET_URL, _http_error())

    assert failure.exception_type == "HTTPStatusError"
    assert failure.status_code == 403
    assert failure.origin == "https://custom.example.test:8443"
    assert failure.detail == (
        "slack delivery failed: exception_type=HTTPStatusError status_code=403 "
        "origin=https://custom.example.test:8443"
    )
    for secret in (
        "operator",
        "path-secret",
        "bearer-path-secret",
        "query-secret",
        "fragment-secret",
    ):
        assert secret not in failure.detail


def test_trusted_offline_refusal_keeps_its_actionable_message():
    message = (
        "AI_OFFLINE_MODE=true and the slack destination 'custom.example.test' "
        "is not a loopback or private address"
    )

    failure = safe_outbound_failure("slack", SECRET_URL, OfflineEgressBlocked(message))

    assert failure.detail == message
    assert failure.origin == "https://custom.example.test:8443"


@pytest.mark.asyncio
@pytest.mark.parametrize("sender", [slack_service.send_notification, teams_service.send_notification])
async def test_webhook_sender_wraps_raw_transport_exceptions(monkeypatch, sender):
    monkeypatch.setattr(egress, "assert_delivery_allowed_async", AsyncMock())
    monkeypatch.setattr(egress, "delivery_http_client", lambda *_args, **_kwargs: object())
    monkeypatch.setattr(http_client, "bounded_request", AsyncMock(side_effect=_http_error()))

    with pytest.raises(OutboundDeliveryError) as refused:
        await sender(SECRET_URL, "title", "body", "run_failed")

    assert refused.value.__suppress_context__ is True
    assert str(refused.value) == (
        f"{sender.__module__.rsplit('.', 1)[-1].removesuffix('_service')} delivery failed: "
        "exception_type=HTTPStatusError status_code=403 "
        "origin=https://custom.example.test:8443"
    )
    assert "bearer-path-secret" not in str(refused.value)
    assert "query-secret" not in str(refused.value)


@pytest.mark.asyncio
async def test_preference_dispatch_sanitizes_replacement_sender_failures(monkeypatch, caplog):
    pref = SimpleNamespace(
        channel=NotificationChannel.SLACK,
        email_override=None,
        slack_webhook_url=SECRET_URL,
        teams_webhook_url=None,
    )
    monkeypatch.setattr(manager.webhook_secret, "unseal", lambda value: value)
    monkeypatch.setattr(
        manager.slack_service,
        "send_notification",
        AsyncMock(side_effect=_http_error()),
    )

    with caplog.at_level(logging.WARNING, logger=manager.__name__):
        status, detail = await manager._dispatch_to_channel(
            pref,
            None,
            "title",
            "body",
            NotificationEventType.RUN_FAILED,
            {},
        )

    assert status == "failed"
    assert detail == (
        "slack delivery failed: exception_type=HTTPStatusError status_code=403 "
        "origin=https://custom.example.test:8443"
    )
    assert "exception_type=HTTPStatusError" in caplog.text
    assert "origin=https://custom.example.test:8443" in caplog.text
    for secret in ("bearer-path-secret", "query-secret", "fragment-secret"):
        assert secret not in detail
        assert secret not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("channel", "channel_name"),
    [
        (NotificationChannel.SLACK, "Slack"),
        (NotificationChannel.TEAMS, "Teams"),
    ],
)
async def test_invalid_global_webhook_returns_fixed_persistable_detail(
    monkeypatch, caplog, channel, channel_name
):
    invalid = "bearer-path-secret?credential=query-secret"
    pref = SimpleNamespace(
        channel=channel,
        email_override=None,
        slack_webhook_url=None,
        teams_webhook_url=None,
    )
    global_webhooks = {
        "slack_enabled": channel == NotificationChannel.SLACK,
        "slack_webhook_url": invalid,
        "teams_enabled": channel == NotificationChannel.TEAMS,
        "teams_webhook_url": invalid,
    }
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", True)
    monkeypatch.setattr(manager.webhook_secret, "unseal", lambda value: value)
    monkeypatch.setattr(
        egress,
        "host_is_local",
        lambda _host: pytest.fail("invalid webhooks must be rejected before DNS"),
    )
    monkeypatch.setattr(
        http_client,
        "bounded_request",
        AsyncMock(side_effect=AssertionError("invalid webhook reached transport")),
    )

    with caplog.at_level(logging.WARNING, logger=manager.__name__):
        status, detail = await manager._dispatch_to_channel(
            pref,
            None,
            "title",
            "body",
            NotificationEventType.RUN_FAILED,
            {},
            global_webhooks=global_webhooks,
        )

    assert status == "failed"
    assert detail == (
        f"The deployment-wide {channel_name} webhook setting is invalid; configure "
        "an http or https URL without userinfo, whitespace, or a fragment"
    )
    assert "origin=[unavailable]" in caplog.text
    for secret in ("bearer-path-secret", "query-secret"):
        assert secret not in detail
        assert secret not in caplog.text


@pytest.mark.asyncio
async def test_team_channel_failure_returns_safe_persistable_detail(monkeypatch):
    monkeypatch.setattr(
        slack_service,
        "send_notification",
        AsyncMock(side_effect=_http_error()),
    )
    channel = notification_routing.TeamChannelInfo(
        team_name="Payments",
        channel_type="slack",
        target=SECRET_URL,
    )

    status, detail = await notification_routing.send_to_team_channel(
        channel, "title", "body", "run_failed", {}
    )

    assert status == "failed"
    assert detail == (
        "slack delivery failed: exception_type=HTTPStatusError status_code=403 "
        "origin=https://custom.example.test:8443"
    )
    assert "bearer-path-secret" not in detail
    assert "query-secret" not in detail
