"""``/api/v1/settings``: the mail relay, the AI page, re-embedding, storage badges, the change log and health rows.

The relay is ``aiosmtplib.send`` replaced on the router; the broker is each task's ``apply_async``. The document store
is down unless a test brings it up: saving the storage settings answers with the badges, which ask it for a sign of life.
"""
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import event, select

from app.core.config import settings
from app.models.postgres import AppSetting, FeatureFlag, IntegrationHealthCheck, SecretRef, SettingsAuditLog, UserRole
from app.routers import app_settings as routes
from app.services.ml.classifier import MLClassifier
from app.worker import tasks
from tests.routers.deployed_app import deployed_app
from tests.routers.router_app import auth, database, make_user, save

SETTINGS = "/api/v1/settings"
RELAY = {"enabled": True, "host": "mail.example.test", "port": 587, "user": "relay-user",
         "from_address": "noreply@example.test", "implicit_tls": False}


@pytest.fixture
async def sessions():
    async with database(FeatureFlag, IntegrationHealthCheck) as maker:

        @event.listens_for(maker.kw["bind"].sync_engine, "connect")
        def _split_part(connection, _record):  # PostgreSQL's: the nth part, or an empty text
            connection.create_function("split_part", 3, lambda text, by, n: (text.split(by) + [""] * n)[n - 1])

        yield maker


def _answers(up):
    return AsyncMock(return_value={"ok": 1}) if up else AsyncMock(side_effect=ConnectionError("down"))


def _document_store(monkeypatch, up):
    monkeypatch.setattr("app.db.mongo.get_mongo_db", lambda: SimpleNamespace(command=_answers(up)))


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    _document_store(monkeypatch, up=False)
    async with deployed_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def people(sessions):
    return {role: await make_user(sessions, role) for role in (UserRole.ADMIN, UserRole.QA_LEAD, UserRole.QA_ENGINEER)}


@pytest.fixture
def admin(people):
    return auth(people[UserRole.ADMIN])


@pytest.fixture
def lead(people):
    return auth(people[UserRole.QA_LEAD])


async def _rows(sessions, model):
    async with sessions() as db:
        return (await db.execute(select(model))).scalars().all()


async def _stored(sessions, key) -> dict | None:
    async with sessions() as db:
        row = await db.get(AppSetting, key)
        return None if row is None else row.value


# -- the mail relay -----------------------------------------------------------------------------


@pytest.fixture
def relay(monkeypatch):
    """What the relay was handed; an exception put in ``answer`` is what it replies with."""
    box = SimpleNamespace(sent=[], answer=None)

    async def _send(message, **options):
        box.sent.append((message, options))
        if box.answer is not None:
            raise box.answer

    monkeypatch.setattr(routes, "aiosmtplib", SimpleNamespace(send=_send))
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", False)
    return box


async def test_a_second_save_changes_the_relay_and_keeps_the_password_out_of_sight(client, sessions, admin, lead):
    await client.put(f"{SETTINGS}/smtp", json={**RELAY, "password": "spoken word"}, headers=admin)
    saved = await client.put(f"{SETTINGS}/smtp", json={**RELAY, "host": "mail2.example.test"}, headers=admin)
    read = await client.get(f"{SETTINGS}/smtp", headers=lead)

    assert saved.json() == read.json()
    assert (read.json()["host"], read.json()["password_set"]) == ("mail2.example.test", True)
    stored = await _stored(sessions, "smtp_config")
    assert stored["host"] == "mail2.example.test" and "password" not in stored
    (secret,) = await _rows(sessions, SecretRef)
    assert "spoken word" not in secret.encrypted_value + read.text
    changes = {((r.before_value or {}).get("host"), r.after_value["host"]) for r in await _rows(sessions, SettingsAuditLog)}
    assert changes == {(None, "mail.example.test"), ("mail.example.test", "mail2.example.test")}


async def test_a_lead_reads_the_relay_but_does_not_change_it(client, sessions, people, lead):
    assert (await client.put(f"{SETTINGS}/smtp", json=RELAY, headers=lead)).status_code == 403
    engineer = auth(people[UserRole.QA_ENGINEER])
    assert (await client.get(f"{SETTINGS}/smtp", headers=engineer)).status_code == 403
    assert (await client.post(f"{SETTINGS}/smtp/test", headers=engineer)).status_code == 403
    assert await _stored(sessions, "smtp_config") is None


