"""The GitHub App's credentials when something is missing or GitHub answers badly (``github_auth``).

The good path runs against the contract double in ``tests/regression/test_github_app_auth.py``. Here: a
half-configured App is no App, a token is renewed before it dies, a refusal keeps GitHub's own reason, and a
broken repository list never counts as "yes, the installation covers this repository".
"""
from __future__ import annotations

import time
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest

from app.models.postgres import AppSetting, GitHubIntegration
from app.services import github_auth, secret_service
from app.services.github_auth import GitHubAppUnavailable
from tests.integration_world_fakes import Wire, add_project, open_world

BASE = "https://git.acme.test/api/v3"
APP = {"app_id": "42", "slug": "our-app", "private_key": "signing input"}


@pytest.fixture
def github(monkeypatch):
    """Answers with ``github.answer(request)``; ``github.blocked`` is the egress check's refusal."""
    world = SimpleNamespace(answer=None, blocked=None)
    world.wire = Wire(lambda request: world.answer(request))

    async def egress(_url, **_scope):
        return world.blocked

    monkeypatch.setattr("app.services.url_safety.egress_block_reason", egress)
    monkeypatch.setattr("app.core.http_client.create_integration_http_client", world.wire.client)
    monkeypatch.setattr(github_auth, "app_jwt", lambda app_id, _key, now=None: f"signed-for-{app_id}")
    monkeypatch.setattr(github_auth.settings, "AI_OFFLINE_MODE", False)
    github_auth.clear_cache()
    yield world
    github_auth.clear_cache()


def minted(name: str, **lifetime) -> httpx.Response:
    body = {"token": name}
    if lifetime:
        body["expires_at"] = (datetime.now(timezone.utc) + timedelta(**lifetime)).isoformat().replace("+00:00", "Z")
    return httpx.Response(201, json=body)


async def token(installation=7) -> str:
    return await github_auth.installation_token(f"{BASE}/", installation, APP)


# ── The App's own settings ───────────────────────────────────────────────


@pytest.mark.parametrize(("stored", "key", "usable"), [
    ({"app_id": " 42 ", "slug": " our-app "}, "a key", True),
    ({"app_id": 42, "slug": "our-app"}, "a key", True),
    ({"app_id": "42", "slug": "our-app"}, None, False),
    ({"app_id": "42", "slug": " "}, "a key", False),
    ({"app_id": None, "slug": "our-app"}, "a key", False),
    (None, "a key", False),
], ids=["complete", "a numeric id", "no private key", "no slug", "no id", "never set up"])
async def test_only_a_completely_configured_app_is_used(stored, key, usable):
    async with open_world() as maker, maker() as db:
        if stored is not None:
            db.add(AppSetting(key=github_auth.APP_SETTING_KEY, value=stored))
        if key:
            await secret_service.store_secret(db, github_auth.APP_SCOPE, github_auth.APP_PRIVATE_KEY, key)
        await db.commit()

        found = await github_auth.load_app_config(db)

    assert found == ({"app_id": "42", "slug": "our-app", "private_key": "a key"} if usable else None)


async def test_a_project_that_never_connected_github_has_no_credential():
    """The project's own row is read: another project's connection is not a fallback."""
    async with open_world() as maker, maker() as db:
        ours = await add_project(maker, "Ours")
        connected = {name: await add_project(maker, name) for name in ("Shop", "Pay")}
        for name, project in connected.items():
            db.add(GitHubIntegration(project_id=project, api_base_url=BASE, repo_owner="acme", repo_name=name,
                                     auth_kind="pat", enabled=True))
            await secret_service.store_secret(db, github_auth.PAT_SCOPE, github_auth.pat_key(project), f"access to {name}")
        await db.commit()

        assert await github_auth.get_github_token(db, ours) is None
        for name, project in connected.items():
            assert (await github_auth.get_github_token(db, str(project))).token == f"access to {name}"


# ── An installation token ────────────────────────────────────────────────


async def test_a_token_is_renewed_five_minutes_before_it_dies(github):
    answers = iter([minted("short", minutes=4), minted("long", minutes=10), minted("too many")])
    github.answer = lambda _request: next(answers)

    assert [await token(), await token(), await token()] == ["short", "long", "long"]
    request = github.wire.requests[0]
    assert (request.method, str(request.url)) == ("POST", f"{BASE}/app/installations/7/access_tokens")
    assert request.headers["Authorization"] == "Bearer signed-for-42"


async def test_two_installations_do_not_share_a_token(github):
    github.answer = lambda request: minted(request.url.path.split("/")[-2], hours=1)

    assert [await token(7), await token(8), await token(7)] == ["7", "8", "7"]
    assert len(github.wire.requests) == 2


