"""``live_event_authz`` against a Redis that behaves like Redis.

The handler tests in ``test_live_event_tenant_binding.py`` monkeypatch the
run-binding functions, so they assert the behaviour of their own stubs. That
left the ``SET NX``, the ``if won`` early return, the ``GET``, the bytes decode,
and the ``except``/``raise`` paths unexecuted while the handler tests passed.

That is the same shape as the defect this batch is about: the H2 tests all
asserted file *content*, so a wrong value passed every one of them. Here the
assertions were over stub behaviour, so a wrong implementation would have
passed every one of them. Each test below drives the real code.

The double ``get_redis`` import in the module under test is deliberate (it is
imported inside each function to keep module import cheap), which is why these
patch ``app.db.redis_client.get_redis`` rather than a module attribute.
"""
from __future__ import annotations

import pytest

from app.services import live_event_authz as authz
from app.services.live_event_authz import (
    RUN_PROJECT_TTL_SECONDS,
    RunProjectBindingUnavailable,
    remember_run_project,
    resolve_run_project,
    run_project_key,
)

PROJECT_A = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
PROJECT_B = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
RUN = "build-42"


class FakeRedis:
    """Only the semantics these functions rely on, and they rely on all of it.

    ``set(..., nx=True)`` returns a truthy value only when the key was absent —
    that is what makes the first ``run_start`` the owner — and returns None
    otherwise, which is what redis-py does. Getting this wrong in either
    direction is one of the mutations the stubbed tests could not see.
    """

    def __init__(self, *, raise_on=(), binary=False):
        self.store: dict[str, str] = {}
        self.calls: list[tuple] = []
        self.raise_on = set(raise_on)
        self.binary = binary

    async def set(self, key, value, ex=None, nx=False):
        self.calls.append(("set", key, value, ex, nx))
        if "set" in self.raise_on:
            raise ConnectionError("redis is down")
        if nx and key in self.store:
            return None
        self.store[key] = str(value)
        return True

    async def get(self, key):
        self.calls.append(("get", key))
        if "get" in self.raise_on:
            raise ConnectionError("redis is down")
        value = self.store.get(key)
        if value is None:
            return None
        return value.encode() if self.binary else value

    async def delete(self, key):
        self.calls.append(("delete", key))
        return int(self.store.pop(key, None) is not None)


