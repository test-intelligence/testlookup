"""``/api/v1/keys``: who may create a key and for whom, what a key may hand on, and which keys end together."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import bindparam, column, delete, event, insert, select, text, update
from sqlalchemy.dialects.postgresql import UUID as PG_UUID

from app.core.security import get_password_hash, hash_token
from app.models.postgres import ApiKey, IdentityEvent, IdentityEventType, ProjectActivityEvent, ProjectMember, User, UserRole
from app.models.schemas import ApiKeyCreate
from app.routers import api_keys as routes
from tests.routers.deployed_app import deployed_app
from tests.routers.router_app import auth, database, make_project, make_user, save

KEYS = "/api/v1/keys"
PARENT_ENDS = datetime(2099, 1, 1, tzinfo=timezone.utc)


@pytest.fixture
async def sessions():
    async with database() as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with deployed_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture(autouse=True)
def statements_sqlite_can_parse(monkeypatch):
    """The router's two hand-written statements, less the row lock and the alias before a RETURNING column."""
    uid = PG_UUID(as_uuid=True)
    parent = str(routes._MINTING_PARENT).replace("FOR NO KEY UPDATE", "")
    head, returned = str(routes._REVOKE_DESCENDANTS).split("RETURNING")
    revoke = f"{head} RETURNING {returned.replace('k.', '')}"
    monkeypatch.setattr(routes, "_MINTING_PARENT", text(parent).bindparams(bindparam("parent", type_=uid)))
    monkeypatch.setattr(routes, "_REVOKE_DESCENDANTS", text(revoke).bindparams(bindparam("root", type_=uid)).columns(
        column("id", uid), column("key_hash"), column("project_id", uid), column("name"), column("key_hint")))


def _key(owner, name, **values) -> ApiKey:
    """A stored key whose secret is its name."""
    return ApiKey(**{
        "id": uuid.uuid4(), "user_id": owner.id, "name": name, "key_hash": hash_token(name), "key_hint": "qai_xxxx...",
        "scopes": [], "is_active": True, "created_at": datetime.now(timezone.utc), **values,
    })


async def _names(sessions, active: bool | None = None) -> set[str]:
    async with sessions() as db:
        rows = (await db.execute(select(ApiKey.name, ApiKey.is_active))).all()
    return {name for name, is_active in rows if active is None or is_active is active}


async def _events(sessions, event_type):
    async with sessions() as db:
        return (await db.execute(select(IdentityEvent).where(IdentityEvent.event_type == event_type))).scalars().all()


# -- creating a key ---------------------------------------------------------------


async def test_a_new_key_works_at_once_and_its_secret_is_shown_only_once(client, sessions):
    user = await make_user(sessions, UserRole.QA_ENGINEER)

    response = await client.post(
        KEYS, headers=auth(user), json={"name": "laptop", "scopes": ["project:read", "", "project:read"], "expires_days": 7})

    assert response.status_code == 201, response.text
    body = response.json()
    raw = body["raw_key"]
    assert body["scopes"] == ["project:read"] and raw.startswith(body["key_hint"].rstrip("."))
    listed = await client.get(KEYS, headers={"X-API-Key": raw})
    assert [k["name"] for k in listed.json()] == ["laptop"] and raw not in listed.text
    async with sessions() as db:
        row = (await db.execute(select(ApiKey))).scalar_one()
    assert (row.key_hash, row.user_id, row.minted_by_key_id) == (hash_token(raw), user.id, None)
    assert timedelta(days=6, hours=23) < row.expires_at - row.created_at <= timedelta(days=7, minutes=1)
    [event] = await _events(sessions, IdentityEventType.API_KEY_CREATED)
    assert event.detail["key_id"] == str(row.id) and raw not in str(event.detail)


async def test_a_scope_that_limits_nothing_is_refused_instead_of_minted(client, sessions):
    user = await make_user(sessions, UserRole.QA_ENGINEER)
    response = await client.post(KEYS, headers=auth(user), json={"name": "ci", "scopes": ["project:read", "report:read"]})
    assert response.status_code == 422
    assert response.json()["detail"].startswith("Unknown API key scope(s): report:read. Valid scopes: ")
    assert await _names(sessions) == set()


