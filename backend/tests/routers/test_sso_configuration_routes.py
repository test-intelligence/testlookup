"""``/api/v1/sso/configs``: the directories an administrator saves, switches between and deletes."""
from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.models.postgres import IdentityEvent, SecretRef, SSOConfiguration, UserRole
from app.routers.sso import OIDC_SECRET_SCOPE
from app.services.secret_service import read_secret
from tests.routers.router_app import auth, database, make_user, running_app

CONFIGS = "/api/v1/sso/configs"
OIDC = {
    "display_name": "Keycloak", "provider_type": "OIDC", "oidc_issuer": "https://idp.example.test/realm/",
    "oidc_client_id": "testlookup", "oidc_client_secret": "example-client-value",
}


def _certificate(valid_for=timedelta(days=1)) -> x509.Certificate:
    now, key = datetime.now(timezone.utc), ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "idp.example.test")])
    return (
        x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=2)).not_valid_after(now + valid_for).sign(key, hashes.SHA256())
    )


def _pem(certificate) -> str:
    return certificate.public_bytes(serialization.Encoding.PEM).decode()


@pytest.fixture
def saml():
    return {
        "display_name": "Corporate", "idp_entity_id": "https://idp.example.test", "sp_entity_id": "testlookup",
        "idp_sso_url": "https://idp.example.test/sso", "idp_certificate": _pem(_certificate()),
        "sp_acs_url": "https://app.example.test/acs",
    }


@pytest.fixture
async def sessions():
    async with database() as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with running_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def admin(sessions):
    return await make_user(sessions, UserRole.ADMIN)


async def _create(client, admin, body, **values):
    response = await client.post(CONFIGS, headers=auth(admin), json={**body, **values})
    assert response.status_code == 201, response.text
    return response.json()


async def _patch(client, admin, config, **changes):
    return await client.patch(f"{CONFIGS}/{config['id']}", headers=auth(admin), json=changes)


async def _rows(sessions, model):
    """Every row, oldest first (``created_at`` has whole seconds only in SQLite)."""
    async with sessions() as db:
        return (await db.execute(select(model).order_by(text("rowid")))).scalars().all()


async def _row(sessions, config) -> SSOConfiguration:
    async with sessions() as db:
        return await db.get(SSOConfiguration, uuid.UUID(config["id"]))


async def _secret(sessions, config):
    async with sessions() as db:
        return await read_secret(db, OIDC_SECRET_SCOPE, config["id"])


async def _last_event(sessions) -> IdentityEvent:
    return (await _rows(sessions, IdentityEvent))[-1]


# -- creating and reading ---------------------------------------------------------


async def test_a_saml_directory_is_saved_switched_off_and_shows_only_a_fingerprint(client, sessions, admin, saml):
    certificate = _certificate()
    created = await _create(client, admin, saml, idp_certificate=_pem(certificate), role_mapping={
        "leads": "QA_LEAD", "releases": "RELEASE_MANAGER"})
    assert (created["provider_type"], created["is_active"], created["default_role"]) == ("SAML", False, "VIEWER")
    fingerprint = hashlib.sha256(certificate.public_bytes(serialization.Encoding.DER)).hexdigest()
    assert (created["idp_certificate_fingerprint"], created["oidc_client_secret_set"]) == (fingerprint, False)
    listed = await client.get(CONFIGS, headers=auth(admin))
    one = await client.get(f"{CONFIGS}/{created['id']}", headers=auth(admin))
    assert listed.json() == [one.json()] == [created]
    assert "BEGIN CERTIFICATE" not in listed.text
    assert (await _row(sessions, created)).idp_certificate == _pem(certificate)
    event = await _last_event(sessions)
    assert (event.event_type, event.actor_id, str(event.sso_config_id)) == (
        "SSO_CONFIG_CREATED", admin.id, created["id"])


async def test_an_oidc_client_secret_is_stored_encrypted_and_never_answered(client, sessions, admin):
    created = await _create(client, admin, OIDC, idp_entity_id="ignored", oidc_scopes="openid email")
    assert (created["oidc_issuer"], created["oidc_client_secret_set"], created["idp_entity_id"]) == (
        "https://idp.example.test/realm", True, None)
    assert created["oidc_redirect_uri"].endswith("/api/v1/sso/oidc/callback")
    renamed = await _patch(client, admin, created, display_name="Renamed")
    listed = await client.get(CONFIGS, headers=auth(admin))
    assert (renamed.status_code, listed.json()[0]["display_name"]) == (200, "Renamed")
    [stored] = await _rows(sessions, SecretRef)
    for shown in (str(created), renamed.text, listed.text, stored.encrypted_value,
                  str([e.detail for e in await _rows(sessions, IdentityEvent)])):
        assert OIDC["oidc_client_secret"] not in shown
    assert await _secret(sessions, created) == OIDC["oidc_client_secret"]


