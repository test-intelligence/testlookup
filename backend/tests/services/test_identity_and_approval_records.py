# ruff: noqa: F811 - pytest fixtures imported from the single-logout and Vault tests are requested by name
"""What the identity, key and approval services accept, keep and write down.

A single logout ends a person's sessions, so a request is trusted only when the configured identity provider signed
it, with an algorithm that fits its key and at a size that can be read. A person who leaves a directory group loses
what the group gave and nothing else. Two administrators who decide at the same moment leave one setting and a true
audit. A stored credential survives a key rotation, and its old value goes when it becomes a Vault reference. A
write that failed after its approval is recorded once and can never be sent again.
"""
from __future__ import annotations

import base64
import uuid
import zlib
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import parse_qs, quote, urlsplit

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.x509.oid import NameOID
from fastapi import HTTPException
from sqlalchemy import delete, select, text
from sqlalchemy.exc import IntegrityError

from app.core import credential_context
from app.core.config import settings
from app.models.postgres import (
    AppSetting,
    McpWriteApproval,
    Project,
    ProjectMember,
    SCIMGroup,
    SCIMGroupMapping,
    SCIMGroupMember,
    SecretRef,
    SettingsAuditLog,
    User,
)
from app.services import mcp_write_approval_service as approvals
from app.services import saml_slo, scim_delete_setting, secret_service
from app.services.mcp_write_approval_service import ApprovalRefused
from app.services.scim_group_service import reconcile_user
from tests.agents.agent_sqlite import aware_datetimes, sqlite_sessions
from tests.regression.test_saml_slo import (  # noqa: F401 - the fixtures are used by name
    _get,
    _redirect_query,
    _request_xml,
    idp,
    route,
)
from tests.regression.test_vault_secret_references import fake  # noqa: F401 - the fixture is used by name

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
MINUTE = timedelta(minutes=1)
MORE = "http://www.w3.org/2001/04/xmldsig-more#"
LIMIT = 200_000


@pytest.fixture
async def world(monkeypatch):
    """The settings, membership and approval tables, with one administrator."""
    aware_datetimes(monkeypatch)
    async with sqlite_sessions(
        User, Project, ProjectMember, SCIMGroup, SCIMGroupMember, SCIMGroupMapping, AppSetting, SettingsAuditLog,
        SecretRef, McpWriteApproval,
    ) as sessions:
        yield SimpleNamespace(sessions=sessions, admin=await _add_user(sessions, "ada", full_name="Ada Lovelace"))


async def _add_user(sessions, name, **values):
    user = User(id=uuid.uuid4(), email=f"{name}@example.com", username=name, hashed_password="x", role="VIEWER",
                is_active=True, **values)
    return await _add(sessions, user)


async def _add(sessions, *rows):
    async with sessions() as db:
        db.add_all(rows)
        await db.commit()
    return rows[0]


async def _rows(world, model, *where):
    async with world.sessions() as db:
        return list((await db.execute(select(model).where(*where))).scalars())


# ── single logout: who may end a person's sessions ───────────────────────────


def _provider(key):
    """The key an identity provider signs with, and the certificate the administrator configured for it."""
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "idp")])
    certificate = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                   .serial_number(7).not_valid_before(NOW - timedelta(days=1)).not_valid_after(NOW + timedelta(days=1))
                   .sign(key, hashes.SHA256()))
    return SimpleNamespace(key=key, certificate=certificate.public_bytes(serialization.Encoding.PEM).decode())


@pytest.fixture(scope="module")
def curve():
    return _provider(ec.generate_private_key(ec.SECP256R1()))


@pytest.fixture(scope="module")
def modulus():
    return _provider(rsa.generate_private_key(public_exponent=65537, key_size=2048))


