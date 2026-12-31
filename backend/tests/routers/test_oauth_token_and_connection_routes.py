"""``/api/v1/oauth``: what a token is exchanged for, where it works, what it may do, and everything that ends it."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select, update
from starlette.requests import Request

from app.core import credential_context, deps
from app.core.config import settings
from app.core.security import get_password_hash, hash_token
from app.models.postgres import (
    AccessAuditLog,
    ApiKey,
    FeatureFlag,
    IdentityEvent,
    IdentityEventType,
    InstanceRetentionPolicy,
    KnowledgeSource,
    KnowledgeSyncEvent,
    OAuthAuthorizationCode,
    OAuthClient,
    OAuthGrant,
    OAuthToken,
    ProjectMember,
    ProjectRetentionPolicy,
    ServiceOwnershipRule,
    User,
    UserRole,
)
from app.services import user_lockout
from app.services.oauth import connections, proof
from tests.routers.deployed_app import deployed_app
from tests.routers.oauth_flow import (
    CALLBACK,
    CLIENT,
    OAUTH,
    OTHER_RESOURCE,
    RESOURCE,
    SHARED,
    TABLES,
    VERIFIER,
    answer_in,
    connect,
    decide,
    exchange,
    introspect,
    publish,
    renew,
    review,
    through_mcp,
    turn_on,
)
from tests.routers.router_app import auth, database, make_project, make_user, save

PROJECTS = "/api/v1/projects"
SOURCES = "/api/v1/knowledge-sources"
PASSWORD = "correct-horse-battery"


@pytest.fixture
async def sessions():
    async with database(
        *TABLES, FeatureFlag, InstanceRetentionPolicy, KnowledgeSource, KnowledgeSyncEvent, ProjectRetentionPolicy,
        ServiceOwnershipRule,
    ) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    turn_on(monkeypatch)
    publish(monkeypatch)
    async with deployed_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def project(sessions):
    return await make_project(sessions, name="Checkout")


@pytest.fixture
async def person(sessions, project):
    return await make_user(sessions, UserRole.QA_ENGINEER, project, hashed_password=get_password_hash(PASSWORD))


async def _all(sessions, model) -> list:
    async with sessions() as db:
        return list((await db.execute(select(model))).scalars())


async def _set(sessions, model, **values) -> None:
    async with sessions() as db:
        await db.execute(update(model).values(**values))
        await db.commit()


async def _events(sessions, kind) -> list[IdentityEvent]:
    return [event for event in await _all(sessions, IdentityEvent) if event.event_type == kind]


async def _reads(client, tokens, **changes) -> int:
    """The status of an ordinary read made with the access token, as the MCP server would send it."""
    return (await client.get(PROJECTS, headers=through_mcp(tokens["access_token"], **changes))).status_code


async def _code(client, person, project, **changes) -> str:
    return answer_in(await decide(client, person, project, **changes))["code"]


# -- the code ---------------------------------------------------------------------


async def test_a_code_becomes_a_connection_whose_tokens_are_kept_only_as_hashes(client, sessions, person, project):
    response = await exchange(client, await _code(client, person, project, scopes=("project:read", "ai")))

    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert (body["token_type"], body["scope"], body["expires_in"]) == ("Bearer", "project:read ai", 30 * 60)
    [grant] = await _all(sessions, OAuthGrant)
    assert (grant.user_id, grant.project_id, grant.resource, grant.scopes) == (
        person.id, project.id, RESOURCE, ["project:read", "ai"])
    assert grant.expires_at - grant.approved_at == timedelta(days=90)
    stored = {token.kind: token for token in await _all(sessions, OAuthToken)}
    assert stored["access"].token_hash == hash_token(body["access_token"])
    assert stored["refresh"].token_hash == hash_token(body["refresh_token"])
    assert stored["access"].expires_at - stored["access"].issued_at == timedelta(minutes=30)
    assert stored["refresh"].expires_at - stored["refresh"].issued_at == timedelta(days=30)


@pytest.mark.parametrize(
    "changes, error",
    [
        ({"code_verifier": "w" * 64}, "invalid_grant"),
        ({"code_verifier": None}, "invalid_grant"),
        ({"code_verifier": "short"}, "invalid_grant"),
        ({"client_id": "https://assistant.example/oauth/other.json"}, "invalid_grant"),
        ({"client_id": None}, "invalid_grant"),
        ({"redirect_uri": f"{CALLBACK}/"}, "invalid_grant"),
        ({"redirect_uri": None}, "invalid_grant"),
        ({"resource": OTHER_RESOURCE}, "invalid_target"),
        ({"grant_type": "password"}, "unsupported_grant_type"),
        ({"grant_type": "client_credentials"}, "unsupported_grant_type"),
        ({"grant_type": None}, "unsupported_grant_type"),
        ({"code": "tlac_unknown"}, "invalid_grant"),
        ({"code": None}, "invalid_grant"),
        ({"code": "x" * 3000}, "invalid_request"),
    ],
)
async def test_a_code_presented_by_anyone_or_anywhere_else_is_refused(client, sessions, person, project, changes, error):
    code = await _code(client, person, project)

    refused = await exchange(client, changes.get("code", code), **{k: v for k, v in changes.items() if k != "code"})

    assert (refused.status_code, refused.json()["error"]) == (400, error), refused.text
    assert await _all(sessions, OAuthGrant) == []


async def test_a_code_lasts_sixty_seconds(client, sessions, person, project):
    code = await _code(client, person, project)
    await _set(sessions, OAuthAuthorizationCode, expires_at=datetime.now(timezone.utc))

    assert (await exchange(client, code)).json()["error"] == "invalid_grant"


async def test_a_code_used_twice_ends_the_connection_it_opened(client, sessions, person, project):
    code = await _code(client, person, project)
    tokens = (await exchange(client, code)).json()
    assert await _reads(client, tokens) == 200

    again = await exchange(client, code)

    assert again.json()["error"] == "invalid_grant"
    assert await _reads(client, tokens) == 401
    assert (await renew(client, tokens["refresh_token"])).json()["error"] == "invalid_grant"
    [event] = await _events(sessions, IdentityEventType.OAUTH_REPLAY_DETECTED)
    assert event.detail["reason"] == connections.ENDED_CODE_REPLAY
    await exchange(client, code)
    assert len(await _events(sessions, IdentityEventType.OAUTH_REPLAY_DETECTED)) == 1, "a stranger cannot fill the log"


@pytest.mark.parametrize("change", ["deactivated", "left the project", "client disabled", "password reset"])
async def test_a_code_is_void_when_something_changed_after_the_approval(client, sessions, person, project, change):
    code = await _code(client, person, project)
    async with sessions() as db:
        if change == "deactivated":
            await db.execute(update(User).where(User.id == person.id).values(is_active=False))
        elif change == "left the project":
            await db.execute(ProjectMember.__table__.delete().where(ProjectMember.user_id == person.id))
        elif change == "client disabled":
            await db.execute(update(OAuthClient).values(is_active=False))
        else:
            await connections.end_connections_of_person(db, person.id, reason=connections.ENDED_PASSWORD_CHANGED)
        await db.commit()

    assert (await exchange(client, code)).json()["error"] == "invalid_grant"
    assert await _all(sessions, OAuthGrant) == []


# -- the refresh ------------------------------------------------------------------


async def test_a_refresh_replaces_both_tokens_and_the_old_refresh_token_then_ends_everything(
    client, sessions, person, project
):
    first = await connect(client, person, project)
    second = (await renew(client, first["refresh_token"])).json()
    assert second["access_token"] != first["access_token"] and second["refresh_token"] != first["refresh_token"]
    assert await _reads(client, second) == 200

    replayed = await renew(client, first["refresh_token"])

    assert (replayed.status_code, replayed.json()["error"]) == (400, "invalid_grant")
    assert await _reads(client, second) == 401, "the copy and the original stop together"
    assert (await renew(client, second["refresh_token"])).json()["error"] == "invalid_grant"
    [grant] = await _all(sessions, OAuthGrant)
    assert grant.revoked_reason == connections.ENDED_REFRESH_REPLAY


async def test_a_refresh_can_narrow_the_access_token_and_never_widen_it(client, sessions, person, project):
    tokens = await connect(client, person, project, scopes=("project:read", "project:write"))

    wider = await renew(client, tokens["refresh_token"], scope="project:read project:write ai")
    narrower = (await renew(client, tokens["refresh_token"], scope="project:read")).json()
    whole_again = (await renew(client, narrower["refresh_token"])).json()

    assert wider.json()["error"] == "invalid_scope"
    assert narrower["scope"] == "project:read"
    assert whole_again["scope"] == "project:read project:write", "the connection itself did not change"


@pytest.mark.parametrize(
    "changes, error",
    [({"client_id": "https://assistant.example/oauth/other.json"}, "invalid_grant"), ({"client_id": None}, "invalid_grant"),
     ({"resource": OTHER_RESOURCE}, "invalid_target")],
)
async def test_a_refresh_by_another_client_or_for_another_server_is_refused(client, person, project, changes, error):
    tokens = await connect(client, person, project)

    refused = await renew(client, tokens["refresh_token"], **changes)

    assert refused.json()["error"] == error
    assert (await renew(client, tokens["refresh_token"])).status_code == 200, "a wrong attempt costs the owner nothing"


async def test_a_token_of_one_kind_is_not_accepted_as_the_other(client, person, project):
    tokens = await connect(client, person, project)

    assert (await renew(client, tokens["access_token"])).json()["error"] == "invalid_grant"
    assert (await client.get(PROJECTS, headers=through_mcp(tokens["refresh_token"]))).status_code == 401
    # The MCP server asks about whatever a caller presents, so this is where a refresh token would slip in.
    assert (await introspect(client, tokens["refresh_token"])).json() == {"active": False}
    assert (await introspect(client, tokens["access_token"])).json()["active"] is True


async def test_no_token_outlives_the_connection(client, sessions, person, project):
    tokens = await connect(client, person, project)
    ends = datetime.now(timezone.utc) + timedelta(minutes=10)
    await _set(sessions, OAuthGrant, expires_at=ends)

    renewed = (await renew(client, tokens["refresh_token"])).json()

    assert renewed["expires_in"] <= 600
    assert max(token.expires_at for token in await _all(sessions, OAuthToken) if token.replaced_at is None
               and token.token_hash in {hash_token(renewed["access_token"]), hash_token(renewed["refresh_token"])}) <= ends
    await _set(sessions, OAuthGrant, expires_at=datetime.now(timezone.utc))
    assert await _reads(client, renewed) == 401
    assert (await renew(client, renewed["refresh_token"])).json()["error"] == "invalid_grant"


@pytest.mark.parametrize("change", ["deactivated", "left the project", "client disabled"])
async def test_a_refresh_is_refused_when_the_person_or_the_client_may_no_longer(client, sessions, person, project, change):
    tokens = await connect(client, person, project)
    async with sessions() as db:
        if change == "deactivated":
            await db.execute(update(User).where(User.id == person.id).values(is_active=False))
        elif change == "left the project":
            await db.execute(ProjectMember.__table__.delete().where(ProjectMember.user_id == person.id))
        else:
            await db.execute(update(OAuthClient).values(is_active=False))
        await db.commit()

    assert (await renew(client, tokens["refresh_token"])).json()["error"] == "invalid_grant"
    assert await _reads(client, tokens) == 401


# -- where an access token works --------------------------------------------------


async def test_a_token_opens_the_api_only_with_the_mcp_servers_proof(client, person, project):
    raw = (await connect(client, person, project))["access_token"]
    bearer = {"Authorization": f"Bearer {raw}"}
    good = through_mcp(raw)
    minutes = 60.0
    now = datetime.now(timezone.utc).timestamp()

    refused = {
        "no proof": bearer,
        "only the address": {**bearer, proof.RESOURCE_HEADER: RESOURCE},
        "another secret": through_mcp(raw, shared="x" * 40),
        "an old proof": through_mcp(raw, now=now - 6 * minutes),
        "a proof from the future": through_mcp(raw, now=now + 6 * minutes),
        "another MCP server": through_mcp(raw, resource=OTHER_RESOURCE),
        "a server that is not configured": through_mcp(raw, resource="https://unlisted.example/mcp"),
        "a proof for another token": {**bearer, **{k: v for k, v in through_mcp("tlat_other").items() if k != "Authorization"}},
        "a proof moved to another server": {**good, proof.RESOURCE_HEADER: OTHER_RESOURCE},
        "as an API key": {"X-API-Key": raw},
        "an unknown token": through_mcp("tlat_unknown"),
    }

    assert (await client.get(PROJECTS, headers=good)).status_code == 200
    assert (await client.get(PROJECTS, headers=through_mcp(raw, now=now - 4 * minutes))).status_code == 200
    for name, headers in refused.items():
        answer = await client.get(PROJECTS, headers=headers)
        assert answer.status_code == 401, (name, answer.text)
        assert raw not in answer.text


async def test_the_previous_secret_is_accepted_while_it_is_being_replaced(client, person, project, monkeypatch):
    tokens = await connect(client, person, project)
    monkeypatch.setattr(settings, "MCP_OAUTH_RESOURCE_SECRET", "n" * 40)
    assert await _reads(client, tokens) == 401

    monkeypatch.setattr(settings, "MCP_OAUTH_RESOURCE_SECRET_PREVIOUS", SHARED)

    assert await _reads(client, tokens) == 200
    assert await _reads(client, tokens, shared="n" * 40) == 200


async def test_an_expired_token_is_refused(client, sessions, person, project):
    tokens = await connect(client, person, project)
    await _set(sessions, OAuthToken, expires_at=datetime.now(timezone.utc))

    assert await _reads(client, tokens) == 401
    assert (await introspect(client, tokens["access_token"])).json() == {"active": False}


@pytest.mark.parametrize(
    "name, value, error",
    [("MCP_OAUTH_RESOURCES", OTHER_RESOURCE, "invalid_target"),
     ("MCP_OAUTH_CLIENT_ID_HOSTS", "elsewhere.example", "invalid_grant")],
)
async def test_what_the_operator_no_longer_lists_gets_no_new_token(client, person, project, monkeypatch, name, value, error):
    tokens = await connect(client, person, project)
    waiting = answer_in(await decide(client, person, project))["code"]

    monkeypatch.setattr(settings, name, value)

    assert (await renew(client, tokens["refresh_token"])).json()["error"] == error
    assert (await exchange(client, waiting)).json()["error"] == error


@pytest.mark.parametrize(
    "name, value",
    [("MCP_OAUTH_ENABLED", False), ("MCP_OAUTH_RESOURCES", OTHER_RESOURCE),
     ("MCP_OAUTH_CLIENT_ID_HOSTS", "elsewhere.example"), ("MCP_OAUTH_SCOPES", "project:read")],
)
async def test_a_setting_the_operator_takes_back_applies_to_the_next_request(client, person, project, monkeypatch, name, value):
    tokens = await connect(client, person, project, scopes=("project:read", "ai"))
    assert await _reads(client, tokens) == 200

    monkeypatch.setattr(settings, name, value)

    if name == "MCP_OAUTH_SCOPES":  # the connection stays, with what is still offered
        assert await _reads(client, tokens) == 200
        assert (await introspect(client, tokens["access_token"])).json()["scope"] == "project:read"
    else:
        assert await _reads(client, tokens) == 401


# -- what an access token may do --------------------------------------------------


async def _add_source(client, headers, project):
    return await client.post(
        SOURCES, params={"project_id": str(project.id)}, headers=headers,
        json={"source_type": "internal_url", "title": "Guide", "canonical_url": "https://docs.example.test/pay"},
    )


async def test_a_connection_reaches_its_one_project_although_the_person_has_two(client, sessions, person, project):
    second = await make_project(sessions, name="Payments")
    async with sessions() as db:
        db.add(ProjectMember(user_id=person.id, project_id=second.id, role=UserRole.QA_ENGINEER.value))
        await db.commit()
    tokens = await connect(client, person, project)
    headers = through_mcp(tokens["access_token"])

    listed = await client.get(PROJECTS, headers=headers)
    other = await client.get(f"{PROJECTS}/{second.id}", headers=headers)

    found = listed.json()
    rows = found["items"] if isinstance(found, dict) else found
    assert [row["name"] for row in rows] == ["Checkout"]
    assert other.status_code in (403, 404)
    assert (await client.get(f"{PROJECTS}/{second.id}", headers=auth(person))).status_code == 200


async def test_a_write_needs_the_write_permission_and_an_administrative_one_is_never_allowed(client, sessions, project):
    lead = await make_user(sessions, UserRole.QA_LEAD, project)
    now = datetime.now(timezone.utc)
    await save(sessions, FeatureFlag(
        id=uuid.uuid4(), key="knowledge_rag", enabled_global=True, enabled_projects=[str(project.id)],
        rollout_percent=100, created_at=now, updated_at=now,
    ))
    reading = through_mcp((await connect(client, lead, project))["access_token"])
    writing = through_mcp((await connect(client, lead, project, scopes=("project:read", "project:write", "ai")))["access_token"])
    rule = {"match_type": "suite_name", "match_pattern": "checkout*", "service_name": "shop", "team_name": "Payments"}

    assert (await _add_source(client, reading, project)).status_code == 403
    assert (await _add_source(client, writing, project)).status_code == 201
    # A QA lead may do this in the browser; through an assistant nobody may.
    owners = f"{PROJECTS}/{project.id}/ownership/rules"
    assert (await client.post(owners, headers=writing, json=rule)).status_code == 403
    assert (await client.post(owners, headers=auth(lead), json=rule)).status_code in (200, 201)


async def test_a_connection_cannot_turn_itself_into_a_key_or_another_connection(client, sessions, project):
    admin = await make_user(sessions, UserRole.ADMIN)
    tokens = await connect(client, admin, project, scopes=("project:read", "project:write", "ai"))
    headers = through_mcp(tokens["access_token"])
    grant = (await _all(sessions, OAuthGrant))[0]

    refused = [
        await client.get("/api/v1/keys", headers=headers),
        await client.post("/api/v1/keys", headers=headers, json={"name": "mine", "scopes": ["project:read"]}),
        await client.delete(f"/api/v1/keys/{uuid.uuid4()}", headers=headers),
        await client.get(f"{OAUTH}/grants", headers=headers),
        await client.delete(f"{OAUTH}/grants/{grant.id}", headers=headers),
        await client.get(f"{OAUTH}/clients", headers=headers),
        await client.get(f"{OAUTH}/connections", headers=headers),
        await decide(client, admin, project, headers=headers),
        await client.patch(f"/api/v1/users/{admin.id}", headers=headers, json={"full_name": "x"}),
    ]

    assert [answer.status_code for answer in refused] == [403] * len(refused), [answer.text for answer in refused]
    assert await _all(sessions, ApiKey) == []


async def test_what_a_connection_does_is_recorded_with_its_id(client, sessions, project):
    """Any row of the audit tables written while serving the request names the connection."""
    lead = await make_user(sessions, UserRole.QA_LEAD, project)
    tokens = await connect(client, lead, project)
    [grant] = await _all(sessions, OAuthGrant)
    presented = tokens["access_token"]
    headers = [(name.lower().encode(), value.encode()) for name, value in through_mcp(presented).items()]
    request = Request({"type": "http", "method": "GET", "path": PROJECTS, "headers": headers, "query_string": b""})
    async with sessions() as db:
        user = await deps._validate_oauth_token(db, presented, request)
        assert credential_context.current() == (credential_context.KIND_OAUTH_GRANT, grant.id)
        assert deps.credential_kind(user) == deps.CREDENTIAL_KIND_API_KEY, "never an interactive session"
        db.add(AccessAuditLog(id=uuid.uuid4(), actor_user_id=user.id, action="test", created_at=datetime.now(timezone.utc)))
        await db.commit()
    [row] = await _all(sessions, AccessAuditLog)
    assert (row.actor_credential_kind, row.actor_credential_id) == ("oauth_grant", grant.id)


# -- introspection ----------------------------------------------------------------


async def test_the_mcp_server_learns_whose_token_it_is(client, sessions, person, project):
    tokens = await connect(client, person, project)
    await _set(sessions, OAuthGrant, last_used_at=datetime.now(timezone.utc) - timedelta(hours=1))

    found = (await introspect(client, tokens["access_token"])).json()

    [grant] = await _all(sessions, OAuthGrant)
    expires, issued = found.pop("exp"), found.pop("iat")
    assert expires - issued == 30 * 60
    assert found == {
        "active": True, "token_type": "Bearer", "iss": settings.PUBLIC_BASE_URL, "aud": RESOURCE, "sub": str(person.id),
        "username": person.username, "role": "QA_ENGINEER", "client_id": CLIENT, "client_name": "Example Assistant",
        "scope": "project:read", "connection_id": str(grant.id), "project_id": str(project.id),
    }
    assert datetime.now(timezone.utc) - grant.last_used_at < timedelta(minutes=1)


async def test_introspection_answers_nobody_but_a_configured_mcp_server(client, person, project):
    raw = (await connect(client, person, project))["access_token"]

    without = await client.post(f"{OAUTH}/introspect", data={"token": raw}, headers=auth(person))
    wrong = await introspect(client, raw, shared="x" * 40)
    elsewhere = await introspect(client, raw, resource=OTHER_RESOURCE)

    assert (without.status_code, without.json()["error"]) == (401, "invalid_client")
    assert (wrong.status_code, wrong.json()["error"]) == (401, "invalid_client")
    assert (elsewhere.status_code, elsewhere.json()) == (200, {"active": False}), "it learns nothing about a foreign token"


# -- what ends a connection -------------------------------------------------------


async def _connected(client, sessions, person, project):
    tokens = await connect(client, person, project)
    assert await _reads(client, tokens) == 200
    return tokens, (await _all(sessions, OAuthGrant))[0]


async def _ended(client, sessions, tokens, reason) -> None:
    assert await _reads(client, tokens) == 401
    assert (await renew(client, tokens["refresh_token"])).json()["error"] == "invalid_grant"
    assert [grant.revoked_reason for grant in await _all(sessions, OAuthGrant)] == [reason]
    [event] = await _events(sessions, IdentityEventType.OAUTH_CONNECTION_ENDED)
    assert event.detail["reason"] == reason


async def test_the_person_sees_and_ends_their_own_connections(client, sessions, person, project):
    tokens, grant = await _connected(client, sessions, person, project)
    other = await make_user(sessions, UserRole.QA_LEAD, project)

    [mine] = (await client.get(f"{OAUTH}/grants", headers=auth(person))).json()["connections"]
    assert (mine["client_name"], mine["client_host"], mine["project_name"], mine["scopes"]) == (
        "Example Assistant", "assistant.example", "Checkout", ["project:read"])
    assert (await client.get(f"{OAUTH}/grants", headers=auth(other))).json()["connections"] == []
    assert (await client.get(f"{OAUTH}/grants", params={"user_id": str(person.id)}, headers=auth(other))).status_code == 403
    by_another = await client.delete(f"{OAUTH}/grants/{grant.id}", headers=auth(other))
    assert by_another.status_code == 404
    assert await _reads(client, tokens) == 200

    by_the_person = await client.delete(f"{OAUTH}/grants/{grant.id}", headers=auth(person))
    assert by_the_person.status_code == 204

    await _ended(client, sessions, tokens, connections.ENDED_BY_PERSON)
    assert (await client.get(f"{OAUTH}/grants", headers=auth(person))).json()["connections"] == []


async def test_a_person_reads_the_address_to_paste_and_what_a_connection_gets(client, sessions, person, project, monkeypatch):
    """The page that connects an assistant shows the operator's own addresses, never one it made up."""
    viewer = await make_user(sessions, UserRole.VIEWER, project)
    monkeypatch.setattr(settings, "MCP_OAUTH_RESOURCES", f" {RESOURCE}/ , HTTPS://MCP-Two.Example.com/mcp")
    monkeypatch.setattr(settings, "MCP_OAUTH_SCOPES", "ai,project:read,admin")
    monkeypatch.setattr(settings, "MCP_OAUTH_GRANT_MAX_DAYS", 45)
    monkeypatch.setattr(settings, "MCP_OAUTH_REFRESH_TOKEN_DAYS", 14)

    for someone in (person, viewer):
        answer = await client.get(f"{OAUTH}/connect-details", headers=auth(someone))

        assert answer.status_code == 200, answer.text
        assert answer.json() == {
            # As a token is checked against them: one spelling, no trailing slash.
            "server_addresses": [RESOURCE, OTHER_RESOURCE],
            # Only what a connection can be given, in the order the consent page offers it.
            "scopes": ["project:read", "ai"],
            "ends_after_days": 45,
            "ends_after_unused_days": 14,
        }


