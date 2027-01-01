"""Undo for ONE bulk classification of uncategorised failures (issue 981).

``POST /analytics/classify-uncategorized`` writes three things for every
failure it tags: the test case's category, who set it (``human``), and the
category of the analysis behind that test case, if there is one. None of them
records what was there before, and nothing marks a row as tagged by one
particular click. So the write hands what it replaced to :func:`remember`,
which keeps it for :data:`UNDO_TTL_SECONDS` under an unguessable token, and
``POST /analytics/classify-uncategorized/undo`` hands that token back.

What an undo covers is decided HERE, from the stored batch, never from ids a
browser sends: the batch names its project, the person who tagged, the
category, and each row's earlier state. :func:`revert` puts a row back only
where it still carries exactly what the click wrote (that category, set by a
person, in that project); a failure corrected again since, by a person or by a
later analysis, is left as it is.

Kept in application Redis and not in a table: the record is needed for an
hour, by one person, and a schema change for it would outlive its use. When
Redis cannot take the batch the classification still succeeds and simply
offers no undo.

No ``commit()`` here: the route commits.
"""
from __future__ import annotations

import json
import secrets
import uuid
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional, Sequence

import structlog
from sqlalchemy import select, update

from app.models.postgres import AIAnalysis, TestCase, TestRun
from app.services.failure_category_sync import SOURCE_HUMAN

logger = structlog.get_logger("services.classify_undo")

#: How long one classification can be undone.
UNDO_TTL_SECONDS = 3600

_KEY_PREFIX = "classify_undo:"
#: Ids per statement: asyncpg binds at most 32,767 parameters.
_CHUNK = 5000
_VERSION = 1


class UndoStoreUnavailable(RuntimeError):
    """The batch could not be read: Redis did not answer. Not "no such batch"."""


@dataclass(frozen=True)
class PriorRow:
    """One failure the classification is about to tag, as it stands before."""

    test_case_id: uuid.UUID
    category: Optional[str]
    source: Optional[str]
    has_analysis: bool
    analysis_category: Optional[str]


@dataclass(frozen=True)
class UndoOffer:
    token: str
    #: Seconds the batch is kept for from now.
    expires_in_seconds: int


@dataclass(frozen=True)
class UndoBatch:
    token: str
    project_id: uuid.UUID
    actor_user_id: uuid.UUID
    category: str
    #: (earlier category, earlier source) -> the test cases that had them.
    cases: dict[tuple[Optional[str], Optional[str]], list[uuid.UUID]] = field(default_factory=dict)
    #: earlier analysis category -> the test cases whose analysis had it.
    analyses: dict[Optional[str], list[uuid.UUID]] = field(default_factory=dict)

    @property
    def size(self) -> int:
        return sum(len(ids) for ids in self.cases.values())


@dataclass(frozen=True)
class Reverted:
    #: Test cases put back to what they were before the classification.
    test_case_ids: list[uuid.UUID]
    #: Of those, the ones whose analysis category was put back too.
    analysis_test_case_ids: list[uuid.UUID]


def _value(category: Any) -> Optional[str]:
    value = getattr(category, "value", category)
    return value if isinstance(value, str) else None


def _key(token: str) -> str:
    return _KEY_PREFIX + token


def _chunks(ids: Sequence[uuid.UUID]) -> Iterable[Sequence[uuid.UUID]]:
    for start in range(0, len(ids), _CHUNK):
        yield ids[start:start + _CHUNK]


def _encode(
    project_id: uuid.UUID, actor_user_id: uuid.UUID, category: str, rows: Sequence[PriorRow],
) -> str:
    cases: dict[tuple[Optional[str], Optional[str]], list[str]] = {}
    analyses: dict[Optional[str], list[str]] = {}
    for row in rows:
        cases.setdefault((_value(row.category), row.source), []).append(row.test_case_id.hex)
        # An analysis that already said this category is not changed by the
        # write, so there is nothing of it to put back.
        if row.has_analysis and _value(row.analysis_category) != category:
            analyses.setdefault(_value(row.analysis_category), []).append(row.test_case_id.hex)
    return json.dumps({
        "v": _VERSION,
        "project_id": str(project_id),
        "actor_user_id": str(actor_user_id),
        "category": category,
        "cases": [{"category": c, "source": s, "ids": ids} for (c, s), ids in cases.items()],
        "analyses": [{"category": c, "ids": ids} for c, ids in analyses.items()],
    }, separators=(",", ":"))


