"""``/api/v1/oauth/authorize/*``: who may ask a person to sign in, where the answer may go, and who may approve.

The rule the refusals share: until the client and its redirect address are known to be good, the person is told
and nothing is sent anywhere.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.routing import APIRoute
from sqlalchemy import func, select, update

from app.core.config import settings
from app.core.refusal_wording import NOT_FOUND_DETAIL
from app.core.security import hash_token
from app.models.postgres import (
    ApiKey,
    IdentityEvent,
    IdentityEventType,
    MfaRecoveryCode,
    OAuthAuthorizationCode,
    OAuthClient,
    User,
    UserRole,
)
from app.services.oauth import clients
from app.services.oauth.errors import PageRefusal
from tests.routers.deployed_app import deployed_app
from tests.routers.oauth_flow import (
    CALLBACK,
    CLIENT,
    HOST,
    ISSUER,
    METADATA,
    OAUTH,
    OTHER_RESOURCE,
    RESOURCE,
    TABLES,
    answer_in,
    connect,
    decide,
    document,
    publish,
    request_of,
    review,
    through_mcp,
    turn_on,
)
from tests.routers.router_app import auth, database, make_project, make_user, save

ON_THIS_MACHINE = "http://localhost:49152/callback"


@pytest.fixture
async def sessions():
    async with database(*TABLES) as maker:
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
    return await make_user(sessions, UserRole.VIEWER, project, full_name="Pat Example")


async def _count(sessions, model) -> int:
    async with sessions() as db:
        return (await db.execute(select(func.count()).select_from(model))).scalar_one()


async def _events(sessions, kind) -> list[IdentityEvent]:
    async with sessions() as db:
        return list((await db.execute(select(IdentityEvent).where(IdentityEvent.event_type == kind))).scalars())


# -- the switch -------------------------------------------------------------------


def _oauth_routes() -> list[tuple[str, str]]:
    from app.main import app

    return sorted(
        (method, route.path)
        for route in app.routes
        if isinstance(route, APIRoute) and (route.path.startswith(OAUTH) or route.path == METADATA)
        for method in route.methods
    )


@pytest.mark.parametrize("off", [{"MCP_OAUTH_ENABLED": False}, {"DEMO_MODE": True}], ids=["off", "demo"])
async def test_no_route_exists_while_the_feature_is_off_or_everyone_shares_one_account(
    client, sessions, person, monkeypatch, off
):
    """Every route, asked by an administrator with a session: the most anyone could present.

    A demo refuses most writes earlier, for every route; what it lets through and every read is still a 404.
    """
    admin = await make_user(sessions, UserRole.ADMIN)
    routes = _oauth_routes()
    assert len(routes) == 14, routes  # 13, and GET /connect-details (the address a person pastes)
    for name, value in off.items():
        monkeypatch.setattr(settings, name, value)

    for method, path in routes:
        address = path.replace("{grant_id}", str(uuid.uuid4())).replace("{client_pk}", str(uuid.uuid4()))
        response = await client.request(method, address, headers=auth(admin))
        if "DEMO_MODE" in off and method != "GET" and response.status_code == 403:
            assert response.json()["detail"]["code"] == "demo_read_only", (method, path, response.text)
            continue
        assert (response.status_code, response.json()["detail"]) == (404, NOT_FOUND_DETAIL), (method, path, response.text)


async def test_the_metadata_names_this_server_and_only_what_it_supports(client, monkeypatch):
    found = await client.get(METADATA)

    assert found.status_code == 200
    assert found.json() == {
        "issuer": ISSUER,
        "authorization_endpoint": f"{ISSUER}/oauth/authorize",
        "token_endpoint": f"{ISSUER}/api/v1/oauth/token",
        "revocation_endpoint": f"{ISSUER}/api/v1/oauth/revoke",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": ["none"],
        "revocation_endpoint_auth_methods_supported": ["none"],
        "scopes_supported": ["project:read", "project:write", "ai"],
        "client_id_metadata_document_supported": True,
        "authorization_response_iss_parameter_supported": True,
    }
    # A client reads this to decide how to identify itself: with no host listed, a document is of no use.
    monkeypatch.setattr(settings, "MCP_OAUTH_CLIENT_ID_HOSTS", "")
    assert (await client.get(METADATA)).json()["client_id_metadata_document_supported"] is False


# -- what the person is shown -----------------------------------------------------


async def test_the_page_shows_who_asks_where_the_answer_goes_and_what_can_be_given(client, sessions, person, project):
    await make_project(sessions, name="Somebody else's")

    shown = await review(client, person)

    assert shown.status_code == 200, shown.text
    assert shown.json() == {
        "redirect_to": None,
        "consent": {
            "client_name": "Example Assistant", "client_host": HOST, "redirect_host": HOST, "redirect_is_loopback": False,
            "resource": RESOURCE, "account": person.email, "account_name": "Pat Example",
            "projects": [{"id": str(project.id), "name": "Checkout"}],
            "scopes": ["project:read", "project:write", "ai"], "access_ends_after_days": settings.MCP_OAUTH_GRANT_MAX_DAYS,
            "mfa_required": False,
        },
    }


async def test_only_permissions_the_operator_offers_are_put_to_the_person(client, person, monkeypatch):
    monkeypatch.setattr(settings, "MCP_OAUTH_SCOPES", "project:read,ai")

    offered = (await review(client, person, scope="ai project:write project:admin stream:write openid")).json()
    unasked = (await review(client, person, scope=None)).json()

    assert offered["consent"]["scopes"] == ["project:read", "ai"]
    assert unasked["consent"]["scopes"] == ["project:read"]


async def test_a_resource_may_be_left_out_only_when_there_is_one_to_mean(client, person, monkeypatch):
    several = answer_in(await review(client, person, resource=None))
    monkeypatch.setattr(settings, "MCP_OAUTH_RESOURCES", RESOURCE)
    one = (await review(client, person, resource=None)).json()

    assert several["error"] == "invalid_target"
    assert one["consent"]["resource"] == RESOURCE


async def test_a_resource_is_compared_in_one_spelling(client, person):
    shown = (await review(client, person, resource="HTTPS://MCP.Example.com/mcp/")).json()

    assert shown["consent"]["resource"] == RESOURCE


# -- refusals that send nothing anywhere ------------------------------------------


@pytest.mark.parametrize(
    "changes, code",
    [
        ({"client_id": "https://unlisted.example/client.json"}, "unknown_client"),
        ({"client_id": "testlookup-not-registered"}, "unknown_client"),
        ({"client_id": f"http://{HOST}/oauth/client.json"}, "unknown_client"),
        ({"client_id": f"https://{HOST}/oauth/../client.json"}, "unknown_client"),
        ({"client_id": f"https://{HOST}/oauth/%2e%2e/client.json"}, "unknown_client"),
        ({"client_id": f"https://{HOST}:8443/oauth/client.json"}, "unknown_client"),
        ({"client_id": f"https://{HOST}.evil.example/client.json"}, "unknown_client"),
        ({"client_id": f"https://{HOST}@evil.example/client.json"}, "unknown_client"),
        ({"client_id": f"https://{HOST}/"}, "unknown_client"),
        ({"client_id": f"{CLIENT}?who=me"}, "unknown_client"),
        ({"redirect_uri": f"{CALLBACK}/"}, "redirect_not_allowed"),
        ({"redirect_uri": f"{CALLBACK}?next=https://evil.example"}, "redirect_not_allowed"),
        ({"redirect_uri": "https://evil.example/callback"}, "redirect_not_allowed"),
        ({"redirect_uri": ON_THIS_MACHINE}, "redirect_not_allowed"),
        ({"redirect_uri": "javascript:alert(1)"}, "redirect_not_allowed"),
    ],
)
@pytest.mark.parametrize("ask", ["review", "decision"])
async def test_a_request_that_cannot_be_trusted_is_refused_on_the_page(
    client, sessions, person, project, monkeypatch, changes, code, ask
):
    """Also on the decision: the page's own check is no protection against a call made without the page."""
    fetched = publish(monkeypatch, lambda request: document(client_id=str(request.url)))

    refused = await (review(client, person, **changes) if ask == "review" else decide(client, person, project, **changes))

    assert refused.status_code == 400, refused.text
    assert refused.json()["detail"]["code"] == code
    assert "redirect_to" not in refused.text and "evil.example" not in refused.text
    assert await _count(sessions, OAuthAuthorizationCode) == 0
    if code == "unknown_client":
        assert fetched == [], "nothing may be fetched for a client that is not allowed"


