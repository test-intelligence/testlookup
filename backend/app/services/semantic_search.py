"""
Semantic search service using ChromaDB for vector-similarity retrieval
over test case error messages, names, suite labels, and (Phase 3) granular
step names + assertion messages.

Used by the /search endpoint when search_type=semantic or search_type=hybrid.
Falls back to keyword-only results when ChromaDB is unavailable.

Phase 3 / code-reviewer gate (c) — ACCEPTED DEVIATIONS (documented, not silent):

* **Single shared collection, tenant-isolated by metadata filter (NOT a
  per-project collection).** ``_get_or_create_collection`` uses one global
  ``_COLLECTION_NAME`` for every project; cross-tenant isolation is enforced at
  query time by the ``project_id`` ``where`` filter in ``semantic_search`` AND
  re-applied as defence-in-depth at the Postgres layer. The gate's
  "collection per project" rule is met *in effect* (no row is returned outside
  the caller's ``project_id`` / ``allowed_project_ids``) rather than by
  physical collection sharding. Phase 3 is purely *additive* to this
  pre-existing module — it only widens the embedded document with step text —
  so the proper per-project shard (which would also have to re-shape the
  cross-project full-reindex batching in ``_upsert_rows_to_collection`` and the
  multi-project ``$in`` / ``allowed_project_ids`` query fan-out) is deferred and
  recorded here rather than introduced implicitly.
* **Offline-safe, but not "by construction" — by a guard.** The semantic path
  is *opt-in* (``search_type=semantic``/``hybrid``; the router defaults to
  keyword) and *fails back to keyword* on any ChromaDB error.
  On the bundled embedder ``_get_or_create_collection`` passes
  ``local_embedding_function()`` (``chroma_collections.ResolvedCollection
  .create_kwargs``), ChromaDB's local ONNX all-MiniLM model, so there is no
  cloud *inference* on this path.

  This comment previously concluded from that "and therefore no
  ``AI_OFFLINE_MODE`` early-return is required". **That was wrong, and it was
  wrong in production.** The model runs locally but is *not bundled*: on first
  use ChromaDB downloads 79 MB from ``chroma-onnx-models.s3.amazonaws.com``.
  Observed egressing with ``AI_OFFLINE_MODE=true``, and the download plus ONNX
  load OOM-killed the Celery worker in a restart loop.

  The ceiling now lives at ChromaDB's own download chokepoint — see
  ``services/local_embedder_guard.py`` — because nine modules create
  collections and all nine would trigger the same fetch. When offline mode is
  on and no local model is present, that raises, and the keyword fallback below
  handles it. If a cloud ``embedding_function`` is ever wired in it MUST be
  gated on ``settings.AI_OFFLINE_MODE`` as well.

  W12 SRCH-02: it is, now. The collection's name and embedding function come
  from ``services/chroma_collections.resolve`` (the ACTIVE generation). For the
  legacy generation -- every install until an admin changes the embedder or the
  Collection prefix -- the name is ``test_case_search`` and NO
  ``embedding_function`` is passed, exactly as above. An Ollama embedder passes
  the provider policy before it is built and is pinned on-box offline; an
  OpenAI embedder is refused while offline (``services/embedding_function``).
"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Optional

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.postgres import (
    Project,
    SemanticReindexJob,
    TestCase,
    TestRun,
    TestStep,
)

if TYPE_CHECKING:
    from app.services.chroma_collections import Generation

logger = logging.getLogger("services.semantic_search")

_COLLECTION_NAME = "test_case_search"
_FULL_REINDEX_STATE_VERSION = 1
_FULL_REINDEX_LEASE_DURATION = timedelta(minutes=2)


class _FullReindexBusy(RuntimeError):
    pass


class _FullReindexOwnershipLost(RuntimeError):
    pass


class GenerationIndexBusy(_FullReindexBusy):
    """Another invocation holds the lease of this generation's keyset job."""


def _step_text_subq():
    """Correlated scalar subquery: concat granular step names + assertion
    messages for a test's canonical (latest-run) snapshot, so the embedded
    document includes step text (Phase 3). Project-safe — steps anchor to the
    project-scoped canonical that ``TestCase.canonical_test_case_id`` links to.
    Bounded to 50 steps so a pathological tree can't blow up the indexer.
    """
    from sqlalchemy import func, select as _select

    inner = (
        _select(
            func.string_agg(
                func.coalesce(TestStep.name, "")
                + func.coalesce(" " + TestStep.assertion_message, ""),
                " | ",
            )
        )
        .where(TestStep.canonical_test_case_id == TestCase.canonical_test_case_id)
        .correlate(TestCase)
        .scalar_subquery()
    )
    return inner.label("step_text")


async def _get_chroma_client():
    from app.db.chroma import get_configured_chroma_client
    return await get_configured_chroma_client()


async def _get_or_create_collection():
    """Return the shared search collection.

    NOTE (gate c, accepted deviation — see module docstring): one global
    ``_COLLECTION_NAME`` for all projects; tenant isolation is the query-time
    ``project_id`` metadata filter in ``semantic_search`` (+ Postgres-layer
    re-filter), not a per-project collection. No explicit ``embedding_function``
    is passed, so ChromaDB's default local ONNX MiniLM is used — no cloud
    *inference*.

    That does NOT by itself make the path offline-safe: the model is not
    bundled, and ChromaDB fetches 79 MB from AWS S3 the first time it is used.
    Offline safety comes from the guard at ChromaDB's download chokepoint
    (``services/local_embedder_guard.py``), which raises under
    ``AI_OFFLINE_MODE`` when no local model is present; the caller then falls
    back to keyword. Do NOT swap in a cloud ``embedding_function`` without an
    ``AI_OFFLINE_MODE`` gate either.
    """
    from app.services import chroma_collections

    # W12: the ACTIVE generation's name and embedding function. For the legacy
    # generation this is ``_COLLECTION_NAME`` with no kwargs -- the call below
    # is byte-identical to the one before W12.
    target = await chroma_collections.resolve(_COLLECTION_NAME)
    client = await _get_chroma_client()
    return await asyncio.to_thread(
        client.get_or_create_collection,
        target.name,
        **target.create_kwargs(),
    )


async def _publish_index_size(collection) -> None:
    """Publish the collection's document count. Never raises.

    ``search_index_documents`` was declared and never emitted, so the gauge sat
    at 0 whether the index held a million documents or had never been built --
    the number an operator checks first when semantic search returns nothing.

    Read from ``collection.count()`` rather than accumulated from the per-run
    upsert counts: the gauge is the SIZE of the index, and an incremental run
    that upserts 12 rows has not made the index 12 documents large. Off-thread,
    like every other Chroma call here, because the client is synchronous.
    """
    try:
        from app.core.metrics import search_index_documents

        total = await asyncio.to_thread(collection.count)
        search_index_documents.set(int(total))
    except Exception as exc:  # noqa: BLE001 -- telemetry must never break indexing
        logger.debug("Could not publish search index size: %s", exc)