@pytest.fixture
def redis(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr("app.db.redis_client.get_redis", lambda: fake)
    return fake


def _set_calls(fake):
    return [c for c in fake.calls if c[0] == "set"]


@pytest.mark.asyncio
async def test_revocation_evicts_both_previous_credential_cache_formats(redis):
    legacy = "testlookup:live:key-project:digest"
    human = "testlookup:live:key-project:human:digest"
    another = "testlookup:live:key-project:human:another-digest"
    redis.store.update({legacy: PROJECT_A, human: PROJECT_A, another: PROJECT_B})

    await authz.forget_streaming_key_hash("digest")

    assert redis.store == {another: PROJECT_B}


# ── remember_run_project: the SET NX that decides the tenant ────────────


@pytest.mark.asyncio
async def test_the_first_run_start_becomes_the_owner(redis):
    assert await remember_run_project(RUN, PROJECT_A) == PROJECT_A
    assert redis.store[run_project_key(RUN)] == PROJECT_A


@pytest.mark.asyncio
async def test_winning_the_bind_costs_one_round_trip(redis):
    """The `if won` early return is a hot-path saving, so pin it.

    Every run_start takes this path. Falling through to a GET as well is
    behaviourally identical — the retry loop reads back what was just written —
    which is why only a call count can tell the difference.
    """
    await remember_run_project(RUN, PROJECT_A)
    assert len(redis.calls) == 1, (
        "a winning bind now costs " + str(len(redis.calls)) + " Redis "
        "round-trips instead of 1"
    )


@pytest.mark.asyncio
async def test_the_bind_is_conditional_and_expiring(redis):
    """NX and a TTL are both load-bearing, so assert the call itself.

    Without NX a second project overwrites the first and the check inverts.
    Without the TTL the binding outlives every run and a reused run_id 409s
    forever.
    """
    await remember_run_project(RUN, PROJECT_A)
    _op, key, value, ex, nx = _set_calls(redis)[0]
    assert key == run_project_key(RUN)
    assert value == PROJECT_A
    assert nx is True
    assert ex == RUN_PROJECT_TTL_SECONDS


@pytest.mark.asyncio
async def test_a_second_project_is_told_who_owns_the_run(redis):
    await remember_run_project(RUN, PROJECT_A)
    assert await remember_run_project(RUN, PROJECT_B) == PROJECT_A
    assert redis.store[run_project_key(RUN)] == PROJECT_A, "the run was stolen"


@pytest.mark.asyncio
async def test_the_owner_re_binding_is_idempotent(redis):
    await remember_run_project(RUN, PROJECT_A)
    assert await remember_run_project(RUN, PROJECT_A) == PROJECT_A


@pytest.mark.asyncio
async def test_an_incumbent_stored_as_bytes_is_decoded(monkeypatch):
    """redis-py returns bytes unless decode_responses is set.

    Skipping the decode makes ``owner != opening_project`` true for the real
    owner, so every legitimate re-run_start 409s. The stub returned str, so no
    existing test could see it.
    """
    fake = FakeRedis(binary=True)
    monkeypatch.setattr("app.db.redis_client.get_redis", lambda: fake)

    await remember_run_project(RUN, PROJECT_A)
    owner = await remember_run_project(RUN, PROJECT_A)
    assert owner == PROJECT_A
    assert not isinstance(owner, bytes)


@pytest.mark.asyncio
async def test_a_redis_failure_while_binding_fails_closed(monkeypatch):
    """The one write that must not be swallowed."""
    fake = FakeRedis(raise_on=("set",))
    monkeypatch.setattr("app.db.redis_client.get_redis", lambda: fake)

    with pytest.raises(RunProjectBindingUnavailable):
        await remember_run_project(RUN, PROJECT_A)


@pytest.mark.asyncio
async def test_a_key_that_vanishes_mid_bind_is_retried(monkeypatch):
    """SET NX then GET is two round-trips and the key can expire between them.

    Reporting the caller as owner would leave the run UNBOUND behind a success
    response — the exact state the 503 exists to prevent.
    """
    fake = FakeRedis()

    original_set = fake.set
    state = {"first": True}

    async def flaky_set(key, value, ex=None, nx=False):
        if state["first"]:
            state["first"] = False
            fake.calls.append(("set", key, value, ex, nx))
            return None  # lost the race...
        return await original_set(key, value, ex=ex, nx=nx)

    fake.set = flaky_set  # type: ignore[method-assign]
    monkeypatch.setattr("app.db.redis_client.get_redis", lambda: fake)

    # ...and the GET finds nothing, because the winner's key already expired.
    assert await remember_run_project(RUN, PROJECT_A) == PROJECT_A
    assert redis_stored(fake) == PROJECT_A


def redis_stored(fake):
    return fake.store.get(run_project_key(RUN))


@pytest.mark.asyncio
async def test_a_bind_that_never_settles_refuses_rather_than_guessing(monkeypatch):
    fake = FakeRedis()

    async def never_wins(key, value, ex=None, nx=False):
        fake.calls.append(("set", key, value, ex, nx))
        return None

    async def always_empty(key):
        fake.calls.append(("get", key))
        return None

    fake.set = never_wins  # type: ignore[method-assign]
    fake.get = always_empty  # type: ignore[method-assign]
    monkeypatch.setattr("app.db.redis_client.get_redis", lambda: fake)

    with pytest.raises(RunProjectBindingUnavailable):
        await remember_run_project(RUN, PROJECT_A)
    assert len(_set_calls(fake)) == authz._BIND_ATTEMPTS


@pytest.mark.asyncio
async def test_nothing_to_bind_is_not_an_error(redis):
    assert await remember_run_project("", PROJECT_A) is None
    assert await remember_run_project(RUN, "") is None
    assert redis.calls == []


# ── resolve_run_project: the read, which must fail OPEN ─────────────────


@pytest.mark.asyncio
async def test_resolve_returns_the_bound_project(redis):
    await remember_run_project(RUN, PROJECT_A)
    assert await resolve_run_project(RUN) == PROJECT_A


@pytest.mark.asyncio
async def test_resolve_decodes_bytes(monkeypatch):
    fake = FakeRedis(binary=True)
    monkeypatch.setattr("app.db.redis_client.get_redis", lambda: fake)
    await remember_run_project(RUN, PROJECT_A)
    assert await resolve_run_project(RUN) == PROJECT_A


@pytest.mark.asyncio
async def test_an_unknown_run_has_no_opinion(redis):
    assert await resolve_run_project("never-seen") is None


@pytest.mark.asyncio
async def test_resolving_nothing_asks_redis_nothing(redis):
    assert await resolve_run_project("") is None
    assert redis.calls == []


@pytest.mark.asyncio
async def test_a_redis_failure_while_reading_does_not_break_ingestion(monkeypatch):
    """None means "cannot verify", never "verified different".

    Redis is already the transport for these events, so turning a lookup
    failure into a second, separate outage buys nothing.
    """
    fake = FakeRedis(raise_on=("get",))
    monkeypatch.setattr("app.db.redis_client.get_redis", lambda: fake)
    assert await resolve_run_project(RUN) is None
