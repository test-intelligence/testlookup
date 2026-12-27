"""Shared project change-reader contracts exercised with both native payload shapes."""

from datetime import datetime, UTC
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from app.services import bitbucket_source as base
from app.services.bitbucket_cloud import Cloud
from app.services.bitbucket_dc import DataCenter
from app.services.change_source import ChangeUnavailable, file_digest

pytestmark = pytest.mark.asyncio
HEAD = "a" * 40
OLD = "b" * 40
REPO = "shop/cart"


@pytest.mark.parametrize(
    "value",
    ["SHOP/Cart", "team_A-1/Cart-api_2.0", "team/.config", "x/" + "A" * 254],
)
async def test_repository_normalizes_project_keys_and_workspaces(value):
    assert base.repository(value) == value.lower()


@pytest.mark.parametrize(
    "value",
    [
        "",
        "shop",
        "/cart",
        "shop/",
        "shop/.",
        "shop/..",
        "shop/cart/extra",
        "a.b/cart",
        "shöp/cart",
        "shop/čart",
        "shop/cart\n",
        "shop/cart%2Fextra",
        "x/" + "a" * 255,
    ],
)
async def test_repository_requires_two_bounded_ascii_components(value):
    with pytest.raises(ValueError, match="repository slug"):
        base.repository(value)


def details(cloud, head=HEAD):
    common = dict(id=17, title="Price total", description="Use the total", state="OPEN")
    if cloud:

        def side(commit, branch):
            return dict(
                repository={"full_name": REPO},
                commit={"hash": commit},
                branch={"name": branch},
            )

        return dict(
            common,
            source=side(head, "new"),
            destination=side(OLD, "main"),
            updated_on="2026-01-01T00:00:00Z",
            author={"type": "user", "nickname": "ann"},
        )

    def ref(commit, branch):
        return dict(
            repository={"project": {"key": "SHOP"}, "slug": "cart"},
            latestCommit=commit,
            displayId=branch,
        )

    return dict(
        common,
        version=4,
        fromRef=ref(head, "new"),
        toRef=ref(OLD, "main"),
        updatedDate=1767225600000,
        author={"user": {"type": "NORMAL", "name": "ann"}},
    )


def item(cloud, old, new):
    if cloud:
        return {
            "status": "modified" if old == new else "renamed",
            "old": {"path": old},
            "new": {"path": new},
        }
    return {
        "type": "MODIFY" if old == new else "MOVE",
        "srcPath": {"toString": old},
        "path": {"toString": new},
    }


@pytest.fixture(params=[False, True], ids=["dc", "cloud"])
def site(monkeypatch, request):
    cloud = request.param
    target = base.Target(
        "bitbucket_cloud" if cloud else "bitbucket_dc",
        base.CLOUD if cloud else "https://stash.invalid/bitbucket",
        REPO,
        "example-only",
    )
    source = (Cloud if cloud else DataCenter)(target, ("blocked*",), ("bot",))
    w = SimpleNamespace(
        source=source,
        target=target,
        cloud=cloud,
        calls=[],
        versions=[],
        raw=details(cloud),
        files=[item(cloud, "cart.py", "cart.py")],
        old=b"previous\n",
        new=b"updated\n",
        error=None,
        offset=0,
    )

    def handler(req):
        url = str(req.url)
        w.calls.append(url)
        assert req.headers["Authorization"] == "Bearer example-only"
        assert url.startswith(target.root + "/")
        if w.error:
            return httpx.Response(
                w.error,
                headers={"retry-after": "59", "Location": "https://other.invalid"},
                content=b"private host message",
            )
        if url == target.pulls + "/17":
            return httpx.Response(200, json=w.versions.pop(0) if w.versions else w.raw)
        if "/src/" in url or "/raw/" in url:
            assert (
                url == source.raw("cart.py", OLD)
                or url == source.raw("cart.py", HEAD)
                or url == source.raw("cart.py", "c" * 40)
            )
            return httpx.Response(200, content=w.old if OLD in url else w.new)
        if "/commit" in url:
            return httpx.Response(
                200, json={"id": HEAD, "hash": HEAD, "message": "one subject"}
            )
        if url.startswith(target.pulls + "?"):
            values = [w.raw]
        else:
            assert (
                url.startswith(target.root + "/diffstat/" + HEAD + ".." + OLD)
                or "/changes?" in url
                or "/diffstat/" + "c" * 40 in url
            )
            values = w.files
        data = dict(size=len(values), values=values)
        if not cloud:
            data.update(isLastPage=True, start=w.offset)
        else:
            data.update(page=w.offset + 1)
        return httpx.Response(200, json=data)

    monkeypatch.setattr(base.settings, "AI_OFFLINE_MODE", False)
    monkeypatch.setattr(base, "egress_block_reason", AsyncMock(return_value=None))
    monkeypatch.setattr(
        base,
        "create_integration_http_client",
        lambda **kwargs: httpx.AsyncClient(
            transport=httpx.MockTransport(handler), follow_redirects=True
        ),
    )
    return w


