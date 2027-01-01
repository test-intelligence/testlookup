"""What Admin → System → System health shows beside the dependency checks.

Two things, both the operator's own:

* the browser addresses of their dashboards, alerts, logs and traces
  (``OBSERVABILITY_*_URL``), so an admin goes from a failed check to the tool
  that explains it;
* the alerts their Prometheus is evaluating right now, read from
  ``PROMETHEUS_URL`` under the same policy as every other Prometheus read.

An unanswered question is never an empty answer here: "no alerts" is reported
only when Prometheus answered and listed none. Every other outcome carries its
own ``source`` so the page can say why there is no list.
"""
from __future__ import annotations

import logging
from typing import Any, Optional
from urllib.parse import urlsplit

from app.core.config import settings
from app.services.prometheus_policy import prometheus_offline_reason

logger = logging.getLogger(__name__)

#: The tools, in the order the page lists them, and the setting each reads.
TOOL_SETTINGS: tuple[tuple[str, str], ...] = (
    ("dashboards", "OBSERVABILITY_DASHBOARDS_URL"),
    ("alerts", "OBSERVABILITY_ALERTS_URL"),
    ("logs", "OBSERVABILITY_LOGS_URL"),
    ("traces", "OBSERVABILITY_TRACES_URL"),
)

#: The most alerts one answer carries. ``total`` still counts every one.
MAX_ALERTS = 50
#: A larger body than this is not an alert list worth parsing in a request.
MAX_BODY_BYTES = 2_000_000
_TIMEOUT_SECONDS = 4.0

_STATE_ORDER = {"firing": 0, "pending": 1}
_SEVERITY_ORDER = {"critical": 0, "page": 0, "error": 1, "warning": 2, "info": 3}


def tool_links() -> list[dict[str, Optional[str]]]:
    """Each tool with its configured address, or ``None`` when the operator set none."""
    return [{"id": tool, "setting": name, "url": getattr(settings, name) or None} for tool, name in TOOL_SETTINGS]


def _text(value: Any, limit: int) -> Optional[str]:
    if not isinstance(value, str):
        return None
    cleaned = " ".join(value.split())
    return cleaned[:limit] or None


def _link(value: Any) -> Optional[str]:
    """An annotation's address if a browser may be sent to it: http(s), a host, no credentials."""
    if not isinstance(value, str) or len(value) > 2048 or any(ch.isspace() for ch in value):
        return None
    try:
        parts = urlsplit(value)
        host = parts.hostname
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not host or parts.username is not None or parts.password is not None:
        return None
    return value


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _alert(raw: Any) -> Optional[dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    labels = _mapping(raw.get("labels"))
    annotations = _mapping(raw.get("annotations"))
    name = _text(labels.get("alertname"), 200)
    state = _text(raw.get("state"), 20)
    if name is None or state not in _STATE_ORDER:
        return None
    return {
        "name": name,
        "state": state,
        "severity": _text(labels.get("severity"), 40),
        "active_at": _text(raw.get("activeAt"), 40),
        "summary": _text(annotations.get("summary"), 300) or _text(annotations.get("description"), 300),
        "runbook_url": _link(annotations.get("runbook_url")),
    }


def _order(alert: dict[str, Any]) -> tuple[int, int, str, str]:
    return (
        _STATE_ORDER[alert["state"]],
        _SEVERITY_ORDER.get((alert["severity"] or "").lower(), 9),
        alert["name"],
        alert["active_at"] or "",
    )


def _client() -> Any:
    """The one client that talks to Prometheus: no redirects, and no proxy taken from the environment,
    so the request cannot be carried somewhere other than the configured address."""
    import httpx

    from app.core.http_client import http_verify

    return httpx.AsyncClient(timeout=_TIMEOUT_SECONDS, follow_redirects=False, verify=http_verify(), trust_env=False)


def _no_list(source: str) -> dict[str, Any]:
    return {"source": source, "total": None, "firing": None, "pending": None, "alerts": []}


async def active_alerts() -> dict[str, Any]:
    """The alerts Prometheus holds as firing or pending, or why they were not read.

    ``source`` is ``prometheus`` only when Prometheus answered. Otherwise:
    ``not_configured`` (no ``PROMETHEUS_URL``), ``offline_mode`` (lookups are
    switched off), ``refused`` (the address is one no Prometheus has) or
    ``unavailable`` (it did not answer, or not with an alert list).
    """
    base = (settings.PROMETHEUS_URL or "").rstrip("/")
    if not base:
        return _no_list("not_configured")
    if prometheus_offline_reason() is not None:
        return _no_list("offline_mode")
    if not base.startswith(("http://", "https://")):
        return _no_list("refused")

    from app.services.observed_performance import _prometheus_target_refusal

    refusal = await _prometheus_target_refusal(base)
    if refusal is not None:
        logger.warning("system_health_alerts_refused: %s", refusal)
        return _no_list("refused")
    try:
        async with _client() as client:
            response = await client.get(f"{base}/api/v1/alerts")
            response.raise_for_status()
            if len(response.content) > MAX_BODY_BYTES:
                raise ValueError("alert list too large")
            body = response.json()
        raw = body["data"]["alerts"]
        if body.get("status") != "success" or not isinstance(raw, list):
            raise ValueError("not an alert list")
    except Exception as exc:  # noqa: BLE001 - the page reports "unavailable"; the health page itself must load
        logger.warning("system_health_alerts_failed: %s", type(exc).__name__)
        return _no_list("unavailable")

    alerts = sorted((a for a in map(_alert, raw) if a is not None), key=_order)
    return {
        "source": "prometheus",
        "total": len(alerts),
        "firing": sum(a["state"] == "firing" for a in alerts),
        "pending": sum(a["state"] == "pending" for a in alerts),
        "alerts": alerts[:MAX_ALERTS],
    }
