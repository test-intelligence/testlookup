"""What Integration Health says about each service it asks (``integration_probe_service``).

A lead decides from one card whether to change a token, call the network team or do nothing, so "the token was refused",
"the server is broken", "nobody answered" and "we did not ask" must stay four different answers. Splunk, Slack and the
stored rows are in ``test_integration_probe_and_ticket_outcomes.py`` and ``tests/test_integration_health_scope.py``.
"""
from __future__ import annotations

import socket
import uuid
from types import SimpleNamespace

import aiosmtplib
import httpx
import pytest

from app.core.config import settings
from app.services import integration_probe_service as probes
from app.services.github_target import GitHubTarget, GitHubTargetResolution
from app.services.gitlab_integration_service import GitLabTargetResolution
from app.services.notification import email_service
from tests.integration_world_fakes import Wire

JIRA = {"jira_enabled": True, "jira_domain": "acme.example", "jira_email": "qa@acme.example", "jira_api_token": "word"}
GITHUB = {"github_token": "word"}
OPENSHIFT = {"ocp_enabled": True, "ocp_api_url": "https://ocp.example:6443", "ocp_sa_token": "word", "ocp_default_namespace": "qa"}
TIMED_OUT = httpx.ReadTimeout("slow")
NO_ROUTE = httpx.ConnectError("no route")


@pytest.fixture
def online(monkeypatch):
    """Requests are allowed. ``answers(x)`` makes every service answer ``x`` and returns what it was sent."""

    async def allowed(*_args, **_kwargs):
        return None

    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", False)
    monkeypatch.setattr(probes, "egress_block_reason", allowed)
    monkeypatch.setattr(probes, "_offline_refusal", allowed)

    def answers(answer) -> Wire:
        def handler(_request):
            if isinstance(answer, Exception):
                raise answer
            return answer

        wire = Wire(handler)
        client = wire.client()
        monkeypatch.setattr(probes, "get_integration_http_client", lambda _scope: client)
        monkeypatch.setattr(probes, "get_http_client", lambda: client)
        return wire

    return answers


def blocked(monkeypatch) -> None:
    async def refuse(_url, *, scope=None):
        return "blocked_target"

    monkeypatch.setattr(probes, "egress_block_reason", refuse)


# -- Jira, GitHub, OpenShift --------------------------------------------------------


@pytest.mark.parametrize(("answer", "status", "auth_valid"), [
    (httpx.Response(200, json={"serverTitle": "Acme Jira", "rate": {"remaining": 4999}}), "healthy", True),
    (httpx.Response(401), "auth_error", False),
    (httpx.Response(403), "auth_error", False),
    (httpx.Response(404), "degraded", None),
    (httpx.Response(500), "degraded", None),
    (NO_ROUTE, "down", None),
], ids=["answers", "401", "403", "404", "500", "no route"])
@pytest.mark.parametrize(("probe", "config", "asked", "says"), [
    (probes.probe_jira, JIRA, "https://acme.example/rest/api/3/serverInfo", "Server: Acme Jira"),
    (probes.probe_github, GITHUB, "https://api.github.com/rate_limit", "Rate limit remaining: 4999"),
    (probes.probe_ocp, OPENSHIFT, "https://ocp.example:6443/api/v1/namespaces/qa", "Namespace accessible"),
], ids=["jira", "github", "openshift"])
async def test_a_refused_token_a_broken_server_and_silence_are_three_answers(online, probe, config, asked, says, answer, status, auth_valid):
    wire = online(answer)
    result = await probe(config)
    assert (result.status, result.auth_valid) == (status, auth_valid)
    assert str(wire.requests[0].url) == asked and "word" not in result.message
    if status == "healthy":
        assert result.message == says and result.payload_valid is True


async def test_a_jira_that_does_not_answer_in_time_is_not_reported_as_down(online):
    online(TIMED_OUT)
    result = await probes.probe_jira(JIRA)
    assert (result.status, result.message) == ("timeout", "Connection timed out")


async def test_an_openshift_token_is_not_sent_to_a_host_that_is_not_allowed(online, monkeypatch):
    wire = online(httpx.Response(200))
    blocked(monkeypatch)
    result = await probes.probe_ocp(OPENSHIFT)
    assert (result.status, result.message) == ("down", "Target host is not allowed (blocked_target)")
    assert wire.requests == []


# -- Prometheus ----------------------------------------------------------------------


PROMETHEUS = {"prometheus_enabled": True, "prometheus_base_url": "https://prom.example/", "prometheus_bearer_token": "word"}


