"""Test plan, strategy and case exports over HTTP: what the file says, and whose project it may come from."""
from __future__ import annotations

import io
import uuid
from datetime import datetime, timezone

import openpyxl
import pytest
from docx import Document
from pypdf import PdfReader

from app.models.postgres import (
    CanonicalTestCase,
    ManagedTestCase,
    TestCase,
    TestPlan,
    TestPlanItem,
    TestPlanRun,
    TestPlanRunItem,
    TestPlanRunResult,
    TestRun,
    TestSignature,
    TestStrategy,
    TestStrategyVersion,
    UserRole,
)
from tests.routers.router_app import auth, database, make_project, make_user, running_app, save

BASE = "/api/v1/test-management"
CONTROL = "\x0b"  # legal in a database, refused by XML


@pytest.fixture
async def sessions():
    async with database(
        CanonicalTestCase, ManagedTestCase, TestCase, TestPlan, TestPlanItem, TestPlanRun, TestPlanRunItem,
        TestPlanRunResult, TestRun, TestSignature, TestStrategy, TestStrategyVersion,
    ) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with running_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def project(sessions):
    return await make_project(sessions)


@pytest.fixture
async def viewer(sessions, project):
    return await make_user(sessions, UserRole.VIEWER, project)


def _pdf(response) -> str:
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/pdf"
    pages = PdfReader(io.BytesIO(response.content)).pages
    return " ".join(" ".join(p.extract_text() for p in pages).split())


def _word(response) -> tuple[list[str], list[list[list[str]]]]:
    assert response.status_code == 200, response.text
    document = Document(io.BytesIO(response.content))
    tables = [[[c.text for c in row.cells] for row in table.rows] for table in document.tables]
    return [p.text for p in document.paragraphs], tables


async def _plan(sessions, project, *cases, **values) -> TestPlan:
    plan = TestPlan(**{"id": uuid.uuid4(), "project_id": project.id, "name": "Release plan", "status": "active", **values})
    rows = [plan]
    for index, (title, case, item) in enumerate(cases):
        managed = ManagedTestCase(id=uuid.uuid4(), project_id=project.id, title=title, status="active", **case)
        rows += [managed, TestPlanItem(plan_id=plan.id, test_case_id=managed.id, order_index=index, **item)]
    return await save(sessions, *rows)


FULL_STRATEGY = {
    "name": "Checkout strategy", "version_label": "v2.1", "status": "active", "objective": "Protect <revenue>",
    "scope": "Payments & refunds", "out_of_scope": "Reports", "test_approach": "Risk based",
    "automation_approach": "API first", "defect_management": "Triage daily",
    "entry_criteria": ["Build is green"], "exit_criteria": ["No open blocker"],
    "risk_assessment": [{"risk": "Gateway down", "likelihood": "low", "impact": "high", "mitigation": "Retry"},
                        "Unstructured risk"],
    "test_types": [{"type": "api", "priority": "high", "tools": "pytest", "coverage_target_pct": 80}, "manual"],
    "environments": [{"name": "stage", "type": "cloud", "purpose": "sign-off"}, "a laptop"],
}


async def _strategy(sessions, project, **values) -> TestStrategy:
    return await save(sessions, TestStrategy(**{"id": uuid.uuid4(), "project_id": project.id, "name": "Bare", **values}))


async def test_a_plan_document_lists_its_cases_in_plan_order(client, sessions, project, viewer):
    long_title = "L" * 60 + "TAIL"
    plan = await _plan(
        sessions, project,
        ("Second <b>case</b>", {"priority": "low"}, {"priority_override": "critical", "execution_status": "failed"}),
        (long_title, {"priority": "low", "test_type": "smoke"}, {}),
        description="About & more", objective="Ship it", total_cases=2, executed_cases=1, failed_cases=1,
        planned_start_date=datetime(2026, 3, 1, tzinfo=timezone.utc),
        planned_end_date=datetime(2026, 3, 9, tzinfo=timezone.utc),
    )
    await _plan(sessions, project, ("Case of another plan", {}, {}))

    word = await client.get(f"{BASE}/plans/{plan.id}/export/word", headers=auth(viewer))
    paragraphs, [table] = _word(word)
    assert table == [
        ["#", "Title", "Priority", "Type", "Status", "Execution Status"],
        ["1", "Second <b>case</b>", "critical", "functional", "active", "failed"],
        ["2", long_title, "low", "smoke", "active", "not_run"],
    ]
    text = "\n".join(paragraphs)
    for expected in ("Release plan", "Status: active", "About & more", "Ship it", "Planned Start: 2026-03-01",
                     "Planned End: 2026-03-09", "Total Cases: 2", "Executed: 1", "Failed: 1"):
        assert expected in text
    assert f"test-plan-{plan.id}.docx" in word.headers["content-disposition"]

    pdf = _pdf(await client.get(f"{BASE}/plans/{plan.id}/export/pdf", headers=auth(viewer)))
    assert "Executed: 1 / 2 | Passed: 0 | Failed: 1 | Blocked: 0" in pdf
    assert pdf.index("Second <b>case</b>") < pdf.index("L" * 20)
    assert "About & more" in pdf and "TAIL" not in pdf and "another plan" not in pdf


