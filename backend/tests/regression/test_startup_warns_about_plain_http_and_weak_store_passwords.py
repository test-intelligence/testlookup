"""Production start-up names two things it used to pass in silence.

* A datastore password that is short or a well-known default. The placeholder
  check knows the values of the example env files, not ``changeme`` or
  ``minioadmin``, and the stores accept anything.
* A public address or allowed origin that is plain ``http://`` on a host other
  than this machine. It becomes a startup refusal when the deployment requires
  HTTPS public URLs, as the GCP single-VM override does.

Weak datastore passwords and deployments without that boundary remain warnings.
"""
from __future__ import annotations

import pytest

from app.core.config import MIN_DATASTORE_PASSWORD_LENGTH, settings
from tests.regression.test_redis_requires_a_password_outside_the_host import production  # noqa: F401

GENERATED = "k3Zr9wQ1xV7tB2nM5pL8cD4f"


def _about(warnings: list[str], word: str) -> list[str]:
    return [w for w in warnings if word in w]


def _origins_named(warning: str) -> list[str]:
    """The origins a plain-HTTP warning lists, as exact strings."""
    listed = warning.split("(", 1)[1].split(")", 1)[0]
    return [origin.strip() for origin in listed.split(",")]


@pytest.mark.parametrize("name", ["POSTGRES_PASSWORD", "MINIO_SECRET_KEY", "REDIS_PASSWORD"])
@pytest.mark.parametrize("weak", ["minioadmin", "Password", "testlookup", "s3cr3t-12ch"])
def test_a_weak_store_password_is_a_warning(production, name: str, weak: str) -> None:  # noqa: F811
    production.setattr(settings, name, weak)
    found = _about(settings.validate_production_secrets(), name)
    assert len(found) == 1 and found[0].startswith("WARNING")
    assert weak not in found[0], "the warning must not print the password"
    assert settings.critical_security_failures() == []


def test_a_weak_password_inside_a_connection_uri_is_a_warning(production) -> None:  # noqa: F811
    production.setattr(settings, "DATABASE_URL", "postgresql+asyncpg://tl:postgres@db:5432/tl")
    production.setattr(settings, "MONGO_URI", "mongodb://root:changeme@mongo:27017/logs")
    warnings = settings.validate_production_secrets()
    assert len(_about(warnings, "DATABASE_URL")) == 1 and len(_about(warnings, "MONGO_URI")) == 1
    assert "changeme" not in " ".join(warnings)


def test_a_generated_password_draws_no_warning(production) -> None:  # noqa: F811
    assert len(GENERATED) >= MIN_DATASTORE_PASSWORD_LENGTH
    production.setattr(settings, "DATABASE_URL", f"postgresql+asyncpg://tl:{GENERATED}@db:5432/tl")
    assert settings.validate_production_secrets() == []


@pytest.mark.parametrize("origin", ["http://testlookup.example.com", "http://10.0.0.12:3000", "HTTP://qa.internal"])
def test_a_plain_http_public_address_is_a_warning(production, origin: str) -> None:  # noqa: F811
    production.setattr(settings, "PUBLIC_BASE_URL", origin)
    found = _about(settings.validate_production_secrets(), "plain HTTP")
    assert len(found) == 1 and found[0].startswith("WARNING")
    assert _origins_named(found[0]) == [origin]
    assert settings.critical_security_failures() == []


def test_a_plain_http_allowed_origin_is_a_warning(production) -> None:  # noqa: F811
    production.setattr(settings, "CORS_ORIGINS_RAW", "https://tl.example.com,http://tl.example.com")
    found = _about(settings.validate_production_secrets(), "plain HTTP")
    assert len(found) == 1
    assert _origins_named(found[0]) == ["http://tl.example.com"]


