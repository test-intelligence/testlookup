"""Test baselines: freeze a named set of case versions, read it, compare two (TM-3 V3).

A baseline is taken from the case list's filters, a suite or a plan. It holds
case ids and version numbers; the text of each version is the immutable
``test_case_versions`` row. A plan item that is pinned is frozen at its pinned
version, any other case at its current one.

Nothing here updates a baseline or its items. A newer baseline replaces an
older one by naming it (``supersedes_id``), and ``delete_baseline`` removes one
with its reason kept in the audit trail. ``content_digest`` is computed over
the frozen pairs when they are written; ``baseline_detail`` computes it again
from what is stored and says whether the two agree.

Stages only; the route commits.
"""
from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from typing import Any, Iterable, Optional

from fastapi import HTTPException
from sqlalchemy import and_, case, delete, func, insert, literal, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.test_library_vocab import RETIRED_STATES
from app.models.postgres import (
    ManagedTestCase,
    Release,
    TestBaseline,
    TestBaselineItem,
    TestCaseVersion,
    TestPlan,
    TestPlanItem,
    User,
)
from app.services import test_baseline_vocab as vocab
from app.services import test_management_webhooks as webhooks
from app.services import test_signature_service as signatures
from app.services import test_signature_vocab as signature_vocab
from app.services.activity.service import ActorRef, record as record_activity
from app.services.test_case_lifecycle_service import (
    requirement_links_of,
    requirement_links_of_cases,
    stage_test_case_snapshot,
)
from app.services.test_management_audit_service import audit_event
from app.services.test_management_service import CaseListFilters, managed_case_list_query

_I = TestBaselineItem
_CHUNK = 1000


async def baselines_enabled(db: AsyncSession, *, project_id: uuid.UUID, user: Any) -> bool:
    """The ``test_baselines`` flag for this project and caller (passes ``db``: no second session)."""
    from app.services import feature_flags  # noqa: PLC0415

    return bool(await feature_flags.is_enabled(vocab.FLAG, db=db, project_id=project_id, user=user))


async def require_baselines(db: AsyncSession, project_id: uuid.UUID, user: Any) -> None:
    if not await baselines_enabled(db, project_id=project_id, user=user):
        raise HTTPException(status_code=404, detail=vocab.OFF)


def content_digest(pairs: Iterable[tuple[Any, int]]) -> str:
    """SHA-256 (hex) over the ``case id:version`` lines, sorted: the same set gives the same digest."""
    lines = sorted(f"{case_id}:{version}" for case_id, version in pairs)
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


# ── what to freeze ───────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class Source:
    """What a baseline is taken from, already checked: the filters belong to the project."""

    kind: str
    filters: CaseListFilters = CaseListFilters()
    search: Optional[str] = None
    suite_name: Optional[str] = None
    plan: Optional[TestPlan] = None

    def facts(self) -> Optional[dict[str, Any]]:
        """The filters as the baseline keeps them; None for a plan."""
        if self.plan is not None:
            return None
        sent = {
            "suite_name": self.suite_name,
            "status": list(self.filters.statuses),
            "test_type": list(self.filters.test_types),
            "priority": list(self.filters.priorities),
            "automation": self.filters.automation,
            "requirement": self.filters.requirement_key,
            "folder": self.filters.folder.label if self.filters.folder is not None else None,
            "custom_field": [test.label for test in self.filters.custom_fields],
            "search": self.search,
        }
        return {key: value for key, value in sent.items() if value}

    def label(self) -> str:
        """The source in words, at most 500 characters."""
        if self.plan is not None:
            return self.plan.name[:500]
        words = {
            "status": "Status", "test_type": "Type", "priority": "Priority", "automation": "Automation",
            "requirement": "Requirement", "folder": "Folder", "custom_field": "Field", "search": "Search",
        }
        parts = [
            # A folder's own name and a field's are said as they are; the others are the filters' words.
            f"{words[key]}: {value}" if key == "folder"
            else ", ".join(value) if key == "custom_field"
            else f"{words[key]}: {', '.join(value) if isinstance(value, list) else value}".replace("_", " ")
            for key, value in (self.facts() or {}).items() if key in words
        ]
        if self.kind == vocab.SUITE:
            parts.insert(0, self.suite_name or "")
        return (" · ".join(parts) or "All test cases in use")[:500]


