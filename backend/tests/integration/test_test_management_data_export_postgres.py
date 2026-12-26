"""TM-2 E2, E3, E5 against real PostgreSQL: version history, plan results and requirement links as files.

1. One case's history: every member of its project reads it (a viewer too), oldest version first, with the
   writer and the summary; another project's member is refused; a formula-looking title is written inert.
2. The bulk history needs QA_LEAD, one project, and follows the list's filters; another project's versions
   never appear; a selection over the cap is refused with its count and nothing is recorded.
3. A plan's results: one row per item with the version run, the tester, the notes and the duration, as a
   workbook and as CSV; another project's plan is refused.
4. Requirement links: 404 with traceability off; with it on, every known requirement with its state, a
   requirement nothing links as one row without a case, and never another project's links.
5. Every download is recorded in ``settings_audit_log`` and never in ``test_case_audit_logs``.
"""
from __future__ import annotations

import csv
import io
import os
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.deps import get_current_active_user, get_db
from app.models.postgres import (
    ManagedTestCase,
    Project,
    ProjectMember,
    SettingsAuditLog,
    TestCaseAuditLog,
    TestCaseVersion,
    TestPlan,
    TestPlanItem,
    User,
    UserRole,
)
from app.models.postgres import TestCaseRequirementLink as Link
from app.routers import test_management as tm_router
from app.services import download_audit, feature_flags
from app.services import test_management_data_export as data_export

asyncpg = pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

BASE = "/api/v1/test-management"
T0 = datetime(2026, 11, 2, 9, 0, tzinfo=timezone.utc)


def _dsn() -> str:
    value = os.getenv("TESTLOOKUP_POSTGRES_TEST_DSN", "").strip()
    if not value:
        pytest.skip("TESTLOOKUP_POSTGRES_TEST_DSN is not configured")
    return value


@pytest.fixture
async def pg_engine():
    # The app's own engine is built lazily on whichever loop first touches it; dispose it before and after,
    # or its pooled connections outlive this test's loop and the next module gets "Event loop is closed".
    from app.db import postgres as app_postgres

    dsn = _dsn()
    await app_postgres.dispose_engine_for_loop()
    engine = create_async_engine(dsn, pool_size=4, max_overflow=0)
    try:
        yield engine
    finally:
        await engine.dispose()
        await app_postgres.dispose_engine_for_loop()


def _user(token: str, name: str, role: UserRole) -> User:
    return User(id=uuid.uuid4(), email=f"tmx-{name}-{token}@example.invalid", username=f"tmx-{name}-{token}",
                full_name=f"TMX {name.title()}", hashed_password="not-a-real-password", role=role, is_active=True)


def _case(project_id, title, *, status="active", ai=False, created=T0):
    return ManagedTestCase(id=uuid.uuid4(), project_id=project_id, title=title, status=status, version=1,
                           priority="high", severity="major", test_type="functional", is_automated=False,
                           automation_status="not_automated", ai_generated=ai, created_at=created)


def _version(case, number, *, by=None, source=None, summary=None, fields=None, change_type="updated", title=None):
    return TestCaseVersion(id=uuid.uuid4(), test_case_id=case.id, version=number, title=title or case.title,
                           status=case.status, change_type=change_type, changed_fields=fields,
                           change_summary=summary, source=source, changed_by_id=getattr(by, "id", None),
                           created_at=T0 + timedelta(hours=number))