def _signed(provider, payload, algorithm) -> str:
    """The logout address a provider sends: ``payload`` is the SAMLRequest value, signed exactly as it stands."""
    query = f"SAMLRequest={quote(payload, safe='')}&RelayState=rs-1&SigAlg={quote(MORE + algorithm, safe='')}"
    digest = {"sha256": hashes.SHA256(), "sha384": hashes.SHA384(), "sha512": hashes.SHA512()}[algorithm[-6:]]
    how = (padding.PKCS1v15(), digest) if isinstance(provider.key, rsa.RSAPrivateKey) else (ec.ECDSA(digest),)
    signature = base64.b64encode(provider.key.sign(query.encode(), *how)).decode()
    return f"{query}&Signature={quote(signature, safe='')}"


def _packed(xml: bytes) -> str:
    deflate = zlib.compressobj(9, zlib.DEFLATED, -15)
    return base64.b64encode(deflate.compress(xml) + deflate.flush()).decode()


def _verified(query, provider):
    return saml_slo.verify_logout_request(binding="redirect", idp_certificate_pem=provider.certificate, raw_query=query)


@pytest.mark.parametrize("digest", ["sha256", "sha384", "sha512"])
def test_a_provider_with_an_elliptic_curve_key_can_sign_a_person_out(curve, digest):
    query = _signed(curve, _packed(_request_xml(name_id="dana@example.test")), f"ecdsa-{digest}")
    assert _verified(query, curve)["name_id"] == "dana@example.test"

    stranger = _provider(ec.generate_private_key(ec.SECP256R1()))
    for changed, provider in ((query.replace("RelayState=rs-1", "RelayState=rs-2"), curve), (query, stranger)):
        with pytest.raises(ValueError, match="does not verify"):
            _verified(changed, provider)


def test_an_algorithm_the_certificates_key_cannot_use_is_refused(curve, modulus):
    # Naming the other family must not skip the check: anyone can write a SigAlg.
    for provider, algorithm in ((curve, "rsa-sha256"), (modulus, "ecdsa-sha256")):
        with pytest.raises(ValueError, match="does not match the IdP certificate's key"):
            _verified(_signed(provider, _packed(_request_xml()), algorithm), provider)


@pytest.mark.parametrize("make, why", [
    (lambda p: "RelayState=rs-1&SigAlg=any&Signature=any", "no SAMLRequest"),
    (lambda p: _signed(p, _packed(_request_xml()), "rsa-sha256").partition("&Signature=")[0] + "&Signature=n%2Aw", "not base64"),
    (lambda p: _signed(p, "n*w", "rsa-sha256"), "not DEFLATE"),
    (lambda p: _signed(p, base64.b64encode(_request_xml()).decode(), "rsa-sha256"), "not DEFLATE"),
    (lambda p: _signed(p, _packed(_request_xml()[:-9]), "rsa-sha256"), "malformed LogoutRequest"),
    (lambda p: _signed(p, _packed(b'<!DOCTYPE a [<!ENTITY b "c">]><a>&b;</a>'), "rsa-sha256"), "malformed LogoutRequest"),
    (lambda p: _signed(p, _packed(_request_xml().replace(b"tRequest", b"tResponse")), "rsa-sha256"), "not a LogoutRequest"),
    (lambda p: _signed(p, _packed(_request_xml(name_id="  ")), "rsa-sha256"), "no NameID"),
], ids=["nothing sent", "unreadable signature", "not base64", "not packed", "cut short", "entity", "a response", "nobody named"])
def test_a_signed_request_that_cannot_be_read_ends_no_session(modulus, make, why):
    with pytest.raises(ValueError, match=why):
        _verified(make(modulus), modulus)


