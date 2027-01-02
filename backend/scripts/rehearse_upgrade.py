"""Rehearse an upgrade on a restored COPY of the database, and say whether it is safe (TM-9 M6).

    python scripts/rehearse_upgrade.py [--database NAME] [--json FILE] [--drop]

It upgrades the copy, brings the older test management data into the newer
tables, compares old and new, verifies the audit trail, reads what the new
pages read, goes back to the old revision and upgrades once more. After each
step it checks that no row that was there before has changed. It prints one
line per step with its time and exits 1 when anything is wrong.

A copy of an installation that is already past the last release (one that
follows ``main``, say) holds rows that the newer version wrote. It is first
taken back to that release's revision (:data:`RELEASED`), which removes them
from the copy, and is then rehearsed like any other.

``DATABASE_URL`` says where the database server is; ``--database`` names the
copy on it. It only runs on a database whose name contains "rehearsal" and
that nothing else is connected to. It reaches nothing else: no Redis, no
object store, no MongoDB, no worker. ``--drop`` removes the copy afterwards.

``scripts/ops/rehearse-upgrade.sh`` (Compose) and
``scripts/rehearse-k8s-upgrade.sh`` (Kubernetes) restore a backup into such a
copy and run this: docs/operations/upgrade-test-management.md.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import subprocess
import sys
import time
import traceback
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional, Sequence

from sqlalchemy import select, text
from sqlalchemy.engine import make_url

BACKEND = Path(__file__).resolve().parents[1]
WORD = "rehearsal"
#: The last release before this version, and the revision its database is at. A copy past it is taken back to it.
RELEASE, RELEASED = "0.1.1", "0282"
#: The live Redis must not see a copy's settings: a flag this script turns on would be cached for the real app.
NOWHERE = "redis://127.0.0.1:1/0"
#: At most this many projects, plans and strategies are read through the API, the newest first.
READ_AT_MOST = 200
#: Written by the migrations themselves, so they differ on purpose.
NOT_COMPARED = frozenset({"alembic_version"})
#: The migrations add rows here and may reword a description: compared are the settings of the rows that were there.
FLAGS, FLAG_TEXT = "feature_flags", "description"
#: The features of the test management upgrade. Each is off after it.
NEW_FEATURES = (
    "test_case_requirement_traceability", "test_baselines", "test_plan_runs", "test_case_folders",
    "test_case_custom_fields", "test_case_shared_steps", "test_case_files",
)
#: table → (rows, a digest that does not depend on their order)
Digest = dict[str, tuple[int, str]]
Columns = dict[str, list[str]]


class Problem(Exception):
    """The rehearsal cannot go on."""


def prepare(database: Optional[str]) -> str:
    """Point this process, and the ones it starts, at the copy and at nothing else. Answers the server's own URL.

    Runs before the first import of the application, which reads its settings then."""
    live = os.environ.get("DATABASE_URL", "")
    if not live:
        raise Problem("DATABASE_URL is not set.")
    if database:
        os.environ["DATABASE_URL"] = make_url(live).set(database=database).render_as_string(hide_password=False)
        os.environ["POSTGRES_DB"] = database
    for name in ("REDIS_URL", "CELERY_BROKER_URL", "CELERY_RESULT_BACKEND"):
        os.environ[name] = NOWHERE
    os.environ.update(LOG_LEVEL="WARNING", OTEL_ENABLED="false")
    os.environ.pop("PROMETHEUS_MULTIPROC_DIR", None)
    if str(BACKEND) not in sys.path:
        sys.path.insert(0, str(BACKEND))
    return live


def _factory() -> Any:
    from app.db.postgres import get_engine, get_session_factory  # noqa: PLC0415 - after prepare()

    get_engine().sync_engine.echo = False                              # a development stack prints every statement
    return get_session_factory()


def _session() -> Any:
    return _factory()()


async def _disconnect() -> None:
    from app.db.postgres import dispose_engine_for_loop  # noqa: PLC0415

    await dispose_engine_for_loop()


async def drop_copy(live: str) -> None:
    """Remove the copy, over a connection to the database it stands next to."""
    from sqlalchemy.ext.asyncio import create_async_engine  # noqa: PLC0415

    name = make_url(os.environ["DATABASE_URL"]).database or ""
    if WORD not in name or name == make_url(live).database:
        raise Problem(f"{name!r} was not removed: it is not a copy next to another database.")
    engine = create_async_engine(live, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as db:
            await db.execute(text('DROP DATABASE "' + name.replace('"', '""') + '"'))
    finally:
        await engine.dispose()


# ── the copy ─────────────────────────────────────────────────────────────────


async def check_copy() -> str:
    """Refuse anything but a copy nobody uses. Answers its revision."""
    async with _session() as db:
        name = str(await db.scalar(text("SELECT current_database()")))
        if WORD not in name:
            raise Problem(f"The database is called {name!r}. This only runs on a copy whose name contains {WORD!r}.")
        others = int(await db.scalar(text(
            "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid() "
            "AND backend_type = 'client backend'"                # not the server's own autovacuum after a restore
        )) or 0)
        if others:
            raise Problem(f"{others} other connection(s) are open on {name}. Nothing else may use the copy.")
        return str(await db.scalar(text("SELECT version_num FROM alembic_version")))


def released_before(start: str) -> Optional[str]:
    """:data:`RELEASED` for a copy at a later revision than the release's; ``None`` for one at it or before it."""
    from alembic.config import Config  # noqa: PLC0415
    from alembic.script import ScriptDirectory  # noqa: PLC0415
    from alembic.script.revision import RevisionError  # noqa: PLC0415
    from alembic.util import CommandError  # noqa: PLC0415

    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "migrations"))      # wherever this is started from
    try:
        earlier = {step.revision for step in ScriptDirectory.from_config(config).iterate_revisions(start, "base")}
    except (CommandError, RevisionError):
        raise Problem(f"The copy is at revision {start}, which this version does not have. Rehearse with the version "
                      "you upgrade to.") from None
    return RELEASED if RELEASED in earlier - {start} else None


