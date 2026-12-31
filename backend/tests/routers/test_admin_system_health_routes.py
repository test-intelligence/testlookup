"""Settings > System health: the tool links and the alert list behind it.

The page exists to send an admin from a failed check to the tool that explains
it, so two things must hold: only an instance admin reads it, and an alert
list that was not read is never shown as an empty one.
"""
from __future__ import annotations

import httpx
import pytest
from pydantic import ValidationError

from app.core.config import Settings, settings
from app.models.postgres import UserRole
from app.services import system_signals
from tests.routers.deployed_app import deployed_app
from tests.routers.router_app import auth, database, make_user

URL = "/api/v1/admin/system-health/signals"
PROMETHEUS = "http://127.0.0.1:9090"
NOT_READ = {"total": None, "firing": None, "pending": None, "alerts": []}


@pytest.fixture
async def sessions():
    async with database() as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with deployed_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def admin(sessions):
    return auth(await make_user(sessions, UserRole.ADMIN))


class _Prometheus:
    """Stands in for the operator's Prometheus and records what it was asked."""

    def __init__(self, monkeypatch):
        self.requests: list[str] = []
        self.answer = lambda request: httpx.Response(200, json=_listing([]))
        monkeypatch.setattr(system_signals, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(self._handle)))

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(str(request.url))
        return self.answer(request)

    def lists(self, alerts):
        self.answer = lambda request: httpx.Response(200, json=_listing(alerts))


@pytest.fixture
def prometheus(monkeypatch):
    """A configured Prometheus with lookups allowed; each test changes one thing from here."""
    monkeypatch.setattr(settings, "PROMETHEUS_URL", PROMETHEUS)
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", False)
    return _Prometheus(monkeypatch)


def _listing(alerts):
    return {"status": "success", "data": {"alerts": alerts}}


def _alert(name, state="firing", severity="warning", **annotations):
    return {
        "labels": {"alertname": name, "severity": severity},
        "annotations": annotations,
        "state": state,
        "activeAt": "2026-12-30T10:00:00Z",
    }


async def _alerts(client, admin):
    answer = await client.get(URL, headers=admin)
    assert answer.status_code == 200, answer.text
    return answer.json()["alerts"]


@pytest.mark.parametrize("role", [UserRole.VIEWER, UserRole.QA_ENGINEER, UserRole.QA_LEAD])
async def test_only_an_instance_admin_reads_the_signals(client, sessions, prometheus, role):
    assert (await client.get(URL, headers=auth(await make_user(sessions, role)))).status_code == 403
    assert (await client.get(URL)).status_code == 401
    # A refused caller must not make the server ask Prometheus anything.
    assert prometheus.requests == []


async def test_without_a_prometheus_address_the_list_is_not_read_rather_than_empty(client, admin, monkeypatch):
    monkeypatch.setattr(settings, "PROMETHEUS_URL", None)
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", False)

    assert await _alerts(client, admin) == {"source": "not_configured", "max_listed": 50, **NOT_READ}


async def test_offline_mode_asks_prometheus_nothing(client, admin, prometheus, monkeypatch):
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", True)

    assert await _alerts(client, admin) == {"source": "offline_mode", "max_listed": 50, **NOT_READ}
    assert prometheus.requests == []


@pytest.mark.parametrize("address", ["http://169.254.169.254", "ftp://127.0.0.1:9090"])
async def test_an_address_no_prometheus_has_is_refused_without_a_request(client, admin, prometheus, monkeypatch, address):
    monkeypatch.setattr(settings, "PROMETHEUS_URL", address)

    assert await _alerts(client, admin) == {"source": "refused", "max_listed": 50, **NOT_READ}
    assert prometheus.requests == []


async def test_prometheus_answering_with_no_alerts_is_a_real_zero(client, admin, prometheus):
    alerts = await _alerts(client, admin)

    assert alerts == {"source": "prometheus", "total": 0, "firing": 0, "pending": 0, "max_listed": 50, "alerts": []}
    assert prometheus.requests == [f"{PROMETHEUS}/api/v1/alerts"]


async def test_firing_alerts_come_first_then_the_most_severe(client, admin, prometheus):
    prometheus.lists([
        _alert("QueueSlow", state="pending", severity="critical"),
        _alert("DiskFilling", severity="warning", summary="Disk  fills\nin 4 hours"),
        _alert("ApiDown", severity="critical", description="No API pod answers", runbook_url="https://docs.example/runbooks#api-down"),
        _alert("Resolved", state="inactive"),
        {"labels": {}, "state": "firing"},
        "not an alert",
    ])

    alerts = await _alerts(client, admin)

    assert [(a["name"], a["state"], a["severity"]) for a in alerts["alerts"]] == [
        ("ApiDown", "firing", "critical"), ("DiskFilling", "firing", "warning"), ("QueueSlow", "pending", "critical"),
    ]
    assert (alerts["total"], alerts["firing"], alerts["pending"]) == (3, 2, 1)
    api_down, disk, _ = alerts["alerts"]
    # No summary: the description stands in. Whitespace runs collapse to one line.
    assert (api_down["summary"], disk["summary"]) == ("No API pod answers", "Disk fills in 4 hours")
    assert api_down["runbook_url"] == "https://docs.example/runbooks#api-down"
    assert api_down["active_at"] == "2026-12-30T10:00:00Z"