def _decode(token: str, raw: Any) -> Optional[UndoBatch]:
    try:
        doc = json.loads(raw)
        if doc.get("v") != _VERSION:
            return None
        return UndoBatch(
            token=token,
            project_id=uuid.UUID(doc["project_id"]),
            actor_user_id=uuid.UUID(doc["actor_user_id"]),
            category=str(doc["category"]),
            cases={
                (group["category"], group["source"]): [uuid.UUID(hex=i) for i in group["ids"]]
                for group in doc["cases"]
            },
            analyses={group["category"]: [uuid.UUID(hex=i) for i in group["ids"]] for group in doc["analyses"]},
        )
    except (ValueError, TypeError, KeyError, AttributeError):
        logger.warning("classify_undo_batch_unreadable")
        return None


async def remember(
    *,
    project_id: uuid.UUID,
    actor_user_id: uuid.UUID,
    category: str,
    rows: Sequence[PriorRow],
) -> Optional[UndoOffer]:
    """Keep what one classification replaced; the token that undoes it, or
    None when it could not be kept (the classification stands either way)."""
    if not rows:
        return None
    token = secrets.token_urlsafe(24)
    try:
        from app.db.redis_client import get_redis

        await get_redis().set(
            _key(token), _encode(project_id, actor_user_id, category, rows), ex=UNDO_TTL_SECONDS,
        )
    except Exception as exc:  # noqa: BLE001 -- an undo record never fails the classification
        logger.warning("classify_undo_not_recorded", error_type=type(exc).__name__, count=len(rows))
        return None
    return UndoOffer(token=token, expires_in_seconds=UNDO_TTL_SECONDS)


async def load(token: str) -> Optional[UndoBatch]:
    """The batch behind ``token``; None when there is none (never issued,
    expired, or already undone). Raises :class:`UndoStoreUnavailable` when
    Redis did not answer, so "try again" is not reported as "gone"."""
    try:
        from app.db.redis_client import get_redis

        raw = await get_redis().get(_key(token))
    except Exception as exc:  # noqa: BLE001
        logger.warning("classify_undo_store_unavailable", error_type=type(exc).__name__)
        raise UndoStoreUnavailable() from exc
    if raw is None:
        return None
    return _decode(token, raw)


async def forget(token: str) -> None:
    """An undo is used once."""
    try:
        from app.db.redis_client import get_redis

        await get_redis().delete(_key(token))
    except Exception as exc:  # noqa: BLE001 -- the rows are already back; the key expires by itself
        logger.warning("classify_undo_not_forgotten", error_type=type(exc).__name__)


async def revert(db: Any, batch: UndoBatch) -> Reverted:
    """Put back the rows of ``batch`` that still carry what its click wrote.

    A test case is put back only if it is still in the batch's project, still
    has the batch's category and that category is still a person's
    (``human``): the three things the classification wrote. Its analysis is put
    back only if the test case was, and only if the analysis still has the
    batch's category (a later analysis that concluded something else stays).
    """
    in_project = select(TestRun.id).where(TestRun.project_id == batch.project_id)
    reverted: list[uuid.UUID] = []
    for (category, source), ids in batch.cases.items():
        for chunk in _chunks(ids):
            result = await db.execute(
                update(TestCase)
                .where(
                    TestCase.id.in_(chunk),
                    TestCase.test_run_id.in_(in_project),
                    TestCase.failure_category == batch.category,
                    TestCase.failure_category_source == SOURCE_HUMAN,
                )
                .values(failure_category=category, failure_category_source=source)
                .returning(TestCase.id)
                .execution_options(synchronize_session=False)
            )
            reverted.extend(row[0] for row in result.all())

    put_back = set(reverted)
    analyses: list[uuid.UUID] = []
    for category, ids in batch.analyses.items():
        for chunk in _chunks([i for i in ids if i in put_back]):
            result = await db.execute(
                update(AIAnalysis)
                .where(
                    AIAnalysis.test_case_id.in_(chunk),
                    AIAnalysis.failure_category == batch.category,
                )
                .values(failure_category=category)
                .returning(AIAnalysis.test_case_id)
                .execution_options(synchronize_session=False)
            )
            analyses.extend(row[0] for row in result.all())
    return Reverted(test_case_ids=reverted, analysis_test_case_ids=analyses)