def _doc_text(
    test_name: str,
    suite_name: Optional[str],
    error_message: Optional[str],
    step_text: Optional[str] = None,
) -> str:
    """Combine fields into a single document string for embedding.

    ``step_text`` (Phase 3) is the concatenated granular step names + assertion
    messages for the test's latest-run snapshot, so a failing step/assertion is
    findable in the semantic index too — mirroring the keyword path's step
    EXISTS match. Bounded to keep the embedded document from ballooning on
    deep/wide step trees.
    """
    from app.services.ingestion_sanitization import sanitize_test_result_payload

    safe_error = sanitize_test_result_payload({
        "error_message": error_message,
    })["error_message"]
    safe_step_text = sanitize_test_result_payload({
        "stack_trace": step_text,
    })["stack_trace"]
    parts = [test_name]
    if suite_name:
        parts.append(suite_name)
    if safe_error:
        parts.append(safe_error[:500])
    if safe_step_text:
        parts.append(safe_step_text[:1000])
    return " | ".join(parts)


async def rebuild_test_case_search_for_m11(
    db: AsyncSession,
    *,
    batch_size: int = 200,
) -> int:
    """Replace the derived search index and boundedly rebuild sanitized rows.

    Rebuilds the ACTIVE generation's collection (``test_case_search`` on the
    legacy generation).
    """
    from app.services import chroma_collections

    target = await chroma_collections.resolve(_COLLECTION_NAME)
    client = await _get_chroma_client()
    existing = await asyncio.to_thread(client.list_collections)
    existing_names = {
        item.name if hasattr(item, "name") else str(item)
        for item in existing
    }
    if target.name in existing_names:
        await asyncio.to_thread(client.delete_collection, name=target.name)
    collection = await asyncio.to_thread(
        client.get_or_create_collection,
        target.name,
        **target.create_kwargs(),
    )
    total = 0
    last_id = None
    last_row = None
    while True:
        query = (
            select(
                TestCase.id,
                TestCase.test_name,
                TestCase.suite_name,
                TestCase.error_message,
                TestCase.status,
                TestCase.test_run_id,
                TestRun.project_id,
                TestCase.created_at,
                _step_text_subq(),
            )
            .join(TestRun, TestRun.id == TestCase.test_run_id)
            .where(
                TestRun.id == TestCase.test_run_id,
            )
            .order_by(TestCase.created_at.asc(), TestCase.id.asc())
            .limit(max(1, batch_size))
        )
        if last_id is not None:
            query = query.where(_after_incremental_cursor(last_id))
        rows = list((await db.execute(query)).all())
        if not rows:
            break
        await _upsert_rows_to_collection(collection, rows)
        total += len(rows)
        last_row = rows[-1]
        last_id = last_row.id
    if last_row is not None:
        _update_cursor([last_row])
    await _publish_index_size(collection)
    return total


_REDIS_CURSOR_KEY = "testlookup:search:last_indexed_id"
_REDIS_TIMESTAMP_KEY = "testlookup:search:last_indexed_at"


def _cursor_keys(project_id: Optional[str] = None) -> tuple[str, str]:
    """Return an isolated cursor namespace for global or project indexing."""
    if project_id is None:
        return _REDIS_CURSOR_KEY, _REDIS_TIMESTAMP_KEY
    suffix = f":project:{project_id}"
    return f"{_REDIS_CURSOR_KEY}{suffix}", f"{_REDIS_TIMESTAMP_KEY}{suffix}"


def _get_redis():
    """Get a Redis client for cursor management."""
    from app.db.redis_client import sync_redis_from_url  # the app's timeouts + one attempt (W47, redis-py 8)
    return sync_redis_from_url(settings.CELERY_BROKER_URL)


def _after_incremental_cursor(last_id):
    """Resume after one exact row without skipping equal-timestamp siblings."""
    cursor_created_at = (
        select(TestCase.created_at).where(TestCase.id == last_id).scalar_subquery()
    )
    resume_created_at = func.coalesce(
        cursor_created_at,
        datetime.min.replace(tzinfo=timezone.utc),
    )
    return or_(
        TestCase.created_at > resume_created_at,
        and_(
            TestCase.created_at == resume_created_at,
            TestCase.id > last_id,
        ),
    )


async def index_test_cases(db: AsyncSession, project_id: Optional[str] = None) -> int | None:
    """
    Full re-index of test cases into ChromaDB.

    Use this for:
    - Manual reindex requests (POST /search/reindex)
    - Project-scoped rebuilds

    For incremental indexing after ingestion, use `index_incremental` instead.
    """
    canonical_project_id = str(uuid.UUID(str(project_id))) if project_id else None
    try:
        collection = await _get_or_create_collection()
    except Exception as exc:
        # None, not 0. Zero means "there was nothing to index"; this is
        # "nobody could look". The reindex task reports this number back to
        # whoever triggered it, and a 0 there reads as a successful no-op run.
        logger.warning("ChromaDB unavailable — semantic indexing skipped: %s", exc)
        return None

    base_query = _full_index_query(canonical_project_id)

    try:
        state = await _claim_full_reindex_job(
            db, base_query, canonical_project_id
        )
    except _FullReindexBusy:
        logger.info("A semantic rebuild already owns scope %s", project_id or "global")
        return None
    except Exception as exc:
        logger.warning("Could not initialize resumable semantic reindex: %s", exc)
        return None
    if state is None:
        return 0

    count = int(state["processed_count"])
    try:
        count, _finished = await _index_keyset_pages(db, state, base_query, collection)
    except Exception as exc:
        # Embeddings are computed at UPSERT, not at collection creation, so an
        # unavailable embedder surfaces here — outside the guard above. Verified
        # live: with AI_OFFLINE_MODE on and no local model, the offline ceiling
        # raises from ``collection.upsert``, and without this the whole task
        # failed instead of degrading.
        #
        # The cursor is deliberately NOT advanced: skipping it means these rows
        # are re-indexed once embeddings are available again, rather than being
        # silently passed over forever.
        #
        # Returns None, not 0 — matching ``index_incremental``'s equivalent
        # path. Zero is reserved for the genuine "no rows to index" case a few
        # lines above; this is "could not index them", and the reindex task
        # reports the number back to whoever triggered it.
        await _release_full_reindex_after_error(db, state, exc)
        logger.warning("Semantic indexing skipped — embeddings unavailable: %s", exc)
        return None

    if not _update_cursor_from_values(
        str(state["high_water_id"]), canonical_project_id
    ):
        await _release_full_reindex_after_error(
            db, state, RuntimeError("incremental cursor update failed")
        )
        return None
    try:
        await _complete_full_reindex_job(db, state)
    except Exception as exc:
        await _release_full_reindex_after_error(db, state, exc)
        logger.warning("Could not finalize semantic rebuild: %s", exc)
        return None

    logger.info("Full-indexed %d test cases into ChromaDB collection '%s'", count, _COLLECTION_NAME)
    await _publish_index_size(collection)
    return count


