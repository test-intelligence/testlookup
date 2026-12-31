"""
TestLookup Reporter — Python Client SDK
========================================
Streams test execution events to a TestLookup server in real-time.

Designed for 10 000+ concurrent test executions:
  - Creates a lightweight session (one REST call at startup)
  - Batches events in memory and flushes every BATCH_INTERVAL_MS ms or
    every BATCH_SIZE events (whichever fires first)
  - Uses asyncio.Queue for thread-safe, non-blocking accumulation
  - Retries failed flushes with exponential back-off
  - Session completed automatically on context-manager exit

Quick start (async)
-------------------
    import asyncio
    from testlookup_reporter import TestLookupReporter

    async def main():
        reporter = TestLookupReporter(
            base_url="http://localhost:8000",
            token="<jwt>",
            project_id="<uuid>",
        )
        async with reporter.session(build_number="build-42") as s:
            await s.record("test_login",  "PASSED",  120)
            await s.record("test_logout", "FAILED",  340,
                           error="AssertionError: expected 200")

    asyncio.run(main())

Pytest plugin
-------------
Install (the package is not on PyPI; run this in the SDK directory, which is
the Python SDK ZIP your TestLookup instance serves or ``client/`` in a clone):
    pip install .

Run:
    pytest --testlookup-url     http://localhost:8000 \\
           --testlookup-api-key <qai_ API key> \\
           --testlookup-project <uuid or name> \\
           --testlookup-build   build-42

``--testlookup-token <jwt>`` works in place of the API key. The plugin
auto-collects results and streams them during the test run.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import socket
import ssl
import time
import uuid
from contextlib import asynccontextmanager
from typing import Any, Optional

import httpx

# Shipped alongside this module (see py-modules in pyproject.toml). Auto-
# detects ci_provider / ci_repo / pr_number / ci_actor / ci_run_url from
# standard CI env vars (US-4.3b); explicit values always win.
from ci_context import resolve_ci_context
# Collects base..HEAD (with per-commit changed files) from local git so
# failures can be attributed to commits offline (US-8.1). Best-effort: any
# git problem yields None and the field is simply omitted.
from commit_range import resolve_commit_range
# Runtime / lockfile / image / allowlisted-env context of this run (W23b
# FAIL-13). Computed locally, no network; any problem yields None and the
# field is simply omitted. Aliased: the constructors' ``collect_run_context=``
# flag would shadow the function's own name.
from run_context import collect_run_context as _collect_run_context, locates_run_context
# Opt-in capture of the HTTP exchanges each test makes (W23d AGT-14): OFF unless
# --testlookup-capture-http / TESTLOOKUP_CAPTURE_HTTP / testlookup.capture_http
# asks; redacted here, before anything is buffered; see http_capture.py.
from http_capture import HttpCapture, capture_enabled, failure_text_pass

# Keep in step with ``version`` in pyproject.toml (pinned by a test).
__version__ = "1.3.0"
__all__ = ["TestLookupReporter", "LiveSession", "LiveStream"]

logger = logging.getLogger("testlookup_reporter")

# ── Defaults ──────────────────────────────────────────────────────────────────
BATCH_SIZE         = 50        # flush when queue reaches this size
BATCH_INTERVAL_MS  = 100       # flush at most every N ms even if queue is smaller
MAX_BATCH_SIZE     = 1_000     # hard cap per HTTP call
MAX_QUEUE_SIZE     = 50_000    # back-pressure: block producer if queue grows this large
MAX_RETRIES        = 5         # retries per flush on transient errors
RETRY_BASE_DELAY   = 0.5       # seconds
# Hard cap on the wall-clock time a single batch can spend retrying.
# When a misconfigured project or a sustained server-side outage keeps
# returning 429/503, the SDK eventually surfaces a hard failure instead
# of buffering forever. 5 min matches the server-side fixed-bucket
# refresh window so a single bucket-empty stretch can still be ridden
# out, but two back-to-back outages cannot silently hide.
MAX_RETRY_TOTAL_SECONDS = 300.0
# The same cap inside a pytest run, where the retry waits in the test process:
# a server answering 429/503 with a long Retry-After may hold the tests this
# long per batch, then the batch counts as failed and the run goes on.
PYTEST_MAX_RETRY_TOTAL_SECONDS = 30.0
# HTTP status codes that count as transient server-side back-pressure.
# 429 → admission-gate bucket exhausted; 503 → Redis/backpressure rejection.
RETRYABLE_STATUS_CODES = frozenset({429, 503})
# Closing a session answers 409 + Retry-After while a results batch is still
# being admitted ("retry close"); that answer is retried, a bounded number of times.
CLOSE_ATTEMPTS = 10
CLOSE_RETRY_DELAY_SECONDS = 1.0
CLOSE_MAX_DELAY_SECONDS = 5.0
CONNECT_TIMEOUT    = 10.0
READ_TIMEOUT       = 30.0
# Emit a ``live_heartbeat`` event whenever the SDK has been silent this long.
# The server uses Redis ``last_event_at`` to drive its 5-minute idle-session
# reaper; without the heartbeat a legitimate run with a single long test
# would be falsely closed mid-flight. 30s is well under the reaper threshold
# so genuinely-dead clients still get reaped promptly.
HEARTBEAT_INTERVAL = 30.0      # seconds
# Every key minted by Admin → Project → Streaming API keys starts with this (the server builds
# it as ``qai_`` + a random suffix). The server reads API keys only from the
# ``X-API-Key`` header — a key sent as ``Authorization: Bearer`` is parsed as
# a JWT and refused with 401 — so a credential carrying this prefix always
# travels as ``X-API-Key``, whichever option it arrived through.
API_KEY_PREFIX = "qai_"


def _new_protocol_id() -> str:
    """Return an opaque UUID used for replay-safe batch identity."""
    return str(uuid.uuid4())


# ── Retry policy helpers ──────────────────────────────────────────────────────
#
# The two ``_post_batch`` paths (``LiveSession`` and ``LiveStream``) share an
# identical retry contract: transport errors AND HTTP 429 / 503 retry,
# honouring ``Retry-After`` exactly when the server sends one, falling back
# to exponential backoff otherwise, capped at ``MAX_RETRY_TOTAL_SECONDS``.
# Centralising the decision here lets the test suite pin the rules without
# fakes around httpx.

def _parse_retry_after(header_value: Optional[str]) -> Optional[float]:
    """Parse an HTTP ``Retry-After`` header value into seconds.

    RFC 9110 §10.2.3 allows either a delta-seconds integer (e.g. ``"30"``)
    or an HTTP-date. We accept the integer form natively and try
    ``email.utils.parsedate_to_datetime`` for the date form so a server
    answering ``Retry-After: Wed, 21 Oct 2026 07:28:00 GMT`` is still
    honoured. Returns ``None`` when the header is missing or unparseable
    so the caller can fall back to its backoff schedule.
    """
    if not header_value:
        return None
    value = header_value.strip()
    if not value:
        return None
    try:
        seconds = float(value)
        return max(0.0, seconds)
    except ValueError:
        pass
    try:
        from email.utils import parsedate_to_datetime
        target = parsedate_to_datetime(value)
        if target is None:
            return None
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc) if target.tzinfo else datetime.now()
        delta = (target - now).total_seconds()
        return max(0.0, delta)
    except Exception:
        return None


def _compute_next_retry_delay(
    *,
    retry_after_header: Optional[str],
    attempt: int,
    total_elapsed_s: float,
    base_delay_s: float = RETRY_BASE_DELAY,
    cap_total_s: float = MAX_RETRY_TOTAL_SECONDS,
) -> Optional[float]:
    """Return the seconds to wait before the next retry, or ``None``
    when the cumulative retry budget would be blown.

    Precedence: an explicit ``Retry-After`` header wins absolutely (we
    honour it exactly, no doubling/halving). Without one we fall back
    to the existing exponential schedule.
    """
    if total_elapsed_s >= cap_total_s:
        return None
    parsed = _parse_retry_after(retry_after_header)
    delay = parsed if parsed is not None else base_delay_s * (2 ** max(0, attempt - 1))
    remaining = cap_total_s - total_elapsed_s
    if delay > remaining:
        # The header (or backoff) would push us past the wall — surface
        # the hard failure instead of stretching forever.
        return None
    return delay


# ── Configuration Loader ──────────────────────────────────────────────────────

class ConfigLoader:
    """
    Discovers and merges declarative TestLookup config from a properties file
    or YAML file, plus environment variables.

    Discovery order (first file found wins; only that one file is read):
      1. ./testlookup.properties      (preferred, ReportPortal-compatible)
      2. ./.testlookup/testlookup.properties
      3. ./testlookup.yaml            (needs PyYAML; skipped without it)
      4. ./.testlookup/config.yaml
      5. ~/.testlookup/testlookup.properties
      6. ~/.testlookup/config.yaml

    Precedence (highest wins):
      Constructor kwargs > Environment variables > Config file > Built-in defaults

    Canonical key prefix is ``testlookup.*`` (analogous to ReportPortal's
    ``rp.*``). The legacy nested YAML schema (``server.url``, ``auth.api_key``,
    ``ci.build_number``) keeps working because the loader maps the canonical
    keys onto it.
    """

    from pathlib import Path as _Path

    PROPERTIES_PATHS = [
        _Path("testlookup.properties"),
        _Path(".testlookup") / "testlookup.properties",
    ]
    YAML_PATHS = [
        _Path("testlookup.yaml"),
        _Path(".testlookup") / "config.yaml",
    ]
    SEARCH_PATHS = YAML_PATHS  # legacy alias used by tests

    # Canonical testlookup.* keys → nested YAML/dict path. Both the
    # properties-file parser and the env-var overlay route through this
    # mapping so all three surfaces stay aligned.
    CANONICAL_MAP: dict[str, tuple[str, str]] = {
        "testlookup.endpoint":     ("server", "url"),
        "testlookup.url":          ("server", "url"),         # legacy alias
        "testlookup.token":        ("auth", "token"),
        "testlookup.api.key":      ("auth", "api_key"),
        "testlookup.api_key":      ("auth", "api_key"),       # underscore form
        "testlookup.project":      ("project", "id"),
        "testlookup.launch":       ("reporting", "launch_name"),
        "testlookup.suite":        ("reporting", "suite_name"),
        "testlookup.release":      ("reporting", "release_name"),
        "testlookup.build":        ("ci", "build_number"),
        "testlookup.branch":       ("ci", "branch"),
        "testlookup.commit":       ("ci", "commit_hash"),
        "testlookup.framework":    ("reporting", "framework"),
        # CI context (US-4.3b) — explicit values beat auto-detection from
        # standard CI env vars (see ci_context.py).
        "testlookup.ci_provider":  ("ci", "provider"),
        "testlookup.ci_repo":      ("ci", "repo"),
        "testlookup.pr_number":    ("ci", "pr_number"),
        "testlookup.ci_actor":     ("ci", "actor"),
        "testlookup.ci_run_url":   ("ci", "run_url"),
        # Commit range (US-8.1) — collected from local git; see commit_range.py.
        "testlookup.commit_range":      ("ci", "collect_commit_range"),
        "testlookup.commit_range_base": ("ci", "commit_range_base"),
        # Run context (W23b FAIL-13) — runtime / lockfile hashes; see run_context.py.
        "testlookup.run_context":       ("ci", "collect_run_context"),
        "testlookup.run_context_root":  ("ci", "run_context_root"),
        # HTTP exchange capture (W23d AGT-14) — opt-in, pytest plugin only; see http_capture.py.
        # TESTLOOKUP_CAPTURE_HTTP is read by http_capture.capture_enabled, NOT ENV_MAP: every ENV_MAP
        # variable must act on all three paths, and only the pytest plugin captures.
        "testlookup.capture_http":      ("reporting", "capture_http"),
        # Strict mode (issue 985) -- pytest plugin only: a run that was meant to report and did
        # not exits non-zero. TESTLOOKUP_STRICT is read by the plugin, NOT ENV_MAP (same rule).
        "testlookup.strict":            ("reporting", "strict"),
        # TLS — reference K3s install / dev convenience. Either point at a custom CA bundle
        # (preferred — preserves verification) or disable verification entirely.
        "testlookup.ca_cert_path": ("auth", "ca_cert_path"),
        "testlookup.insecure":     ("auth", "insecure"),
    }

    # Every variable here must change what TestLookupReporter, the pytest
    # plugin AND LiveStream send (tests/test_env_vars_every_path.py checks
    # each one on each path). TESTLOOKUP_UPLOAD_MODE was mapped for years and
    # read by nothing, so it is gone rather than documented.
    ENV_MAP: dict[str, tuple[str, str]] = {
        # Legacy names — kept working forever for backwards compatibility.
        "TESTLOOKUP_URL":         ("server", "url"),
        "TESTLOOKUP_TOKEN":       ("auth", "token"),
        "TESTLOOKUP_API_KEY":     ("auth", "api_key"),
        "TESTLOOKUP_PROJECT_ID":  ("project", "id"),
        "TESTLOOKUP_BUILD":       ("ci", "build_number"),
        "TESTLOOKUP_BRANCH":      ("ci", "branch"),
        "TESTLOOKUP_COMMIT":      ("ci", "commit_hash"),
        # Canonical names matching the ReportPortal rp.* convention.
        "TESTLOOKUP_ENDPOINT":    ("server", "url"),
        "TESTLOOKUP_PROJECT":     ("project", "id"),
        "TESTLOOKUP_CA_CERT":     ("auth", "ca_cert_path"),
        "TESTLOOKUP_INSECURE":    ("auth", "insecure"),
        "TESTLOOKUP_LAUNCH":      ("reporting", "launch_name"),
        "TESTLOOKUP_SUITE":       ("reporting", "suite_name"),
        "TESTLOOKUP_RELEASE":     ("reporting", "release_name"),
        "TESTLOOKUP_FRAMEWORK":   ("reporting", "framework"),
        # CI-context overrides (US-4.3b) — beat auto-detection.
        "TESTLOOKUP_CI_PROVIDER": ("ci", "provider"),
        "TESTLOOKUP_CI_REPO":     ("ci", "repo"),
        "TESTLOOKUP_PR_NUMBER":   ("ci", "pr_number"),
        "TESTLOOKUP_CI_ACTOR":    ("ci", "actor"),
        "TESTLOOKUP_CI_RUN_URL":  ("ci", "run_url"),
        # Commit-range collection (US-8.1) — opt-out + explicit base.
        "TESTLOOKUP_COMMIT_RANGE":      ("ci", "collect_commit_range"),
        "TESTLOOKUP_COMMIT_RANGE_BASE": ("ci", "commit_range_base"),
        # Run context (W23b FAIL-13) — opt-out, lockfile root, stated runtimes, images.
        "TESTLOOKUP_RUN_CONTEXT":       ("ci", "collect_run_context"),
        "TESTLOOKUP_RUN_CONTEXT_ROOT":  ("ci", "run_context_root"),
        "TESTLOOKUP_RUNTIME":           ("ci", "runtime"),
        "TESTLOOKUP_IMAGE_DIGESTS":     ("ci", "image_digests"),
    }

    @classmethod
    def load(cls, overrides: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        """Return merged config dict from file + env vars + overrides."""
        config: dict[str, Any] = {}

        config_file = cls._find_config_file()
        if config_file:
            if str(config_file).endswith(".properties"):
                config = cls._parse_properties(config_file)
            else:
                config = cls._parse_yaml(config_file)

        cls._apply_env_overlay(config)

        if overrides:
            cls._deep_merge(config, overrides)

        return config

    @classmethod
    def _find_config_file(cls):
        """Walk all known locations, return first existing file path or None."""
        from pathlib import Path

        # Project-level paths — properties first, then YAML
        candidates = list(cls.PROPERTIES_PATHS) + list(cls.YAML_PATHS)
        for p in candidates:
            if p.exists():
                return p

        # User home paths — properties first, then YAML
        home = Path.home() / ".testlookup"
        for name in ("testlookup.properties", "config.yaml"):
            home_cfg = home / name
            if home_cfg.exists():
                return home_cfg

        return None

    @classmethod
    def _parse_yaml(cls, path) -> dict[str, Any]:
        """Parse a YAML config file. Returns empty dict if pyyaml is not installed."""
        try:
            import yaml  # type: ignore[import-untyped]
        except ImportError:
            logger.debug("pyyaml not installed — skipping config file %s", path)
            return {}
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f)
            return data if isinstance(data, dict) else {}
        except Exception as exc:
            logger.warning("Failed to parse config file %s: %s", path, exc)
            return {}

    @staticmethod
    def _properties_pairs(path) -> list[tuple[str, str]]:
        """Every ``key = value`` line of a .properties file, in file order.

        Lines starting with ``#`` or ``!`` are comments; blank lines are
        skipped. Each remaining line is split on the first ``=`` or ``:``.
        """
        pairs: list[tuple[str, str]] = []
        with open(path, "r", encoding="utf-8") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#") or line.startswith("!"):
                    continue
                sep_idx = -1
                for sep in ("=", ":"):
                    idx = line.find(sep)
                    if idx >= 0 and (sep_idx < 0 or idx < sep_idx):
                        sep_idx = idx
                if sep_idx < 0:
                    continue
                pairs.append((line[:sep_idx].strip(), line[sep_idx + 1:].strip()))
        return pairs

    @classmethod
    def _parse_properties(cls, path) -> dict[str, Any]:
        """Parse a Java-style .properties file with testlookup.* canonical keys.

        Unknown keys are ignored with a debug log (the pytest plugin names
        them in its header, see ``unknown_file_keys``); recognised keys land
        in the canonical nested config so the rest of the loader behaves as
        if the values had come from YAML.
        """
        config: dict[str, Any] = {}
        try:
            for key, val in cls._properties_pairs(path):
                target = cls.CANONICAL_MAP.get(key)
                if not target:
                    logger.debug("Unknown testlookup.properties key %r — ignored", key)
                    continue
                section, leaf = target
                config.setdefault(section, {})[leaf] = val
        except Exception as exc:
            logger.warning("Failed to parse properties file %s: %s", path, exc)
            return {}
        return config

    @classmethod
    def _apply_env_overlay(cls, config: dict[str, Any]) -> None:
        """Overlay environment variables onto config dict (mutates in place)."""
        for env_var, (section, key) in cls.ENV_MAP.items():
            val = os.environ.get(env_var)
            if val:
                config.setdefault(section, {})[key] = val

    @classmethod
    def _deep_merge(cls, base: dict, overlay: dict) -> None:
        """Recursively merge overlay into base (mutates base)."""
        for k, v in overlay.items():
            if isinstance(v, dict) and isinstance(base.get(k), dict):
                cls._deep_merge(base[k], v)
            elif v is not None:
                base[k] = v

    @classmethod
    def get(cls, config: dict[str, Any], dotpath: str, default: Any = None) -> Any:
        """Get a nested value using dot notation: 'server.url' → config['server']['url']."""
        parts = dotpath.split(".")
        cur = config
        for p in parts:
            if isinstance(cur, dict):
                cur = cur.get(p)
            else:
                return default
            if cur is None:
                return default
        return cur if cur != "" else default

    #: YAML keys read straight from the file, with no testlookup.* / TESTLOOKUP_* twin.
    YAML_ONLY_PATHS = frozenset({
        "reporting.client_name", "reporting.batch_size", "reporting.batch_interval_ms",
    })

    @classmethod
    def known_yaml_paths(cls) -> frozenset:
        """Every ``section.key`` this SDK reads from a YAML config file."""
        targets = list(cls.CANONICAL_MAP.values()) + list(cls.ENV_MAP.values())
        return frozenset(".".join(target) for target in targets) | cls.YAML_ONLY_PATHS

    @classmethod
    def unknown_file_keys(cls) -> list[tuple[str, Optional[str]]]:
        """Keys in the discovered config file that nothing reads.

        Returns ``(key, the known key it most resembles or None)`` pairs: every
        ``testlookup.*`` key of a properties file that is not in
        ``CANONICAL_MAP``, or every ``section.key`` of a YAML file that is not
        in ``known_yaml_paths()``. Only names are returned, never values.
        Best-effort: a file that cannot be read gives an empty list.
        """
        try:
            path = cls._find_config_file()
            if path is None:
                return []
            if str(path).endswith(".properties"):
                known = list(cls.CANONICAL_MAP)
                found = [
                    key for key, _ in cls._properties_pairs(path)
                    if key.startswith("testlookup.") and _PRINTABLE_NAME.match(key)
                ]
                return [
                    (key, _nearest(key, known, prefix="testlookup."))
                    for key in dict.fromkeys(found) if key not in cls.CANONICAL_MAP
                ]
            import yaml  # type: ignore[import-untyped]
            with open(path, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f)
            if not isinstance(data, dict):
                return []
            found = []
            for section, value in data.items():
                if isinstance(value, dict):
                    found.extend(f"{section}.{leaf}" for leaf in value)
                else:
                    found.append(str(section))
            known_paths = cls.known_yaml_paths()
            unknown: list[tuple[str, Optional[str]]] = []
            for key in dict.fromkeys(found):
                if key in known_paths or not _PRINTABLE_NAME.match(key):
                    continue
                # A testlookup.* key belongs in a properties file; name its YAML place.
                target = cls.CANONICAL_MAP.get(key)
                unknown.append((key, ".".join(target) if target else _nearest(key, sorted(known_paths))))
            return unknown
        except Exception as exc:  # noqa: BLE001 - a hint, never a reason to fail
            logger.debug("Could not check the config file for unknown keys (%s)", type(exc).__name__)
            return []


# ── Setting names ─────────────────────────────────────────────────────────────
#
# A misspelt setting is silent: TESTLOOKUP_APIKEY is simply never read, and the
# run reports nothing. The pytest plugin names such near-misses once, in its
# header (issue 985). Everything here returns names only, never a value.

_ENV_PREFIX = "TESTLOOKUP_"
#: Variables this SDK reads outside ``ConfigLoader.ENV_MAP`` (pytest plugin only).
EXTRA_ENV_NAMES = ("TESTLOOKUP_CAPTURE_HTTP", "TESTLOOKUP_STRICT")
#: Read by the TestLookup CLI or MCP server and not by this SDK. Never a
#: misspelling. (The CLI's TESTLOOKUP_URL and TESTLOOKUP_API_KEY are in ENV_MAP.)
OTHER_TOOL_ENV_NAMES = frozenset({
    "TESTLOOKUP_PROFILE", "TESTLOOKUP_CONFIG_DIR", "TESTLOOKUP_API_URL", "TESTLOOKUP_WEB_URL",
    "TESTLOOKUP_USERNAME", "TESTLOOKUP_PASSWORD", "TESTLOOKUP_ACCESS_TOKEN", "TESTLOOKUP_ENV_FILE",
    "TESTLOOKUP_REQUEST_TIMEOUT", "TESTLOOKUP_AUTH_TIMEOUT", "TESTLOOKUP_AUTH_MAX_CONNECTIONS",
})
OTHER_TOOL_ENV_PREFIXES = ("TESTLOOKUP_MCP_", "TESTLOOKUP_TELEMETRY_", "TESTLOOKUP_OTLP_")
#: How alike two names must be (difflib ratio, shared prefix removed) to count
#: as a misspelling. High on purpose: the server, its deploy scripts and its CI
#: use many other TESTLOOKUP_* names that must not be called typos.
NEAR_MISS_CUTOFF = 0.8
#: Only names of this shape are ever printed, so a stray secret is not.
_PRINTABLE_NAME = re.compile(r"[A-Za-z0-9_.\-]{1,64}\Z")


def known_env_names() -> tuple[str, ...]:
    """Every ``TESTLOOKUP_*`` variable this SDK reads, built from ``ENV_MAP``."""
    return tuple(ConfigLoader.ENV_MAP) + EXTRA_ENV_NAMES


def _nearest(name: str, candidates: Any, prefix: str = "") -> Optional[str]:
    """The known name a misspelt one most likely meant, or None.

    Names are compared without their shared prefix, which would otherwise
    make every pair look alike. A name that differs only in case or
    punctuation (``APIKEY`` / ``API_KEY``) always matches.
    """
    import difflib

    def bare(value: str) -> str:
        return value[len(prefix):].lower() if value.lower().startswith(prefix.lower()) else value.lower()

    def squashed(value: str) -> str:
        return "".join(ch for ch in bare(value) if ch.isalnum())

    by_bare: dict[str, str] = {}
    for candidate in candidates:
        if squashed(candidate) == squashed(name):
            return candidate
        by_bare.setdefault(bare(candidate), candidate)
    close = difflib.get_close_matches(bare(name), list(by_bare), n=1, cutoff=NEAR_MISS_CUTOFF)
    return by_bare[close[0]] if close else None


def unknown_env_settings(environ: Any = None) -> list[tuple[str, str]]:
    """Set ``TESTLOOKUP_*`` variables that look like a misspelt setting.

    Returns ``(name as set, the setting it resembles)`` pairs. A variable
    with no near match is left alone: it most likely belongs to another
    TestLookup tool. Never raises.
    """
    try:
        env = os.environ if environ is None else environ
        known = known_env_names()
        found: list[tuple[str, str]] = []
        for name in list(env):
            upper = name.upper()
            if not upper.startswith(_ENV_PREFIX) or name in known or not env.get(name):
                continue
            if upper in OTHER_TOOL_ENV_NAMES or upper.startswith(OTHER_TOOL_ENV_PREFIXES):
                continue
            if not _PRINTABLE_NAME.match(name):
                continue
            guess = _nearest(upper, known, prefix=_ENV_PREFIX)
            if guess:
                found.append((name, guess))
        return sorted(found)
    except Exception as exc:  # noqa: BLE001 - a hint, never a reason to fail
        logger.debug("Could not check the environment for misspelt settings (%s)", type(exc).__name__)
        return []


def setting_hints(limit: int = 5) -> list[str]:
    """One plain line per misspelt variable or unread config-file key (at most ``limit``)."""
    hints: list[str] = []
    try:
        pairs: list[tuple[str, Optional[str]]] = list(unknown_env_settings())
        pairs += ConfigLoader.unknown_file_keys()
        for name, guess in pairs:
            if not _PRINTABLE_NAME.match(str(name)):
                continue
            hint = f"testlookup: unknown setting {name}"
            if guess:
                hint += f" (did you mean {guess}?)"
            hints.append(hint)
    except Exception as exc:  # noqa: BLE001
        logger.debug("Could not build the setting hints (%s)", type(exc).__name__)
    if len(hints) > limit:
        hints = hints[:limit] + [f"testlookup: ... and {len(hints) - limit} more unknown settings"]
    return hints


# ── CI-context config bridge ──────────────────────────────────────────────────

def _ci_overrides_from_config(cfg: dict) -> dict:
    """Pull the user's explicit ci.* config values (file + env overlay) into
    the field names ``resolve_ci_context`` merges over auto-detection."""
    return {
        "ci_provider": ConfigLoader.get(cfg, "ci.provider"),
        "ci_repo":     ConfigLoader.get(cfg, "ci.repo"),
        "pr_number":   ConfigLoader.get(cfg, "ci.pr_number"),
        "ci_actor":    ConfigLoader.get(cfg, "ci.actor"),
        "ci_run_url":  ConfigLoader.get(cfg, "ci.run_url"),
    }


def _commit_range_overrides_from_config(cfg: dict) -> dict:
    """Pull the user's explicit commit-range config (file + env overlay) into
    the keys ``commit_range.collect_commit_range`` consumes."""
    return {
        "collect_commit_range": ConfigLoader.get(cfg, "ci.collect_commit_range"),
        "commit_range_base":    ConfigLoader.get(cfg, "ci.commit_range_base"),
    }


def _run_context_overrides_from_config(cfg: dict) -> dict:
    """The user's run-context config (file + env overlay) in the keys
    ``run_context.collect_run_context`` reads as ``overrides``."""
    return {
        "collect_run_context": ConfigLoader.get(cfg, "ci.collect_run_context"),
        "run_context_root":    ConfigLoader.get(cfg, "ci.run_context_root"),
        "runtime":             ConfigLoader.get(cfg, "ci.runtime"),
        "image_digests":       ConfigLoader.get(cfg, "ci.image_digests"),
    }


def _blames_run_context(resp: Any) -> bool:
    """A 422 whose body locates its error under ``run_context`` (never raises)."""
    try:
        return locates_run_context(resp.json())
    except Exception:
        return False


# ── Why a send failed ─────────────────────────────────────────────────────────

def _status_class(status: Any) -> str:
    """An HTTP status as the class the pytest plugin prints."""
    if status == 401:
        return "rejected (401)"
    if status == 403:
        return "refused (403)"
    return f"HTTP {status}"


def _failure_class(exc: BaseException) -> str:
    """``unreachable`` / ``rejected (401)`` / ``refused (403)`` / ``HTTP <status>`` /
    ``error (<type>)``. Never the exception's message, which can quote a URL or a header."""
    try:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if isinstance(status, int):
            return _status_class(status)
        if isinstance(exc, (httpx.TransportError, httpx.TimeoutException)):
            return "unreachable"
    except Exception:  # noqa: BLE001
        pass
    return f"error ({type(exc).__name__})"