@dataclass(frozen=True, slots=True)
class Frozen:
    """One case about to be frozen."""

    case_id: uuid.UUID
    version: int
    title: str
    status: Optional[str]
    suite_name: Optional[str]
    #: this version has its saved row, so its text can be read later
    recorded: bool
    #: this is the case's current version, not an older one a plan item is pinned to
    current: bool


async def load_plan(db: AsyncSession, project_id: uuid.UUID, plan_id: uuid.UUID, *, lock: bool = False) -> TestPlan:
    """The plan of THIS project; locked for a freeze, so its number and its items are one state."""
    statement = select(TestPlan).where(TestPlan.id == plan_id, TestPlan.project_id == project_id)
    if lock:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    plan = (await db.execute(statement)).scalar_one_or_none()
    if plan is None:
        raise HTTPException(status_code=404, detail=vocab.PLAN_NOT_FOUND)
    return plan


def _selected_cases(project_id: uuid.UUID, source: Source) -> Any:
    """``(case id, version to freeze)`` for every case the source selects, as a subquery."""
    if source.plan is not None:
        return (
            select(
                ManagedTestCase.id.label("case_id"),
                func.coalesce(TestPlanItem.pinned_case_version, ManagedTestCase.version, 1).label("version"),
            )
            .join(TestPlanItem, TestPlanItem.test_case_id == ManagedTestCase.id)
            .where(TestPlanItem.plan_id == source.plan.id, ManagedTestCase.project_id == project_id)
            .distinct()
            .subquery()
        )
    query = managed_case_list_query(
        project_id, search=source.search, suite_name=source.suite_name,
        filters=source.filters, search_requirements=True,
    )
    return query.with_only_columns(
        ManagedTestCase.id.label("case_id"), func.coalesce(ManagedTestCase.version, 1).label("version"),
    ).subquery()


async def frozen_cases(db: AsyncSession, project_id: uuid.UUID, source: Source) -> list[Frozen]:
    """Every case the source selects, with the version to freeze and how that version reads.

    422 when nothing matches or more than ``MAX_ITEMS`` do: a baseline is
    never empty and never cut short.
    """
    chosen = _selected_cases(project_id, source)
    count = int(await db.scalar(select(func.count(func.distinct(chosen.c.case_id)))) or 0)
    if count == 0:
        raise HTTPException(status_code=422, detail=vocab.PLAN_EMPTY if source.plan is not None else vocab.NO_CASES)
    if count > vocab.MAX_ITEMS:
        raise HTTPException(status_code=422, detail=vocab.TOO_MANY.format(count=f"{count:,}"))
    saved = TestCaseVersion
    rows = (
        await db.execute(
            select(
                chosen.c.case_id, chosen.c.version, saved.id.label("saved_id"),
                saved.title.label("saved_title"), saved.status.label("saved_status"),
                saved.suite_name.label("saved_suite"),
                ManagedTestCase.title, ManagedTestCase.status, ManagedTestCase.suite_name,
                func.coalesce(ManagedTestCase.version, 1).label("live_version"),
            )
            .select_from(chosen)
            .join(ManagedTestCase, ManagedTestCase.id == chosen.c.case_id)
            .outerjoin(saved, and_(saved.test_case_id == chosen.c.case_id, saved.version == chosen.c.version))
        )
    ).all()
    found: dict[uuid.UUID, Frozen] = {}
    for row in rows:
        recorded = row.saved_id is not None
        status = row.saved_status if recorded else row.status
        found.setdefault(row.case_id, Frozen(
            case_id=row.case_id, version=int(row.version),
            title=row.saved_title if recorded else row.title,
            status=getattr(status, "value", status),
            suite_name=row.saved_suite if recorded else row.suite_name,
            recorded=recorded, current=int(row.version) == int(row.live_version),
        ))
    return sorted(found.values(), key=lambda item: (item.title.lower(), str(item.case_id)))