def test_a_request_beyond_the_size_limit_is_refused_even_when_it_is_signed(modulus):
    def of(size):
        return _packed(_request_xml(name_id="d" * (size - len(_request_xml(name_id="")))))

    # 200 KB of XML pack into a few hundred bytes, so the limit holds for what comes out as well as for what is sent.
    assert _verified(_signed(modulus, of(LIMIT), "rsa-sha256"), modulus)["name_id"].strip("d") == ""
    for payload in (of(LIMIT + 1), of(50 * LIMIT), "A" * (LIMIT + 4)):
        with pytest.raises(ValueError, match="too large"):
            _verified(_signed(modulus, payload, "rsa-sha256"), modulus)
    with pytest.raises(ValueError, match="not DEFLATE"):  # exactly at the limit it is read, and is not a request
        _verified(_signed(modulus, "A" * LIMIT, "rsa-sha256"), modulus)
    # A stranger's request is refused for its signature, before it is unpacked.
    with pytest.raises(ValueError, match="does not verify"):
        _verified(_signed(_provider(rsa.generate_private_key(public_exponent=65537, key_size=2048)), of(50 * LIMIT),
                          "rsa-sha256"), modulus)


@pytest.mark.parametrize("request_, why", [
    ({"binding": "post", "form_saml_request": None}, "missing or oversized"),
    ({"binding": "post", "form_saml_request": "A" * (LIMIT + 4)}, "missing or oversized"),
    ({"binding": "post", "form_saml_request": "n*w"}, "not base64"),
    ({"binding": "soap"}, "unknown binding"),
    ({"binding": "redirect", "idp_certificate_pem": " "}, "no IdP certificate"),
], ids=["nothing posted", "too large", "not base64", "another binding", "no certificate"])
def test_what_cannot_be_checked_is_refused(modulus, request_, why):
    with pytest.raises(ValueError, match=why):
        saml_slo.verify_logout_request(**{"idp_certificate_pem": modulus.certificate, **request_})


@pytest.mark.parametrize("again", ["RelayState=other", "Relay%53tate=other", "SAMLRequest=other", "Sig%41lg=other"])
def test_a_signed_request_with_a_value_sent_twice_is_refused(modulus, again):
    # Encoded or not, it is the same name, and a reader further on may take the other value.
    query = _signed(modulus, _packed(_request_xml()), "rsa-sha256")
    for doubled in (f"{query}&{again}", f"{again}&{query}"):
        with pytest.raises(ValueError, match="is sent twice"):
            _verified(doubled, modulus)
    assert _verified(f"{query}&another=value", modulus)["name_id"]


async def test_only_a_return_state_the_provider_signed_goes_back_to_it(route, idp):
    query = _redirect_query(_request_xml(), idp[0], relay="signed-state")
    try:
        answer = await route.sso.saml_single_logout(_get(f"{query}&RelayState=added-later"), db=route.db)
    except HTTPException as refused:
        assert refused.status_code == 400  # refusing the doubled parameter is as good
        return
    assert parse_qs(urlsplit(answer.headers["location"]).query)["RelayState"] == ["signed-state"]


# ── directory groups: what a person keeps when they leave one ────────────────


