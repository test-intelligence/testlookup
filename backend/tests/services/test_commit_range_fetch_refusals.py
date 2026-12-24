"""The commits between two runs when the code host does not answer, refuses, or sends less than it should.

``commit_attribution_service`` asks GitHub or GitLab for them after a run. The list is an extra: a host that is down has to
leave the run without it, not with half of it or with an error, and a token must not go to a host that is not allowed.
A normal answer is in ``tests/test_commit_attribution_service.py`` and ``tests/regression/test_gitlab_parity.py``.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from app.services import commit_attribution_service as svc
from app.services import gitlab_integration_service as gitlab
from tests.integration_world_fakes import Wire

RUN = uuid.UUID(int=7)
GITHUB = svc._ConnectorTarget(api_base="https://api.github.com", repo="acme/shop", pat="not-a-real-token")
GITLAB = svc.GitLabConnectorTarget(base_url="https://gitlab.example", project_path="acme/shop", pat="not-a-real-token")


@pytest.fixture
def host(monkeypatch):
    """The code host. ``host.answer`` decides what it says; ``host.blocked`` holds the parts of a URL that may not be asked."""
    host = Wire(lambda request: host.answer(request))
    host.blocked = {}

    async def reason(url, **_scope):
        return next((why for part, why in host.blocked.items() if part in url), None)

    monkeypatch.setattr(svc, "create_integration_http_client", host.client)
    monkeypatch.setattr(svc, "_ssrf_block_reason", reason)
    return host


def raising(error: Exception):
    def answer(_request):
        raise error
    return answer


@pytest.mark.parametrize(("fetch", "target"), [(svc._fetch_connector_range, GITHUB), (svc._fetch_gitlab_range, GITLAB)],
                         ids=["github", "gitlab"])
@pytest.mark.parametrize("answer", [
    raising(httpx.ConnectError("no route")), raising(httpx.ReadTimeout("slow")), lambda _: httpx.Response(401),
    lambda _: httpx.Response(404, json={"message": "Not Found"}), lambda _: httpx.Response(502, text="<html>")],
    ids=["no route", "timeout", "bad token", "unknown commit", "gateway"])
async def test_a_host_that_does_not_answer_leaves_no_range(host, fetch, target, answer):
    host.answer = answer
    assert await fetch(target, "aaa", "bbb", run_id=RUN) is None
    assert len(host.requests) == 1


@pytest.mark.xfail(strict=True, raises=ValueError, reason=(
    "product bug: resp.json() is outside every try, so a 200 that is a sign-in page raises. resolve_commit_range then stores "
    "no 'unavailable' row, its 6 h pause never starts, and every view of the run asks the host again"))
@pytest.mark.parametrize(("fetch", "target"), [(svc._fetch_connector_range, GITHUB), (svc._fetch_gitlab_range, GITLAB)],
                         ids=["github", "gitlab"])
async def test_a_sign_in_page_instead_of_an_answer_leaves_no_range(host, fetch, target):
    host.answer = lambda _: httpx.Response(200, text="<html>Sign in</html>")
    assert await fetch(target, "aaa", "bbb", run_id=RUN) is None


@pytest.mark.parametrize(("fetch", "target"), [(svc._fetch_connector_range, GITHUB), (svc._fetch_gitlab_range, GITLAB)],
                         ids=["github", "gitlab"])
async def test_a_token_is_not_sent_to_a_host_that_is_not_allowed(host, fetch, target):
    host.blocked["https://"] = "private address"
    assert await fetch(target, "aaa", "bbb", run_id=RUN) is None
    assert host.requests == []


async def test_a_commit_whose_files_cannot_be_read_stays_in_the_range_without_them(host):
    """The other commits keep their files: only what is missing may lower a commit's score."""
    def answer(request):
        path = request.url.path
        if "/compare/" in path:
            return httpx.Response(200, json={"commits": [
                {"sha": sha, "commit": {"message": f"{sha}\n\nbody", "author": {"name": "Ada", "date": "2026-11-02T09:00:00Z"}}}
                for sha in ("c1", "c2", "c3", "c4")] + [{"sha": " "}, {"commit": {"message": "no sha"}}]})
        if path.endswith("/c2"):
            raise httpx.ReadTimeout("slow")
        if path.endswith("/c3"):
            return httpx.Response(502, text="<html>")
        return httpx.Response(200, json={"files": [{"filename": f"src/{path[-2:]}.py"}, {"status": "removed"}]})

    host.answer = answer
    commits = await svc._fetch_connector_range(GITHUB, "aaa", "bbb", run_id=RUN)
    assert [(commit["sha"], commit["message"], commit["author"], commit["files"]) for commit in commits] == [
        ("c1", "c1", "Ada", ["src/c1.py"]), ("c2", "c2", "Ada", []), ("c3", "c3", "Ada", []), ("c4", "c4", "Ada", ["src/c4.py"])]


