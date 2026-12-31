"""Browser errors and web vitals are counted, under labels a caller cannot choose.

``POST /api/v1/observability/frontend`` only wrote log lines, so "are browser
errors rising?" and "how slow is the page for users?" had no graph. The route
now counts each record (``app.core.metrics``, "Browser telemetry") and
``infra/monitoring/grafana/dashboards/testlookup-frontend.json`` graphs it.

The route takes no credential, so:

* a label value is one of a fixed set, or ``other``: a caller's own ``type``,
  ``name`` or ``rating`` never becomes a series, and no label holds a page;
* a value is recorded only for a vital with a known unit (milliseconds for
  LCP, INP, FCP and TTFB, stored as seconds; a score for CLS), and only when
  it is a finite number of zero or more;
* counting can never fail the request;
* no alert rule reads these series.

The dashboard half pins the file to the metrics: every series it reads is
exported, every label value it filters on is one the route can emit, and each
good / poor line sits on a histogram bucket bound.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from itertools import combinations
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.core import metrics
from app.routers import observability
from tests.regression.test_grafana_dashboard_metrics_are_declared import (
    _exprs,
    _panels,
    exported_series,
    undeclared,
)

pytestmark = pytest.mark.regression

PATH = "/api/v1/observability/frontend"
REPO = Path(__file__).resolve().parents[3]
MONITORING = REPO / "infra" / "monitoring"
DASHBOARD = MONITORING / "grafana" / "dashboards" / "testlookup-frontend.json"
ALERT_FILES = (
    MONITORING / "prometheus-rules" / "testlookup-alerts.yml",
    MONITORING / "otel-collector" / "telemetry-rules.yml",
)
FAMILIES = {
    "testlookup_frontend_errors",
    "testlookup_frontend_web_vitals",
    "testlookup_frontend_web_vital_seconds",
    "testlookup_frontend_layout_shift_score",
}


def _client() -> AsyncClient:
    app = FastAPI()
    app.include_router(observability.router)
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


def _error(kind: str) -> dict:
    return {"type": kind, "message": "boom", "url": "https://app.test/runs"}


def _vital(name: str, value: float, rating: str = "good") -> dict:
    return {"name": name, "value": value, "rating": rating, "url": "https://app.test/runs"}


def _errors(kind: str) -> float:
    return metrics.frontend_errors_total.labels(kind=kind)._value.get()


def _vitals(vital: str, rating: str) -> float:
    return metrics.frontend_web_vitals_total.labels(vital=vital, rating=rating)._value.get()


def _histogram(child) -> tuple[float, float]:
    """``(observations, sum)``. Each observation increments exactly one of the
    per-bucket counters, so their total is the observation count."""
    return sum(bucket.get() for bucket in child._buckets), child._sum.get()


def _timing(vital: str) -> tuple[float, float]:
    return _histogram(metrics.frontend_web_vital_seconds.labels(vital=vital))


def _recorded() -> dict[str, tuple[float, float]]:
    out = {vital: _timing(vital) for vital in metrics.FRONTEND_TIMING_VITALS}
    out["CLS"] = _histogram(metrics.frontend_layout_shift_score)
    return out


async def _post(**batch) -> int:
    async with _client() as client:
        return (await client.post(PATH, json=batch)).status_code


# ── Errors ───────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("kind", ["error", "unhandledrejection", "boundary"])
async def test_an_error_is_counted_under_its_kind(kind):
    before = {k: _errors(k) for k in metrics.FRONTEND_ERROR_KINDS}
    assert await _post(errors=[_error(kind), _error(kind)]) == 202
    after = {k: _errors(k) for k in metrics.FRONTEND_ERROR_KINDS}
    assert after == {**before, kind: before[kind] + 2}


@pytest.mark.parametrize("kind", ["Error", "", "x" * 64, 'kind="boundary"', "https://app.test/runs/42"])
async def test_a_kind_the_server_does_not_know_is_counted_as_other_and_makes_no_series(kind):
    other = _errors("other")
    assert await _post(errors=[_error(kind)]) == 202
    assert _errors("other") == other + 1
    assert {labels[0] for labels in metrics.frontend_errors_total._metrics} == set(metrics.FRONTEND_ERROR_KINDS)


# ── Vitals ───────────────────────────────────────────────────────────────────


async def test_a_vital_is_counted_under_its_name_and_the_browsers_rating():
    before = _vitals("INP", "needs-improvement"), _vitals("INP", "good"), _vitals("LCP", "needs-improvement")
    assert await _post(vitals=[_vital("INP", 310, "needs-improvement")]) == 202
    assert (_vitals("INP", "needs-improvement"), _vitals("INP", "good"), _vitals("LCP", "needs-improvement")) == (
        before[0] + 1, before[1], before[2],
    )


@pytest.mark.parametrize(
    "name, rating, counted_as",
    [
        ("FID", "good", ("other", "good")),
        ("lcp", "good", ("other", "good")),
        ("LCP", "great", ("LCP", "other")),
        ("https://app.test/a", "x" * 64, ("other", "other")),
    ],
)
async def test_an_unknown_vital_or_rating_is_counted_as_other_and_makes_no_series(name, rating, counted_as):
    before, recorded = _vitals(*counted_as), _recorded()
    assert await _post(vitals=[_vital(name, 1500, rating)]) == 202
    assert _vitals(*counted_as) == before + 1
    pairs = set(metrics.frontend_web_vitals_total._metrics)
    assert pairs == {(v, r) for v in metrics.FRONTEND_VITALS for r in metrics.FRONTEND_VITAL_RATINGS}
    if counted_as[0] == "other":
        assert _recorded() == recorded, "a vital with no known unit has no value to record"


@pytest.mark.parametrize("vital", ["LCP", "INP", "FCP", "TTFB"])
async def test_a_timing_vital_is_recorded_in_seconds_for_that_vital_only(vital):
    before = _recorded()
    assert await _post(vitals=[_vital(vital, 1234.5)]) == 202
    after = _recorded()
    count, total = after.pop(vital)
    was_count, was_total = before.pop(vital)
    assert count == was_count + 1
    assert total - was_total == pytest.approx(1.2345)
    assert after == before


async def test_layout_shift_is_recorded_as_a_score_and_never_as_seconds():
    before = _recorded()
    assert await _post(vitals=[_vital("CLS", 0.07)]) == 202
    after = _recorded()
    count, total = after.pop("CLS")
    was_count, was_total = before.pop("CLS")
    assert count == was_count + 1
    assert total - was_total == pytest.approx(0.07)
    assert after == before


@pytest.mark.parametrize("value", ["-1", "-0.001", "NaN", "Infinity", "-Infinity", "1e400"])
async def test_a_value_that_is_not_a_finite_number_of_zero_or_more_is_counted_and_not_recorded(value):
    counted, recorded = _vitals("LCP", "poor"), _recorded()
    body = '{"vitals": [{"name": "LCP", "value": %s, "rating": "poor", "url": "https://app.test/"}]}' % value
    async with _client() as client:
        response = await client.post(PATH, content=body, headers={"content-type": "application/json"})
    if response.status_code == 202:
        assert _vitals("LCP", "poor") == counted + 1
    else:  # the request parser refused the number itself
        assert response.status_code == 422 and _vitals("LCP", "poor") == counted
    assert _recorded() == recorded


async def test_zero_is_a_measurement():
    count, _ = _timing("TTFB")
    assert await _post(vitals=[_vital("TTFB", 0)]) == 202
    assert _timing("TTFB")[0] == count + 1


@pytest.mark.parametrize("broken", ["frontend_errors_total", "frontend_web_vitals_total", "frontend_web_vital_seconds"])
async def test_a_failing_metric_never_fails_the_request(monkeypatch, broken):
    class Broken:
        def labels(self, **_):
            raise RuntimeError("registry is gone")

    monkeypatch.setattr(metrics, broken, Broken())
    assert await _post(errors=[_error("error")], vitals=[_vital("LCP", 900)]) == 202


def test_every_series_exists_before_the_first_report():
    """A labelled counter has no series until its first ``inc()``, and the
    scrape after it already reads 1: ``increase()`` would miss the first
    report of each kind, and a quiet system would read "No data", not 0.

    Read in a new process: in this one, the tests above have already made them.
    """
    code = (
        "import json; from app.core import metrics as m; print(json.dumps(["
        "sorted(k[0] for k in m.frontend_errors_total._metrics),"
        "sorted(m.frontend_web_vitals_total._metrics),"
        "sorted(k[0] for k in m.frontend_web_vital_seconds._metrics)]))"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], cwd=REPO / "backend", capture_output=True, text=True, timeout=120, check=True,
    ).stdout.strip().splitlines()[-1]
    kinds, pairs, timed = json.loads(out)
    assert kinds == sorted(metrics.FRONTEND_ERROR_KINDS)
    assert [tuple(pair) for pair in pairs] == sorted(
        (v, r) for v in metrics.FRONTEND_VITALS for r in metrics.FRONTEND_VITAL_RATINGS
    )
    assert timed == sorted(metrics.FRONTEND_TIMING_VITALS)


def test_no_label_can_hold_a_page_or_a_message():
    assert metrics.frontend_errors_total._labelnames == ("kind",)
    assert metrics.frontend_web_vitals_total._labelnames == ("vital", "rating")
    assert metrics.frontend_web_vital_seconds._labelnames == ("vital",)
    assert metrics.frontend_layout_shift_score._labelnames == ()


def test_the_vital_names_are_the_ones_the_browser_registers():
    hook = (REPO / "frontend" / "src" / "hooks" / "useWebVitals.ts").read_text(encoding="utf-8")
    registered = set(re.findall(r"^\s*on([A-Z]+)\(reportWebVital\)", hook, re.M))
    assert registered and registered | {"other"} == set(metrics.FRONTEND_VITALS)


# ── The dashboard ────────────────────────────────────────────────────────────


def _dashboard() -> dict:
    return json.loads(DASHBOARD.read_text(encoding="utf-8"))


def _all_exprs() -> list[str]:
    return [expr for _, expr in _exprs(_dashboard())]


def test_the_dashboard_reads_only_series_that_are_exported():
    exprs = list(_exprs(_dashboard()))
    assert len(exprs) >= 12
    assert undeclared(exprs, exported_series()) == []


def test_every_browser_metric_is_on_the_dashboard():
    exported = exported_series()
    graphed = {exported[name] for expr in _all_exprs() for name in re.findall(r"\btestlookup_[a-z0-9_]+", expr)}
    assert graphed == FAMILIES


def test_every_label_value_the_dashboard_filters_on_is_one_the_route_emits():
    allowed = {
        "kind": set(metrics.FRONTEND_ERROR_KINDS),
        "vital": set(metrics.FRONTEND_VITALS),
        "rating": set(metrics.FRONTEND_VITAL_RATINGS),
    }
    seen = {label: set() for label in allowed}
    for expr in _all_exprs():
        for label, value in re.findall(r'\b(kind|vital|rating)="([^"]*)"', expr):
            assert value in allowed[label], (label, value, expr)
            seen[label].add(value)
    assert seen["vital"] == set(metrics.FRONTEND_TIMING_VITALS), "one percentile panel per timing vital"
    assert seen["kind"] == {"boundary"} and seen["rating"] == {"good", "poor"}


def test_every_query_is_scoped_to_the_api_job_and_the_real_route():
    route = observability.router.prefix + "/frontend"
    assert route == PATH
    for expr in _all_exprs():
        assert expr.count('job="testlookup-backend"') == expr.count("{") >= 1, expr
        if "http_requests_total" in expr:
            assert f'handler="{route}"' in expr, expr
    assert sum("http_requests_total" in expr for expr in _all_exprs()) == 2


def _bounds(histogram) -> set[float]:
    return {bound for bound in histogram._upper_bounds if bound != float("inf")}


def test_each_good_and_poor_line_sits_on_a_histogram_bucket_bound():
    """A percentile is interpolated inside a bucket. With no bound on the
    limit, a p75 just under it and one just over it draw the same value."""
    published = {"LCP": (2.5, 4), "INP": (0.2, 0.5), "FCP": (1.8, 3), "TTFB": (0.8, 1.8), "CLS": (0.1, 0.25)}
    found = {}
    for panel in _panels(_dashboard()):
        exprs = [target["expr"] for target in panel.get("targets", [])]
        if not any("histogram_quantile" in expr for expr in exprs):
            continue
        (expr,) = exprs
        assert "histogram_quantile(0.75, sum by (le) (rate(" in expr
        steps = panel["fieldConfig"]["defaults"]["thresholds"]["steps"]
        assert [step["color"] for step in steps] == ["transparent", "orange", "red"]
        lines = tuple(step["value"] for step in steps[1:])
        if "layout_shift_score_bucket" in expr:
            vital, bounds, unit = "CLS", _bounds(metrics.frontend_layout_shift_score), "none"
        else:
            (vital,) = re.findall(r'vital="([A-Z]+)"', expr)
            bounds, unit = _bounds(metrics.frontend_web_vital_seconds.labels(vital=vital)), "s"
        assert set(lines) <= bounds, (vital, lines)
        assert panel["fieldConfig"]["defaults"]["unit"] == unit
        assert f"({vital})" in panel["title"]
        found[vital] = lines
    assert found == published


def test_the_dashboard_is_well_formed():
    dashboard = _dashboard()
    panels = list(_panels(dashboard))
    ids = [panel["id"] for panel in panels]
    assert len(ids) == len(set(ids)) and None not in ids
    for first, second in combinations(panels, 2):
        a, b = first["gridPos"], second["gridPos"]
        clash = a["x"] < b["x"] + b["w"] and b["x"] < a["x"] + a["w"] and a["y"] < b["y"] + b["h"] and b["y"] < a["y"] + a["h"]
        assert not clash, (first["title"], second["title"])
    assert all(panel["gridPos"]["x"] + panel["gridPos"]["w"] <= 24 for panel in panels)
    for panel in panels:
        if panel["type"] == "row":
            continue
        assert panel["datasource"] == "Prometheus" and len(panel["description"]) > 40, panel["title"]
        for target in panel["targets"]:
            assert target["expr"].count("(") == target["expr"].count(")"), panel["title"]
            assert target["expr"].count("{") == target["expr"].count("}"), panel["title"]
    assert dashboard["uid"] == "testlookup-frontend-v1"


def test_no_alert_reads_what_an_anonymous_caller_can_raise():
    for path in ALERT_FILES:
        assert "testlookup_frontend_" not in path.read_text(encoding="utf-8"), path.name
