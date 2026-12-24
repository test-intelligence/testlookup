"""Importing CODEOWNERS from GitHub: where it is looked for and what the person is told when it cannot be read.

The import page prints the returned reason, so each kind of failure needs its own, and none may be an exception
(that is a 500 page with no reason at all).
"""
from __future__ import annotations

import base64
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from app.models.postgres import ProjectMember, ServiceOwnershipRule, User
from app.services import codeowners_service
from tests.integration_world_fakes import Wire, add_project, open_world

PROJECT = uuid.UUID("5f0c2a51-0000-4000-8000-000000000003")
PLACES = [".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS"]


def file_with(text: str) -> httpx.Response:
    return httpx.Response(200, json={"content": base64.b64encode(text.encode()).decode(), "encoding": "base64"})


def gone(_place: str) -> httpx.Response:
    return httpx.Response(404, json={"message": "Not Found"})


class Repo:
    """acme/shop on a GitHub server. ``answer(place)`` gives the response for one location of the file."""

    def __init__(self) -> None:
        self.answer = gone
        self.wire = Wire(lambda request: self.answer(self.place(request)))
        self.integration = SimpleNamespace(
            enabled=True, api_base_url="https://git.acme.test/api/v3/", repo_owner="acme", repo_name="shop")
        self.credential = SimpleNamespace(token="a-token")

    @staticmethod
    def place(request: httpx.Request) -> str:
        return request.url.path.removeprefix("/api/v3/repos/acme/shop/contents/")

    @property
    def asked(self) -> list[str]:
        return [self.place(request) for request in self.wire.requests]


@pytest.fixture
def repo(monkeypatch):
    world = Repo()
    monkeypatch.setattr("app.services.github_checks_service._post_allowed", AsyncMock(return_value=True))
    monkeypatch.setattr("app.services.github_checks_service._ssrf_block_reason", AsyncMock(return_value=None))
    monkeypatch.setattr("app.services.github_checks_service.get_integration",
                        AsyncMock(side_effect=lambda *_a, **_k: world.integration))
    monkeypatch.setattr("app.services.github_auth.get_github_token",
                        AsyncMock(side_effect=lambda *_a, **_k: world.credential))
    monkeypatch.setattr(codeowners_service, "create_integration_http_client", world.wire.client)
    monkeypatch.setattr("app.services.resilience._backoff_delay", lambda *_a, **_k: 0)
    return world


async def fetch() -> tuple[str | None, str]:
    return await codeowners_service.fetch_codeowners_text(SimpleNamespace(), PROJECT)


async def test_the_file_is_looked_for_where_github_looks_and_the_first_one_wins(repo):
    repo.answer = lambda place: file_with("* @alice\n") if place == PLACES[2] else gone(place)
    assert await fetch() == ("* @alice\n", "fetched:docs/CODEOWNERS")
    assert repo.asked == PLACES
    assert {request.headers["Authorization"] for request in repo.wire.requests} == {"Bearer a-token"}

    repo.wire.requests.clear()
    repo.answer = lambda place: file_with(place)
    assert (await fetch())[0] == PLACES[0] and repo.asked == PLACES[:1]


@pytest.mark.parametrize(("answer", "reason"), [
    (gone, "not_found"),
    (lambda _place: httpx.Response(401, json={"message": "Bad credentials"}), "http_401"),
    (lambda _place: httpx.Response(200, json={"content": "", "encoding": "none"}), "empty_content"),
    (lambda _place: httpx.Response(200), "empty_content"),
    (lambda _place: httpx.Response(200, json={"content": "abc"}), "decode_error"),
], ids=["no such file", "refused token", "a file too big to be sent", "an empty answer", "a broken body"])
async def test_each_failure_is_told_apart(repo, answer, reason):
    repo.answer = answer

    assert await fetch() == (None, reason)
    assert repo.asked == PLACES


async def test_a_server_that_does_not_answer_is_tried_again_and_then_named(repo):
    def silent(_place):
        raise httpx.ConnectError("no route")

    repo.answer = silent

    assert await fetch() == (None, "error:ConnectError")
    assert repo.asked == [place for place in PLACES for _try in range(4)]


async def test_trouble_with_one_place_does_not_hide_a_file_in_the_next(repo):
    def shaky(place):
        if place == PLACES[0]:
            raise httpx.ReadTimeout("slow")
        return file_with("docs/ @bob\n")

    repo.answer = shaky

    assert await fetch() == ("docs/ @bob\n", "fetched:CODEOWNERS")


