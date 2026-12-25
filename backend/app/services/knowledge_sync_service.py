"""
Knowledge source sync orchestration, MinIO storage, freshness, and observability (RAG-4/6).

Orchestrates the full sync lifecycle:
1. Fetch content via connector
2. Store raw content in MinIO
3. Delegate to chunking service for indexing
4. Record sync events for audit trail
5. Compute freshness state
"""
from __future__ import annotations

import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.postgres import (
    KnowledgeChunk,
    KnowledgeSource,
    KnowledgeSourceType,
    KnowledgeSyncEvent,
    KnowledgeSyncStatus,
)
import structlog

from app.services.connectors.base import ConnectorFetchError, ConnectorScopeRefused, FetchedContent
from app.services.connectors.registry import bind_to_deployment, get_connector

logger = structlog.get_logger(__name__)


# ── Stale thresholds ──────────────────────────────────────────────────────────

_STALE_THRESHOLDS_HOURS: dict[str, int] = {
    KnowledgeSourceType.JIRA_ISSUE.value: 24,
    KnowledgeSourceType.JIRA_EPIC.value: 24,
    KnowledgeSourceType.CONFLUENCE_PAGE.value: 24,
    KnowledgeSourceType.INTERNAL_URL.value: 168,
    KnowledgeSourceType.EXTERNAL_URL.value: 168,
    KnowledgeSourceType.UPLOADED_DOC.value: -1,  # never stale
}


# Source types whose sync fetches from an EXTERNAL / hosted system over the
# network. These must not egress when ``AI_OFFLINE_MODE`` is on. ``INTERNAL_URL``
# is in the set: the type is only a label the caller picks, and it is fetched
# by the same connector as ``EXTERNAL_URL``, which refuses private addresses,
# so such a source can only ever reach a public host. Only ``UPLOADED_DOC``
# (read from the deployment's own object storage) is left out.
_EXTERNAL_FETCH_TYPES: frozenset[str] = frozenset({
    KnowledgeSourceType.JIRA_ISSUE.value,
    KnowledgeSourceType.JIRA_EPIC.value,
    KnowledgeSourceType.CONFLUENCE_PAGE.value,
    KnowledgeSourceType.INTERNAL_URL.value,
    KnowledgeSourceType.EXTERNAL_URL.value,
})

# Source types read through the deployment's one Jira account.
_JIRA_FETCH_TYPES: frozenset[str] = frozenset({
    KnowledgeSourceType.JIRA_ISSUE.value,
    KnowledgeSourceType.JIRA_EPIC.value,
})

# Source types fetched by the URL connector, which takes the domain allow-list.
_URL_FETCH_TYPES: frozenset[str] = frozenset({
    KnowledgeSourceType.INTERNAL_URL.value,
    KnowledgeSourceType.EXTERNAL_URL.value,
})


def _effective_threshold(source_type: str) -> int:
    default = _STALE_THRESHOLDS_HOURS.get(source_type, 24)
    if default == -1:
        return -1
    if source_type in (KnowledgeSourceType.JIRA_ISSUE.value, KnowledgeSourceType.JIRA_EPIC.value,
                       KnowledgeSourceType.CONFLUENCE_PAGE.value):
        return settings.KNOWLEDGE_STALE_THRESHOLD_JIRA_HOURS
    if source_type in (KnowledgeSourceType.INTERNAL_URL.value, KnowledgeSourceType.EXTERNAL_URL.value):
        return settings.KNOWLEDGE_STALE_THRESHOLD_URL_HOURS
    return default


# ── Retries of a failed sync ──────────────────────────────────────────────────

#: Status of the sync event of a failed attempt that the worker runs again.
#: An attempt nothing follows is recorded as ``failed``.
SYNC_EVENT_RETRYING = "retrying"

_FIRST_RETRY_SECONDS = 30
# Below KNOWLEDGE_SYNC_STUCK_MINUTES, or the reaper would fail a source whose
# retry is still queued, and below the broker's visibility timeout.
_LONGEST_RETRY_SECONDS = 600