@pytest.mark.parametrize("expires", [None, "soon", 12])
async def test_an_unreadable_expiry_counts_as_githubs_usual_hour(github, monkeypatch, expires):
    github.answer = lambda _request: httpx.Response(201, json={"token": "t", "expires_at": expires})
    await token()
    started = time.time()

    monkeypatch.setattr(github_auth.time, "time", lambda: started + 50 * 60)
    await token()
    assert len(github.wire.requests) == 1
    monkeypatch.setattr(github_auth.time, "time", lambda: started + 56 * 60)
    await token()
    assert len(github.wire.requests) == 2


@pytest.mark.parametrize(("answer", "said"), [
    (lambda _r: httpx.Response(404, json={"message": "Integration not found"}), r"\(404: Integration not found\)"),
    (lambda _r: httpx.Response(502, text="<html>bad gateway</html>"), r"\(502\)$"),
    (lambda _r: httpx.Response(200, json={"token": "not a new one"}), r"\(200\)$"),
    (lambda _r: httpx.Response(201, json={"expires_at": "2027-01-01T00:00:00Z"}), "without a token"),
], ids=["a reason", "a page instead of an answer", "the wrong status", "no token"])
async def test_a_refusal_keeps_githubs_reason_and_is_asked_again_next_time(github, answer, said):
    github.answer = answer
    for _attempt in range(2):
        with pytest.raises(GitHubAppUnavailable, match=said):
            await token()
    assert len(github.wire.requests) == 2


async def test_a_broken_line_or_a_forbidden_host_is_named_without_details(github):
    def down(_request):
        raise httpx.ConnectError("proxy user:word@10.0.0.7 refused")

    github.answer = down
    with pytest.raises(GitHubAppUnavailable) as lost:
        await token()
    assert str(lost.value) == "Network error minting an installation token: ConnectError"

    github.wire.requests.clear()
    github.blocked = "private_address"
    with pytest.raises(GitHubAppUnavailable, match="private_address"):
        await token()
    assert github.wire.requests == [], "the App's signature left for a forbidden host"


# ── Does the installation cover the repository? ──────────────────────────


async def covers(owner="Acme", name="Shop") -> None:
    await github_auth.verify_installation_repository(BASE, 7, APP, owner, name)


def listing(answer):
    """The token exchange works; ``answer(page)`` is the repository list."""
    def respond(request):
        if request.method == "POST":
            return minted("t", hours=1)
        return answer(int(request.url.params["page"]))

    return respond


async def test_the_repository_is_found_on_a_later_page_whatever_its_case(github):
    pages = {1: [{"full_name": f"acme/r{n}"} for n in range(100)], 2: ["junk", {"full_name": "Acme/Shop"}]}
    github.answer = listing(lambda page: httpx.Response(200, json={"total_count": 102, "repositories": pages[page]}))

    await covers()

    assert github.wire.requests[-1].headers["Authorization"] == "Bearer t"
    with pytest.raises(GitHubAppUnavailable, match="does not grant access"):
        await covers(name="shop-2")


@pytest.mark.parametrize(("answer", "said"), [
    (lambda _page: httpx.Response(403, json={"message": "suspended"}), "refused the installation repository list"),
    (lambda _page: httpx.Response(200, json=[{"full_name": "acme/shop"}]), "invalid installation repository list"),
    (lambda _page: httpx.Response(200, json={"repositories": [{"full_name": "acme/shop"}]}), "invalid"),
    (lambda _page: httpx.Response(200, json={"total_count": True, "repositories": [{"full_name": "acme/shop"}]}), "invalid"),
    (lambda _page: httpx.Response(200, json={"total_count": 1, "repositories": {"full_name": "acme/shop"}}), "invalid"),
    (lambda _page: httpx.Response(200, text="acme/shop"), "invalid"),
    (lambda _page: httpx.Response(200, json={"total_count": 500, "repositories": []}), "does not grant access"),
], ids=["refused", "a bare list", "no count", "a count that is no number", "no list", "no JSON", "an empty page"])
async def test_a_broken_repository_list_is_never_a_yes(github, answer, said):
    github.answer = listing(answer)

    with pytest.raises(GitHubAppUnavailable, match=said):
        await covers()

    assert github.wire.methods() == ["POST", "GET"]


async def test_the_list_is_not_read_over_a_broken_line_or_from_a_forbidden_host(github):
    def lost(_page):
        raise httpx.ReadTimeout("slow")

    github.answer = listing(lost)
    with pytest.raises(GitHubAppUnavailable, match="Network error verifying the installation repository: ReadTimeout"):
        await covers()

    github.wire.requests.clear()
    github.blocked = "private_address"  # the token is still cached: only the list is asked for
    with pytest.raises(GitHubAppUnavailable, match="private_address"):
        await covers()
    assert github.wire.requests == []


def test_the_project_key_of_a_token_names_the_project():
    one = uuid.UUID("5f0c2a51-0000-4000-8000-000000000004")
    assert github_auth.pat_key(one) == github_auth.pat_key(str(one)) == f"project:{one}:pat"
