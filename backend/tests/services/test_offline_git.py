"""Offline Git read exceptions are origin-specific and pin a private peer."""

import socket
from unittest.mock import AsyncMock

import httpx
import pytest

from app.core.config import settings
from app.services import (
    github_change_source,
    gitlab_change_source,
    url_safety as policy,
)
from app.services.change_hosts import GitLabTarget
from app.services.change_source import ChangeUnavailable
from app.services.github_target import GitHubTarget
from tests.regression.test_connection_time_ssrf import FakeBackend, FakeStream

pytestmark = pytest.mark.asyncio
ORIGIN = "https://git.corp.example"
IP = "10.4.3.2"
LAB = policy.IntegrationScope.GITLAB
HUB = policy.IntegrationScope.GITHUB


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", True)
    for provider in ("GITHUB", "GITLAB", "BITBUCKET"):
        monkeypatch.setattr(
            settings, "INTEGRATION_PRIVATE_ORIGIN_ALLOWLIST_" + provider, ""
        )
    monkeypatch.setattr(settings, "INTEGRATION_PRIVATE_ORIGIN_ALLOWLIST_GITLAB", ORIGIN)


def dns(monkeypatch, *addresses):
    answers = [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 443))
        for address in addresses
    ]
    monkeypatch.setattr(policy.socket, "getaddrinfo", lambda *a, **kw: answers)


def client(raw, scope=LAB):
    transport = policy.IntegrationEgressAsyncHTTPTransport(
        network_backend=raw,
        scope=scope,
        private_git_read=True,
    )
    return httpx.AsyncClient(
        transport=transport, trust_env=False, follow_redirects=False
    )


@pytest.mark.parametrize(
    "host",
    [
        "github.com",
        "api.github.com",
        "GitLab.com",
        "gitlab.com.",
        "bitbucket.org",
        "gitlab.io",
        "git.corp.example.evil",
        "git-corp.example",
        "git.corp.example:8443",
        "git.corp.example.",
        "user@git.corp.example",
    ],
)
async def test_unlisted_or_public_hosts_never_resolve(monkeypatch, host):
    monkeypatch.setattr(
        settings,
        "INTEGRATION_PRIVATE_ORIGIN_ALLOWLIST_GITLAB",
        ORIGIN
        + ",https://github.com,https://api.github.com,https://gitlab.com,https://bitbucket.org,https://gitlab.io",
    )
    monkeypatch.setattr(
        policy.socket, "getaddrinfo", lambda *a, **kw: pytest.fail("unexpected DNS")
    )
    assert await policy.egress_block_reason(
        "https://" + host + "/api", scope=LAB, private_git_read=True
    )
    assert not policy.offline_git_origin(ORIGIN, HUB)
    assert not policy.offline_git_origin("http://git.corp.example", LAB)
    assert not policy.offline_git_origin(ORIGIN, "jira")


@pytest.mark.parametrize(
    "bad",
    [
        "127.0.0.1",
        "::1",
        "169.254.169.254",
        "8.8.8.8",
        "100.64.0.5",
        "192.0.2.1",
        "224.0.0.1",
        "2001:4860:4860::8888",
        "::ffff:8.8.8.8",
    ],
)
async def test_changed_dns_or_mixed_addresses_are_blocked_before_dial(monkeypatch, bad):
    dns(monkeypatch, IP)
    assert (
        await policy.egress_block_reason(ORIGIN, scope=LAB, private_git_read=True)
        is None
    )
    dns(monkeypatch, IP, bad)
    assert await policy.egress_block_reason(ORIGIN, scope=LAB, private_git_read=True)
    raw = FakeBackend(FakeStream(IP))
    async with client(raw) as git:
        with pytest.raises(policy.UnsafeTargetError, match='(blocked address|private addresses)'):
            await git.get(ORIGIN + "/api")
    assert raw.connects == []


async def test_offline_client_refuses_writes_and_wrong_origin_even_if_private(
    monkeypatch,
):
    dns(monkeypatch, IP)
    raw = FakeBackend(FakeStream(IP))
    async with client(raw) as git:
        with pytest.raises(policy.UnsafeTargetError):
            await git.post(ORIGIN + "/api")
        with pytest.raises(policy.UnsafeTargetError):
            await git.get("https://other.example/api")
    assert not raw.connects


@pytest.mark.parametrize("scope", [HUB, LAB, policy.IntegrationScope.BITBUCKET])
async def test_verified_peer_and_tls_name_preserved(monkeypatch, scope):
    monkeypatch.setattr(
        settings, "INTEGRATION_PRIVATE_ORIGIN_ALLOWLIST_" + scope.value.upper(), ORIGIN
    )
    dns(monkeypatch, IP)
    stream = FakeStream(
        IP, b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
    )
    raw = FakeBackend(stream)
    async with client(raw, scope) as git:
        assert (await git.get(ORIGIN + "/api")).status_code == 200
    assert raw.connects == [(IP, 443)] and stream.tls_hostnames in [
        ["git.corp.example"],
        [b"git.corp.example"],
    ]


@pytest.mark.parametrize("provider", ["github", "gitlab"])
async def test_each_reader_uses_private_transport_and_refuses_redirect(
    monkeypatch, provider
):
    monkeypatch.setattr(settings, "INTEGRATION_PRIVATE_ORIGIN_ALLOWLIST_GITHUB", ORIGIN)
    dns(monkeypatch, IP)
    repo = "demo/app"
    redirect = b"HTTP/1.1 302 Found\r\nLocation: https://gitlab.com/example\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
    raw = FakeBackend(FakeStream(IP, redirect))

    def factory(*, scope, timeout, private_git_read):
        assert private_git_read and scope.value == provider
        return client(raw, scope)

    if provider == "github":
        module = github_change_source
        reader = github_change_source.GitHubChangeSource(
            GitHubTarget(ORIGIN + "/api/v3", repo, "dummy")
        )
    else:
        module = gitlab_change_source
        reader = gitlab_change_source.GitLabChangeSource(
            GitLabTarget(ORIGIN, repo, "dummy")
        )
    monkeypatch.setattr(module, "create_integration_http_client", factory)
    with pytest.raises(ChangeUnavailable):
        await reader.read(repo, 1)
    assert raw.connects == [(IP, 443)]
    dns(monkeypatch, "8.8.8.8")
    blocked = AsyncMock()
    monkeypatch.setattr(module, "create_integration_http_client", blocked)
    with pytest.raises(ChangeUnavailable):
        await reader.updates(repo, 1, None)
    blocked.assert_not_called()