async def test_a_redirect_needs_both_the_clients_word_and_the_operators(client, person, monkeypatch):
    other = f"https://{HOST}/other"

    publish(monkeypatch, document(redirect_uris=[CALLBACK, other]))
    declared_only = await review(client, person, redirect_uri=other)
    monkeypatch.setattr(settings, "MCP_OAUTH_REDIRECT_URIS", f"{CALLBACK},{other}")
    both = await review(client, person, redirect_uri=other)

    assert declared_only.json()["detail"]["code"] == "redirect_not_allowed"
    assert both.status_code == 200, both.text


async def test_an_address_the_operator_lists_is_still_refused_when_the_client_did_not_declare_it(
    client, person, monkeypatch
):
    monkeypatch.setattr(settings, "MCP_OAUTH_REDIRECT_URIS", f"{CALLBACK},https://{HOST}/other")

    refused = await review(client, person, redirect_uri=f"https://{HOST}/other")

    assert refused.json()["detail"]["code"] == "redirect_not_allowed"


async def test_a_redirect_to_the_persons_own_machine_has_its_own_switch(client, person, monkeypatch):
    publish(monkeypatch, document(redirect_uris=["http://localhost:1/callback"]))
    # Listing it does not help: the switch is the only way.
    monkeypatch.setattr(settings, "MCP_OAUTH_REDIRECT_URIS", f"{CALLBACK},{ON_THIS_MACHINE}")
    off = await review(client, person, redirect_uri=ON_THIS_MACHINE)

    monkeypatch.setattr(settings, "MCP_OAUTH_ALLOW_LOOPBACK_REDIRECTS", True)
    another_port = await review(client, person, redirect_uri=ON_THIS_MACHINE)
    another_path = await review(client, person, redirect_uri="http://localhost:49152/elsewhere")
    another_machine = await review(client, person, redirect_uri="http://192.0.2.7:49152/callback")

    assert off.json()["detail"]["code"] == "redirect_not_allowed"
    assert another_port.json()["consent"]["redirect_is_loopback"] is True
    assert another_path.json()["detail"]["code"] == "redirect_not_allowed"
    assert another_machine.json()["detail"]["code"] == "redirect_not_allowed"