@pytest.fixture
async def world(pg_engine, monkeypatch):
    flag = {"on": True}

    async def _flag(key, **kwargs):
        return flag["on"]

    monkeypatch.setattr(feature_flags, "is_enabled", _flag)
    token = uuid.uuid4().hex[:10]
    lead, tess, vic, out = (_user(token, n, r) for n, r in (
        ("lead", UserRole.QA_LEAD), ("tess", UserRole.TESTER), ("vic", UserRole.VIEWER), ("out", UserRole.QA_LEAD)))
    a = Project(id=uuid.uuid4(), name=f"TMX A {token}", slug=f"tmx-a-{token}")
    b = Project(id=uuid.uuid4(), name=f"TMX B {token}", slug=f"tmx-b-{token}")
    login = _case(a.id, "=HYPERLINK(1) login", created=T0 + timedelta(days=2))
    made = _case(a.id, "Generated checkout", ai=True, created=T0 + timedelta(days=1))
    old = _case(a.id, "Retired export", status="deprecated", created=T0)
    b_case = _case(b.id, "B only")
    plan = TestPlan(id=uuid.uuid4(), project_id=a.id, name="Release 4.2 / smoke", status="in_progress")
    b_plan = TestPlan(id=uuid.uuid4(), project_id=b.id, name="B plan", status="draft")
    factory = async_sessionmaker(pg_engine, expire_on_commit=False)
    async with factory() as s:
        s.add_all([lead, tess, vic, out, a, b])
        await s.flush()
        s.add_all([ProjectMember(user_id=u.id, project_id=a.id, role=u.role.value) for u in (lead, tess, vic)])
        s.add(ProjectMember(user_id=out.id, project_id=b.id, role=out.role.value))
        s.add_all([login, made, old, b_case, plan, b_plan])
        await s.flush()
        s.add_all([
            _version(login, 1, by=tess, source="person", change_type="created", title="Login"),
            _version(login, 2, by=lead, source="api", summary="Updated steps 3-5", fields=["steps", "title"]),
            _version(made, 1, change_type="created"),                       # no recorded writer: an AI case
            _version(old, 1, by=tess, source="person", change_type="created"),
            _version(b_case, 1, by=out, source="person", change_type="created"),
            TestPlanItem(id=uuid.uuid4(), plan_id=plan.id, test_case_id=login.id, order_index=0,
                         execution_status="failed", executed_by_id=tess.id, executed_at=T0 + timedelta(days=3),
                         execution_notes="+danger: cart total wrong", actual_duration_minutes=7,
                         executed_case_version=1, pinned_case_version=1, priority_override="critical"),
            # An item from before pinning (TM-3 V4): no pinned version, it follows the case.
            TestPlanItem(id=uuid.uuid4(), plan_id=plan.id, test_case_id=made.id, order_index=1,
                         execution_status="not_run"),
            TestPlanItem(id=uuid.uuid4(), plan_id=b_plan.id, test_case_id=b_case.id, order_index=0,
                         execution_status="passed", executed_by_id=out.id),
        ])
        for case, key, link_type in (
            (login, "REQ-1", "verifies"), (made, "REQ-1", "related"), (made, "REQ-2", "related"),
            (old, "REQ-3", "verifies"), (b_case, "REQ-B", "verifies"), (b_case, "REQ-1", "verifies"),
        ):
            s.add(Link(project_id=case.project_id, test_case_id=case.id, requirement_key=key,
                       requirement_key_norm=key, requirement_title=f"{key} title", link_type=link_type,
                       created_by_id=tess.id))
        await s.commit()
    try:
        yield SimpleNamespace(factory=factory, a=a, b=b, lead=lead, tess=tess, vic=vic, out=out, login=login,
                              made=made, old=old, b_case=b_case, plan=plan, b_plan=b_plan, flag=flag)
    finally:
        async with factory() as s:
            await s.execute(delete(SettingsAuditLog).where(
                SettingsAuditLog.setting_key.in_([f"test_management_export:{p.id}" for p in (a, b)])))
            await s.execute(delete(Project).where(Project.id.in_([a.id, b.id])))
            await s.execute(delete(User).where(User.id.in_([u.id for u in (lead, tess, vic, out)])))
            await s.commit()


def _client(world, user):
    app = FastAPI()
    app.include_router(tm_router.router)

    async def _db():
        async with world.factory() as s:
            yield s

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_active_user] = lambda: user
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


def _rows(response):
    text = response.content.decode("utf-8")
    assert text.startswith("\ufeff"), "a BOM, so Excel reads the file as UTF-8"
    return list(csv.DictReader(io.StringIO(text[1:])))


async def _downloads(world, project=None):
    key = f"test_management_export:{(project or world.a).id}"
    async with world.factory() as s:
        return (await s.execute(select(SettingsAuditLog).where(SettingsAuditLog.setting_key == key)
                                .order_by(SettingsAuditLog.created_at))).scalars().all()


async def _trail(world) -> int:
    async with world.factory() as s:
        return (await s.execute(select(func.count()).select_from(TestCaseAuditLog)
                                .where(TestCaseAuditLog.project_id.in_([world.a.id, world.b.id])))).scalar() or 0


# ── 1. one case's history ────────────────────────────────────────────────────