# ── Credentials and TLS ───────────────────────────────────────────────────────

def _resolve_credentials(
    cfg: dict, token: Optional[str], api_key: Optional[str],
) -> tuple[Optional[str], Optional[str]]:
    """Return ``(token, api_key)`` with at most one of them set.

    Credentials resolve as a pair, layer by layer: explicit arguments, then
    environment variables, then the config file -- the first layer holding
    either one wins. Merging the layers first would let a stale API key in
    testlookup.properties beat a TESTLOOKUP_TOKEN set for this run. Within a
    layer an API key beats a token (same rule in the Java and JS SDKs), and a
    "token" carrying the ``qai_`` prefix is an API key whichever option it
    came through.
    """
    if not (token or api_key):
        token = os.environ.get("TESTLOOKUP_TOKEN") or None
        api_key = os.environ.get("TESTLOOKUP_API_KEY") or None
    if not (token or api_key):
        token = ConfigLoader.get(cfg, "auth.token")
        api_key = ConfigLoader.get(cfg, "auth.api_key")
    if api_key:
        return None, api_key
    if token and token.startswith(API_KEY_PREFIX):
        return None, token
    return token, None


def _auth_headers(token: Optional[str], api_key: Optional[str]) -> dict[str, str]:
    if api_key:
        return {"X-API-Key": api_key}
    return {"Authorization": f"Bearer {token}"}