@pytest.mark.parametrize(("answer", "status", "says"), [
    (httpx.Response(403), "auth_error", "HTTP 403"), (httpx.Response(503), "degraded", "HTTP 503"),
    (TIMED_OUT, "timeout", "Timed out"), (httpx.ConnectError("prom.example refused word"), "down", "ConnectError"),
], ids=["403", "503", "timeout", "no route"])
async def test_a_prometheus_that_does_not_help_says_how_without_the_error_text(online, answer, status, says):
    wire = online(answer)
    result = await probes.probe_prometheus(PROMETHEUS)
    assert (result.status, result.message) == (status, says)
    assert str(wire.requests[0].url) == "https://prom.example/api/v1/status/buildinfo"


async def test_a_prometheus_without_a_token_is_asked_without_one(online):
    wire = online(httpx.Response(200))
    assert (await probes.probe_prometheus({**PROMETHEUS, "prometheus_bearer_token": None})).status == "healthy"
    assert "authorization" not in wire.requests[0].headers
    await probes.probe_prometheus(PROMETHEUS)
    assert wire.requests[1].headers["authorization"] == "Bearer word"


@pytest.mark.parametrize("changed", [{"prometheus_enabled": False}, {"prometheus_enabled": None}, {"prometheus_base_url": " "}])
async def test_a_prometheus_that_is_switched_off_or_not_allowed_is_not_asked(online, monkeypatch, changed):
    wire = online(httpx.Response(200))
    assert (await probes.probe_prometheus({**PROMETHEUS, **changed})).status == "skipped"
    blocked(monkeypatch)
    refused = await probes.probe_prometheus(PROMETHEUS)
    assert (refused.status, refused.message, wire.requests) == ("down", "Target host is not allowed (blocked_target)", [])


# -- Mail ------------------------------------------------------------------------------


@pytest.fixture
def relay(monkeypatch, online):
    """A mail relay that records what the probe did. ``fails`` names the step that raises, and with what."""
    seen = SimpleNamespace(config={"enabled": True, "host": "mail.example", "port": 587, "tls": False}, options={}, steps=[],
                           fails={})

    class Smtp:
        def __init__(self, **options) -> None:
            seen.options = options

        def step(self, name, *args):
            seen.steps.append((name, *args))
            if name in seen.fails:
                raise seen.fails[name]

        async def connect(self):
            self.step("connect")

        async def login(self, user, word):
            self.step("login", user, word)

        async def quit(self):
            self.step("quit")

    async def saved():
        if isinstance(seen.config, Exception):
            raise seen.config
        return seen.config

    monkeypatch.setattr(email_service, "_get_smtp_cfg", saved)
    monkeypatch.setattr(aiosmtplib, "SMTP", Smtp)
    monkeypatch.setattr(settings, "SMTP_PORT", 2525)
    return seen


@pytest.mark.parametrize("saved", [{}, {"user": "bot"}, {"password": "word"}], ids=["none", "no password", "no user"])
async def test_a_relay_without_a_login_is_healthy_and_no_password_was_checked(relay, saved):
    relay.config.update(saved)
    result = await probes.probe_smtp()
    assert (result.status, result.auth_valid) == ("healthy", None)
    assert relay.steps == [("connect",), ("quit",)]


async def test_a_relay_with_a_login_is_healthy_only_after_it_accepted_it(relay):
    relay.config.update(user="bot", password="word")
    assert ((await probes.probe_smtp()).auth_valid, relay.steps) == (True, [("connect",), ("login", "bot", "word"), ("quit",)])

    relay.fails["login"] = aiosmtplib.SMTPAuthenticationError(535, "5.7.8 Authentication failed for bot")
    refused = await probes.probe_smtp()
    assert (refused.status, refused.auth_valid) == ("auth_error", False)
    assert refused.message == "The host refused the user name or password."


@pytest.mark.parametrize(("error", "says"), [
    (ConnectionRefusedError(111, "Connection refused"), "the connection was refused"),
    (aiosmtplib.SMTPConnectTimeoutError("Timed out connecting to mail.example"), "no answer within the time limit"),
    (aiosmtplib.SMTPServerDisconnected("bye"), "The server log has the details"),
])
async def test_a_relay_that_cannot_be_reached_is_down_and_its_password_is_not_blamed(relay, error, says):
    relay.config.update(user="bot", password="word")
    relay.fails["connect"] = error
    result = await probes.probe_smtp()
    assert (result.status, result.auth_valid) == ("down", None) and says in result.message
    assert relay.steps == [("connect",)]