async def test_the_address_is_told_to_a_person_who_signed_in_and_to_nothing_else(client, sessions, person, project):
    made = await client.post("/api/v1/keys", headers=auth(person), json={"name": "script", "scopes": ["project:read"]})
    assert made.status_code == 201, made.text
    tokens = await connect(client, person, project)

    by_a_key = await client.get(f"{OAUTH}/connect-details", headers={"X-API-Key": made.json()["raw_key"]})
    by_an_assistant = await client.get(f"{OAUTH}/connect-details", headers=through_mcp(tokens["access_token"]))
    by_nobody = await client.get(f"{OAUTH}/connect-details")

    assert (by_a_key.status_code, by_a_key.json()["detail"]["code"]) == (403, "session_required")
    assert by_an_assistant.status_code == 403, by_an_assistant.text
    assert by_nobody.status_code == 401, by_nobody.text


async def test_an_administrator_ends_someone_elses_connection(client, sessions, person, project):
    tokens, grant = await _connected(client, sessions, person, project)
    admin = await make_user(sessions, UserRole.ADMIN)

    [listed] = (await client.get(f"{OAUTH}/grants", params={"user_id": str(person.id)}, headers=auth(admin))).json()["connections"]
    assert listed["id"] == str(grant.id)
    await client.delete(f"{OAUTH}/grants/{grant.id}", headers=auth(admin))

    await _ended(client, sessions, tokens, connections.ENDED_BY_ADMINISTRATOR)
    [event] = await _events(sessions, IdentityEventType.OAUTH_CONNECTION_ENDED)
    assert (event.user_id, event.actor_id) == (person.id, admin.id)