async def test_gitlabs_files_belong_to_the_commit_that_brought_the_run_to_its_state(host):
    host.answer = lambda _: httpx.Response(200, json={
        "commits": [{"id": "c1", "title": "first", "author_name": "Ada", "created_at": "2026-11-01"}, {"id": ""},
                    {"id": "c2", "message": "second\n\nbody", "web_url": "javascript:alert(1)"}],
        "diffs": [{"new_path": "src/pay.py"}, {"old_path": "gone.py"}, {"new_path": "src/cart.py"}]})
    first, second = await svc._fetch_gitlab_range(GITLAB, "aaa", "bbb", run_id=RUN)
    assert (first["sha"], first["message"], first["author"], first["committed_at"], first["files"]) == (
        "c1", "first", "Ada", "2026-11-01", [])
    assert (second["sha"], second["message"], second["author"], second["files"]) == (
        "c2", "second", None, ["src/pay.py", "src/cart.py"])
    assert second["web_url"] == "https://gitlab.example/acme/shop/-/commit/c2", "a link that is no web address reached the page"
    assert dict(host.requests[0].url.params) == {"from": "aaa", "to": "bbb"}


# -- Whether GitLab is asked at all ---------------------------------------------------


@pytest.mark.parametrize(("gate", "target", "ci_repo", "usable"), [
    (True, {}, "acme/shop", True),
    (True, {}, "ACME/Shop.git", True),
    (True, {}, None, True),
    (True, {"project_path": "4711"}, "acme/shop", True),
    (True, {}, "acme/other", False),
    (True, {"pat": None}, "acme/shop", False),
    (True, {"reason": "disabled"}, "acme/shop", False),
    (False, {}, "acme/shop", False),
    (ConnectionError("no database"), {}, "acme/shop", False),
], ids=["same", "written otherwise", "repo unknown", "by number", "another repo", "no token", "disabled", "switched off", "unreadable"])
async def test_gitlab_is_asked_only_for_the_runs_own_project(monkeypatch, gate, target, ci_repo, usable):
    stored = {"reason": None, "pat": "not-a-real-token", "base_url": "https://gitlab.example", "project_path": "acme/shop", **target}
    monkeypatch.setattr(gitlab, "_post_allowed", AsyncMock(side_effect=[gate]))
    monkeypatch.setattr(gitlab, "load_gitlab_target", AsyncMock(return_value=SimpleNamespace(**stored)))
    found = await svc._gitlab_connector_target(None, SimpleNamespace(id=RUN, project_id=uuid.uuid4(), ci_repo=ci_repo))
    assert (found is not None) is usable
    if usable:
        assert (found.base_url, found.project_path) == ("https://gitlab.example", stored["project_path"])


@pytest.fixture
def resolving(monkeypatch, host):
    """``resolve_commit_range`` over scripted rows; what it stores is in ``stored``."""
    stored = []
    run = SimpleNamespace(id=RUN, project_id=uuid.uuid4(), commit_hash="bbb", ci_repo="acme/shop")

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return False

        async def execute(self, _statement):
            return SimpleNamespace(scalar_one_or_none=lambda: run)

    async def keep(_db, _run, **values):
        stored.append(values)

    monkeypatch.setattr(svc, "AsyncSessionLocal", Session)
    monkeypatch.setattr(svc, "_get_row", AsyncMock(return_value=None))
    monkeypatch.setattr(svc, "_upsert_range", keep)
    monkeypatch.setattr(svc, "_post_allowed", AsyncMock(return_value=True))
    monkeypatch.setattr(svc, "_connector_target", AsyncMock(return_value=None))
    monkeypatch.setattr(svc, "_gitlab_connector_target", AsyncMock(return_value=GITLAB))
    host.answer = lambda _: httpx.Response(200, json={"commits": [{"id": "c1", "title": "first"}]})

    async def resolve(base: str):
        anchor = SimpleNamespace(id=uuid.uuid4(), commit_hash=base), svc.BASE_SOURCE_GREEN
        monkeypatch.setattr(svc, "resolve_base_anchor", AsyncMock(return_value=anchor))
        return await svc.resolve_commit_range(None, RUN)

    return SimpleNamespace(resolve=resolve, stored=stored, host=host)


