"""The link to ChromaDB can use TLS, a token and a private CA.

The client was built with a host and a port and nothing else: the link was
plain HTTP with no credential, so whoever could reach the port could read and
change every stored embedding and the text kept beside it.
"""
from __future__ import annotations

import pytest

from app.core import security_posture as posture
from app.core.config import settings
from app.db import chroma
from tests.regression.test_security_posture_report import _settings

TOKEN = "s3cr3t-token-value"


@pytest.fixture
def plain(monkeypatch):
    for name, value in (("CHROMA_SSL", False), ("CHROMA_AUTH_TOKEN", ""), ("CHROMA_CA_BUNDLE", "")):
        monkeypatch.setattr(settings, name, value)


def test_nothing_is_protected_unless_it_is_set():
    fields = type(settings).model_fields
    assert (fields["CHROMA_SSL"].default, fields["CHROMA_AUTH_TOKEN"].default, fields["CHROMA_CA_BUNDLE"].default) == (
        False, "", "",
    )


def test_with_nothing_set_the_client_is_built_as_before(plain):
    arguments = chroma.client_arguments("vectors", 8001)
    assert (arguments["host"], arguments["port"], arguments["ssl"]) == ("vectors", 8001, False)
    assert "headers" not in arguments
    assert arguments["settings"].anonymized_telemetry is False
    assert settings.chroma_host_url.startswith("http://")


def test_tls_a_token_and_a_ca_file_reach_the_client(plain, monkeypatch):
    monkeypatch.setattr(settings, "CHROMA_SSL", True)
    monkeypatch.setattr(settings, "CHROMA_AUTH_TOKEN", f"  {TOKEN} ")
    monkeypatch.setattr(settings, "CHROMA_CA_BUNDLE", "/etc/ssl/private-ca.pem")

    arguments = chroma.client_arguments()

    assert arguments["ssl"] is True
    assert arguments["headers"] == {"Authorization": f"Bearer {TOKEN}"}
    assert arguments["settings"].chroma_server_ssl_verify == "/etc/ssl/private-ca.pem"
    assert settings.chroma_host_url.startswith("https://")


def test_the_real_client_is_built_from_those_arguments(plain, monkeypatch):
    built: dict = {}

    def http_client(**kwargs):
        built.update(kwargs)
        return "client"

    monkeypatch.setattr(chroma.chromadb, "HttpClient", http_client)
    monkeypatch.setattr(settings, "CHROMA_SSL", True)
    monkeypatch.setattr(settings, "CHROMA_AUTH_TOKEN", TOKEN)

    assert chroma.get_chroma_client("vectors", 8443) == "client"
    assert (built["host"], built["port"], built["ssl"]) == ("vectors", 8443, True)
    assert built["headers"]["Authorization"] == f"Bearer {TOKEN}"


@pytest.mark.parametrize(
    ("change", "level"),
    [
        ({"CHROMA_HOST": "vectors.internal.example", "CHROMA_SSL": False}, "warn"),
        ({"CHROMA_HOST": "vectors.internal.example", "CHROMA_SSL": True}, "pass"),
        ({"CHROMA_HOST": "localhost", "CHROMA_SSL": False}, "pass"),
    ],
)
def test_the_posture_report_says_when_the_link_is_plaintext(change, level):
    check = next(c for c in posture.evaluate(_settings(**change)) if c.id == "datastore.chroma_tls")
    assert check.level == level and check.strict is False


def test_the_token_never_reaches_the_posture_report():
    report = posture.report(_settings(CHROMA_AUTH_TOKEN=TOKEN, CHROMA_SSL=False))
    assert TOKEN not in str(report)