async def test_leaving_a_group_takes_back_what_it_gave_and_nothing_else(world):
    person, colleague = await _add_user(world.sessions, "dana"), await _add_user(world.sessions, "eli")
    given, led, by_hand, unmapped = (uuid.uuid4() for _ in range(4))
    group = SCIMGroup(id=uuid.uuid4(), display_name="payments", authority_key="instance")
    await _add(
        world.sessions, group, *(Project(id=p, name=p.hex, slug=p.hex) for p in (given, led, by_hand, unmapped)),
        *(SCIMGroupMember(group_id=group.id, user_id=user.id) for user in (person, colleague)),
        *(SCIMGroupMapping(group_id=group.id, project_id=p, project_role=role)
          for p, role in ((given, "TESTER"), (led, "QA_LEAD"), (by_hand, "QA_LEAD"))),
        ProjectMember(user_id=person.id, project_id=by_hand, role="VIEWER"),
        ProjectMember(user_id=person.id, project_id=unmapped, role="TESTER"),
    )

    async def reconcile(user):
        changes = []
        async with world.sessions() as db:
            counts = await reconcile_user(db, user.id, changes)
            await db.commit()
        members = await _rows(world, ProjectMember, ProjectMember.user_id == user.id)
        return counts, set(changes), {(m.project_id, m.role, m.source) for m in members}

    manual = {(by_hand, "VIEWER", None), (unmapped, "TESTER", None)}
    from_group = {(given, "TESTER", "scim:payments"), (led, "QA_LEAD", "scim:payments")}
    counts, _, members = await reconcile(person)
    # The group would make them a lead there, but a person decided on VIEWER: that stands.
    assert members == manual | from_group
    assert counts == {"added": 2, "updated": 0, "removed": 0, "kept_manual": 1}
    _, _, theirs = await reconcile(colleague)
    assert theirs == from_group | {(by_hand, "QA_LEAD", "scim:payments")}

    async with world.sessions() as db:
        await db.execute(delete(SCIMGroupMember).where(SCIMGroupMember.user_id == person.id))
        await db.commit()
    counts, changes, members = await reconcile(person)
    assert members == manual
    assert counts == {"added": 0, "updated": 0, "removed": 2, "kept_manual": 0}
    # The project's activity says which role was lost, not only that somebody left.
    assert changes == {("member.removed", given, person.id, "TESTER"), ("member.removed", led, person.id, "QA_LEAD")}
    assert (await reconcile(colleague))[2] == theirs
    assert await reconcile(person) == ({"added": 0, "updated": 0, "removed": 0, "kept_manual": 0}, set(), manual)


# ── "what a SCIM delete does": two administrators at once ────────────────────


def _another_first_write(monkeypatch, world, winner, value):
    """The other administrator's first write lands between this one's read and this one's insert."""
    read = scim_delete_setting._locked_row
    pending = [AppSetting(key=scim_delete_setting.APP_SETTINGS_KEY, value=value, updated_by=winner.id)]

    async def locked_row(db):
        row = await read(db)
        if pending:
            await _add(world.sessions, pending.pop())
        return row

    monkeypatch.setattr(scim_delete_setting, "_locked_row", locked_row)


async def _choose(world, action, actor):
    async with world.sessions() as db:
        change = await scim_delete_setting.set_action(db, action, actor)
        await db.commit()
    return change


@pytest.mark.parametrize("theirs, change, written_by_us", [
    ({"action": "erase"}, ("erase", "erase"), False),
    ({"action": "deactivate"}, ("deactivate", "erase"), True),  # they chose to erase and took it back
    ({"action": "shred"}, ("deactivate", "erase"), True),       # unreadable: counts as deactivate, is replaced
], ids=["same choice", "the other choice", "unreadable"])
async def test_two_first_choices_made_at_once_leave_one_setting_and_a_true_audit(
        world, monkeypatch, theirs, change, written_by_us):
    winner = await _add_user(world.sessions, "grace")
    _another_first_write(monkeypatch, world, winner, theirs)
    assert await _choose(world, "erase", world.admin) == change

    [setting] = await _rows(world, AppSetting)
    assert (setting.value, setting.updated_by) == ({"action": "erase"}, world.admin.id if written_by_us else winner.id)
    audited = [(a.setting_key, a.action, a.actor_id, a.changed_fields) for a in await _rows(world, SettingsAuditLog)]
    assert audited == [("scim_delete_action", "updated", world.admin.id, ["action"])] * written_by_us


async def test_a_first_choice_that_cannot_be_stored_is_not_reported_as_saved(world):
    async with world.sessions() as db:
        await db.execute(text("PRAGMA foreign_keys = ON"))
    gone = SimpleNamespace(id=uuid.uuid4(), username="gone")  # their account was removed while the page was open
    with pytest.raises(IntegrityError):
        await _choose(world, "erase", gone)
    assert (await _rows(world, AppSetting), await _rows(world, SettingsAuditLog)) == ([], [])
    async with world.sessions() as db:
        assert await scim_delete_setting.get_action(db) == "deactivate"


