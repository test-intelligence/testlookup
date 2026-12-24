"""A build dropped into the bucket: what its run says when some of its report files cannot be read."""
from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app.db import postgres
from app.models.postgres import TestCase as CaseRow
from app.models.postgres import TestRun as RunRow
from app.models.schemas import SentinelFile
from app.services import ingestion
from tests.integration_world_fakes import add_project, open_world

PREFIX = "shop/runs/101/"
A, B, XML = "allure/a-result.json", "allure/b-result.json", "testng/results.xml"


def _allure(name: str) -> bytes:
    return json.dumps({"uuid": name, "name": name, "status": "passed", "start": 1, "stop": 2}).encode()


def _junit(name: str) -> bytes:
    return f'<testsuite name="s"><testcase classname="C" name="{name}" time="0.1"/></testsuite>'.encode()


@pytest.fixture
async def drop(monkeypatch):
    """The real ingestion on a database, with a bucket of ``files``; a file that is None cannot be fetched."""
    files: dict[str, bytes | None] = {}

    async def listed(prefix: str) -> list[dict[str, Any]]:
        return [{"Key": key, "Size": 1} for key in sorted(files) if key.startswith(prefix)]

    async def content(key: str) -> bytes:
        if files[key] is None:
            raise ConnectionError("object store did not answer")
        return files[key]

    monkeypatch.setattr(ingestion, "get_storage_provider", lambda: SimpleNamespace(list_objects=listed, get_object_content=content))
    monkeypatch.setattr(ingestion, "_store_raw_allure_batch", AsyncMock())
    for needs_redis in ("services.cache_service.invalidate_analytics_cache", "streams.live_fanout.publish_live_notification",
                        "services.feature_flags.is_enabled"):
        monkeypatch.setattr(f"app.{needs_redis}", AsyncMock(return_value=False))
    async with open_world() as sessions:
        monkeypatch.setattr(postgres, "get_session_factory", lambda: sessions)
        monkeypatch.setattr(postgres, "AsyncSessionLocal", postgres._session_factory_proxy, raising=False)
        project = await add_project(sessions)

        async def take_in(dropped: dict[str, bytes | None]) -> tuple[RunRow, set[str]]:
            files.clear()
            files.update({PREFIX + name: body for name, body in dropped.items()})
            await ingestion.process_sentinel(SentinelFile(project_id=str(project), build_number="101"), PREFIX)
            async with sessions() as db:
                [run] = (await db.execute(select(RunRow))).scalars().all()
                return run, set((await db.execute(select(CaseRow.test_name))).scalars().all())

        yield take_in


@pytest.mark.parametrize("lost", [
    {B: _allure("b")[:25]}, {B: None}, {XML: _junit("c")[:40]}, {XML: b""}, {XML: _junit("c\u00fc").decode().encode("latin-1")}, {XML: None},
], ids=["cut-off allure", "allure not fetched", "cut-off xml", "empty xml", "xml in another encoding", "xml not fetched"])
async def test_a_build_with_a_file_nobody_could_read_is_incomplete(drop, lost):
    """Only the log said that a file was skipped: the run was 'complete', and the release gate took it as fully measured."""
    run, tests = await drop({A: _allure("a"), **lost})
    assert tests == {"a"}, "what could be read is stored"
    assert (run.ingestion_complete, run.status, run.total_tests) == (False, "STOPPED", 1)
    assert run.ingestion_rejection_reasons == [{"error_type": "UnreadableReport", "files": 1}]


async def test_a_build_is_complete_once_all_its_files_can_be_read(drop):
    run, _ = await drop({A: _allure("a"), B: None, XML: b"<cut"})
    assert run.ingestion_rejection_reasons == [{"error_type": "UnreadableReport", "files": 2}]
    run, tests = await drop({A: _allure("a"), B: _allure("b"), XML: _junit("c"), "testng/none.xml": b"<testsuite name='no tests'/>"})
    assert tests == {"a", "b", "c"}
    assert (run.ingestion_complete, run.ingestion_rejection_reasons, run.status) == (True, None, "PASSED")