async def columns_now() -> Columns:
    async with _session() as db:
        rows = await db.execute(text(
            "SELECT c.relname, a.attname FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid "
            "WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'r' AND a.attnum > 0 "
            "AND NOT a.attisdropped ORDER BY c.relname, a.attnum"
        ))
        columns: Columns = {}
        for table, column in rows:
            if table not in NOT_COMPARED and (table, column) != (FLAGS, FLAG_TEXT):
                columns.setdefault(table, []).append(column)
        return columns


async def digest(columns: Columns, flags: Sequence[str]) -> Digest:
    """Every table's rows over ``columns``. A table or column that is gone reads as no rows."""
    found: Digest = {}
    have = await columns_now()
    async with _session() as db:
        for table, names in columns.items():
            if not set(names) <= set(have.get(table, ())):
                found[table] = (0, "gone")
                continue
            listed = ", ".join(f'"{name}"' for name in names)
            only = " WHERE key = ANY(:flags)" if table == FLAGS else ""
            row = (await db.execute(
                text(
                    "SELECT count(*), coalesce(sum(('x' || left(md5(ROW(" + listed + ")::text), 15))::bit(60)::bigint), 0) "
                    f'FROM "{table}"' + only
                ),
                {"flags": list(flags)} if only else {},
            )).one()
            found[table] = (int(row[0]), str(row[1]))
    return found


def differences(before: Digest, after: Digest) -> list[str]:
    return [
        f"{table}: {rows} rows before, {after[table][0]} after" if rows != after[table][0]
        else f"{table}: {rows} rows, some of them changed"
        for table, (rows, total) in before.items() if after[table] != (rows, total)
    ]


async def flags_now() -> dict[str, bool]:
    async with _session() as db:
        return {key: bool(on) for key, on in await db.execute(text("SELECT key, enabled_global FROM feature_flags"))}


# ── the steps ────────────────────────────────────────────────────────────────


async def migrate(*command: str) -> dict[str, Any]:
    """Run alembic as an upgrade does, in a process of its own, and time each revision."""
    await _disconnect()                                                # a migration waits for no connection of ours
    return await asyncio.to_thread(_migrate, command)