async def test_the_setting_names_its_last_writer_when_there_is_one(world):
    nameless = await _add_user(world.sessions, "grace")
    setting = await _add(world.sessions, AppSetting(key=scim_delete_setting.APP_SETTINGS_KEY, value={"action": "erase"}))
    for writer, shown in ((None, None), (uuid.uuid4(), None), (world.admin.id, "Ada Lovelace"), (nameless.id, "grace")):
        async with world.sessions() as db:
            (await db.get(AppSetting, setting.key)).updated_by = writer
            await db.commit()
            answer = await scim_delete_setting.read_setting(db)
        assert (answer.action, answer.updated_by_display) == ("erase", shown)


# ── stored credentials: references and key rotation ──────────────────────────

SCOPE, NAME = "integrations_config", "jira_api_token"
OLD_KEY, NEW_KEY = "a" * 32, "b" * 32


@pytest.fixture
def keys(monkeypatch):
    """Starts the application again with these encryption keys."""
    def use(current, previous=None, env="production"):
        monkeypatch.setattr(settings, "APP_SECRET_KEY", current)
        monkeypatch.setattr(settings, "APP_SECRET_KEY_PREVIOUS", previous)
        monkeypatch.setattr(settings, "APP_ENV", env)
        secret_service.reset_fernet_cache()

    yield use
    secret_service.reset_fernet_cache()


async def _store(world, value, name=NAME, scope=SCOPE, actor=None, **options):
    async with world.sessions() as db:
        shown = await secret_service.store_secret(db, scope, name, value, actor, **options)
        await db.commit()
    return shown


async def _read(world, name=NAME, scope=SCOPE):
    async with world.sessions() as db:
        return await secret_service.read_secret(db, scope, name)


async def test_a_value_that_becomes_a_reference_is_read_from_vault_and_no_longer_stored(world, keys, fake):
    keys(NEW_KEY)
    path = "vault:testlookup/a-team-with-a-long-name/integrations/jira#api_token"
    fake.vault_kv[path[6:].partition("#")[0]] = {"api_token": "held-in-vault"}
    for name, scope in ((NAME, SCOPE), ("splunk_api_token", SCOPE), (NAME, "another_scope")):
        await _store(world, f"typed-in-{name}-{scope}", name, scope)

    shown = await _store(world, path, actor=world.admin.id, allow_reference=True)
    row, *more = await _rows(world, SecretRef, SecretRef.scope == SCOPE, SecretRef.key_name == NAME)
    assert (more, row.provider, row.external_ref, row.updated_by) == ([], "vault", path, world.admin.id)
    assert row.encrypted_value is None  # the old value cannot be recovered from the database
    assert shown == row.masked_value == path[:50]  # the column holds 50 characters; the reference is kept whole
    assert await _read(world) == "held-in-vault"
    assert (await _read(world, "splunk_api_token"), await _read(world, scope="another_scope")) == (
        f"typed-in-splunk_api_token-{SCOPE}", f"typed-in-{NAME}-another_scope")


async def test_a_reference_brings_back_a_credential_that_was_removed(world, keys, fake):
    keys(NEW_KEY)
    await _store(world, "typed-in")
    async with world.sessions() as db:
        assert await secret_service.expire_secret(db, SCOPE, NAME)
        await db.commit()
        assert await secret_service.get_masked(db, SCOPE, NAME) is None
    assert await _read(world) is None
    await _store(world, "vault:testlookup/jira#api_token", allow_reference=True)
    assert await _read(world) == "fake-jira-token"
    async with world.sessions() as db:
        assert await secret_service.get_masked(db, SCOPE, NAME) == "vault:testlookup/jira#api_token"


async def test_stored_values_stay_readable_through_a_key_rotation(world, keys):
    keys(OLD_KEY)
    await _store(world, "stored-before")
    keys(NEW_KEY, previous=OLD_KEY)
    assert await _read(world) == "stored-before"
    await _store(world, "stored-after", "slack_bot_token")
    keys(NEW_KEY)  # the old key is dropped: what was written since the rotation does not depend on it
    assert (await _read(world, "slack_bot_token"), await _read(world)) == ("stored-after", None)