def retry_countdown(retries_done: int) -> int:
    """Seconds before the next retry of a failed sync: 30, 60, 120, ... at most 600."""
    return min(int(_FIRST_RETRY_SECONDS * 2 ** retries_done), _LONGEST_RETRY_SECONDS)


# Whose error it is, by the client library that raised it.
_SERVICE_OF_LIBRARY = {
    "botocore": "Document storage",
    "aiobotocore": "Document storage",
    "chromadb": "ChromaDB",
    "ollama": "Embedding model",
    "openai": "Embedding model",
}


async def _service_behind(exc: Exception) -> Optional[str]:
    """The service a failed store or index step was talking to; ``None`` when the error does not tell.

    ChromaDB's client lets httpx's own error out ("[Errno 111] Connection
    refused"), whose text names nobody. The request it carries does: it is
    ChromaDB's when it went to the address ChromaDB is configured at. A request
    to any other address is left unnamed, not guessed at.
    """
    service = _SERVICE_OF_LIBRARY.get(type(exc).__module__.partition(".")[0])
    if service is not None or not isinstance(exc, httpx.HTTPError):
        return service
    try:
        url = exc.request.url
    except RuntimeError:  # httpx's answer when the error belongs to no request
        return None
    from app.services.storage_config_service import get_effective_storage_config

    config = await get_effective_storage_config()
    port = url.port or (443 if url.scheme == "https" else 80)
    if (url.host.lower(), port) == (str(config["chroma_host"]).lower(), int(config["chroma_port"])):
        return "ChromaDB"
    return None


async def _failure_reason(exc: Exception) -> str:
    """``str(exc)``, opened with the name of the service that failed where that is known."""
    service = await _service_behind(exc)
    return f"{service}: {exc}" if service else str(exc)


def _record_failed_attempt(
    db: AsyncSession,
    source: KnowledgeSource,
    reason: str,
    *,
    trigger: str,
    previous_hash: Optional[str],
    duration_ms: int,
    retrying: bool,
) -> None:
    """Stage what a failed attempt leaves on the source and in its history.

    A source reads FAILED only when nothing is going to try again. While a
    retry is queued it stays SYNCING, with the reason in ``sync_error``: a
    reader is not told that a sync is over when it is not, and the re-sync
    sweep, which takes FAILED sources, does not queue a second sync beside
    the waiting one.
    """
    reason = reason[:500]
    source.sync_status = (KnowledgeSyncStatus.SYNCING if retrying else KnowledgeSyncStatus.FAILED).value
    source.sync_error = reason
    db.add(
        KnowledgeSyncEvent(
            source_id=source.id,
            project_id=source.project_id,
            trigger=trigger,
            status=SYNC_EVENT_RETRYING if retrying else KnowledgeSyncStatus.FAILED.value,
            previous_hash=previous_hash,
            content_changed=False,
            duration_ms=duration_ms,
            error_message=reason,
        )
    )


def fail_waiting_source(source: KnowledgeSource, reason: str) -> None:
    """Mark a source FAILED when the retry it was left SYNCING for is not coming.

    Nothing else would: the attempt already ended, and only the reaper would
    release the source, ``KNOWLEDGE_SYNC_STUCK_MINUTES`` later. A source that
    is no longer SYNCING was settled by another sync and is left alone.

    Stage-only -- the caller owns the commit.
    """
    if source.sync_status == KnowledgeSyncStatus.SYNCING.value:
        source.sync_status = KnowledgeSyncStatus.FAILED.value
        source.sync_error = reason


# ── Sync orchestration ────────────────────────────────────────────────────────


