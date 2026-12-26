"""PR context joins, snapshot races and project-scoped Jira reads."""

from datetime import datetime, timezone
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import select, update

from app.core.config import settings
from app.core.test_library_vocab import normalize_requirement_key
from app.models.postgres import (
    CanonicalTestCase as Canonical,
    ChangeRequestSettings,
    ChangeSnapshot,
    KnowledgeChunk,
    KnowledgeSource,
    ManagedTestCase,
    Project,
    TestCaseRequirementLink as Link,
    TestSuite as Suite,
)
from app.services import (
    change_request_settings as drafts,
    change_snapshots as snapshots,
)
from app.services import pr_draft_material as material
from app.services.connectors.base import ConnectorFetchError, FetchedContent
from app.services.pr_draft_author import DraftAuthorBlocked
from tests.integration.pr_draft_world import world as world
from tests.services.test_pr_draft_context import example

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest.fixture
async def ready(world, monkeypatch):
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", False)
    monkeypatch.setattr(
        drafts.feature_flags, "is_enabled", AsyncMock(return_value=True)
    )
    monkeypatch.setattr(
        material.defect_jira_service,
        "resolve_jira_config",
        AsyncMock(
            return_value={
                "enabled": True,
                "domain": "jira.invalid",
                "default_project_key": "BILL",
            }
        ),
    )
    state = (await world.client.get(world.path)).json()
    result = await world.client.put(
        world.path, json={"target": state["target"], "enabled": True}
    )
    assert result.json()["enabled"]
    fetched = example()
    world.source = fetched.model_copy(
        update={
            "change": fetched.change.model_copy(
                update={
                    "repository": "acme/demo",
                    "url": "https://github.com/acme/demo/pull/11",
                }
            )
        }
    )
    async with world.sessions.begin() as db:
        await db.execute(
            update(Project).where(Project.id == world.pid).values(jira_project_key="QA")
        )
        # A concurrent scheduler test must not claim this fixture while the
        # simulated Jira client checks for leaked locks with NOWAIT.
        await db.execute(
            update(ChangeRequestSettings)
            .where(ChangeRequestSettings.project_id == world.pid)
            .values(poll_due_at=datetime(2099, 1, 1, tzinfo=timezone.utc))
        )
        row = await snapshots.observe(db, world.pid, world.source.change)
        await snapshots.advance(db, world.pid, row.id, row.revision, "fetching")
        await snapshots.advance(
            db, world.pid, row.id, row.revision, "ready", fetched=world.source
        )
        world.snapshot, world.revision = row.id, row.revision
    return world


async def collect(w):
    return await material.collect_context(
        w.sessions, w.pid, w.snapshot, w.revision, w.source, byte_budget=6000
    )


async def test_build_report_cannot_borrow_github_consent_for_the_same_head(ready):
    from app.services import build_change

    w = ready
    change = w.source.change
    report = build_change.BuildReport.model_validate(
        {
            "repository": change.repository,
            "number": change.number,
            "base_sha": change.base_sha,
            "head_sha": change.head_sha,
            "base_branch": change.base_branch,
            "title": change.title,
            "files": [
                {"path": "app.py", "patch": "@@ -1 +1 @@\n-a\n+b", "content": "b"}
            ],
        }
    )
    async with w.sessions.begin() as db:
        row = await build_change.report(db, w.pid, report)
        assert row.id != w.snapshot
        w.snapshot, w.revision = row.id, row.revision
    w.source = report.prepare(())
    with pytest.raises(snapshots.StaleSnapshot):
        await collect(w)
    async with w.sessions() as db:
        assert (await db.get(ChangeSnapshot, w.snapshot)).context_hash is None