@pytest.mark.parametrize("key, env", [
    ("", "development"), ("", "production"),
    ("change-me-in-production", "production"), ("k" * 15, "production"), ("k" * 15, "staging"),
], ids=["none", "none in production", "the default", "too short", "too short on staging"])
async def test_nothing_is_stored_under_a_key_that_protects_nothing(world, keys, key, env):
    keys(key, env=env)
    with pytest.raises(RuntimeError, match="APP_SECRET_KEY"):
        await _store(world, "typed-in")
    assert await _rows(world, SecretRef) == []
    with pytest.raises(RuntimeError, match="APP_SECRET_KEY"):  # not "no such credential"
        secret_service.decrypt_value("anything")


@pytest.mark.parametrize("key, env", [("k" * 16, "production"), ("k" * 15, "development")])
async def test_the_shortest_allowed_key_works(world, keys, key, env):
    keys(key, env=env)
    await _store(world, "typed-in")
    assert await _read(world) == "typed-in"


# ── approved writes: one attempt, one record ─────────────────────────────────

ASSISTANT = uuid.uuid4()  # the API key that proposed the write
RUN = str(uuid.uuid4())


def _signed_in_with(key):
    credential_context.bind(credential_context.KIND_API_KEY, key, scope_identity=f"key:{key}")


@pytest.fixture
def clock(monkeypatch):
    monkeypatch.setattr(approvals, "_now", lambda: NOW)


async def _approval(world, status="consumed", **values):
    """A public report link that a reviewer approved and the assistant is about to create."""
    _signed_in_with(ASSISTANT)
    return await _add(world.sessions, McpWriteApproval(**{**dict(
        id=uuid.uuid4(), project_id=uuid.uuid4(), action="report.share", argument_digest="a" * 64, state_digest="b" * 64,
        arguments={"run_id": RUN, "expiry_days": 7, "layout": "executive"}, proposed_by_id=world.admin.id,
        proposer_credential_kind="api_key", proposer_credential_id=ASSISTANT,
        proposer_scope_digest=credential_context.scope_digest(), status=status, approved_by_id=uuid.uuid4(),
        approved_scope_digest="d" * 64, approved_at=NOW - MINUTE, consumed_at=NOW, expires_at=NOW + 4 * MINUTE,
    ), **values}))


async def _report_failure(world, row, request_id=None):
    async with world.sessions() as db:
        await approvals.record_execution(
            db, approval_id=row.id, succeeded=False, backend_request_id=request_id, user=world.admin)
        await db.commit()


async def _state(world, row):
    [now] = await _rows(world, McpWriteApproval, McpWriteApproval.id == row.id)
    return now.status, now.executed_at, now.arguments, now.backend_request_id


async def _audited(world):
    return [(a.setting_key, a.action, a.actor_id, a.after_value["status"], a.after_value["action"],
             a.after_value["argument_digest"]) for a in await _rows(world, SettingsAuditLog)]


async def test_a_write_that_failed_is_recorded_once_and_loses_its_arguments(world, clock, monkeypatch):
    row, untouched = await _approval(world), await _approval(world)
    await _report_failure(world, row, "req-1.a:b_c")
    recorded = ("failed", NOW, {}, "req-1.a:b_c")
    audit = [(f"mcp_approval:{row.id}", "failed", world.admin.id, "failed", "report.share", "a" * 64)]
    assert (await _state(world, row), await _audited(world)) == (recorded, audit)

    # The assistant did not get our answer and reports the failure again.
    monkeypatch.setattr(approvals, "_now", lambda: NOW + MINUTE)
    await _report_failure(world, row, "req-2")
    assert (await _state(world, row), await _audited(world)) == (recorded, audit)
    assert await _state(world, untouched) == ("consumed", None, row.arguments, None)