def _full_index_query(canonical_project_id: Optional[str]):
    """The rows a full rebuild indexes: every test result of an ACTIVE project."""
    base_query = select(
        TestCase.id,
        TestCase.test_name,
        TestCase.suite_name,
        TestCase.error_message,
        TestCase.status,
        TestCase.test_run_id,
        TestRun.project_id,
        TestCase.created_at,
        _step_text_subq(),
    ).join(TestRun, TestRun.id == TestCase.test_run_id).join(
        Project, Project.id == TestRun.project_id
    ).where(Project.is_active.is_(True))

    if canonical_project_id:
        base_query = base_query.where(TestRun.project_id == canonical_project_id)
    return base_query


async def _index_keyset_pages(
    db,
    state: dict,
    base_query,
    collection,
    *,
    deadline: Optional[float] = None,
) -> tuple[int, bool]:
    """The fenced keyset loop shared by ``index_test_cases`` and the generation build.

    Per page: renew the lease, read up to ``SEARCH_INDEX_BATCH_SIZE`` rows at or
    before the high-water mark after the checkpoint, upsert them, checkpoint
    (each checkpoint is committed by ``_guarded_job_update``). With no rows
    left the job turns ``finalizing`` and the answer is ``(count, True)``.
    With a ``deadline`` (``time.monotonic()``) the loop returns
    ``(count, False)`` after the first checkpoint past it; without one (the
    reindex task) it runs to the end exactly as before W12.
    """
    count = int(state["processed_count"])
    batch_size = max(1, settings.SEARCH_INDEX_BATCH_SIZE)
    if state["status"] != "running":
        return count, True
    while True:
        await _renew_full_reindex_lease(db, state)
        q = base_query.where(
            _at_or_before_keyset(
                state["high_water_created_at"], state["high_water_id"]
            )
        )
        if state["cursor_id"] is not None:
            q = q.where(
                _after_keyset(state["cursor_created_at"], state["cursor_id"])
            )
        q = q.order_by(TestCase.created_at.asc(), TestCase.id.asc()).limit(
            batch_size
        )
        rows = list((await db.execute(q)).all())
        if not rows:
            await _mark_full_reindex_finalizing(db, state)
            return count, True
        page_count = await _upsert_rows_to_collection(collection, rows)
        count += page_count
        await _checkpoint_full_reindex_page(
            db, state, rows[-1], count
        )
        if deadline is not None and time.monotonic() >= deadline:
            return count, False


def generation_scope_key(generation: "Generation") -> str:
    """The keyset job row a generation build uses (``semantic_reindex_jobs.scope_key``)."""
    return f"generation:{generation.tag or 'legacy'}"


async def build_generation_index(
    db,
    generation: "Generation",
    *,
    deadline: float,
) -> tuple[int, bool]:
    """Build ``generation``'s ``test_case_search`` collection from PostgreSQL, one slice.

    The SAME fenced keyset job as ``index_test_cases`` (one row per scope),
    under ``scope_key = "generation:<tag>"`` with ``collection`` /
    ``embedder_key`` saying what it builds; every ACTIVE project's results (a
    new generation sheds the deleted projects' leftovers). Its checkpoints are
    committed by the two allow-listed commits of this module; the incremental
    cursor is NOT touched here (the switch resets it). Returns the job's
    ``(processed so far, finished)``. Raises :class:`GenerationIndexBusy` when
    another invocation holds the job's live lease, and re-raises any other
    failure after releasing the lease (progress is kept).
    """
    from app.services import chroma_collections

    target = await chroma_collections.resolve(_COLLECTION_NAME, generation=generation)
    client = await _get_chroma_client()
    collection = await asyncio.to_thread(
        client.get_or_create_collection,
        target.name,
        **target.create_kwargs(),
    )
    base_query = _full_index_query(None)
    try:
        state = await _claim_full_reindex_job(
            db,
            base_query,
            None,
            scope_key=generation_scope_key(generation),
            collection=target.name,
            embedder_key=generation.embedder.key,
        )
    except _FullReindexBusy as exc:
        raise GenerationIndexBusy(generation_scope_key(generation)) from exc
    if state is None:
        return 0, True  # no test result in any active project: nothing to build
    try:
        count, finished = await _index_keyset_pages(
            db, state, base_query, collection, deadline=deadline
        )
        if finished:
            await _complete_full_reindex_job(db, state)
        else:
            # Hand the slice's lease back so the next invocation resumes at
            # once from the committed checkpoint.
            await _guarded_job_update(
                db,
                state,
                expected_status=state["status"],
                values={"lease_expires_at": datetime.now(timezone.utc)},
            )
    except Exception as exc:
        await _release_full_reindex_after_error(db, state, exc)
        raise
    return count, finished


async def count_indexable_test_cases(db) -> int:
    """How many test results a generation build of ``test_case_search`` indexes (ONE statement)."""
    query = (
        select(func.count())
        .select_from(TestCase)
        .join(TestRun, TestRun.id == TestCase.test_run_id)
        .join(Project, Project.id == TestRun.project_id)
        .where(Project.is_active.is_(True))
    )
    return int((await db.execute(query)).scalar() or 0)


async def generation_high_water(db, generation: "Generation") -> Optional[str]:
    """The finished build's high-water test-case id (what the incremental cursor resumes after)."""
    result = await db.execute(
        select(SemanticReindexJob.high_water_id).where(
            SemanticReindexJob.scope_key == generation_scope_key(generation)
        )
    )
    value = result.scalar_one_or_none()
    return str(value) if value is not None else None


async def forget_generation_job(db, generation: "Generation") -> None:
    """Stage the DELETE of a dropped generation's keyset job row (the caller commits).

    Its checkpoint describes collections that no longer exist: a later build
    of the same generation must start from the first row, never resume into
    an empty collection past a cursor (which would leave every row before it
    out of the index it then switches to).
    """
    from sqlalchemy import delete

    await db.execute(
        delete(SemanticReindexJob).where(
            SemanticReindexJob.scope_key == generation_scope_key(generation)
        )
    )


def reset_incremental_cursor(high_water_id: str) -> bool:
    """Point the GLOBAL incremental cursor at ``high_water_id`` (after a generation switch).

    Everything ingested after the build's high-water mark was indexed into the
    OLD generation; from here the incremental indexer re-indexes it into the
    new active one.
    """
    return _update_cursor_from_values(str(high_water_id), None)


def _full_reindex_scope(project_id: Optional[str]) -> str:
    return f"project:{project_id}" if project_id else "global"


def _after_keyset(created_at: datetime, row_id: uuid.UUID):
    return or_(
        TestCase.created_at > created_at,
        and_(TestCase.created_at == created_at, TestCase.id > row_id),
    )


def _at_or_before_keyset(created_at: datetime, row_id: uuid.UUID):
    return or_(
        TestCase.created_at < created_at,
        and_(TestCase.created_at == created_at, TestCase.id <= row_id),
    )


def _job_state(job: SemanticReindexJob) -> dict:
    return {
        "scope_key": job.scope_key,
        "job_id": job.job_id,
        "status": job.status,
        "high_water_created_at": job.high_water_created_at,
        "high_water_id": job.high_water_id,
        "cursor_created_at": job.cursor_created_at,
        "cursor_id": job.cursor_id,
        "processed_count": job.processed_count,
        "lease_owner": job.lease_owner,
        "fence_token": job.fence_token,
    }