# -- the client's document --------------------------------------------------------


@pytest.mark.parametrize(
    "answer, code, status",
    [
        (document(client_id="https://assistant.example/oauth/other.json"), "client_document_refused", 400),
        (document(client_name="  \n "), "client_document_refused", 400),
        (document(redirect_uris=[]), "client_document_refused", 400),
        (document(redirect_uris="https://assistant.example/oauth/callback"), "client_document_refused", 400),
        (document(token_endpoint_auth_method="private_key_jwt"), "client_document_refused", 400),
        (document(token_endpoint_auth_methods_supported=["private_key_jwt"]), "client_document_refused", 400),
        (document(grant_types=["client_credentials"]), "client_document_refused", 400),
        ([document()], "client_document_refused", 400),
        (httpx.Response(302, headers={"Location": "http://169.254.169.254/latest/meta-data"}), "client_document_refused", 400),
        (httpx.Response(404), "client_document_refused", 400),
        (httpx.Response(200, text="<html>"), "client_document_refused", 400),
        (httpx.Response(200, json=document(padding="x" * clients.MAX_DOCUMENT_BYTES)), "client_document_refused", 400),
    ],
    ids=["another client", "no name", "no redirects", "redirects not a list", "needs a key", "supports only a key",
         "another grant", "a list", "redirected", "missing", "not JSON", "too large"],
)
async def test_a_client_whose_document_is_wrong_is_refused(client, sessions, person, monkeypatch, answer, code, status):
    fetched = publish(monkeypatch, answer)

    refused = await review(client, person)

    assert (refused.status_code, refused.json()["detail"]["code"]) == (status, code), refused.text
    assert [str(request.url) for request in fetched] == [CLIENT], "one fetch, and no redirect is followed"
    assert await _count(sessions, OAuthClient) == 0


async def test_a_client_that_prefers_a_key_but_can_do_without_is_accepted(client, person, monkeypatch):
    """What ChatGPT publishes: its preference is a signed assertion, and it also supports none."""
    publish(monkeypatch, document(
        token_endpoint_auth_method="private_key_jwt", token_endpoint_auth_methods_supported=["private_key_jwt", "none"],
    ))

    assert (await review(client, person)).status_code == 200


