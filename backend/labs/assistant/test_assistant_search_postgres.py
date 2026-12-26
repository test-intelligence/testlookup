"""Opt-in synthetic search through the private API and real global search service."""

from uuid import uuid4

import pytest
from app.core import assistant_access as api
from app.core.assistant_routes import research_app
from app.services import assistant_search as research
from sqlalchemy import func, select, text
from sqlalchemy.schema import CreateTable
from test_assistant_bridge_postgres import client, prepare, release, setup
from test_assistant_grants_postgres import TABLES, lab  # noqa: F401
from tests.test_assistant_mtls import pki  # noqa: F401


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case",
    [
        "admin",
        "viewer",
        "demotion",
        "foreign",
        "runs",
        "tests",
        "empty",
        "cap",
        "sample",
        "unsupported",
        "release",
        "invalid",
        "blank",
        "long",
        "membership",
        "wrong_project",
        "partial",
        "outage",
        "duplicate",
        "missing",
    ],
)
async def test_bound_search(lab, pki, case, monkeypatch):  # noqa: F811
    server, verifier, pair, _, _, peer, stream, _ = await setup(lab, pki, admin=case != "viewer")
    token = (await release(server, stream, await prepare(server, pair, peer))).json()["access_token"]
    engine = lab[0]
    run, other, execution = uuid4(), uuid4(), uuid4()
    async with engine.begin() as db:
        # Real ORM columns. External suite, canonical and release tables are absent in the lab schema.
        for table in ("test_runs", "test_cases", "search_query_events"):
            await db.execute(CreateTable(TABLES[table], include_foreign_key_constraints=[]))
        for rid, pid, name, tid in [(run, lab[4], "local", execution), (other, lab[5], "foreign", uuid4())]:
            await db.execute(
                TABLES["test_runs"]
                .insert()
                .values(id=rid, project_id=pid, build_number="needle-" + name, passed_tests=3, total_tests=4)
            )
            await db.execute(
                TABLES["test_cases"]
                .insert()
                .values(
                    id=tid,
                    test_run_id=rid,
                    test_name="needle-" + name,
                    status="PASSED",
                    test_fingerprint="same",
                    error_message="untrusted sentinel",
                )
            )
        if case == "demotion":
            await db.execute(text("UPDATE users SET role='VIEWER'"))
        if case == "membership":
            await db.execute(text("DELETE FROM project_members WHERE project_id=:pid"), {"pid": lab[4]})
        if case in ("cap", "sample"):
            for i in range(50 if case == "sample" else 22):
                rid = uuid4()
                await db.execute(
                    TABLES["test_runs"]
                    .insert()
                    .values(
                        id=rid,
                        project_id=lab[4],
                        build_number=("record" if case == "sample" else "needle") + str(i),
                    )
                )
                if case == "sample":
                    await db.execute(
                        TABLES["test_cases"]
                        .insert()
                        .values(
                            id=uuid4(),
                            test_run_id=rid,
                            test_name="needle",
                            status="PASSED",
                            test_fingerprint="same",
                        )
                    )
    if case in ("partial", "wrong_project", "outage", "duplicate", "missing"):
        original = research.service.global_search

        async def perturb(db, *args, **kwargs):
            assert await db.scalar(text("SHOW transaction_read_only")) == "on"
            assert kwargs["allowed_project_ids"] == {lab[4]} and kwargs["project_id"] == str(lab[4])
            result = await original(db, *args, **kwargs)
            if case == "partial":
                result["counts_are_exact"] = False
            if case == "outage":
                raise OSError("untrusted sentinel")
            if case == "wrong_project":
                result["items"][0]["project_id"] = str(lab[5])
            if case == "duplicate":
                result["items"][1] = result["items"][0]
            if case == "missing":
                result["items"][0]["entity_id"] = str(uuid4())
            return result

        monkeypatch.setattr(research.service, "global_search", perturb)

    async def never(scope):
        raise AssertionError

    app = research_app(
        engine=engine,
        policy=server.policy,
        verify=verifier.verify,
        search=research.scoped_search(engine),
        fetch=never,
    )
    q = {
        "runs": "needle type:run",
        "tests": "needle type:test",
        "foreign": "foreign",
        "empty": "absent",
        "unsupported": "needle type:suite",
        "release": "release:sample",
        "invalid": "type:bogus",
        "blank": '""',
        "long": "x" * 501,
    }.get(case, "needle")
    async with client(app, stream, "api.invalid") as c:
        result = await c.get(
            api.ROOT + "search", params={"q": q}, headers={"authorization": "Bearer " + token}
        )
    assert all(x not in result.text for x in (str(other), "needle", "foreign", "sentinel", token))
    if case in ("admin", "viewer", "runs", "tests", "foreign", "empty"):
        assert result.status_code == 200
        expected = []
        if case in ("admin", "viewer", "tests"):
            expected.append(
                {
                    "project_id": str(lab[4]),
                    "run": str(run),
                    "execution": str(execution),
                    "passed": 1,
                    "total": 1,
                }
            )
        if case in ("admin", "viewer", "runs"):
            expected.append(
                {"project_id": str(lab[4]), "run": str(run), "execution": None, "passed": 3, "total": 4}
            )
        assert result.json() == {"items": expected}
    else:
        assert result.status_code == (503 if case in ("cap", "sample", "partial", "outage") else 403)
        assert str(run) not in result.text and "items" not in result.text
    async with engine.begin() as db:
        assert await db.scalar(select(func.count()).select_from(TABLES["search_query_events"])) == 0