async def _listed(client, admin, **params) -> tuple[list[str], int]:
    """Whose connections an administrator is shown, in order, and how many there are in all."""
    response = await client.get(f"{OAUTH}/connections", params=params, headers=auth(admin))
    assert response.status_code == 200, response.text
    return [row["username"] for row in response.json()["connections"]], response.json()["total"]


async def test_an_administrator_sees_everyones_live_connections_latest_first(client, sessions, project):
    payments = await make_project(sessions, name="Payments")
    ada = await make_user(sessions, UserRole.QA_ENGINEER, project, username="ada", full_name="Ada Lovelace")
    bo = await make_user(sessions, UserRole.QA_LEAD, project, payments, username="bo", full_name=None)
    admin = await make_user(sessions, UserRole.ADMIN, username="root")
    await connect(client, ada, project)
    await connect(client, bo, payments, scopes=("project:read", "ai"))
    ended = await connect(client, admin, project)
    await client.post(f"{OAUTH}/revoke", data={"token": ended["access_token"]})
    await connect(client, ada, project)
    newest = max(await _all(sessions, OAuthGrant), key=lambda grant: grant.approved_at)
    async with sessions() as db:
        await db.execute(update(OAuthGrant).where(OAuthGrant.id == newest.id).values(
            expires_at=datetime.now(timezone.utc) - timedelta(seconds=1)))
        await db.commit()

    body = (await client.get(f"{OAUTH}/connections", headers=auth(admin))).json()

    assert body["total"] == 2
    [first, second] = body["connections"]
    assert (first["user_id"], first["username"], first["full_name"]) == (str(bo.id), "bo", None)
    assert (first["project_name"], first["scopes"], first["is_allowed"]) == ("Payments", ["project:read", "ai"], True)
    assert (second["username"], second["full_name"], second["client_host"]) == ("ada", "Ada Lovelace", "assistant.example")
    assert await _listed(client, admin, page_size=1) == (["bo"], 2)
    assert await _listed(client, admin, page_size=1, page=2) == (["ada"], 2)
    assert await _listed(client, admin, page_size=1, page=3) == ([], 2)


