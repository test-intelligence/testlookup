"""The defects list carries each defect's own title, severity and component.

``list_defects`` selected none of them, so the Defects page titled a row with
its test's name, or with its category ("product bug") when it had no test, and
derived the severity from the category: the title and P0-P3 a person typed
into New defect never showed (the UX redesign's browser E2E pass, 2026-10-08).

Same fixture pattern as ``test_viz_seed_postgres.py``: requires
``TESTLOOKUP_POSTGRES_TEST_DSN`` and a database migrated to head, skips
otherwise. Nothing is committed: the session is rolled back.

Runs in CI as part of the ``postgres-integration`` job's file list in
``.github/workflows/ci.yml``.
"""

from __future__ import annotations

import os
import uuid

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

pytest.importorskip("asyncpg")

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


def _dsn() -> str:
    value = os.getenv("TESTLOOKUP_POSTGRES_TEST_DSN", "").strip()
    if not value:
        pytest.skip("TESTLOOKUP_POSTGRES_TEST_DSN is not configured")
    return value


@pytest.fixture
async def session():
    engine = create_async_engine(_dsn(), pool_size=1, max_overflow=0)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        try:
            yield db
        finally:
            await db.rollback()
    await engine.dispose()


async def test_an_intake_defect_lists_with_its_title_severity_and_component(session) -> None:
    from app.models.postgres import Project
    from app.services import analytics_service

    token = uuid.uuid4().hex[:10]
    project = Project(id=uuid.uuid4(), name=f"defects {token}", slug=f"defects-{token}")
    session.add(project)
    await session.flush()

    created = await analytics_service.create_manual_defect(
        session,
        project.id,
        {
            "title": "Refund posts twice under retry",
            "severity": "P3",
            "failure_category": "PRODUCT_BUG",
            "component": "payments-service",
            "test_name": None,
            "suite_name": None,
            "jira_ticket_url": None,
            "description": None,
        },
    )

    listed = await analytics_service.list_defects(session, str(project.id), None, 1, 20)
    (row,) = [item for item in listed["items"] if item["id"] == created.id]
    assert row["title"] == "Refund posts twice under retry"
    # P3 is stored as LOW; a product bug's derived severity would have been P1.
    assert row["severity"] == "LOW"
    assert row["component"] == "payments-service"
    assert listed["total"] == 1
    # W06: the row also carries its project, the server-derived priority, and the
    # owner / assignee / approval / Jira-filing keys (null = not known, never "").
    assert row["project_id"] == project.id
    assert row["priority"] == "P3"
    assert (row["owner_team"], row["owner_source"]) == (None, None)
    assert (row["assignee_user_id"], row["assignee_name"]) == (None, None)
    assert row["approval_status"] == "approved"
    assert (row["jira_filing_status"], row["jira_filing_reason"]) == (None, None)


# ── D-0011: a run linked to two releases lists its defect once ───────────────
#
# GPT-6 (2026-11-15) saw one OPEN P0 twice on the Defects page while the open
# count said 1. ``release_test_run_links`` is many-to-many by design (one link
# per run is ``is_primary``), and ``list_defects`` LEFT JOINed it only to read a
# release name: a run linked twice listed each of its defects twice, while the
# COUNT (which skips that join) said 1.