@pytest.mark.parametrize("change,status", [
    ({"idp_certificate": "not a certificate"}, 400),
    ({"idp_certificate": "-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----"}, 400),
    ({"role_mapping": {"everyone": "SUPERUSER"}}, 400), ({"role_mapping": {"robots": "AGENT"}}, 400),
    ({"default_role": "SUPERUSER"}, 422), ({"sp_acs_url": None}, 422), ({"display_name": "x"}, 422),
])
async def test_a_saml_directory_that_could_not_work_is_not_saved(client, sessions, admin, saml, change, status):
    refused = await client.post(CONFIGS, headers=auth(admin), json={**saml, **change})
    assert refused.status_code == status, refused.text
    assert await _rows(sessions, SSOConfiguration) == [] and await _rows(sessions, IdentityEvent) == []


async def test_an_expired_certificate_is_refused_when_saving_and_when_replacing(client, sessions, admin, saml):
    expired = _pem(_certificate(valid_for=timedelta(days=-1)))
    refused = await client.post(CONFIGS, headers=auth(admin), json={**saml, "idp_certificate": expired})
    assert refused.status_code == 400 and "expired" in refused.json()["detail"]
    created = await _create(client, admin, saml)
    refused = await _patch(client, admin, created, idp_certificate=expired)
    assert refused.status_code == 400 and "expired" in refused.json()["detail"]
    assert (await _row(sessions, created)).idp_certificate == saml["idp_certificate"]


BAD_ISSUERS = ["idp.example.test", "ftp://idp.example.test", "https:///realm", "https://idp.example.test/?a=1",
               "https://idp.example.test/#top"]


@pytest.mark.parametrize("issuer", BAD_ISSUERS)
async def test_an_issuer_is_an_absolute_web_address(client, sessions, admin, issuer):
    refused = await client.post(CONFIGS, headers=auth(admin), json={**OIDC, "oidc_issuer": issuer})
    assert refused.status_code == 400 and "oidc_issuer" in refused.json()["detail"]
    assert await _rows(sessions, SSOConfiguration) == [] and await _rows(sessions, SecretRef) == []
    created = await _create(client, admin, OIDC)
    assert (await _patch(client, admin, created, oidc_issuer=issuer)).status_code == 400
    assert (await _row(sessions, created)).oidc_issuer == "https://idp.example.test/realm"


@pytest.mark.parametrize("role", ["AGENT", "DEVELOPER"])
@pytest.mark.xfail(strict=True, reason=(
    "BUG: create_sso_config and update_sso_config check role_mapping but not default_role, which the role preview of "
    "the same form refuses unless it is one of the five ranks"))
async def test_the_default_role_is_one_the_preview_accepts(client, sessions, admin, saml, role):
    created = await _create(client, admin, saml)
    preview = await client.post(
        f"{CONFIGS}/{created['id']}/preview-role", headers=auth(admin), json={"groups": [], "default_role": role})
    assert preview.status_code == 400
    assert (await _patch(client, admin, created, default_role=role)).status_code in (400, 422)
    assert (await client.post(CONFIGS, headers=auth(admin), json={**saml, "default_role": role})
            ).status_code in (400, 422)


# -- changing ---------------------------------------------------------------------


async def test_an_edit_changes_what_it_names_and_records_the_difference(client, sessions, admin, saml):
    created = await _create(client, admin, saml, link_existing_accounts_by_email=True)
    replacement = _pem(_certificate())
    edited = await _patch(
        client, admin, created, display_name="Okta", role_mapping={"leads": "QA_LEAD"}, idp_certificate=replacement,
        link_existing_accounts_by_email=None)
    assert edited.status_code == 200, edited.text
    row = await _row(sessions, created)
    assert (row.display_name, row.role_mapping, row.idp_certificate) == ("Okta", {"leads": "QA_LEAD"}, replacement)
    # Sending no choice keeps the stored one.
    assert (row.link_existing_accounts_by_email, row.idp_sso_url) == (True, saml["idp_sso_url"])
    detail = (await _last_event(sessions)).detail
    assert detail["display_name"] == {"old": "Corporate", "new": "Okta"}
    assert detail["idp_certificate"] == {"old": "(masked)", "new": "(masked)"}
    assert set(detail) == {"display_name", "role_mapping", "idp_certificate"}
    assert (await _patch(client, admin, created, display_name="Okta")).status_code == 200
    assert (await _last_event(sessions)).detail == {"no_changes": True}


async def test_a_moved_issuer_is_stored_like_a_new_one(client, sessions, admin):
    created = await _create(client, admin, OIDC)
    moved = await _patch(client, admin, created, oidc_issuer="https://login.example.test/tenant/")
    assert (moved.status_code, moved.json()["oidc_issuer"]) == (200, "https://login.example.test/tenant"), moved.text
    assert (await _last_event(sessions)).detail == {"oidc_issuer": {
        "old": "https://idp.example.test/realm", "new": "https://login.example.test/tenant"}}


