"""Temporary per-logger log levels, shared by every API and worker process.

``LOG_LEVEL`` is read once at start-up. To see DEBUG lines from one module
during an incident an operator had to change the environment and restart
every process, which loses the state being investigated.

An override names one of the application's own loggers, a level, and a
required time to live. It is stored in Redis; each process reads the set every
``POLL_SECONDS`` and applies it to its own stdlib loggers. The limits are
deliberate:

* only the application's own loggers (``LOGGER_ROOTS`` and names under them):
  a library logger at DEBUG (the SQL engine, an HTTP client) prints statement
  parameters and headers that the application's own events never carry;
* at most ``MAX_TTL_SECONDS``, enforced again in each process from the stored
  expiry, so an override ends on time even if Redis has become unreachable;
* at most ``MAX_OVERRIDES`` at once.

Redaction is unchanged: every line still passes ``_privacy_redaction``.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from dataclasses import dataclass
from typing import Any

import structlog

logger = structlog.get_logger(__name__)

REDIS_KEY = "testlookup:log_level_overrides"
LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")
MIN_TTL_SECONDS = 60
MAX_TTL_SECONDS = 3600
DEFAULT_TTL_SECONDS = 900
MAX_OVERRIDES = 10
POLL_SECONDS = 15.0

#: First segment of every logger the application itself creates. Most modules
#: use ``__name__`` (``app.…``); about 240 name theirs by hand
#: (``services.webhook_outbox``, ``routers.ingest``). Library roots are absent
#: on purpose. ``test_admin_log_level_routes`` fails when the code gains a root
#: that is neither here nor in its list of library names.
LOGGER_ROOTS = (
    "app", "agents", "core", "db", "http", "models", "observability", "routers",
    "schemas", "services", "streams", "tools", "training", "worker",
)
_LOGGER_NAME = re.compile(rf"({'|'.join(LOGGER_ROOTS)})(\.[a-z_][a-z0-9_]{{0,63}}){{0,7}}")
_REFUSED = "Only the application's own loggers can be changed: one of " + ", ".join(LOGGER_ROOTS) + ", or a name under one."


class InvalidOverride(ValueError):
    """The logger name, level or time to live is outside the limits."""


class TooManyOverrides(RuntimeError):
    """``MAX_OVERRIDES`` are already active."""


@dataclass(frozen=True)
class Override:
    logger_name: str
    level: str
    expires_at: float
    set_by: str

    def as_dict(self, now: float) -> dict[str, Any]:
        return {
            "logger": self.logger_name,
            "level": self.level,
            "expires_at": self.expires_at,
            "expires_in_seconds": max(0, int(self.expires_at - now)),
            "set_by": self.set_by,
        }


def validate(logger_name: str, level: str, ttl_seconds: int) -> None:
    if not _LOGGER_NAME.fullmatch(logger_name):
        raise InvalidOverride(_REFUSED)
    if level not in LEVELS:
        raise InvalidOverride(f"Level must be one of {', '.join(LEVELS)}.")
    if not MIN_TTL_SECONDS <= ttl_seconds <= MAX_TTL_SECONDS:
        raise InvalidOverride(f"ttl_seconds must be between {MIN_TTL_SECONDS} and {MAX_TTL_SECONDS}.")


def parse(raw: dict[Any, Any], now: float) -> dict[str, Override]:
    """The stored hash as valid, unexpired overrides. Anything else is dropped.

    What Redis holds is input: another writer, an older release or a person
    with ``redis-cli`` may have put it there. A field this module would not
    have written is never applied.
    """
    found: dict[str, Override] = {}
    for key, value in raw.items():
        name = key.decode() if isinstance(key, bytes) else str(key)
        try:
            data = json.loads(value)
            level, expires_at = str(data["level"]), float(data["expires_at"])
            set_by = str(data.get("set_by", ""))[:64]
        except (ValueError, TypeError, KeyError):
            continue
        if not _LOGGER_NAME.fullmatch(name) or level not in LEVELS:
            continue
        if not now < expires_at <= now + MAX_TTL_SECONDS:
            continue
        found[name] = Override(name, level, expires_at, set_by)
    return dict(sorted(found.items())[:MAX_OVERRIDES])


# ── Shared store (async; used by the admin routes) ───────────────────────────

async def list_overrides(redis: Any, *, now: float | None = None) -> list[Override]:
    now = time.time() if now is None else now
    return list(parse(await redis.hgetall(REDIS_KEY), now).values())


async def set_override(
    redis: Any, logger_name: str, level: str, ttl_seconds: int, *, set_by: str, now: float | None = None,
) -> Override:
    validate(logger_name, level, ttl_seconds)
    now = time.time() if now is None else now
    raw = await redis.hgetall(REDIS_KEY)
    current = parse(raw, now)
    if logger_name not in current and len(current) >= MAX_OVERRIDES:
        raise TooManyOverrides(f"{MAX_OVERRIDES} overrides are already active. Remove one first.")
    # Expired or unusable fields would otherwise stay in the hash for ever.
    stale = [key for key in raw if (key.decode() if isinstance(key, bytes) else str(key)) not in current]
    if stale:
        await redis.hdel(REDIS_KEY, *stale)
    override = Override(logger_name, level, now + ttl_seconds, set_by[:64])
    await redis.hset(REDIS_KEY, logger_name, json.dumps(
        {"level": level, "expires_at": override.expires_at, "set_by": override.set_by}
    ))
    # The whole key outlives its longest possible override by a little, so an
    # abandoned set disappears without anyone clearing it.
    await redis.expire(REDIS_KEY, MAX_TTL_SECONDS + 60)
    return override


async def clear_override(redis: Any, logger_name: str) -> bool:
    if not _LOGGER_NAME.fullmatch(logger_name):
        raise InvalidOverride(_REFUSED)
    return bool(await redis.hdel(REDIS_KEY, logger_name))


# ── Per-process application ──────────────────────────────────────────────────

_applied: dict[str, Override] = {}
_apply_lock = threading.Lock()


def apply(overrides: dict[str, Override], *, now: float | None = None) -> None:
    """Make this process's loggers match ``overrides``.

    A logger whose override ended goes back to ``NOTSET``: it inherits the
    start-up level again. Expiry is checked here too, against the stored
    time, so a process that can no longer read Redis still ends an override.
    """
    now = time.time() if now is None else now
    live = {name: o for name, o in overrides.items() if o.expires_at > now}
    with _apply_lock:
        for name in list(_applied):
            if name not in live:
                logging.getLogger(name).setLevel(logging.NOTSET)
                del _applied[name]
        for name, override in live.items():
            if _applied.get(name) != override:
                logging.getLogger(name).setLevel(getattr(logging, override.level))
                _applied[name] = override


def applied() -> dict[str, Override]:
    with _apply_lock:
        return dict(_applied)


def refresh(client: Any, *, now: float | None = None) -> bool:
    """Read the store once and apply it. On a failed read, only expire.

    Returns whether the read succeeded.
    """
    now = time.time() if now is None else now
    try:
        overrides = parse(client.hgetall(REDIS_KEY), now)
    except Exception:  # noqa: BLE001 - a logging aid must never take a process down
        apply(applied(), now=now)
        return False
    apply(overrides, now=now)
    return True


_watcher_pid: int | None = None
_watcher_lock = threading.Lock()


def start_watcher() -> bool:
    """Start this process's polling thread, once. Safe to call after a fork.

    A forked child inherits ``_watcher_pid`` but not the thread, so the check
    is on the process id, not on a flag.
    """
    global _watcher_pid
    with _watcher_lock:
        if _watcher_pid == os.getpid():
            return False
        _watcher_pid = os.getpid()
    threading.Thread(target=_watch, name="log-level-overrides", daemon=True).start()
    return True


def _watch() -> None:  # pragma: no cover - the loop; refresh() is what is tested
    from app.core.config import settings
    from app.db.redis_client import sync_redis_from_url

    client = None
    while True:
        try:
            if client is None:
                client = sync_redis_from_url(settings.REDIS_URL)
            if not refresh(client):
                client = None
        except Exception:  # noqa: BLE001
            client = None
        time.sleep(POLL_SECONDS)
