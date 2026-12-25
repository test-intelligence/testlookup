"""Lists a team works from: the project's quarantine, the manifest its CI reads, and the evidence packs of releases.

Each holds the projects the caller can open and nothing else. The totals count everything that matches, not the page.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.models.postgres import (
    CanonicalTestCase,
    CompliancePack,
    Defect,
    FeatureFlag,
    FlakyQuarantineRequest,
    Release,
    RetentionHold,
    TestCase as CaseRow,
    TestRun as RunRow,
    UserRole,
)
from tests.routers.deployed_app import deployed_app
from tests.routers.router_app import auth, database, make_project, make_user, save

QUARANTINE, PACKS = "/api/v1/quarantine", "/api/v1/compliance-packs"
DAY = datetime(2026, 12, 1, tzinfo=timezone.utc)


@pytest.fixture
async def sessions():
    async with database(CanonicalTestCase, CompliancePack, Defect, FeatureFlag, FlakyQuarantineRequest, Release,
                        RetentionHold, RunRow, CaseRow) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with deployed_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def team(sessions):
    ours, also, theirs = [await make_project(sessions) for _ in range(3)]
    return SimpleNamespace(
        ours=ours, also=also, theirs=theirs, admin=await make_user(sessions, UserRole.ADMIN),
        lead=await make_user(sessions, UserRole.QA_LEAD, ours), viewer=await make_user(sessions, UserRole.VIEWER, ours, also))


# -- quarantine ----------------------------------------------------------------------------------------------------


def _request(project, name, status="QUARANTINED", minutes=0, **values):
    at = DAY + timedelta(minutes=minutes)
    return FlakyQuarantineRequest(**{
        "id": uuid.uuid4(), "project_id": project.id, "test_fingerprint": name, "test_name": name, "status": status,
        "detection_method": "pass_fail_ratio", "detected_at": at, "created_at": at, "updated_at": at, **values})


async def test_the_list_holds_the_projects_asked_about_and_counts_past_the_page(client, sessions, team):
    await save(sessions, _request(team.ours, "a"), _request(team.ours, "b", "RELEASED", 1),
               _request(team.ours, "c", "PROPOSED", 2), _request(team.also, "d", "PROPOSED", 3),
               _request(team.theirs, "e", "PROPOSED", 4))

    async def _listed(who=team.viewer, **params):
        answer = await client.get(QUARANTINE, params=params, headers=auth(who))
        return [row["test_name"] for row in answer.json()], int(answer.headers["X-Total-Count"])

    ours = {"project_id": str(team.ours.id)}
    assert await _listed(**ours) == (["c", "b", "a"], 3)
    assert await _listed(**ours, limit=1) == (["c"], 3)
    assert await _listed(**ours, status_filter=" proposed ") == (["c"], 1)
    assert await _listed(**ours, live_only=True) == (["c", "a"], 2)
    assert await _listed() == (["d", "c", "b", "a"], 4)
    assert await _listed(team.admin) == (["e", "d", "c", "b", "a"], 5)
    refused = await client.get(QUARANTINE, params={"status_filter": "gone"}, headers=auth(team.viewer))
    assert refused.status_code == 422 and "QUARANTINED" in refused.json()["detail"]
    theirs = await client.get(QUARANTINE, params={"project_id": str(team.theirs.id)}, headers=auth(team.viewer))
    assert theirs.status_code == 403


async def test_the_figures_of_one_project_leave_out_every_other(client, sessions, team):
    states = ("DETECTED", "PROPOSED", "QUARANTINED", "QUARANTINED", "RELEASED", "REJECTED", "EXPIRED")
    await save(sessions, *[_request(team.ours, f"t{n}", state) for n, state in enumerate(states)],
               _request(team.also, "x"), _request(team.theirs, "y"))
    url = f"{QUARANTINE}/stats"

    ours = (await client.get(url, params={"project_id": str(team.ours.id)}, headers=auth(team.viewer))).json()
    mine = (await client.get(url, headers=auth(team.viewer))).json()

    assert (ours["quarantined"], ours["proposed"], ours["released"], ours["total_live"]) == (2, 1, 1, 4)
    assert (mine["quarantined"], mine["total_live"]) == (3, 5)
    theirs = await client.get(url, params={"project_id": str(team.theirs.id)}, headers=auth(team.viewer))
    assert theirs.status_code == 403


async def test_a_request_that_does_not_exist_cannot_be_approved(client, team):
    answer = await client.post(f"{QUARANTINE}/{uuid.uuid4()}/approve", json={}, headers=auth(team.lead))
    assert (answer.status_code, answer.json()["detail"]) == (404, "Quarantine request not found")


async def test_ci_reads_what_is_quarantined_now_and_why(client, sessions, team):
    await save(
        sessions, _request(team.ours, "a", reviewer_notes="PAY-7 is open", rationale={"method": "bayesian"}),
        _request(team.ours, "b", "RE_QUARANTINED", rationale={"method": "bayesian"}), _request(team.ours, "c"),
        _request(team.ours, "d", detection_method=""), _request(team.ours, "e", "PROPOSED"),
        _request(team.ours, "f", "RELEASED"), _request(team.theirs, "g"),
        CanonicalTestCase(id=uuid.uuid4(), project_id=team.ours.id, test_suite_id=uuid.uuid4(), test_fingerprint="a",
                          test_name="a", class_name="CheckoutTest"))
    url, headers = f"/api/v1/projects/{team.ours.id}/quarantine/manifest", auth(team.viewer)
    assert (await client.get(url, headers=headers)).json()["entries"] == []  # nothing is enforced: every failure counts

    await save(sessions, FeatureFlag(id=uuid.uuid4(), key="flaky_auto_quarantine", enabled_global=True, rollout_percent=100))
    manifest = await client.get(url, headers=headers)

    assert [(entry["fingerprint"], entry["class_name"], entry["reason"]) for entry in manifest.json()["entries"]] == [
        ("a", "CheckoutTest", "PAY-7 is open"), ("b", None, "flaky (bayesian)"), ("c", None, "flaky (pass_fail_ratio)"),
        ("d", None, None)]
    tag = manifest.headers["ETag"]
    for asked, status in ((tag, 304), (f"W/{tag}", 304), (f'"old", {tag}', 304), ("*", 304), ('"old"', 200)):
        answer = await client.get(url, headers={**headers, "If-None-Match": asked})
        assert (answer.status_code, answer.headers["ETag"]) == (status, tag)
    assert (await client.get(url, headers=auth(await make_user(sessions, UserRole.VIEWER, team.theirs)))).status_code == 403


# -- evidence packs ----------------------------------------------------------------------------------------------------


def _pack(project, release, day, **values):
    return CompliancePack(**{
        "id": uuid.uuid4(), "project_id": project.id, "release_id": release and release.id, "minio_key": f"packs/{day}.zip",
        "manifest_sha256": f"{day:064d}", "file_count": day, "bytes": 1, "generated_at": DAY + timedelta(days=day),
        "retention_expires_at": datetime(2999, 1, 1, tzinfo=timezone.utc), **values})


@pytest.fixture
async def packs(sessions, team):
    releases = {name: Release(id=uuid.uuid4(), project_id=p.id, name=name, version="1", status="released")
                for name, p in (("ours", team.ours), ("empty", team.ours), ("also", team.also), ("theirs", team.theirs))}
    archived = await make_project(sessions, is_active=False)
    await save(sessions, *releases.values(), _pack(team.ours, releases["ours"], 1), _pack(team.ours, None, 2),
               _pack(team.ours, releases["ours"], 3, retention_expires_at=DAY), _pack(team.also, releases["also"], 4),
               _pack(team.theirs, releases["theirs"], 5), _pack(archived, None, 6))
    return releases


async def test_a_projects_packs_are_listed_newest_first_with_how_many_there_are(client, team, packs):
    async def _listed(who=team.viewer, **params):
        body = (await client.get(PACKS, params=params, headers=auth(who))).json()
        return [item["file_count"] for item in body["items"]], body["total"], body["items"]

    days, total, items = await _listed(project_id=str(team.ours.id))
    assert (days, total) == ([3, 2, 1], 3)
    assert [(item["release_name"], item["retired"]) for item in items] == [("ours", True), (None, False), ("ours", False)]
    assert "minio_key" not in items[0]
    assert (await _listed(project_id=str(team.ours.id), limit=1))[:2] == ([3], 3)
    assert (await _listed())[:2] == ([4, 3, 2, 1], 4)
    assert (await _listed(team.admin))[:2] == ([5, 4, 3, 2, 1], 5)  # the archived project's pack is left out
    theirs = await client.get(PACKS, params={"project_id": str(team.theirs.id)}, headers=auth(team.viewer))
    assert theirs.status_code == 403


async def test_a_releases_packs_say_what_holds_them(client, sessions, team, packs):
    url = "/api/v1/releases/{}/compliance-packs"
    await save(sessions, RetentionHold(
        id=uuid.uuid4(), project_id=team.ours.id, entity_type="release", entity_id=packs["ours"].id,
        reason="audit 2026", placed_at=DAY, placed_by_id=team.admin.id))

    held = (await client.get(url.format(packs["ours"].id), headers=auth(team.viewer))).json()

    assert [(pack["file_count"], [hold["reason"] for hold in pack["holds"]]) for pack in held] == [
        (3, ["audit 2026"]), (1, ["audit 2026"])]
    empty = await client.get(url.format(packs["empty"].id), headers=auth(team.viewer))
    assert (empty.status_code, empty.json()) == (200, [])
    assert (await client.get(url.format(packs["theirs"].id), headers=auth(team.viewer))).status_code in (403, 404)


async def test_no_pack_is_made_for_a_release_that_does_not_exist(client, sessions, team, packs):
    """The access check lets an administrator past without a look at the release, so the route looks for itself."""
    url = f"/api/v1/releases/{uuid.uuid4()}/compliance-pack"
    answers = [await client.post(url, json={}, headers=auth(who)) for who in (team.admin, team.lead, team.viewer)]
    assert [a.status_code for a in answers] == [404, 404, 403]
    assert {a.json()["detail"] for a in answers[:2]} == {"Release not found"}
    async with sessions() as db:
        assert len((await db.scalars(select(CompliancePack))).all()) == 6


async def test_a_pack_that_does_not_exist_is_neither_retired_nor_deleted(client, sessions, team, packs):
    unknown = uuid.uuid4()
    retired = await client.post(f"{PACKS}/{unknown}/retire", json={"confirmation_id": str(unknown), "reason": "not needed"},
                                headers=auth(team.admin))
    deleted = await client.delete(f"{PACKS}/{unknown}", headers=auth(team.admin))
    assert [(a.status_code, a.json()["detail"]) for a in (retired, deleted)] == [(404, "Compliance pack not found")] * 2
    async with sessions() as db:
        kept = (await db.scalars(select(CompliancePack))).all()
    assert len(kept) == 6
    assert (await client.delete(f"{PACKS}/{kept[0].id}", headers=auth(team.lead))).status_code == 403
