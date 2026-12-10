"""Names stored before names were scrubbed at ingest can be scrubbed in place.

The ingest change protects new rows only: a name that held a credential before
the upgrade still held it. The re-scrub applies the same rule to stored rows,
page by page, and never touches the fingerprint.
"""
from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services import stored_name_scrub as scrub

# Built from parts so that no scanner reads a credential into this file.
TOKEN = "gh" + "p_" + "a1B2" * 9


def _db(rows):
    result = SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: list(rows)))
    return SimpleNamespace(execute=AsyncMock(return_value=result), commit=AsyncMock(), rollback=AsyncMock())


def _case(index: int, **names):
    values = dict(
        id=uuid.UUID(int=index), test_fingerprint=f"fp-{index}", test_name="test_ok", full_name=None,
        suite_name="api", class_name="tests.Api", package_name=None, feature=None, story=None, epic=None,
    )
    values.update(names)
    return SimpleNamespace(**values)


@pytest.mark.asyncio
async def test_a_stored_name_with_a_credential_is_rewritten_and_its_fingerprint_is_not():
    dirty = _case(1, test_name=f"test_api[{TOKEN}]", suite_name=f"api {TOKEN}")
    clean = _case(2)
    db = _db([dirty, clean])

    read, last_id, changed = await scrub.scrub_test_case_names_batch(db, batch_size=2)

    assert (read, last_id, changed) == (2, clean.id, 1)
    assert TOKEN not in dirty.test_name and dirty.test_name.startswith("test_api[")
    assert TOKEN not in dirty.suite_name
    assert dirty.test_fingerprint == "fp-1"
    assert (clean.test_name, clean.suite_name, clean.class_name) == ("test_ok", "api", "tests.Api")
    db.commit.assert_not_awaited()  # the caller owns the transaction


@pytest.mark.asyncio
async def test_a_second_pass_changes_nothing():
    row = _case(1, test_name=f"test_api[{TOKEN}]")
    await scrub.scrub_test_case_names_batch(_db([row]))
    first = row.test_name

    _, _, changed = await scrub.scrub_test_case_names_batch(_db([row]))

    assert changed == 0 and row.test_name == first


@pytest.mark.asyncio
async def test_the_page_continues_after_the_last_id_and_an_empty_page_ends_it():
    db = _db([])
    cursor = uuid.UUID(int=7)

    read, last_id, changed = await scrub.scrub_test_case_names_batch(db, after_id=cursor, batch_size=50)

    assert (read, last_id, changed) == (0, cursor, 0)
    statement = str(db.execute.await_args.args[0])
    assert "test_cases.id >" in statement and "ORDER BY test_cases.id" in statement and "LIMIT" in statement


@pytest.mark.asyncio
async def test_canonical_rows_are_scrubbed_too():
    row = SimpleNamespace(
        id=uuid.UUID(int=3), test_fingerprint="fp-3", test_name=f"test_api[{TOKEN}]", class_name="tests.Api",
    )

    read, _, changed = await scrub.scrub_canonical_names_batch(_db([row]))

    assert (read, changed) == (1, 1)
    assert TOKEN not in row.test_name and row.class_name == "tests.Api" and row.test_fingerprint == "fp-3"


def _script():
    path = Path(__file__).resolve().parents[2] / "scripts" / "scrub_stored_names.py"
    spec = importlib.util.spec_from_file_location("scrub_stored_names", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.asyncio
@pytest.mark.parametrize(("dry_run", "committed", "rolled_back"), [(False, 1, 0), (True, 0, 1)])
async def test_the_script_commits_each_page_and_a_dry_run_writes_nothing(
    monkeypatch, dry_run, committed, rolled_back
):
    from contextlib import asynccontextmanager

    script = _script()
    sessions: list[SimpleNamespace] = []

    @asynccontextmanager
    async def _session():
        db = SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock())
        sessions.append(db)
        yield db

    pages = {"cases": [(2, uuid.UUID(int=2), 1), (0, uuid.UUID(int=2), 0)], "canonical": [(0, None, 0)]}

    async def _cases(_db, **_kwargs):
        return pages["cases"].pop(0)

    async def _canonical(_db, **_kwargs):
        return pages["canonical"].pop(0)

    monkeypatch.setattr(script, "get_session_factory", lambda: _session)
    monkeypatch.setattr(script, "scrub_test_case_names_batch", _cases)
    monkeypatch.setattr(script, "scrub_canonical_names_batch", _canonical)

    totals = await script._run(batch_size=2, dry_run=dry_run)

    assert totals == {
        "test_cases": {"read": 2, "changed": 1},
        "canonical_test_cases": {"read": 0, "changed": 0},
    }
    assert sessions[0].commit.await_count == committed
    assert sessions[0].rollback.await_count == rolled_back