async def _seed_defect_on_a_twice_linked_run(session, *, title: str = "Refund posts twice"):
    from app.models.postgres import (
        LaunchStatus,
        LinkSource,
        Project,
        Release,
        ReleaseTestRunLink,
        TestCase,
        TestRun,
    )
    from app.services import analytics_service

    token = uuid.uuid4().hex[:10]
    project = Project(id=uuid.uuid4(), name=f"d0011 {token}", slug=f"d0011-{token}")
    primary = Release(id=uuid.uuid4(), project_id=project.id, name=f"2026.11-{token}", status="in_progress")
    other = Release(id=uuid.uuid4(), project_id=project.id, name=f"2026.10-{token}", status="released")
    session.add_all([project, primary, other])
    await session.flush()
    run = TestRun(
        id=uuid.uuid4(), project_id=project.id, primary_release_id=primary.id,
        build_number=f"d0011-{token}", jenkins_job="d0011", branch="main", status=LaunchStatus.FAILED,
    )
    session.add(run)
    await session.flush()
    session.add_all([
        ReleaseTestRunLink(release_id=primary.id, test_run_id=run.id, project_id=project.id,
                           link_source=LinkSource.EXPLICIT_CLIENT.value, is_primary=True),
        # Auto-attributed first, relabelled later: the old link stays (runs_service.link_run_to_release).
        ReleaseTestRunLink(release_id=other.id, test_run_id=run.id, project_id=project.id,
                           link_source=LinkSource.EXPLICIT_CLIENT.value, is_primary=False),
    ])
    case = TestCase(id=uuid.uuid4(), test_run_id=run.id, test_fingerprint=f"fp-{token}",
                    test_name="test_refund_once", suite_name="payments", status="FAILED")
    session.add(case)
    await session.flush()
    defect = await analytics_service.create_manual_defect(
        session, project.id,
        {"title": title, "severity": "P0", "failure_category": "PRODUCT_BUG", "component": None,
         "test_name": "test_refund_once", "suite_name": "payments", "jira_ticket_url": None, "description": None},
    )
    assert defect.test_case_id == case.id, "the defect is on the run linked twice"
    return project, primary, other, defect


async def test_a_defect_whose_run_has_two_release_links_is_listed_once(session) -> None:
    from app.services import analytics_service

    project, primary, _other, defect = await _seed_defect_on_a_twice_linked_run(session)
    listed = await analytics_service.list_defects(session, str(project.id), None, 1, 20)
    assert [item["id"] for item in listed["items"]] == [defect.id]
    assert listed["total"] == 1
    # The run's PRIMARY release names the row, deterministically.
    assert listed["items"][0]["release_name"] == primary.name


async def test_paging_by_one_shows_the_defect_once(session) -> None:
    from app.services import analytics_service

    project, _primary, _other, defect = await _seed_defect_on_a_twice_linked_run(session)
    first = await analytics_service.list_defects(session, str(project.id), None, 1, 1)
    second = await analytics_service.list_defects(session, str(project.id), None, 2, 1)
    assert [item["id"] for item in first["items"]] == [defect.id]
    assert second["items"] == []
    assert first["pages"] == 1


async def test_a_second_distinct_defect_still_lists_twice(session) -> None:
    """Control: the fix removes a fan-out, it does not dedupe by title or priority."""
    from app.services import analytics_service

    project, _primary, _other, first = await _seed_defect_on_a_twice_linked_run(session)
    second = await analytics_service.create_manual_defect(
        session, project.id,
        {"title": "Refund posts twice", "severity": "P0", "failure_category": "PRODUCT_BUG", "component": None,
         "test_name": None, "suite_name": None, "jira_ticket_url": None, "description": None},
    )
    listed = await analytics_service.list_defects(session, str(project.id), None, 1, 20)
    assert sorted(str(item["id"]) for item in listed["items"]) == sorted([str(first.id), str(second.id)])
    assert listed["total"] == 2


# ── Issue 994: a defect row names its evidence ───────────────────────────────
#
# The Defects page could not trace a defect back to anything: the list carried
# no test case, no run and no cluster. With ``evidence=True`` (the page's own
# read and the triage PATCH's row) each row names them, and the failure group
# the Failures page files the linked failure under.


