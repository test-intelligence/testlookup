"""Every signal an alert reads can be looked at on a dashboard.

38 of the 54 metrics the alert rules read were on no dashboard: an operator
told "post-ingestion work exhausted retries" could not see when it began or
whether it was growing. ``testlookup-alert-signals.json`` graphs them, and
these checks keep the set complete as rules are added.
"""
from __future__ import annotations

import json
import re
from itertools import combinations
from pathlib import Path

import pytest
import yaml

pytest.importorskip("prometheus_client")

from tests.regression.test_grafana_dashboard_metrics_are_declared import (  # noqa: E402
    _panels,
    exported_series,
)

pytestmark = pytest.mark.regression

REPO_ROOT = Path(__file__).resolve().parents[3]
MONITORING = REPO_ROOT / "infra" / "monitoring"
DASHBOARDS = MONITORING / "grafana" / "dashboards"
SIGNALS = DASHBOARDS / "testlookup-alert-signals.json"
ALERT_FILES = (
    MONITORING / "prometheus-rules" / "testlookup-alerts.yml",
    MONITORING / "otel-collector" / "telemetry-rules.yml",
)
#: Site inventory, written per installation by configure_infrastructure_metrics.py.
GENERATED_RECORDS = {"testlookup:infrastructure_expected_target"}

#: A metric name in PromQL from a family these rules read. ``up`` and label
#: values (``job="testlookup-backend"``: a hyphen is not part of a name) do
#: not match.
_METRIC = re.compile(
    r"\b((?:testlookup[:_]|sqlalchemy_pool_|redis_memory_|celery_|alertmanager_|otelcol_|node_|pg_|kube_|http_|probe_)"
    r"[a-zA-Z0-9_:]+)\b"
)

if not SIGNALS.exists():  # backend-only checkout
    pytest.skip("infra/ not present", allow_module_level=True)


def _rules() -> list[dict]:
    return [
        rule
        for path in ALERT_FILES
        for group in yaml.safe_load(path.read_text(encoding="utf-8"))["groups"]
        for rule in group["rules"]
    ]


def _alerted_metrics() -> dict[str, set[str]]:
    read: dict[str, set[str]] = {}
    for rule in _rules():
        if "alert" in rule:
            for name in _METRIC.findall(rule["expr"]):
                read.setdefault(name, set()).add(rule["alert"])
    return read


def _dashboard(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _graphed(path: Path) -> set[str]:
    return {
        name
        for panel in _panels(_dashboard(path))
        for target in panel.get("targets", [])
        for name in _METRIC.findall(target.get("expr", ""))
    }


def test_every_metric_an_alert_reads_is_graphed_somewhere() -> None:
    alerted = _alerted_metrics()
    assert len(alerted) >= 50, "the rule parse found too little to mean anything"
    graphed = set().union(*(_graphed(path) for path in sorted(DASHBOARDS.glob("*.json"))))
    missing = {name: sorted(alerts) for name, alerts in alerted.items() if name not in graphed}
    assert not missing, f"alerts read metrics no dashboard shows: {missing}"


def test_the_metric_pattern_reads_names_and_not_label_values() -> None:
    found = _METRIC.findall(
        'max by (status) (testlookup_pipeline_event_outbox_entries{job="testlookup-backend"})'
        ' / testlookup:celery_queue_pending unless up{job="alertmanager"} == 1'
    )
    assert found == ["testlookup_pipeline_event_outbox_entries", "testlookup:celery_queue_pending"]


def test_each_signal_panel_names_an_alert_that_exists() -> None:
    alerts = {rule["alert"] for rule in _rules() if "alert" in rule}
    panels = [p for p in _panels(_dashboard(SIGNALS)) if p["type"] != "row"]
    assert len(panels) >= 25
    for panel in panels:
        named = set(re.findall(r"TestLookup[A-Za-z0-9]+", panel.get("description", "")))
        assert named, f"panel {panel['title']!r} does not say which alert it explains"
        assert named <= alerts, f"panel {panel['title']!r} names no such alert: {sorted(named - alerts)}"


def test_signal_panels_read_series_that_exist() -> None:
    declared = set(exported_series()) | GENERATED_RECORDS
    for path in MONITORING.rglob("*.yml"):
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(document, dict):
            continue
        for group in document.get("groups") or []:
            declared |= {rule["record"] for rule in group.get("rules", []) if "record" in rule}
    owned = re.compile(r"\b((?:testlookup[:_]|sqlalchemy_pool_|redis_memory_|celery_)[a-z0-9_:]+)\b")
    unknown = sorted(
        f"{panel['title']}: {name}"
        for panel in _panels(_dashboard(SIGNALS))
        for target in panel.get("targets", [])
        for name in owned.findall(target["expr"])
        if name not in declared
    )
    assert not unknown, unknown


def test_the_signal_dashboard_is_well_formed() -> None:
    dashboard = _dashboard(SIGNALS)
    panels = list(_panels(dashboard))
    ids = [panel["id"] for panel in panels]
    assert len(ids) == len(set(ids))

    def overlap(a: dict, b: dict) -> bool:
        return (a["x"] < b["x"] + b["w"] and b["x"] < a["x"] + a["w"]
                and a["y"] < b["y"] + b["h"] and b["y"] < a["y"] + a["h"])

    for first, second in combinations(panels, 2):
        assert not overlap(first["gridPos"], second["gridPos"]), (first["title"], second["title"])
    assert all(panel["gridPos"]["x"] + panel["gridPos"]["w"] <= 24 for panel in panels)
    assert all(target["expr"].count("(") == target["expr"].count(")")
               for panel in panels for target in panel.get("targets", []))


def test_dashboard_uids_and_titles_are_unique() -> None:
    boards = [_dashboard(path) for path in sorted(DASHBOARDS.glob("*.json"))]
    assert len(boards) >= 3
    assert len({board["uid"] for board in boards}) == len(boards)
    assert len({board["title"] for board in boards}) == len(boards)