async def test_an_empty_plan_is_a_document_without_a_case_table(client, sessions, project, viewer):
    plan = await _plan(sessions, project)
    paragraphs, tables = _word(await client.get(f"{BASE}/plans/{plan.id}/export/word", headers=auth(viewer)))
    assert tables == [] and "Test Cases" not in paragraphs and "Schedule" not in paragraphs
    pdf = _pdf(await client.get(f"{BASE}/plans/{plan.id}/export/pdf", headers=auth(viewer)))
    assert "Release plan" in pdf and "Executed: 0 / 0" in pdf and "Test Cases" not in pdf


async def test_a_strategy_document_holds_every_section(client, sessions, project, viewer):
    strategy = await _strategy(sessions, project, **FULL_STRATEGY)

    pdf = _pdf(await client.get(f"{BASE}/strategies/{strategy.id}/export/pdf", headers=auth(viewer)))
    for expected in ("Checkout strategy", "Version: 1 (v2.1) | Status: active", "Approval: not approved",
                     "Protect <revenue>", "Payments & refunds",
                     "Reports", "Risk based", "API first", "Triage daily", "Build is green", "No open blocker",
                     "Gateway down low high Retry", "Unstructured risk"):
        assert expected in pdf, expected

    paragraphs, [types, risks] = _word(
        await client.get(f"{BASE}/strategies/{strategy.id}/export/word", headers=auth(viewer)))
    assert types[1:] == [["api", "high", "pytest", "80%"], ["manual", "", "", ""]]
    assert risks[1:] == [["Gateway down", "low", "high", "Retry"], ["Unstructured risk", "", "", ""]]
    assert "stage (cloud) - sign-off" in paragraphs and "a laptop" in paragraphs


@pytest.mark.parametrize("objective, tail", [
    ("Protect revenue", ""),
    ("Protect margins", "; the text has changed since, and version 3 is not approved"),
])
async def test_a_strategy_document_names_the_approved_version(client, sessions, project, viewer, objective, tail):
    """TM-3 V2: who approved which version and when, and whether the text printed is still that text."""
    strategy = await _strategy(
        sessions, project, name="Signed", version_label="2026 H1", status="approved", objective=objective, version=3,
        approved_version=2, approved_by_id=viewer.id, approved_at=datetime(2026, 12, 20, tzinfo=timezone.utc),
    )
    await save(sessions, TestStrategyVersion(
        id=uuid.uuid4(), strategy_id=strategy.id, version=2, name="Signed", status="approved",
        objective="Protect revenue", change_type="approved", changed_fields=["status"],
    ))
    who = viewer.full_name or viewer.username
    expected = f"Approval: version 2 approved by {who} on 2026-12-20{tail}"

    paragraphs, _tables = _word(
        await client.get(f"{BASE}/strategies/{strategy.id}/export/word", headers=auth(viewer)))
    assert paragraphs[1:3] == ["Version: 3 (2026 H1) | Status: approved", expected]
    pdf = " ".join(_pdf(
        await client.get(f"{BASE}/strategies/{strategy.id}/export/pdf", headers=auth(viewer))).split())
    assert f"Version: 3 (2026 H1) | Status: approved {expected}" in pdf
    assert ("changed since" in pdf) is bool(tail)


async def test_a_bare_strategy_has_no_empty_headings(client, sessions, project, viewer):
    strategy = await _strategy(sessions, project)
    pdf = _pdf(await client.get(f"{BASE}/strategies/{strategy.id}/export/pdf", headers=auth(viewer)))
    assert pdf.startswith("Bare Version: 1 (v1.0) | Status: draft Approval: not approved")
    for heading in ("Objective", "Scope", "Criteria", "Risk"):
        assert heading not in pdf