async def test_the_test_email_goes_to_the_person_asking_through_the_stored_relay(client, people, admin, lead, relay):
    await client.put(f"{SETTINGS}/smtp", json={**RELAY, "password": "spoken word"}, headers=admin)

    body = (await client.post(f"{SETTINGS}/smtp/test", headers=lead)).json()

    mine = people[UserRole.QA_LEAD].email
    assert body["success"] is True and mine in body["message"]
    ((message, options),) = relay.sent
    assert (message["To"], message["From"]) == (mine, "noreply@example.test")
    assert (options["hostname"], options["port"], options["username"], options["password"]) == (
        "mail.example.test", 587, "relay-user", "spoken word")
    assert (options["use_tls"], options["start_tls"]) == (False, True)


async def test_a_disabled_relay_is_not_tried(client, admin, lead, relay):
    await client.put(f"{SETTINGS}/smtp", json={**RELAY, "enabled": False}, headers=admin)
    body = (await client.post(f"{SETTINGS}/smtp/test", headers=lead)).json()
    assert body["success"] is False and "disabled" in body["message"]
    assert relay.sent == []


async def test_a_refused_test_email_says_what_to_change_and_repeats_no_secret(client, admin, lead, relay):
    class SMTPAuthenticationError(Exception):
        """The name the hint looks for."""

    await client.put(f"{SETTINGS}/smtp", json={**RELAY, "password": "spoken word"}, headers=admin)

    relay.answer = SMTPAuthenticationError("535 bad password 'spoken word'")
    rejected = await client.post(f"{SETTINGS}/smtp/test", headers=lead)
    await client.put(f"{SETTINGS}/smtp", json={**RELAY, "implicit_tls": True}, headers=admin)
    relay.answer = OSError("record layer failure")
    wrong_mode = await client.post(f"{SETTINGS}/smtp/test", headers=lead)

    assert rejected.status_code == 200 and rejected.json()["success"] is False
    assert "app password" in rejected.json()["message"] and "spoken word" not in rejected.text
    assert wrong_mode.json()["success"] is False and "turn implicit TLS off" in wrong_mode.json()["message"]


# -- the AI page ------------------------------------------------------------------------------------


async def test_the_ai_page_says_what_the_local_model_was_trained_on(client, lead, monkeypatch):
    monkeypatch.setattr(MLClassifier, "is_available", staticmethod(lambda: True))
    monkeypatch.setattr(MLClassifier, "get_model_info", staticmethod(lambda: {
        "status": "trained", "accuracy": 0.91, "sample_count": 40, "label_composition": {"human_label_count": 9999}}))
    in_reach = AsyncMock(return_value=120)
    monkeypatch.setattr("app.services.ml.trainer.get_training_sample_count", in_reach)
    monkeypatch.setattr("app.services.ml.trainer.get_human_label_count", AsyncMock(return_value=75))

    body = (await client.get(f"{SETTINGS}/ai", headers=lead)).json()

    assert (body["ml_model_available"], body["ml_model_accuracy"], body["ml_maturity"]) == (
        True, 0.91, "human_calibrated")
    assert (body["ml_training_sample_count"], body["ml_human_label_count"]) == (120, 75)  # live, not the model's 40
    in_reach.return_value = 20  # old samples have been deleted since; the model did learn from 40
    assert (await client.get(f"{SETTINGS}/ai", headers=lead)).json()["ml_training_sample_count"] == 40


async def test_an_unreadable_local_model_does_not_take_the_ai_page_down(client, lead, monkeypatch):
    def _broken():
        raise OSError("model directory")

    monkeypatch.setattr(MLClassifier, "is_available", staticmethod(_broken))
    monkeypatch.setattr("app.services.ml.trainer.get_training_sample_count", AsyncMock(side_effect=OSError("db")))

    response = await client.get(f"{SETTINGS}/ai", headers=lead)

    assert response.status_code == 200
    body = response.json()
    assert (body["ml_model_available"], body["ml_training_sample_count"], body["ml_human_label_count"]) == (False, 0, 0)
    assert body["ml_maturity"] == "not_trained"