async def test_a_project_without_a_usable_github_is_asked_for_on_gitlab(resolving):
    assert (await resolving.resolve("aaa"))["source"] == svc.SOURCE_CONNECTOR
    (kept,) = resolving.stored
    assert ([commit["sha"] for commit in kept["commits"]], kept["base_source"]) == (["c1"], svc.BASE_SOURCE_GREEN)
    assert [request.url.host for request in resolving.host.requests] == ["gitlab.example"]


async def test_two_runs_of_the_same_commit_have_nothing_between_them(resolving):
    """The stored row must not say that it is measured from a green run: nothing was."""
    assert await resolving.resolve("bbb") == {"source": svc.SOURCE_UNAVAILABLE, "base_source": svc.BASE_SOURCE_UNAVAILABLE}
    assert (resolving.stored[0]["commits"], resolving.stored[0]["base_source"]) == ([], svc.BASE_SOURCE_UNAVAILABLE)
    assert resolving.host.requests == []


@pytest.mark.parametrize(("stored", "again"), [
    ({"available": True}, False), ({"source": svc.SOURCE_CONNECTOR}, False), ({}, True),
    ({"source": svc.SOURCE_UNAVAILABLE, "resolved_at": "not a date"}, True),
    ({"source": svc.SOURCE_UNAVAILABLE, "resolved_at": "2020-01-01T00:00:00+00:00"}, True),
    ({"source": svc.SOURCE_UNAVAILABLE, "resolved_at": "2100-01-01T00:00:00"}, False),
], ids=["there is one", "answered, empty", "never asked", "unreadable", "long ago", "just now"])
def test_a_view_of_the_run_asks_again_only_after_a_pause(stored, again):
    assert svc.needs_resolution(stored) is again


# -- A range the uploader sent ----------------------------------------------------------


def test_the_count_of_changed_paths_stops_at_its_limit_and_says_so(monkeypatch):
    monkeypatch.setattr(svc, "TIA_MAX_TRACKED_PATHS", 3)
    runs = [SimpleNamespace(source=svc.SOURCE_CONNECTOR, base_source=svc.BASE_SOURCE_GREEN, resolved_at=None,
                            commits=[{"sha": "c1", "files": [f"{n}/a.py", f"{n}/b.py"]}]) for n in range(3)]
    ready = svc.compute_tia_readiness(runs)
    assert (ready["distinct_paths"], ready["distinct_paths_capped"], ready["commits_with_files"]) == (3, True, 3)
    assert svc.compute_tia_readiness(runs[:1])["distinct_paths_capped"] is False


def test_commits_sent_as_models_or_as_plain_text_are_told_apart():
    model = SimpleNamespace(model_dump=lambda: {"sha": " c1 ", "message": "first\nmore", "files": "src/pay.py"})
    assert svc.normalize_supplied_range([model, "c2", 7, {"sha": "c3", "files": ["a.py"]}, {"message": "no sha"}]) == [
        {"sha": "c1", "author": None, "message": "first", "files": [], "committed_at": None},
        {"sha": "c3", "author": None, "message": "", "files": ["a.py"], "committed_at": None}]


def test_a_changed_file_without_a_name_or_test_overlaps_with_nothing():
    locator = svc.build_locator([SimpleNamespace(test_name="test_pays", class_name="tests.shop.TestPay")])
    assert svc.path_overlap(locator, "") == 0.0 and svc.path_overlap(locator, "/") == 0.0
    assert svc.path_overlap(locator, "src/shop/pay.py") > 0