@pytest.mark.parametrize(
    "q, found",
    [("LOVELACE", ["ada"]), (" bo ", ["bo"]), ("payments", ["bo"]), ("example assistant", ["bo", "ada"]),
     ("assistant.example", ["bo", "ada"]), ("%", []), ("a_a", []), ("nobody", [])],
)
async def test_an_administrator_finds_a_connection_by_person_project_or_assistant(client, sessions, project, q, found):
    payments = await make_project(sessions, name="Payments")
    ada = await make_user(sessions, UserRole.QA_ENGINEER, project, username="ada", full_name="Ada Lovelace")
    bo = await make_user(sessions, UserRole.QA_LEAD, payments, username="bo", full_name="Robin Ek")
    await connect(client, ada, project)
    await connect(client, bo, payments)

    assert await _listed(client, await make_user(sessions, UserRole.ADMIN), q=q) == (found, len(found))


async def test_only_a_signed_in_administrator_sees_everyones_connections(client, sessions, person, project):
    await connect(client, person, project)
    admin = await make_user(sessions, UserRole.ADMIN)
    made = await client.post("/api/v1/keys", headers=auth(admin), json={"name": "script", "scopes": []})
    assert made.status_code == 201, made.text
    lead = await make_user(sessions, UserRole.QA_LEAD, project)

    by_a_key = await client.get(f"{OAUTH}/connections", headers={"X-API-Key": made.json()["raw_key"]})

    assert (by_a_key.status_code, by_a_key.json()["detail"]["code"]) == (403, "session_required")
    for someone in (person, lead):
        assert (await client.get(f"{OAUTH}/connections", headers=auth(someone))).status_code == 403