async def test_the_knowledge_switch_drives_the_flag_the_endpoints_obey(client, sessions, admin, lead):
    async def _saved(on):
        body = (await client.put(f"{SETTINGS}/ai", json={"knowledge_rag_enabled": on}, headers=admin)).json()
        (flag,) = await _rows(sessions, FeatureFlag)
        return body["knowledge_rag_enabled"], flag.key, flag.enabled_global, flag.rollout_percent

    assert (await client.put(f"{SETTINGS}/ai", json={"knowledge_rag_enabled": True}, headers=lead)).status_code == 403
    assert await _rows(sessions, FeatureFlag) == []
    assert await _saved(True) == (True, "knowledge_rag", True, 100)  # the first save creates the flag
    assert await _saved(False) == (False, "knowledge_rag", False, 100)
    assert "knowledge_rag_enabled" not in await _stored(sessions, "ai_config")  # one store, not two


# -- re-embedding --------------------------------------------------------------------------------------


@pytest.fixture
async def broker(sessions, monkeypatch):
    """What was queued; a task named in ``refuses`` cannot be. The configured embedder is the bundled one in use."""
    await save(sessions, AppSetting(key="ai_config", value={"embedding_provider": "default"}))
    box = SimpleNamespace(queued=[], refuses=set())

    def _apply(name):
        def apply_async(*_a, kwargs=None, **_options):
            if name in box.refuses:
                raise ConnectionError("broker down")
            box.queued.append((name, kwargs))
        return apply_async

    for name in ("rebuild_embedding_generation", "retire_embedding_generations"):
        monkeypatch.setattr(getattr(tasks, name), "apply_async", _apply(name))
    return box


async def _prefix(client, admin, value):
    return await client.put(f"{SETTINGS}/storage", json={"chroma_collection": value}, headers=admin)


async def test_a_build_that_could_not_be_queued_reads_as_failed_and_can_be_asked_for_again(
    client, sessions, admin, lead, broker,
):
    broker.refuses.add("rebuild_embedding_generation")
    assert (await _prefix(client, admin, "team-a")).status_code == 200

    failed = (await client.get(f"{SETTINGS}/ai/embedding-index", headers=lead)).json()
    assert (failed["status"], failed["target"]["prefix"]) == ("failed", "team-a")
    assert "could not be queued" in failed["last_error"] and "broker down" not in failed["last_error"]

    broker.refuses.clear()
    again = await client.post(f"{SETTINGS}/ai/embedding-index/rebuild", headers=admin)
    assert again.status_code == 200 and again.json()["status"] == "building"
    ((name, build),) = broker.queued
    assert (name, build["generation_tag"]) == ("rebuild_embedding_generation", again.json()["target"]["tag"])


async def test_a_replaced_build_is_still_built_when_its_clean_up_cannot_be_queued(client, sessions, admin, lead, broker):
    broker.refuses.add("retire_embedding_generations")
    await _prefix(client, admin, "team-a")
    assert (await _prefix(client, admin, "team-b")).status_code == 200

    body = (await client.get(f"{SETTINGS}/ai/embedding-index", headers=lead)).json()

    assert (body["status"], body["target"]["prefix"]) == ("building", "team-b")
    assert len(broker.queued) == 2
    retiring = (await _stored(sessions, "embedding_index"))["retiring"]
    assert [item["prefix"] for item in retiring] == ["team-a"]  # the next switch schedules it again


async def test_an_index_whose_settings_cannot_be_read_is_a_503_not_a_guess(client, lead, monkeypatch):
    monkeypatch.setattr(routes, "_load_ai_config", AsyncMock(side_effect=OSError("db")))
    assert (await client.get(f"{SETTINGS}/ai/embedding-index", headers=lead)).status_code == 503


async def test_an_embedder_this_release_cannot_run_is_not_built(client, sessions, admin, broker):
    async with sessions() as db:
        (await db.get(AppSetting, "ai_config")).value = {"embedding_provider": "cohere", "embedding_model": "v3"}
        await db.commit()
    response = await client.post(f"{SETTINGS}/ai/embedding-index/rebuild", headers=admin)
    assert response.status_code == 422 and "default, ollama, openai" in response.json()["detail"]
    assert broker.queued == [] and await _stored(sessions, "embedding_index") is None


