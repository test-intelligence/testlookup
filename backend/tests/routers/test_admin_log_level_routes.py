"""A temporary log level: who may set it, what it may name, and that it ends.

``LOG_LEVEL`` was read once at start-up, so seeing one module's DEBUG lines
meant a restart of every process. The override is deliberately narrow: only
the application's own loggers, a required and bounded time to live, and an
audit row.
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import select

from app.models.postgres import SettingsAuditLog, UserRole
from app.routers import admin_log_levels
from app.services import log_level_override as overrides
from tests.routers.deployed_app import deployed_app
from tests.routers.router_app import auth, database, make_user

URL = "/api/v1/admin/log-levels"
TARGET = "app.services.ingestion_pipeline"


class _Hashes:
    """The shared fake plus the hash commands the store uses: async for the routes, sync for a process's poll."""

    def __init__(self, fake):
        self._fake = fake
        self.data: dict[str, dict[str, str]] = {}
        self.ttl: dict[str, int] = {}
        self.down: Exception | None = None

    def __getattr__(self, name):  # sign-in still reads the shared fake
        return getattr(self._fake, name)

    def _check(self):
        if self.down:
            raise self.down

    async def hgetall(self, key):
        self._check()
        return dict(self.data.get(key, {}))

    async def hset(self, key, field, value):
        self._check()
        self.data.setdefault(key, {})[field] = value
        return 1

    async def hdel(self, key, *fields):
        self._check()
        return sum(self.data.get(key, {}).pop(f, None) is not None for f in fields)

    async def expire(self, key, seconds):
        if key != overrides.REDIS_KEY:
            return await self._fake.expire(key, seconds)
        self.ttl[key] = seconds
        return True

    def sync(self):
        store = self

        class _Sync:
            def hgetall(self, key):
                store._check()
                return dict(store.data.get(key, {}))

        return _Sync()


@pytest.fixture
async def sessions():
    async with database() as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with deployed_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
def store(client, fake_redis, monkeypatch):
    hashes = _Hashes(fake_redis)
    monkeypatch.setattr("app.db.redis_client.get_redis", lambda: hashes)
    return hashes


@pytest.fixture
async def admin(sessions):
    return auth(await make_user(sessions, UserRole.ADMIN))


@pytest.fixture(autouse=True)
def _loggers_left_as_found():
    yield
    overrides.apply({})
    assert overrides.applied() == {}


async def _audit(sessions):
    async with sessions() as db:
        return [(r.setting_key, r.action, r.changed_fields) for r in (await db.execute(select(SettingsAuditLog))).scalars()]


async def test_an_admin_sets_a_level_and_it_is_listed_with_its_expiry(client, sessions, store, admin):
    answer = await client.put(f"{URL}/{TARGET}", json={"level": "DEBUG", "ttl_seconds": 300}, headers=admin)

    assert answer.status_code == 200, answer.text
    assert (answer.json()["logger"], answer.json()["level"]) == (TARGET, "DEBUG")
    assert 295 <= answer.json()["expires_in_seconds"] <= 300
    listed = (await client.get(URL, headers=admin)).json()
    assert [o["logger"] for o in listed["overrides"]] == [TARGET]
    assert (listed["max_ttl_seconds"], listed["max_overrides"]) == (3600, 10)
    assert await _audit(sessions) == [
        (admin_log_levels.LOG_LEVEL_AUDIT_KEY, "updated", [f"logger:{TARGET}", "level:DEBUG", "ttl_seconds:300"]),
    ]
    # The key itself cannot outlive the longest override by more than a minute.
    assert store.ttl[overrides.REDIS_KEY] == overrides.MAX_TTL_SECONDS + 60


@pytest.mark.parametrize("role", [UserRole.VIEWER, UserRole.QA_ENGINEER, UserRole.QA_LEAD])
async def test_only_an_instance_admin_may_read_or_change_levels(client, sessions, store, role):
    headers = auth(await make_user(sessions, role))

    assert (await client.get(URL, headers=headers)).status_code == 403
    assert (await client.put(f"{URL}/{TARGET}", json={"level": "DEBUG"}, headers=headers)).status_code == 403
    refused = await client.delete(f"{URL}/{TARGET}", headers=headers)
    assert refused.status_code == 403
    assert (await client.get(URL)).status_code == 401
    assert store.data == {} and await _audit(sessions) == []