async def run_sync(
    db: AsyncSession,
    source: KnowledgeSource,
    trigger: str = "manual",
    *,
    retry_follows: bool = False,
) -> dict:
    """
    Full sync pipeline for one source. Every outcome is recorded on the source
    and as a sync event. A failure that is worth another attempt is raised, so
    that the worker can queue one; any other failure is returned.

    ``retry_follows``: the caller runs the sync again when this raises. The
    source then stays SYNCING, see ``_record_failed_attempt``.
    """
    t_start = time.monotonic()
    previous_hash = source.content_hash

    # Offline-mode hard gate (above the KNOWLEDGE_RAG_ENABLED flag): a source
    # that fetches from a hosted/external system must not egress when
    # AI_OFFLINE_MODE is on. Short-circuit BEFORE mutating state or hitting the
    # network — and without writing an event, so a re-sync beat tick doesn't
    # spam skipped events every cycle in an air-gapped deployment.
    if settings.AI_OFFLINE_MODE and source.source_type in _EXTERNAL_FETCH_TYPES:
        logger.info(
            "knowledge sync skipped — offline mode",
            source_id=str(source.id),
            source_type=source.source_type,
            trigger=trigger,
        )
        return {
            "status": "skipped",
            "reason": "offline_mode",
            "content_changed": False,
            "chunk_count": 0,
            "duration_ms": int((time.monotonic() - t_start) * 1000),
        }

    try:
        # Mark as syncing
        source.sync_status = KnowledgeSyncStatus.SYNCING.value
        source.sync_error = None
        await db.commit()

        # Fetch content via connector
        connector = await bind_to_deployment(get_connector(source.source_type), db)
        fetch_kwargs: dict[str, Any] = {}
        if source.source_type in _URL_FETCH_TYPES:
            # The ADMIN domain allow-list as it is now: the connector applies
            # it to the stored URL (a row created before the rule, or before
            # the list was tightened) and to every redirect target.
            from app.services import knowledge_source_service

            fetch_kwargs["allowed_domains"] = await knowledge_source_service.get_domain_allowlist(db)
        if source.source_type in _JIRA_FETCH_TYPES:
            # The project's own Jira key, when it has one, is the only Jira
            # project its sources may read: a source stored before that rule
            # (or before the key was set) with another project's issue is not
            # fetched, and an epic's children are read inside the key only.
            # A project without a key is not narrowed here: a QA lead may have
            # named another Jira project on purpose, and a sync has no caller.
            from app.services import defect_jira_service
            from app.services.connectors.jira_connector import JiraKnowledgeConnector

            scope = await defect_jira_service.jira_key_scope(db, source.project_id, None)
            if scope.project_key:
                issue_key = JiraKnowledgeConnector()._extract_issue_key(source.canonical_url, source.external_id)
                refusal = scope.refusal(issue_key)
                if refusal is not None:
                    raise ConnectorScopeRefused(refusal)
                fetch_kwargs["jira_project_key"] = scope.project_key
        if source.source_type == KnowledgeSourceType.CONFLUENCE_PAGE.value:
            # The Confluence spaces an ADMIN approved for this project, as they
            # are now: read at every sync, so a space taken off the list stops
            # being fetched, and a source stored before the rule is held to it.
            # The connector compares them with the space of the page Confluence
            # returns, before any of the page is read.
            from app.services import knowledge_source_service

            allowed_spaces = await knowledge_source_service.confluence_spaces_for_project(db, source.project_id)
            if not allowed_spaces:
                raise ConnectorScopeRefused(
                    "No Confluence space is approved for this project, so the page was not fetched. "
                    + knowledge_source_service.CONFLUENCE_SCOPE_HINT,
                )
            fetch_kwargs["allowed_space_keys"] = allowed_spaces
        if source.source_type == KnowledgeSourceType.UPLOADED_DOC.value:
            # The object key must sit under the source's own project; the
            # document connector refuses any other key before reading storage.
            fetch_kwargs["project_id"] = source.project_id
        content = await connector.fetch_content(source.canonical_url, source.external_id, **fetch_kwargs)

        from app.services.knowledge_chunking_service import chunk_and_index, must_index_again

        # Check for unchanged content (skip if not initial sync, and if ChromaDB still has it)
        if (
            content.content_hash == previous_hash
            and trigger != "on_create"
            and not await must_index_again(db, source.id)
        ):
            duration_ms = int((time.monotonic() - t_start) * 1000)
            source.sync_status = KnowledgeSyncStatus.SYNCED.value
            source.last_synced_at = datetime.now(timezone.utc)

            event = KnowledgeSyncEvent(
                source_id=source.id,
                project_id=source.project_id,
                trigger=trigger,
                status="skipped",
                content_hash=content.content_hash,
                previous_hash=previous_hash,
                content_changed=False,
                duration_ms=duration_ms,
            )
            db.add(event)
            await db.commit()

            return {
                "status": "skipped",
                "content_changed": False,
                "chunk_count": 0,
                "duration_ms": duration_ms,
            }

        # Store raw content in MinIO
        storage_path = await store_raw_content(
            str(source.id), str(source.project_id), content,
        )

        # Compute sync version
        max_ver_result = await db.execute(
            select(func.max(KnowledgeChunk.sync_version)).where(
                KnowledgeChunk.source_id == source.id,
            )
        )
        max_ver = max_ver_result.scalar() or 0
        sync_version = max_ver + 1

        # Chunk and index. When that fails, the savepoint leaves the chunks the
        # source had on record, so that a later sync still finds them missing.
        async with db.begin_nested():
            chunk_count = await chunk_and_index(db, source, content, sync_version)

        duration_ms = int((time.monotonic() - t_start) * 1000)
        content_changed = content.content_hash != previous_hash

        # Update source
        source.content_hash = content.content_hash
        source.sync_status = KnowledgeSyncStatus.SYNCED.value
        source.last_synced_at = datetime.now(timezone.utc)
        source.storage_path = storage_path
        source.sync_error = None

        # Record event
        event = KnowledgeSyncEvent(
            source_id=source.id,
            project_id=source.project_id,
            trigger=trigger,
            status="synced",
            content_hash=content.content_hash,
            previous_hash=previous_hash,
            content_changed=content_changed,
            chunk_count=chunk_count,
            duration_ms=duration_ms,
        )
        db.add(event)
        # W21 ACT-01: only a sync that indexed content records a row (an
        # unchanged-content skip or a failure does not), committed with the
        # sync event. System actor: the worker ran it, whoever triggered it.
        from app.services.activity.service import ActorRef, record as record_activity

        await record_activity(
            db, project_id=source.project_id, event_type="knowledge_source.synced",
            actor=ActorRef.system(f"knowledge_sync:{trigger}"), entity_id=source.id, entity_label=source.title,
            context={"chunk_count": chunk_count, "content_changed": content_changed},
        )
        await db.commit()

        # RAG-12: Mark generated cases stale when content changed
        if content_changed:
            try:
                from app.services.rag_staleness_service import mark_cases_stale_for_source
                stale_count = await mark_cases_stale_for_source(db, source.id)
                if stale_count > 0:
                    await db.commit()
                    logger.info("marked_generated_cases_stale", stale_count=stale_count, source_id=str(source.id))
            except Exception as stale_exc:
                logger.warning("staleness_check_failed", source_id=str(source.id), error=str(stale_exc))

        logger.info(
            "knowledge_source_synced",
            source_id=str(source.id),
            chunk_count=chunk_count,
            content_changed=content_changed,
            duration_ms=duration_ms,
        )
        return {
            "status": "synced",
            "content_changed": content_changed,
            "chunk_count": chunk_count,
            "duration_ms": duration_ms,
            "content_hash": content.content_hash,
        }

    except ConnectorFetchError as exc:
        duration_ms = int((time.monotonic() - t_start) * 1000)

        if isinstance(exc, ConnectorScopeRefused):
            # The project is not entitled to this content (any more): what an
            # earlier sync indexed for the source must stop being retrieved,
            # not only stop being refreshed. Retrieval requires an active
            # chunk row. The stored hash is cleared so that a later, allowed
            # sync indexes the content again instead of skipping it as
            # unchanged. A failure here must not hide the refusal itself.
            try:
                from app.services.knowledge_chunking_service import retire_chunks_for_source

                retired = await retire_chunks_for_source(db, source.id)
                source.content_hash = None
                if retired:
                    logger.warning(
                        "knowledge_source_scope_refused_chunks_retired",
                        source_id=str(source.id), retired=retired,
                    )
            except Exception as retire_exc:  # noqa: BLE001
                logger.error(
                    "knowledge_source_scope_refused_retire_failed",
                    source_id=str(source.id), error=str(retire_exc),
                )

        _record_failed_attempt(
            db, source, str(exc), trigger=trigger, previous_hash=previous_hash, duration_ms=duration_ms,
            retrying=exc.retryable and retry_follows,
        )
        await db.commit()

        if exc.retryable:
            raise  # let Celery retry
        return {"status": "failed", "error": str(exc), "duration_ms": duration_ms}

    except Exception as exc:
        duration_ms = int((time.monotonic() - t_start) * 1000)
        reason = await _failure_reason(exc)
        _record_failed_attempt(
            db, source, reason, trigger=trigger, previous_hash=previous_hash, duration_ms=duration_ms,
            retrying=retry_follows,
        )
        await db.commit()

        logger.error("knowledge_source_sync_failed", source_id=str(source.id), error=reason)
        raise