async def test_a_host_that_does_not_answer_is_a_passing_problem(client, person, monkeypatch):
    def down(_request):
        raise httpx.ConnectTimeout("no answer")

    publish(monkeypatch, down)
    refused = await review(client, person)

    assert (refused.status_code, refused.json()["detail"]["code"]) == (503, "client_document_unavailable")


async def test_the_real_fetch_refuses_an_address_inside_the_network(client, person, monkeypatch):
    """Without the stand-in web: the production transport, asked for a name that points at this machine."""
    from app.core import http_client

    monkeypatch.setattr(clients, "get_public_http_client", http_client.get_public_http_client)
    monkeypatch.setattr(settings, "MCP_OAUTH_CLIENT_ID_HOSTS", "assistant.localhost")

    refused = await review(client, person, client_id="https://assistant.localhost/client.json")

    assert (refused.status_code, refused.json()["detail"]["code"]) == (503, "client_document_unavailable")


async def test_a_document_is_kept_for_as_long_as_it_says_within_limits(client, sessions, person, monkeypatch):
    fetched = publish(monkeypatch, httpx.Response(200, json=document(), headers={"Cache-Control": "max-age=600"}))
    await review(client, person)
    await review(client, person)
    assert len(fetched) == 1, "a fresh copy is used again"

    async with sessions() as db:
        row = (await db.execute(select(OAuthClient))).scalar_one()
        assert timedelta(minutes=9) < row.document_expires_at - datetime.now(timezone.utc) <= timedelta(minutes=10)
        await db.execute(update(OAuthClient).values(document_expires_at=datetime.now(timezone.utc)))
        await db.commit()
    again = publish(monkeypatch, document(client_name="Renamed Assistant"))
    shown = (await review(client, person)).json()

    assert len(again) == 1 and shown["consent"]["client_name"] == "Renamed Assistant"
    assert await _count(sessions, OAuthClient) == 1


@pytest.mark.parametrize(
    "headers, minutes",
    [({}, 5), ({"cache-control": "no-store"}, 5), ({"cache-control": "max-age=0"}, 5),
     ({"cache-control": "public, max-age=3600"}, 60), ({"cache-control": "max-age=99999999"}, 24 * 60),
     ({"expires": "Thu, 01 Jan 1970 00:00:00 GMT"}, 5), ({"expires": "soon"}, 5)],
)
def test_a_document_is_never_kept_for_less_than_five_minutes_or_more_than_a_day(headers, minutes):
    now = datetime(2026, 12, 25, tzinfo=timezone.utc)

    found = clients.read_document(CLIENT, document(), headers, now)

    assert found.expires_at - now == timedelta(minutes=minutes)


def test_a_name_with_control_characters_is_one_line_of_text():
    """The name is what the person decides by: no line breaks, no reversed text."""
    name = "Example‮\n\tAssistant" + "!" * 300

    found = clients.read_document(CLIENT, document(client_name=name), {}, datetime.now(timezone.utc))

    assert found.name.startswith("Example Assistant") and len(found.name) == 200 and found.name.isprintable()


# -- refusals the assistant is told about -----------------------------------------


@pytest.mark.parametrize(
    "changes, error",
    [
        ({"response_type": "token"}, "unsupported_response_type"),
        ({"response_type": None}, "unsupported_response_type"),
        ({"code_challenge": None}, "invalid_request"),
        ({"code_challenge_method": "plain"}, "invalid_request"),
        ({"code_challenge_method": None}, "invalid_request"),
        ({"code_challenge": "too-short"}, "invalid_request"),
        ({"resource": "https://unlisted.example/mcp"}, "invalid_target"),
        ({"resource": ISSUER}, "invalid_target"),
    ],
)
async def test_a_request_that_is_wrong_is_answered_to_the_assistant_without_a_code(
    client, sessions, person, project, changes, error
):
    for response in (await review(client, person, **changes), await decide(client, person, project, **changes)):
        answered = answer_in(response)
        description = answered.pop("error_description")
        assert description
        assert answered == {"error": error, "state": "from-the-assistant", "iss": ISSUER}
        assert response.json()["redirect_to"].startswith(f"{CALLBACK}?")
    assert await _count(sessions, OAuthAuthorizationCode) == 0


# -- the decision -----------------------------------------------------------------