async def test_a_viewer_exports_one_cases_history_oldest_version_first(world):
    url = f"{BASE}/cases/{world.login.id}/history/export"
    async with _client(world, world.vic) as client:
        response = await client.get(url)
        as_json = await client.get(url, params={"format": "json"})
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/csv")
    assert response.headers["content-disposition"] == (
        f'attachment; filename="test-case-history-{str(world.login.id)[:8]}.csv"')
    rows = _rows(response)
    assert [h for h in rows[0]] == [header for _key, header in data_export.HISTORY_COLUMNS]
    assert [(r["Version"], r["Change Type"], r["Changed By"], r["Source"], r["Summary"]) for r in rows] == [
        ("1", "created", "TMX Tess", "person", ""),
        ("2", "updated", "TMX Lead", "api", "Updated steps 3-5"),
    ]
    assert rows[1]["Changed Fields"] == "steps, title"
    assert rows[1]["Title"] == "'=HYPERLINK(1) login", "a title that starts like a formula is written inert"
    assert rows[1]["Changed By ID"] == str(world.lead.id) and rows[0]["Case ID"] == str(world.login.id)

    document = as_json.json()
    assert (document["kind"], document["schema_version"], document["count"]) == ("testlookup.test_case_history", 1, 2)
    assert document["case_id"] == str(world.login.id) and document["project_id"] == str(world.a.id)
    assert document["rows"][1]["changed_fields"] == ["steps", "title"]
    assert document["rows"][1]["title"] == "=HYPERLINK(1) login", "JSON carries the text as stored"
    assert document["rows"][0]["saved_at"] == (T0 + timedelta(hours=1)).isoformat()


async def test_the_history_file_names_each_versions_label_and_its_requirements(world):
    """TM-3 V5/V6: links as they were at the save; an empty JSON value is "not recorded", an empty list "none"."""
    async with world.factory() as s:
        for number, label, links in (
            (1, None, None),
            (2, "release 2.4", [
                {"requirement_key": "REQ-1", "requirement_key_norm": "REQ-1", "link_type": "verifies"},
                {"requirement_key": "REQ-9", "requirement_key_norm": "REQ-9", "link_type": "related"},
            ]),
        ):
            await s.execute(update(TestCaseVersion).where(
                TestCaseVersion.test_case_id == world.login.id, TestCaseVersion.version == number,
            ).values(label=label, requirement_links=links))
        await s.execute(update(TestCaseVersion).where(TestCaseVersion.test_case_id == world.made.id)
                        .values(requirement_links=[]))
        await s.commit()
    async with _client(world, world.vic) as client:
        url = f"{BASE}/cases/{world.login.id}/history/export"
        rows = _rows(await client.get(url))
        document = (await client.get(url, params={"format": "json"})).json()
        unlinked = (await client.get(f"{BASE}/cases/{world.made.id}/history/export", params={"format": "json"})).json()
    assert [(r["Label"], r["Requirements"]) for r in rows] == [
        ("", ""), ("release 2.4", "REQ-1 (verifies), REQ-9 (related)"),
    ]
    assert [(r["label"], r["requirements"]) for r in document["rows"]] == [
        (None, None), ("release 2.4", ["REQ-1 (verifies)", "REQ-9 (related)"]),
    ]
    assert [r["requirements"] for r in unlinked["rows"]] == [[]]


async def test_a_version_with_no_recorded_writer_reads_ai_only_for_a_generated_cases_first_version(world):
    async with _client(world, world.tess) as client:
        made = await client.get(f"{BASE}/cases/{world.made.id}/history/export", params={"format": "json"})
    assert [(r["version"], r["source"], r["changed_by"]) for r in made.json()["rows"]] == [(1, "ai", None)]


async def test_one_cases_history_is_refused_outside_its_project_and_for_an_unknown_format(world):
    url = f"{BASE}/cases/{world.login.id}/history/export"
    async with _client(world, world.out) as client:
        outsider = await client.get(url)
    async with _client(world, world.vic) as client:
        unknown_case = await client.get(f"{BASE}/cases/{uuid.uuid4()}/history/export")
        bad_format = await client.get(url, params={"format": "pdf"})
    assert outsider.status_code == 403
    assert unknown_case.status_code == 404
    assert (bad_format.status_code, bad_format.json()["detail"]) == (422, data_export.DATA_EXPORT_FORMAT_INVALID)
    assert await _downloads(world) == [], "a refused export records no download"


# ── 2. the bulk history ──────────────────────────────────────────────────────


async def test_bulk_history_needs_a_qa_lead_and_one_project(world):
    url = f"{BASE}/cases/history/export"
    async with _client(world, world.tess) as client:
        tester = await client.get(url, params={"project_id": str(world.a.id)})
    async with _client(world, world.lead) as client:
        no_project = await client.get(url)
        other_project = await client.get(url, params={"project_id": str(world.b.id)})
    assert tester.status_code == 403
    assert (no_project.status_code, no_project.json()["detail"]) == (422, data_export.HISTORY_NEEDS_PROJECT)
    assert other_project.status_code == 403
    assert await _downloads(world) == [] and await _downloads(world, world.b) == []