def _resolve_verify(cfg: dict, verify_ssl: Any) -> Any:
    """The httpx ``verify`` value for a client.

    Precedence: the constructor's ``verify_ssl`` > testlookup.ca_cert_path /
    TESTLOOKUP_CA_CERT (trust only that bundle) > testlookup.insecure /
    TESTLOOKUP_INSECURE (no verification) > the system trust store. The
    insecure flag arrives as a string from properties files and env vars, so
    "true", "1", "yes" and "on" all count.

    A CA path becomes an ``ssl.SSLContext`` here: httpx 0.28 deprecates
    ``verify=<str>``, and that DeprecationWarning would fail a pytest run
    configured with ``-W error`` before the first test.
    """
    if verify_ssl is None:
        ca_path = ConfigLoader.get(cfg, "auth.ca_cert_path")
        insecure_raw = ConfigLoader.get(cfg, "auth.insecure")
        insecure = insecure_raw is True or (
            isinstance(insecure_raw, str)
            and insecure_raw.strip().lower() in ("1", "true", "yes", "on")
        )
        if ca_path:
            verify_ssl = str(ca_path)
        elif insecure:
            verify_ssl = False
        else:
            verify_ssl = True
    if isinstance(verify_ssl, (str, os.PathLike)):
        path = os.fspath(verify_ssl)
        if os.path.isdir(path):
            return ssl.create_default_context(capath=path)
        return ssl.create_default_context(cafile=path)
    return verify_ssl


# ── Reporter ──────────────────────────────────────────────────────────────────

class TestLookupReporter:
    """
    Entry point for creating live execution sessions.

    Parameters
    ----------
    base_url    : TestLookup server URL (e.g. "http://localhost:8000")
    token       : JWT access token obtained via /api/v1/auth/login. A value
                  with the ``qai_`` API-key prefix is sent as an API key.
    project_id  : UUID or name of the target project
    api_key     : API key from Admin → Project → Streaming API keys, sent as
                  ``X-API-Key``.
                  Wins over ``token`` when both are given.
    client_name : Human-readable label for this machine (default: hostname)
    framework   : Test framework name (default: testlookup.framework /
                  TESTLOOKUP_FRAMEWORK, else "python")
    batch_size  : Events per flush (default: 50)
    batch_interval_ms : Max ms between flushes (default: 100)
    verify_ssl  : True, False or a CA bundle path. Default: testlookup.ca_cert_path
                  / TESTLOOKUP_CA_CERT, else testlookup.insecure /
                  TESTLOOKUP_INSECURE, else the system trust store.
    commit_range_base : Base ref/SHA for local-git commit collection (US-8.1).
                  Overrides CI detection and the merge-base fallback.
    collect_commit_range : False disables commit collection entirely
                  (same as TESTLOOKUP_COMMIT_RANGE=0 / testlookup.commit_range=false).
    run_context_root : Directory whose lockfiles (poetry.lock, package-lock.json,
                  ...) are hashed into the run context (W23b). Default:
                  TESTLOOKUP_RUN_CONTEXT_ROOT / testlookup.run_context_root, else
                  the working directory.
    collect_run_context : False sends no run context at all (same as
                  TESTLOOKUP_RUN_CONTEXT=0 / testlookup.run_context=false).
                  Nothing is fetched over the network; see run_context.py.

    Every session() and the pytest plugin take build, branch, commit, launch,
    suite and release from config (testlookup.* keys / TESTLOOKUP_* env vars)
    unless the call passes its own value.
    """

    def __init__(
        self,
        base_url: Optional[str] = None,
        token: Optional[str] = None,
        project_id: Optional[str] = None,
        *,
        api_key: Optional[str] = None,
        client_name: Optional[str] = None,
        framework: Optional[str] = None,
        batch_size: int = BATCH_SIZE,
        batch_interval_ms: int = BATCH_INTERVAL_MS,
        verify_ssl: Any = None,
        commit_range_base: Optional[str] = None,
        collect_commit_range: Optional[bool] = None,
        run_context_root: Optional[str] = None,
        collect_run_context: Optional[bool] = None,
    ) -> None:
        # Resolve config from file + env vars, then overlay constructor args
        cfg = ConfigLoader.load()
        resolved_url = base_url or ConfigLoader.get(cfg, "server.url")
        resolved_token, resolved_api_key = _resolve_credentials(cfg, token, api_key)
        resolved_project = project_id or ConfigLoader.get(cfg, "project.id")

        if not resolved_url or not (resolved_token or resolved_api_key) or not resolved_project:
            raise ValueError(
                "base_url, an api_key or token, and project_id are required. "
                "Provide them as constructor args, in testlookup.properties, "
                "or via TESTLOOKUP_ENDPOINT / TESTLOOKUP_API_KEY (or TESTLOOKUP_TOKEN) "
                "/ TESTLOOKUP_PROJECT env vars."
            )

        self._base_url = resolved_url.rstrip("/")
        self._project_id = resolved_project
        self._client_name = client_name or ConfigLoader.get(cfg, "reporting.client_name") or socket.gethostname()
        self._framework = framework or ConfigLoader.get(cfg, "reporting.framework") or "python"
        # Session-level defaults: every session — session() and the pytest
        # plugin alike — gets these unless the caller passes its own value
        # (see _create_session). suite falls back to the launch label so users
        # who only set testlookup.launch still get a run-level suite; a blank
        # release lets the server use the project's default release.
        launch_name = ConfigLoader.get(cfg, "reporting.launch_name")
        self._session_defaults: dict[str, Any] = {
            "build_number": ConfigLoader.get(cfg, "ci.build_number"),
            "branch":       ConfigLoader.get(cfg, "ci.branch"),
            "commit_hash":  ConfigLoader.get(cfg, "ci.commit_hash"),
            "launch_name":  launch_name,
            "suite_name":   ConfigLoader.get(cfg, "reporting.suite_name") or launch_name,
            "release_name": ConfigLoader.get(cfg, "reporting.release_name"),
        }
        # CI context (US-4.3b): auto-detected from standard CI env vars, with
        # testlookup.ci_* config / TESTLOOKUP_CI_* env values winning. Merged
        # into every session-create payload; per-session args win over this.
        self._ci_context = resolve_ci_context(overrides=_ci_overrides_from_config(cfg))
        # Commit range (US-8.1): walked from local git ONCE per reporter and
        # reused by every session — the checkout doesn't change mid-run.
        # Collection is best-effort; None means "send nothing", which is the
        # honest answer when no base can be determined.
        self._commit_range = resolve_commit_range(
            explicit_base=commit_range_base,
            overrides=_commit_range_overrides_from_config(cfg),
            enabled=collect_commit_range,
        )
        # Run context (W23b FAIL-13): computed ONCE per reporter, locally (no
        # network), and sent on every session-create. None = send nothing.
        self._run_context = _collect_run_context(
            root=run_context_root,
            enabled=collect_run_context,
            overrides=_run_context_overrides_from_config(cfg),
        )
        self._batch_size = min(
            batch_size if batch_size != BATCH_SIZE else int(ConfigLoader.get(cfg, "reporting.batch_size", BATCH_SIZE)),
            MAX_BATCH_SIZE,
        )
        batch_ms = batch_interval_ms if batch_interval_ms != BATCH_INTERVAL_MS else int(ConfigLoader.get(cfg, "reporting.batch_interval_ms", BATCH_INTERVAL_MS))
        self._batch_interval = batch_ms / 1_000.0
        self._verify_ssl = _resolve_verify(cfg, verify_ssl)
        if self._verify_ssl is False:
            logger.warning(
                "TestLookupReporter: TLS verification disabled "
                "(testlookup.insecure / TESTLOOKUP_INSECURE / verify_ssl=False)."
            )

        self._http = httpx.AsyncClient(
            base_url=self._base_url,
            headers=_auth_headers(resolved_token, resolved_api_key),
            timeout=httpx.Timeout(connect=CONNECT_TIMEOUT, read=READ_TIMEOUT, write=10.0, pool=5.0),
            verify=self._verify_ssl,
        )

    @asynccontextmanager
    async def session(
        self,
        build_number: Optional[str] = None,
        branch: Optional[str] = None,
        commit_hash: Optional[str] = None,
        total_tests: Optional[int] = None,
        machine_id: Optional[str] = None,
        launch_name: Optional[str] = None,
        suite_name: Optional[str] = None,
        release_name: Optional[str] = None,
        ci_provider: Optional[str] = None,
        ci_repo: Optional[str] = None,
        pr_number: Optional[int] = None,
        ci_actor: Optional[str] = None,
        ci_run_url: Optional[str] = None,
        commit_range: Optional[list] = None,
        run_context: Optional[dict] = None,
    ):
        """
        Async context manager that manages the full session lifecycle:
          __aenter__ → register session with server
          yield      → LiveSession object for recording events
          __aexit__  → flush remaining events + mark session complete

        ``commit_range`` overrides the reporter-level local-git collection
        (US-8.1) for this session only; leave it None to use what the
        reporter walked at construction. ``run_context`` likewise replaces
        the reporter-level run context (W23b) for this session only.

        Any of build_number, branch, commit_hash, launch_name, suite_name and
        release_name left as None takes the configured default.
        """
        live = await self._create_session(
            build_number=build_number,
            branch=branch,
            commit_hash=commit_hash,
            total_tests=total_tests,
            machine_id=machine_id,
            launch_name=launch_name,
            suite_name=suite_name,
            release_name=release_name,
            ci_provider=ci_provider,
            ci_repo=ci_repo,
            pr_number=pr_number,
            ci_actor=ci_actor,
            ci_run_url=ci_run_url,
            commit_range=commit_range,
            run_context=run_context,
        )
        try:
            yield live
        finally:
            await live._shutdown()
            await self._close_session(live.session_id)

    async def _create_session(self, **kwargs) -> "LiveSession":
        """Register a new session with the server and return a LiveSession."""
        # Configured defaults (testlookup.* / TESTLOOKUP_*) fill whatever the
        # caller left as None. They are applied here, not in session(),
        # because the pytest plugin enters through this method: applied one
        # level up, testlookup.suite and testlookup.release never reached a
        # pytest run.
        for field, default in self._session_defaults.items():
            if kwargs.get(field) is None:
                kwargs[field] = default
        # The session's resolved suite is consumed both as a payload field
        # (server stamps LiveSession.suite_name / TestRun.primary_suite_name)
        # and as the LiveSession default for record() calls. Pop early so we
        # can pass it down to LiveSession without leaving it in payload twice.
        suite_for_session = kwargs.pop("suite_name", None)
        # CI context (US-4.3b): reporter-level resolution (auto-detection +
        # config/env overrides) is the default; explicit per-session values
        # always win. Pop the five typed fields so they merge exactly once.
        explicit_ci = {
            field: kwargs.pop(field, None)
            for field in ("ci_provider", "ci_repo", "pr_number", "ci_actor", "ci_run_url")
        }
        ci_context = dict(self._ci_context)
        ci_context.update({k: v for k, v in explicit_ci.items() if v is not None})
        # Commit range (US-8.1): reporter-level collection is the default, an
        # explicit per-session list wins. Popped so the generic kwargs splat
        # below can't also set it.
        commit_range = kwargs.pop("commit_range", None) or self._commit_range
        # Run context (W23b FAIL-13): the same rule -- an explicit per-session
        # value wins over the reporter-level collection.
        run_context = kwargs.pop("run_context", None) or self._run_context
        payload: dict[str, Any] = {
            "project_id": self._project_id,
            "client_name": self._client_name,
            "framework": self._framework,
            "machine_id": kwargs.pop("machine_id", None) or socket.gethostname(),
        }
        payload.update({k: v for k, v in kwargs.items() if v is not None})
        payload.update(ci_context)
        if commit_range:
            payload["commit_range"] = commit_range
        if suite_for_session is not None:
            payload["suite_name"] = suite_for_session
        if run_context:
            payload["run_context"] = run_context

        resp = await self._http.post("/api/v1/stream/sessions", json=payload)
        if resp.status_code == 422 and "run_context" in payload and _blames_run_context(resp):
            # Version skew (a server whose allowlist is older than this SDK):
            # results are never lost to metadata -- retry ONCE without it.
            logger.warning(
                "The server refused this run's run_context (422); "
                "registering the session without it."
            )
            payload.pop("run_context", None)
            resp = await self._http.post("/api/v1/stream/sessions", json=payload)
        resp.raise_for_status()
        data = resp.json()

        logger.info(
            "Session registered: session_id=%s run_id=%s",
            data["session_id"], data["run_id"],
        )
        return LiveSession(
            session_id=data["session_id"],
            session_token=data["session_token"],
            run_id=data["run_id"],
            http=self._http,
            base_url=self._base_url,
            batch_size=self._batch_size,
            batch_interval=self._batch_interval,
            suite_name=suite_for_session,
        )

    async def _close_session(self, session_id: str) -> None:
        """Close the session; the server writes the run's totals only here.

        While a results batch is still being admitted the server answers 409
        with ``Retry-After`` ("retry close"), so that answer is retried, a
        bounded number of times. Any other failure is logged once, never raised.
        """
        for attempt in range(1, CLOSE_ATTEMPTS + 1):
            try:
                resp = await self._http.delete(f"/api/v1/stream/sessions/{session_id}")
                if resp.status_code == 409 and attempt < CLOSE_ATTEMPTS:
                    retry_after = _parse_retry_after(resp.headers.get("Retry-After"))
                    delay = CLOSE_RETRY_DELAY_SECONDS if retry_after is None else retry_after
                    await asyncio.sleep(min(delay, CLOSE_MAX_DELAY_SECONDS))
                    continue
                resp.raise_for_status()
                logger.info("Session closed: %s", session_id)
            except Exception as exc:
                logger.warning("Failed to close session %s: %s", session_id, exc)
            return

    async def aclose(self) -> None:
        """Close the underlying HTTP client."""
        await self._http.aclose()