@pytest.mark.parametrize("name", [
    "sqlalchemy.engine",  # prints statement parameters at DEBUG
    "httpx", "celery", "uvicorn.access", "root", "application", "app.", "app..x", "App.services", "app.services.X",
    "alembic.env", "chromadb.telemetry", "redis", "servicesx.a", "opentelemetry.sdk",
    "app." + ".".join(["a"] * 8),
])
async def test_a_logger_outside_the_application_is_refused(client, sessions, store, admin, name):
    answer = await client.put(f"{URL}/{name}", json={"level": "DEBUG"}, headers=admin)

    assert answer.status_code == 422, answer.text
    assert store.data == {} and await _audit(sessions) == []


@pytest.mark.parametrize("name", ["app", "services.webhook_outbox", "routers.ingest", "agents.fixer.pipeline", "worker.tasks"])
async def test_a_logger_the_application_names_by_hand_is_accepted(client, store, admin, name):
    assert (await client.put(f"{URL}/{name}", json={"level": "DEBUG"}, headers=admin)).status_code == 200


def test_every_logger_root_in_the_code_is_either_allowed_or_a_known_library():
    """A new hand-named root must be put on one list or the other, on purpose."""
    libraries = {"alembic", "chromadb"}
    named = re.compile(r"""(?:structlog\.get_logger|logging\.getLogger)\(f?["']([A-Za-z_]+)""")
    app = Path(admin_log_levels.__file__).resolve().parents[1]
    roots = {m for path in app.rglob("*.py") for m in named.findall(path.read_text(encoding="utf-8"))}

    assert len(roots) > 10, "the scan found too few names to mean anything"
    assert roots - set(overrides.LOGGER_ROOTS) - libraries == set()
    assert libraries.isdisjoint(overrides.LOGGER_ROOTS)


@pytest.mark.parametrize("body", [
    {"level": "TRACE"}, {"level": "debug"}, {"level": "CRITICAL"}, {},
    {"level": "DEBUG", "ttl_seconds": 59}, {"level": "DEBUG", "ttl_seconds": 3601}, {"level": "DEBUG", "ttl_seconds": 0},
])
async def test_a_level_or_lifetime_outside_the_limits_is_refused(client, store, admin, body):
    assert (await client.put(f"{URL}/{TARGET}", json=body, headers=admin)).status_code == 422
    assert store.data == {}


async def test_the_eleventh_override_is_refused_and_replacing_one_is_not(client, store, admin):
    for n in range(overrides.MAX_OVERRIDES):
        assert (await client.put(f"{URL}/app.m{n}", json={"level": "DEBUG"}, headers=admin)).status_code == 200

    assert (await client.put(f"{URL}/app.one_more", json={"level": "DEBUG"}, headers=admin)).status_code == 409
    assert (await client.put(f"{URL}/app.m3", json={"level": "ERROR"}, headers=admin)).status_code == 200
    assert len(store.data[overrides.REDIS_KEY]) == overrides.MAX_OVERRIDES


async def test_clearing_ends_it_and_clearing_nothing_is_a_404_without_an_audit_row(client, sessions, store, admin):
    nothing_to_clear = await client.delete(f"{URL}/{TARGET}", headers=admin)
    assert nothing_to_clear.status_code == 404
    assert await _audit(sessions) == []

    await client.put(f"{URL}/{TARGET}", json={"level": "DEBUG"}, headers=admin)
    cleared = await client.delete(f"{URL}/{TARGET}", headers=admin)
    assert cleared.status_code == 204

    assert (await client.get(URL, headers=admin)).json()["overrides"] == []
    assert [row[1] for row in await _audit(sessions)] == ["updated", "deleted"]


