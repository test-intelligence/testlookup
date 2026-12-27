"""Exercise project-key authentication and offline change ingestion against PostgreSQL."""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import delete, select

from app.core.config import settings
from app.core.security import hash_token
from app.models.postgres import (
    ApiKey,
    ChangeRequest,
    ChangeSnapshot,
    GitHubIntegration,
)
from app.routers import build_changes
from app.services import change_snapshots, pr_draft_queue
from tests.integration.pr_draft_world import world as world


pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest.fixture
async def build(world, monkeypatch):
    w = world
    w.app.include_router(build_changes.router)
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", True)
    w.flag = AsyncMock(return_value=True)
    monkeypatch.setattr(build_changes.feature_flags, "is_enabled", w.flag)
    w.limit = AsyncMock()
    monkeypatch.setattr(build_changes, "enforce_ingest_rate_limit", w.limit)
    w.url = f"/api/v1/projects/{w.pid}/change-requests/upload"
    w.payload = {
        "repository": "org/repo",
        "number": 11,
        "base_sha": "a" * 40,
        "head_sha": "b" * 40,
        "base_branch": "main",
        "title": "Build change",
        "files": [
            {
                "path": "a.py",
                "patch": "@@ -0,0 +1 @@\n+secret-source",
                "content": "secret-source",
            },
            {"path": ".env", "patch": "do not include"},
            {"path": "x.py", "omitted": "unavailable"},
        ],
        "unlisted_files": 2,
    }
    async with w.sessions.begin() as db:
        await db.execute(delete(GitHubIntegration).filter_by(project_id=w.pid))
        for name, user, project, scope in (
            ("write", w.lead, w.pid, "stream:write"),
            ("global_key", w.lead, None, "project:write"),
            ("other_key", w.lead, w.other, "project:write"),
            ("limited_key", w.limited, w.pid, "project:write"),
            ("read", w.lead, w.pid, "project:read"),
        ):
            token = str(uuid4())
            setattr(w, name, {"X-API-Key": token})
            db.add(
                ApiKey(
                    name=name,
                    key_hash=hash_token(token),
                    key_hint=token[:8],
                    user_id=user.id,
                    project_id=project,
                    scopes=[scope],
                )
            )
    return w


async def test_offline_upload_is_an_isolated_idempotent_manifest(build):
    w = build
    first = await w.client.post(w.url, json=w.payload, headers=w.write)
    assert first.status_code == 200, first.text
    receipt = first.json()
    assert receipt["provenance"] == "build_reported"
    assert receipt["included"] == 1 and receipt["omitted"] == 4
    assert (
        await w.client.post(w.url, json=w.payload, headers=w.write)
    ).json() == receipt
    async with w.sessions() as db:
        request = (
            await db.scalars(select(ChangeRequest).filter_by(project_id=w.pid))
        ).one()
        assert (
            request.provider == "ci"
            and not request.url
            and request.author_login is None
        )
        row = (
            await db.scalars(
                select(ChangeSnapshot).filter_by(change_request_id=request.id)
            )
        ).one()
        assert row.state == "ready" and str(row.id) == receipt["snapshot_id"]
        assert len(row.files[0]["digest"]) == 64 and "secret-source" not in repr(
            row.files
        )
        assert "do not include" not in repr(row.omitted_files)
        assert row.omitted_files[0]["omitted"] == "excluded"
    assert await pr_draft_queue.claim(w.sessions) is None


async def test_build_reports_expire_without_a_host_closure(build):
    w = build
    assert (
        await w.client.post(w.url, json=w.payload, headers=w.write)
    ).status_code == 200
    now = datetime.now(timezone.utc)
    async with w.sessions.begin() as db:
        row = await db.scalar(select(ChangeRequest).filter_by(project_id=w.pid))
        row.updated_at = now - timedelta(days=60) + timedelta(seconds=1)
        await db.flush()
        await change_snapshots.expire_closed(db, now=now)
        assert await db.scalar(
            select(ChangeSnapshot).filter_by(change_request_id=row.id)
        )
        await change_snapshots.expire_closed(db, now=now + timedelta(seconds=1))
        assert not await db.scalar(
            select(ChangeSnapshot).filter_by(change_request_id=row.id)
        )