# ── MinIO storage ─────────────────────────────────────────────────────────────


async def store_raw_content(
    source_id: str,
    project_id: str,
    content: FetchedContent,
) -> str:
    """Upload raw content to MinIO. Returns storage path."""
    key = f"{project_id}/{source_id}/{content.content_hash}.txt"
    from app.db.storage import get_storage_provider

    storage = get_storage_provider()
    await storage.put_object(
        key=key,
        content=content.raw_text.encode("utf-8"),
        content_type="text/plain",
        bucket=settings.KNOWLEDGE_DOCS_BUCKET,
    )
    return key


# ── Sync history ──────────────────────────────────────────────────────────────


async def get_sync_history(
    db: AsyncSession,
    source_id: uuid.UUID,
    limit: int = 20,
) -> list:
    result = await db.execute(
        select(KnowledgeSyncEvent)
        .where(KnowledgeSyncEvent.source_id == source_id)
        .order_by(KnowledgeSyncEvent.created_at.desc())
        .limit(limit)
    )
    return result.scalars().all()


# ── Freshness computation (RAG-6) ────────────────────────────────────────────


def compute_staleness(source: KnowledgeSource) -> tuple[bool, Optional[datetime]]:
    """Returns (is_stale, stale_since)."""
    threshold_h = _effective_threshold(source.source_type)
    if threshold_h == -1:
        return False, None  # uploaded_document: never stale
    if source.last_synced_at is None:
        return True, source.created_at  # never synced = immediately stale
    now = datetime.now(timezone.utc)
    age_h = (now - source.last_synced_at).total_seconds() / 3600
    is_stale = age_h > threshold_h
    stale_since = source.last_synced_at + timedelta(hours=threshold_h) if is_stale else None
    return is_stale, stale_since


