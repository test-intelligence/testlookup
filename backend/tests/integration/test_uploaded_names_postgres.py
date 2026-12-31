"""Issue 1011 on a real database: the tests of one report keep different names, and so do two builds."""
from __future__ import annotations

import os
import uuid

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

pytest.importorskip("asyncpg")

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

NAMES = [
    "test_param_a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8s9T0",
    "test_sha_da39a3ee5e6b4b0d3255bfef95601890afd80709",
    "x" * 64,
    "n" * 120,
    "n" * 300,
    "test_checkout[order-3f9a2c1b7d4e4f8a9b0c1d2e3f4a5b6c]",
    "test_uuid_550e8400-e29b-41d4-a716-446655440000",
]


def _dsn() -> str:
    value = os.getenv("TESTLOOKUP_POSTGRES_TEST_DSN", "").strip()
    if not value:
        pytest.skip("TESTLOOKUP_POSTGRES_TEST_DSN is not configured")
    return value


@pytest.fixture
async def store():
    from app.models.postgres import Project

    engine = create_async_engine(_dsn(), pool_size=2, max_overflow=0)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    project_id = uuid.uuid4()
    try:
        async with factory() as db:
            db.add(Project(id=project_id, name=f"Names {project_id.hex}", slug=f"names-{project_id.hex}"))
            await db.commit()
        yield factory, project_id
    finally:
        async with factory() as db:
            await db.execute(delete(Project).where(Project.id == project_id))
            await db.commit()
        await engine.dispose()


async def test_every_test_of_the_report_is_stored_under_its_own_name(store):
    from app.models.postgres import TestCase
    from app.services.ingestion_pipeline import create_run_from_payload, ingest_test_results
    from app.services.testng_parser import parse_testng_xml

    factory, project_id = store
    report = "<testsuites><testsuite name='names'>" + "".join(
        f"<testcase classname='N' name='{name}' time='0.1'/>" for name in NAMES
    ) + "</testsuite></testsuites>"

    async with factory() as db:
        run = await create_run_from_payload(db, project_id=str(project_id), build_number="names-1")
        accepted = await ingest_test_results(db, run, parse_testng_xml(report, str(run.id)))
        await db.commit()
        stored = list((await db.execute(
            select(TestCase.test_name).where(TestCase.test_run_id == run.id)
        )).scalars())

    assert accepted == len(NAMES) and run.ingestion_rejected_tests == 0
    assert len(stored) == len(set(stored)) == len(NAMES), stored
    assert set(NAMES[5:]) <= set(stored), "a name without a key in it is stored as sent"
    assert run._ingestion_names_changed == 5


async def test_two_builds_labelled_with_their_commit_are_two_runs(store):
    from app.services.ingestion_pipeline import create_run_from_payload

    factory, project_id = store
    runs = []
    for sha in (
        "da39a3ee5e6b4b0d3255bfef95601890afd80709",
        "0beec7b5ea3f0fdbc95d0dd47f3c5bc275da8a33",
        "da39a3ee5e6b4b0d3255bfef95601890afd80709",  # the first build uploads a second report
    ):
        async with factory() as db:
            runs.append((await create_run_from_payload(
                db, project_id=str(project_id), build_number=sha, jenkins_job="payments/nightly",
                ingestion_source="sdk",
            )).id)
            await db.commit()

    assert runs[0] != runs[1]
    assert runs[2] == runs[0]