def _migrate(command: Sequence[str]) -> dict[str, Any]:
    process = subprocess.Popen(
        [sys.executable, "-m", "alembic", *command], cwd=BACKEND, text=True,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    )
    assert process.stdout is not None
    steps: list[tuple[str, float]] = []
    lines: list[str] = []
    for line in process.stdout:
        lines.append(line.rstrip())
        moved = re.search(r"Running (?:up|down)grade (\w*) -> (\w*)", line)
        if moved:
            steps.append((moved.group(2 if command[0] == "upgrade" else 1), time.monotonic()))
    if process.wait() != 0:
        raise Problem(f"alembic {' '.join(command)} failed:\n" + "\n".join(lines[-15:]))
    ends = [at for _, at in steps[1:]] + [time.monotonic()]
    took = sorted(((round(end - at, 2), name) for (name, at), end in zip(steps, ends)), reverse=True)
    return {"revisions": len(steps), "slowest": {name: seconds for seconds, name in took[:3]}}


async def take_back(back: str) -> dict[str, Any]:
    """Downgrade the copy to the release's revision. A failure here is the rehearsal's, and says nothing of the upgrade."""
    try:
        return await migrate("downgrade", back)
    except Problem as problem:
        raise Problem(
            f"The copy could not be taken back to release {RELEASE} ({back}), so the upgrade was not rehearsed. "
            f"A backup from before the upgrade can be rehearsed as it is.\n{problem}"
        ) from None