async def test_an_unreachable_store_is_a_503_and_never_an_empty_list(client, sessions, store, admin):
    store.down = RedisConnectionError("refused")

    for call in (client.get(URL, headers=admin),
                 client.put(f"{URL}/{TARGET}", json={"level": "DEBUG"}, headers=admin),
                 client.delete(f"{URL}/{TARGET}", headers=admin)):
        answer = await call
        assert (answer.status_code, answer.json()["detail"]) == (503, "The log level store is unavailable.")
    assert await _audit(sessions) == []


# ── what a process does with the stored set ──────────────────────────────────


async def test_a_process_applies_the_level_and_returns_to_the_start_up_level_when_it_ends(client, store, admin):
    target = logging.getLogger(TARGET)
    assert target.level == logging.NOTSET
    await client.put(f"{URL}/{TARGET}", json={"level": "DEBUG", "ttl_seconds": 60}, headers=admin)
    expires = json.loads(store.data[overrides.REDIS_KEY][TARGET])["expires_at"]

    assert overrides.refresh(store.sync(), now=expires - 30) is True
    assert target.level == logging.DEBUG and target.isEnabledFor(logging.DEBUG)

    assert overrides.refresh(store.sync(), now=expires + 1) is True
    assert target.level == logging.NOTSET


async def test_an_override_still_ends_on_time_when_the_store_cannot_be_read(client, store, admin):
    await client.put(f"{URL}/{TARGET}", json={"level": "DEBUG", "ttl_seconds": 60}, headers=admin)
    expires = json.loads(store.data[overrides.REDIS_KEY][TARGET])["expires_at"]
    overrides.refresh(store.sync(), now=expires - 30)
    store.down = RedisConnectionError("refused")

    assert overrides.refresh(store.sync(), now=expires - 10) is False
    assert logging.getLogger(TARGET).level == logging.DEBUG, "a failed read must not end a live override early"

    assert overrides.refresh(store.sync(), now=expires + 1) is False
    assert logging.getLogger(TARGET).level == logging.NOTSET


async def test_a_cleared_override_is_undone_at_the_next_poll(client, store, admin):
    await client.put(f"{URL}/{TARGET}", json={"level": "ERROR"}, headers=admin)
    overrides.refresh(store.sync())
    assert logging.getLogger(TARGET).level == logging.ERROR

    await client.delete(f"{URL}/{TARGET}", headers=admin)
    overrides.refresh(store.sync())

    assert logging.getLogger(TARGET).level == logging.NOTSET


@pytest.mark.parametrize("field, value", [
    ("sqlalchemy.engine", {"level": "DEBUG", "expires_at": 1_000_100}),       # not an app logger
    (TARGET, {"level": "TRACE", "expires_at": 1_000_100}),                    # not a level
    (TARGET, {"level": "DEBUG", "expires_at": 1_000_000 + 3601}),             # longer than any override may be
    (TARGET, {"level": "DEBUG", "expires_at": 999_999}),                      # already over
    (TARGET, {"level": "DEBUG"}),                                             # no expiry
    (TARGET, "not json"),
])
def test_a_stored_field_this_code_would_not_have_written_is_never_applied(field, value):
    """Redis is input: an older release or a person with redis-cli can write there."""
    raw = {field: value if isinstance(value, str) else json.dumps(value)}

    assert overrides.parse(raw, now=1_000_000) == {}


def test_bytes_from_a_client_that_does_not_decode_are_read():
    raw = {TARGET.encode(): json.dumps({"level": "DEBUG", "expires_at": 1_000_100, "set_by": "u"}).encode()}

    assert list(overrides.parse(raw, now=1_000_000)) == [TARGET]


def test_the_watcher_starts_once_per_process(monkeypatch):
    started = []
    monkeypatch.setattr(overrides.threading, "Thread", lambda **kw: type("T", (), {"start": lambda self: started.append(kw["name"])})())
    monkeypatch.setattr(overrides, "_watcher_pid", None)

    assert [overrides.start_watcher(), overrides.start_watcher()] == [True, False]
    monkeypatch.setattr(overrides.os, "getpid", lambda: -7)  # a forked child: same module state, no thread
    assert overrides.start_watcher() is True
    assert started == ["log-level-overrides"] * 2