async def get_freshness(db: AsyncSession, source: KnowledgeSource) -> dict:
    """Compute full freshness state for one source."""
    is_stale, stale_since = compute_staleness(source)
    threshold_h = _effective_threshold(source.source_type)

    hours_since = None
    if source.last_synced_at:
        hours_since = round(
            (datetime.now(timezone.utc) - source.last_synced_at).total_seconds() / 3600, 1
        )

    # Active chunk count
    chunk_count_result = await db.execute(
        select(func.count(KnowledgeChunk.id)).where(
            KnowledgeChunk.source_id == source.id,
            KnowledgeChunk.is_active.is_(True),
        )
    )
    active_chunks = chunk_count_result.scalar() or 0

    # Last sync event
    last_event_result = await db.execute(
        select(KnowledgeSyncEvent)
        .where(KnowledgeSyncEvent.source_id == source.id)
        .order_by(KnowledgeSyncEvent.created_at.desc())
        .limit(1)
    )
    last_event = last_event_result.scalar_one_or_none()

    # Total sync events
    event_count_result = await db.execute(
        select(func.count(KnowledgeSyncEvent.id)).where(
            KnowledgeSyncEvent.source_id == source.id,
        )
    )
    event_count = event_count_result.scalar() or 0

    return {
        "source_id": source.id,
        "is_stale": is_stale,
        "stale_since": stale_since,
        "hours_since_sync": hours_since,
        "staleness_threshold_hours": threshold_h if threshold_h != -1 else 0,
        "content_changed_on_last_sync": last_event.content_changed if last_event else False,
        "active_chunk_count": active_chunks,
        "last_sync_status": last_event.status if last_event else None,
        "sync_event_count": event_count,
    }


