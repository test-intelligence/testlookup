"""Simulated GitHub contract for the separate, operator-controlled delivery step."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4
import json
import httpx
import pytest

from app.core.config import settings
from app.services.pytest_delivery import Accepted
from app.services.pytest_delivery_approval import Bundle
from app.worker.deliver_pytest import GitHub, Unavailable

pytestmark = pytest.mark.asyncio
HEAD = "a" * 40
BASE = "b" * 40
SHA = "c" * 40
REPO = {"full_name": "acme/demo", "fork": False}
ROOT = "/repos/acme/demo"
CONTENT = "def test_boundary():\n    assert eligible(7)\n"


@pytest.fixture
async def remote(monkeypatch):
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", False)
    file = Accepted(
        uuid4(), uuid4(), HEAD, BASE, "tests/test_boundary.py", CONTENT, ("M2",)
    )
    bundle = Bundle(
        uuid4(),
        uuid4(),
        11,
        "acme/demo",
        "https://api.github.com",
        HEAD,
        BASE,
        "binding",
        (file,),
    )
    target = "features/tax"
    branch = "testlookup/pytest-" + bundle.request.hex
    pr = {
        "number": 11,
        "state": "open",
        "draft": False,
        "merged": False,
        "head": {"repo": dict(REPO), "ref": target, "sha": HEAD},
        "base": {"repo": dict(REPO), "sha": BASE},
    }
    w = SimpleNamespace(
        writes=[],
        pulls=[],
        exists=False,
        bundle=bundle,
        pr=pr,
        check=AsyncMock(return_value=bundle),
        head=HEAD,
        branch=branch,
        tree=[],
        truncated=False,
    )

    def handle(request):
        assert request.url.host == "api.github.com"
        path = request.url.path.removeprefix(ROOT)
        if request.method == "GET":
            if path == "/user":
                return httpx.Response(200, json={"id": 42})
            if path == "/pulls/99":
                return httpx.Response(200, json=getattr(w, "updated", w.pulls[0]))
            if path == "/pulls/11":
                return httpx.Response(200, json=w.pr)
            if path == "/pulls":
                assert request.url.params["state"] == "all"
                assert request.url.params["head"] == "acme:" + branch
                return httpx.Response(200, json=w.pulls)
            if path == "/git/matching-refs/heads/" + branch:
                return httpx.Response(200, json=[{"ref": branch}] if w.exists else [])
            if path.startswith("/git/ref/heads/"):
                name = path.removeprefix("/git/ref/heads/")
                assert name in {target, branch}
                return httpx.Response(
                    200,
                    json={
                        "ref": "refs/heads/" + name,
                        "object": {
                            "type": "commit",
                            "sha": SHA if name == branch else w.head,
                        },
                    },
                )
            assert path == "/git/trees/" + HEAD
            return httpx.Response(
                200, json={"truncated": w.truncated, "tree": w.tree, "sha": "0" * 40}
            )
        body = json.loads(request.content)
        w.writes.append((request.method, path, body))
        if request.method == "PATCH":
            assert path == "/pulls/99" and set(body) == {"body"}
            w.pulls[0].update(body)
            return httpx.Response(200, json=w.pulls[0])
        assert request.method == "POST"
        if path == "/git/trees":
            assert body["tree"] == [
                dict(type="blob", mode="100644", content=CONTENT, path=file.path)
            ]
            assert body["base_tree"] == "0" * 40
            return httpx.Response(201, json={"sha": "1" * 40})
        if path == "/git/commits":
            assert body["parents"] == [HEAD] and body["tree"] == "1" * 40
            return httpx.Response(201, json={"sha": SHA})
        if path == "/git/refs":
            assert body == {"ref": "refs/heads/" + branch, "sha": SHA}
            if w.exists:
                return httpx.Response(422, json={"message": "private"})
            w.exists = True
            return httpx.Response(
                201, json={"ref": body["ref"], "object": {"sha": SHA}}
            )
        assert path == "/pulls"
        assert (
            body["draft"] is True and body["base"] == target and body["head"] == branch
        )
        assert (
            str(file.case) in body["body"]
            and file.path in body["body"]
            and CONTENT not in body["body"]
        )
        w.pulls.append(
            {
                "number": 99,
                "state": "open",
                "user": {"id": 42},
                "draft": True,
                "body": body["body"],
                "base": {"repo": REPO, "ref": target, "sha": HEAD},
                "head": {"repo": REPO, "ref": branch, "sha": SHA},
            }
        )
        return httpx.Response(201, json=w.pulls[0])

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        w.client = client
        w.sender = GitHub(client, bundle, w.check)
        yield w


async def test_single_new_ref_and_one_draft_even_after_ambiguous_retry(remote):
    w = remote
    link = await w.sender.run()
    assert link == "https://github.com/acme/demo/pull/99"
    assert await w.sender.run() == link
    assert [v[1] for v in w.writes] == [
        "/git/trees",
        "/git/commits",
        "/git/refs",
        "/pulls",
    ]
    assert w.check.await_count == 4
    extra = replace(
        w.bundle.files[0], case=uuid4(), file=uuid4(), path="tests/test_later.py"
    )
    changed = replace(w.bundle, files=(*w.bundle.files, extra))
    another = GitHub(w.client, changed, AsyncMock(return_value=changed))
    assert "patches" in await another.run()
    assert "patches" in await another.run()
    assert len(w.writes) == 5 and w.writes[-1][:2] == ("PATCH", "/pulls/99")


@pytest.mark.parametrize(
    "drift",
    [
        "branch",
        "closed",
        "fork",
        "sha",
        "collision",
        "link",
        "truncated",
        "approval",
        "offline",
    ],
)
async def test_no_write_on_stale_or_ambiguous_target(remote, monkeypatch, drift):
    w = remote
    if drift == "branch":
        w.head = "4" * 40
    elif drift == "closed":
        w.pr["state"] = "closed"
    elif drift == "fork":
        w.pr["head"]["repo"]["full_name"] = "other/demo"
    elif drift == "sha":
        w.pr["base"]["sha"] = "5" * 40
    elif drift == "collision":
        w.tree = [{"path": "tests/TEST_boundary.py", "type": "blob"}]
    elif drift == "link":
        w.tree = [{"path": "tests", "type": "blob"}]
    elif drift == "truncated":
        w.truncated = True
    elif drift == "approval":
        w.check.return_value = replace(w.bundle, binding="new")
    else:
        monkeypatch.setattr(settings, "AI_OFFLINE_MODE", True)
    with pytest.raises(Unavailable):
        await w.sender.run()
    assert not w.writes


async def test_never_reuse_or_force_update_an_existing_ref(remote):
    w = remote
    w.exists = True
    with pytest.raises(Unavailable):
        await w.sender.run()
    assert not w.pulls and not w.writes


async def test_revocation_before_branch_creation_stops_without_ref(remote):
    w = remote
    w.check.side_effect = [w.bundle, w.bundle, replace(w.bundle, head="changed")]
    with pytest.raises(Unavailable):
        await w.sender.run()
    assert not w.exists


@pytest.mark.parametrize("drift", ["owner", "promoted", "target", "foreign"])
async def test_never_change_an_unrelated_or_human_promoted_pr(remote, drift):
    w = remote
    await w.sender.run()
    pr = w.pulls[0]
    if drift == "owner":
        pr["user"] = {"id": 99}
    elif drift == "promoted":
        pr["draft"] = False
    elif drift == "target":
        pr["base"]["ref"] = "main"
    else:
        pr["body"] = "another description"
    with pytest.raises(Unavailable):
        await w.sender.run()
    assert len(w.writes) == 4


async def test_do_not_overwrite_a_concurrent_review_edit(remote):
    w = remote
    await w.sender.run()
    w.pulls[0]["body"] += "\nreview note"
    w.updated = w.pulls[0] | {"body": "being edited"}
    with pytest.raises(Unavailable):
        await w.sender.run()
    assert len(w.writes) == 4


@pytest.mark.parametrize(
    "api,repo",
    [("https://other.invalid", "acme/demo"), ("https://api.github.com", "acme/other")],
)
async def test_credentials_cannot_follow_a_changed_repository_or_origin(
    remote, monkeypatch, api, repo
):
    from app.worker import deliver_pytest as command
    from unittest.mock import MagicMock

    factory = MagicMock()
    monkeypatch.setattr(command, "get_session_factory", lambda: factory)
    monkeypatch.setattr(
        command.delivery, "approved", AsyncMock(return_value=remote.bundle)
    )
    client = MagicMock()
    monkeypatch.setattr(command, "create_integration_http_client", client)
    with pytest.raises(Unavailable):
        await command.publish(remote.bundle.project, uuid4(), api, repo, "test-only")
    client.assert_not_called()