@pytest.mark.parametrize(
    "name, value",
    [("MCP_OAUTH_CLIENT_ID_HOSTS", "other.example"), ("MCP_OAUTH_RESOURCES", OTHER_RESOURCE), ("MCP_OAUTH_SCOPES", "ai")],
)
async def test_the_list_says_which_connections_the_settings_no_longer_allow(
    client, sessions, person, project, monkeypatch, name, value
):
    """It has not ended, and none of its requests is served: shown as live alone, the list would mislead."""
    tokens = await connect(client, person, project)
    admin = await make_user(sessions, UserRole.ADMIN)
    monkeypatch.setattr(settings, name, value)

    [row] = (await client.get(f"{OAUTH}/connections", headers=auth(admin))).json()["connections"]

    assert row["is_allowed"] is False
    assert await _reads(client, tokens) == 401


@pytest.mark.parametrize("which", ["access_token", "refresh_token"])
async def test_the_client_ends_the_whole_connection_with_either_token(client, sessions, person, project, which):
    tokens, _grant = await _connected(client, sessions, person, project)

    another = await client.post(f"{OAUTH}/revoke", data={"token": tokens[which], "client_id": "testlookup-other"})
    assert (another.status_code, another.json()["error"]) == (400, "invalid_client")
    assert (await client.post(f"{OAUTH}/revoke", data={"token": "tlat_unknown"})).status_code == 200
    assert (await client.post(f"{OAUTH}/revoke", data={})).json()["error"] == "invalid_request"
    assert await _reads(client, tokens) == 200

    assert (await client.post(f"{OAUTH}/revoke", data={"token": tokens[which], "client_id": CLIENT})).status_code == 200

    await _ended(client, sessions, tokens, connections.ENDED_BY_CLIENT)