async def test_an_approval_answers_with_a_code_and_is_recorded(client, sessions, person, project):
    response = await decide(client, person, project, scopes=("project:read", "ai"))

    answered = answer_in(response)
    code = answered.pop("code")
    assert answered == {"state": "from-the-assistant", "iss": ISSUER}
    async with sessions() as db:
        row = (await db.execute(select(OAuthAuthorizationCode))).scalar_one()
    assert row.code_hash == hash_token(code) and code not in str(vars(row))
    assert (row.user_id, row.project_id, row.resource) == (person.id, project.id, RESOURCE)
    assert row.scopes == ["project:read", "ai"], "what was ticked, not what was asked"
    assert row.expires_at - row.created_at == timedelta(seconds=60)
    [event] = await _events(sessions, IdentityEventType.OAUTH_CONNECTION_APPROVED)
    assert (event.user_id, event.detail["client_name"], event.detail["redirect_host"]) == (person.id, "Example Assistant", HOST)
    assert code not in str(event.detail)


async def test_a_refusal_is_told_to_the_assistant_and_recorded(client, sessions, person, project):
    answered = answer_in(await decide(client, person, None, decision="refused"))

    assert (answered["error"], answered["state"], answered["iss"]) == ("access_denied", "from-the-assistant", ISSUER)
    assert await _count(sessions, OAuthAuthorizationCode) == 0
    [event] = await _events(sessions, IdentityEventType.OAUTH_CONNECTION_REFUSED)
    assert (event.user_id, event.success) == (person.id, False)


async def test_a_state_is_returned_as_it_came_and_left_out_when_there_was_none(client, person, project):
    odd = "a b&c=d#é%20"
    assert answer_in(await decide(client, person, project, state=odd))["state"] == odd
    assert "state" not in answer_in(await decide(client, person, project, state=None))


async def test_the_project_must_be_one_of_the_persons_own_active_projects(client, sessions, person, project):
    others = await make_project(sessions)
    closed = await make_project(sessions, is_active=False)
    member_of_closed = await make_user(sessions, UserRole.QA_LEAD, closed)

    refused = {
        "someone else's": await decide(client, person, others),
        "none": await decide(client, person, None),
        "closed": await decide(client, member_of_closed, closed),
        "unknown": await decide(client, person, uuid.uuid4()),
    }

    assert {name: response.status_code for name, response in refused.items()} == {
        "someone else's": 403, "none": 422, "closed": 422, "unknown": 403,
    }
    assert await _count(sessions, OAuthAuthorizationCode) == 0


@pytest.mark.parametrize("scopes", [("project:admin",), ("project:read", "stream:write"), ("project:read", "ai")])
async def test_a_permission_that_was_not_asked_for_cannot_be_approved(client, sessions, person, project, scopes):
    answered = answer_in(await decide(client, person, project, scopes=scopes, scope="project:read project:write"))

    assert answered["error"] == "invalid_scope"
    assert await _count(sessions, OAuthAuthorizationCode) == 0


async def test_an_administrator_may_connect_an_assistant_to_any_project(client, sessions, project):
    admin = await make_user(sessions, UserRole.ADMIN)

    assert [entry["name"] for entry in (await review(client, admin)).json()["consent"]["projects"]] == ["Checkout"]
    assert "code" in answer_in(await decide(client, admin, project))


# -- who may decide ---------------------------------------------------------------


async def test_only_a_signed_in_person_can_approve(client, sessions, person, project):
    """An API key and a connection of the same person, with every scope there is, and nobody at all."""
    await save(sessions, ApiKey(
        id=uuid.uuid4(), user_id=person.id, name="key", key_hash=hash_token("qai_a_fixture"), key_hint="qai_...",
        scopes=[], is_active=True, created_at=datetime.now(timezone.utc),
    ))
    connected = await connect(client, person, project, scopes=("project:read", "project:write", "ai"))
    codes = await _count(sessions, OAuthAuthorizationCode)

    by_key = await decide(client, person, project, headers={"X-API-Key": "qai_a_fixture"})
    by_connection = await decide(client, person, project, headers=through_mcp(connected["access_token"]))
    by_nobody = await decide(client, person, project, headers={})

    assert (by_key.status_code, by_key.json()["detail"]["code"]) == (403, "session_required")
    assert by_connection.status_code == 403
    assert by_nobody.status_code == 401
    assert await _count(sessions, OAuthAuthorizationCode) == codes


async def test_a_session_that_must_change_its_password_first_cannot_approve(client, sessions, project):
    newcomer = await make_user(sessions, UserRole.VIEWER, project, must_change_password=True)

    assert (await decide(client, newcomer, project)).status_code == 403
    assert await _count(sessions, OAuthAuthorizationCode) == 0