async def test_a_build_that_was_accepted_but_cannot_be_shown_is_a_503(client, sessions, admin, broker, monkeypatch):
    broker.refuses.add("rebuild_embedding_generation")
    await _prefix(client, admin, "team-a")
    broker.refuses.clear()
    monkeypatch.setattr("app.services.embedding_index_state.read_embedding_index", AsyncMock(side_effect=OSError("db")))

    response = await client.post(f"{SETTINGS}/ai/embedding-index/rebuild", headers=admin)

    assert response.status_code == 503
    assert [name for name, _ in broker.queued] == ["rebuild_embedding_generation"]


async def test_an_unknown_embedder_probe_is_shown_as_not_known(client, lead, monkeypatch):
    def _broken():
        raise OSError("model directory")

    monkeypatch.setattr("app.services.local_embedder_guard.embedder_status", _broken)
    body = (await client.get(f"{SETTINGS}/ai/embedding-index", headers=lead)).json()
    assert body["status"] == "idle" and body["embedder_available"] is None


# -- storage badges ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("mongo_up,redis_up", [(True, False), (False, True)])
async def test_each_storage_badge_reports_its_own_probe(client, lead, monkeypatch, fake_redis, mongo_up, redis_up):
    _document_store(monkeypatch, mongo_up)
    monkeypatch.setattr(fake_redis, "ping", _answers(redis_up), raising=False)

    body = (await client.get(f"{SETTINGS}/storage", headers=lead)).json()

    assert (body["postgres_connected"], body["mongo_connected"], body["redis_connected"]) == (True, mongo_up, redis_up)


# -- who changed what, and what is reachable ---------------------------------------------------------------------


async def test_only_an_administrator_sees_the_values_a_change_replaced(client, people, admin, lead):
    await client.put(f"{SETTINGS}/smtp", json=RELAY, headers=admin)
    await client.put(f"{SETTINGS}/ai", json={"llm_temperature": 0.5}, headers=admin)
    url = f"{SETTINGS}/audit-log"

    ((seen_by_admin,), (seen_by_lead,)) = [
        (await client.get(url, params={"setting_key": "smtp_config"}, headers=who)).json() for who in (admin, lead)]

    assert seen_by_admin["after"]["host"] == "mail.example.test"
    assert "after" not in seen_by_lead and "before" not in seen_by_lead
    assert seen_by_lead["changed_fields"] == seen_by_admin["changed_fields"] and "host" in seen_by_lead["changed_fields"]
    assert len((await client.get(url, headers=lead)).json()) == 2
    assert len((await client.get(url, params={"limit": 1}, headers=lead)).json()) == 1
    assert (await client.get(url, headers=auth(people[UserRole.QA_ENGINEER]))).status_code == 403


async def test_integration_health_lists_the_deployments_own_connections(client, sessions, people, lead):
    when = datetime(2026, 11, 3, 10, 0, tzinfo=timezone.utc)
    await save(sessions,
               IntegrationHealthCheck(provider="jira", scope_key="", status="degraded", last_checked_at=when,
                                      message="slow", response_ms=4100, consecutive_failures=1),
               IntegrationHealthCheck(provider="github", scope_key="project:1", status="healthy",
                                      consecutive_failures=0))

    rows = (await client.get(f"{SETTINGS}/integrations/health", headers=lead)).json()

    assert rows == [{"provider": "jira", "status": "degraded", "last_checked_at": when.isoformat(),
                     "message": "slow", "response_ms": 4100}]
    engineer = auth(people[UserRole.QA_ENGINEER])
    assert (await client.get(f"{SETTINGS}/integrations/health", headers=engineer)).status_code == 403


async def test_a_review_gate_date_before_time_began_in_utc_is_refused_and_not_stored(client, sessions, admin):
    response = await client.put(f"{SETTINGS}/review-gate", json={"enforced_from": "0001-01-01T00:00:00+14:00"},
                                headers=admin)
    assert (response.status_code, response.json()["detail"]) == (422, "enforced_from is out of range.")
    assert await _stored(sessions, "review_gate") is None