# ── Live Session ───────────────────────────────────────────────────────────────

def _add_timing(
    event: dict,
    started_at_ms: Optional[int],
    setup_ms: Optional[int],
    call_ms: Optional[int],
    teardown_ms: Optional[int],
    worker_id: Optional[str],
) -> None:
    """Put the optional execution-timing keys on a test_result event (only those given).

    Servers before EXEC-01 ignore unknown event keys, so sending them is
    always safe.
    """
    for key, value in (
        ("started_at_ms", started_at_ms),
        ("setup_ms", setup_ms),
        ("call_ms", call_ms),
        ("teardown_ms", teardown_ms),
    ):
        if value is not None:
            event[key] = int(value)
    if worker_id:
        event["worker_id"] = str(worker_id)[:64]


def _flush_lock(owner: Any) -> asyncio.Lock:
    """The lock that serialises taking a batch off ``owner``'s queue and posting it.

    Created on first use, inside the running loop: on Python 3.9 a lock made
    outside it binds to another loop (``LiveStream`` is built before
    ``async with``).
    """
    lock = getattr(owner, "_flush_lock_obj", None)
    if lock is None:
        lock = owner._flush_lock_obj = asyncio.Lock()
    return lock


async def _stop_flusher(owner: Any, task: Optional[asyncio.Task]) -> None:
    """Stop a background flusher without dropping a batch it is sending.

    Cancelling the task while it posted lost that batch: its events had
    already left the queue, and ``CancelledError`` skips ``except Exception``.
    A batch still on its way when the session then closed could also race
    the close. Taking the flush lock first waits for a post in flight (its
    retries included, within ``MAX_RETRY_TOTAL_SECONDS``); the flusher is
    then asleep or waiting on the lock with no events taken, so cancelling it
    loses nothing.
    """
    if task is None or task.done():
        return
    async with _flush_lock(owner):
        task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        # Expected: the flusher was cancelled above, with no events taken.
        pass


