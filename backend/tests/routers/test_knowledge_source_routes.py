"""``/api/v1/knowledge-sources``: a project's documents, their sync state and what administrators approve."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.models.postgres import (
    FeatureFlag,
    GenerationCaseSource,
    KnowledgeChunk,
    KnowledgeSource,
    KnowledgeSyncEvent,
    ManagedTestCase,
    ProjectActivityEvent,
    SettingsAuditLog,
    UserRole,
)
from app.worker import tasks
from tests.routers.deployed_app import deployed_app
from tests.routers.router_app import auth, database, make_project, make_user, save

SOURCES = "/api/v1/knowledge-sources"
DOMAINS, SPACES = f"{SOURCES}/governance/domain-allowlist", f"{SOURCES}/governance/confluence-spaces"
GUIDE = {"source_type": "internal_url", "title": "Checkout guide", "canonical_url": "https://docs.example.test/pay"}


@pytest.fixture
async def sessions():
    async with database(
        FeatureFlag, KnowledgeSource, KnowledgeSyncEvent, KnowledgeChunk, GenerationCaseSource, ManagedTestCase,
    ) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with deployed_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def team(sessions):
    """Two projects; knowledge grounding is switched on for the first one only."""
    ours, theirs = await make_project(sessions), await make_project(sessions)
    now = datetime.now(timezone.utc)
    await save(sessions, FeatureFlag(
        id=uuid.uuid4(), key="knowledge_rag", enabled_global=True, enabled_projects=[str(ours.id), str(theirs.id)],
        rollout_percent=100, created_at=now, updated_at=now))
    return {
        "ours": ours, "theirs": theirs,
        "engineer": await make_user(sessions, UserRole.QA_ENGINEER, ours),
        "viewer": await make_user(sessions, UserRole.VIEWER, ours),
        "outsider": await make_user(sessions, UserRole.QA_LEAD, theirs),
        "admin": await make_user(sessions, UserRole.ADMIN),
    }


def _source(project, title="Checkout guide", **values) -> KnowledgeSource:
    created = datetime.now(timezone.utc) - timedelta(days=30)
    return KnowledgeSource(**{
        "id": uuid.uuid4(), "project_id": project.id, "source_type": "internal_url", "title": title,
        "canonical_url": f"https://docs.example.test/{title}", "sync_status": "synced", "classification": "internal",
        "is_archived": False, "created_at": created, "updated_at": created, **values,
    })


async def _rows(sessions, model):
    async with sessions() as db:
        return (await db.execute(select(model))).scalars().all()


async def _add(client, person, project, **values):
    return await client.post(SOURCES, params={"project_id": str(project.id)}, json={**GUIDE, **values},
                             headers=auth(person))


# -- the list and one source -------------------------------------------------------------------------


async def test_the_list_holds_the_projects_live_sources_and_its_filters(client, sessions, team):
    ours = team["ours"]
    await save(sessions, _source(ours, "guide"), _source(ours, "broken", sync_status="failed"),
               _source(ours, "secret", classification="restricted"), _source(ours, "old", is_archived=True),
               _source(team["theirs"], "foreign"))

    async def _titles(**query):
        response = await client.get(SOURCES, params={"project_id": str(ours.id), **query}, headers=auth(team["viewer"]))
        assert response.status_code == 200, response.text
        return {s["title"] for s in response.json()["items"]}, response.json()["total"]

    assert await _titles() == ({"guide", "broken", "secret"}, 3)
    assert await _titles(include_archived=True) == ({"guide", "broken", "secret", "old"}, 4)
    assert await _titles(sync_status="failed") == ({"broken"}, 1)
    assert await _titles(classification="restricted") == ({"secret"}, 1)
    assert await _titles(source_type="jira_issue") == (set(), 0)
    page, total = await _titles(page=2, page_size=2)
    assert len(page) == 1 and total == 3


async def test_a_member_adds_a_source_and_the_feed_says_so(client, sessions, team):
    older = await save(sessions, _source(team["ours"], "older"))
    response = await _add(client, team["engineer"], team["ours"], classification="restricted")

    assert response.status_code == 201, response.text
    body = response.json()
    assert (body["title"], body["classification"], body["sync_status"], body["owner_id"]) == (
        "Checkout guide", "restricted", "pending", str(team["engineer"].id))
    (event,) = await _rows(sessions, ProjectActivityEvent)
    assert (event.event_type, event.project_id, event.context["source_type"]) == (
        "knowledge_source.added", team["ours"].id, "internal_url")
    for source_id, address in ((body["id"], GUIDE["canonical_url"]), (older.id, older.canonical_url)):
        read = await client.get(f"{SOURCES}/{source_id}", headers=auth(team["viewer"]))
        assert read.status_code == 200 and read.json()["canonical_url"] == address
    assert (await _add(client, team["engineer"], team["ours"])).status_code == 409  # the same document again


async def test_a_viewer_and_another_team_can_add_nothing(client, sessions, team):
    assert (await _add(client, team["viewer"], team["ours"])).status_code == 403
    assert (await _add(client, team["outsider"], team["ours"])).status_code == 403
    assert (await _add(client, team["engineer"], team["ours"], classification="top-secret")).status_code == 422
    assert await _rows(sessions, KnowledgeSource) == [] == await _rows(sessions, ProjectActivityEvent)


@pytest.mark.parametrize("method,suffix,body", [
    ("GET", "", None), ("PATCH", "", {"title": "Taken over"}), ("DELETE", "", None), ("POST", "/sync", None),
    ("GET", "/sync-history", None), ("GET", "/freshness", None),
])
async def test_another_teams_source_is_out_of_reach(client, sessions, team, method, suffix, body):
    source = await save(sessions, _source(team["ours"]))
    for source_id, expected in ((source.id, 403), (uuid.uuid4(), 404)):
        response = await client.request(method, f"{SOURCES}/{source_id}{suffix}", json=body,
                                        headers=auth(team["outsider"]))
        assert response.status_code == expected
    (kept,) = await _rows(sessions, KnowledgeSource)
    assert (kept.title, kept.is_archived, kept.sync_status) == ("Checkout guide", False, "synced")


async def test_a_source_is_renamed_without_touching_what_was_not_sent(client, sessions, team):
    source = await save(sessions, _source(team["ours"], classification="restricted"))
    url = f"{SOURCES}/{source.id}"

    renamed = await client.patch(url, json={"title": "Payments guide"}, headers=auth(team["engineer"]))

    assert renamed.status_code == 200, renamed.text
    assert (renamed.json()["title"], renamed.json()["classification"]) == ("Payments guide", "restricted")
    assert (await client.patch(url, json={"title": "Mine"}, headers=auth(team["viewer"]))).status_code == 403
    assert (await client.patch(url, json={"classification": "x"}, headers=auth(team["engineer"]))).status_code == 422
    (kept,) = await _rows(sessions, KnowledgeSource)
    assert (kept.title, kept.classification) == ("Payments guide", "restricted")


async def test_removing_a_source_archives_it_and_marks_the_cases_that_cite_it(client, sessions, team):
    source, other = _source(team["ours"]), _source(team["ours"], "other")
    cases = [ManagedTestCase(id=uuid.uuid4(), project_id=team["ours"].id, title=t, is_stale=False)
             for t in ("cites it", "cites another")]
    await save(sessions, source, other, *cases, *[
        GenerationCaseSource(id=uuid.uuid4(), batch_id=uuid.uuid4(), case_id=case.id, source_id=cited.id,
                             chunk_vector_id="v1", is_stale=False)
        for case, cited in zip(cases, (source, other))])
    url = f"{SOURCES}/{source.id}"

    assert (await client.delete(url, headers=auth(team["viewer"]))).status_code == 403
    assert (await client.delete(url, headers=auth(team["engineer"]))).status_code == 204

    assert {s.title: s.is_archived for s in await _rows(sessions, KnowledgeSource)} == {
        "Checkout guide": True, "other": False}
    assert {c.title: c.is_stale for c in await _rows(sessions, ManagedTestCase)} == {
        "cites it": True, "cites another": False}
    (event,) = await _rows(sessions, ProjectActivityEvent)
    assert (event.event_type, event.entity_label) == ("knowledge_source.removed", "Checkout guide")


# -- syncing ------------------------------------------------------------------------------------------------


@pytest.fixture
def queue(monkeypatch):
    box = SimpleNamespace(sent=[], down=False)

    def _apply(*_a, kwargs=None, task_id=None, **_options):
        if box.down:
            raise ConnectionError("broker down")
        box.sent.append(kwargs)
        return SimpleNamespace(id=task_id)

    monkeypatch.setattr(tasks.sync_knowledge_source, "apply_async", _apply)
    return box


async def test_a_sync_is_queued_or_says_the_queue_is_down(client, sessions, team, queue):
    source = await save(sessions, _source(team["ours"]))
    url = f"{SOURCES}/{source.id}/sync"

    queued = (await client.post(url, headers=auth(team["engineer"]))).json()
    queue.down = True
    failed = (await client.post(url, headers=auth(team["engineer"]))).json()

    assert queued["sync_status"] == "syncing" and queue.sent == [{"source_id": str(source.id)}]
    assert failed["sync_status"] == "failed"
    (row,) = await _rows(sessions, KnowledgeSource)
    assert (row.sync_status, row.sync_error) == ("failed", "Task queue unavailable")


async def test_an_archived_or_somebody_elses_restricted_source_is_not_synced(client, sessions, team, queue):
    archived = _source(team["ours"], "old", is_archived=True)
    restricted = _source(team["ours"], "secret", classification="restricted", owner_id=team["admin"].id)
    await save(sessions, archived, restricted)
    codes = [(await client.post(f"{SOURCES}/{s.id}/sync", headers=auth(team["engineer"]))).status_code
             for s in (archived, restricted)]
    assert codes == [400, 403] and queue.sent == []
    assert (await client.post(f"{SOURCES}/{archived.id}/sync", headers=auth(team["viewer"]))).status_code == 403


async def test_the_history_is_newest_first_and_belongs_to_one_source(client, sessions, team):
    source, other = _source(team["ours"]), _source(team["ours"], "other")
    start = datetime(2026, 11, 1, 8, 0, tzinfo=timezone.utc)
    await save(sessions, source, other, *[
        KnowledgeSyncEvent(id=uuid.uuid4(), source_id=s.id, project_id=s.project_id, trigger="manual", status=status,
                           content_changed=False, created_at=start + timedelta(hours=hour))
        for s, status, hour in ((source, "failed", 0), (source, "synced", 2), (source, "skipped", 1),
                                (other, "retrying", 3))])
    url = f"{SOURCES}/{source.id}/sync-history"

    async def _statuses(**query):
        return [e["status"] for e in (await client.get(url, params=query, headers=auth(team["viewer"]))).json()]

    assert await _statuses() == ["synced", "skipped", "failed"]
    assert await _statuses(limit=1) == ["synced"]


async def test_freshness_counts_live_chunks_and_says_since_when_a_source_is_stale(client, sessions, team):
    synced = datetime.now(timezone.utc) - timedelta(days=20)
    stale, fresh = _source(team["ours"], last_synced_at=synced), _source(
        team["ours"], "fresh", last_synced_at=datetime.now(timezone.utc))
    await save(sessions, stale, fresh, *[
        KnowledgeChunk(id=uuid.uuid4(), source_id=stale.id, project_id=stale.project_id, vector_id=uuid.uuid4().hex,
                       chunk_index=n, sync_version=1, is_active=n < 2) for n in range(3)])

    async def _read(source):
        return (await client.get(f"{SOURCES}/{source.id}/freshness", headers=auth(team["viewer"]))).json()

    old, new = await _read(stale), await _read(fresh)
    assert (old["is_stale"], old["active_chunk_count"], old["sync_event_count"]) == (True, 2, 0)
    limit = timedelta(hours=old["staleness_threshold_hours"])
    assert datetime.fromisoformat(old["stale_since"]) == synced + limit and old["hours_since_sync"] == 480.0
    assert (new["is_stale"], new["stale_since"], new["active_chunk_count"]) == (False, None, 0)


# -- what an administrator approves ------------------------------------------------------------------------------


async def test_only_an_approved_domain_can_be_added_once_there_is_a_list(client, sessions, team):
    admin, engineer = auth(team["admin"]), auth(team["engineer"])
    assert (await client.get(DOMAINS, headers=engineer)).json() == {"domains": []}
    assert (await client.put(DOMAINS, json={"domains": ["x.test"]}, headers=engineer)).status_code == 403

    saved = await client.put(DOMAINS, json={"domains": [" Wiki.example.test ", "wiki.example.test"]}, headers=admin)

    assert saved.json() == {"domains": ["wiki.example.test"]} == (await client.get(DOMAINS, headers=engineer)).json()
    refused = await _add(client, team["engineer"], team["ours"])
    assert refused.status_code == 422 and "docs.example.test" in refused.json()["detail"]
    assert (await _add(client, team["engineer"], team["ours"], canonical_url="https://wiki.example.test/pay")
            ).status_code == 201
    (audit,) = await _rows(sessions, SettingsAuditLog)
    assert (audit.setting_key, audit.action, audit.actor_id, audit.changed_fields) == (
        "knowledge_rag.domain_allowlist", "updated", team["admin"].id, ["domains"])


async def test_which_confluence_spaces_a_project_may_copy_is_an_administrators_decision(client, sessions, team):
    admin, ours, theirs = auth(team["admin"]), str(team["ours"].id), str(team["theirs"].id)
    page = {"source_type": "confluence_page", "canonical_url": "https://wiki.example.test/pages/7", "external_id": "7"}
    scope = {"default": ["eng"], "projects": {theirs: []}}
    for person in (team["engineer"], team["outsider"]):
        assert (await client.get(SPACES, headers=auth(person))).status_code == 403
        assert (await client.put(SPACES, json=scope, headers=auth(person))).status_code == 403
    assert (await client.get(SPACES, headers=admin)).json() == {"default": [], "projects": {}}
    refused = await _add(client, team["engineer"], team["ours"], **page)
    assert refused.status_code == 422 and "No Confluence space is approved" in refused.json()["detail"]

    saved = (await client.put(SPACES, json=scope, headers=admin)).json()

    assert saved == (await client.get(SPACES, headers=admin)).json() == {"default": ["ENG"], "projects": {theirs: []}}
    assert ours not in saved["projects"]
    assert (await _add(client, team["engineer"], team["ours"], **page)).status_code == 201  # the default applies
    assert (await _add(client, team["outsider"], team["theirs"], **page)).status_code == 422  # taken out of it
    (audit,) = await _rows(sessions, SettingsAuditLog)
    assert (audit.setting_key, audit.actor_id, set(audit.changed_fields)) == (
        "knowledge_rag.confluence_space_scope", team["admin"].id, {"default", "projects"})


async def test_a_connector_test_names_a_source_type_it_has_no_connector_for(client, team, monkeypatch):
    monkeypatch.setattr("app.routers.knowledge_sources.settings.AI_OFFLINE_MODE", False)
    url = f"{SOURCES}/connectors/test"
    assert (await client.post(url, json={"source_type": "wiki"}, headers=auth(team["viewer"]))).status_code == 403
    response = await client.post(url, json={"source_type": "wiki"}, headers=auth(team["engineer"]))
    assert response.status_code == 200
    assert response.json()["success"] is False and "wiki" in response.json()["error"]


async def test_every_route_is_off_while_the_feature_is_off(client, sessions, team):
    source = await save(sessions, _source(team["ours"]))
    async with sessions() as db:
        (await db.execute(select(FeatureFlag))).scalar_one().enabled_global = False
        await db.commit()
    headers = auth(team["engineer"])
    for response in (
        await client.get(SOURCES, params={"project_id": str(team["ours"].id)}, headers=headers),
        await _add(client, team["engineer"], team["ours"], canonical_url="https://docs.example.test/new"),
        await client.get(f"{SOURCES}/{source.id}/sync-history", headers=headers),
        await client.get(DOMAINS, headers=headers),
    ):
        assert response.status_code == 503
    assert len(await _rows(sessions, KnowledgeSource)) == 1