async def test_a_viewer_and_an_ai_agent_get_no_key(client, sessions):
    sponsor = await make_user(sessions, UserRole.QA_LEAD)
    viewer = await make_user(sessions, UserRole.VIEWER)
    agent = await make_user(sessions, UserRole.QA_ENGINEER, principal_type="agent", sponsor_user_id=sponsor.id)
    assert (await client.post(KEYS, headers=auth(viewer), json={"name": "mine"})).status_code == 403
    assert (await client.post(KEYS, headers=auth(agent), json={"name": "mine"})).status_code == 401  # holds no session

    async with sessions() as db:  # nor with its own key, whatever role that key was given
        with pytest.raises(HTTPException) as refused:
            await routes.create_api_key(ApiKeyCreate(name="mine"), db=db, current_user=agent)
        await db.commit()
    assert refused.value.status_code == 403 and "AI agent" in refused.value.detail
    assert await _names(sessions) == set()


async def test_only_an_administrator_creates_keys_for_other_people_or_for_a_project(client, sessions):
    project = await make_project(sessions)
    lead = await make_user(sessions, UserRole.QA_LEAD, project)
    admin, person = await make_user(sessions, UserRole.ADMIN), await make_user(sessions, UserRole.VIEWER)
    for_person = {"name": "for them", "target_user_id": str(person.id)}
    for_project = {"name": "for ci", "project_id": str(project.id)}

    for body in (for_person, for_project):
        refused = await client.post(KEYS, headers=auth(lead), json=body)
        assert refused.status_code == 403 and "Only an administrator" in refused.json()["detail"]
    assert await _names(sessions) == set()

    for body in (for_person, for_project):
        assert (await client.post(KEYS, headers=auth(admin), json=body)).status_code == 201
    async with sessions() as db:
        owners = dict((await db.execute(select(ApiKey.name, ApiKey.user_id))).all())
        feed = (await db.execute(select(ProjectActivityEvent.project_id, ProjectActivityEvent.event_type))).all()
    assert owners == {"for them": person.id, "for ci": admin.id}
    assert [tuple(row) for row in feed] == [(project.id, "api_key.created")]


async def test_an_administrator_cannot_name_a_missing_target_or_an_agent(client, sessions):
    admin = await make_user(sessions, UserRole.ADMIN)
    agent = await make_user(sessions, UserRole.AGENT, principal_type="agent", sponsor_user_id=admin.id)
    for body, status, words in (
        ({"target_user_id": str(uuid.uuid4())}, 404, "Target user not found"),
        ({"project_id": str(uuid.uuid4())}, 404, "Project not found"),
        ({"target_user_id": str(agent.id)}, 422, "agent-principals"),
    ):
        response = await client.post(KEYS, headers=auth(admin), json={"name": "ci", **body})
        assert response.status_code == status and words in response.json()["detail"]
    assert await _names(sessions) == set()


# -- a key creating a key --------------------------------------------------------------


@pytest.mark.parametrize("max_days", [0, 90])
async def test_a_project_key_can_rotate_but_cannot_change_its_owner_project_scopes_or_expiry(
    client, sessions, monkeypatch, max_days,
):
    monkeypatch.setattr(routes.settings, "API_KEY_MAX_LIFETIME_DAYS", max_days)
    project, other = await make_project(sessions), await make_project(sessions)
    owner = await make_user(sessions, UserRole.QA_ENGINEER, project, other)
    admin = await make_user(sessions, UserRole.ADMIN)
    scopes = ["project:write", "stream:write"]
    parent = await client.post(KEYS, headers=auth(admin), json={
        "name": "pipeline", "project_id": str(project.id), "target_user_id": str(owner.id),
        "scopes": scopes, "expires_days": 30,
    })
    assert parent.status_code == 201
    headers = {"X-API-Key": parent.json()["raw_key"]}
    for name, fields in (
        ("implicit", {}),
        ("explicit", {"project_id": str(project.id)}),
        ("narrower", {"target_user_id": str(owner.id), "scopes": ["stream:write"], "expires_days": 5}),
    ):
        made = await client.post(KEYS, headers=headers, json={"name": name, **fields})
        assert made.status_code == 201, made.text
        child = made.json()
        assert child["project_id"] == str(project.id)
        assert child["scopes"] == fields.get("scopes", scopes)
        if name == "narrower":
            assert child["expires_at"] < parent.json()["expires_at"]
        else:
            assert child["expires_at"] == parent.json()["expires_at"]

    for fields in (
        {"project_id": str(other.id)}, {"target_user_id": str(admin.id)},
        {"scopes": ["project:admin"]}, {"scopes": []}, {"expires_days": 31},
    ):
        response = await client.post(KEYS, headers=headers, json={"name": "refused", **fields})
        assert response.status_code == 403, fields
    unbound = await save(sessions, _key(owner, "unbound"))
    for credential in (auth(owner), {"X-API-Key": unbound.name}):
        response = await client.post(KEYS, headers=credential, json={"name": "refused", "project_id": str(project.id)})
        assert response.status_code == 403
    async with sessions() as db:
        children = (await db.scalars(select(ApiKey).where(ApiKey.minted_by_key_id == uuid.UUID(parent.json()["id"])))).all()
    assert {k.name for k in children} == {"implicit", "explicit", "narrower"}
    assert all(k.user_id == owner.id and k.project_id == project.id for k in children)
    assert "refused" not in await _names(sessions)


