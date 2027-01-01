"""Texts and defaults that said something else than the code (issues 951, 965, 966)."""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]


@pytest.mark.parametrize("guide", [
    "frontend/src/content/guide/integrations.md",
    "frontend/src/content/guide/administration.md",
    "user-guide/administration.md",
])
def test_a_guide_that_lists_the_webhook_events_lists_all_of_them(guide):
    from app.services.webhook_service import SUPPORTED_EVENTS

    lines = (ROOT / guide).read_text(encoding="utf-8").splitlines()
    lists = [line for line in lines if "`run.completed`" in line and "`quota.exceeded`" in line]
    assert lists, f"{guide} no longer lists the events"
    for line in lists:
        assert [event for event in SUPPORTED_EVENTS if f"`{event}`" not in line] == []


def test_a_compliance_pack_is_kept_as_long_as_the_audit_rows_it_was_built_from():
    from app.models.identity_retention import RETENTION_DEFAULT_DAYS
    from app.services.compliance_pack_service import DEFAULT_RETENTION_DAYS
    from app.services.retention_service import DEFAULT_AUDIT_DAYS

    assert DEFAULT_AUDIT_DAYS == DEFAULT_RETENTION_DAYS == RETENTION_DEFAULT_DAYS == 2557
    page = (ROOT / "frontend/src/types/retention.ts").read_text(encoding="utf-8")
    assert re.findall(r"audit_days: (\d+),", page) == [str(DEFAULT_AUDIT_DAYS)]


def test_the_api_docs_check_says_who_can_read_them():
    """The pages take no session, so "signed-in users" understated it."""
    from app.core import security_posture
    from app.routers.api_docs import router

    for route in router.routes:
        names = {d.call.__name__ for d in route.dependant.dependencies}
        assert not {n for n in names if "current" in n or "user" in n}
    source = Path(security_posture.__file__).read_text(encoding="utf-8")
    (said,) = re.findall(r'bad="(API_DOCS_ENABLED[^"]+)"', source)
    assert "without signing in" in said


def test_system_health_says_who_is_told_and_who_is_sent_home():
    """Issue 1012: the route is a QA lead's, so nobody below that rank ever sees the page's own refusal."""
    routes = (ROOT / "frontend/src/App.tsx").read_text(encoding="utf-8")
    management = routes.split("const managementRoutes", 1)[1].split("\n]", 1)[0]
    assert "path: 'settings/system-health'" in management
    page = (ROOT / "docs/operations/system-health.md").read_text(encoding="utf-8")
    assert "A QA lead who opens the address is told so" in page
    assert "Anyone below QA lead is sent to **Home**" in page


@pytest.mark.parametrize("guide", ["deploy-compose.md", "deploy-k3s.md"])
def test_a_guide_whose_mcp_server_is_not_published_gives_its_local_address(guide):
    """Issue 1020: on K3s the site's own /mcp is the web UI, which a client reads as a broken server."""
    assert "http://127.0.0.1:8002/mcp" in (ROOT / "docs/operations" / guide).read_text(encoding="utf-8")


def test_the_k3s_guide_forwards_the_port_the_mcp_service_has():
    guide = (ROOT / "docs/operations/deploy-k3s.md").read_text(encoding="utf-8")
    (service, port) = re.findall(r"kubectl -n testlookup port-forward svc/(\S+) 8002:(\d+)", guide)[0]
    documents = [d for p in (ROOT / "k8s/base").rglob("*.y*ml") for d in yaml.safe_load_all(p.read_text(encoding="utf-8")) if d]
    (found,) = [d for d in documents if d.get("kind") == "Service" and d["metadata"]["name"] == service]
    assert int(port) in [p["port"] for p in found["spec"]["ports"]]