async def preview(db: AsyncSession, project_id: uuid.UUID, source: Source) -> dict[str, Any]:
    """How many cases a baseline taken now would hold, and in which status. Reads only.

    Zero is an answer here, so the form can say it before anything is sent.
    """
    try:
        cases = await frozen_cases(db, project_id, source)
    except HTTPException as exc:
        if exc.detail in (vocab.NO_CASES, vocab.PLAN_EMPTY):
            return {"count": 0, "by_status": {}, "source_label": source.label(), "content_digest": None}
        raise
    by_status: dict[str, int] = {}
    for item in cases:
        by_status[item.status or "unknown"] = by_status.get(item.status or "unknown", 0) + 1
    return {
        "count": len(cases), "by_status": by_status, "source_label": source.label(),
        "content_digest": content_digest((item.case_id, item.version) for item in cases),
    }


async def save_first_versions(
    db: AsyncSession, cases: list[Frozen], *, summary: str = vocab.FIRST_VERSION_SUMMARY,
) -> list[Frozen]:
    """Save a version of each case that has none at its current number, so the frozen version can be read later.

    Only cases from before versions were saved need it. The rows are locked
    and read again; a case edited meanwhile is frozen as it reads now. An
    OLDER version a plan item is pinned to, if it was never saved, cannot be
    written after the fact: it stays "not recorded".
    """
    todo = [item.case_id for item in cases if item.current and not item.recorded]
    replaced: dict[uuid.UUID, Frozen] = {}
    for start in range(0, len(todo), _CHUNK):
        part = todo[start:start + _CHUNK]
        rows = (
            await db.execute(
                select(ManagedTestCase).where(ManagedTestCase.id.in_(part)).order_by(ManagedTestCase.id)
                .with_for_update().execution_options(populate_existing=True)
            )
        ).scalars().all()
        saved = {
            (case_id, version)
            for case_id, version in (
                await db.execute(
                    select(TestCaseVersion.test_case_id, TestCaseVersion.version)
                    .where(TestCaseVersion.test_case_id.in_(part))
                )
            ).all()
        }
        for test_case in rows:
            version = int(test_case.version or 1)
            if (test_case.id, version) not in saved:
                test_case.version = version
                stage_test_case_snapshot(
                    db, test_case, actor_id=None, change_type=vocab.FIRST_VERSION_TYPE,
                    change_summary=summary,
                    requirement_links=await requirement_links_of(db, test_case.id),
                )
            replaced[test_case.id] = Frozen(
                case_id=test_case.id, version=version, title=test_case.title,
                status=getattr(test_case.status, "value", test_case.status),
                suite_name=test_case.suite_name, recorded=True, current=True,
            )
    if replaced:
        await db.flush()
    return [replaced.get(item.case_id, item) for item in cases]


# ── writing ──────────────────────────────────────────────────────────────────


async def project_release(
    db: AsyncSession, project_id: uuid.UUID, release_id: Optional[uuid.UUID],
) -> Optional[Release]:
    """The release of THIS project; 404 for another project's."""
    if release_id is None:
        return None
    release = (
        await db.execute(select(Release).where(Release.id == release_id, Release.project_id == project_id))
    ).scalar_one_or_none()
    if release is None:
        raise HTTPException(status_code=404, detail=vocab.RELEASE_NOT_FOUND)
    return release