@pytest.mark.parametrize("change", ["instance demotion", "project demotion", "membership ended"])
async def test_project_key_rotation_requires_current_qa_engineer_authority(client, sessions, change):
    project = await make_project(sessions)
    owner = await make_user(sessions, UserRole.QA_ENGINEER, project)
    await save(sessions, _key(owner, "ci", project_id=project.id, scopes=["stream:write"]))
    async with sessions.begin() as db:
        if change == "instance demotion":
            await db.execute(update(User).where(User.id == owner.id).values(role=UserRole.TESTER.value))
        elif change == "project demotion":
            await db.execute(update(ProjectMember).where(ProjectMember.user_id == owner.id).values(role=UserRole.TESTER.value))
        else:
            await db.execute(delete(ProjectMember).where(ProjectMember.user_id == owner.id))
    response = await client.post(KEYS, headers={"X-API-Key": "ci"}, json={"name": "replacement"})
    assert response.status_code == 403
    assert await _names(sessions) == {"ci"}


async def test_a_scoped_key_hands_on_no_more_than_it_holds(client, sessions):
    user = await make_user(sessions, UserRole.QA_ENGINEER)
    parent = await save(sessions, _key(user, "ci", scopes=["stream:write", "project:write"], expires_at=PARENT_ENDS))
    headers = {"X-API-Key": "ci"}

    for body, words in (
        ({"scopes": []}, "cannot create a full-access key"),
        ({"scopes": ["stream:write", "project:admin"]}, "does not hold: project:admin"),
    ):
        response = await client.post(KEYS, headers=headers, json={"name": "wider", **body})
        assert response.status_code == 403 and words in response.json()["detail"].replace("  ", " ")
    assert await _names(sessions) == {"ci"}

    same = await client.post(KEYS, headers=headers, json={"name": "rotated"})
    fewer = await client.post(KEYS, headers=headers, json={"name": "narrow", "scopes": ["stream:write"], "expires_days": 30})
    assert (same.status_code, same.json()["scopes"]) == (201, ["stream:write", "project:write"])
    assert datetime.fromisoformat(same.json()["expires_at"]) == PARENT_ENDS
    assert fewer.json()["scopes"] == ["stream:write"] and datetime.fromisoformat(fewer.json()["expires_at"]) < PARENT_ENDS
    async with sessions() as db:
        parents = set((await db.execute(select(ApiKey.minted_by_key_id).where(ApiKey.id != parent.id))).scalars())
    assert parents == {parent.id}


async def test_a_key_cannot_create_one_that_outlives_it(client, sessions):
    user = await make_user(sessions, UserRole.QA_ENGINEER)
    await save(sessions, _key(user, "short", expires_at=datetime.now(timezone.utc) + timedelta(days=2)))
    response = await client.post(KEYS, headers={"X-API-Key": "short"}, json={"name": "longer", "expires_days": 3})
    assert response.status_code == 403 and "may not outlive it" in response.json()["detail"]
    assert await _names(sessions) == {"short"}