async def test_reads_permitted_tickets_and_project_material_in_one_repeatable_context(
    ready, monkeypatch
):
    w = ready
    calls = []

    async def fetch(self, url, external_id, *, jira_project_key):
        assert jira_project_key == "QA" and external_id in {"QA-7", "QA-8"}
        # No database connection or row lock should remain during HTTP.
        assert w.sessions.kw["bind"].pool.checkedout() == 0
        async with w.sessions() as db:
            assert await db.scalar(
                select(ChangeSnapshot)
                .filter_by(id=w.snapshot)
                .with_for_update(nowait=True)
            )
            assert await db.scalar(
                select(ChangeRequestSettings)
                .filter_by(project_id=w.pid)
                .with_for_update(nowait=True)
            )
        calls.append(external_id)
        if external_id == "QA-8":
            raise ConnectorFetchError("ticket is missing and this message is private")
        return FetchedContent("Accept a discount", "", "Discount", "")

    monkeypatch.setattr(material.JiraKnowledgeConnector, "fetch_content", fetch)
    async with w.sessions.begin() as db:
        for pid in (w.pid, w.other):
            name = "QA" if pid == w.pid else "Unrelated"
            suite = Suite(project_id=pid, name=name)
            case = ManagedTestCase(project_id=pid, title=f"{name} discount")
            db.add_all([suite, case])
            await db.flush()
            db.add(
                Canonical(
                    project_id=pid,
                    test_suite_id=suite.id,
                    test_name=f"{name}_cart_test",
                    test_fingerprint=uuid4().hex,
                )
            )
            db.add(
                Link(
                    project_id=pid,
                    test_case_id=case.id,
                    requirement_key="QA-7",
                    requirement_key_norm=normalize_requirement_key("QA-7"),
                    requirement_title=f"{name} rule",
                )
            )
            for classification in ("internal", "restricted"):
                source = KnowledgeSource(
                    project_id=pid,
                    source_type="uploaded_document",
                    title="Cart",
                    classification=classification,
                    canonical_url=f"doc://{uuid4()}",
                    sync_status="synced",
                )
                db.add(source)
                await db.flush()
                db.add(
                    KnowledgeChunk(
                        project_id=pid,
                        source_id=source.id,
                        chunk_index=0,
                        token_count=3,
                        chunk_text_preview=f"{name} {classification} policy",
                        vector_id=uuid4().hex,
                    )
                )
    context = await collect(w)
    assert calls == ["QA-7", "QA-8"]
    assert context == await collect(w)
    assert {
        "ticket",
        "function",
        "added",
        "removed",
        "requirement",
        "knowledge",
        "test",
        "case",
    } <= {p.kind for p in context.items.values()}
    assert "QA rule" in context.payload and "QA internal policy" in context.payload
    assert "Unrelated" not in context.payload and "restricted" not in context.payload
    assert "message is private" not in repr(context)
    assert {o.reason for o in context.omitted} == {
        "ticket unavailable",
        "outside project scope",
    }
    async with w.sessions() as db:
        row = await db.get(ChangeSnapshot, w.snapshot)
        assert row.context_hash == context.digest
        assert "discount" not in str(vars(row)) and "return 2" not in str(vars(row))

    async def only_drafting(flag, **kwargs):
        return flag == drafts.FLAG

    monkeypatch.setattr(drafts.feature_flags, "is_enabled", only_drafting)
    reduced = await collect(w)
    assert not any(
        p.kind in {"requirement", "knowledge"} for p in reduced.items.values()
    )
    assert reduced.digest != context.digest


async def test_unbound_project_never_inherits_access_to_the_instances_default_ticket(
    ready, monkeypatch
):
    w = ready
    async with w.sessions.begin() as db:
        await db.execute(
            update(Project).where(Project.id == w.pid).values(jira_project_key=None)
        )
    fetch = AsyncMock()
    monkeypatch.setattr(material.JiraKnowledgeConnector, "fetch_content", fetch)
    assert all(p.kind != "ticket" for p in (await collect(w)).items.values())
    fetch.assert_not_awaited()


async def test_changed_blob_cannot_reuse_the_snapshot_manifest(ready, monkeypatch):
    w = ready
    item = w.source.files[0]
    async with w.sessions() as db:
        digest = (await db.get(ChangeSnapshot, w.snapshot)).files[0]["digest"]
    forged = item.model_copy(update={"digest": digest, "content": "other content"})
    w.source = w.source.model_copy(update={"files": (forged,)})
    fetch = AsyncMock()
    monkeypatch.setattr(material.JiraKnowledgeConnector, "fetch_content", fetch)
    with pytest.raises(snapshots.StaleSnapshot):
        await collect(w)
    fetch.assert_not_awaited()


@pytest.mark.parametrize("change", ["revision", "jira", "off", "exclude"])
async def test_races_cannot_write_a_stale_context_hash(ready, monkeypatch, change):
    w = ready

    async def fetch(*args, **kwargs):
        async with w.sessions.begin() as db:
            if change == "revision":
                await db.execute(
                    update(ChangeSnapshot)
                    .where(ChangeSnapshot.id == w.snapshot)
                    .values(revision=w.revision + 1)
                )
            elif change == "exclude":
                await db.execute(
                    update(ChangeRequestSettings)
                    .where(ChangeRequestSettings.project_id == w.pid)
                    .values(excluded_paths=["*.py"])
                )
            elif change == "jira":
                await db.execute(
                    update(Project)
                    .where(Project.id == w.pid)
                    .values(jira_project_key="OTHER")
                )
            else:
                await db.execute(
                    update(ChangeRequestSettings)
                    .where(ChangeRequestSettings.project_id == w.pid)
                    .values(enabled=False)
                )
        return FetchedContent("stale", "", "", "")

    monkeypatch.setattr(material.JiraKnowledgeConnector, "fetch_content", fetch)
    with pytest.raises((snapshots.StaleSnapshot, DraftAuthorBlocked)):
        await collect(w)
    async with w.sessions() as db:
        assert (await db.get(ChangeSnapshot, w.snapshot)).context_hash is None