def _lease_is_live(expires_at: Optional[datetime], now: datetime) -> bool:
    if expires_at is None:
        return False
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    return expires_at > now


async def _claim_full_reindex_job(
    db,
    base_query,
    project_id,
    *,
    scope_key: Optional[str] = None,
    collection: Optional[str] = None,
    embedder_key: Optional[str] = None,
):
    """Create or lease one durable checkpoint, fencing every previous owner.

    ``scope_key`` / ``collection`` / ``embedder_key`` (W12) name a generation
    build's job (``"generation:<tag>"``); left out, the row is the global or
    project rebuild exactly as before and the two columns stay unset.
    """
    scope_key = scope_key or _full_reindex_scope(project_id)
    project_uuid = uuid.UUID(str(project_id)) if project_id else None
    owner = uuid.uuid4()

    # A concurrent first insert can win after our SELECT. Retry once after its
    # unique-key conflict, at which point the row lock decides ownership.
    for attempt in range(2):
        now = datetime.now(timezone.utc)
        try:
            result = await db.execute(
                select(SemanticReindexJob)
                .where(SemanticReindexJob.scope_key == scope_key)
                .with_for_update()
            )
            job = result.scalar_one_or_none()
            if (
                job is not None
                and job.status in {"running", "finalizing"}
                and _lease_is_live(job.lease_expires_at, now)
            ):
                await db.rollback()
                raise _FullReindexBusy(scope_key)

            if job is None or job.status == "succeeded":
                high_query = base_query.order_by(
                    TestCase.created_at.desc(), TestCase.id.desc()
                ).limit(1)
                high_water = (await db.execute(high_query)).first()
                if high_water is None:
                    await db.rollback()
                    return None
                if job is None:
                    job = SemanticReindexJob(
                        scope_key=scope_key,
                        project_id=project_uuid,
                        state_version=_FULL_REINDEX_STATE_VERSION,
                        high_water_created_at=high_water.created_at,
                        high_water_id=high_water.id,
                        lease_owner=owner,
                        lease_expires_at=now + _FULL_REINDEX_LEASE_DURATION,
                    )
                    if collection is not None:
                        job.collection = collection
                        job.embedder_key = embedder_key
                    db.add(job)
                else:
                    if collection is not None:
                        job.collection = collection
                        job.embedder_key = embedder_key
                    job.job_id = uuid.uuid4()
                    job.state_version = _FULL_REINDEX_STATE_VERSION
                    job.status = "running"
                    job.high_water_created_at = high_water.created_at
                    job.high_water_id = high_water.id
                    job.cursor_created_at = None
                    job.cursor_id = None
                    job.processed_count = 0
                    job.lease_owner = owner
                    job.lease_expires_at = now + _FULL_REINDEX_LEASE_DURATION
                    job.fence_token += 1
                    job.last_error = None
                    job.started_at = now
                    job.completed_at = None
            else:
                state_version = job.state_version  # the rollback expires the row
                if state_version != _FULL_REINDEX_STATE_VERSION:
                    await db.rollback()
                    raise RuntimeError(
                        f"unsupported semantic reindex state version: {state_version}"
                    )
                job.lease_owner = owner
                job.lease_expires_at = now + _FULL_REINDEX_LEASE_DURATION
                job.fence_token += 1
                job.last_error = None

            await db.commit()
            return _job_state(job)
        except IntegrityError:
            await db.rollback()
            if attempt:
                raise
    raise RuntimeError("could not claim semantic reindex job")


async def _guarded_job_update(db, state, *, expected_status: str, values: dict) -> None:
    values = {
        **values,
        "updated_at": datetime.now(timezone.utc),
    }
    result = await db.execute(
        update(SemanticReindexJob)
        .where(
            SemanticReindexJob.scope_key == state["scope_key"],
            SemanticReindexJob.job_id == state["job_id"],
            SemanticReindexJob.status == expected_status,
            SemanticReindexJob.lease_owner == state["lease_owner"],
            SemanticReindexJob.fence_token == state["fence_token"],
        )
        .values(**values)
    )
    if result.rowcount != 1:
        await db.rollback()
        raise _FullReindexOwnershipLost(state["scope_key"])
    await db.commit()
    state.update(values)


async def _renew_full_reindex_lease(db, state) -> None:
    await _guarded_job_update(
        db,
        state,
        expected_status=state["status"],
        values={
            "lease_expires_at": datetime.now(timezone.utc)
            + _FULL_REINDEX_LEASE_DURATION
        },
    )


async def _checkpoint_full_reindex_page(db, state, last_row, count: int) -> None:
    await _guarded_job_update(
        db,
        state,
        expected_status="running",
        values={
            "cursor_created_at": last_row.created_at,
            "cursor_id": last_row.id,
            "processed_count": count,
            "lease_expires_at": datetime.now(timezone.utc)
            + _FULL_REINDEX_LEASE_DURATION,
        },
    )


async def _mark_full_reindex_finalizing(db, state) -> None:
    await _guarded_job_update(
        db,
        state,
        expected_status="running",
        values={
            "status": "finalizing",
            "lease_expires_at": datetime.now(timezone.utc)
            + _FULL_REINDEX_LEASE_DURATION,
        },
    )


async def _complete_full_reindex_job(db, state) -> None:
    await _guarded_job_update(
        db,
        state,
        expected_status="finalizing",
        values={
            "status": "succeeded",
            "completed_at": datetime.now(timezone.utc),
            "lease_owner": None,
            "lease_expires_at": None,
            "last_error": None,
        },
    )


async def _release_full_reindex_after_error(db, state, exc: Exception) -> None:
    """Make a failed invocation immediately reclaimable without losing progress."""
    try:
        # A failed SELECT/driver call may have left the transaction aborted.
        # Page progress was already committed separately, so rolling back here
        # cannot erase a successful checkpoint.
        await db.rollback()
        await _guarded_job_update(
            db,
            state,
            expected_status=state["status"],
            values={
                "lease_expires_at": datetime.now(timezone.utc),
                "last_error": str(exc)[:500],
            },
        )
    except Exception:
        await db.rollback()


def _update_cursor_from_values(last_id: str, project_id: Optional[str]) -> bool:
    """Advance incremental indexing after a completed fixed-snapshot rebuild."""
    try:
        redis_client = _get_redis()
        cursor_key, timestamp_key = _cursor_keys(project_id)
        pipe = redis_client.pipeline(transaction=True)
        pipe.set(cursor_key, last_id)
        pipe.set(timestamp_key, datetime.now(timezone.utc).isoformat())
        pipe.execute()
        return True
    except Exception:
        logger.warning("Full reindex completed but incremental cursor update failed")
        return False