async def test_a_key_revoked_while_it_was_creating_one_creates_nothing(client, sessions, monkeypatch):
    """The revoke commits after the key authenticated and before the new row is written."""
    user = await make_user(sessions, UserRole.QA_ENGINEER)
    await save(sessions, _key(user, "leaked"))
    lock = routes._lock_active_minting_parent

    async def _revoked_first(db, parent_id):  # SQLite would hide another session's commit from this one
        await db.execute(update(ApiKey).where(ApiKey.id == parent_id).values(is_active=False))
        await lock(db, parent_id)

    monkeypatch.setattr(routes, "_lock_active_minting_parent", _revoked_first)
    response = await client.post(KEYS, headers={"X-API-Key": "leaked"}, json={"name": "replacement"})
    assert response.status_code == 401 and response.json()["detail"] == "This API key has been revoked"
    assert await _names(sessions) == {"leaked"}


# -- listing --------------------------------------------------------------------------------


async def test_people_list_their_own_live_keys_and_an_administrator_a_projects(client, sessions):
    project = await make_project(sessions)
    admin = await make_user(sessions, UserRole.ADMIN)
    ann, ben = await make_user(sessions, UserRole.QA_ENGINEER, project), await make_user(sessions, UserRole.QA_LEAD, project)
    await save(
        sessions, _key(ann, "ann", project_id=project.id), _key(ann, "ann-old", is_active=False),
        _key(ben, "ben", project_id=project.id), _key(admin, "admin"),
    )

    async def _listed(user, query=""):
        return {k["name"] for k in (await client.get(KEYS + query, headers=auth(user))).json()}

    assert await _listed(ann) == {"ann"} and await _listed(admin) == {"admin"}
    assert await _listed(admin, f"?project_id={project.id}") == {"ann", "ben"}
    assert await _listed(ben, f"?project_id={project.id}") == {"ben"}  # a lead's filter does not widen the list


# -- revoking ---------------------------------------------------------------------------------


async def _family(sessions, project, owner, stranger):
    """root > child > (dormant) > orphan; ``sibling`` and ``theirs`` are not below root."""
    root = _key(owner, "root", project_id=project.id)
    child = _key(owner, "child", minted_by_key_id=root.id, project_id=project.id)
    dormant = _key(stranger, "dormant", minted_by_key_id=child.id, is_active=False)
    orphan = _key(stranger, "orphan", minted_by_key_id=dormant.id)
    await save(sessions, root, child, dormant, orphan, _key(owner, "sibling"), _key(stranger, "theirs"))
    return root, child


async def test_listing_counts_active_descendants_without_revealing_other_owners_keys(client, sessions):
    project = await make_project(sessions)
    owner = await make_user(sessions, UserRole.QA_ENGINEER, project)
    stranger = await make_user(sessions, UserRole.QA_ENGINEER)
    await _family(sessions, project, owner, stranger)
    response = await client.get(KEYS, headers=auth(owner))
    assert response.status_code == 200
    assert {key["name"]: key["active_descendants"] for key in response.json()} == {
        "root": 2, "child": 1, "sibling": 0,
    }


async def test_a_cycle_in_key_history_never_counts_the_root_or_any_other_key_twice(client, sessions):
    owner = await make_user(sessions, UserRole.QA_ENGINEER)
    root = await save(sessions, _key(owner, "root"))
    child = await save(sessions, _key(owner, "child", minted_by_key_id=root.id))
    async with sessions.begin() as db:
        await db.execute(update(ApiKey).where(ApiKey.id == root.id).values(minted_by_key_id=child.id))
    response = await client.get(KEYS, headers=auth(owner))
    assert response.status_code == 200
    assert {key["name"]: key["active_descendants"] for key in response.json()} == {"root": 1, "child": 1}


async def test_revoking_a_key_ends_every_key_made_from_it_and_no_other(client, sessions):
    project = await make_project(sessions)
    owner, stranger = await make_user(sessions, UserRole.QA_ENGINEER, project), await make_user(sessions, UserRole.QA_ENGINEER)
    root, child = await _family(sessions, project, owner, stranger)

    assert (await client.delete(f"{KEYS}/{root.id}", headers=auth(owner))).status_code == 204

    assert await _names(sessions, active=True) == {"sibling", "theirs"}
    assert (await client.get(KEYS, headers={"X-API-Key": "orphan"})).status_code == 401
    async with sessions() as db:
        feed = (await db.execute(select(ProjectActivityEvent.entity_id, ProjectActivityEvent.context))).all()
    assert {str(entity) for entity, _context in feed} == {str(root.id), str(child.id)}
    assert [c.get("cascade_from") for e, c in feed if str(e) == str(child.id)] == [str(root.id)]
    [event] = await _events(sessions, IdentityEventType.API_KEY_REVOKED)
    assert event.detail["revoked_descendants"] == 2 and event.detail["owner_username"] == owner.username