@pytest.mark.parametrize(("saved", "port", "tls", "upgrade"), [
    ({"port": 587, "tls": False}, 587, False, True), ({"port": "465", "tls": True}, 465, True, False), ({}, 2525, True, False)])
async def test_the_probe_connects_the_way_the_sender_does(relay, saved, port, tls, upgrade):
    relay.config = {"enabled": True, "host": "mail.example", **saved}
    await probes.probe_smtp()
    options = relay.options
    assert (options["hostname"], options["port"], options["use_tls"], options["start_tls"]) == ("mail.example", port, tls, upgrade)
    assert options["tls_context"] is email_service.smtp_tls_options()["tls_context"], "the deployment's own certificates"


async def test_a_relay_that_must_not_be_asked_is_not_connected_to(relay, monkeypatch):
    relay.config = {"enabled": False, "host": "mail.example"}
    assert (await probes.probe_smtp()).status == "skipped"

    async def refuse(provider, host):
        return probes.ProbeResult(provider.lower(), "skipped", message=f"offline: {host}")

    monkeypatch.setattr(probes, "_offline_refusal", refuse)
    relay.config = {"enabled": True, "host": "mail.example"}
    assert (await probes.probe_smtp()).message == "offline: mail.example"
    relay.config = RuntimeError("password=word cannot be decrypted")
    unreadable = await probes.probe_smtp()
    assert (unreadable.status, unreadable.message) == ("down", "SMTP configuration unavailable: RuntimeError")
    assert relay.steps == []


# -- The local services ------------------------------------------------------------------


@pytest.mark.parametrize(("answer", "status", "says"), [
    (httpx.Response(200, json={"models": [{"name": f"m{n}"} for n in range(7)]}), "healthy", "Models: m0, m1, m2, m3, m4"),
    (httpx.Response(200, json={}), "healthy", "Models: "), (httpx.Response(500), "degraded", "HTTP 500")])
async def test_a_local_model_server_lists_a_few_of_its_models(online, monkeypatch, answer, status, says):
    wire = online(answer)
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", True)
    monkeypatch.setattr(settings, "LLM_PROVIDER", "openai")
    monkeypatch.setattr(settings, "EMBEDDING_PROVIDER", "Ollama ")
    monkeypatch.setattr(settings, "OLLAMA_BASE_URL", "http://ollama:11434")
    result = await probes.probe_ollama()
    assert (result.status, result.message) == (status, says)
    assert str(wire.requests[0].url) == "http://ollama:11434/api/tags"


@pytest.mark.parametrize(("offline", "provider"), [(False, "ollama"), (True, "vllm")])
async def test_a_local_model_server_nobody_uses_is_not_reported_as_failing(online, monkeypatch, offline, provider):
    wire = online(NO_ROUTE)
    for name, value in {"AI_OFFLINE_MODE": offline, "LLM_PROVIDER": provider, "EMBEDDING_PROVIDER": provider}.items():
        monkeypatch.setattr(settings, name, value)
    assert ((await probes.probe_ollama()).status, wire.requests) == ("skipped", [])


@pytest.mark.parametrize(("answer", "status"), [(httpx.Response(200), "healthy"), (httpx.Response(410), "degraded")])
async def test_the_vector_store_is_asked_at_its_saved_address(online, monkeypatch, answer, status):
    async def saved():
        return {"chroma_host": "vectors", "chroma_port": 8123}

    monkeypatch.setattr("app.services.storage_config_service.get_effective_storage_config", saved)
    wire = online(answer)
    assert (await probes.probe_chromadb()).status == status
    assert str(wire.requests[0].url) == "http://vectors:8123/api/v2/heartbeat"


@pytest.mark.parametrize("config", [{"teams_enabled": True}, {"teams_enabled": False, "teams_webhook_url": "https://hooks.example/x"}])
async def test_teams_without_an_address_or_switched_off_is_not_healthy(config):
    assert (await probes.probe_teams(config)).status == "skipped"


@pytest.mark.parametrize(("text", "kind"), [
    ("nodename nor servname provided", "dns"), ("getaddrinfo failed", "dns"), ("request timed out", "timeout"),
    ("[SSL] handshake failure", "tls"), ("Authentication failed", "auth"), ("no route to host", "unreachable")])
def test_a_failure_known_only_by_its_text_still_gets_its_own_sentence(text, kind):
    assert probes.probe_failure_kind(RuntimeError(text)) == kind