@pytest.mark.parametrize("field", ["PUBLIC_BASE_URL", "CORS_ORIGINS_RAW"])
@pytest.mark.parametrize("environment", ["development", "staging", "production"])
@pytest.mark.parametrize(
    "origin",
    ["http://testlookup.example.com", "http://10.0.0.12:3000", "http://127.attacker.example"],
)
def test_required_https_makes_plain_http_critical_in_every_environment(
    production, field: str, environment: str, origin: str  # noqa: F811
) -> None:
    production.setattr(settings, "APP_ENV", environment)
    production.setattr(settings, "REQUIRE_HTTPS_PUBLIC_URLS", True)
    production.setattr(settings, field, origin)
    found = _about(settings.validate_production_secrets(), "plain HTTP")
    assert len(found) == 1 and found[0].startswith("CRITICAL")
    assert _origins_named(found[0]) == [origin]
    assert found == _about(settings.critical_security_failures(), "plain HTTP")


@pytest.mark.parametrize(
    ("environment", "expected_severity"),
    [("development", None), ("staging", "WARNING"), ("production", "WARNING")],
)
def test_flag_disabled_preserves_existing_environment_behavior(
    production, environment: str, expected_severity: str | None  # noqa: F811
) -> None:
    production.setattr(settings, "APP_ENV", environment)
    production.setattr(settings, "REQUIRE_HTTPS_PUBLIC_URLS", False)
    production.setattr(settings, "PUBLIC_BASE_URL", "http://testlookup.example.com")
    found = _about(settings.validate_production_secrets(), "plain HTTP")
    if expected_severity is None:
        assert found == []
    else:
        assert len(found) == 1 and found[0].startswith(expected_severity)
    assert _about(settings.critical_security_failures(), "plain HTTP") == []


@pytest.mark.parametrize("environment", ["development", "staging", "production"])
@pytest.mark.parametrize(
    "origin",
    ["https://testlookup.example.com", "http://localhost:3000", "http://127.0.0.1", "http://[::1]", ""],
)
def test_required_https_preserves_secure_loopback_and_empty_values(
    production, environment: str, origin: str  # noqa: F811
) -> None:
    production.setattr(settings, "APP_ENV", environment)
    production.setattr(settings, "REQUIRE_HTTPS_PUBLIC_URLS", True)
    production.setattr(settings, "PUBLIC_BASE_URL", origin)
    production.setattr(settings, "CORS_ORIGINS_RAW", "https://testlookup.example.com")
    assert _about(settings.validate_production_secrets(), "plain HTTP") == []
    assert _about(settings.critical_security_failures(), "plain HTTP") == []


def test_development_is_not_warned(monkeypatch) -> None:
    monkeypatch.setattr(settings, "APP_ENV", "development")
    monkeypatch.setattr(settings, "PUBLIC_BASE_URL", "http://testlookup.example.com")
    monkeypatch.setattr(settings, "POSTGRES_PASSWORD", "changeme")
    assert settings.validate_production_secrets() == []


def test_an_open_metrics_endpoint_is_a_warning(production) -> None:  # noqa: F811
    production.setattr(settings, "METRICS_TOKEN", "")
    production.setattr(settings, "METRICS_TOKEN_FILE", "")
    found = _about(settings.validate_production_secrets(), "/metrics")
    assert len(found) == 1 and found[0].startswith("WARNING")
    assert settings.critical_security_failures() == []


def test_a_metrics_token_or_token_file_or_no_metrics_draws_no_warning(production) -> None:  # noqa: F811
    assert _about(settings.validate_production_secrets(), "/metrics") == []
    production.setattr(settings, "METRICS_TOKEN", "")
    production.setattr(settings, "METRICS_TOKEN_FILE", "/run/secrets/metrics-token")
    assert _about(settings.validate_production_secrets(), "/metrics") == []
    production.setattr(settings, "METRICS_TOKEN_FILE", "")
    production.setattr(settings, "METRICS_ENABLED", False)
    assert _about(settings.validate_production_secrets(), "/metrics") == []