@pytest.mark.parametrize("address", [
    "javascript:alert(1)", "https://user:secret@docs.example/runbook", "//docs.example/runbook", "https://docs.example/a b", 7,
])
async def test_a_runbook_address_a_browser_must_not_open_is_left_out(client, admin, prometheus, address):
    prometheus.lists([_alert("ApiDown", runbook_url=address)])

    assert (await _alerts(client, admin))["alerts"][0]["runbook_url"] is None


async def test_a_long_list_is_cut_but_still_counted(client, admin, prometheus):
    prometheus.lists([_alert(f"Alert{i:03d}") for i in range(60)] + [_alert("Waiting", state="pending")])

    alerts = await _alerts(client, admin)

    assert (alerts["total"], alerts["firing"], alerts["pending"], len(alerts["alerts"])) == (61, 60, 1, 50)
    assert alerts["alerts"][0]["name"] == "Alert000" and alerts["max_listed"] == 50


def _raises(request):
    raise httpx.ConnectTimeout("no answer")


@pytest.mark.parametrize("answer", [
    lambda request: httpx.Response(503, json=_listing([])),
    lambda request: httpx.Response(302, headers={"location": "http://elsewhere.example/api/v1/alerts"}),
    lambda request: httpx.Response(200, text="<html>sign in</html>"),
    lambda request: httpx.Response(200, json={"status": "error", "data": {"alerts": []}}),
    lambda request: httpx.Response(200, json={"status": "success", "data": {"alerts": {"a": 1}}}),
    lambda request: httpx.Response(200, json={"status": "success"}),
    lambda request: httpx.Response(200, content=b'{"status":"success","data":{"alerts":[]}}' + b" " * system_signals.MAX_BODY_BYTES),
    _raises,
])
async def test_an_unanswered_question_is_unavailable_never_zero_alerts(client, admin, prometheus, answer):
    prometheus.answer = answer

    assert await _alerts(client, admin) == {"source": "unavailable", "max_listed": 50, **NOT_READ}


def test_the_prometheus_client_follows_no_redirect_and_takes_no_proxy_from_the_environment():
    client = system_signals._client()

    assert client.follow_redirects is False and client.trust_env is False
    assert client.timeout.connect == client.timeout.read == 4.0


async def test_each_tool_is_listed_with_its_address_or_as_not_set(client, admin, monkeypatch):
    monkeypatch.setattr(settings, "OBSERVABILITY_DASHBOARDS_URL", "https://grafana.example/d/testlookup")
    monkeypatch.setattr(settings, "OBSERVABILITY_TRACES_URL", "http://127.0.0.1:16686/search")

    answer = (await client.get(URL, headers=admin)).json()

    assert answer["tools"] == [
        {"id": "dashboards", "setting": "OBSERVABILITY_DASHBOARDS_URL", "url": "https://grafana.example/d/testlookup"},
        {"id": "alerts", "setting": "OBSERVABILITY_ALERTS_URL", "url": None},
        {"id": "logs", "setting": "OBSERVABILITY_LOGS_URL", "url": None},
        {"id": "traces", "setting": "OBSERVABILITY_TRACES_URL", "url": "http://127.0.0.1:16686/search"},
    ]
    assert answer["checked_at"].endswith("+00:00")


@pytest.mark.parametrize("name", [name for _, name in system_signals.TOOL_SETTINGS])
@pytest.mark.parametrize("value", [
    "javascript:alert(1)", "ftp://grafana.example/d", "grafana.example", "https://", "https://admin:secret@grafana.example",
    "https://grafana.example/a b",
    "https://grafana.example/" + "a" * 2048, "http://[::1",
])
def test_a_tool_address_a_browser_must_not_open_stops_the_start_up(name, value):
    with pytest.raises(ValidationError) as refused:
        Settings(**{name: value})

    assert "must be an http:// or https:// address" in str(refused.value)


def test_a_tool_address_is_trimmed_and_an_empty_one_means_not_set():
    configured = Settings(OBSERVABILITY_LOGS_URL="  https://grafana.example/explore  ", OBSERVABILITY_ALERTS_URL="   ")

    assert (configured.OBSERVABILITY_LOGS_URL, configured.OBSERVABILITY_ALERTS_URL) == ("https://grafana.example/explore", "")