async def test_an_edit_cannot_empty_a_field_the_directory_needs(client, sessions, admin, saml):
    created = await _create(client, admin, saml)
    for change in ({"idp_certificate": ""}, {"idp_certificate": None}, {"idp_entity_id": None},
                   {"idp_sso_url": None}, {"sp_entity_id": None}, {"sp_acs_url": None}):
        refused = await _patch(client, admin, created, display_name="Lost", **change)
        assert (refused.status_code, refused.json()["detail"]) == (400, f"{next(iter(change))} cannot be empty")
    for change in ({"idp_certificate": "junk"}, {"role_mapping": {"all": "SUPERUSER"}}):
        assert (await _patch(client, admin, created, display_name="Lost", **change)).status_code == 400
    oidc = await _create(client, admin, OIDC)
    for field in ("oidc_issuer", "oidc_client_id"):
        assert (await _patch(client, admin, oidc, display_name="Lost", **{field: None})).status_code == 400
    assert {r.display_name for r in await _rows(sessions, SSOConfiguration)} == {"Corporate", "Keycloak"}
    assert {e.event_type for e in await _rows(sessions, IdentityEvent)} == {"SSO_CONFIG_CREATED"}


@pytest.mark.parametrize("field", ["display_name", "default_role", "enforcement_mode", "is_active"])
@pytest.mark.xfail(strict=True, raises=IntegrityError, reason=(
    "BUG: SSOConfigUpdate accepts null for columns that are NOT NULL; only link_existing_accounts_by_email reads it as "
    "'keep the stored value', so a null anywhere else is a 500"))
async def test_a_null_for_a_required_setting_is_not_an_internal_error(client, admin, saml, field):
    created = await _create(client, admin, saml)
    assert (await _patch(client, admin, created, **{field: None})).status_code in (200, 400, 422)


async def test_a_new_client_secret_replaces_the_stored_one_of_an_oidc_directory_only(client, sessions, admin, saml):
    oidc, other = await _create(client, admin, OIDC), await _create(client, admin, saml)
    changed = await _patch(client, admin, oidc, oidc_client_secret="another-example")
    assert (changed.status_code, changed.json()["oidc_client_secret_set"]) == (200, True)
    assert await _secret(sessions, oidc) == "another-example"
    assert "another-example" not in str((await _last_event(sessions)).detail)
    ignored = await _patch(client, admin, other, oidc_client_secret="another-example")
    assert (ignored.status_code, ignored.json()["oidc_client_secret_set"]) == (200, False)
    assert await _secret(sessions, other) is None


async def test_switching_a_directory_on_switches_the_other_one_off(client, sessions, admin, saml):
    first, second = await _create(client, admin, saml), await _create(client, admin, OIDC)

    async def _active():
        return [str(r.id) for r in await _rows(sessions, SSOConfiguration) if r.is_active]

    assert (await _patch(client, admin, first, is_active=True)).json()["is_active"] is True
    assert await _active() == [first["id"]]
    assert (await _patch(client, admin, second, is_active=True)).status_code == 200
    assert await _active() == [second["id"]]
    assert (await _last_event(sessions)).detail["deactivated_other_configs"] == 1
    # Editing either one without switching it on leaves the active one as it is.
    for config, change in ((first, {"display_name": "Renamed"}), (second, {"is_active": True, "group_attribute": "g"})):
        assert (await _patch(client, admin, config, **change)).status_code == 200
        assert "deactivated_other_configs" not in (await _last_event(sessions)).detail
        assert await _active() == [second["id"]]
    assert (await _patch(client, admin, second, is_active=False)).status_code == 200
    assert await _active() == []


# -- deleting, and everyone who may not -------------------------------------------


async def test_deleting_a_directory_destroys_its_client_secret(client, sessions, admin, saml):
    gone, kept = await _create(client, admin, OIDC), await _create(client, admin, OIDC, display_name="Second")
    path = f"{CONFIGS}/{gone['id']}"
    assert (await client.delete(path, headers=auth(admin))).status_code == 204
    assert [str(r.id) for r in await _rows(sessions, SSOConfiguration)] == [kept["id"]]
    secrets = {s.key_name: (s.encrypted_value, s.rotation_status) for s in await _rows(sessions, SecretRef)}
    assert secrets[gone["id"]] == (None, "expired")
    assert await _secret(sessions, kept) == OIDC["oidc_client_secret"]
    event = await _last_event(sessions)
    assert (event.event_type, event.actor_id, event.detail) == (
        "SSO_CONFIG_DELETED", admin.id, {"display_name": "Keycloak"})
    for method, body in (("GET", None), ("PATCH", {"display_name": "Back"}), ("DELETE", None)):
        assert (await client.request(method, path, headers=auth(admin), json=body)).status_code == 404


@pytest.mark.parametrize("role", [r for r in UserRole if r not in (UserRole.ADMIN, UserRole.AGENT)], ids=str)
async def test_only_an_administrator_reads_or_changes_directories(client, sessions, admin, saml, role):
    created = await _create(client, admin, saml)
    caller, path = await make_user(sessions, role), f"{CONFIGS}/{created['id']}"
    for method, url, body in (
        ("GET", CONFIGS, None), ("GET", path, None), ("POST", CONFIGS, OIDC),
        ("PATCH", path, {"is_active": True}), ("DELETE", path, None),
    ):
        assert (await client.request(method, url, headers=auth(caller), json=body)).status_code == 403
        assert (await client.request(method, url, json=body)).status_code == 401
    [row] = await _rows(sessions, SSOConfiguration)
    assert (str(row.id), row.is_active) == (created["id"], False)
