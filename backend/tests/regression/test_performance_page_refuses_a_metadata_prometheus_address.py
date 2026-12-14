"""Settings > Performance does not query a link-local ``PROMETHEUS_URL``.

``observed_performance`` read ``PROMETHEUS_URL`` with a client of its own and
checked only that the value starts with ``http``. The saved Prometheus
integration goes through the full outbound-address policy; this read did not.
The address is the operator's, so the full policy would be wrong here: it
refuses every private address, and a Prometheus in the same cluster or on
localhost is the normal case. What is refused is narrower: a link-local,
multicast or unspecified address (a cloud's instance metadata lives at a
link-local one) and credentials or a fragment in the URL. The page then falls
back to its in-app numbers, as it does whenever Prometheus cannot answer.
"""
from __future__ import annotations

import asyncio
import socket

import httpx
import pytest

from app.services import observed_performance as op
from tests.regression.test_observed_performance import FakeRedis


def _resolves_to(monkeypatch, *addresses: str) -> None:
    async def getaddrinfo(self, host, port, **_kwargs):
        return [
            (socket.AF_INET6 if ":" in a else socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port))
            for a in addresses
        ]

    monkeypatch.setattr(asyncio.BaseEventLoop, "getaddrinfo", getaddrinfo)


def _refusal(url: str):
    return asyncio.run(op._prometheus_target_refusal(url))


@pytest.mark.parametrize(
    "address",
    ["10.42.0.17", "172.20.0.5", "192.168.1.9", "127.0.0.1", "::1", "fd00::17", "203.0.113.10"],
)
def test_a_private_loopback_or_public_prometheus_is_left_alone(monkeypatch, address):
    _resolves_to(monkeypatch, address)
    assert _refusal("http://prometheus:9090") is None


@pytest.mark.parametrize(
    "address",
    ["169.254.169.254", "169.254.0.9", "fe80::1", "::ffff:169.254.169.254", "0.0.0.0", "224.0.0.1"],
)
def test_a_link_local_multicast_or_unspecified_address_is_refused(monkeypatch, address):
    _resolves_to(monkeypatch, address)
    assert "link-local" in _refusal("http://prometheus:9090")


def test_one_bad_address_among_several_is_enough(monkeypatch):
    _resolves_to(monkeypatch, "10.0.0.5", "169.254.169.254")
    assert _refusal("http://prometheus:9090") is not None


@pytest.mark.parametrize(
    ("url", "word"),
    [
        ("http://scrape:hunter2@prometheus:9090", "credentials"),
        ("http://scrape@prometheus:9090", "credentials"),
        ("http://prometheus:9090/#/graph", "fragment"),
        ("http://:9090", "no host"),
        ("http://prometheus:notaport", "not a valid URL"),
    ],
)
def test_credentials_a_fragment_or_no_host_are_refused(monkeypatch, url, word):
    _resolves_to(monkeypatch, "10.0.0.5")
    assert word in _refusal(url)


def test_a_name_that_does_not_resolve_is_not_refused_here(monkeypatch):
    async def getaddrinfo(self, host, port, **_kwargs):
        raise socket.gaierror("no such host")

    monkeypatch.setattr(asyncio.BaseEventLoop, "getaddrinfo", getaddrinfo)
    assert _refusal("http://prometheus:9090") is None


def test_a_refused_address_is_never_queried_and_the_page_uses_in_app_numbers(monkeypatch):
    def unexpected_client(**_kwargs):
        pytest.fail("a refused Prometheus address was queried")

    _resolves_to(monkeypatch, "169.254.169.254")
    monkeypatch.setattr(httpx, "AsyncClient", unexpected_client)
    monkeypatch.setattr(op.settings, "AI_OFFLINE_MODE", False)
    monkeypatch.setattr(op.settings, "PROMETHEUS_URL", "http://metadata.example:80")
    result = asyncio.run(op.observed("1h", redis=FakeRedis()))
    assert result["source"] == "in_app"


def test_the_client_ignores_proxy_settings_in_the_environment(monkeypatch):
    seen: dict = {}
    real = httpx.AsyncClient

    def recording(**kwargs):
        seen.update(kwargs)
        return real(transport=httpx.MockTransport(lambda request: httpx.Response(200, json={"data": {"result": []}})),
                    **kwargs)

    _resolves_to(monkeypatch, "10.0.0.5")
    monkeypatch.setattr(httpx, "AsyncClient", recording)
    monkeypatch.setattr(op.settings, "AI_OFFLINE_MODE", False)
    monkeypatch.setattr(op.settings, "PROMETHEUS_URL", "http://prometheus:9090")
    asyncio.run(op.observed("1h", redis=FakeRedis()))
    assert seen["trust_env"] is False and seen["follow_redirects"] is False