async def verify_audit(before: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """Every checkpoint still matches its rows, and the newest ones from before are still in the chain."""
    from app.services import audit_seal  # noqa: PLC0415

    async with _session() as db:
        there = {row[0] for row in await db.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'"))}
        report = await audit_seal.verify(db, [table for table in audit_seal.SEALED_TABLES if table.name in there])
        heads = {name: entry["head"] for name, entry in report["tables"].items() if entry["head"]}
        for name, head in (before or {}).items():
            kept = await db.scalar(
                text("SELECT hash FROM audit_checkpoints WHERE table_name = :name AND seq = :seq"),
                {"name": name, "seq": head["seq"]},
            )
            if kept != head["hash"]:
                raise Problem(f"The audit checkpoint {head['seq']} of {name} is not the one from before.")
    if not report["intact"]:
        raise Problem("The audit trail does not verify: " + "; ".join(
            f"{name}, checkpoint {entry['problems'][0]['seq']}: {entry['problems'][0]['problem']}"
            for name, entry in report["tables"].items() if entry["problems"]
        ))
    return heads


async def waiting() -> dict[str, dict[str, int]]:
    from app.services import data_upgrade_service as upgrades, data_upgrade_vocab as vocab  # noqa: PLC0415

    async with _session() as db:
        return {name: await upgrades.waiting(db, name) for name in vocab.NAMES}


async def bring_in() -> dict[str, dict[str, Any]]:
    """The four backfills, as the worker runs them."""
    from app.services import data_upgrade_vocab as vocab  # noqa: PLC0415
    from app.worker import requirement_backfill_runner, test_plan_backfill_runner, test_strategy_backfill_runner  # noqa: PLC0415
    from app.worker.test_plan_run_runner import run_import_backfill  # noqa: PLC0415

    jobs: dict[str, Callable[[Any], Awaitable[dict[str, Any]]]] = {
        vocab.PLAN_RUNS: run_import_backfill,
        vocab.PLAN_HISTORY: test_plan_backfill_runner.run_baseline_backfill,
        vocab.STRATEGY_HISTORY: test_strategy_backfill_runner.run_baseline_backfill,
        vocab.REQUIREMENTS: requirement_backfill_runner.run_requirement_backfill,
    }
    done: dict[str, dict[str, Any]] = {}
    for name, job in jobs.items():
        started = time.monotonic()
        report = await job(_factory())
        written = report["results"] if name == vocab.PLAN_RUNS else report["written"]
        if report.get("failed"):
            raise Problem(f"{name}: {report['failed']} record(s) failed: {report.get('failed_plans')}")
        done[name] = {"written": written, "seconds": round(time.monotonic() - started, 2)}
        if report.get("latest_only"):
            done[name]["only_the_latest_result_known"] = report["latest_only"]
    left = {name: count["waiting"] for name, count in (await waiting()).items() if count["waiting"]}
    if left:
        raise Problem(f"Still waiting after the backfills: {left}")
    return done


async def compare() -> dict[str, Any]:
    from app.services.data_upgrade_service import drift_of  # noqa: PLC0415
    from app.worker.data_backfill_runner import run_comparisons  # noqa: PLC0415

    reports = await run_comparisons(_factory())
    if drift_of(reports):
        raise Problem("Old and new differ: " + json.dumps({k: v for k, v in reports.items() if v["drift"]}, default=str)[:2000])
    return {"differences": 0, "compared": {name: int(report["checked"]) for name, report in reports.items()}}


async def _switch(on: bool, keys: Sequence[str]) -> list[str]:
    """Turn these features on or off. Answers the ones that were not. Plain SQL: their change dates stay."""
    async with _session() as db:
        changed = await db.execute(
            text("UPDATE feature_flags SET enabled_global = :on WHERE key = ANY(:keys) AND enabled_global <> :on RETURNING key"),
            {"on": on, "keys": list(keys)},
        )
        keys_changed = [row[0] for row in changed]
        await db.commit()
        return keys_changed


async def read_with_features_on() -> dict[str, int]:
    """Turn the new features on, and ask the API for what the pages show of the newest projects, plans and strategies."""
    import httpx  # noqa: PLC0415

    from app.core import deps  # noqa: PLC0415
    from app.main import app  # noqa: PLC0415
    from app.models.postgres import Project, TestPlan, TestStrategy, User  # noqa: PLC0415

    def newest(model: Any) -> Any:
        return select(model.id).order_by(model.created_at.desc(), model.id).limit(READ_AT_MOST)

    async with _session() as db:
        admin = await db.scalar(select(User).where(User.role == "ADMIN", User.is_active).order_by(User.created_at).limit(1))
        projects = (await db.execute(newest(Project))).scalars().all()
        plans = (await db.execute(newest(TestPlan))).scalars().all()
        strategies = (await db.execute(newest(TestStrategy))).scalars().all()
    if admin is None:
        raise Problem("The copy has no active administrator to read the pages as.")

    read = 0
    changed = await _switch(True, NEW_FEATURES)
    # The session check needs the live Redis, so the administrator is signed in here instead.
    signs_in = (deps.get_current_user, deps.get_current_user_or_api_key, deps.get_current_active_user)
    app.dependency_overrides.update({check: lambda: admin for check in signs_in})
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://rehearsal") as api:

            async def get(path: str) -> Any:
                nonlocal read
                answer = await api.get(f"/api/v1/test-management{path}")
                if answer.status_code != 200:
                    raise Problem(f"{path} answered {answer.status_code}: {answer.text[:300]}")
                read += 1
                return answer.json()

            for project in projects:
                for path in ("/cases", "/requirements", "/folders", "/traceability/matrix", "/shared-steps", "/baselines"):
                    await get(f"{path}?project_id={project}")
            for plan in plans:
                for path in ("", "/items", "/history"):
                    await get(f"/plans/{plan}{path}")
                for run in (await get(f"/plans/{plan}/runs"))["items"]:
                    for path in ("", "/items", "/report"):
                        await get(f"/plan-runs/{run['id']}{path}")
            for strategy in strategies:
                await get(f"/strategies/{strategy}/history")
    finally:
        for check in signs_in:
            app.dependency_overrides.pop(check, None)
        await _switch(False, changed)
    return {"pages": read, "projects": len(projects), "plans": len(plans), "strategies": len(strategies)}


def _in_words(found: Any) -> str:
    """``{"a": 1, "b": {"c": 2}}`` as ``a 1, b (c 2)``."""
    if isinstance(found, dict):
        return ", ".join(
            f"{key} ({_in_words(value)})" if isinstance(value, dict) else f"{key} {value}" for key, value in found.items()
        )
    return str(found)


class Rehearsal:
    def __init__(self) -> None:
        self.steps: list[dict[str, Any]] = []

    async def step(self, name: str, work: Awaitable[Any], *, tell: bool = False) -> Any:
        """Run one step and print its line; with ``tell``, also what it found."""
        started = time.monotonic()
        entry: dict[str, Any] = {"step": name, "ok": False}
        self.steps.append(entry)
        try:
            entry["found"] = await work
            entry["ok"] = True
        finally:
            entry["seconds"] = round(time.monotonic() - started, 2)
            sys.stdout.write(f"{'ok  ' if entry['ok'] else 'FAIL'} {entry['seconds']:>9.2f} s  {name}\n")
            if tell and entry["ok"]:
                sys.stdout.write(f"{'':18}{_in_words(entry['found'])}\n")
            sys.stdout.flush()
        return entry["found"]

    async def run(self) -> None:
        start = await self.step("Check the copy", check_copy())
        back = released_before(start)
        if back:
            sys.stdout.write(
                f"The copy is at {start}, past release {RELEASE} ({back}). It is taken back to {back} first: what the "
                "newer version stored is removed from the copy, and the upgrade is rehearsed from there.\n"
            )
            sealed = await self.step("Verify the audit trail", verify_audit())
            await self.step(f"Go back to release {RELEASE} ({back})", take_back(back), tell=True)
            await self.step("Verify the audit trail", verify_audit(sealed))
            start = back
        flags = await flags_now()
        columns = await columns_now()
        before: Digest = await self.step("Read every row", digest(columns, sorted(flags)))
        heads = await self.step("Verify the audit trail", verify_audit())

        async def unchanged() -> int:
            changed = differences(before, await digest(columns, sorted(flags)))
            if changed:
                raise Problem("Rows from before the upgrade changed:\n  " + "\n  ".join(changed))
            return sum(rows for rows, _ in before.values())

        async def new_features_off() -> list[str]:
            now = await flags_now()
            on = [key for key in NEW_FEATURES if key not in flags and now.get(key)]
            if on:
                raise Problem(f"Turned on by the upgrade: {', '.join(on)}")
            return [key for key in NEW_FEATURES if key in now]

        await self.step(f"Upgrade from {start}", migrate("upgrade", "head"), tell=True)
        await self.step("No older row changed", unchanged())
        await self.step("The new features are off", new_features_off())
        await self.step("Count what is waiting", waiting(), tell=True)
        await self.step("Bring the older data in", bring_in(), tell=True)

        async def nothing_twice() -> None:
            again = {name: done["written"] for name, done in (await bring_in()).items() if done["written"]}
            if again:
                raise Problem(f"A second run wrote again: {again}")

        await self.step("Bring it in again: nothing to write", nothing_twice())
        await self.step("Compare old and new", compare(), tell=True)
        await self.step("No older row changed", unchanged())
        await self.step("Verify the audit trail", verify_audit(heads))
        await self.step("Read with the new features on", read_with_features_on(), tell=True)
        await self.step(f"Go back to {start}", migrate("downgrade", start), tell=True)
        await self.step("Every row is as it was", unchanged())
        await self.step("Verify the audit trail", verify_audit(heads))
        await self.step("Upgrade again", migrate("upgrade", "head"))


async def rehearse(report_path: Optional[str] = None, *, live: Optional[str] = None) -> int:
    """Run it, write the report, and remove the copy when ``live`` says where it stands. Answers the exit code."""
    rehearsal, problem = Rehearsal(), None
    try:
        await rehearsal.run()
    except Problem as exc:
        problem = str(exc)
    except Exception as exc:  # noqa: BLE001 - whatever stops it, say so and still remove the copy
        traceback.print_exc()
        problem = f"{type(exc).__name__}: {exc}"
    finally:
        await _disconnect()
    report = {"ok": problem is None, "problem": problem, "steps": rehearsal.steps}
    if report_path:
        Path(report_path).write_text(json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8")
    sys.stdout.write(
        "\nThe upgrade is safe on this copy.\n" if problem is None else f"\nThe rehearsal stopped: {problem}\n"
    )
    if live and rehearsal.steps[0]["ok"]:            # never one that was refused: it may be in use
        await drop_copy(live)
        sys.stdout.write("The copy was removed.\n")
    return 0 if problem is None else 1


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--database", metavar="NAME", help="the copy, on the server of DATABASE_URL")
    parser.add_argument("--json", metavar="FILE", help="also write the whole report to FILE")
    parser.add_argument("--drop", action="store_true", help="remove the copy afterwards")
    given = parser.parse_args(argv)
    try:
        live = prepare(given.database)
    except Problem as exc:
        sys.stdout.write(f"The rehearsal did not start: {exc}\n")
        return 1
    return asyncio.run(rehearse(given.json, live=live if given.drop else None))


if __name__ == "__main__":
    sys.exit(main())
