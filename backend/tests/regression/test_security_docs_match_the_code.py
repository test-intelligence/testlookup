"""Figures and endpoint claims in the security and compliance pages are checked against the code.

The compliance guide said access tokens last 12 hours (30 minutes), that SCIM
has no ``/Groups`` or discovery endpoints (it has both), and the threat model
said every redaction placeholder is ``[REDACTED]`` (there are eight).
"""
from __future__ import annotations

import re
from pathlib import Path

from app.core.config import Settings
from app.routers import scim

ROOT = Path(__file__).resolve().parents[3]
COMPLIANCE = (ROOT / "user-guide" / "compliance.md").read_text(encoding="utf-8")
THREAT_MODEL = (ROOT / "THREAT_MODEL.md").read_text(encoding="utf-8")
SECURITY = (ROOT / "architecture" / "SECURITY.md").read_text(encoding="utf-8")


def _default(name: str):
    return Settings.model_fields[name].default


def test_the_access_token_lifetime_is_the_configured_default() -> None:
    minutes = _default("JWT_ACCESS_TOKEN_EXPIRE_MINUTES")
    assert f"Access tokens default to {minutes} minutes" in COMPLIANCE
    assert "720 minutes" not in COMPLIANCE and "defaults to 12 hours" not in COMPLIANCE
    assert f"lasts {_default('JWT_REFRESH_TOKEN_EXPIRE_DAYS')} days" in COMPLIANCE


def test_the_scim_surface_is_stated_as_it_is() -> None:
    paths = {route.path for route in scim.router.routes}
    for resource in ("/Groups", "/ServiceProviderConfig", "/ResourceTypes", "/Schemas"):
        assert any(path.endswith(resource) for path in paths), resource
    assert "no `/Groups` endpoint" not in COMPLIANCE
    assert "`/Users`, `/Groups` and the discovery endpoints" in COMPLIANCE


def test_app_env_is_not_claimed_to_default_to_production() -> None:
    assert _default("APP_ENV") == "development"
    assert "production environment by default" not in COMPLIANCE
    assert "the setting itself defaults to `development`" in COMPLIANCE


def test_every_redaction_placeholder_is_listed() -> None:
    source = (ROOT / "backend" / "app" / "services" / "redaction_service.py").read_text(encoding="utf-8")
    placeholders = set(re.findall(r"\[REDACTED(?:_[A-Z_]+)?\]", source))
    assert len(placeholders) >= 8
    missing = sorted(p for p in placeholders if f"`{p}`" not in THREAT_MODEL)
    assert not missing, missing
    assert "Placeholder is always `[REDACTED]`" not in THREAT_MODEL


def test_the_project_archive_caps_are_stated_as_the_import_applies_them() -> None:
    from app.services import project_import_service as importer

    gib, mib = 1024**3, 1024**2
    catalog, history = importer._scan_caps(False), importer._scan_caps(True)
    stated = (
        f"its own, larger caps: {catalog['max_total'] // gib} GiB uncompressed, {catalog['max_entries']:,} entries, "
        f"{catalog['max_entry'] // mib} MiB per entry and a {catalog['max_ratio']}:1 ratio, or with run history "
        f"{history['max_total'] // gib} GiB, {history['max_entries']:,} entries, {history['max_entry'] // mib} MiB per entry "
        f"and {history['max_ratio']}:1."
    )
    assert stated in THREAT_MODEL
    # what the threat model says of a run's attached files is what the import's scan does, and for those members only
    assert "may itself be a ZIP and may pack better than the ratio; the size caps hold for them" in THREAT_MODEL
    attached = "objects/5d0c8a52-1f0e-4a3b-9a57-2f1f6f0f7c11/000001.bin"
    assert importer._copied_as_bytes(attached)
    assert not any(importer._copied_as_bytes(name) for name in (
        "manifest.json", "README.txt", "entities/test_runs/part-0001.jsonl",
        "documents/run_summaries/part-0001.jsonl", "objects/index/part-0001.jsonl", attached + ".zip"))
    # the files of test cases and results: the caps of an archive with run history, a ZIP allowed, the ratio kept
    assert "attached to test cases and to results of test plan runs is held to the same caps as one with run history" in THREAT_MODEL
    assert "so it may itself be a ZIP; it is held to the ratio" in THREAT_MODEL
    assert importer._scan_caps(False, True) == history
    case_file = "files/test_case_files/5d0c8a52-1f0e-4a3b-9a57-2f1f6f0f7c11.bin"
    assert importer._is_attached_file(case_file) and not importer._copied_as_bytes(case_file)
    assert not importer._is_attached_file(attached) and not importer._is_attached_file(case_file + ".zip")


def test_the_revocation_write_path_is_described_per_environment() -> None:
    from app.core import token_revocation

    assert token_revocation._durable_required.__code__.co_consts  # the function the page describes exists
    assert "The write path is still best-effort" not in SECURITY
    assert "a failed PostgreSQL\n  write raises and the handler answers 503" in SECURITY


def test_named_call_sites_exist() -> None:
    for module in ("services/ingestion.py", "services/ingestion_sanitization.py"):
        assert module in COMPLIANCE
        text = (ROOT / "backend" / "app" / module).read_text(encoding="utf-8")
        assert "sanitize_for_persistence" in text, module
    assert "call site in `routers/ingest.py`" not in COMPLIANCE