async def test_disabling_a_client_ends_its_connections_and_enabling_it_does_not_bring_them_back(
    client, sessions, person, project
):
    tokens, _grant = await _connected(client, sessions, person, project)
    admin = await make_user(sessions, UserRole.ADMIN)
    [row] = (await client.get(f"{OAUTH}/clients", headers=auth(admin))).json()["clients"]
    assert (row["client_id"], row["host"], row["connections"], row["is_allowed"]) == (CLIENT, "assistant.example", 1, True)
    assert (await client.get(f"{OAUTH}/clients", headers=auth(person))).status_code == 403
    by_the_person = await client.delete(f"{OAUTH}/clients/{row['id']}", headers=auth(person))
    assert by_the_person.status_code == 403

    by_an_admin = await client.delete(f"{OAUTH}/clients/{row['id']}", headers=auth(admin))
    assert by_an_admin.status_code == 204
    await _ended(client, sessions, tokens, connections.ENDED_CLIENT_DISABLED)
    enabled = await client.post(f"{OAUTH}/clients/{row['id']}/enable", headers=auth(admin))

    assert enabled.json()["is_active"] is True
    assert await _reads(client, tokens) == 401
    assert (await review(client, person)).status_code == 200


async def test_a_registered_client_says_which_of_its_addresses_a_sign_in_cannot_use(client, sessions, monkeypatch):
    """Registering is not enough: the operator's list decides, and the administrator has to be told."""
    admin = await make_user(sessions, UserRole.ADMIN)
    unlisted, own_machine = "https://tool.example/callback", "http://localhost:8765/callback"

    made = await client.post(f"{OAUTH}/clients", headers=auth(admin), json={
        "name": "Team tool", "redirect_uris": [CALLBACK, unlisted, own_machine]})

    assert (made.status_code, made.json()["host"], made.json()["is_allowed"]) == (201, None, True)
    assert made.json()["refused_redirect_uris"] == [unlisted, own_machine]
    turn_on(monkeypatch, MCP_OAUTH_REDIRECT_URIS=f"{CALLBACK},{unlisted}", MCP_OAUTH_ALLOW_LOOPBACK_REDIRECTS=True)
    [listed] = (await client.get(f"{OAUTH}/clients", headers=auth(admin))).json()["clients"]
    assert (listed["client_id"], listed["refused_redirect_uris"]) == (made.json()["client_id"], [])