@pytest.mark.parametrize(("change", "reason"), [
    ({"integration": None}, "integration_disabled_or_missing"),
    ({"integration": SimpleNamespace(enabled=False)}, "integration_disabled_or_missing"),
    ({"credential": None}, "no_pat_configured"),
    ({"credential": SimpleNamespace(token="")}, "no_pat_configured"),
], ids=["not connected", "switched off", "no credential", "an empty token"])
async def test_without_a_working_connection_github_is_not_asked(repo, change, reason):
    vars(repo).update(change)

    assert await fetch() == (None, reason)
    assert repo.asked == []


@pytest.mark.parametrize(("check", "answer", "reason"), [
    ("_post_allowed", False, "offline_or_flag_off"),
    ("_ssrf_block_reason", "private_address", "blocked_unsafe_target:private_address"),
], ids=["offline or switched off", "a forbidden host"])
async def test_the_token_does_not_leave_when_the_request_may_not_be_made(repo, monkeypatch, check, answer, reason):
    monkeypatch.setattr(f"app.services.github_checks_service.{check}", AsyncMock(return_value=answer))

    assert await fetch() == (None, reason)
    assert repo.asked == []


@pytest.mark.xfail(strict=True, raises=ValueError, reason=(
    "product bug: codeowners_service.fetch_codeowners_text parses a 200 answer outside its try, so a GitHub server "
    "behind a sign-in page (HTML, status 200) makes the import a 500 instead of a reason"))
async def test_a_sign_in_page_instead_of_the_api_is_a_reason_not_a_crash(repo):
    repo.answer = lambda _place: httpx.Response(200, html="<html><title>Sign in</title></html>")

    text, reason = await fetch()

    assert text is None and reason


# ── "via CODEOWNERS" in the failures inbox ───────────────────────────────


@pytest.fixture
async def inbox():
    """Two projects with the same two members: ``web/**`` is Alice's in the first and Bob's in the second."""
    async with open_world() as maker:
        first, second = await add_project(maker, "Shop"), await add_project(maker, "Pay")
        people = {name: uuid.uuid4() for name in ("alice", "bob")}
        async with maker() as db:
            for name, uid in people.items():
                db.add(User(id=uid, email=f"{name}@example.test", username=name, hashed_password="x"))
                db.add_all(ProjectMember(user_id=uid, project_id=project, role="QA_ENGINEER") for project in (first, second))
            for project, pattern, owner in (
                (first, "web/**", "@Alice"), (first, "ops/**", "@acme/platform"), (second, "web/**", "@bob"),
            ):
                db.add(ServiceOwnershipRule(
                    project_id=project, match_type="path", match_pattern=pattern, team_name=owner,
                    service_name=codeowners_service.CODEOWNERS_SERVICE, is_active=True))
            await db.commit()
        async with maker() as db:
            yield SimpleNamespace(db=db, first=first, second=second, **people)


def failure(project, path, assignee):
    return SimpleNamespace(
        id=uuid.uuid4(), project_id=project, assigned_to_user_id=assignee, error_message=None,
        stack_trace=path and f'File "{path}", line 7, in test_x\n    assert total == 3')


async def test_the_inbox_names_the_rule_only_where_the_rule_explains_the_assignee(inbox):
    explained = failure(inbox.first, "web/cart.py", inbox.alice)
    others = [
        failure(inbox.first, "web/cart.py", inbox.bob), failure(inbox.first, "web/cart.py", None),
        failure(inbox.first, "ops/deploy.py", inbox.alice), failure(inbox.first, "docs/build.py", inbox.alice),
        failure(inbox.first, None, inbox.alice), failure(None, "web/cart.py", inbox.alice),
    ]
    reasons = await codeowners_service.codeowners_reasons_for_rows(inbox.db, [explained, *others])
    assert reasons == {explained.id: "via CODEOWNERS: web/**"}


async def test_each_project_is_judged_by_its_own_rules(inbox):
    ours, not_hers, theirs = (failure(inbox.first, "web/cart.py", inbox.alice),
                              failure(inbox.second, "web/cart.py", inbox.alice),
                              failure(inbox.second, "web/cart.py", inbox.bob))
    reasons = await codeowners_service.codeowners_reasons_for_rows(inbox.db, [ours, not_hers, theirs])
    assert set(reasons) == {ours.id, theirs.id}


async def test_rules_that_cannot_be_read_cost_only_their_own_project_its_reasons(inbox, monkeypatch):
    read = codeowners_service.load_path_rules

    async def shaky(db, project):
        if project == inbox.first:
            raise ConnectionError("the rules cannot be read")
        return await read(db, project)

    monkeypatch.setattr(codeowners_service, "load_path_rules", shaky)
    lost, kept = (failure(inbox.first, "web/cart.py", inbox.alice), failure(inbox.second, "web/cart.py", inbox.bob))
    assert set(await codeowners_service.codeowners_reasons_for_rows(inbox.db, [lost, kept])) == {kept.id}
