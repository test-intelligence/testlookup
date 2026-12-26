"""Hermetic GitLab reader and project resolver contracts. No real Git host."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import httpx
import pytest

from app.core.config import settings
from app.services import change_hosts as hosts, gitlab_change_source as lab
from app.services.change_source import ChangeUnavailable, file_digest

pytestmark = pytest.mark.asyncio
BASE = "https://git.example.invalid/lab"
REPO = "team/nested/demo"
PROJECT = "/lab/api/v4/projects/team%2Fnested%2Fdemo"
MR = PROJECT + "/merge_requests/7"
HEAD = "c" * 40
PATCH = "@@ -1 +1 @@\n-old\n+new\n"


def details(head=HEAD, **extra):
    return {
        "iid": 7,
        "project_id": 42,
        "target_project_id": 42,
        "source_project_id": 42,
        "title": "Check tax",
        "description": "Apply the rate once.",
        "diff_refs": {"head_sha": head, "base_sha": "a" * 40},
        "sha": head,
        "target_branch": "main",
        "source_branch": "tax",
        "author": {"username": "tester"},
        "state": "opened",
        "draft": False,
        "changes_count": "1",
        "web_url": f"{BASE}/{REPO}/-/merge_requests/7",
        **extra,
    }


def diff(path="src/a.py", **more):
    return {
        "old_path": path,
        "new_path": path,
        "deleted_file": False,
        "diff": PATCH,
        **more,
    }


@pytest.mark.parametrize(
    "value",
    [
        "https://git lab.example",
        " https://lab.example",
        "https://git.example:",
        "https://git%20.example",
        "https://git.example/../lab",
        "https://user@git.example",
    ],
)
async def test_reject_ambiguous_credential_destinations(value):
    with pytest.raises(ValueError):
        hosts.https_base(value)


@pytest.fixture
def host(monkeypatch):
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", False)
    w = SimpleNamespace(
        calls=[],
        details=details(),
        rows=[diff()],
        content=b"new\n",
        statuses={},
        versions=[],
    )

    def handler(request):
        assert request.headers["PRIVATE-TOKEN"] == "dummy-pat"
        assert request.url.host == "git.example.invalid"
        path = request.url.raw_path.decode()
        w.calls.append(path)
        if path in w.statuses:
            return httpx.Response(
                w.statuses[path],
                content=b"do not leak",
                headers={
                    "location": "https://outside.invalid",
                    "retry-after": "12",
                },
            )
        if path.startswith(PROJECT + "/merge_requests?"):
            return httpx.Response(
                200, json=w.updates, headers={"Link": "https://wrong.invalid"}
            )
        if path == PROJECT + "/repository/commits/" + HEAD:
            return httpx.Response(200, json={"id": HEAD, "message": "Change\n\nAssisted-by: Claude Code"})
        if path == MR:
            return httpx.Response(
                200, json=w.versions.pop(0) if w.versions else w.details
            )
        if path.startswith(MR + "/diffs?"):
            page = int(request.url.params["page"])
            return httpx.Response(200, json=w.rows[(page - 1) * 100 : page * 100])
        if path.startswith(PROJECT + "/repository/archive.tar.gz?"):
            return httpx.Response(200, content=w.content)
        assert path.startswith(PROJECT + "/repository/files/")
        return httpx.Response(200, content=w.content)

    def client(**kwargs):
        assert kwargs["scope"] == lab.IntegrationScope.GITLAB
        return httpx.AsyncClient(transport=httpx.MockTransport(handler))

    monkeypatch.setattr(lab, "egress_block_reason", AsyncMock(return_value=None))
    monkeypatch.setattr(lab, "create_integration_http_client", client)
    w.reader = lab.GitLabChangeSource(
        hosts.GitLabTarget(BASE, REPO, "dummy-pat"), ("private/*",), ("robot",)
    )
    return w


async def test_exact_commit_read_for_attribution(host):
    assert await host.reader.agent_credit(REPO, "../main") is None
    assert await host.reader.agent_credit(REPO, HEAD) is True
    assert host.calls == [PROJECT + "/repository/commits/" + HEAD]


async def test_initial_poll_and_subsequent_all_states(host):
    from datetime import datetime, timezone

    row = {
        "iid": 11,
        "updated_at": "2026-01-02T13:28:16Z",
        "sha": HEAD,
        "state": "opened",
    }
    host.updates = [row | {"iid": i + 1} for i in range(100)]
    items, more = await host.reader.updates(REPO, 1, None)
    assert more and len(items) == 100 and "scope=all&state=opened" in host.calls[0]
    host.updates = [row | {"state": "merged"}]
    items, more = await host.reader.updates(
        REPO, 2, datetime(2026, 1, 1, tzinfo=timezone.utc)
    )
    assert not more and [i.state for i in items] == ["merged"]
    assert (
        "page=2" in host.calls[-1]
        and "state=all" in host.calls[-1]
        and "updated_after=" in host.calls[-1]
    )
    host.updates = [row | {"iid": True}]
    with pytest.raises(ChangeUnavailable):
        await host.reader.updates(REPO, 1, None)


async def test_multiple_pages_and_slot_limit_are_honest(host):
    host.rows = [diff(f"src/{i}.py") for i in range(105)]
    host.details["changes_count"] = "105"
    got = await host.reader.read(REPO, 7)
    assert len(got.files) == 105
    assert all(f.digest for f in got.files[:40])
    assert all(f.omitted == "limit" for f in got.files[40:])
    assert sum("/repository/files/" in p for p in host.calls) == 40
    assert host.calls[-2].endswith("page=2")


@pytest.mark.parametrize(
    "content,reason",
    [
        (b"a\0b", "binary"),
        (b"\xff", "binary"),
        (b"x" * (lab.MAX_CONTENT + 1), "limit"),
    ],
)
async def test_unreadable_blobs_have_no_digest(host, content, reason):
    host.content = content
    got = await host.reader.read(REPO, 7)
    (item,) = got.files
    assert item.omitted == reason and item.digest is item.patch is item.content is None


async def test_zero_is_distinct_from_a_missing_or_incomplete_file_list(host):
    host.rows = []
    with pytest.raises(ChangeUnavailable):
        await host.reader.read(REPO, 7)
    host.details["changes_count"] = 0
    assert not (await host.reader.read(REPO, 7)).files


async def test_same_patch_on_github_and_gitlab_yields_the_same_manifest(
    host, monkeypatch
):
    from app.services import github_change_source as hub, github_target
    from tests.services.test_github_change_source import details as pull, entry

    def handle(request):
        if request.url.path.endswith("/files"):
            return httpx.Response(200, json=[entry(path="src/a.py", patch=PATCH)])
        if "/git/blobs/" in request.url.path:
            return httpx.Response(200, content=host.content)
        return httpx.Response(200, json=pull(head="c", base="a"))

    monkeypatch.setattr(hub, "egress_block_reason", AsyncMock(return_value=None))
    monkeypatch.setattr(
        hub,
        "create_integration_http_client",
        lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(handle)),
    )
    reader = hub.GitHubChangeSource(
        github_target.GitHubTarget("https://api.github.com", "example/repo", "fake")
    )
    first = await reader.read("example/repo", 7)
    second = await host.reader.read(REPO, 7)
    assert first.files == second.files
    assert first.change.head_sha == second.change.head_sha
    assert first.change.base_sha == second.change.base_sha


async def test_reads_immutable_content_and_rechecks_both_revisions(host):
    got = await host.reader.read(REPO, 7)
    assert got.change.provider == "gitlab" and got.change.repository == REPO
    assert got.change.head_sha == HEAD and got.change.base_sha == "a" * 40
    assert got.description == host.details["description"] and got.head_branch == "tax"
    assert got.files[0].digest == file_digest(PATCH, "new\n")
    assert "dummy-pat" not in repr(host.reader)
    assert host.calls == [
        MR,
        MR + "/diffs?per_page=100&page=1",
        PROJECT + "/repository/files/src%2Fa.py/raw?ref=" + HEAD,
        MR,
    ]


async def test_head_change_restarts_the_read_once_and_never_mixes_files(host):
    later = details("e" * 40)
    host.versions = [details(), later, later, later]
    got = await host.reader.read(REPO, 7)
    assert got.change.head_sha == "e" * 40 and host.calls[-2].endswith(
        "ref=" + "e" * 40
    )
    host.versions = [details(), later, details(), later]
    with pytest.raises(ChangeUnavailable, match="changed repeatedly"):
        await host.reader.read(REPO, 7)


async def test_honours_old_paths_deletions_and_provider_limits(host):
    host.rows = [
        diff("safe.py", old_path="private/token"),
        diff("yarn.lock"),
        diff("gone.py", deleted_file=True),
        diff("collapsed.py", collapsed=True),
        diff("out.min.js"),
        diff("none", diff=""),
    ]
    host.details["changes_count"] = "9"
    got = await host.reader.read(REPO, 7)
    assert [f.omitted for f in got.files] == [
        "excluded",
        "lockfile",
        None,
        "limit",
        "generated",
        "unavailable",
    ]
    assert got.files[2].content is None and got.unlisted_files == 3
    assert len(host.calls) == 3


@pytest.mark.parametrize(
    "state, extra",
    [
        ("draft", {"draft": True}),
        (
            "merged",
            {
                "state": "merged",
                "merged_at": "2026-01-01T00:00:00Z",
                "merge_commit_sha": "d" * 40,
            },
        ),
        ("closed", {"state": "closed", "closed_at": "2026-01-01T00:00:00Z"}),
        ("open", {"author": {"username": "Robot"}}),
    ],
)
async def test_non_actionable_events_do_not_read_source(host, state, extra):
    host.details.update(extra)
    got = await host.reader.read(REPO, 7)
    assert got.change.state == state and not got.files and host.calls == [MR]


@pytest.mark.parametrize(
    "extra",
    [
        {"iid": 8},
        {"web_url": "https://malicious.invalid/team/nested/demo/-/merge_requests/7"},
        {"state": "closed"},
        {"target_project_id": 41},
        {"draft": "false"},
        {"sha": "f" * 40},
        {"changes_count": "1000+"},
    ],
)
async def test_incomplete_or_inconsistent_metadata_is_never_published(host, extra):
    host.details.update(extra)
    with pytest.raises(ChangeUnavailable):
        await host.reader.read(REPO, 7)


@pytest.mark.parametrize("code", [302, 403, 404, 429, 500])
async def test_no_redirects_and_sanitised_errors(host, code):
    host.statuses[MR] = code
    with pytest.raises(ChangeUnavailable) as error:
        await host.reader.read(REPO, 7)
    assert host.calls == [MR] and "do not leak" not in str(error.value)
    assert error.value.retry_after == (12 if code == 429 else None)


async def test_offline_wrong_repo_and_egress_denials_make_no_requests(
    host, monkeypatch
):
    with pytest.raises(ChangeUnavailable):
        await host.reader.read("other/team", 7)
    lab.egress_block_reason.return_value = "not allowed"
    with pytest.raises(ChangeUnavailable):
        await host.reader.read(REPO, 7)
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", True)
    with pytest.raises(ChangeUnavailable):
        await host.reader.read(REPO, 7)
    with pytest.raises(ChangeUnavailable):
        await hosts.resolve(
            MagicMock(side_effect=AssertionError), uuid4(), "gitlab", REPO
        )
    assert not host.calls


async def test_shared_resolver_never_crosses_host_project_or_path(host, monkeypatch):
    project = uuid4()
    sessions = MagicMock()
    monkeypatch.setattr(
        hosts.github_target,
        "resolve_github_target",
        AsyncMock(side_effect=AssertionError),
    )
    enabled = AsyncMock(return_value=True)
    monkeypatch.setattr(hosts.feature_flags, "is_enabled", enabled)
    target = hosts.gitlab_integration_service.GitLabTargetResolution(
        str(project), BASE, REPO, "dummy-pat"
    )
    load = AsyncMock(return_value=target)
    monkeypatch.setattr(hosts.gitlab_integration_service, "load_gitlab_target", load)
    for provider in ("ci", "unknown"):
        with pytest.raises(ChangeUnavailable):
            await hosts.resolve(sessions, project, provider, REPO)
    sessions.assert_not_called()
    assert (await lab.for_project(sessions, project, REPO)).target == host.reader.target
    sessions.return_value.__aexit__.assert_awaited_once()
    with pytest.raises(ChangeUnavailable):
        await lab.for_project(sessions, project, "another/project")
    with pytest.raises(ChangeUnavailable):
        await lab.for_project(sessions, uuid4(), REPO)
    enabled.return_value = False
    load.reset_mock()
    with pytest.raises(ChangeUnavailable):
        await lab.for_project(sessions, project, REPO)
    load.assert_not_awaited()