@pytest.mark.parametrize("request_id, kept", [
    ("r" * 128, "r" * 128), ("r" * 129, None), ("two words", None), ("line\n", None), ("", None), (17, None), (None, None),
])
async def test_an_unusable_request_id_is_dropped_and_the_failure_is_still_recorded(world, clock, request_id, kept):
    row = await _approval(world)
    await _report_failure(world, row, request_id)
    assert await _state(world, row) == ("failed", NOW, {}, kept)


@pytest.mark.parametrize("status", ["pending", "approved", "rejected"])
async def test_a_write_that_was_never_sent_cannot_be_recorded_as_failed(world, clock, status):
    row = await _approval(world, status)
    with pytest.raises(ApprovalRefused) as refused:
        await _report_failure(world, row, "req-1")
    assert (refused.value.code, refused.value.status_code) == ("approval_not_consumed", 409)
    # The reviewer's decision is still open, with the arguments they are looking at.
    assert (await _state(world, row), await _audited(world)) == ((status, None, row.arguments, None), [])


async def test_only_the_credential_that_proposed_a_write_reports_on_it(world, clock):
    row = await _approval(world)
    _signed_in_with(uuid.uuid4())  # another API key of the same person
    with pytest.raises(ApprovalRefused) as refused:
        await _report_failure(world, row, "req-1")
    assert (refused.value.code, refused.value.status_code) == ("approval_not_found", 404)
    assert (await _state(world, row), await _audited(world)) == (("consumed", None, row.arguments, None), [])


async def _execute(world, row, action="report.share"):
    async with world.sessions() as db:
        try:
            await approvals.enforce_execution(
                db, approval_id=row.id, action=action, arguments=row.arguments, user=world.admin)
        except ApprovalRefused as refused:
            await db.commit()  # as the route does: the attempt is kept as evidence
            return refused.code, refused.status_code


async def test_an_approval_whose_write_failed_can_never_be_sent_again(world, clock):
    row = await _approval(world)
    await _report_failure(world, row)
    assert await _execute(world, row) == ("approval_replayed", 409)
    assert (await _state(world, row))[0] == "failed"
    assert [(action, status) for _, action, _, status, _, _ in await _audited(world)] == [
        ("failed", "failed"), ("replayed", "failed")]


async def test_an_approval_for_one_action_does_not_allow_another(world, clock):
    row = await _approval(world)
    assert await _execute(world, row, action="release.evaluate") == ("approval_action_mismatch", 409)
    assert (await _state(world, row), await _audited(world)) == (("consumed", None, row.arguments, None), [])


async def test_asking_for_a_used_approval_again_leaves_a_trace(world):
    async with world.sessions() as db:
        for status in ("pending", "approved", "rejected", "consumed", "executed", "failed"):
            approvals.audit_replay_poll(db, await _approval(world, status), world.admin)
        await db.commit()
    assert {(action, status) for _, action, _, status, _, _ in await _audited(world)} == {
        ("replayed", "consumed"), ("replayed", "executed"), ("replayed", "failed")}


@pytest.mark.parametrize("gap", [
    {}, {"status": "pending"}, {"status": "rejected"}, {"approved_by_id": None}, {"approved_at": None},
    {"approved_scope_digest": None}, {"approved_scope_digest": "D" * 64},
], ids=["complete", "undecided", "rejected", "nobody approved", "no time", "no session", "damaged session"])
async def test_an_approval_that_names_no_reviewer_cannot_be_used(world, gap):
    row = await _approval(world, **{"status": "approved", **gap})
    refusal = approvals.consume_refusal(row, action=row.action, argument_digest=row.argument_digest,
                                        receipt=approvals._receipt(row), now=NOW)
    assert refusal == ("approval_not_approved" if gap else None)


# ── approved writes: what a reviewer can be shown, and the second factor ─────


