"""The upgrade rehearsal against PostgreSQL, on a database that release 0.1.1 wrote (TM-9 M6).

``fixtures/database_0_1_1.sql.gz`` is a dump of a database at revision 0282, filled by the code of tag v0.1.1: two
projects, 12 cases, 10 plans that were run twice (two of them with their audit rows gone, as after the retention
period, and two never run), 12 requirement links, 6 strategies and a sealed audit trail. Each test runs
``scripts/rehearse_upgrade.py`` as an operator does, in a process of its own, on a copy with that content. Proven:
the whole upgrade path is safe and the copy is removed afterwards; and each thing that must stop it does: a database
that is not a copy, a copy in use, an audit trail that was changed, and an upgrade that changes an older row.

An installation that follows ``main`` is already past 0282 when it is rehearsed. Its copy holds tables and rows of the
newer version, which the rehearsal would take for older rows that changed. Proven: such a copy is taken back to
0282 first and then passes every step, whether the newer version was only installed or was in use.

Databases created here are dropped here. Requires ``TESTLOOKUP_POSTGRES_TEST_DSN``; skips otherwise.
"""
from __future__ import annotations

import asyncio
import gzip
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy.engine import URL, make_url

asyncpg = pytest.importorskip("asyncpg")

pytestmark = [pytest.mark.integration, pytest.mark.asyncio(loop_scope="module")]

BACKEND = Path(__file__).resolve().parents[2]
DUMP = BACKEND / "tests" / "fixtures" / "database_0_1_1.sql.gz"


async def _connect(url: URL) -> Any:
    return await asyncpg.connect(user=url.username, password=url.password, host=url.host or "localhost",
                                 port=url.port or 5432, database=url.database)


@pytest.fixture(scope="module")
def server() -> URL:
    value = os.getenv("TESTLOOKUP_POSTGRES_TEST_DSN", "").strip()
    if not value:
        pytest.skip("TESTLOOKUP_POSTGRES_TEST_DSN is not configured")
    return make_url(value)


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def make(server: URL):
    """Answers a function that creates a database with the content of the dump, under a name it is given."""
    admin = await _connect(server)
    made: list[str] = []

    async def create(prefix: str, template: str | None = None) -> str:
        name = f"{prefix}_{uuid.uuid4().hex[:12]}"
        await admin.execute(f'CREATE DATABASE "{name}" TEMPLATE "{template or "template0"}"')
        made.append(name)
        return name

    old = await create("tl_release_011")
    db = await _connect(server.set(database=old))
    try:
        await db.execute(gzip.decompress(DUMP.read_bytes()).decode("utf-8"))
        assert await db.fetchval("SELECT version_num FROM public.alembic_version") == "0282"
    finally:
        await db.close()

    async def copy(prefix: str = "tl_rehearsal") -> str:
        return await create(prefix, template=old)

    yield copy
    for name in reversed(made):
        await admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    await admin.close()


async def _exists(server: URL, name: str) -> bool:
    db = await _connect(server)
    try:
        return bool(await db.fetchval("SELECT count(*) FROM pg_database WHERE datname = $1", name))
    finally:
        await db.close()


async def _change(server: URL, name: str, statement: str) -> None:
    db = await _connect(server.set(database=name))
    try:
        await db.execute(statement)
    finally:
        await db.close()


async def _rehearse(server: URL, name: str, tmp_path: Path, *more: str) -> tuple[int, str, dict[str, Any]]:
    """Run the script on ``name``. ``DATABASE_URL`` names another database, as it does on a real installation."""
    report = tmp_path / "report.json"
    result = await asyncio.to_thread(
        subprocess.run,
        [sys.executable, str(BACKEND / "scripts" / "rehearse_upgrade.py"), "--database", name, "--json", str(report), *more],
        cwd=tmp_path, capture_output=True, text=True, encoding="utf-8", timeout=600,
        env={**os.environ, "DATABASE_URL": server.render_as_string(hide_password=False), "PYTHONUTF8": "1"},
    )
    found = json.loads(report.read_text(encoding="utf-8")) if report.exists() else {}
    return result.returncode, result.stdout + result.stderr, found