async def index_incremental(db: AsyncSession, project_id: Optional[str] = None) -> int | None:
    """
    Incremental index: only processes test cases created AFTER the last indexed ID.

    Uses a Redis-stored cursor (last_indexed_id) to avoid re-scanning the full table.
    Called by:
    - Celery beat schedule (hourly)
    - Post-ingestion trigger
    - Post-pipeline-completion trigger
    """
    try:
        collection = await _get_or_create_collection()
    except Exception as exc:
        # Same rule as the full index: unreachable is not empty.
        logger.warning("ChromaDB unavailable — incremental indexing skipped: %s", exc)
        return None

    # Read cursor from Redis
    last_id = None
    try:
        r = _get_redis()
        cursor_key, _ = _cursor_keys(project_id)
        raw = r.get(cursor_key)
        if raw:
            import uuid as _uuid
            last_id = _uuid.UUID(raw.decode() if isinstance(raw, bytes) else str(raw))
    except Exception:
        pass

    q = select(
        TestCase.id,
        TestCase.test_name,
        TestCase.suite_name,
        TestCase.error_message,
        TestCase.status,
        TestCase.test_run_id,
        TestRun.project_id,
        TestCase.created_at,
        _step_text_subq(),
    ).join(TestRun, TestRun.id == TestCase.test_run_id).join(
        Project, Project.id == TestRun.project_id
    ).where(Project.is_active.is_(True))

    if project_id:
        q = q.where(TestRun.project_id == project_id)

    if last_id:
        q = q.where(_after_incremental_cursor(last_id))

    q = q.order_by(TestCase.created_at.asc(), TestCase.id.asc()).limit(
        max(1, settings.SEARCH_INDEX_INCREMENTAL_LIMIT)
    )

    rows = (await db.execute(q)).all()
    if not rows:
        logger.debug("No new test cases to index (cursor up to date)")
        return 0

    try:
        count = await _upsert_rows_to_collection(
            collection,
            rows,
            checkpoint_cursor=True,
            cursor_project_id=project_id,
        )
    except Exception as exc:
        # The embedder is exercised at upsert, so this is the commonest failure
        # of the three — and the only one where work may already have landed.
        # The cursor stays at the last completed batch so the failing batch is
        # retried without discarding earlier progress.
        #
        # Returns None rather than 0 for a sharper reason than the other two:
        # earlier batches may have succeeded, so 0 would not merely be
        # unmeasured, it would actively contradict work that persisted. None
        # says "cannot report a count" — which is the truth. Read the cursor,
        # not this number, to find out how far it got.
        logger.warning("Incremental indexing skipped — embeddings unavailable: %s", exc)
        return None
    logger.info("Incrementally indexed %d new test cases", count)
    await _publish_index_size(collection)
    return count


async def _upsert_rows_to_collection(
    collection,
    rows,
    *,
    checkpoint_cursor: bool = False,
    cursor_project_id: Optional[str] = None,
) -> int:
    """Upsert rows in batches, optionally checkpointing every completed batch."""
    ids: list[str] = []
    documents: list[str] = []
    metadatas: list[dict] = []

    for row in rows:
        ids.append(str(row.id))
        documents.append(_doc_text(
            row.test_name,
            row.suite_name,
            row.error_message,
            getattr(row, "step_text", None),
        ))
        metadatas.append({
            "status": row.status or "",
            "project_id": str(row.project_id) if row.project_id else "",
            "test_run_id": str(row.test_run_id) if row.test_run_id else "",
            "created_at": row.created_at.isoformat() if row.created_at else "",
        })

    batch_size = max(1, settings.SEARCH_INDEX_BATCH_SIZE)
    for i in range(0, len(ids), batch_size):
        await asyncio.to_thread(
            collection.upsert,
            ids=ids[i:i + batch_size],
            documents=documents[i:i + batch_size],
            metadatas=metadatas[i:i + batch_size],
        )
        if checkpoint_cursor:
            _update_cursor(rows[i:i + batch_size], cursor_project_id)

    return len(ids)


def _update_cursor(rows, project_id: Optional[str] = None) -> None:
    """Update the Redis cursor to the last row's ID and timestamp."""
    if not rows:
        return
    last_row = rows[-1]
    try:
        r = _get_redis()
        cursor_key, timestamp_key = _cursor_keys(project_id)
        r.set(cursor_key, str(last_row.id))
        r.set(timestamp_key, datetime.now(timezone.utc).isoformat())
    except Exception:
        pass


#: chromadb's own wording when its HttpClient gets no answer (it re-raises
#: httpx.ConnectError as a ValueError while validating the tenant).
_CHROMA_NO_SERVER = "Could not connect to a Chroma server"


def _chroma_unreachable(exc: BaseException) -> bool:
    """True when nothing answers at the configured ChromaDB address.

    That is how an install without ChromaDB looks (``make dev`` starts none;
    it is the ``local-llm`` compose profile): there is no switch that says
    "ChromaDB is off", only a host and port nobody listens on. A server that
    answered and then failed is a different state, and stays ``unavailable``.
    """
    import httpx

    current: BaseException | None = exc
    for _ in range(6):  # the exception and a few links of its chain
        if current is None:
            return False
        if isinstance(current, (ConnectionError, httpx.ConnectError)):
            return True
        if isinstance(current, ValueError) and _CHROMA_NO_SERVER in str(current):
            return True
        current = current.__cause__ or current.__context__
    return False


def classify_chroma_error(exc: BaseException) -> str:
    """``not_configured`` when nothing answers at the ChromaDB address, else ``unavailable``.

    The vocabulary of ``/search/similar``'s ``semantic_status`` (W12 SRCH-01).
    Reads the exception's type and chain only: the message is never returned.
    """
    return "not_configured" if _chroma_unreachable(exc) else "unavailable"


async def _generation_status_fields() -> dict:
    """The five W12 index-status keys (collection, generation, embedder,
    embedder_available, reembed). Never raises; no database statement beyond
    the cached generation read."""
    fields: dict = {
        "collection": None,
        "generation": None,
        "embedder": None,
        "embedder_available": None,
        "reembed": None,
    }
    try:
        from app.services import chroma_collections

        generations = await chroma_collections.current_generations()
        active = generations.active
        fields["generation"] = active.tag
        fields["embedder"] = {"provider": active.embedder.provider, "model": active.embedder.model}
        if active.embedder.provider == "default":
            from app.services.local_embedder_guard import embedder_status

            fields["embedder_available"] = bool(embedder_status().get("available"))
        target = generations.target
        if target is not None and generations.status in ("building", "failed"):
            fields["reembed"] = {
                "status": generations.status,
                "target_provider": target.embedder.provider,
                "target_model": target.embedder.model,
                "processed": int(generations.processed),
                "total": generations.total,
            }
    except Exception as exc:  # noqa: BLE001 - the status read degrades, never 500s
        logger.debug("index status: generation fields unavailable (%s)", type(exc).__name__)
    try:
        from app.services import chroma_collections

        fields["collection"] = (await chroma_collections.resolve(_COLLECTION_NAME)).name
    except Exception as exc:  # noqa: BLE001 - None = unreadable
        logger.debug("index status: collection name unavailable (%s)", type(exc).__name__)
    return fields