# ── Stale source listing (for scheduled re-sync) ─────────────────────────────


async def list_stale_sources(
    db: AsyncSession,
    project_id: Optional[uuid.UUID] = None,
) -> list[KnowledgeSource]:
    """Return non-archived sources that are stale or failed (for re-sync scheduling)."""
    now = datetime.now(timezone.utc)
    jira_cutoff = now - timedelta(hours=settings.KNOWLEDGE_STALE_THRESHOLD_JIRA_HOURS)
    url_cutoff = now - timedelta(hours=settings.KNOWLEDGE_STALE_THRESHOLD_URL_HOURS)

    results: list[KnowledgeSource] = []

    # Jira/Confluence sources older than threshold
    jira_types = [
        KnowledgeSourceType.JIRA_ISSUE.value,
        KnowledgeSourceType.JIRA_EPIC.value,
        KnowledgeSourceType.CONFLUENCE_PAGE.value,
    ]
    stmt = (
        select(KnowledgeSource)
        .where(
            KnowledgeSource.source_type.in_(jira_types),
            KnowledgeSource.is_archived.is_(False),
            KnowledgeSource.sync_status != KnowledgeSyncStatus.SYNCING.value,
        )
        .where(
            (KnowledgeSource.last_synced_at < jira_cutoff)
            | (KnowledgeSource.last_synced_at.is_(None))
            | (KnowledgeSource.sync_status == KnowledgeSyncStatus.FAILED.value)
        )
    )
    if project_id:
        stmt = stmt.where(KnowledgeSource.project_id == project_id)
    result = await db.execute(stmt)
    results.extend(result.scalars().all())

    # URL sources older than threshold
    url_types = [
        KnowledgeSourceType.INTERNAL_URL.value,
        KnowledgeSourceType.EXTERNAL_URL.value,
    ]
    stmt = (
        select(KnowledgeSource)
        .where(
            KnowledgeSource.source_type.in_(url_types),
            KnowledgeSource.is_archived.is_(False),
            KnowledgeSource.sync_status != KnowledgeSyncStatus.SYNCING.value,
        )
        .where(
            (KnowledgeSource.last_synced_at < url_cutoff)
            | (KnowledgeSource.last_synced_at.is_(None))
            | (KnowledgeSource.sync_status == KnowledgeSyncStatus.FAILED.value)
        )
    )
    if project_id:
        stmt = stmt.where(KnowledgeSource.project_id == project_id)
    result = await db.execute(stmt)
    results.extend(result.scalars().all())

    return results