def test_the_reason_is_found_below_a_general_error_and_a_loop_of_causes_ends():
    outer, inner = RuntimeError("request failed"), RuntimeError("wrapped")
    outer.__cause__, inner.__cause__ = inner, socket.gaierror(-2, "x")
    assert probes.probe_failure_kind(outer) == "dns"
    inner.__cause__ = outer
    assert probes.probe_failure_kind(outer) == "unreachable"


# -- One project's GitHub and GitLab --------------------------------------------------------


PROJECT = str(uuid.UUID(int=5))


def github(reason=None) -> GitHubTargetResolution:
    target = None if reason else GitHubTarget(api_base="https://ghe.example/api/v3", repo="acme/shop", pat="word")
    return GitHubTargetResolution(PROJECT, target, reason, api_base="https://ghe.example/api/v3", repo="acme/shop")


def gitlab(reason=None) -> GitLabTargetResolution:
    return GitLabTargetResolution(PROJECT, "https://gitlab.example", None if reason == "no_project_path" else "acme/shop",
                                  pat=None if reason else "word", reason=reason)


@pytest.mark.parametrize(("answer", "status", "says"), [
    (httpx.Response(200, json={}), "healthy", "acme/shop reachable"),
    (httpx.Response(401), "auth_error", "the token was refused"),
    (httpx.Response(403), "auth_error", "the token was refused"),
    (httpx.Response(404), "degraded", "acme/shop not found, or the token cannot see it"),
    (httpx.Response(500), "degraded", "HTTP 500"),
    (TIMED_OUT, "timeout", "Timed out"),
    (NO_ROUTE, "down", "Can't reach the host"),
], ids=["answers", "401", "403", "404", "500", "timeout", "no route"])
@pytest.mark.parametrize(("probe", "resolution", "asked", "host"), [
    (probes.probe_github_project, github(), "https://ghe.example/api/v3/repos/acme/shop", "ghe.example"),
    (probes.probe_gitlab_project, gitlab(), "https://gitlab.example/api/v4/projects/acme%2Fshop", "gitlab.example"),
], ids=["github", "gitlab"])
async def test_a_projects_card_names_its_host_and_what_is_wrong(online, probe, resolution, asked, host, answer, status, says):
    wire = online(answer)
    result = await probe(resolution)
    assert result.status == status and says in result.message
    assert (result.project_id, result.scope_key) == (PROJECT, PROJECT)
    assert host in result.target and "word" not in repr(result)
    assert str(wire.requests[0].url) == asked


@pytest.mark.parametrize(("probe", "resolution", "status", "says"), [
    (probes.probe_github_project, github("no_token"), "auth_error", "No token is stored for this project's GitHub integration."),
    (probes.probe_github_project, github("no_integration"), "down", "GitHub integration unavailable (no_integration)"),
    (probes.probe_gitlab_project, gitlab("no_token"), "auth_error", "No token is stored for this project's GitLab integration."),
    (probes.probe_gitlab_project, gitlab("no_project_path"), "degraded", "No project path is configured for this project's GitLab integration."),
    (probes.probe_gitlab_project, gitlab("integration_disabled"), "down", "GitLab integration unavailable (integration_disabled)"),
], ids=str)
async def test_an_incomplete_project_integration_says_what_is_missing_and_asks_nobody(online, probe, resolution, status, says):
    wire = online(httpx.Response(200))
    result = await probe(resolution)
    assert (result.status, result.message, wire.requests) == (status, says, [])


async def test_a_projects_integration_that_cannot_be_read_does_not_cost_the_others_their_answer(online, monkeypatch):
    online(httpx.Response(200, json={}))
    broken = str(uuid.UUID(int=8))

    async def targets(_db, **_filter):
        return [probes._ProjectProbeTarget("github", uuid.UUID(project), None, resolution)
                for project, resolution in ((broken, None), (PROJECT, github()))]

    async def released(_db):
        return None

    monkeypatch.setattr(probes, "_read_project_targets", targets)
    monkeypatch.setattr("app.db.postgres.release_read_connection", released)
    results = await probes.run_project_probes(db=SimpleNamespace())
    assert [(result.scope_key, result.status) for result in results] == [(broken, "down"), (PROJECT, "healthy")]


@pytest.mark.parametrize(("probe", "resolution"), [(probes.probe_github_project, github()), (probes.probe_gitlab_project, gitlab())])
async def test_a_projects_token_is_not_sent_to_a_host_that_is_not_allowed(online, monkeypatch, probe, resolution):
    wire = online(httpx.Response(200))
    blocked(monkeypatch)
    result = await probe(resolution)
    assert (result.status, result.message, wire.requests) == ("down", "Target host is not allowed (blocked_target)", [])