class LiveSession:
    """
    Represents an active test execution session.

    Accumulates events in an asyncio.Queue and flushes them in batches to the
    server. Back-pressure is applied if the queue grows beyond MAX_QUEUE_SIZE.
    """

    #: The longest one batch may spend retrying. The pytest plugin lowers it
    #: on its own session (``PYTEST_MAX_RETRY_TOTAL_SECONDS``).
    retry_cap_seconds: float = MAX_RETRY_TOTAL_SECONDS
    #: Why the most recent failed batch failed, as a class (see
    #: ``_failure_class``); None while every batch went through.
    last_failure: Optional[str] = None

    def __init__(
        self,
        session_id: str,
        session_token: str,
        run_id: str,
        http: httpx.AsyncClient,
        base_url: str,
        batch_size: int,
        batch_interval: float,
        suite_name: Optional[str] = None,
    ) -> None:
        self.session_id = session_id
        self.session_token = session_token
        self.run_id = run_id
        # Default suite applied to every record() event without an explicit
        # suite_name kw — keeps test runs linked to a single user-configured
        # suite identifier without per-test plumbing.
        self._default_suite_name = suite_name
        self._http = http
        self._base_url = base_url
        self._batch_size = batch_size
        self._batch_interval = batch_interval

        self._queue: asyncio.Queue[dict] = asyncio.Queue(maxsize=MAX_QUEUE_SIZE)
        self._flusher_task: Optional[asyncio.Task] = None
        self._stats = {"sent": 0, "failed": 0}
        # W23d AGT-14: the opt-in exchange posts, counted apart from the event stats.
        self._http_stats = {"http_exchanges_sent": 0, "http_exchanges_failed": 0}
        self._http_warned = False

        # Start the background flusher
        self._flusher_task = asyncio.create_task(
            self._flusher_loop(), name=f"testlookup-flusher-{session_id[:8]}"
        )

    # ── Public API ────────────────────────────────────────────────────────

    async def record(
        self,
        test_name: str,
        status: str,
        duration_ms: int = 0,
        *,
        suite_name: Optional[str] = None,
        class_name: Optional[str] = None,
        error: Optional[str] = None,
        stack_trace: Optional[str] = None,
        tags: Optional[list[str]] = None,
        metadata: Optional[dict] = None,
        started_at_ms: Optional[int] = None,
        setup_ms: Optional[int] = None,
        call_ms: Optional[int] = None,
        teardown_ms: Optional[int] = None,
        worker_id: Optional[str] = None,
    ) -> None:
        """
        Record a test result.

        Parameters
        ----------
        test_name   : Full test name / identifier
        status      : "PASSED" | "FAILED" | "SKIPPED" | "BROKEN"
        duration_ms : Execution duration in milliseconds
        suite_name  : Test suite / file name (optional)
        class_name  : Test class (optional)
        error       : Short error message (optional)
        stack_trace : Full stack trace (optional)
        tags        : List of tags (optional)
        metadata    : Extra key/value pairs (optional)
        started_at_ms : Epoch ms the test started, setup included (optional).
                        The event's ``timestamp_ms`` (now) is its finish.
        setup_ms / call_ms / teardown_ms : Phase split in ms (optional)
        worker_id   : Parallel worker / runner slot that ran it (optional)
        """
        event: dict[str, Any] = {
            "event_type": "test_result",
            "test_name": test_name,
            "status": status.upper(),
            "duration_ms": duration_ms,
            "timestamp_ms": int(time.time() * 1_000),
        }
        # Inherit the session-level default (resolved from testlookup.suite >
        # testlookup.launch in _create_session) when caller didn't pass one.
        effective_suite = suite_name if suite_name is not None else self._default_suite_name
        if effective_suite: event["suite_name"]  = effective_suite
        if class_name:    event["class_name"]  = class_name
        # Credentials that a failure message or traceback quotes are replaced
        # before the event is queued (the server redacts again on receipt).
        if error:         event["error_message"] = failure_text_pass(error)
        if stack_trace:   event["stack_trace"] = failure_text_pass(stack_trace)
        if tags:          event["tags"] = tags
        if metadata:      event["metadata"] = metadata
        _add_timing(event, started_at_ms, setup_ms, call_ms, teardown_ms, worker_id)

        await self._queue.put(event)

        # Flush eagerly if queue reached batch threshold
        if self._queue.qsize() >= self._batch_size:
            await self._flush_once()

    async def log(self, message: str, level: str = "INFO", metadata: Optional[dict] = None) -> None:
        """Record a log event (informational, not a test result)."""
        event: dict[str, Any] = {
            "event_type": "log",
            "test_name": None,
            "status": None,
            "metadata": {"level": level, "message": message, **(metadata or {})},
            "timestamp_ms": int(time.time() * 1_000),
        }
        await self._queue.put(event)

    async def metric(self, name: str, value: float, unit: str = "", metadata: Optional[dict] = None) -> None:
        """Record a numeric metric (e.g. memory usage, response time p99)."""
        event: dict[str, Any] = {
            "event_type": "metric",
            "test_name": name,
            "duration_ms": int(value),
            "metadata": {"value": value, "unit": unit, **(metadata or {})},
            "timestamp_ms": int(time.time() * 1_000),
        }
        await self._queue.put(event)

    @property
    def stats(self) -> dict:
        return dict(self._stats)

    @property
    def http_exchange_stats(self) -> dict:
        return dict(self._http_stats)

    async def record_http_exchanges(
        self, test_name: str, class_name: Optional[str], exchanges: list[dict],
    ) -> bool:
        """POST one test's captured (already redacted) exchanges to ``/api/v1/stream/http-exchanges``.

        ``test_name`` / ``class_name`` must be EXACTLY what the test's ``record()`` sent: the server
        derives the test case id from them. Best-effort: a non-2xx answer or a transport error is
        counted in ``http_exchange_stats`` and warned about once per session -- never raised, never a
        test failure. Returns whether the server accepted them."""
        if not exchanges:
            return False
        body: dict[str, Any] = {
            "session_id": self.session_id,
            "run_id": self.run_id,
            "test_name": test_name,
            "exchanges": exchanges[:20],
        }
        if class_name:
            body["class_name"] = class_name
        try:
            resp = await self._http.post("/api/v1/stream/http-exchanges", json=body)
            ok = 200 <= resp.status_code < 300
            reason = f"HTTP {resp.status_code}"
        except Exception as exc:  # noqa: BLE001 - capture never fails a run
            ok, reason = False, type(exc).__name__
        if ok:
            self._http_stats["http_exchanges_sent"] += len(body["exchanges"])
            return True
        self._http_stats["http_exchanges_failed"] += 1
        if not self._http_warned:
            self._http_warned = True
            logger.warning(
                "TestLookup did not store the captured HTTP exchanges (%s); results are unaffected. "
                "Further failures this session are counted, not logged.", reason,
            )
        return False

    # ── Internal ──────────────────────────────────────────────────────────

    async def _flusher_loop(self) -> None:
        """Background task: periodically drains the queue regardless of size."""
        while True:
            try:
                await asyncio.sleep(self._batch_interval)
                await self._flush_once()
            except asyncio.CancelledError:
                # Re-raise immediately — do NOT attempt to flush here.
                # When a task is cancelled, asyncio sets _must_cancel=True, which
                # causes any subsequent await inside this handler to be cancelled
                # too (the underlying future is cancelled before the coroutine even
                # sends the HTTP request).  _shutdown() handles the final drain in
                # the non-cancelled caller coroutine where awaits work normally.
                raise
            except Exception as exc:
                logger.debug("Flusher loop error (non-fatal): %s", exc)

    async def _flush_once(self) -> None:
        """Drain up to BATCH_SIZE events from the queue and POST them."""
        async with _flush_lock(self):
            if self._queue.empty():
                return

            batch: list[dict] = []
            try:
                for _ in range(self._batch_size):
                    batch.append(self._queue.get_nowait())
            except asyncio.QueueEmpty:
                # Expected: fewer than a batch's worth of events were queued.
                pass

            if not batch:
                return

            await self._post_batch(batch)

    async def _flush_all(self) -> None:
        """Drain all remaining events (called on shutdown)."""
        async with _flush_lock(self):
            while not self._queue.empty():
                batch: list[dict] = []
                try:
                    for _ in range(MAX_BATCH_SIZE):
                        batch.append(self._queue.get_nowait())
                except asyncio.QueueEmpty:
                    # Expected: the queue ran out before MAX_BATCH_SIZE events.
                    pass
                if batch:
                    await self._post_batch(batch)

    async def _post_batch(self, events: list[dict]) -> None:
        """POST a batch to the server with retry on transient errors.

        Retryable conditions: connect/read transport errors, HTTP 429
        (admission-gate rate-limit), HTTP 503 (Redis backpressure). On
        429/503 the server's ``Retry-After`` header is honoured exactly;
        otherwise we fall back to exponential backoff. Cumulative retry
        time is capped at ``MAX_RETRY_TOTAL_SECONDS`` so a misconfigured
        project surfaces a hard failure instead of buffering forever.
        """
        # Freeze identity before entering the retry loop. The server derives
        # each stable event ID from this batch ID and the event's list index.
        payload = {
            "session_id": self.session_id,
            "run_id": self.run_id,
            "batch_id": _new_protocol_id(),
            "events": events,
        }
        headers = {"X-Session-Token": self.session_token}
        deadline_started = time.monotonic()

        for attempt in range(1, MAX_RETRIES + 1):
            elapsed = time.monotonic() - deadline_started
            try:
                resp = await self._http.post(
                    "/api/v1/stream/events/batch",
                    json=payload,
                    headers=headers,
                )
                if resp.status_code == 401:
                    logger.error("Session token rejected — stopping flush")
                    self._stats["failed"] += len(events)
                    self.last_failure = _status_class(401)
                    return
                if resp.status_code in RETRYABLE_STATUS_CODES:
                    retry_after = resp.headers.get("Retry-After") if hasattr(resp, "headers") else None
                    delay = _compute_next_retry_delay(
                        retry_after_header=retry_after,
                        attempt=attempt,
                        total_elapsed_s=elapsed,
                        cap_total_s=self.retry_cap_seconds,
                    )
                    if delay is None or attempt == MAX_RETRIES:
                        logger.error(
                            "Batch POST giving up after HTTP %d "
                            "(attempt=%d events=%d elapsed=%.1fs cap=%.1fs run_id=%s)",
                            resp.status_code, attempt, len(events),
                            elapsed, self.retry_cap_seconds, self.run_id,
                        )
                        self._stats["failed"] += len(events)
                        self.last_failure = _status_class(resp.status_code)
                        return
                    logger.warning(
                        "Batch POST throttled: status=%d attempt=%d delay=%.2fs "
                        "retry_after=%r elapsed=%.1fs run_id=%s events=%d",
                        resp.status_code, attempt, delay, retry_after,
                        elapsed, self.run_id, len(events),
                    )
                    await asyncio.sleep(delay)
                    continue

                resp.raise_for_status()
                data = resp.json()
                self._stats["sent"] += data.get("accepted", len(events))
                return

            except (httpx.TransportError, httpx.TimeoutException) as exc:
                delay = _compute_next_retry_delay(
                    retry_after_header=None,
                    attempt=attempt,
                    total_elapsed_s=elapsed,
                    cap_total_s=self.retry_cap_seconds,
                )
                if delay is None or attempt == MAX_RETRIES:
                    logger.error(
                        "Batch POST failed after %d attempts "
                        "(events=%d elapsed=%.1fs cap=%.1fs run_id=%s): %s",
                        attempt, len(events), elapsed,
                        self.retry_cap_seconds, self.run_id, exc,
                    )
                    self._stats["failed"] += len(events)
                    self.last_failure = _failure_class(exc)
                    return
                logger.warning(
                    "Batch POST transport error: attempt=%d delay=%.2fs "
                    "elapsed=%.1fs run_id=%s events=%d error=%s",
                    attempt, delay, elapsed, self.run_id, len(events), exc,
                )
                await asyncio.sleep(delay)

            except Exception as exc:
                logger.error("Unexpected batch POST error (%d events): %s", len(events), exc)
                self._stats["failed"] += len(events)
                self.last_failure = _failure_class(exc)
                return

    async def _shutdown(self) -> None:
        """Stop the flusher task and drain any remaining events.

        The final flush MUST happen here (in the non-cancelled caller coroutine),
        not inside the flusher task's CancelledError handler.  When a task is
        cancelled, asyncio's internal _must_cancel flag causes every subsequent
        await inside that task to be cancelled as well — so any HTTP call made
        from the CancelledError handler is dropped silently.  By flushing here
        we avoid that pitfall entirely. ``_stop_flusher`` first waits for a
        batch the flusher is already posting, so cancelling it drops nothing.
        """
        await _stop_flusher(self, self._flusher_task)

        # Drain anything the flusher didn't send (runs in a non-cancelled context)
        await self._flush_all()

        logger.info(
            "Session %s shutdown: sent=%d failed=%d",
            self.session_id[:8], self._stats["sent"], self._stats["failed"],
        )


# ── API-key-only Live Stream ──────────────────────────────────────────────────