async def list_sources_missing_vectors(db: AsyncSession) -> list[uuid.UUID]:
    """Ids of the sources whose chunks ChromaDB has lost (for re-sync scheduling).

    ``list_stale_sources`` goes by age, and an uploaded document is never
    stale: after a restore nothing would sync one again. One chunk of each
    source is looked up here; its sync looks up all of them. The source left
    alone for longest comes first, so sources that keep failing do not hold up
    the others. Empty when ChromaDB cannot be asked.
    """
    from app.services import chroma_collections
    from app.services.knowledge_chunking_service import _get_or_create_knowledge_collection

    stmt = (
        select(KnowledgeSource.id, func.min(KnowledgeChunk.vector_id))
        .join(KnowledgeChunk, KnowledgeChunk.source_id == KnowledgeSource.id)
        .where(
            KnowledgeChunk.is_active.is_(True),
            KnowledgeSource.is_archived.is_(False),
            KnowledgeSource.sync_status != KnowledgeSyncStatus.SYNCING.value,
        )
        .group_by(KnowledgeSource.id)
        .order_by(KnowledgeSource.updated_at)
    )
    if settings.AI_OFFLINE_MODE:  # these are not fetched while it is on, see run_sync
        stmt = stmt.where(KnowledgeSource.source_type.not_in(_EXTERNAL_FETCH_TYPES))
    rows = (await db.execute(stmt)).all()
    missing = await chroma_collections.missing_ids(
        _get_or_create_knowledge_collection, [vector_id for _, vector_id in rows],
    )
    return [source_id for source_id, vector_id in rows if vector_id in (missing or ())]


# -- Stuck-SYNCING reaper -----------------------------------------------------


async def reap_stuck_syncing_sources(
    db: AsyncSession,
    stuck_minutes: Optional[int] = None,
) -> list[KnowledgeSource]:
    """Return SYNCING sources that can no longer be syncing, marked FAILED.

    ``run_sync`` writes SYNCING and **commits it** before a fetch + chunk +
    embed that can outlive the process. Every terminal write (SYNCED / FAILED)
    lives in an ``except`` block, and a process death runs no ``except`` block:
    an OOM kill, a pod eviction, a worker redeploy or Celery's hard
    ``task_time_limit`` (1860s) all leave the row on SYNCING for ever.

    Nothing rescued it. ``list_stale_sources`` -- the only re-sync sweep --
    excludes ``sync_status != SYNCING`` on purpose, so that one source is never
    re-fetched again: its RAG chunks stay frozen at the last good sync while
    the UI shows a sync that is still "in progress" months later.

    This is the same shape as the re-quarantine dead end, and the same shape
    ``reap_stuck_agent_pipelines`` already handles for agent runs: a live state
    with no exit. The cure is the same -- age it out.

    The cutoff MUST stay above Celery's hard ``task_time_limit``; below it, a
    sync that is merely slow would be failed while it is still running and
    would then be re-enqueued alongside itself. ``updated_at`` carries
    ``onupdate=func.now()``, so writing SYNCING stamps it and it is the honest
    age of the attempt.

    Marks each row FAILED with an explanatory ``sync_error`` (which
    ``list_stale_sources`` already selects on, so the very next sweep re-queues
    it) and records a ``KnowledgeSyncEvent`` so the recovery is auditable
    rather than a silent status flip.

    Stage-only -- the caller owns ``db.commit()``.
    """
    minutes = (
        stuck_minutes
        if stuck_minutes is not None
        else getattr(settings, "KNOWLEDGE_SYNC_STUCK_MINUTES", 45)
    )
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=minutes)

    result = await db.execute(
        select(KnowledgeSource).where(
            KnowledgeSource.sync_status == KnowledgeSyncStatus.SYNCING.value,
            KnowledgeSource.updated_at < cutoff,
        )
    )
    stuck = list(result.scalars().all())

    for source in stuck:
        source.sync_status = KnowledgeSyncStatus.FAILED.value
        source.sync_error = (
            "sync did not finish within " + str(minutes) + " minutes and the "
            "worker is no longer running it (process killed mid-sync); "
            "released for re-sync"
        )
        db.add(
            KnowledgeSyncEvent(
                source_id=source.id,
                project_id=source.project_id,
                trigger="reaper",
                status="failed",
                content_changed=False,
                error_message="stuck in SYNCING past the " + str(minutes)
                + "-minute cutoff; no worker owns it",
            )
        )

    if stuck:
        logger.warning(
            "reaped knowledge sources stranded in SYNCING",
            count=len(stuck),
            stuck_minutes=minutes,
            source_ids=[str(s.id) for s in stuck],
        )

    return stuck