async def test_a_defect_row_names_its_test_run_cluster_and_failure_group(session) -> None:
    from datetime import datetime, timedelta, timezone

    from sqlalchemy import event

    from app.models.postgres import (
        AgentPipelineRun,
        Defect,
        FailureCluster,
        LaunchStatus,
        Project,
        TestCase,
        TestRun,
    )
    from app.services import analytics_service
    from app.services.flaky_signals import error_signature

    token = uuid.uuid4().hex[:10]
    project = Project(id=uuid.uuid4(), name=f"ev {token}", slug=f"ev-{token}")
    other_project = Project(id=uuid.uuid4(), name=f"ev other {token}", slug=f"ev-other-{token}")
    session.add_all([project, other_project])
    await session.flush()
    run = TestRun(id=uuid.uuid4(), project_id=project.id, build_number=f"b-{token}", status=LaunchStatus.FAILED)
    second_run = TestRun(id=uuid.uuid4(), project_id=project.id, build_number=f"c-{token}", status=LaunchStatus.FAILED)
    foreign_run = TestRun(id=uuid.uuid4(), project_id=other_project.id, build_number="secret-9", status=LaunchStatus.FAILED)
    # A run analysed twice: it holds one set of clusters per analysis.
    twice_run = TestRun(id=uuid.uuid4(), project_id=project.id, build_number=f"d-{token}", status=LaunchStatus.FAILED)
    session.add_all([run, second_run, foreign_run, twice_run])
    await session.flush()
    first_analysis = AgentPipelineRun(id=uuid.uuid4(), test_run_id=twice_run.id)
    second_analysis = AgentPipelineRun(id=uuid.uuid4(), test_run_id=twice_run.id)
    session.add_all([first_analysis, second_analysis])
    await session.flush()
    message = "TimeoutError: gateway took 5012 ms at 0xDEADBEEF\n  at pay (checkout.py:41)"
    case = TestCase(id=uuid.uuid4(), test_run_id=run.id, test_fingerprint=f"fp-{token}", test_name="test_pay",
                    suite_name="payments", status="FAILED", error_message=message)
    silent = TestCase(id=uuid.uuid4(), test_run_id=run.id, test_fingerprint=f"fq-{token}", test_name="test_quiet",
                      suite_name="payments", status="FAILED", error_message="   ")
    session.add_all([case, silent])
    await session.flush()
    now = datetime.now(timezone.utc)
    session.add_all([
        FailureCluster(id=uuid.uuid4(), test_run_id=run.id, cluster_id="cl_001", label="old label", size=2,
                       member_test_ids=[], created_at=now - timedelta(hours=2)),
        FailureCluster(id=uuid.uuid4(), test_run_id=run.id, cluster_id="cl_001", label="Gateway timeouts", size=7,
                       member_test_ids=[], created_at=now - timedelta(hours=1)),
        # The same ordinal in another run is another cluster.
        FailureCluster(id=uuid.uuid4(), test_run_id=second_run.id, cluster_id="cl_001", label="Login redirects", size=3,
                       member_test_ids=[], created_at=now),
        FailureCluster(id=uuid.uuid4(), test_run_id=foreign_run.id, cluster_id="cl_001", label="Secret cluster", size=9,
                       member_test_ids=[], created_at=now),
        # Only the second analysis counts: its cl_001, and no cl_002 any more.
        FailureCluster(id=uuid.uuid4(), test_run_id=twice_run.id, pipeline_run_id=first_analysis.id, cluster_id="cl_001",
                       label="Cart total (first analysis)", size=5, member_test_ids=[], created_at=now - timedelta(hours=2)),
        FailureCluster(id=uuid.uuid4(), test_run_id=twice_run.id, pipeline_run_id=first_analysis.id, cluster_id="cl_002",
                       label="Rate service (first analysis)", size=4, member_test_ids=[], created_at=now - timedelta(hours=2)),
        FailureCluster(id=uuid.uuid4(), test_run_id=twice_run.id, pipeline_run_id=second_analysis.id, cluster_id="cl_001",
                       label="Cart total", size=6, member_test_ids=[], created_at=now - timedelta(hours=1)),
    ])

    def defect(title, **values):
        return Defect(id=uuid.uuid4(), project_id=project.id, title=title, resolution_status="OPEN",
                      promotion_source="manual", **values)

    on_test = defect("on a test", test_case_id=case.id, cluster_id="cl_001")
    on_quiet = defect("on a test with no message", test_case_id=silent.id)
    promoted = defect("promoted from a cluster", cluster_id="cl_001",
                      policy_evaluation={"source_run_id": str(second_run.id)})
    foreign = defect("names another project's run", cluster_id="cl_001",
                     policy_evaluation={"source_run_id": str(foreign_run.id)})
    garbled = defect("names no run", cluster_id="cl_001", policy_evaluation={"source_run_id": "not-a-run"})
    bare = defect("bare")
    analysed_twice = defect("from a run analysed twice", cluster_id="cl_001",
                            policy_evaluation={"source_run_id": str(twice_run.id)})
    gone = defect("from a cluster the second analysis dropped", cluster_id="cl_002",
                  policy_evaluation={"source_run_id": str(twice_run.id)})
    session.add_all([on_test, on_quiet, promoted, foreign, garbled, bare, analysed_twice, gone])
    await session.flush()

    statements: list[str] = []
    sync_engine = session.bind.sync_engine

    @event.listens_for(sync_engine, "before_cursor_execute")
    def _record(_conn, _cursor, statement, *_rest):
        statements.append(statement)

    try:
        listed = await analytics_service.list_defects(session, str(project.id), None, 1, 20, evidence=True)
    finally:
        event.remove(sync_engine, "before_cursor_execute", _record)
    rows = {item["title"]: item for item in listed["items"]}
    assert listed["total"] == len(rows) == 8

    def evidence(title):
        row = rows[title]
        return (row["test_case_id"], row["run_id"], row["run_build_number"], row["cluster_id"], row["cluster_label"],
                row["cluster_size"], row["error_signature"])

    signature = error_signature(message)
    assert signature == "timeouterror: gateway took # ms at #"
    assert evidence("on a test") == (case.id, run.id, f"b-{token}", "cl_001", "Gateway timeouts", 7, signature)
    # A blank message has no failure group worth a link.
    assert evidence("on a test with no message") == (silent.id, run.id, f"b-{token}", None, None, None, None)
    assert evidence("promoted from a cluster") == (None, second_run.id, f"c-{token}", "cl_001", "Login redirects", 3, None)
    # Another project's run, and its cluster, never show on this project's defect.
    assert evidence("names another project's run") == (None, None, None, "cl_001", None, None, None)
    assert evidence("names no run") == (None, None, None, "cl_001", None, None, None)
    assert evidence("bare") == (None, None, None, None, None, None, None)
    # The run's Analysis tab shows the second analysis, so the row names that set's cluster,
    # and none for an id that set no longer has (the first analysis is history).
    assert evidence("from a run analysed twice") == (None, twice_run.id, f"d-{token}", "cl_001", "Cart total", 6, None)
    assert evidence("from a cluster the second analysis dropped") == (None, twice_run.id, f"d-{token}", "cl_002", None, None, None)
    assert "first analysis" not in str(listed)
    assert "secret-9" not in str(listed) and "Secret cluster" not in str(listed)
    for row in rows.values():
        assert not [key for key in row if key.startswith("ev_")], "the helper columns stay inside the service"
    # Eight rows, a fixed number of statements: the page, its count, the owner rules
    # (two), the runs named only by a promotion, the clusters. Never one per row.
    assert len(statements) <= 6, statements

    # The triage PATCH's row carries the same evidence, so the page's detail survives a status change.
    patched = await analytics_service.defect_row(session, project.id, on_test.id)
    assert (patched["run_id"], patched["cluster_label"], patched["error_signature"]) == (run.id, "Gateway timeouts", signature)

    # Every other reader of the list (the analysis report) gets the rows it always did.
    plain = await analytics_service.list_defects(session, str(project.id), None, 1, 20)
    for row in plain["items"]:
        assert not {"run_id", "error_signature", "cluster_label", "test_case_id"} & set(row)