async def test_bulk_history_follows_the_lists_filters_and_never_leaves_the_project(world):
    url = f"{BASE}/cases/history/export"
    async with _client(world, world.lead) as client:
        everything = await client.get(url, params={"project_id": str(world.a.id), "format": "json"})
        retired = await client.get(url, params={"project_id": str(world.a.id), "status": "deprecated"})
        searched = await client.get(url, params={"project_id": str(world.a.id), "search": "checkout",
                                                 "format": "json"})
    assert everything.status_code == 200, everything.text
    rows = everything.json()["rows"]
    # Newest case first (the list's order); each case's versions 1..n.
    assert [(r["case_id"], r["version"]) for r in rows] == [
        (str(world.login.id), 1), (str(world.login.id), 2), (str(world.made.id), 1), (str(world.old.id), 1),
    ]
    assert str(world.b_case.id) not in {r["case_id"] for r in rows}
    assert [(r["Case ID"], r["Status"]) for r in _rows(retired)] == [(str(world.old.id), "deprecated")]
    assert [r["case_id"] for r in searched.json()["rows"]] == [str(world.made.id)]


async def test_a_selection_over_the_cap_is_refused_with_its_count_and_not_recorded(world, monkeypatch):
    monkeypatch.setattr(data_export, "DATA_EXPORT_MAX_ROWS", 3)
    async with _client(world, world.lead) as client:
        refused = await client.get(f"{BASE}/cases/history/export", params={"project_id": str(world.a.id)})
        narrowed = await client.get(f"{BASE}/cases/history/export",
                                    params={"project_id": str(world.a.id), "status": "active"})
    # TM-2 E4: the refusal is structured, so a client can start the background export instead.
    detail = refused.json()["detail"]
    assert refused.status_code == 422
    assert (detail["code"], detail["rows"], detail["limit"]) == ("export_too_large", 4, 3)
    assert detail["message"].startswith("4 versions match: a direct export holds at most 3.")
    assert "in the background" in detail["message"]
    assert narrowed.status_code == 200 and len(_rows(narrowed)) == 3
    assert [d.changed_fields[2] for d in await _downloads(world)] == ["rows=3"]


# ── 3. a plan's results ──────────────────────────────────────────────────────


async def test_a_plans_results_are_one_row_per_item_with_the_version_run_and_the_tester(world):
    import openpyxl

    async with _client(world, world.vic) as client:
        as_csv = await client.get(f"{BASE}/plans/{world.plan.id}/export/csv")
        as_xlsx = await client.get(f"{BASE}/plans/{world.plan.id}/export/xlsx")
    assert as_csv.status_code == 200, as_csv.text
    assert as_csv.headers["content-disposition"] == 'attachment; filename="test-plan-results-Release_4.2_smoke.csv"'
    rows = _rows(as_csv)
    assert [h for h in rows[0]] == [header for _key, header in data_export.PLAN_RESULT_COLUMNS]
    assert rows[0] == {
        "Order": "1", "Case ID": str(world.login.id), "Title": "'=HYPERLINK(1) login", "Current Version": "1",
        "Pinned Version": "1", "Version Run": "1", "Result": "failed", "Tester": "TMX Tess",
        "Executed At": (T0 + timedelta(days=3)).isoformat(), "Notes": "'+danger: cart total wrong",
        "Duration (min)": "7", "Priority": "critical",
    }
    assert (rows[1]["Order"], rows[1]["Result"], rows[1]["Tester"], rows[1]["Version Run"], rows[1]["Priority"]) == (
        "2", "not_run", "", "", "high")
    assert rows[1]["Pinned Version"] == "", "an item from before pinning follows the case: no pinned version"

    assert as_xlsx.status_code == 200, as_xlsx.text
    sheet = openpyxl.load_workbook(io.BytesIO(as_xlsx.content)).active
    cells = [[cell.value for cell in line] for line in sheet.iter_rows()]
    assert cells[0] == [header for _key, header in data_export.PLAN_RESULT_COLUMNS]
    assert cells[1][2] == "'=HYPERLINK(1) login" and cells[1][9] == "'+danger: cart total wrong"
    assert cells[1][5] == 1 and cells[1][10] == 7 and cells[2][5] is None, "numbers stay numbers; not run is empty"
    assert cells[1][4] == 1 and cells[2][4] is None, "the pinned version; empty for an item that follows the case"
    assert len(cells) == 3