async def test_bounded_pinned_read_and_poll(site):
    w = site
    result = await w.source.read(REPO, 17)
    assert result.change.url == w.target.link(17)
    assert (
        result.change.repository == REPO and result.change.provider == w.target.provider
    )
    assert result.change.author_login == "ann" and not result.change.is_fork
    (file,) = result.files
    assert (
        file.patch == "@@ -1 +1 @@\n-previous\n+updated\n"
        and file.content == "updated\n"
    )
    assert file.digest == file_digest(file.patch, file.content)
    assert "updated" not in result.model_dump_json()
    assert "example-only" not in repr(w.source)
    rows, more = await w.source.updates(REPO, 1, None)
    assert not more and rows[0].head == HEAD and rows[0].number == 17
    assert (await w.source.updates(REPO, 1, datetime(2026, 3, 1, tzinfo=UTC))) == (
        [],
        False,
    )
    assert await w.source.agent_credit(REPO, HEAD) is False


async def test_pinned_read_restarts_and_refuses_repeated_movement(site):
    w = site
    moved = details(w.cloud, "c" * 40)
    w.versions = [w.raw, moved, moved, moved]
    assert (await w.source.read(REPO, 17)).change.head_sha == "c" * 40
    w.versions = [w.raw, moved] * 3
    with pytest.raises(ChangeUnavailable):
        await w.source.read(REPO, 17)


async def test_exclude_both_sides_before_reading_and_refuse_duplicate_paths(site):
    w = site
    w.files = [
        item(w.cloud, "blocked/file", "safe"),
        item(w.cloud, "old", ".env.local"),
        item(w.cloud, "generated/file", "name.py"),
        item(w.cloud, "old", "go.sum"),
    ]
    result = await w.source.read(REPO, 17)
    assert [f.omitted for f in result.files] == [
        "excluded",
        "excluded",
        "generated",
        "lockfile",
    ]
    assert len(w.calls) == 3
    w.files *= 2
    with pytest.raises(ChangeUnavailable):
        await w.source.read(REPO, 17)


@pytest.mark.parametrize("error", [301, 403, 404, 429, 503])
async def test_provider_failure_is_safe_and_redirects_are_never_followed(site, error):
    w = site
    w.error = error
    with pytest.raises(ChangeUnavailable) as exc:
        await w.source.read(REPO, 17)
    assert "private" not in str(exc.value) and len(w.calls) == 1
    assert exc.value.retry_after == (59 if error == 429 else None)


async def test_refuse_wrong_repo_read_bot_branch_and_unsafe_paths(site):
    w = site
    with pytest.raises(ChangeUnavailable):
        await w.source.read("other/cart", 17)
    assert not w.calls
    w.files = [item(w.cloud, "old", "../other")]
    with pytest.raises(ChangeUnavailable):
        await w.source.read(REPO, 17)
    if w.cloud:
        w.raw["author"]["nickname"] = "bot"
    else:
        w.raw["author"]["user"]["name"] = "bot"
    assert not (await w.source.read(REPO, 17)).files
    w.raw["id"] = 18
    with pytest.raises(ChangeUnavailable):
        await w.source.read(REPO, 17)


async def test_offline_allowlist_is_limited_to_data_center_reads(site, monkeypatch):
    monkeypatch.setattr(base.settings, "AI_OFFLINE_MODE", True)
    monkeypatch.setattr(
        base.settings,
        "INTEGRATION_PRIVATE_ORIGIN_ALLOWLIST_BITBUCKET",
        "https://stash.invalid,https://api.bitbucket.org",
    )
    if site.cloud:
        with pytest.raises(ChangeUnavailable):
            await site.source.read(REPO, 17)
        assert not site.calls
    else:
        assert (await site.source.read(REPO, 17)).change.head_sha == HEAD
        assert site.calls and all(
            url.startswith("https://stash.invalid/bitbucket/") for url in site.calls
        )
        monkeypatch.setattr(
            base.settings, "INTEGRATION_PRIVATE_ORIGIN_ALLOWLIST_BITBUCKET", ""
        )
        count = len(site.calls)
        with pytest.raises(ChangeUnavailable):
            await site.source.read(REPO, 17)
        assert len(site.calls) == count


async def test_unexpected_paging_and_offline_without_permission(site, monkeypatch):
    w = site
    w.offset = 2
    with pytest.raises(ChangeUnavailable):
        await w.source.read(REPO, 17)
    w.calls.clear()
    monkeypatch.setattr(base.settings, "AI_OFFLINE_MODE", True)
    monkeypatch.setattr(base, "offline_git_origin", lambda *a: False)
    with pytest.raises(ChangeUnavailable):
        await w.source.read(REPO, 17)
    assert not w.calls


async def test_binary_oversize_and_closed_metadata(site):
    w = site
    for blob, reason in [
        (b"\0binary", "binary"),
        (b"x" * (base.MAX_CONTENT + 1), "limit"),
    ]:
        w.new = blob
        assert (await w.source.read(REPO, 17)).files[0].omitted == reason
    w.raw.update(
        state="MERGED",
        closedDate=1767225600000,
        properties={"mergeCommit": {"id": OLD}},
        merge_commit={"hash": OLD},
    )
    result = await w.source.read(REPO, 17)
    assert result.change.closed_at and result.change.merge_sha == OLD
    assert not result.files