async def test_a_key_made_while_the_key_it_came_from_is_ending_ends_too(client, sessions):
    owner = await make_user(sessions, UserRole.QA_ENGINEER)
    root = _key(owner, "root")
    child = await save(sessions, _key(owner, "child", minted_by_key_id=root.id), root)
    late = [{"id": uuid.uuid4(), "user_id": owner.id, "name": "late", "key_hash": hash_token("late"), "key_hint": "x",
             "scopes": [], "is_active": True, "minted_by_key_id": child.id, "created_at": datetime.now(timezone.utc)}]

    @event.listens_for(sessions.kw["bind"].sync_engine, "after_cursor_execute")
    def _mint(connection, _cursor, statement, *_rest):  # another request's commit, seen by the next statement
        if "WITH RECURSIVE" in statement and late:
            connection.execute(insert(ApiKey.__table__), [late.pop()])

    assert (await client.delete(f"{KEYS}/{root.id}", headers=auth(owner))).status_code == 204

    assert await _names(sessions) == {"root", "child", "late"} and await _names(sessions, active=True) == set()
    [revoked] = await _events(sessions, IdentityEventType.API_KEY_REVOKED)
    assert revoked.detail["revoked_descendants"] == 2


async def test_a_person_cannot_revoke_someone_elses_key_and_a_missing_key_is_404(client, sessions):
    owner, other = await make_user(sessions, UserRole.QA_ENGINEER), await make_user(sessions, UserRole.QA_LEAD)
    key = await save(sessions, _key(owner, "mine"))
    assert (await client.delete(f"{KEYS}/{key.id}", headers=auth(other))).status_code == 403
    assert (await client.delete(f"{KEYS}/{uuid.uuid4()}", headers=auth(other))).status_code == 404
    assert await _names(sessions, active=True) == {"mine"}


async def test_a_stream_key_may_retire_itself_but_no_other_key_of_its_owner(client, sessions):
    owner = await make_user(sessions, UserRole.QA_ENGINEER)
    await save(sessions, _key(owner, "stream", scopes=["stream:write"]), _key(owner, "admin", scopes=["project:admin"]))
    async with sessions() as db:
        ids = dict((await db.execute(select(ApiKey.name, ApiKey.id))).all())

    refused = await client.delete(f"{KEYS}/{ids['admin']}", headers={"X-API-Key": "stream"})
    assert refused.status_code == 403 and await _names(sessions, active=True) == {"stream", "admin"}

    assert (await client.delete(f"{KEYS}/{ids['stream']}", headers={"X-API-Key": "stream"})).status_code == 204
    assert await _names(sessions, active=True) == {"admin"}


# -- "end my keys too" -----------------------------------------------------------------------------


@pytest.mark.parametrize("path,body", [
    ("/api/v1/auth/logout?all=true", None),
    ("/api/v1/auth/change-password", {"current_password": "the phrase used before 41", "new_password": "the phrase after 42"}),
])
async def test_ending_every_session_ends_the_persons_keys_only_when_asked(client, sessions, path, body):
    phrase = "the phrase used before 41"
    project = await make_project(sessions)
    owner = await make_user(sessions, UserRole.QA_ENGINEER, project, hashed_password=get_password_hash(phrase))
    stranger = await make_user(sessions, UserRole.QA_ENGINEER)
    await _family(sessions, project, owner, stranger)

    async def _end(asked: bool):
        url = path + ("&revoke_api_keys=true" if asked and body is None else "")
        payload = None if body is None else {**body, "revoke_api_keys": asked}
        return (await client.post(url, headers=auth(owner), json=payload)).status_code

    assert await _end(asked=False) == 204
    assert await _names(sessions, active=True) == {"root", "child", "orphan", "sibling", "theirs"}

    async with sessions() as db:
        (await db.get(type(owner), owner.id)).hashed_password = get_password_hash(phrase)
        await db.commit()
    assert await _end(asked=True) == 204

    assert await _names(sessions, active=True) == {"theirs"}
    async with sessions() as db:
        counts = [d.get("api_keys_revoked") for d in (await db.execute(select(IdentityEvent.detail))).scalars() if d]
    assert 4 in counts  # root, child, orphan and sibling, once each