class LiveStream:
    """Stream test results using only an API key — no /sessions ceremony.

    The legacy ``TestLookupReporter`` requires the caller to supply a
    ``project_id`` plus a bag of CI metadata, then orchestrates an
    ``open session → batch → close`` round-trip. ``LiveStream`` skips all of
    that — the server derives ``project_id`` from the project-scoped API key
    and auto-creates the live session on the first batch.

    Quick start
    -----------
        async with LiveStream(api_key="qai_...", run_id="ci-build-42") as s:
            await s.record("test_login", "PASSED", 120)
            await s.record("test_logout", "FAILED", 340, error="...")

    The API key must be **project-scoped** and carry the ``stream:write``
    scope. Mint one in Admin → Project → Streaming API keys.

    Parameters
    ----------
    api_key     : Project-scoped API key (from env TESTLOOKUP_API_KEY by default)
    run_id      : Stable identifier for this run (CI build id, UUID, …)
    base_url    : Server URL (env TESTLOOKUP_URL by default)
    build_number, branch, commit_hash, framework, total_tests, machine_id,
    release_name, metadata : Optional CI metadata sent with the first batch.
    commit_range_base, collect_commit_range : Local-git commit collection
        (US-8.1) — pin the base ref, or pass False to skip collection.
    run_context_root, collect_run_context : The run context (W23b) — the
        directory whose lockfiles are hashed, or False to send none.
    batch_size, batch_interval_ms, verify_ssl : Batching/transport tuning.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        run_id: Optional[str] = None,
        *,
        base_url: Optional[str] = None,
        launch_name: Optional[str] = None,
        build_number: Optional[str] = None,
        branch: Optional[str] = None,
        commit_hash: Optional[str] = None,
        framework: Optional[str] = "python",
        total_tests: Optional[int] = None,
        machine_id: Optional[str] = None,
        release_name: Optional[str] = None,
        metadata: Optional[dict] = None,
        ci_provider: Optional[str] = None,
        ci_repo: Optional[str] = None,
        pr_number: Optional[int] = None,
        ci_actor: Optional[str] = None,
        ci_run_url: Optional[str] = None,
        commit_range_base: Optional[str] = None,
        collect_commit_range: Optional[bool] = None,
        run_context_root: Optional[str] = None,
        collect_run_context: Optional[bool] = None,
        batch_size: int = BATCH_SIZE,
        batch_interval_ms: int = BATCH_INTERVAL_MS,
        verify_ssl: Any = None,
    ) -> None:
        cfg = ConfigLoader.load()
        resolved_url = base_url or ConfigLoader.get(cfg, "server.url")
        resolved_key = api_key or ConfigLoader.get(cfg, "auth.api_key") or os.environ.get("TESTLOOKUP_API_KEY")
        resolved_launch = launch_name or ConfigLoader.get(cfg, "reporting.launch_name")
        # Run-level suite identifier: testlookup.suite wins, testlookup.launch
        # is the documented fallback. Stamped on every record() that doesn't
        # supply its own suite_name and sent on the first batch so the server
        # populates LiveSession.suite_name / TestRun.primary_suite_name.
        resolved_suite = (
            ConfigLoader.get(cfg, "reporting.suite_name")
            or resolved_launch
        )
        resolved_build = build_number or ConfigLoader.get(cfg, "ci.build_number")
        resolved_branch = branch or ConfigLoader.get(cfg, "ci.branch")
        resolved_commit = commit_hash or ConfigLoader.get(cfg, "ci.commit_hash")
        resolved_framework = framework if framework != "python" else (
            ConfigLoader.get(cfg, "reporting.framework") or framework
        )
        # testlookup.release / TESTLOOKUP_RELEASE, as for TestLookupReporter.
        # The server falls back to the project's default release when blank.
        resolved_release = release_name or ConfigLoader.get(cfg, "reporting.release_name")

        # TLS: verify_ssl > testlookup.ca_cert_path > testlookup.insecure >
        # system trust store — the same resolution TestLookupReporter uses.
        resolved_verify = _resolve_verify(cfg, verify_ssl)
        if not resolved_url:
            raise ValueError(
                "endpoint is required — set testlookup.endpoint in testlookup.properties, "
                "TESTLOOKUP_ENDPOINT/TESTLOOKUP_URL env var, or pass base_url=..."
            )
        if not resolved_key:
            raise ValueError(
                "api_key is required — set testlookup.api.key in testlookup.properties, "
                "TESTLOOKUP_API_KEY env var, or pass api_key=..."
            )
        if not run_id:
            raise ValueError("run_id is required — pick any stable identifier for this run")

        self._base_url = resolved_url.rstrip("/")
        self._api_key = resolved_key
        self._run_id = run_id
        self._batch_size = min(batch_size, MAX_BATCH_SIZE)
        self._batch_interval = batch_interval_ms / 1_000.0

        # Meta is sent on every call but only used by the server on the first
        # call to populate the auto-created session. Sending it on subsequent
        # calls is a no-op server-side.
        self._meta: dict[str, Any] = {}
        if resolved_build is not None:     self._meta["build_number"] = resolved_build
        if resolved_branch is not None:    self._meta["branch"] = resolved_branch
        if resolved_commit is not None:    self._meta["commit_hash"] = resolved_commit
        if resolved_framework is not None: self._meta["framework"] = resolved_framework
        if total_tests is not None:        self._meta["total_tests"] = total_tests
        if machine_id is not None:         self._meta["machine_id"] = machine_id
        if resolved_release is not None:   self._meta["release_name"] = resolved_release
        if resolved_launch is not None:    self._meta["launch_name"] = resolved_launch
        if resolved_suite is not None:     self._meta["suite_name"] = resolved_suite
        if metadata is not None:           self._meta["metadata"] = metadata
        # CI context (US-4.3b): /stream/ingest carries it inside
        # meta.metadata["ci_context"] — the server folds meta.metadata into
        # LiveSession.extra_metadata and upsert_test_run stamps the TestRun
        # from extra_metadata["ci_context"] at persist time. Precedence:
        # auto-detection < testlookup.ci_* config / TESTLOOKUP_CI_* env <
        # constructor kwargs < caller-supplied metadata["ci_context"] keys.
        ci_context = resolve_ci_context(
            {
                "ci_provider": ci_provider,
                "ci_repo": ci_repo,
                "pr_number": pr_number,
                "ci_actor": ci_actor,
                "ci_run_url": ci_run_url,
            },
            overrides=_ci_overrides_from_config(cfg),
        )
        if ci_context:
            meta_md = dict(self._meta.get("metadata") or {})
            meta_md["ci_context"] = {**ci_context, **(meta_md.get("ci_context") or {})}
            self._meta["metadata"] = meta_md
        # Commit range (US-8.1): /stream/ingest has no typed field, but the
        # server copies meta.metadata verbatim into LiveSession.extra_metadata
        # and reads extra_metadata["commit_range"] back at persist time — the
        # same channel ci_context rides. A caller-supplied
        # metadata["commit_range"] always wins over collection.
        commit_range = resolve_commit_range(
            explicit_base=commit_range_base,
            overrides=_commit_range_overrides_from_config(cfg),
            enabled=collect_commit_range,
        )
        if commit_range:
            meta_md = dict(self._meta.get("metadata") or {})
            if not meta_md.get("commit_range"):
                meta_md["commit_range"] = commit_range
                self._meta["metadata"] = meta_md
        # Run context (W23b FAIL-13): a TYPED meta field (never inside
        # meta.metadata, which the server drops a "run_context" from).
        run_context = _collect_run_context(
            root=run_context_root,
            enabled=collect_run_context,
            overrides=_run_context_overrides_from_config(cfg),
        )
        if run_context:
            self._meta["run_context"] = run_context
        # Cached for record() default — see LiveStream.record below.
        self._default_suite_name = resolved_suite

        if resolved_verify is False:
            logger.warning(
                "LiveStream %s: TLS verification disabled (testlookup.insecure / TESTLOOKUP_INSECURE / verify_ssl=False).",
                self._run_id,
            )

        self._http = httpx.AsyncClient(
            base_url=self._base_url,
            headers={"X-API-Key": self._api_key},
            timeout=httpx.Timeout(connect=CONNECT_TIMEOUT, read=READ_TIMEOUT, write=10.0, pool=5.0),
            verify=resolved_verify,
        )

        self._queue: asyncio.Queue[dict] = asyncio.Queue(maxsize=MAX_QUEUE_SIZE)
        self._flusher_task: Optional[asyncio.Task] = None
        self._heartbeat_task: Optional[asyncio.Task] = None
        self._stats = {"sent": 0, "failed": 0}
        self._session_id: Optional[str] = None  # set by the server on first batch
        # Wall-clock ms of the most recent real (non-heartbeat) event we
        # enqueued. Used to suppress heartbeats while the session is busy
        # so we don't add noise to a healthy stream.
        self._last_real_enqueue_ms: float = time.time() * 1_000

    # ── Lifecycle ─────────────────────────────────────────────────────────

    async def __aenter__(self) -> "LiveStream":
        self._flusher_task = asyncio.create_task(
            self._flusher_loop(), name=f"testlookup-livestream-{self._run_id[:24]}"
        )
        self._heartbeat_task = asyncio.create_task(
            self._heartbeat_loop(), name=f"testlookup-heartbeat-{self._run_id[:24]}"
        )
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.close()

    async def close(self) -> None:
        """Drain pending events, finalize the run, and close the HTTP client.

        On exit we post a ``run_complete`` event so the server closes the live
        session, runs ``upsert_test_run``, and queues the ingestion + analysis
        pipelines. Without this the session stays ``active`` in the DB and the
        run never shows up in Runs / Overview / Coverage / Failures / Trends.
        """
        # Waits for a batch the flusher is already posting before stopping it.
        await _stop_flusher(self, self._flusher_task)
        if self._heartbeat_task and not self._heartbeat_task.done():
            self._heartbeat_task.cancel()
            try:
                await self._heartbeat_task
            except asyncio.CancelledError:
                pass
        await self._flush_all()

        # Finalize the run server-side. Best-effort: a network error here
        # shouldn't mask an exception from the test body that prompted close().
        try:
            await self._post_batch([{
                "event_type": "run_complete",
                "timestamp_ms": int(time.time() * 1_000),
            }])
        except Exception as exc:  # pragma: no cover - logged, non-fatal
            logger.warning("LiveStream %s run_complete post failed: %s", self._run_id, exc)

        await self._http.aclose()
        logger.info(
            "LiveStream %s closed: sent=%d failed=%d",
            self._run_id, self._stats["sent"], self._stats["failed"],
        )

    # ── Public API (mirrors LiveSession) ──────────────────────────────────

    async def record(
        self,
        test_name: str,
        status: str,
        duration_ms: int = 0,
        *,
        suite_name: Optional[str] = None,
        class_name: Optional[str] = None,
        error: Optional[str] = None,
        stack_trace: Optional[str] = None,
        tags: Optional[list[str]] = None,
        metadata: Optional[dict] = None,
        started_at_ms: Optional[int] = None,
        setup_ms: Optional[int] = None,
        call_ms: Optional[int] = None,
        teardown_ms: Optional[int] = None,
        worker_id: Optional[str] = None,
    ) -> None:
        event: dict[str, Any] = {
            "event_type": "test_result",
            "test_name": test_name,
            "status": status.upper(),
            "duration_ms": duration_ms,
            "timestamp_ms": int(time.time() * 1_000),
        }
        # Inherit the run-level suite default (testlookup.suite > testlookup.launch)
        # when caller didn't pass an explicit suite_name.
        effective_suite = suite_name if suite_name is not None else self._default_suite_name
        if effective_suite: event["suite_name"]  = effective_suite
        if class_name:    event["class_name"]  = class_name
        # Credentials that a failure message or traceback quotes are replaced
        # before the event is queued (the server redacts again on receipt).
        if error:         event["error_message"] = failure_text_pass(error)
        if stack_trace:   event["stack_trace"] = failure_text_pass(stack_trace)
        if tags:          event["tags"] = tags
        if metadata:      event["metadata"] = metadata
        _add_timing(event, started_at_ms, setup_ms, call_ms, teardown_ms, worker_id)

        self._last_real_enqueue_ms = time.time() * 1_000
        await self._queue.put(event)
        if self._queue.qsize() >= self._batch_size:
            await self._flush_once()

    async def log(self, message: str, level: str = "INFO", metadata: Optional[dict] = None) -> None:
        self._last_real_enqueue_ms = time.time() * 1_000
        await self._queue.put({
            "event_type": "log",
            "test_name": None,
            "status": None,
            "metadata": {"level": level, "message": message, **(metadata or {})},
            "timestamp_ms": int(time.time() * 1_000),
        })

    async def metric(self, name: str, value: float, unit: str = "", metadata: Optional[dict] = None) -> None:
        self._last_real_enqueue_ms = time.time() * 1_000
        await self._queue.put({
            "event_type": "metric",
            "test_name": name,
            "duration_ms": int(value),
            "metadata": {"value": value, "unit": unit, **(metadata or {})},
            "timestamp_ms": int(time.time() * 1_000),
        })

    @property
    def stats(self) -> dict:
        return {**self._stats, "session_id": self._session_id, "run_id": self._run_id}

    # ── Internal ──────────────────────────────────────────────────────────

    async def _flusher_loop(self) -> None:
        while True:
            try:
                await asyncio.sleep(self._batch_interval)
                await self._flush_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug("LiveStream flusher loop error (non-fatal): %s", exc)

    async def _heartbeat_loop(self) -> None:
        """Periodic driver — wakes every ``HEARTBEAT_INTERVAL`` and asks
        the helper whether to emit. Kept tiny so the testable decision
        logic lives in ``_maybe_emit_heartbeat`` instead of being trapped
        behind ``asyncio.sleep``.
        """
        while True:
            try:
                await asyncio.sleep(HEARTBEAT_INTERVAL)
                await self._maybe_emit_heartbeat()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug("LiveStream heartbeat loop error (non-fatal): %s", exc)

    async def _maybe_emit_heartbeat(self) -> bool:
        """Enqueue a ``live_heartbeat`` event if the SDK has been silent
        for at least ``HEARTBEAT_INTERVAL`` seconds. Returns ``True``
        when a heartbeat was actually enqueued, ``False`` when
        suppressed (the session is busy).

        Mirrors the Java SDK's behaviour: bumps the server's Redis
        ``last_event_at`` so the idle-session reaper doesn't kill a
        legitimately-running session during a long inter-test gap.
        We intentionally do NOT update ``_last_real_enqueue_ms`` for
        heartbeats — that timer tracks *real* activity, so heartbeats
        suppressing themselves would defeat the point.
        """
        idle_s = time.time() - (self._last_real_enqueue_ms / 1_000.0)
        if idle_s < HEARTBEAT_INTERVAL:
            return False
        await self._queue.put({
            "event_type": "live_heartbeat",
            "timestamp_ms": int(time.time() * 1_000),
        })
        return True

    async def _flush_once(self) -> None:
        async with _flush_lock(self):
            if self._queue.empty():
                return
            batch: list[dict] = []
            try:
                for _ in range(self._batch_size):
                    batch.append(self._queue.get_nowait())
            except asyncio.QueueEmpty:
                # Expected: fewer than a batch's worth of events were queued.
                pass
            if batch:
                await self._post_batch(batch)

    async def _flush_all(self) -> None:
        async with _flush_lock(self):
            while not self._queue.empty():
                batch: list[dict] = []
                try:
                    for _ in range(MAX_BATCH_SIZE):
                        batch.append(self._queue.get_nowait())
                except asyncio.QueueEmpty:
                    # Expected: the queue ran out before MAX_BATCH_SIZE events.
                    pass
                if batch:
                    await self._post_batch(batch)

    async def _post_batch(self, events: list[dict]) -> None:
        """POST a batch to the API-key ingest endpoint with retry policy.

        Same retry contract as ``LiveSession._post_batch``: 429/503 are
        retryable with exact ``Retry-After`` honouring, transport errors
        retry with exponential backoff, cumulative retry time capped at
        ``MAX_RETRY_TOTAL_SECONDS``.
        """
        # Generate the batch identity once, before the retry loop. The server
        # derives stable event identity from batch_id plus list position.
        payload: dict[str, Any] = {
            "run_id": self._run_id,
            "batch_id": _new_protocol_id(),
            "events": events,
        }
        if self._meta:
            payload["meta"] = self._meta
        deadline_started = time.monotonic()

        for attempt in range(1, MAX_RETRIES + 1):
            elapsed = time.monotonic() - deadline_started
            try:
                resp = await self._http.post("/api/v1/stream/ingest", json=payload)
                if (
                    resp.status_code == 422
                    and "run_context" in self._meta
                    and _blames_run_context(resp)
                ):
                    # Version skew (W23b): results are never lost to metadata.
                    # Dropped from self._meta (== payload["meta"]) so this
                    # batch's retry and every later batch go without it.
                    logger.warning(
                        "LiveStream %s: the server refused the run_context (422); "
                        "sending without it.", self._run_id,
                    )
                    self._meta.pop("run_context", None)
                    resp = await self._http.post("/api/v1/stream/ingest", json=payload)
                if resp.status_code in (401, 403):
                    logger.error(
                        "LiveStream auth failed (%s) — stopping flush: %s",
                        resp.status_code, resp.text,
                    )
                    self._stats["failed"] += len(events)
                    return
                if resp.status_code in RETRYABLE_STATUS_CODES:
                    retry_after = resp.headers.get("Retry-After") if hasattr(resp, "headers") else None
                    delay = _compute_next_retry_delay(
                        retry_after_header=retry_after,
                        attempt=attempt,
                        total_elapsed_s=elapsed,
                    )
                    if delay is None or attempt == MAX_RETRIES:
                        logger.error(
                            "LiveStream giving up after HTTP %d "
                            "(attempt=%d events=%d elapsed=%.1fs cap=%.1fs run_id=%s)",
                            resp.status_code, attempt, len(events),
                            elapsed, MAX_RETRY_TOTAL_SECONDS, self._run_id,
                        )
                        self._stats["failed"] += len(events)
                        return
                    logger.warning(
                        "LiveStream throttled: status=%d attempt=%d delay=%.2fs "
                        "retry_after=%r elapsed=%.1fs run_id=%s events=%d",
                        resp.status_code, attempt, delay, retry_after,
                        elapsed, self._run_id, len(events),
                    )
                    await asyncio.sleep(delay)
                    continue

                resp.raise_for_status()
                data = resp.json()
                self._stats["sent"] += data.get("accepted", len(events))
                if not self._session_id:
                    self._session_id = data.get("session_id")
                return
            except (httpx.TransportError, httpx.TimeoutException) as exc:
                delay = _compute_next_retry_delay(
                    retry_after_header=None,
                    attempt=attempt,
                    total_elapsed_s=elapsed,
                )
                if delay is None or attempt == MAX_RETRIES:
                    logger.error(
                        "LiveStream POST failed after %d attempts "
                        "(events=%d elapsed=%.1fs cap=%.1fs run_id=%s): %s",
                        attempt, len(events), elapsed,
                        MAX_RETRY_TOTAL_SECONDS, self._run_id, exc,
                    )
                    self._stats["failed"] += len(events)
                    return
                logger.warning(
                    "LiveStream transport error: attempt=%d delay=%.2fs "
                    "elapsed=%.1fs run_id=%s events=%d error=%s",
                    attempt, delay, elapsed, self._run_id, len(events), exc,
                )
                await asyncio.sleep(delay)
            except Exception as exc:
                logger.error("Unexpected LiveStream POST error (%d events): %s", len(events), exc)
                self._stats["failed"] += len(events)
                return


# ── Pytest Plugin ─────────────────────────────────────────────────────────────
#
# Register automatically when installed:
#   [options.entry_points]
#   pytest11 = testlookup = testlookup_reporter:pytest_plugin
#
# Or load manually in conftest.py:
#   pytest_plugins = ["testlookup_reporter"]

def pytest_addoption(parser):  # noqa: D401
    """Add TestLookup CLI options to pytest.

    The flags default to empty: environment variables reach the plugin
    through ConfigLoader like every other path, so TESTLOOKUP_ENDPOINT beats
    TESTLOOKUP_URL here exactly as it does for LiveStream.
    """
    group = parser.getgroup("testlookup", "TestLookup live reporting")
    group.addoption("--testlookup-url",     default="", help="Server URL (TESTLOOKUP_ENDPOINT / TESTLOOKUP_URL)")
    group.addoption("--testlookup-api-key", default="", help="API key, sent as X-API-Key (TESTLOOKUP_API_KEY)")
    group.addoption("--testlookup-token",   default="", help="JWT access token (TESTLOOKUP_TOKEN)")
    group.addoption("--testlookup-project", default="", help="Project UUID or name (TESTLOOKUP_PROJECT / TESTLOOKUP_PROJECT_ID)")
    group.addoption("--testlookup-build",   default="", help="Build number (TESTLOOKUP_BUILD)")
    group.addoption("--testlookup-branch",  default="", help="Git branch (TESTLOOKUP_BRANCH)")
    group.addoption("--testlookup-launch",  default="", help="Launch label (TESTLOOKUP_LAUNCH)")
    group.addoption(
        "--testlookup-capture-http", action="store_true", default=False,
        help="Capture each test's requests / httpx exchanges, redacted, beside its result "
             "(opt-in; TESTLOOKUP_CAPTURE_HTTP=1 / testlookup.capture_http=true)",
    )
    group.addoption(
        "--testlookup-strict", action="store_true", default=False,
        help="Exit non-zero when this run was meant to report to TestLookup and its results "
             "could not be sent (TESTLOOKUP_STRICT=1 / testlookup_strict ini option / "
             "testlookup.strict=true). Off by default: reporting never fails a run.",
    )
    try:
        parser.addini(
            "testlookup_strict", type="bool", default=False,
            help="Same as --testlookup-strict.",
        )
    except Exception as exc:  # noqa: BLE001 - an option that cannot be added is not worth a run
        logger.debug("Could not add the testlookup_strict ini option (%s)", type(exc).__name__)


def pytest_configure(config):  # noqa: D401
    """Attach the reporter plugin if configuration is present.

    Resolution order: CLI flags → env vars → testlookup.properties / testlookup.yaml.
    If a config file or env vars are present, the plugin activates without any
    CLI flags — matches ReportPortal's auto-discovery behaviour.
    """
    cfg = ConfigLoader.load()
    url     = config.getoption("--testlookup-url",     default="") or ConfigLoader.get(cfg, "server.url", "")
    api_key = config.getoption("--testlookup-api-key", default="")
    token   = config.getoption("--testlookup-token",   default="")
    project = config.getoption("--testlookup-project", default="") or ConfigLoader.get(cfg, "project.id", "")
    # Credentials from config apply only when no flag supplied one; the
    # reporter resolves them itself, so here they only decide activation.
    has_credential = bool(api_key or token) or any(_resolve_credentials(cfg, None, None))

    plugin: Optional[_TestLookupPytestPlugin] = None
    start_error = ""
    if url and has_credential and project:
        try:
            plugin = _TestLookupPytestPlugin(
                base_url=url,
                token=token or None,
                project_id=project,
                build_number=config.getoption("--testlookup-build", default=""),
                branch=config.getoption("--testlookup-branch", default=""),
                launch_name=config.getoption("--testlookup-launch", default=""),
                api_key=api_key or None,
                capture_http=capture_enabled(
                    config.getoption("--testlookup-capture-http", default=False),
                    env=os.environ,
                    config_value=ConfigLoader.get(cfg, "reporting.capture_http"),
                ),
            )
        except Exception as exc:  # noqa: BLE001 - reporting never stops the tests
            # For example a TESTLOOKUP_CA_CERT path that does not exist. An
            # exception here ends pytest before the first test; the run goes
            # on without live reporting instead, and the header says why.
            start_error = f"the reporter could not start ({type(exc).__name__})"
            logger.warning(
                "TestLookup live reporting is off for this run: %s. The tests run as normal.",
                start_error,
            )
        else:
            config.pluginmanager.register(plugin, "testlookup_live")
    try:
        config._testlookup_status = _PytestStatus.describe(
            config, cfg, plugin, url=url, has_credential=has_credential,
            project=project, start_error=start_error,
        )
    except Exception as exc:  # noqa: BLE001 - the status lines are a courtesy
        logger.debug("Could not prepare the TestLookup status lines (%s)", type(exc).__name__)


# ── What the pytest plugin prints (issue 985) ─────────────────────────────────
#
# One header line and one closing line, so a run says whether its results
# reached TestLookup. A project that merely has this package installed, with no
# TestLookup setting anywhere, sees nothing. No line carries a key or a token.

#: The exit status strict mode gives a run that passed but did not report.
STRICT_EXIT_STATUS = 1
_TRUE_WORDS = ("1", "true", "yes", "on")
#: Every flag ``pytest_addoption`` adds (a test keeps the two in step).
PYTEST_FLAGS = (
    "--testlookup-url", "--testlookup-api-key", "--testlookup-token", "--testlookup-project",
    "--testlookup-build", "--testlookup-branch", "--testlookup-launch",
    "--testlookup-capture-http", "--testlookup-strict",
)


def _is_true(value: Any) -> bool:
    return value is True or (isinstance(value, str) and value.strip().lower() in _TRUE_WORDS)


def _display_address(url: Any) -> str:
    """The server address without any user:password@, query or fragment."""
    try:
        from urllib.parse import urlsplit

        text = str(url or "")
        parts = urlsplit(text)
        if not parts.scheme or not parts.hostname:
            # Not a full URL (for example "localhost:8000"): show it as given
            # unless it could hold a password.
            return "(address not shown)" if "@" in text else text.split("?", 1)[0].split("#", 1)[0]
        host = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
        port = f":{parts.port}" if parts.port else ""
        return f"{parts.scheme}://{host}{port}{parts.path.rstrip('/')}"
    except Exception:  # noqa: BLE001
        return "(address not shown)"


def _failure_sentence(failure: str, address: str) -> str:
    """A failure class (``_failure_class``) as a clause for the status lines."""
    server = f"the server at {address}" if address else "the server"
    if failure == "unreachable":
        return f"{server} is unreachable"
    if failure == _status_class(401):
        return f"{server} rejected the API key or token (401)"
    if failure == _status_class(403):
        return f"{server} refused the request (403)"
    if failure.startswith("HTTP "):
        return f"{server} answered {failure}"
    return f"the reporter stopped with an {failure}"


def _missing_settings(url: Any, has_credential: bool, project: Any) -> str:
    missing = [
        name for name, present in (
            ("TESTLOOKUP_ENDPOINT", url), ("TESTLOOKUP_API_KEY", has_credential),
            ("TESTLOOKUP_PROJECT", project),
        ) if not present
    ]
    if len(missing) == 1:
        return f"{missing[0]} is not set"
    return f"{', '.join(missing[:-1])} and {missing[-1]} are not set"


class _PytestStatus:
    """What one pytest run should be told about its TestLookup reporting."""

    def __init__(self) -> None:
        self.plugin: Optional[_TestLookupPytestPlugin] = None
        self.address = ""
        self.project = ""
        self.off_reason = ""
        #: Misspelt variables and unread config-file keys, one line each.
        self.hints: list[str] = []
        self.strict = False
        #: False when nothing on this machine asks for reporting: say nothing.
        self.asked_for = False
        self.header_shown = False
        self.strict_applied = False

    @classmethod
    def describe(
        cls, config: Any, cfg: dict, plugin: Any, *,
        url: Any, has_credential: bool, project: Any, start_error: str = "",
    ) -> "_PytestStatus":
        status = cls()
        status.plugin = plugin
        status.address = _display_address(url)
        status.project = str(project or "")
        status.hints = setting_hints()
        status.strict = cls._strict_requested(config, cfg)
        if plugin is None:
            status.off_reason = start_error or _missing_settings(url, has_credential, project)
        status.asked_for = plugin is not None or bool(status.hints) or cls._settings_present(config)
        return status

    @staticmethod
    def _option(config: Any, name: str) -> Any:
        try:
            return config.getoption(name, default=None)
        except Exception:  # noqa: BLE001
            return None

    @classmethod
    def _strict_requested(cls, config: Any, cfg: dict) -> bool:
        if cls._option(config, "--testlookup-strict") or _is_true(os.environ.get("TESTLOOKUP_STRICT")):
            return True
        if _is_true(ConfigLoader.get(cfg, "reporting.strict")):
            return True
        try:
            return bool(config.getini("testlookup_strict"))
        except Exception:  # noqa: BLE001 - no such ini option on this config
            return False

    @classmethod
    def _settings_present(cls, config: Any) -> bool:
        """A TestLookup flag, variable or config file exists, so a line is welcome.

        The ``testlookup_strict`` ini option alone does not count: a repository
        sets it once for CI, and a developer with nothing configured stays quiet.
        """
        if any(os.environ.get(name) for name in known_env_names()):
            return True
        if any(cls._option(config, flag) for flag in PYTEST_FLAGS):
            return True
        return ConfigLoader._find_config_file() is not None

    # ── lines ─────────────────────────────────────────────────────────────

    def _start_failure(self) -> Optional[str]:
        return getattr(self.plugin, "_start_failure", None)

    def problem(self) -> Optional[str]:
        """Why this run's results did not (all) reach TestLookup, or None."""
        if self.plugin is None:
            return f"reporting OFF: {self.off_reason}" if self.asked_for else None
        failure = self._start_failure()
        if failure:
            return f"no results sent: {_failure_sentence(failure, self.address)}"
        live = getattr(self.plugin, "_live", None)
        failed = live.stats.get("failed", 0) if live is not None else 0
        if not failed:
            return None
        text = f"{_count(live.stats.get('sent', 0))} sent, {failed} failed to send (run {live.run_id})"
        if live.last_failure:
            text += f": {_failure_sentence(live.last_failure, self.address)}"
        return text

    def header_lines(self) -> list[str]:
        if not self.asked_for:
            return []
        if self.plugin is None:
            first = f"testlookup: reporting OFF: {self.off_reason}"
        elif self._start_failure():
            sentence = _failure_sentence(self._start_failure() or "", self.address)
            first = f"testlookup: reporting OFF: {sentence}. The tests run as normal."
        else:
            build = getattr(self.plugin, "_build_number", "")
            first = f"testlookup: live reporting ON -> {self.address}, project {self.project}, build {build}"
        return [first] + self.hints

    def summary_lines(self) -> list[str]:
        if not self.asked_for:
            return []
        consequence = (
            f"Strict mode is on, so pytest exits with status {STRICT_EXIT_STATUS}."
            if self.strict_applied else "The test run itself was not affected."
        )
        lines = [] if self.header_shown else list(self.hints)
        problem = self.problem()
        if self.plugin is None:
            # The header already said OFF; repeat it only where it was not
            # shown (pytest -q) or where it now explains the exit status.
            if not self.header_shown or self.strict_applied:
                closing = f". {consequence}" if self.strict_applied else ""
                lines.insert(0, f"testlookup: {problem}{closing}")
        elif problem:
            lines.insert(0, f"testlookup: {problem}. {consequence}")
        else:
            live = getattr(self.plugin, "_live", None)
            if live is not None:
                sent = _count(live.stats.get("sent", 0))
                lines.insert(0, f"testlookup: {sent} sent, 0 failed to send (run {live.run_id})")
        return lines


