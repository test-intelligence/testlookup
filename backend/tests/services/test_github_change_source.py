"""HTTP contract checks use no network and no live provider credentials."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import httpx
import pytest

from app.services import github_auth, github_checks_service, github_target, secret_service
from app.services import github_change_source as github
from app.services.change_source import ChangeUnavailable

pytestmark = pytest.mark.asyncio
BASE = "https://api.github.com"
REPO = "example/repo"
SHA = "c" * 40


def details(head="a", base="b", count=1, **overrides):
    repo = {"full_name": "Example/Repo"}
    return {
        "number": 7,
        "state": "open",
        "changed_files": count,
        "title": "Improve login",
        "body": "password=neverstorethis",
        "user": {"login": "user"},
        "head": {"sha": head * 40, "repo": repo},
        "base": {"sha": base * 40, "repo": repo, "ref": "main"},
        "html_url": "https://untrusted.invalid/",
        "draft": False,
        **overrides,
    }


def entry(path="service.py", **overrides):
    return dict(
        {
            "filename": path,
            "status": "modified",
            "sha": SHA,
            "patch": "+def login():",
            "raw_url": "https://untrusted.invalid/credentials",
        },
        **overrides,
    )


def source(base=BASE, paths=()):
    return github.GitHubChangeSource(github_target.GitHubTarget(base, "Example/Repo", "dummy-pat"), paths)


@pytest.fixture
def route(monkeypatch):
    monkeypatch.setattr(github.settings, "AI_OFFLINE_MODE", False)
    monkeypatch.setattr(github, "egress_block_reason", AsyncMock(return_value=None))

    def setup(handler):
        calls = []

        def client(*, scope, timeout):
            assert scope is github.IntegrationScope.GITHUB

            def transport(request):
                calls.append(request)
                return handler(request)

            return httpx.AsyncClient(transport=httpx.MockTransport(transport))

        monkeypatch.setattr(github, "create_integration_http_client", client)
        return calls

    return setup


def listing(number, second, **values):
    return details() | {"number": number, "updated_at": f"2026-10-22T00:00:{second:02d}Z"} | values


async def test_initial_open_then_recent_all_with_boundary_and_pagination(route, monkeypatch):
    monkeypatch.setattr(github, "_PER_PAGE", 2)
    page = [listing(9, 42), listing(7, 41)]
    calls = route(lambda req: httpx.Response(200, json=page))
    first, more = await source().updates(REPO, 1, None)
    assert more and [item.number for item in first] == [9, 7]
    assert dict(calls[0].url.params) == {
        "state": "open",
        "sort": "updated",
        "direction": "desc",
        "per_page": "2",
        "page": "1",
    }
    page[0]["state"] = "closed"
    result, more = await source().updates(REPO, 2, datetime(2026, 10, 22, 0, 0, 42, tzinfo=timezone.utc))
    assert not more and len(result) == 1 and result[0].state == "closed"
    assert calls[1].url.params["state"] == "all" and calls[1].url.params["page"] == "2"


@pytest.mark.parametrize(
    "payload",
    [
        [listing(5, 10), listing(6, 11)],
        [listing(4, 20, updated_at="2026-10-22")],
        [listing(4, 20, base={"repo": {"full_name": "other/repo"}})],
        [listing(True, 10)],
        [listing(7, 0, head={"sha": "bad"})],
        {"message": "private"},
    ],
)
async def test_invalid_poll_page_cannot_advance_cursor(route, payload):
    route(lambda _: httpx.Response(200, json=payload))
    with pytest.raises(ChangeUnavailable, match="incomplete"):
        await source().updates(REPO, 1, None)


async def test_rate_limit_reset_and_retry_after_are_both_respected(route, monkeypatch):
    monkeypatch.setattr(github.time, "time", lambda: 1000.75)
    route(
        lambda _: httpx.Response(
            403, headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1150", "Retry-After": "15"}
        )
    )
    with pytest.raises(ChangeUnavailable) as failure:
        await source().updates(REPO, 1, None)
    assert failure.value.retry_after == 151


async def test_excluded_bot_does_not_read_files_or_source(route):
    calls = route(lambda _: httpx.Response(200, json=details(user={"login": "Updates[bot]"})))
    reader = github.GitHubChangeSource(source().target, excluded_bots=("updates[bot]",))
    result = await reader.read(REPO, 7)
    assert len(calls) == 1
    assert result.change.author_login == "Updates[bot]" and not result.files


@pytest.mark.parametrize(
    ("base", "link"),
    [(BASE, "https://github.com"), ("https://git.example.org:444/api/v3", "https://git.example.org:444")],
)
async def test_same_snapshot_and_immutable_blobs_on_cloud_and_enterprise(route, base, link):
    def handle(request):
        assert str(request.url).startswith(f"{base}/repos/{REPO}/")
        assert request.headers["authorization"] == "Bearer dummy-pat"
        if request.url.path.endswith("/pulls/7"):
            pr = details()
            pr["head"]["repo"] = {"full_name": "fork/demo"}
            return httpx.Response(200, json=pr)
        if request.url.path.endswith("/files"):
            return httpx.Response(200, json=[entry(patch="+password=neverstorethis")])
        assert request.url.path.endswith(f"/git/blobs/{SHA}")
        assert "raw" in request.headers["accept"]
        return httpx.Response(200, content=b"password=neverstorethis")

    calls = route(handle)
    result = await source(base).read(REPO, 7)
    assert len(calls) == 4 and result.change.is_fork
    assert result.change.url == f"{link}/{REPO}/pull/7"
    assert not result.unlisted_files
    item = result.files[0]
    assert item.digest and len(item.digest) == 64
    assert "neverstorethis" not in (result.description + item.patch + item.content)
    assert "dummy-pat" not in repr(source(base))


@pytest.mark.parametrize("movement", ["head", "base"])
async def test_changed_commit_discards_every_file_and_restarts(route, movement):
    changed = details(**{movement: "e"})
    reads = iter([details(), changed, changed, changed])
    paths = iter(["old.py", "new.py"])

    def handle(request):
        if request.url.path.endswith("/files"):
            return httpx.Response(200, json=[entry(next(paths), status="removed")])
        return httpx.Response(200, json=next(reads))

    calls = route(handle)
    result = await source().read(REPO, 7)
    assert [x.path for x in result.files] == ["new.py"]
    assert getattr(result.change, movement + "_sha") == "e" * 40
    assert len(calls) == 6


async def test_moving_target_does_not_loop_forever(route):
    heads = iter("abcdef")
    calls = route(lambda r: httpx.Response(200, json=details(head=next(heads), count=0)))
    with pytest.raises(ChangeUnavailable, match="repeatedly"):
        await source().read(REPO, 7)
    assert len(calls) == 6


async def test_preserve_branch_only_in_memory_and_skip_generated_and_locked_blobs(route):
    files = [entry("assets/main.min.js"), entry("web/package-lock.json")]
    body = details(count=len(files))
    body["head"]["ref"] = "fix/QA-123"
    calls = route(lambda r: httpx.Response(200, json=files if r.url.path.endswith("/files") else body))
    fetched = await source().read(REPO, 7)
    assert fetched.head_branch == "fix/QA-123" and "QA-123" not in fetched.model_dump_json()
    assert [item.omitted for item in fetched.files] == ["generated", "lockfile"]
    assert len(calls) == 3


async def test_rename_cannot_reintroduce_an_excluded_file(route):
    file = entry("public.txt", status="renamed", previous_filename="private/a.env")
    calls = route(lambda r: httpx.Response(200, json=[file] if r.url.path.endswith("/files") else details()))
    result = await source(paths=("private/*",)).read(REPO, 7)
    assert result.files[0].omitted == "excluded" and len(calls) == 3


@pytest.mark.parametrize("malformed", [{"title": "bad\x00title"}, {"draft": None}, {"number": 11}])
async def test_inconsistent_metadata_stops_before_file_access(route, malformed):
    calls = route(lambda r: httpx.Response(200, json=details(**malformed)))
    with pytest.raises(ChangeUnavailable, match="invalid"):
        await source().read(REPO, 7)
    assert len(calls) == 1


async def test_pagination_still_names_files_beyond_the_limit(route):
    def handle(request):
        if request.url.path.endswith("/files"):
            start = 100 * (int(request.url.params["page"]) - 1)
            return httpx.Response(
                200, json=[entry(f"{i}.py", status="removed") for i in range(start, min(start + 100, 101))]
            )
        return httpx.Response(200, json=details(count=101))

    calls = route(handle)
    fetched = await source().read(REPO, 7)
    assert len(calls) == 4 and len(fetched.files) == 101
    assert sum(not item.omitted for item in fetched.files) == 40
    assert fetched.files[-1].path == "100.py" and fetched.files[-1].omitted == "limit"


async def test_restrictions_apply_before_download_and_on_streamed_size(route, monkeypatch):
    monkeypatch.setattr(github, "_MAX_CONTENT", 8)
    monkeypatch.setattr(github, "_MAX_TOTAL", 11)
    files = [
        entry(".env"),
        entry("vendor/code"),
        entry("none", patch=None),
        entry("big", patch="x" * 65537),
        entry("binary", patch="a"),
        entry("missing", patch="b"),
        entry("large", patch="c"),
        entry("ok", patch="d"),
        entry("over", patch="eee", status="removed"),
    ]
    blobs = iter(
        [
            httpx.Response(200, content=b"\x00"),
            httpx.Response(404),
            httpx.Response(200, content=b"x" * 9),
            httpx.Response(200, content=b"x" * 8),
        ]
    )

    def handle(request):
        if "/git/blobs/" in request.url.path:
            return next(blobs)
        if request.url.path.endswith("/files"):
            return httpx.Response(200, json=files)
        return httpx.Response(200, json=details(count=len(files)))

    calls = route(handle)
    result = await source(paths=("vendor/*",)).read(REPO, 7)
    assert [x.omitted for x in result.files] == [
        "excluded",
        "excluded",
        "unavailable",
        "limit",
        "binary",
        "unavailable",
        "limit",
        None,
        "limit",
    ]
    assert len(calls) == 7


async def test_report_unlistable_files_without_fabricating_names(route, monkeypatch):
    monkeypatch.setattr(github, "_LIST_LIMIT", 2)
    route(
        lambda r: httpx.Response(
            200,
            json=[entry(f"{i}.py", status="removed") for i in range(2)]
            if r.url.path.endswith("/files")
            else details(count=8),
        )
    )
    assert (await source().read(REPO, 7)).unlisted_files == 6


@pytest.mark.parametrize(
    "state,overrides",
    [
        ("draft", {"draft": True}),
        ("closed", {"state": "closed", "closed_at": "2026-01-01T00:00:00Z", "merged": False}),
        ("merged", {"state": "closed", "closed_at": "2026-01-01T00:00:00Z", "merged": True}),
    ],
)
async def test_no_file_access_for_ineligible_change(route, state, overrides):
    calls = route(lambda r: httpx.Response(200, json=details(merge_commit_sha=SHA, **overrides)))
    result = await source().read(REPO, 7)
    assert result.change.state == state and not result.files and len(calls) == 1
    assert result.change.merge_sha == (SHA if state == "merged" else None)


@pytest.mark.parametrize("extras", [{}, {"merged": "false"}, {"merged": None}])
async def test_ambiguous_closure_cannot_retire_drafts(route, extras):
    route(lambda r: httpx.Response(200, json=details(
        state="closed", closed_at="2026-01-01T00:00:00Z", **extras
    )))
    with pytest.raises(ChangeUnavailable):
        await source().read(REPO, 7)


@pytest.mark.parametrize(
    "status,headers,reason",
    [
        (401, {}, "access denied"),
        (403, {}, "access denied"),
        (404, {}, "not found"),
        (429, {"Retry-After": "45"}, "rate limit"),
        (403, {"X-RateLimit-Remaining": "0"}, "rate limit"),
        (500, {}, "could not be reached"),
        (302, {"Location": "https://untrusted.invalid"}, "could not be reached"),
        (200, {}, "incomplete"),
    ],
)
async def test_safe_errors_no_redirects_or_body_in_message(route, status, headers, reason):
    calls = route(lambda r: httpx.Response(status, headers=headers, content=b"private diagnostics"))
    with pytest.raises(ChangeUnavailable, match=reason) as error:
        await source().read(REPO, 7)
    assert "private" not in str(error.value) and len(calls) == 1
    if status == 429:
        assert error.value.retry_after == 45


async def test_transport_error_or_oversized_response_is_safe(route, monkeypatch):
    def timeout(_):
        raise httpx.ReadTimeout("private diagnostics")

    route(timeout)
    with pytest.raises(ChangeUnavailable, match="could not be reached"):
        await source().read(REPO, 7)
    route(lambda r: httpx.Response(200, json=details()))
    monkeypatch.setattr(github, "_MAX_TRANSFER", 30)
    with pytest.raises(ChangeUnavailable, match="download limit"):
        await source().read(REPO, 7)


async def test_offline_policy_and_repo_mismatch_stop_before_http(route, monkeypatch):
    calls = route(lambda r: pytest.fail("no HTTP expected"))
    with pytest.raises(ChangeUnavailable, match="access denied"):
        await source().read("wrong/repo", 7)
    monkeypatch.setattr(github, "egress_block_reason", AsyncMock(return_value="blocked"))
    with pytest.raises(ChangeUnavailable, match="outbound policy"):
        await source().read(REPO, 7)
    monkeypatch.setattr(github.settings, "AI_OFFLINE_MODE", True)
    with pytest.raises(ChangeUnavailable, match="Offline mode"):
        await source().read(REPO, 7)
    with pytest.raises(ChangeUnavailable, match="Offline mode"):
        await github.for_project(MagicMock(side_effect=AssertionError), uuid4(), REPO)
    assert calls == []


@pytest.mark.parametrize("kind", ["pat", "app"])
async def test_resolution_releases_database_before_token_exchange_and_read(route, monkeypatch, kind):
    db = AsyncMock()
    sessions = MagicMock()
    sessions.return_value.__aenter__.return_value = db
    row = SimpleNamespace(
        api_base_url=BASE,
        repo_owner="Example",
        repo_name="Repo",
        enabled=True,
        auth_kind=kind,
        installation_id=4,
    )
    monkeypatch.setattr(github_checks_service, "get_integration", AsyncMock(return_value=row))
    monkeypatch.setattr(github_checks_service, "_post_allowed", AsyncMock(side_effect=AssertionError))
    monkeypatch.setattr(secret_service, "read_secret", AsyncMock(return_value="dummy-pat"))
    monkeypatch.setattr(github.settings, "GITHUB_APP_API_BASE_URL", BASE)
    monkeypatch.setattr(
        github_auth, "load_app_config", AsyncMock(return_value={"app_id": "1", "private_key": "dummy"})
    )

    async def mint(base, installation_id, app):
        db.close.assert_awaited_once()
        assert base == BASE and installation_id == 4
        return "installation-token"

    monkeypatch.setattr(github_auth, "installation_token", mint)

    def handle(request):
        sessions.return_value.__aexit__.assert_awaited_once()
        expected = "installation-token" if kind == "app" else "dummy-pat"
        assert request.headers["authorization"] == f"Bearer {expected}"
        return httpx.Response(200, json=details(count=0))

    route(handle)
    reader = await github.for_project(sessions, uuid4(), REPO)
    assert (await reader.read(REPO, 7)).change.number == 7


async def test_delivery_branch_never_downloads_code_even_if_promoted(route):
    body = details()
    branch = "testlookup/pytest-" + "a" * 32
    body["head"]["ref"] = branch
    calls = route(lambda _: httpx.Response(200, json=body))
    result = await source().read(REPO,7)
    assert result.head_branch == branch and not result.files and len(calls) == 1
