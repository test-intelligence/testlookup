"""Project membership, filters and history across the real PR read API."""

from uuid import uuid4

import pytest
from sqlalchemy import select

from app.models.postgres import ChangeRequest, TestRun as Run
from app.routers.change_requests import router
from app.services import change_snapshots
from app.services.change_source import Change
from tests.integration.pr_draft_world import world as world

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


def change(number=7, head="a", **changes):
    return Change.model_validate(
        dict(
            provider="github",
            repository="acme/demo",
            number=number,
            title="Fix 10% discount",
            head_sha=head * 40,
            base_sha="0" * 40,
            base_branch="main",
            state="open",
            author_login="ExampleUser",
            url=f"https://github.com/acme/demo/pull/{number}",
            is_fork=False,
        )
        | changes
    )


@pytest.fixture
async def tracked(world):
    world.app.include_router(router)
    world.actor = world.tester
    world.list_path = f"/api/v1/projects/{world.pid}/change-requests"
    async with world.sessions.begin() as db:
        first = await change_snapshots.observe(db, world.pid, change())
        world.pr = first.change_request_id
        newest = await change_snapshots.observe(db, world.pid, change(head="b"))
        await change_snapshots.advance(db, world.pid, newest.id, newest.revision, "fetching")
        await change_snapshots.advance(
            db, world.pid, newest.id, newest.revision, "failed", reason="GitHub rate limit reached."
        )
        await change_snapshots.observe(
            db, world.pid, change(9, state="draft", title="Waiting", author_login="Writer")
        )
        foreign = await change_snapshots.observe(db, world.other, change(title="Not visible"))
        world.foreign = foreign.change_request_id
    return world


async def test_project_check_and_foreign_detail_are_enforced(tracked):
    w = tracked
    client, path = w.client, w.list_path
    other = f"/api/v1/projects/{w.other}/change-requests"
    assert (await client.get(other)).status_code == 403
    assert (await client.get(f"{other}/{w.foreign}")).status_code == 403
    assert (await client.get(f"{path}/{w.foreign}")).status_code == 404
    assert (await client.get(f"{path}/{uuid4()}")).status_code == 404
    page = await client.get(path)
    assert page.status_code == 200 and page.json()["total"] == 2
    assert "Not visible" not in page.text and "sponsor" not in page.text and "webhook" not in page.text
    w.actor = w.admin
    assert (await client.get(f"{path}/{w.foreign}")).status_code == 404
    assert (await client.get(f"{other}/{w.foreign}")).status_code == 200


async def test_filter_and_page_only_current_heads_and_keep_erasure(tracked):
    w = tracked

    async def get(**params):
        result = await w.client.get(w.list_path, params=params)
        assert result.status_code == 200
        return result.json()

    for params in [
        {"q": "#7"},
        {"q": "%"},
        {"q": "EXAMPLEuser"},
        {"state": "open"},
        {"snapshot_state": "failed"},
        {"q": "fix", "state": "open"},
    ]:
        page = await get(**params)
        assert page["total"] == 1
        pr = page["items"][0]
        assert pr["number"] == 7 and pr["head_sha"] == "b" * 40 and pr["draft_count"] == 0
        assert pr["reason"] == "GitHub rate limit reached."
    assert (await get(snapshot_state="superseded"))["total"] == 0
    assert (await get(state="draft"))["items"][0]["reason"] == "draft"
    assert (await get(q="Acme/Demo"))["total"] == 2
    assert (await get(q="_"))["total"] == 0
    first, second = await get(limit=1), await get(limit=1, offset=1)
    assert first["total"] == second["total"] == 2
    assert first["items"][0]["id"] != second["items"][0]["id"]
    assert not (await get(offset=2))["items"]
    for params in [{"offset": -1}, {"limit": 101}, {"state": "unknown"}, {"q": "x" * 151}]:
        assert (await w.client.get(w.list_path, params=params)).status_code == 422
    async with w.sessions.begin() as db:
        row = await db.scalar(select(ChangeRequest).filter_by(id=w.pr))
        row.author_login = None
        row.login_erased = True
    assert not (await get(q="ExampleUser"))["items"]
    assert (await get(q="#7"))["items"][0]["author_login"] is None


async def test_detail_links_exact_repo_project_and_number_and_pages_independently(tracked):
    w = tracked
    async with w.sessions.begin() as db:
        for pid, repo, number, build in [
            (w.pid, "Acme/DEMO", 7, "one"),
            (w.pid, "acme/demo", 7, "two"),
            (w.pid, "other/demo", 7, "wrong-repo"),
            (w.pid, None, 7, "missing-repo"),
            (w.pid, "acme/demo", 8, "wrong-number"),
            (w.other, "acme/demo", 7, "wrong-project"),
        ]:
            db.add(Run(project_id=pid, ci_repo=repo, pr_number=number, build_number=build))
    url = f"{w.list_path}/{w.pr}"
    first = (await w.client.get(url, params={"limit": 1})).json()
    assert first["more_runs"] and first["more_snapshots"]
    second = (await w.client.get(url, params={"limit": 1, "run_offset": 1})).json()
    assert second["snapshots"] == first["snapshots"] and not second["more_runs"]
    assert {page["runs"][0]["build_number"] for page in (first, second)} == {"one", "two"}
    complete = (await w.client.get(url)).json()
    assert {s["state"] for s in complete["snapshots"]} == {"failed", "superseded"}
    assert len(complete["runs"]) == 2 and all("files" not in s for s in complete["snapshots"])