async def _as_this_version(server: URL, name: str, *, in_use: bool = False) -> None:
    """Make the copy what an installation of this version holds: upgraded and, with ``in_use``, the older data
    brought in and every new feature on."""
    env = {**os.environ, "DATABASE_URL": server.set(database=name).render_as_string(hide_password=False), "PYTHONUTF8": "1"}
    commands = [[sys.executable, "-m", "alembic", "upgrade", "head"]]
    if in_use:
        commands.append([sys.executable, "-c", _USE_IT, str(BACKEND / "scripts")])
    for command in commands:
        result = await asyncio.to_thread(subprocess.run, command, cwd=BACKEND, capture_output=True, text=True,
                                         encoding="utf-8", timeout=600, env=env)
        assert result.returncode == 0, result.stdout + result.stderr


_USE_IT = """
import asyncio, sys
sys.path.insert(0, sys.argv[1])
import rehearse_upgrade as rehearsal

rehearsal.prepare(None)

async def use():
    brought = await rehearsal.bring_in()
    assert brought["requirements"]["written"] == 12, brought
    assert len(await rehearsal._switch(True, rehearsal.NEW_FEATURES)) >= 6
    await rehearsal._disconnect()

asyncio.run(use())
"""


def _found(report: dict[str, Any], step: str) -> Any:
    return next(entry["found"] for entry in report["steps"] if entry["step"] == step)


async def test_an_upgrade_from_0_1_1_passes_every_step_and_the_copy_is_removed(server: URL, make, tmp_path: Path):
    name = await make()

    code, said, report = await _rehearse(server, name, tmp_path, "--drop")

    assert code == 0, said
    assert report["ok"] and all(entry["ok"] for entry in report["steps"]), said
    assert "taken back" not in said                                    # a copy at the release starts where it is
    assert [entry["step"] for entry in report["steps"]][:3] == ["Check the copy", "Read every row", "Verify the audit trail"]
    assert _found(report, "Upgrade from 0282")["revisions"] >= 31
    assert _found(report, "Count what is waiting") == {
        "test_plan_runs": {"total": 10, "waiting": 8}, "test_plan_history": {"total": 10, "waiting": 10},
        "test_strategy_history": {"total": 6, "waiting": 6}, "requirements": {"total": 12, "waiting": 12},
    }
    brought = _found(report, "Bring the older data in")
    assert brought["test_plan_history"]["written"] == 10
    assert brought["test_strategy_history"]["written"] == 6
    assert brought["requirements"]["written"] == 12
    assert brought["test_plan_runs"]["only_the_latest_result_known"] > 0          # the plans without their audit rows
    assert _found(report, "Compare old and new")["differences"] == 0
    assert _found(report, "Read with the new features on")["pages"] > 60
    assert "The upgrade is safe on this copy." in said
    assert "The copy was removed." in said
    assert not await _exists(server, name)


@pytest.mark.parametrize("in_use", [False, True], ids=["only installed", "in use"])
async def test_a_copy_of_an_installation_past_the_release_is_taken_back_first_and_passes(
    server: URL, make, tmp_path: Path, in_use: bool,
):
    """Before, the rows of the newer version's own tables were taken for older rows that the upgrade changed."""
    name = await make()
    await _as_this_version(server, name, in_use=in_use)
    db = await _connect(server.set(database=name))
    try:
        at = await db.fetchval("SELECT version_num FROM alembic_version")
        assert at > "0282"
        assert bool(await db.fetchval("SELECT count(*) FROM test_plan_runs")) is in_use
    finally:
        await db.close()

    code, said, report = await _rehearse(server, name, tmp_path, "--drop")

    assert code == 0, said
    assert report["ok"] and all(entry["ok"] for entry in report["steps"]), said
    assert f"The copy is at {at}, past release 0.1.1 (0282). It is taken back to 0282 first" in said
    steps = [entry["step"] for entry in report["steps"]]
    back = steps.index("Go back to release 0.1.1 (0282)")
    assert steps[:back] == ["Check the copy", "Verify the audit trail"]          # sealed rows are checked before and
    assert steps[back + 1:back + 3] == ["Verify the audit trail", "Read every row"]   # after, then the rows are read
    assert _found(report, "Go back to release 0.1.1 (0282)")["revisions"] >= 31
    assert _found(report, "Upgrade from 0282")["revisions"] >= 31
    assert _found(report, "Count what is waiting") == {                  # what release 0.1.1 left, as on its own copy
        "test_plan_runs": {"total": 10, "waiting": 8}, "test_plan_history": {"total": 10, "waiting": 10},
        "test_strategy_history": {"total": 6, "waiting": 6}, "requirements": {"total": 12, "waiting": 12},
    }
    assert _found(report, "Compare old and new")["differences"] == 0
    assert "The upgrade is safe on this copy." in said and "The copy was removed." in said
    assert not await _exists(server, name)