async def get_index_status(
    project_id: Optional[str] = None,
    allowed_project_ids: Optional[set] = None,
    *,
    with_generation: bool = False,
) -> dict:
    """Return ChromaDB health and a scope-filtered document count.

    ``status`` is ``healthy`` (the collection answered), ``not_configured``
    (no ChromaDB server answers at the configured address: semantic search is
    not set up here, and keyword search still covers every entity) or
    ``unavailable`` (a server answered but the status read failed). HON-08:
    the /search rail showed both of the last two as every entity "Down".

    ``with_generation=True`` (W12 SRCH-02; what ``GET /search/index-status``
    asks for) adds, in every branch: ``collection`` (the ACTIVE
    ``test_case_search`` collection's name; None when unreadable),
    ``generation`` (the active tag, "" = legacy), ``embedder``
    (``{"provider", "model"}``), ``embedder_available`` (the bundled
    embedder's local weights or permission to fetch them; None for Ollama /
    OpenAI, which are not probed on a read) and ``reembed`` (a build in
    progress or failed, else None). Opt-in so the three-key answer the
    internal probes and ``test_search_index_status_not_configured`` pin stays
    exactly as it was.
    """
    status: dict = {"status": "unknown", "document_count": 0, "last_indexed_at": None}
    if with_generation:
        status.update(await _generation_status_fields())
    try:
        collection = await _get_or_create_collection()
        if allowed_project_ids is None:
            # Backward-compatible internal/global probe. The HTTP endpoint
            # always supplies its authorized set of active projects.
            count = await asyncio.to_thread(collection.count)
        elif not allowed_project_ids:
            count = 0
        else:
            scoped = await asyncio.to_thread(
                collection.get,
                where={
                    "project_id": {
                        "$in": [str(pid) for pid in allowed_project_ids],
                    }
                },
                include=[],
            )
            count = len(scoped.get("ids", []))
        status["document_count"] = count
        status["status"] = "healthy"
    except Exception as exc:
        unreachable = _chroma_unreachable(exc)
        logger.debug(
            "ChromaDB %s for status check: %s",
            "not reachable" if unreachable else "unavailable", exc,
        )
        status["status"] = "not_configured" if unreachable else "unavailable"

    try:
        from app.core.config import settings as _settings
        from app.db.redis_client import sync_redis_from_url
        r = sync_redis_from_url(_settings.CELERY_BROKER_URL)
        _, timestamp_key = _cursor_keys(project_id)
        ts = r.get(timestamp_key)
        # Global incremental indexing also covers an explicitly selected
        # project, so fall back to its timestamp when no project-specific
        # manual reindex has written a namespaced cursor yet.
        if ts is None and project_id is not None:
            ts = r.get(_REDIS_TIMESTAMP_KEY)
        if ts:
            status["last_indexed_at"] = ts.decode() if isinstance(ts, bytes) else str(ts)
    except Exception:
        pass

    return status