async def test_a_strategy_with_control_characters_still_exports(client, sessions, project, viewer):
    strategy = await _strategy(sessions, project, name=f"A{CONTROL}B", entry_criteria=[f"C{CONTROL}D"],
                               risk_assessment=[{"risk": f"E{CONTROL}F"}])
    pdf = _pdf(await client.get(f"{BASE}/strategies/{strategy.id}/export/pdf", headers=auth(viewer)))
    assert "AB" in pdf and "CD" in pdf and "EF" in pdf


@pytest.mark.parametrize("kind,form", [(k, f) for k in ("plans", "strategies") for f in ("word", "pdf")])
async def test_a_document_of_another_project_is_refused(client, sessions, project, viewer, kind, form):
    other = await make_project(sessions)
    row = await _plan(sessions, other, ("Secret", {}, {})) if kind == "plans" else await _strategy(sessions, other)
    path = f"{BASE}/{kind}/{row.id}/export/{form}"

    refused = await client.get(path, headers=auth(viewer))
    lead = await client.get(path, headers=auth(await make_user(sessions, UserRole.QA_LEAD, project)))
    member = await client.get(path, headers=auth(await make_user(sessions, UserRole.VIEWER, other)))

    assert (refused.status_code, lead.status_code, member.status_code) == (403, 403, 200)
    assert b"Secret" not in refused.content
    assert (await client.get(path)).status_code == 401
    unknown = await client.get(f"{BASE}/{kind}/{uuid.uuid4()}/export/{form}", headers=auth(viewer))
    assert unknown.status_code == 404


# -- the case workbook ----------------------------------------------------------


def _sheet(response) -> list[dict]:
    assert response.status_code == 200, response.text
    rows = list(openpyxl.load_workbook(io.BytesIO(response.content)).active.iter_rows())
    header = [c.value for c in rows[0]]
    return [dict(zip(header, row, strict=True)) for row in rows[1:]]


@pytest.mark.parametrize("payload", [
    '=HYPERLINK("http://x.example","open")', "+1+1", "-2+3", "@SUM(A1)", "  =1+1", "\t=1+1",
])
async def test_no_cell_of_the_workbook_is_a_formula(client, sessions, project, viewer, payload):
    await save(sessions, ManagedTestCase(
        project_id=project.id, title=payload, status="active", feature_area=payload, objective=payload,
        preconditions=payload, expected_result=payload, tags=[payload, "b"], suite_name=payload, description=payload,
    ))
    [row] = _sheet(await client.get(f"{BASE}/cases/export/excel?project_id={project.id}", headers=auth(viewer)))
    assert all(cell.data_type != "f" for cell in row.values())
    for column in ("Title", "Feature Area", "Objective", "Preconditions", "Expected Result", "Tags", "Suite",
                   "Description"):
        assert row[column].value.startswith("'"), column


async def test_the_workbook_holds_only_the_named_project(client, sessions, project, viewer):
    other = await make_project(sessions)
    await save(
        sessions,
        ManagedTestCase(project_id=project.id, title="Mine", status="active", is_automated=True,
                        steps=[{"action": "open"}, {"step_number": 7, "action": "pay"}]),
        ManagedTestCase(project_id=other.id, title="Theirs", status="active"),
    )
    [row] = _sheet(await client.get(f"{BASE}/cases/export/excel?project_id={project.id}", headers=auth(viewer)))
    assert (row["Title"].value, row["Steps"].value, row["Automated"].value) == (
        "Mine", "Step 1: open; Step 7: pay", "Yes")
    refused = await client.get(f"{BASE}/cases/export/excel?project_id={other.id}", headers=auth(viewer))
    assert refused.status_code == 403


async def test_without_a_project_a_member_gets_no_rows_and_an_admin_gets_all(client, sessions, project, viewer):
    other = await make_project(sessions)
    await save(sessions, ManagedTestCase(project_id=project.id, title="A", status="active"),
               ManagedTestCase(project_id=other.id, title="B", status="active"))
    path = f"{BASE}/cases/export/excel"
    member = await client.get(path, headers=auth(viewer))
    assert member.status_code == 200 and member.content == b""
    everything = _sheet(await client.get(path, headers=auth(await make_user(sessions, UserRole.ADMIN))))
    assert {row["Title"].value for row in everything} == {"A", "B"}


async def test_the_suite_list_without_a_project_is_empty_for_a_member_and_says_why(client, viewer):
    response = await client.get(f"{BASE}/suites", headers=auth(viewer))
    assert response.status_code == 200, response.text
    assert response.json() == []
    assert "select a project" in response.headers["X-Analytics-Meta"]
