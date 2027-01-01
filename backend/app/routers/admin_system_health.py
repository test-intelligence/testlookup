"""Instance-admin API behind Admin → System → System health: tool links and active alerts."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.core.deps import require_instance_admin
from app.services import system_signals

router = APIRouter(prefix="/api/v1/admin/system-health", tags=["Admin system health"])


class ToolLink(BaseModel):
    id: Literal["dashboards", "alerts", "logs", "traces"]
    #: The environment setting that holds this address, so the page can name it when it is unset.
    setting: str
    url: Optional[str]


class ActiveAlert(BaseModel):
    name: str
    state: Literal["firing", "pending"]
    severity: Optional[str]
    active_at: Optional[str]
    summary: Optional[str]
    runbook_url: Optional[str]


class ActiveAlerts(BaseModel):
    source: Literal["prometheus", "not_configured", "offline_mode", "refused", "unavailable"]
    #: Every alert Prometheus listed; ``None`` when it was not read. ``alerts`` holds at most ``max_listed``.
    total: Optional[int]
    firing: Optional[int]
    pending: Optional[int]
    max_listed: int
    alerts: list[ActiveAlert]


class SystemSignals(BaseModel):
    tools: list[ToolLink]
    alerts: ActiveAlerts
    checked_at: str


@router.get("/signals", response_model=SystemSignals, dependencies=[Depends(require_instance_admin())])
async def read_system_signals():
    """The operator's tool addresses and the alerts their Prometheus holds now.

    Reads nothing from a project. The alert list comes from ``PROMETHEUS_URL``;
    when it is unset, switched off or unanswered, ``alerts.source`` says which
    and the counts are null, never zero.
    """
    alerts = await system_signals.active_alerts()
    return {
        "tools": system_signals.tool_links(),
        "alerts": {**alerts, "max_listed": system_signals.MAX_ALERTS},
        "checked_at": datetime.now(timezone.utc).isoformat(),
    }