async def test_another_projects_plan_is_refused(world):
    async with _client(world, world.lead) as client:
        other = await client.get(f"{BASE}/plans/{world.b_plan.id}/export/csv")
        unknown = await client.get(f"{BASE}/plans/{uuid.uuid4()}/export/xlsx")
    assert (other.status_code, unknown.status_code) == (403, 404)


# ── 4. requirement links ─────────────────────────────────────────────────────


async def test_traceability_export_is_off_with_the_flag_and_needs_a_project(world):
    url = f"{BASE}/traceability/export"
    world.flag["on"] = False
    async with _client(world, world.lead) as client:
        off = await client.get(url, params={"project_id": str(world.a.id)})
        no_project = await client.get(url)
    world.flag["on"] = True
    async with _client(world, world.out) as client:
        outsider = await client.get(url, params={"project_id": str(world.a.id)})
    assert off.status_code == 404
    assert no_project.status_code == 422
    assert outsider.status_code == 403
    assert await _downloads(world) == []


async def test_traceability_export_lists_every_requirement_with_its_state_and_only_this_project(world):
    url = f"{BASE}/traceability/export"
    async with _client(world, world.vic) as client:
        document = (await client.get(url, params={"project_id": str(world.a.id), "format": "json"})).json()
        as_csv = await client.get(url, params={"project_id": str(world.a.id)})
    rows = document["rows"]
    assert [(r["requirement_key"], r["state"], r["case_title"], r["link_type"], r["case_status"]) for r in rows] == [
        ("REQ-1", "verified", "=HYPERLINK(1) login", "verifies", "active"),
        ("REQ-1", "verified", "Generated checkout", "related", "active"),
        ("REQ-2", "related_only", "Generated checkout", "related", "active"),
        # Only a deprecated case verifies REQ-3: the link is listed, and it verifies nothing.
        ("REQ-3", "no_link", "Retired export", "verifies", "deprecated"),
    ]
    assert {r["requirement_title"] for r in rows} == {"REQ-1 title", "REQ-2 title", "REQ-3 title"}
    assert all(r["linked_by"] == "TMX Tess" and r["sources"] == ["link"] for r in rows)
    assert document["requirements"] == 3
    assert document["requirement_states"] == {"verified": 1, "partly_verified": 0, "related_only": 1, "no_link": 1}
    assert "REQ-B" not in {r["requirement_key"] for r in rows}
    assert [r["Requirement"] for r in _rows(as_csv)] == ["REQ-1", "REQ-1", "REQ-2", "REQ-3"]
    assert _rows(as_csv)[0]["Case Title"] == "'=HYPERLINK(1) login"


# ── 5. the downloads are recorded outside the trail they could change ─────────


async def test_every_download_is_recorded_and_none_writes_the_catalogues_audit_trail(world):
    before = await _trail(world)
    async with _client(world, world.lead) as client:
        for path, params in (
            (f"/cases/{world.login.id}/history/export", {"format": "xlsx"}),
            ("/cases/history/export", {"project_id": str(world.a.id)}),
            (f"/plans/{world.plan.id}/export/xlsx", {}),
            ("/traceability/export", {"project_id": str(world.a.id), "format": "json"}),
        ):
            response = await client.get(f"{BASE}{path}", params=params)
            assert response.status_code == 200, (path, response.text)
            assert response.headers["cache-control"] == "no-store"
    recorded = await _downloads(world)
    assert [(d.action, d.actor_id, d.actor_name, d.changed_fields) for d in recorded] == [
        (download_audit.TEST_HISTORY_DOWNLOADED, world.lead.id, world.lead.username,
         [f"project_id={world.a.id}", "format=xlsx", "rows=2", f"subject=case:{world.login.id}"]),
        (download_audit.TEST_HISTORY_DOWNLOADED, world.lead.id, world.lead.username,
         [f"project_id={world.a.id}", "format=csv", "rows=4"]),
        (download_audit.PLAN_RESULTS_DOWNLOADED, world.lead.id, world.lead.username,
         [f"project_id={world.a.id}", "format=xlsx", "rows=2", f"subject=plan:{world.plan.id}"]),
        (download_audit.TRACEABILITY_DOWNLOADED, world.lead.id, world.lead.username,
         [f"project_id={world.a.id}", "format=json", "rows=4"]),
    ]
    assert await _trail(world) == before, "an export is not a change to the catalogue"