async def test_a_copy_that_cannot_be_taken_back_is_said_as_that_and_nothing_is_rehearsed(
    server: URL, make, tmp_path: Path,
):
    name = await make()
    await _as_this_version(server, name)
    await _change(server, name, "CREATE TABLE in_the_way (run_id uuid REFERENCES test_plan_runs (id))")

    code, said, report = await _rehearse(server, name, tmp_path)

    assert code == 1
    assert report["problem"].startswith(
        "The copy could not be taken back to release 0.1.1 (0282), so the upgrade was not rehearsed. "
        "A backup from before the upgrade can be rehearsed as it is.\nalembic downgrade 0282 failed:"
    )
    assert "in_the_way" in report["problem"]
    assert [entry["step"] for entry in report["steps"] if not entry["ok"]] == ["Go back to release 0.1.1 (0282)"]
    assert "Read every row" not in said and "Upgrade from" not in said


async def test_a_database_that_is_not_a_copy_is_refused_untouched(server: URL, make, tmp_path: Path):
    name = await make("tl_production")

    code, said, report = await _rehearse(server, name, tmp_path, "--drop")

    assert code == 1
    assert "This only runs on a copy whose name contains 'rehearsal'" in said
    assert [entry["step"] for entry in report["steps"]] == ["Check the copy"]
    db = await _connect(server.set(database=name))
    try:                                                              # still there, and still at its revision
        assert await db.fetchval("SELECT version_num FROM alembic_version") == "0282"
    finally:
        await db.close()


async def test_a_copy_that_is_in_use_is_refused_and_kept(server: URL, make, tmp_path: Path):
    name = await make()
    someone = await _connect(server.set(database=name))
    try:
        code, said, _ = await _rehearse(server, name, tmp_path, "--drop")
        assert code == 1
        assert f"1 other connection(s) are open on {name}" in said
        assert await someone.fetchval("SELECT version_num FROM alembic_version") == "0282"
    finally:
        await someone.close()


async def test_a_changed_audit_row_stops_it_before_the_upgrade(server: URL, make, tmp_path: Path):
    name = await make()
    await _change(server, name, "UPDATE test_case_audit_logs SET actor_name = 'Someone else' "
                                "WHERE id = (SELECT id FROM test_case_audit_logs ORDER BY created_at LIMIT 1)")

    code, said, report = await _rehearse(server, name, tmp_path)

    assert code == 1
    assert "The audit trail does not verify: test_case_audit_logs, checkpoint 1: rows_altered" in said
    assert [entry["step"] for entry in report["steps"] if not entry["ok"]] == ["Verify the audit trail"]
    assert "Upgrade from" not in said
    assert await _exists(server, name)                                # without --drop the copy stays, to look at


async def test_an_upgrade_that_changes_an_older_row_is_named(server: URL, make, tmp_path: Path):
    """Stands in for a wrong migration: the new flags that 0283 and later add rewrite a plan."""
    name = await make()
    await _change(server, name, """
        CREATE FUNCTION break_a_plan() RETURNS trigger LANGUAGE plpgsql AS
        $$ BEGIN UPDATE public.test_plans SET description = 'rewritten'; RETURN NULL; END $$;
        CREATE TRIGGER break_a_plan AFTER INSERT ON feature_flags EXECUTE FUNCTION break_a_plan();
    """)

    code, said, report = await _rehearse(server, name, tmp_path, "--drop")

    assert code == 1
    assert report["problem"] == "Rows from before the upgrade changed:\n  test_plans: 10 rows, some of them changed"
    assert "FAIL" in said and "The copy was removed." in said
    assert not await _exists(server, name)