# -- the second factor ------------------------------------------------------------


async def _with_mfa(sessions, project):
    person = await make_user(sessions, UserRole.VIEWER, project, mfa_enabled=True)
    await save(sessions, MfaRecoveryCode(id=uuid.uuid4(), user_id=person.id, code_hash=hash_token("ABCDEFGHJK")))
    return person


async def test_an_account_with_a_second_factor_enters_a_fresh_code(client, sessions, project):
    person = await _with_mfa(sessions, project)
    assert (await review(client, person)).json()["consent"]["mfa_required"] is True

    without = await decide(client, person, project)
    wrong = await decide(client, person, project, factor={"recovery_code": "WRONG-CODES"})
    right = await decide(client, person, project, factor={"recovery_code": "ABCDE-FGHJK"})
    again = await decide(client, person, project, factor={"recovery_code": "ABCDE-FGHJK"})

    assert (without.status_code, without.json()["detail"]["code"]) == (422, "approval_factor_required")
    # Not 401: the web app would take that for an ended session and send the wrong code a second time.
    assert (wrong.status_code, wrong.json()["detail"]["code"]) == (422, "approval_factor_invalid")
    assert "code" in answer_in(right)
    assert again.json()["detail"]["code"] == "approval_factor_invalid", "a recovery code works once"
    assert await _count(sessions, OAuthAuthorizationCode) == 1


async def test_wrong_codes_count_towards_the_lock(client, sessions, project):
    """The count is committed although the request is refused; otherwise a script could try every code."""
    person = await _with_mfa(sessions, project)

    for _ in range(2):
        await decide(client, person, project, factor={"mfa_code": None, "recovery_code": "WRONG-CODES"} | {})

    async with sessions() as db:
        assert (await db.get(User, person.id)).failed_login_attempts == 2


async def test_refusing_needs_no_code(client, sessions, project):
    person = await _with_mfa(sessions, project)

    assert answer_in(await decide(client, person, project, decision="refused"))["error"] == "access_denied"


# -- registered and disabled clients ----------------------------------------------


async def test_a_client_an_administrator_registered_signs_people_in(client, sessions, person, project, monkeypatch):
    admin = await make_user(sessions, UserRole.ADMIN)
    fetched = publish(monkeypatch)
    made = await client.post(
        f"{OAUTH}/clients", headers=auth(admin), json={"name": "In-house assistant", "redirect_uris": [CALLBACK]}
    )
    assert made.status_code == 201, made.text
    known = made.json()["client_id"]

    shown = (await review(client, person, client_id=known)).json()["consent"]
    answered = answer_in(await decide(client, person, project, client_id=known))

    assert (shown["client_name"], shown["client_host"]) == ("In-house assistant", None)
    assert "code" in answered and fetched == [] and "secret" not in made.text


async def test_a_disabled_client_cannot_ask_and_a_new_document_does_not_bring_it_back(client, sessions, person):
    await review(client, person)
    async with sessions() as db:
        await db.execute(update(OAuthClient).values(is_active=False, document_expires_at=datetime.now(timezone.utc)))
        await db.commit()

    refused = await review(client, person)

    assert refused.json()["detail"]["code"] == "unknown_client"


async def test_a_client_disabled_while_its_document_is_being_read_stays_disabled(client, sessions, person):
    """The check before the fetch saw it enabled; what is saved after the fetch must not undo the administrator."""
    await review(client, person)
    async with sessions() as db:
        await db.execute(update(OAuthClient).values(is_active=False))
        await db.commit()
        read = clients.read_document(CLIENT, document(), {}, datetime.now(timezone.utc))
        with pytest.raises(PageRefusal) as refused:
            await clients.store_document(db, read)
        assert refused.value.code == "unknown_client"
        assert (await clients.find(db, CLIENT)).is_active is False


async def test_a_host_the_operator_takes_off_the_list_cannot_ask_any_more(client, person, monkeypatch):
    assert (await review(client, person)).status_code == 200
    monkeypatch.setattr(settings, "MCP_OAUTH_CLIENT_ID_HOSTS", "elsewhere.example")

    assert (await review(client, person)).json()["detail"]["code"] == "unknown_client"


def test_the_helper_asks_for_what_the_tests_think_it_does():
    asked = request_of(state=None)
    assert "state" not in asked and asked["resource"] == RESOURCE != OTHER_RESOURCE