async def test_build_replay_cannot_change_bytes_or_restore_an_older_head(build):
    w = build

    async def send(**updates):
        return (
            await w.client.post(w.url, json=w.payload | updates, headers=w.write)
        ).status_code

    assert await send() == 200
    assert await send(files=[{"path": "a.py", "patch": "different"}]) == 409
    assert await send(head_sha="c" * 40) == 200
    assert await send() == 409
    async with w.sessions() as db:
        request = await db.scalar(select(ChangeRequest).filter_by(project_id=w.pid))
        assert request.head_sha == "c" * 40
        rows = await db.scalars(
            select(ChangeSnapshot).filter_by(change_request_id=request.id)
        )
        assert {s.head_sha: s.state for s in rows} == {
            "b" * 40: "superseded",
            "c" * 40: "ready",
        }


async def test_project_write_key_ownership_membership_and_opt_in_required(build):
    w = build
    for headers in [{}, w.other_key, w.limited_key, w.read, w.global_key]:
        r = await w.client.post(w.url, json=w.payload, headers=headers)
        assert r.status_code == (403 if headers else 401)
    w.flag.return_value = False
    assert (
        await w.client.post(w.url, json=w.payload, headers=w.write)
    ).status_code == 403
    w.limit.assert_not_awaited()
    async with w.sessions() as db:
        assert (
            await db.scalar(select(ChangeRequest).filter_by(project_id=w.pid)) is None
        )


async def test_size_limits_and_validation_do_not_echo_source(build):
    w = build
    for payload in (
        w.payload | {"provider": "github"},
        w.payload | {"files": [{"path": "../outside", "patch": "secret-source"}]},
    ):
        response = await w.client.post(w.url, json=payload, headers=w.write)
        assert response.status_code == 422 and "secret-source" not in response.text
    headers = w.write | {"Content-Type": "application/json"}

    async def chunks():
        for _ in range(5):
            yield b"x" * 1024 * 1024

    for body in (b"x" * (build_changes.MAX_BODY + 1), chunks()):
        assert (
            await w.client.post(w.url, content=body, headers=headers)
        ).status_code == 413
    assert (
        await w.client.post(w.url, content=b"not json", headers=w.write)
    ).status_code == 415


async def test_local_cli_collector_to_postgres(build, tmp_path, monkeypatch):
    """Use real committed data without installing a Git host or contacting one."""
    import subprocess
    from pathlib import Path

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "cli"))
    from testlookup_cli.build_change import collect

    def git(*args):
        return subprocess.check_output(
            ["git", "-C", str(tmp_path), *args], text=True
        ).strip()

    git("init", "-q", "-b", "main")
    git("config", "user.email", "fixture@example.invalid")
    git("config", "user.name", "QA")
    git("config", "commit.gpgsign", "false")
    git("commit", "-qm", "base", "--allow-empty")
    base = git("rev-parse", "HEAD")
    (tmp_path / "app.py").write_text("def total(): return 2\n")
    (tmp_path / ".env").write_text("excluded")
    git("add", "-f", ".")
    git("commit", "-qm", "head")
    head = git("rev-parse", "HEAD")
    payload = collect(
        tmp_path,
        repository="team/app",
        number=15,
        title="Fix totals",
        base=base,
        head=head,
        excludes=(),
    )
    assert (
        "def total()"
        in next(f for f in payload["files"] if f["path"] == "app.py")["patch"]
    )
    assert (
        "excluded"
        == next(f for f in payload["files"] if f["path"] == ".env")["omitted"]
    )
    r = await build.client.post(build.url, json=payload, headers=build.write)
    assert r.status_code == 200, r.text
    assert r.json()["included"] == r.json()["omitted"] == 1
    async with build.sessions() as db:
        request = await db.scalar(select(ChangeRequest).filter_by(project_id=build.pid))
        snapshot = await db.scalar(
            select(ChangeSnapshot).filter_by(change_request_id=request.id)
        )
        assert snapshot.head_sha == head and snapshot.base_sha == base
        assert "def total()" not in repr(snapshot.files)