@pytest.mark.parametrize(
    "body", [{"name": " ", "redirect_uris": [CALLBACK]}, {"name": "x", "redirect_uris": []},
             {"name": "x", "redirect_uris": ["http://assistant.example/callback"]},
             {"name": "x", "redirect_uris": ["javascript:alert(1)"]}],
)
async def test_a_client_cannot_be_registered_with_an_unsafe_redirect(client, sessions, body):
    admin = await make_user(sessions, UserRole.ADMIN)

    assert (await client.post(f"{OAUTH}/clients", headers=auth(admin), json=body)).status_code == 422
    assert await _all(sessions, OAuthClient) == []


async def test_a_new_password_ends_every_connection(client, sessions, person, project):
    tokens, _grant = await _connected(client, sessions, person, project)

    changed = await client.post("/api/v1/auth/change-password", headers=auth(person), json={
        "current_password": PASSWORD, "new_password": "Another-Horse-Battery-9"})

    assert changed.status_code == 204, changed.text
    await _ended(client, sessions, tokens, connections.ENDED_PASSWORD_CHANGED)


async def test_signing_out_everywhere_ends_connections_only_when_keys_go_too(client, sessions, person, project):
    tokens, _grant = await _connected(client, sessions, person, project)
    await client.post("/api/v1/auth/logout", params={"all": "true"}, headers=auth(person))
    assert await _reads(client, tokens) == 200