def _nested(levels):
    return [_nested(levels - 1)] if levels else "value"


ENVELOPE = len('{"payload":""}')


@pytest.mark.parametrize("payload", [
    _nested(7), "x" * (approvals.MAX_ARGUMENT_BYTES - ENVELOPE), {"share": 0.5, "none": None, "flag": True},
], ids=["deepest", "largest", "plain values"])
def test_arguments_within_the_limits_are_kept_as_they_were_sent(payload):
    kept, digest = approvals.canonical_arguments("agent.invoke", {"payload": payload})
    assert kept == {"payload": payload}
    assert digest != approvals.canonical_arguments("agent.invoke", {"payload": "something else"})[1]


@pytest.mark.parametrize("action, arguments, refusal", [
    ("report.unshare", {}, ("action_not_supported", 422)),
    ("report.share", [RUN], ("arguments_invalid", 422)),
    ("agent.invoke", {"payload": {"share": float("nan")}}, ("argument_number_invalid", 422)),
    ("agent.invoke", {"payload": [float("-inf")]}, ("argument_number_invalid", 422)),
    ("agent.invoke", {"payload": {7: "seven"}}, ("argument_key_invalid", 422)),
    ("agent.invoke", {"payload": NOW}, ("argument_type_invalid", 422)),
    ("agent.invoke", {"payload": _nested(8)}, ("arguments_too_deep", 422)),
    ("agent.invoke", {"payload": "x" * (approvals.MAX_ARGUMENT_BYTES - ENVELOPE + 1)}, ("arguments_too_large", 413)),
    # Two bytes a letter: fewer characters than the limit, more bytes.
    ("agent.invoke", {"payload": "ä" * (approvals.MAX_ARGUMENT_BYTES // 2)}, ("arguments_too_large", 413)),
], ids=["no such action", "a list", "not a number", "infinite", "numbered key", "a date", "too deep", "too large",
        "wide letters"])
def test_arguments_that_could_not_be_reviewed_as_sent_are_refused(action, arguments, refusal):
    with pytest.raises(ApprovalRefused) as refused:
        approvals.canonical_arguments(action, arguments)
    assert (refused.value.code, refused.value.status_code) == refusal


async def _confirm(world, reviewer, code="123456"):
    async with world.sessions() as db:
        user = await db.get(User, reviewer.id)
        with pytest.raises(ApprovalRefused) as refused:
            await approvals.require_fresh_factor(db, user, code=code, recovery_code=None, ip_address=None)
        await db.commit()
        return (refused.value.code, refused.value.status_code), user.failed_login_attempts


async def test_a_locked_reviewer_cannot_approve_until_the_lock_ends(world):
    later, earlier = datetime.now(timezone.utc) + timedelta(days=1), datetime.now(timezone.utc) - timedelta(days=1)
    locked = await _add_user(world.sessions, "grace", mfa_enabled=True, locked_until=later, failed_login_attempts=5)
    assert await _confirm(world, locked) == (("approval_factor_locked", 429), 5)
    freed = await _add_user(world.sessions, "edsger", mfa_enabled=False, locked_until=earlier, failed_login_attempts=5)
    assert (await _confirm(world, freed))[0] == ("approval_mfa_required", 403)


@pytest.mark.parametrize("enrolled", [False, True], ids=["no seed", "a seed the key cannot open"])
async def test_a_factor_that_cannot_be_checked_is_our_fault_not_a_wrong_code(world, keys, enrolled):
    reviewer = await _add_user(world.sessions, "grace", mfa_enabled=True, failed_login_attempts=0)
    if enrolled:
        keys(OLD_KEY)
        await _store(world, "a-seed", str(reviewer.id), approvals.mfa_service.TOTP_SECRET_SCOPE)
    keys(NEW_KEY)
    # Counted as a wrong code, five tries would lock out a reviewer who typed the right one.
    assert await _confirm(world, reviewer) == (("approval_factor_unavailable", 503), 0)
