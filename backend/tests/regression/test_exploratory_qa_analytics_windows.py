"""Dashboard and suite charts share the stated UTC calendar-day window."""
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services import cache_service, metrics_service, suite_history_service


class FrozenDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 12, 29, 16, 45, tzinfo=timezone.utc)


@pytest.mark.asyncio
async def test_dashboard_headline_and_daily_breakdown_share_fourteen_day_boundary(monkeypatch):
    monkeypatch.setattr(metrics_service, "datetime", FrozenDateTime)
    monkeypatch.setattr(cache_service, "cache_get", AsyncMock(return_value=None))
    monkeypatch.setattr(cache_service, "get_analytics_epoch", AsyncMock(return_value=1))
    boundaries = []

    class StatsCaptured(Exception):
        pass

    async def capture_stats(_db, _project, start, _end, *_args, **_kwargs):
        boundaries.append(start)
        raise StatsCaptured

    monkeypatch.setattr(metrics_service, "_period_stats", capture_stats)
    with pytest.raises(StatsCaptured):
        await metrics_service.get_dashboard_summary(AsyncMock(), None, days=14)

    db = AsyncMock()
    db.execute.return_value = SimpleNamespace(fetchall=lambda: [])
    await metrics_service.get_trend_data(db, None, days=14)
    chart_start = db.execute.call_args.args[1]["period_start"]
    assert boundaries == [chart_start]
    assert chart_start == datetime(2026, 12, 16, tzinfo=timezone.utc)


@pytest.mark.asyncio
@pytest.mark.parametrize("days", [1, 14, 30])
async def test_suite_trend_has_exactly_selected_number_of_utc_dates(monkeypatch, days):
    monkeypatch.setattr(suite_history_service, "datetime", FrozenDateTime)
    db = AsyncMock()
    db.execute.return_value = SimpleNamespace(fetchall=lambda: [])
    points = await suite_history_service.compute_suite_trend(db, None, "Synthetic suite", days)
    assert len(points) == days
    assert points[-1]["date"] == "2026-12-29"
    if days == 14:
        assert points[0]["date"] == "2026-12-16"
    assert all(point["run_count"] == 0 for point in points)