def _count(sent: Any) -> str:
    return "1 result" if sent == 1 else f"{sent} results"


def _status_of(config: Any) -> Optional[_PytestStatus]:
    status = getattr(config, "_testlookup_status", None)
    return status if isinstance(status, _PytestStatus) else None


def _apply_strict(session: Any) -> None:
    """Strict mode: a run that passed, was meant to report and did not, exits non-zero.

    Only an exit status of 0 is changed; a run that already failed keeps its own status.
    """
    try:
        status = _status_of(getattr(session, "config", None))
        if status is None or not status.strict or status.strict_applied:
            return
        if status.problem() is None or getattr(session, "exitstatus", None) != 0:
            return
        session.exitstatus = STRICT_EXIT_STATUS
        status.strict_applied = True
    except Exception as exc:  # noqa: BLE001
        logger.debug("Could not apply TestLookup strict mode (%s)", type(exc).__name__)


def pytest_report_header(config):  # noqa: D401
    """One line under pytest's own header: reporting ON, or OFF and why."""
    try:
        status = _status_of(config)
        if status is None:
            return None
        lines = status.header_lines()
        status.header_shown = bool(lines)
        return lines or None
    except Exception as exc:  # noqa: BLE001 - a status line never stops the tests
        logger.debug("Could not write the TestLookup header line (%s)", type(exc).__name__)
        return None