async def _older(db: AsyncSession, project_id: uuid.UUID, older_id: Optional[uuid.UUID]) -> Optional[TestBaseline]:
    """The baseline to replace: of this project, and not replaced already. Locked."""
    if older_id is None:
        return None
    older = (
        await db.execute(
            select(TestBaseline).where(TestBaseline.id == older_id, TestBaseline.project_id == project_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if older is None:
        raise HTTPException(status_code=404, detail=vocab.SUPERSEDED_NOT_FOUND)
    newer = await db.scalar(select(TestBaseline.name).where(TestBaseline.supersedes_id == older.id))
    if newer is not None:
        raise HTTPException(
            status_code=409, detail=vocab.ALREADY_SUPERSEDED.format(name=older.name, newer=newer),
        )
    return older


async def _refuse_a_taken_name(db: AsyncSession, project_id: uuid.UUID, name: str) -> None:
    taken = await db.scalar(
        select(TestBaseline.name)
        .where(TestBaseline.project_id == project_id, func.lower(TestBaseline.name) == name.lower())
    )
    if taken is not None:
        raise HTTPException(status_code=409, detail=vocab.NAME_TAKEN.format(name=taken))


async def create_baseline(
    db: AsyncSession,
    project_id: uuid.UUID,
    source: Source,
    actor: User,
    *,
    name: str,
    description: Optional[str] = None,
    release_id: Optional[uuid.UUID] = None,
    supersedes_id: Optional[uuid.UUID] = None,
    expected_digest: Optional[str] = None,
    signing: Optional[signatures.Signing] = None,
) -> TestBaseline:
    """Freeze what the source selects under ``name``; with ``supersedes_id`` it replaces that baseline.

    ``expected_digest`` is the preview's: when the cases are not the ones it
    counted, the baseline is refused.
    """
    await signatures.require_signature(db, project_id, signing, actor)
    release = await project_release(db, project_id, release_id)
    older = await _older(db, project_id, supersedes_id)
    await _refuse_a_taken_name(db, project_id, name)
    cases = await save_first_versions(db, await frozen_cases(db, project_id, source))
    digest = content_digest((item.case_id, item.version) for item in cases)
    if expected_digest is not None and expected_digest != digest:
        raise HTTPException(status_code=409, detail=signature_vocab.BASELINE_CHANGED)
    baseline = TestBaseline(
        id=uuid.uuid4(),
        project_id=project_id,
        name=name,
        description=description,
        release_id=release.id if release else None,
        release_name=release.name if release else None,
        source_kind=source.kind,
        source_label=source.label(),
        source_filter=source.facts(),
        source_plan_id=source.plan.id if source.plan is not None else None,
        source_plan_version=source.plan.version if source.plan is not None else None,
        item_count=len(cases),
        content_digest=digest,
        supersedes_id=older.id if older else None,
        created_by_id=actor.id,
    )
    try:
        async with db.begin_nested():
            db.add(baseline)
            await db.flush()
    except IntegrityError as exc:
        # Two requests at once: the other one took the name, or replaced the same baseline.
        raced = older is not None and "supersedes" in str(exc.orig)
        raise HTTPException(
            status_code=409,
            detail=vocab.ALREADY_SUPERSEDED.format(name=older.name, newer="another baseline")
            if raced and older is not None else vocab.NAME_TAKEN.format(name=name),
        ) from None
    for start in range(0, len(cases), _CHUNK):
        # Linking a requirement saves no version, so a case frozen as it is now keeps the links it has now.
        links = await requirement_links_of_cases(
            db, [item.case_id for item in cases[start:start + _CHUNK] if item.current],
        )
        await db.execute(insert(_I), [
            {
                "id": uuid.uuid4(), "baseline_id": baseline.id, "test_case_id": item.case_id,
                "case_version": item.version, "case_title": item.title, "case_status": item.status,
                "suite_name": item.suite_name, "requirement_links": links.get(item.case_id),
            }
            for item in cases[start:start + _CHUNK]
        ])
    await _record_created(db, baseline, older, actor)
    await signatures.sign(
        db, signing, actor, project_id=project_id, entity_type=signature_vocab.BASELINE, entity_id=baseline.id,
        label=baseline.name, action=signature_vocab.CREATE,
    )
    await webhooks.baseline_created(db, baseline)
    return baseline


def _facts(baseline: TestBaseline) -> dict[str, Any]:
    """The baseline as its audit rows keep it."""
    facts = {
        "name": baseline.name, "item_count": baseline.item_count, "content_digest": baseline.content_digest,
        "source_kind": baseline.source_kind, "source": baseline.source_label, "release": baseline.release_name,
        "source_plan_version": baseline.source_plan_version,
    }
    return {key: value for key, value in facts.items() if value is not None}


async def _record_created(
    db: AsyncSession, baseline: TestBaseline, older: Optional[TestBaseline], actor: User,
) -> None:
    created = _facts(baseline)
    frozen = "1 test case" if baseline.item_count == 1 else f"{baseline.item_count} test cases"
    if older is not None:
        created["supersedes"] = older.name
    await audit_event(
        db, "test_baseline", baseline.id, baseline.project_id, "created", actor,
        new_values=created, details=f"\"{baseline.name}\": {frozen} frozen",
    )
    await record_activity(
        db, project_id=baseline.project_id, event_type="baseline.created", actor=ActorRef.from_user(actor),
        entity_id=baseline.id, entity_label=baseline.name,
        context={"count": baseline.item_count, "source": baseline.source_kind},
    )
    if older is None:
        return
    await audit_event(
        db, "test_baseline", older.id, baseline.project_id, "superseded", actor,
        new_values={"superseded_by": baseline.name, "superseded_by_id": str(baseline.id)},
        details=f"\"{older.name}\" replaced by \"{baseline.name}\"",
    )
    await record_activity(
        db, project_id=baseline.project_id, event_type="baseline.superseded", actor=ActorRef.from_user(actor),
        entity_id=older.id, entity_label=older.name, context={"superseded_by": baseline.name},
    )


async def delete_baseline(db: AsyncSession, baseline: TestBaseline, reason: str, actor: User) -> None:
    """Remove a baseline and its items. The audit row keeps its name, digest, size and the reason."""
    await audit_event(
        db, "test_baseline", baseline.id, baseline.project_id, "deleted", actor,
        old_values=_facts(baseline), reason=reason, details=f"\"{baseline.name}\" deleted: {reason}",
    )
    await record_activity(
        db, project_id=baseline.project_id, event_type="baseline.deleted", actor=ActorRef.from_user(actor),
        entity_id=baseline.id, entity_label=baseline.name, context={"reason": reason},
    )
    await db.execute(delete(_I).where(_I.baseline_id == baseline.id))
    await db.execute(delete(TestBaseline).where(TestBaseline.id == baseline.id))


# ── reading ──────────────────────────────────────────────────────────────────


def _heads() -> Any:
    """Baselines with their author, the baseline each replaces and the one that replaced it."""
    newer, older = aliased(TestBaseline), aliased(TestBaseline)
    return (
        select(
            TestBaseline, func.coalesce(func.nullif(User.full_name, ""), User.username).label("author"),
            newer.id.label("newer_id"), newer.name.label("newer_name"), older.name.label("older_name"),
        )
        .outerjoin(User, User.id == TestBaseline.created_by_id)
        .outerjoin(newer, newer.supersedes_id == TestBaseline.id)
        .outerjoin(older, older.id == TestBaseline.supersedes_id)
    )


def _head(row: Any) -> dict[str, Any]:
    baseline = row[0]
    return {
        "id": baseline.id, "project_id": baseline.project_id, "name": baseline.name,
        "description": baseline.description, "release_id": baseline.release_id,
        "release_name": baseline.release_name, "source_kind": baseline.source_kind,
        "source_label": baseline.source_label, "source_filter": baseline.source_filter,
        "source_plan_id": baseline.source_plan_id, "source_plan_version": baseline.source_plan_version,
        "item_count": baseline.item_count, "content_digest": baseline.content_digest,
        "supersedes_id": baseline.supersedes_id, "supersedes_name": row.older_name,
        "superseded_by_id": row.newer_id, "superseded_by_name": row.newer_name,
        "created_by_id": baseline.created_by_id,
        "created_by_name": row.author,
        "created_at": baseline.created_at,
    }


async def list_baselines(
    db: AsyncSession, project_id: uuid.UUID, *, page: int, size: int, release_id: Optional[uuid.UUID] = None,
) -> dict[str, Any]:
    """One page of the project's baselines, newest first."""
    where = [TestBaseline.project_id == project_id]
    if release_id is not None:
        where.append(TestBaseline.release_id == release_id)
    total = int(await db.scalar(select(func.count()).select_from(TestBaseline).where(*where)) or 0)
    rows = (
        await db.execute(
            _heads().where(*where).order_by(TestBaseline.created_at.desc(), TestBaseline.id.desc())
            .offset((page - 1) * size).limit(size)
        )
    ).all()
    return {"items": [_head(row) for row in rows], "total": total, "page": page, "size": size,
            "pages": -(-total // size)}


async def baseline_head(db: AsyncSession, baseline_id: uuid.UUID) -> dict[str, Any]:
    return _head((await db.execute(_heads().where(TestBaseline.id == baseline_id))).one())


def _state() -> Any:
    """What became of a frozen case since, as SQL over the item and its live case."""
    return case(
        (ManagedTestCase.id.is_(None), literal(vocab.MISSING)),
        (ManagedTestCase.status.in_(list(RETIRED_STATES)), literal(vocab.RETIRED)),
        (func.coalesce(ManagedTestCase.version, 1) != _I.case_version, literal(vocab.CHANGED)),
        else_=literal(vocab.UNCHANGED),
    )


async def baseline_detail(db: AsyncSession, baseline: TestBaseline) -> dict[str, Any]:
    """The baseline, how many of its cases changed since, and whether its content still matches its digest."""
    state = _state().label("state")
    counts = {name: 0 for name in vocab.ITEM_STATES}
    for name, count in (
        await db.execute(
            select(state, func.count()).select_from(_I)
            .outerjoin(ManagedTestCase, ManagedTestCase.id == _I.test_case_id)
            .where(_I.baseline_id == baseline.id).group_by(state)
        )
    ).all():
        counts[name] = int(count)
    pairs = (
        await db.execute(select(_I.test_case_id, _I.case_version).where(_I.baseline_id == baseline.id))
    ).all()
    return {
        **await baseline_head(db, baseline.id),
        "states": counts,
        "digest_matches": content_digest((pair[0], pair[1]) for pair in pairs) == baseline.content_digest,
    }


def _items(baseline_id: uuid.UUID) -> Any:
    saved = TestCaseVersion
    return (
        select(
            _I.test_case_id, _I.case_version, _I.case_title, _I.case_status, _I.suite_name,
            ManagedTestCase.version.label("current_version"), ManagedTestCase.status.label("current_status"),
            _state().label("state"), saved.id.is_not(None).label("recorded"),
        )
        .select_from(_I)
        .outerjoin(ManagedTestCase, ManagedTestCase.id == _I.test_case_id)
        .outerjoin(saved, and_(saved.test_case_id == _I.test_case_id, saved.version == _I.case_version))
        .where(_I.baseline_id == baseline_id)
        .order_by(func.lower(_I.case_title), _I.test_case_id)
    )


def _item(row: Any) -> dict[str, Any]:
    return {
        "test_case_id": row.test_case_id, "case_version": row.case_version, "case_title": row.case_title,
        "case_status": row.case_status, "suite_name": row.suite_name,
        "current_version": row.current_version,
        "current_status": getattr(row.current_status, "value", row.current_status),
        "state": row.state, "recorded": bool(row.recorded),
    }


async def baseline_items(
    db: AsyncSession, baseline: TestBaseline, *, page: int, size: int,
    search: Optional[str] = None, state: Optional[str] = None,
) -> dict[str, Any]:
    """One page of a baseline's cases by title; ``state`` keeps those one thing happened to since."""
    from app.services.sql_utils import like_contains  # noqa: PLC0415

    if state is not None and state not in vocab.ITEM_STATES:
        raise HTTPException(status_code=422, detail=vocab.STATE_INVALID)
    query = _items(baseline.id)
    if search:
        pattern = like_contains(search)
        query = query.where(or_(_I.case_title.ilike(pattern, escape="\\"), _I.suite_name.ilike(pattern, escape="\\")))
    if state is not None:
        query = query.where(_state() == state)
    total = int(await db.scalar(select(func.count()).select_from(query.order_by(None).subquery())) or 0)
    rows = (await db.execute(query.offset((page - 1) * size).limit(size))).all()
    return {"items": [_item(row) for row in rows], "total": total, "page": page, "size": size,
            "pages": -(-total // size)}


async def all_items(db: AsyncSession, baseline: TestBaseline) -> list[dict[str, Any]]:
    """Every case of the baseline, for its export (at most ``MAX_ITEMS``)."""
    return [_item(row) for row in (await db.execute(_items(baseline.id))).all()]


async def compare_baselines(
    db: AsyncSession, before: TestBaseline, after: TestBaseline, *, page: int, size: int,
    change: Optional[str] = None,
) -> dict[str, Any]:
    """What happened from ``before`` to ``after``: cases added, removed and at another version.

    The counts cover everything. The page lists the differences, or with
    ``change`` one kind of them; unchanged cases are listed only when asked for.
    """
    if before.project_id != after.project_id:
        raise HTTPException(status_code=422, detail=vocab.COMPARE_OTHER_PROJECT)
    if before.id == after.id:
        raise HTTPException(status_code=422, detail=vocab.COMPARE_SAME)
    if change is not None and change not in vocab.COMPARE_CHANGES:
        raise HTTPException(status_code=422, detail=vocab.CHANGE_INVALID)
    old = select(_I.test_case_id, _I.case_version, _I.case_title, _I.suite_name).where(
        _I.baseline_id == before.id).subquery()
    new = select(_I.test_case_id, _I.case_version, _I.case_title, _I.suite_name).where(
        _I.baseline_id == after.id).subquery()
    kind = case(
        (old.c.test_case_id.is_(None), literal(vocab.ADDED)),
        (new.c.test_case_id.is_(None), literal(vocab.REMOVED)),
        (old.c.case_version != new.c.case_version, literal(vocab.CHANGED)),
        else_=literal(vocab.UNCHANGED),
    )
    pairs = (
        select(
            func.coalesce(new.c.test_case_id, old.c.test_case_id).label("test_case_id"),
            func.coalesce(new.c.case_title, old.c.case_title).label("case_title"),
            func.coalesce(new.c.suite_name, old.c.suite_name).label("suite_name"),
            old.c.case_version.label("from_version"), new.c.case_version.label("to_version"),
            kind.label("change"),
        )
        .select_from(old.outerjoin(new, old.c.test_case_id == new.c.test_case_id, full=True))
        .subquery()
    )
    counts = {name: 0 for name in vocab.COMPARE_CHANGES}
    for name, count in (
        await db.execute(select(pairs.c.change, func.count()).group_by(pairs.c.change))
    ).all():
        counts[name] = int(count)
    wanted = [change] if change is not None else [vocab.ADDED, vocab.REMOVED, vocab.CHANGED]
    total = sum(counts[name] for name in wanted)
    rows = (
        await db.execute(
            select(pairs).where(pairs.c.change.in_(wanted))
            .order_by(func.lower(pairs.c.case_title), pairs.c.test_case_id)
            .offset((page - 1) * size).limit(size)
        )
    ).all()
    return {
        "from_id": before.id, "from_name": before.name, "to_id": after.id, "to_name": after.name,
        "counts": counts,
        "items": [
            {
                "test_case_id": row.test_case_id, "case_title": row.case_title, "suite_name": row.suite_name,
                "from_version": row.from_version, "to_version": row.to_version, "change": row.change,
            }
            for row in rows
        ],
        "total": total, "page": page, "size": size, "pages": -(-total // size),
    }