async def test_signing_out_everywhere_with_the_keys_ends_connections(client, sessions, person, project):
    tokens, _grant = await _connected(client, sessions, person, project)

    await client.post("/api/v1/auth/logout", params={"all": "true", "revoke_api_keys": "true"}, headers=auth(person))

    await _ended(client, sessions, tokens, connections.ENDED_SIGNED_OUT)


@pytest.mark.parametrize(
    "action, reason",
    [("end the sessions", connections.ENDED_SESSIONS_ENDED), ("deactivate", connections.ENDED_ACCOUNT_LOCKED),
     ("remove from the project", connections.ENDED_LEFT_PROJECT)],
)
async def test_an_administrators_action_on_the_account_ends_connections(client, sessions, person, project, action, reason):
    """Called where the three routes call it: ``user_lockout`` is the one place they share."""
    tokens, _grant = await _connected(client, sessions, person, project)
    stage = {
        "end the sessions": lambda db: user_lockout.stage_session_revocation(db, person.id),
        "deactivate": lambda db: user_lockout.stage_credential_revocation(db, person.id),
        "remove from the project": lambda db: user_lockout.stage_project_key_revocation(db, person.id, project.id),
    }[action]

    async with sessions() as db:
        await stage(db)
        await db.commit()

    await _ended(client, sessions, tokens, reason)


async def test_leaving_one_project_keeps_the_connection_to_another(client, sessions, person, project):
    tokens, _grant = await _connected(client, sessions, person, project)
    async with sessions() as db:
        await user_lockout.stage_project_key_revocation(db, person.id, uuid.uuid4())
        await db.commit()

    assert await _reads(client, tokens) == 200


async def test_a_person_removed_from_the_project_is_refused_even_if_nothing_was_told(client, sessions, person, project):
    """The membership is read on every request; ending the row is only tidiness."""
    tokens, _grant = await _connected(client, sessions, person, project)
    async with sessions() as db:
        await db.execute(ProjectMember.__table__.delete().where(ProjectMember.user_id == person.id))
        await db.commit()

    assert await _reads(client, tokens) == 401


async def test_nothing_is_stored_for_a_stranger(client, sessions):
    """The public routes: a caller with no credential makes no row, however often they call."""
    for _ in range(3):
        await exchange(client, "tlac_guess")
        await renew(client, "tlrt_guess")
        await client.post(f"{OAUTH}/revoke", data={"token": "tlrt_guess"})
        await client.post(f"{OAUTH}/introspect", data={"token": "tlat_guess"})
    async with sessions() as db:
        for model in (*TABLES, IdentityEvent, AccessAuditLog):
            assert (await db.execute(select(func.count()).select_from(model))).scalar_one() == 0, model


def test_the_verifier_in_these_tests_is_long_enough_to_be_a_real_one():
    assert 43 <= len(VERIFIER) <= 128