def pytest_sessionfinish(session, exitstatus):  # noqa: D401
    """Strict mode for a run whose plugin never started (it has no hook of its own)."""
    _apply_strict(session)


def pytest_terminal_summary(terminalreporter, exitstatus, config):  # noqa: D401
    """One closing line: how many results were sent, or why none were."""
    try:
        status = _status_of(config)
        if status is None:
            return
        for line in status.summary_lines():
            terminalreporter.write_line(line)
    except Exception as exc:  # noqa: BLE001 - a status line never stops the tests
        logger.debug("Could not write the TestLookup closing line (%s)", type(exc).__name__)


def _report_start_ms(report: Any) -> Optional[int]:
    """Epoch ms a pytest phase report started, where this pytest stamps it."""
    start = getattr(report, "start", None)
    if isinstance(start, (int, float)) and not isinstance(start, bool) and start > 0:
        return int(start * 1_000)
    return None


class _TestLookupPytestPlugin:
    """Pytest plugin that streams results to TestLookup during the test run."""

    def __init__(
        self,
        base_url: str,
        token: Optional[str] = None,
        project_id: Optional[str] = None,
        build_number: str = "",
        branch: str = "",
        launch_name: str = "",
        *,
        api_key: Optional[str] = None,
        capture_http: bool = False,
    ) -> None:
        self._reporter = TestLookupReporter(
            base_url=base_url,
            token=token,
            api_key=api_key,
            project_id=project_id,
            # "pytest" is this plugin's default, not the user's choice, so
            # testlookup.framework / TESTLOOKUP_FRAMEWORK still wins.
            framework=ConfigLoader.get(ConfigLoader.load(), "reporting.framework") or "pytest",
        )
        # Branch, commit, launch, suite and release fall back to config inside
        # _create_session; the build needs a value either way.
        self._build_number = (
            build_number
            or self._reporter._session_defaults["build_number"]
            or f"pytest-{int(time.time())}"
        )
        self._branch = branch
        self._launch_name = launch_name
        self._live: Optional[LiveSession] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        #: nodeids already streamed, so a test is recorded once even
        #: though pytest emits a report for setup, call and teardown.
        self._recorded: set = set()
        #: nodeid -> (setup_ms, started_at_ms) from its setup report, so the
        #: call report can send the phase split and when the test began.
        self._setup: dict = {}
        # W23d AGT-14: None unless the run opted in -- then nothing is wrapped
        # either. The reporter's own client is excluded by identity.
        self._capture: Optional[HttpCapture] = (
            HttpCapture(exclude=[self._reporter._http]) if capture_http else None
        )
        #: Why the session could not be created, as a class (``_failure_class``).
        self._start_failure: Optional[str] = None

    # ── pytest hooks ──────────────────────────────────────────────────────

    def pytest_runtest_setup(self, item):
        """Start capturing this test's HTTP exchanges (opt-in runs only)."""
        if self._capture is not None:
            self._capture.start(item.nodeid)

    def _post_captured(self, test_name: str) -> None:
        """Send what the capture recorded for the test just decided -- once, best-effort."""
        if self._capture is None or self._live is None or self._loop is None:
            return
        exchanges = self._capture.stop()
        if not exchanges:
            return
        try:
            self._loop.run_until_complete(self._live.record_http_exchanges(test_name, None, exchanges))
        except Exception as exc:  # noqa: BLE001 - capture never fails a test
            logger.warning("Could not send the captured HTTP exchanges (%s)", type(exc).__name__)

    def pytest_sessionstart(self, session):
        self._loop = asyncio.new_event_loop()
        try:
            self._live = self._loop.run_until_complete(
                self._reporter._create_session(
                    build_number=self._build_number,
                    branch=self._branch or None,
                    launch_name=self._launch_name or None,
                )
            )
        except Exception as exc:  # noqa: BLE001 - reporting never stops the tests
            # An exception here is a pytest INTERNALERROR and no test runs.
            # A server that is down or refusing costs this run its live
            # report, nothing else: every later hook returns at once while
            # ``self._live`` is None.
            logger.warning(
                "TestLookup live reporting is off for this run: the session "
                "could not be created (%s: %s). The tests run as normal.",
                type(exc).__name__, exc,
            )
            self._start_failure = _failure_class(exc)
            self._live = None
            try:
                self._loop.run_until_complete(self._reporter.aclose())
            except Exception:  # noqa: BLE001 - best-effort cleanup
                pass
            self._loop.close()
            self._loop = None
            return
        # The batch POST retries inline, in the test process. Keep that wait
        # short here; the general budget suits a long-lived service, not a CI job.
        self._live.retry_cap_seconds = PYTEST_MAX_RETRY_TOTAL_SECONDS
        logger.info("TestLookup live session started: %s", self._live.session_id)
        if self._capture is not None:
            self._capture.install()

    def pytest_runtest_logreport(self, report):
        """Stream a result for every test, whichever phase decided its fate.

        pytest emits three reports per test -- ``setup``, ``call`` and
        ``teardown``. Listening only to ``call`` silently dropped two whole
        classes of outcome:

        * A test that errors in a fixture produces a failed ``setup`` report
          and **no** ``call`` report at all. A conftest fixture raising (DB
          unreachable, missing env var) made pytest exit 1 with "50 errors"
          while TestLookup received a session containing zero results -- so the
          pass rate and the release-risk signal read "nothing wrong" rather
          than "everything broke".
        * ``@pytest.mark.skip`` resolves during ``setup`` too, so skip counts
          were always 0 and the ``elif report.skipped`` branch below was
          reachable only for an imperative ``pytest.skip()`` mid-test.

        A teardown failure is recorded as its own ``BROKEN`` entry, mirroring
        pytest's own "1 passed, 1 error" duality -- the test really did pass,
        and the cleanup really did fail.
        """
        if self._live is None or self._loop is None:
            return
        if report.when not in ("setup", "call", "teardown"):
            return

        nodeid = report.nodeid
        suffix = ""
        phase_ms = int(getattr(report, "duration", 0) * 1_000)
        phase_start = _report_start_ms(report)
        timing: dict = {"worker_id": os.environ.get("PYTEST_XDIST_WORKER") or None}

        if report.when == "setup":
            # The test starts with its setup. Recent pytest stamps each report's
            # start; on a version that does not, the start is left out.
            self._setup[nodeid] = (phase_ms, phase_start)
            timing.update(setup_ms=phase_ms, started_at_ms=phase_start)
            if report.failed:
                # An exception in a fixture: pytest calls this an *error*, and
                # the test body never ran. BROKEN, not FAILED.
                status = "BROKEN"
            elif report.skipped:
                status = "SKIPPED"
            else:
                return  # setup passed -- wait for the call report
        elif report.when == "call":
            setup_ms, started_at_ms = self._setup.get(nodeid, (None, None))
            timing.update(
                setup_ms=setup_ms,
                call_ms=phase_ms,
                started_at_ms=started_at_ms if started_at_ms is not None else phase_start,
            )
            if report.failed:
                status = "FAILED"
            elif report.skipped:
                status = "SKIPPED"
            else:
                status = "PASSED"
        else:  # teardown
            self._setup.pop(nodeid, None)
            if not report.failed:
                return
            # The call phase already recorded the test's own outcome; report
            # the cleanup failure separately rather than overwriting it.
            status = "BROKEN"
            suffix = " (teardown)"
            timing.update(teardown_ms=phase_ms, started_at_ms=phase_start)

        key = nodeid + suffix
        if key in self._recorded:
            return
        self._recorded.add(key)

        error: Optional[str] = None
        stack: Optional[str] = None
        if report.failed and report.longrepr:
            full = str(report.longrepr)
            # First line as short error; full repr as stack trace
            lines = full.splitlines()
            error = lines[-1] if lines else "Test failed"
            stack = full
        elif report.skipped:
            # ``longrepr`` for a skip is (path, lineno, "Skipped: reason").
            longrepr = getattr(report, "longrepr", None)
            if isinstance(longrepr, tuple) and len(longrepr) == 3:
                error = str(longrepr[2])

        duration_ms = phase_ms

        # Derive suite name from node id (file path part)
        parts = nodeid.split("::")
        suite = parts[0] if len(parts) > 1 else ""
        test_name = "::".join(parts[1:]) if len(parts) > 1 else nodeid

        self._loop.run_until_complete(
            self._live.record(
                test_name=test_name + suffix,
                status=status,
                duration_ms=duration_ms,
                suite_name=suite,
                error=error,
                stack_trace=stack,
                **{name: value for name, value in timing.items() if value is not None},
            )
        )
        if not suffix:
            # The report that decided the test's outcome: send its captured exchanges with the SAME
            # test_name (and no class_name) the record above sent -- the server's test case id.
            self._post_captured(test_name)

    def pytest_sessionfinish(self, session, exitstatus):
        try:
            if self._capture is not None:
                self._capture.uninstall()
            if self._live is None or self._loop is None:
                return
            self._loop.run_until_complete(self._live._shutdown())
            self._loop.run_until_complete(
                self._reporter._close_session(self._live.session_id)
            )
            self._loop.run_until_complete(self._reporter.aclose())
            self._loop.close()
            logger.info(
                "TestLookup session finished: sent=%d failed=%d",
                self._live.stats["sent"], self._live.stats["failed"],
            )
        finally:
            # The counts are final only now, so strict mode decides here.
            _apply_strict(session)


# ── Synchronous convenience wrapper ──────────────────────────────────────────

class SyncLiveSession:
    """
    Thread-safe synchronous wrapper around LiveSession.

    Use this in synchronous test frameworks (unittest, pytest without asyncio).

        reporter = TestLookupReporter(...)
        with reporter.sync_session("build-42") as s:
            s.record_sync("test_login", "PASSED", 120)
    """

    def __init__(self, async_session: LiveSession, loop: asyncio.AbstractEventLoop) -> None:
        self._session = async_session
        self._loop = loop

    def record_sync(self, test_name: str, status: str, duration_ms: int = 0, **kwargs) -> None:
        self._loop.run_until_complete(
            self._session.record(test_name, status, duration_ms, **kwargs)
        )

    def log_sync(self, message: str, level: str = "INFO") -> None:
        self._loop.run_until_complete(self._session.log(message, level))

    @property
    def stats(self) -> dict:
        return self._session.stats
