"""What the Integrations page says about a probe, and what a promotion says about its ticket."""
from __future__ import annotations

from contextlib import asynccontextmanager

import httpx
import pytest

from app.core.config import settings
from app.services import defect_promotion_service as promotion
from app.services import integration_probe_service as probes
from app.services.jira_client import JiraUnavailable
from tests.integration_world_fakes import Wire
from tests.session_factory_fakes import use_sessions

SPLUNK = {"splunk_enabled": True, "splunk_base_url": "https://splunk.example", "splunk_api_token": "tok"}


@pytest.fixture
def online(monkeypatch):
    async def reachable(_url, *, scope=None):
        return None

    async def allowed(_provider, _destination):
        return None

    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", False)
    monkeypatch.setattr(probes, "egress_block_reason", reachable)
    monkeypatch.setattr(probes, "_offline_refusal", allowed)


def _answers(monkeypatch, answer) -> Wire:
    def handler(_request):
        if isinstance(answer, Exception):
            raise answer
        return answer

    wire = Wire(handler)
    client = wire.client()
    monkeypatch.setattr(probes, "get_integration_http_client", lambda _scope: client)
    monkeypatch.setattr(probes, "get_http_client", lambda: client)
    return wire


@pytest.mark.parametrize(
    ("answer", "status", "auth"),
    [(httpx.Response(200), "healthy", True), (httpx.Response(401), "auth_error", False),
     (httpx.Response(403), "auth_error", False), (httpx.Response(500), "degraded", None),
     (httpx.ReadTimeout("slow"), "timeout", None), (httpx.ConnectError("no route"), "down", None)],
)
async def test_a_splunk_probe_tells_a_bad_token_from_a_bad_server(online, monkeypatch, answer, status, auth):
    wire = _answers(monkeypatch, answer)
    result = await probes.probe_splunk(SPLUNK)
    assert (result.status, result.auth_valid) == (status, auth)
    assert wire.requests[0].headers["authorization"] == "Bearer tok"


async def test_a_splunk_token_is_not_sent_offline_or_to_a_blocked_host(online, monkeypatch):
    wire = _answers(monkeypatch, httpx.Response(200))

    async def blocked(_url, *, scope=None):
        return "blocked_target"

    monkeypatch.setattr(probes, "egress_block_reason", blocked)
    refused = await probes.probe_splunk(SPLUNK)
    assert refused.status == "down" and "not allowed" in refused.message
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", True)
    assert (await probes.probe_splunk(SPLUNK)).status == "skipped"
    assert wire.requests == []


@pytest.mark.parametrize(
    ("answer", "status", "says"),
    [(httpx.Response(200, json={"ok": True, "team": "QA"}), "healthy", "QA"),
     # Slack refuses a token with HTTP 200 and ok=false.
     (httpx.Response(200, json={"ok": False, "error": "invalid_auth"}), "auth_error", "invalid_auth"),
     (httpx.Response(502, text="<html>"), "down", "")],
)
async def test_a_slack_bot_token_is_judged_by_the_answer_not_the_http_status(online, monkeypatch, answer, status, says):
    _answers(monkeypatch, answer)
    monkeypatch.setattr(settings, "SLACK_BOT_TOKEN", "bot")
    result = await probes.probe_slack({"slack_enabled": True})
    assert result.status == status and says in result.message


async def test_a_slack_webhook_is_never_posted_to_by_a_probe(online, monkeypatch):
    wire = _answers(monkeypatch, httpx.Response(200, json={"ok": True}))
    monkeypatch.setattr(settings, "SLACK_BOT_TOKEN", "")
    hook = {"slack_enabled": True, "slack_webhook_url": "https://hooks.example/x"}
    configured = await probes.probe_slack(hook)
    assert (configured.status, configured.auth_valid) == ("healthy", None)  # configured, not verified
    assert (await probes.probe_slack({"slack_enabled": True})).status == "down"
    assert (await probes.probe_slack({**hook, "slack_enabled": False})).status == "skipped"
    assert wire.requests == []


@pytest.fixture
def jira(monkeypatch):
    @asynccontextmanager
    async def session():
        yield object()

    async def saved(_db):
        return "saved config"

    calls: list[dict] = []

    async def create(**kwargs):
        calls.append(kwargs)
        return {"ticket_url": "https://jira.example/browse/QA-1"}

    use_sessions(monkeypatch, session)
    monkeypatch.setattr("app.services.defect_jira_service.resolve_jira_config", saved)
    monkeypatch.setattr("app.services.jira_client.env_jira_config", lambda: "environment config")
    monkeypatch.setattr("app.services.jira_client.create_jira_issue", create)
    return calls


async def _file():
    return await promotion._create_jira_ticket("QA", "t" * 300, "d", "HIGH", ["ui", "cart"])


async def test_a_promotion_files_with_the_saved_configuration_and_returns_the_link(jira, monkeypatch):
    ticket, url = await _file()
    assert url == ticket["ticket_url"] == "https://jira.example/browse/QA-1"
    assert jira[0]["cfg"] == "saved config" and len(jira[0]["test_name"]) == 255
    assert "HIGH" in jira[0]["recommended_action"] and "ui, cart" in jira[0]["recommended_action"]

    async def unreadable(_db):
        raise ConnectionError("db away")

    monkeypatch.setattr("app.services.defect_jira_service.resolve_jira_config", unreadable)
    await _file()
    assert jira[1]["cfg"] == "environment config"


@pytest.mark.parametrize("error", [JiraUnavailable("offline"), RuntimeError("HTTP 500")])
async def test_a_refused_ticket_is_not_reported_as_filed(jira, monkeypatch, error):
    async def refuse(**_kwargs):
        raise error

    monkeypatch.setattr("app.services.jira_client.create_jira_issue", refuse)
    assert await _file() == (None, None)