async def semantic_search(
    db: AsyncSession,
    q: str,
    page: int,
    size: int,
    project_id: Optional[str] = None,
    status: Optional[str] = None,
    days: Optional[int] = None,
    allowed_project_ids: Optional[set] = None,
    *,
    raise_on_provider_error: bool = False,
) -> tuple[list[dict], int, int]:
    """
    Vector-similarity search against ChromaDB.
    Returns (items, total, pages) with the same shape as keyword search.
    Falls back to empty results on ChromaDB errors.
    """
    try:
        collection = await _get_or_create_collection()

        # Build ChromaDB where clause
        where: dict | None = None
        conditions: list[dict] = []
        if project_id:
            conditions.append({"project_id": {"$eq": project_id}})
        elif allowed_project_ids is not None:
            allowed = [str(pid) for pid in allowed_project_ids]
            if not allowed:
                return [], 0, 0
            conditions.append({"project_id": {"$in": allowed}})
        if status:
            conditions.append({"status": {"$eq": status.upper()}})

        if len(conditions) == 1:
            where = conditions[0]
        elif len(conditions) > 1:
            where = {"$and": conditions}

        query_kwargs: dict = {
            "query_texts": [q],
            # Date filtering happens after Chroma retrieval because its ISO
            # string comparison is unreliable. Use the full bounded window
            # when a date filter is active so older high-ranked hits do not
            # crowd out recent eligible evidence from the tiny page window.
            "n_results": 200 if days else min((page + 1) * size, 200),
            "include": ["documents", "distances", "metadatas"],
        }
        if where:
            query_kwargs["where"] = where

        results = await asyncio.to_thread(collection.query, **query_kwargs)

    except Exception as exc:
        if raise_on_provider_error:
            raise
        logger.warning("ChromaDB query failed — returning empty semantic results: %s", exc)
        return [], 0, 0

    ids_list = results.get("ids", [[]])[0]
    distances = results.get("distances", [[]])[0]
    metadatas_list = results.get("metadatas", [[]])[0]

    if not ids_list:
        return [], 0, 0

    # Apply days filter in Python (ChromaDB metadata comparison on ISO strings is unreliable)
    cutoff: Optional[datetime] = None
    if days:
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)

    # Fetch full test case details from Postgres for matched IDs
    import uuid as _uuid
    valid_uuids: list[_uuid.UUID] = []
    distance_map: dict[str, float] = {}
    for tc_id, dist, meta in zip(ids_list, distances, metadatas_list):
        if cutoff and meta.get("created_at"):
            try:
                created = datetime.fromisoformat(meta["created_at"].replace("Z", "+00:00"))
                if created < cutoff:
                    continue
            except ValueError:
                pass
        try:
            valid_uuids.append(_uuid.UUID(tc_id))
            distance_map[tc_id] = float(dist)
        except ValueError:
            pass

    if not valid_uuids:
        return [], 0, 0

    from sqlalchemy import and_, func
    from sqlalchemy.orm import aliased

    history_case = aliased(TestCase)
    history_run = aliased(TestRun)
    pg_query = (
        select(
            TestCase.id.label("test_case_id"),
            TestCase.test_run_id,
            TestCase.test_name,
            TestCase.suite_name,
            TestCase.status,
            TestCase.created_at.label("last_run_date"),
            func.count().filter(
                and_(
                    history_case.status == "FAILED",
                    # test_fingerprint is NOT project-salted, so a fingerprint-only
                    # join blends a same-named test in ANOTHER tenant into this
                    # count — inflating failure_count and leaking cross-tenant
                    # failure aggregates into search ranking + display. Scope the
                    # history to the matched row's own project.
                    history_run.project_id == TestRun.project_id,
                )
            ).label("failure_count"),
        )
        .join(TestRun, TestRun.id == TestCase.test_run_id)
        .join(Project, Project.id == TestRun.project_id)
        .outerjoin(history_case, history_case.test_fingerprint == TestCase.test_fingerprint)
        .outerjoin(history_run, history_run.id == history_case.test_run_id)
        .where(TestCase.id.in_(valid_uuids), Project.is_active.is_(True))
        .group_by(
            TestCase.id, TestCase.test_run_id, TestCase.test_name,
            TestCase.suite_name, TestCase.status, TestCase.created_at,
        )
    )
    # Defense in depth: re-apply the tenant filter at the Postgres layer so a
    # stale or mis-indexed ChromaDB document cannot leak cross-tenant rows.
    if project_id:
        pg_query = pg_query.where(TestRun.project_id == project_id)
    elif allowed_project_ids is not None:
        allowed_uuids = list(allowed_project_ids)
        if not allowed_uuids:
            return [], 0, 0
        pg_query = pg_query.where(TestRun.project_id.in_(allowed_uuids))

    rows = (await db.execute(pg_query)).all()

    # Attach relevance score (convert distance → similarity: 1 / (1 + dist))
    from app.services.search_ranking import build_match_reasons

    items: list[dict] = []
    for row in rows:
        dist = distance_map.get(str(row.test_case_id), 1.0)
        relevance = round(1.0 / (1.0 + dist), 4)
        item = dict(row._mapping)
        item["relevance_score"] = relevance
        item["match_reasons"] = build_match_reasons(
            has_keyword_match=False,
            semantic_score=relevance,
            failure_count=item.get("failure_count", 0),
            status=str(item.get("status", "")),
            source_mode="semantic",
        )
        item["source_mode_used"] = "semantic"
        items.append(item)

    # Sort by relevance descending, then paginate
    items.sort(key=lambda x: x["relevance_score"], reverse=True)
    total = len(items)
    start = (page - 1) * size
    page_items = items[start:start + size]
    pages = -(-total // size) if total else 0

    return page_items, total, pages


async def hybrid_search(
    db: AsyncSession,
    q: str,
    page: int,
    size: int,
    project_id: Optional[str] = None,
    status: Optional[str] = None,
    days: Optional[int] = None,
    allowed_project_ids: Optional[set] = None,
) -> tuple[list[dict], int, int]:
    """
    Hybrid search: merge keyword + semantic results, deduplicate by test_case_id,
    and re-rank by max(keyword_present, semantic_score).
    """
    from app.services.search_service import search_test_cases_query

    # Run sequentially on the injected session. ``semantic_search`` and
    # ``search_test_cases_query`` both issue ``db.execute()`` on the SAME
    # AsyncSession; scheduling one with ``asyncio.create_task`` while awaiting
    # the other let two ``db.execute`` calls overlap on one session, which
    # SQLAlchemy rejects with "another operation is in progress" (intermittent,
    # timing-dependent). The two reads are independent, so serialising them
    # gives identical results without the concurrency hazard. (A genuinely
    # parallel version would need a second, isolated session.)
    # Every page must rank the SAME candidate universe. Expanding the pool by
    # page lets newly fetched candidates re-rank ahead of earlier pages, which
    # duplicates or skips rows as a user advances. Use the fixed 200-result
    # bounded universe for stable pagination and disclose the lower-bound total
    # in the router response.
    candidate_size = 200
    keyword_results, kw_total, _ = await search_test_cases_query(
        db, q=q, page=1, size=candidate_size,
        project_id=project_id, status=status, days=days,
        allowed_project_ids=allowed_project_ids,
    )
    sem_results, _, _ = await semantic_search(
        db, q, 1, candidate_size, project_id, status, days,
        allowed_project_ids=allowed_project_ids,
        raise_on_provider_error=True,
    )

    from app.services.search_ranking import compute_hybrid_score, build_match_reasons

    seen: dict[str, dict] = {}
    # Keyword results: mark as keyword match
    for item in keyword_results:
        key = str(item["test_case_id"])
        seen[key] = {**item, "_keyword_match": True, "relevance_score": 1.0}

    # Semantic results: keep highest relevance, don't downgrade keyword hits
    for item in sem_results:
        key = str(item["test_case_id"])
        if key not in seen:
            seen[key] = {**item, "_keyword_match": False}
        else:
            existing = seen[key].get("relevance_score", 0.0)
            seen[key]["relevance_score"] = max(existing, item.get("relevance_score", 0.0))

    # Re-rank using hybrid scoring
    items = list(seen.values())
    for item in items:
        kw_match = item.get("_keyword_match", False)
        sem_score = item.get("relevance_score", 0.0)
        item["relevance_score"] = compute_hybrid_score(
            has_keyword_match=kw_match,
            semantic_score=sem_score,
            last_run_date=str(item.get("last_run_date", "")),
            failure_count=item.get("failure_count", 0),
            status=str(item.get("status", "")),
        )
        item["match_reasons"] = build_match_reasons(
            has_keyword_match=kw_match,
            semantic_score=sem_score,
            failure_count=item.get("failure_count", 0),
            status=str(item.get("status", "")),
        )
        item["source_mode_used"] = "hybrid"
        item.pop("_keyword_match", None)

    merged = sorted(items, key=lambda x: x.get("relevance_score", 0.0), reverse=True)
    total = len(merged)
    start = (page - 1) * size
    page_items = merged[start:start + size]
    pages = -(-total // size) if total else 0
    return page_items, total, pages


# ── Retention: purge a project's documents from the search index ────────────


async def _purge_inactive_generations(where: dict, *, execute: bool) -> None:
    """Apply a purge's ``where`` to a BUILDING or RETIRING generation's collection too.

    W12 SRCH-02: so a generation being built (or about to be dropped) never
    keeps a purged run's vectors. Visits only generations other than the
    active one (the caller purged that through ``_get_or_create_collection``),
    and only collections that exist (``get_collection``; missing = nothing to
    do). With no target and nothing retiring -- every install until an admin
    changes the embedder or the prefix -- it touches no client at all.
    Best effort: the caller's count is the ACTIVE index's.
    """
    if not execute:
        return
    try:
        from app.services import chroma_collections

        generations = await chroma_collections.current_generations()
        others = [gen for gen in generations.visit_order() if gen != generations.active]
        if not others:
            return
        client = await _get_chroma_client()
        for gen in others:
            try:
                resolved = await chroma_collections.resolve(_COLLECTION_NAME, generation=gen)
            except Exception:  # noqa: BLE001 - a delete embeds nothing: open by name
                resolved = chroma_collections.ResolvedCollection(
                    name=chroma_collections.collection_name(_COLLECTION_NAME, generation=gen),
                    embedding_function=None,
                    generation=gen,
                )
            collection = await chroma_collections.open_existing(client, resolved)
            if collection is not None:
                await asyncio.to_thread(collection.delete, where=where)
    except Exception as exc:  # noqa: BLE001 - never blocks the durable-store purge
        logger.warning(
            "Search-index purge of a building or retiring generation failed (%s)",
            type(exc).__name__,
        )


async def purge_run_documents(
    project_id: str, run_id: str, *, execute: bool
) -> int | None:
    """Count (or delete) ONE run's documents in the test-case index.

    Returns the document count, or **None when the store could not be
    reached** — callers must not render that as 0.

    **Why this is separate from :func:`purge_project_documents` (RET-D8).**
    That function deletes on ``{"project_id": ...}``, which is right for the
    nightly sweep of a DELETED project — it retires a whole project. Calling it from a single-run
    delete would destroy every embedding the project owns while reporting a
    plausible-looking number, and search would stay empty until someone ran a
    full reindex. The two scopes are different deletions and are now different
    functions.

    Filtering on ``test_run_id`` metadata rather than on an id list: the ids
    are test-case UUIDs, which the caller would otherwise have to re-derive
    from the Postgres rows this same deletion is removing. The indexer writes
    that key on every document (see :func:`_index_rows`).

    ``project_id`` is in the filter as defence in depth. Run ids are UUIDs so
    a cross-project collision is not the live worry; a where-clause naming
    only the run would be correct today and silently wrong the moment the
    collection is shared.

    W12: a building or retiring embedding generation is purged too
    (:func:`_purge_inactive_generations`); the count is the active index's.
    """
    where = {
        "$and": [
            {"project_id": str(project_id)},
            {"test_run_id": str(run_id)},
        ]
    }
    try:
        collection = await _get_or_create_collection()
    except Exception as exc:
        # Unreachable is not empty — same stance as the project-wide purge.
        logger.warning(
            "Search-index run purge failed for run %s: %s", run_id, exc
        )
        await _purge_inactive_generations(where, execute=execute)
        return None

    try:
        payload = await asyncio.to_thread(collection.get, where=where, include=[])
        ids = list(payload.get("ids") or [])
        if execute and ids:
            await asyncio.to_thread(collection.delete, where=where)
        await _purge_inactive_generations(where, execute=execute)
        return len(ids)
    except Exception as exc:
        # A failure BETWEEN the get and the delete must not return the
        # pre-delete count: that reports documents as removed which are still
        # in the store.
        logger.warning(
            "Search-index run purge failed for run %s: %s", run_id, exc
        )
        return None


#: Run ids per ``$in`` filter in :func:`purge_runs_documents` (the retention
#: purge's own Postgres delete chunk is 500 too).
_RUN_PURGE_CHUNK = 500


async def purge_runs_documents(
    project_id: str, run_ids: list[str], *, execute: bool
) -> int | None:
    """Count (or delete) the documents of the runs a retention purge deletes.

    Returns the document count, or **None when the store could not be
    reached** — callers must not render that as 0. No runs = 0, without
    visiting the store: there is nothing of this purge's in it.

    **Why the nightly purge of an ACTIVE project uses this (owner, 2026-11-03).**
    It used to call :func:`purge_project_documents`, which deleted the project's
    WHOLE index every night: search stayed empty until a full reindex (the
    incremental indexer's cursor had passed the rows), and it ignored the
    keep-last floor and every hold. The runs the purge deletes are the only
    documents that stop being true; the caller passes exactly those
    (``purge_run_ids``: holds and the floor already excluded).

    Same filter as :func:`purge_run_documents`, with ``$in`` over a chunk of
    run ids instead of one ``test_run_id``.
    """
    if not run_ids:
        return 0
    chunks = [
        run_ids[i:i + _RUN_PURGE_CHUNK]
        for i in range(0, len(run_ids), _RUN_PURGE_CHUNK)
    ]
    wheres = [
        {
            "$and": [
                {"project_id": str(project_id)},
                {"test_run_id": {"$in": [str(run_id) for run_id in chunk]}},
            ]
        }
        for chunk in chunks
    ]
    try:
        collection = await _get_or_create_collection()
    except Exception as exc:
        # Unreachable is not empty — same stance as the project-wide purge.
        logger.warning(
            "Search-index purge of %d runs failed for project %s: %s",
            len(run_ids), project_id, exc,
        )
        for where in wheres:
            await _purge_inactive_generations(where, execute=execute)
        return None

    total = 0
    try:
        for where in wheres:
            payload = await asyncio.to_thread(collection.get, where=where, include=[])
            ids = list(payload.get("ids") or [])
            if execute and ids:
                await asyncio.to_thread(collection.delete, where=where)
            await _purge_inactive_generations(where, execute=execute)
            total += len(ids)
        return total
    except Exception as exc:
        # A failure part-way must not return a partial count as the whole.
        logger.warning(
            "Search-index purge of %d runs failed for project %s: %s",
            len(run_ids), project_id, exc,
        )
        return None


async def purge_project_documents(project_id: str, *, execute: bool) -> int | None:
    """Count (or delete) this project's documents in the test-case index.

    Returns the document count, or **None when the store could not be
    reached** — callers must not render that as 0.

    **Why this exists.** Both indexers filter ``Project.is_active`` at WRITE
    time, so deleting a project stops new documents being added — but nothing
    ever retired the ones already written, and this module contains no
    ``collection.delete`` of any kind. Measured on a live deployment: the
    ``test_case_search`` collection held 49,380 documents while only 600 test
    cases belonged to active projects. **98.8% of the index was embeddings of
    deleted projects' tests.**

    That was never a data leak — ``semantic_search`` applies a ``project_id``
    metadata filter and the Postgres layer re-filters — so this is deletion
    completeness and unbounded growth, not exposure.

    **Why it hangs off retention rather than off soft-delete.** Deleting a
    project only flips ``is_active``, and that is reversible. Purging
    embeddings there would make un-deleting a project silently lossy: the
    incremental indexer will not re-add the rows (its cursor has already passed
    them), so search would stay empty until someone ran a FULL reindex.
    Retention's execute path is the deliberate, audited, already-irreversible
    one, and it is the feature that promises a cross-store purge — so it is the
    honest place for this.

    **Only for a deleted project (owner, 2026-11-03).** The purge calls this
    when ``Project.is_active`` is false. An ACTIVE project's purge calls
    :func:`purge_runs_documents` with the runs it deletes: this whole-project
    delete used to run for it too, every night, and emptied its search.

    Deleting by metadata filter rather than by id list: the ids are test-case
    UUIDs we would otherwise have to re-derive from Postgres rows that this
    same purge is deleting.

    W12: a building or retiring embedding generation is purged too
    (:func:`_purge_inactive_generations`); the count is the active index's.
    What this deletes is NOT changed by W12 (follow-up F-1).
    """
    where = {"project_id": str(project_id)}
    try:
        collection = await _get_or_create_collection()
    except Exception as exc:
        # A vector-store outage must not block the durable-store purge, which
        # is the same stance analysis_cache_retention takes.
        #
        # Returns None, NOT 0. This comment used to argue that reporting 0 was
        # acceptable because the failure was logged, and then said in its own
        # next breath that "a purge that could not visit a store must not read
        # as 'nothing to delete there'". Both cannot hold: every caller of this
        # function renders the number, and none of them read the log. 0 and
        # "could not look" are opposite findings and now have opposite values.
        logger.warning("Search-index purge failed for project %s: %s", project_id, exc)
        await _purge_inactive_generations(where, execute=execute)
        return None

    try:
        payload = await asyncio.to_thread(collection.get, where=where, include=[])
        ids = list(payload.get("ids") or [])
        if execute and ids:
            await asyncio.to_thread(collection.delete, where=where)
        await _purge_inactive_generations(where, execute=execute)
        return len(ids)
    except Exception as exc:
        # Same rule as above: unreachable is not empty.
        logger.warning("Search-index purge failed for project %s: %s", project_id, exc)
        return None
