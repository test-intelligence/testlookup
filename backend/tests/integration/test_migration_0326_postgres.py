"""Repair of live runs on the old schema. All writes use temporary tables."""
from __future__ import annotations

import importlib.util
import os
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


def _migrate(connection):
    versions = Path(__file__).resolve().parents[2] / "migrations" / "versions"
    spec = importlib.util.spec_from_file_location("migration_0326", next(versions.glob("0326_*.py")))
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    migration.op = Operations(MigrationContext.configure(connection))
    migration.upgrade()


@pytest.fixture
async def db():
    dsn = os.environ.get("TESTLOOKUP_POSTGRES_TEST_DSN", "").strip()
    if not dsn:
        pytest.skip("TESTLOOKUP_POSTGRES_TEST_DSN is not configured")
    engine = create_async_engine(dsn)
    try:
        async with AsyncSession(engine) as session:
            for table in (
                "projects", "test_runs", "test_cases", "test_case_history", "canonical_test_cases",
                "test_suites", "test_suite_owners", "users", "project_members",
            ):
                await session.execute(text(f"CREATE TEMP TABLE {table} (LIKE {table} INCLUDING ALL) ON COMMIT DROP"))
            await session.execute(text("SET LOCAL search_path TO pg_temp"))
            yield session
    finally:
        await engine.dispose()


async def test_repair_preserves_dates_and_choices_and_unblocks_assignment(db):
    from app.models.postgres import (
        CanonicalTestCase, Project, TestCase, TestCaseHistory, TestRun, TestSuite, TestSuiteOwner, User,
    )
    from app.services.failed_test_assignment_service import backfill_unassigned_failures

    project, other, suite, custom, lead = (uuid.uuid4() for _ in range(5))
    db.add_all([
        User(id=lead, email="lead@example.test", username="lead", hashed_password="!", role="QA_LEAD", is_active=True),
        Project(id=project, name="Shop", slug="shop", default_qa_lead_user_id=lead),
        Project(id=other, name="Other", slug="other"),
        TestSuite(id=suite, project_id=project, name="Default Suite (Shop)"),
        TestSuite(project_id=other, name="Default Suite (Other)"),
        TestSuite(id=custom, project_id=other, name="Chosen", is_default=True),
    ])
    start = datetime.now(timezone.utc) - timedelta(days=90)
    first, last, running, batch = (uuid.uuid4() for _ in range(4))
    for n, (run_id, status) in enumerate([
        (first, "PASSED"), (last, "FAILED"), (running, "IN_PROGRESS"), (batch, "PASSED"),
    ]):
        db.add(TestRun(id=run_id, project_id=project, build_number=str(n), status=status,
                       ingestion_source="sdk" if run_id == batch else "live"))
        db.add(TestCase(test_run_id=run_id, test_fingerprint="checkout", test_name="checkout",
                        status="FAILED" if run_id == last else "PASSED", created_at=start + timedelta(days=n)))

    # One live result already has history and a library case, but lost the link.
    case, catalog, history = (uuid.uuid4() for _ in range(3))
    db.add_all([
        TestCase(id=case, test_run_id=last, test_fingerprint="search", test_name="search", status="PASSED"),
        CanonicalTestCase(id=catalog, project_id=project, test_suite_id=suite,
                          test_fingerprint="search", test_name="Keep this title"),
        TestCaseHistory(id=history, test_case_id=case, test_run_id=last, test_fingerprint="search", status="PASSED"),
    ])
    await db.flush()
    connection = await db.connection()
    await connection.run_sync(_migrate)
    await connection.run_sync(_migrate)

    assert set(await db.scalars(select(TestSuite.id).where(TestSuite.is_default.is_(True)))) == {suite, custom}
    assert (await db.scalars(select(TestSuiteOwner.owner_user_id))).one() == lead
    rows = (await db.scalars(select(TestCaseHistory).order_by(TestCaseHistory.created_at))).all()
    assert [row.test_fingerprint for row in rows] == ["checkout", "checkout", "search"]
    assert [(row.status, row.created_at) for row in rows[:2]] == [
        ("PASSED", start), ("FAILED", start + timedelta(days=1)),
    ]
    assert rows[2].id == history
    new_case = (await db.scalars(select(CanonicalTestCase).where(CanonicalTestCase.test_fingerprint == "checkout"))).one()
    assert (new_case.test_suite_id, new_case.first_seen_run_id, new_case.last_seen_run_id) == (suite, first, last)
    assert (await db.get(CanonicalTestCase, catalog)).test_name == "Keep this title"
    assert (await db.get(TestCase, case)).canonical_test_case_id == catalog
    links = await db.execute(select(TestCase.test_run_id, TestCase.canonical_test_case_id)
                             .where(TestCase.test_fingerprint == "checkout"))
    assert dict(links.all()) == {first: new_case.id, last: new_case.id, running: None, batch: None}
    assert (await backfill_unassigned_failures(db, project))["assigned"] == 1
    assert await db.scalar(select(TestCase.assigned_to_user_id).where(TestCase.status == "FAILED")) == lead
