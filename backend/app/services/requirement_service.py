"""Requirement records: one per requirement key of a project (TM-7 R1), and the backfill that makes them (TM-9 B4).

A record is made in one of two ways. A QA lead adds it, with a title, a
description and a link. Or a test case links a key that has none: then it
exists with ``source`` ``test_case`` for as long as a case links it, and goes
with its last link, so a mistyped key leaves nothing behind. Changing it, or
adding the same key by hand, makes it a record that stays.

Stages only; the route commits. A record made or removed by a link has no audit
row of its own: the link's row names the key, the title and the person.
"""
from __future__ import annotations

import uuid
from typing import Any, Optional
from urllib.parse import urlsplit

from fastapi import HTTPException
from sqlalchemy import exists, func, or_, select, update
from sqlalchemy.dialects.postgresql import aggregate_order_by, insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.test_library_vocab import REQUIREMENT_KEY_CONTROL_RE, REQUIREMENT_TITLE_MAX, normalize_requirement_key
from app.models.postgres import Requirement, TestCaseRequirementLink, User
from app.services import requirement_vocab as vocab
from app.services.test_management_audit_service import audit_event

_R = Requirement
_L = TestCaseRequirementLink
BACKFILL = "requirements"
BACKFILL_BATCH = 500


# ── reading ──────────────────────────────────────────────────────────────────


def requirement_facts(row: Requirement, *, created_by_name: Optional[str] = None) -> dict[str, Any]:
    """A ``RequirementRead`` body."""
    return {
        "id": row.id, "project_id": row.project_id, "key": row.key, "normalized_key": row.key_norm,
        "title": row.title, "description": row.description, "status": row.status, "source": row.source,
        "external_url": row.external_url, "tracker": tracker_facts(row), "created_by_name": created_by_name,
        "created_at": row.created_at, "updated_at": row.updated_at,
    }


def tracker_facts(row: Any) -> Optional[dict[str, Any]]:
    """What the last look-up answered; None when the key was never looked up."""
    if row.tracker is None or row.tracker_checked_at is None:
        return None
    return {
        "tracker": row.tracker, "title": row.tracker_title, "status": row.tracker_status, "url": row.tracker_url,
        "checked_at": row.tracker_checked_at, "error": row.tracker_error,
    }


def shown_title(row: Any) -> Optional[str]:
    """The title someone gave the record, else the tracker's."""
    title: Optional[str] = row.title or row.tracker_title
    return title


def _rows(result: Any) -> int:
    """How many rows a statement wrote (``Result`` does not declare ``rowcount``, a write's result has it)."""
    return max(int(getattr(result, "rowcount", 0) or 0), 0)


async def creator_name(db: AsyncSession, row: Requirement) -> Optional[str]:
    if row.created_by_id is None:
        return None
    found = (
        await db.execute(select(User.full_name, User.username).where(User.id == row.created_by_id))
    ).first()
    return ((found.full_name or "").strip() or found.username) if found else None


async def find(db: AsyncSession, project_id: uuid.UUID, normalized: str) -> Optional[Requirement]:
    statement = select(_R).where(_R.project_id == project_id, _R.key_norm == normalized)
    return (await db.execute(statement)).scalar_one_or_none()


async def listed(
    db: AsyncSession, project_id: uuid.UUID, *, status: Optional[str] = None, q: Optional[str] = None,
    page: int = 1, size: int = 25,
) -> dict[str, Any]:
    """A ``RequirementListResponse`` body: the project's records, retired ones too, by key."""
    if status is not None and status not in vocab.STATUSES:
        raise HTTPException(status_code=422, detail=vocab.STATUS_INVALID)
    wanted = [_R.project_id == project_id]
    if status is not None:
        wanted.append(_R.status == status)
    needle = (q or "").strip()
    if needle:
        words = func.lower(func.coalesce(_R.title, _R.tracker_title, ""))
        found = words.contains(needle.lower(), autoescape=True)
        key = normalize_requirement_key(needle)
        wanted.append(or_(found, _R.key_norm.contains(key, autoescape=True)) if key else found)
    total = int(await db.scalar(select(func.count()).select_from(_R).where(*wanted)) or 0)
    rows = (await db.execute(
        select(_R).where(*wanted).order_by(_R.key_norm, _R.id).offset((page - 1) * size).limit(size)
    )).scalars().all()
    # Every link counts here, a retired test case's too: it is what a deletion is refused for.
    links: dict[str, int] = {}
    if rows:
        counted = await db.execute(
            select(_L.requirement_key_norm, func.count(func.distinct(_L.test_case_id))).where(
                _L.project_id == project_id, _L.requirement_key_norm.in_([row.key_norm for row in rows]),
            ).group_by(_L.requirement_key_norm)
        )
        links = {key: int(count) for key, count in counted.all()}
    return {
        "items": [
            {
                "id": row.id, "key": row.key, "normalized_key": row.key_norm, "title": shown_title(row), "status": row.status,
                "external_url": row.external_url, "linked_cases": links.get(row.key_norm, 0), "updated_at": row.updated_at,
            }
            for row in rows
        ],
        "total": total, "page": page, "size": size, "pages": max(1, -(-total // size)),
    }


async def retired_facts(db: AsyncSession, project_id: uuid.UUID) -> dict[str, dict]:
    """The retired requirements by key, with the title and address they are shown with: the matrix leaves them out."""
    statement = select(
        _R.key_norm, _R.title, _R.external_url, _R.tracker, _R.tracker_title, _R.tracker_status, _R.tracker_url,
        _R.tracker_checked_at, _R.tracker_error,
    ).where(_R.project_id == project_id, _R.status == vocab.RETIRED)
    return {
        row.key_norm: {"title": shown_title(row), "external_url": row.external_url, "tracker": tracker_facts(row)}
        for row in (await db.execute(statement)).all()
    }


# ── words ────────────────────────────────────────────────────────────────────


def clean_title(raw: Optional[str]) -> Optional[str]:
    text = REQUIREMENT_KEY_CONTROL_RE.sub(" ", raw or "").strip()
    return text[:REQUIREMENT_TITLE_MAX] or None


def clean_url(raw: Optional[str]) -> Optional[str]:
    """An http(s) address, or None for an empty one; 422 for anything else (``javascript:`` too)."""
    text = (raw or "").strip()
    if not text:
        return None
    try:
        parts = urlsplit(text)
        usable = parts.scheme.lower() in ("http", "https") and bool(parts.hostname) and not parts.password
    except ValueError:
        usable = False
    if not usable or len(text) > vocab.URL_MAX or any(ch.isspace() or ord(ch) < 32 for ch in text):
        raise HTTPException(status_code=422, detail=vocab.URL_INVALID)
    return text


# ── records a link makes ─────────────────────────────────────────────────────


def _insert(**values: Any) -> Any:
    return insert(_R).values(id=uuid.uuid4(), **values).on_conflict_do_nothing(index_elements=["project_id", "key_norm"])


async def _point_links(db: AsyncSession, row: Requirement) -> None:
    """The links of this key that point to no record (written before records existed) point to this one."""
    await db.execute(
        update(_L).where(
            _L.project_id == row.project_id, _L.requirement_key_norm == row.key_norm, _L.requirement_id.is_(None),
        ).values(requirement_id=row.id).execution_options(synchronize_session=False)
    )


async def ensure_for_link(
    db: AsyncSession, project_id: uuid.UUID, *, key: str, normalized: str, title: Optional[str],
    actor_id: Optional[uuid.UUID],
) -> Requirement:
    """The record a new link points to, made when there is none; 409 for a retired one.

    The row is held FOR KEY SHARE until the commit, so removing the last other
    link at the same moment waits and then sees this one.
    """
    held = select(_R).where(_R.project_id == project_id, _R.key_norm == normalized).with_for_update(
        read=True, key_share=True,
    )
    row: Optional[Requirement] = None
    for _attempt in range(3):       # it can be removed between the two statements: make it again
        made = await db.execute(_insert(
            project_id=project_id, key=key, key_norm=normalized, title=title, source=vocab.FROM_CASE,
            created_by_id=actor_id,
        ))
        row = (await db.execute(held)).scalar_one_or_none()
        if row is not None:
            if _rows(made):
                await _point_links(db, row)
            break
    if row is None:
        raise HTTPException(status_code=409, detail=vocab.NOT_FOUND)
    if row.status == vocab.RETIRED:
        raise HTTPException(status_code=409, detail=vocab.RETIRED_KEY.format(key=row.key))
    if title and row.title is None and row.source == vocab.FROM_CASE:
        row.title = title
        await db.flush()
    return row


async def drop_unused(db: AsyncSession, project_id: uuid.UUID, normalized: str) -> None:
    """After a link was removed: the record goes too when only links kept it and none is left."""
    row = (
        await db.execute(
            select(_R).where(_R.project_id == project_id, _R.key_norm == normalized, _R.source == vocab.FROM_CASE)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if row is None:
        return
    linked = exists().where(_L.project_id == project_id, _L.requirement_key_norm == normalized)
    if not (await db.execute(select(linked))).scalar():
        await db.delete(row)
        await db.flush()


# ── records people keep ──────────────────────────────────────────────────────

_FIELDS = ("title", "description", "external_url", "status")


def _values(row: Requirement) -> dict[str, Any]:
    return {field: getattr(row, field) for field in _FIELDS}


async def create(db: AsyncSession, project_id: uuid.UUID, actor: User, payload: Any) -> Requirement:
    """Add a requirement; 409 when the project has one with this key.

    A record that only a test case's link made is taken over instead: to the
    person adding it, it was a key on a case and not a requirement yet.
    """
    from app.services.requirement_traceability_service import known_sources, validated_key  # noqa: PLC0415

    key, normalized = validated_key(payload.key)
    facts = {
        "title": clean_title(payload.title), "description": (payload.description or "").strip() or None,
        "external_url": clean_url(payload.external_url),
    }
    seen_in = await known_sources(db, project_id, normalized)
    source = next((one for one in (vocab.FROM_KNOWLEDGE, vocab.FROM_BATCH) if one in seen_in), vocab.MANUAL)
    made = await db.execute(_insert(
        project_id=project_id, key=key, key_norm=normalized, source=source, created_by_id=actor.id, **facts,
    ))
    row = (
        await db.execute(
            select(_R).where(_R.project_id == project_id, _R.key_norm == normalized).with_for_update()
        )
    ).scalar_one_or_none()
    if row is None or (not _rows(made) and row.source != vocab.FROM_CASE):
        raise HTTPException(status_code=409, detail=vocab.EXISTS.format(key=row.key if row else key))
    if not _rows(made):
        row.source = source
        for field, value in facts.items():
            if value is not None:
                setattr(row, field, value)
        await db.flush()
    await _point_links(db, row)
    await audit_event(
        db, "requirement", row.id, project_id, "created", actor,
        new_values={"key": row.key, "source": row.source, **_values(row)}, details=f"Requirement {row.key} added",
    )
    await db.refresh(row)
    return row


async def change(db: AsyncSession, row: Requirement, changes: dict[str, Any], actor: User) -> Requirement:
    """Change the title, description, link or status. The key stays: it is what the links name."""
    if not changes:
        raise HTTPException(status_code=422, detail=vocab.NOTHING_TO_CHANGE)
    wanted: dict[str, Any] = {}
    if "title" in changes:
        wanted["title"] = clean_title(changes["title"])
    if "description" in changes:
        wanted["description"] = (changes["description"] or "").strip() or None
    if "external_url" in changes:
        wanted["external_url"] = clean_url(changes["external_url"])
    if "status" in changes:
        if changes["status"] not in vocab.STATUSES:
            raise HTTPException(status_code=422, detail=vocab.STATUS_INVALID)
        wanted["status"] = changes["status"]
    locked = select(_R).where(_R.id == row.id).with_for_update().execution_options(populate_existing=True)
    current = (await db.execute(locked)).scalar_one_or_none()
    if current is None:
        raise HTTPException(status_code=404, detail=vocab.NOT_FOUND)
    before = _values(current)
    changed = [field for field, value in wanted.items() if before[field] != value]
    if not changed:
        return current
    for field in changed:
        setattr(current, field, wanted[field])
    if current.source == vocab.FROM_CASE:
        current.source = vocab.MANUAL
    await db.flush()
    status_only, retired = changed == ["status"], wanted.get("status") == vocab.RETIRED
    what = f"Requirement {current.key} {'retired' if retired else 'restored'}" if status_only else (
        f"Requirement {current.key}: {', '.join(field.replace('external_url', 'link') for field in changed)} changed"
    )
    await audit_event(
        db, "requirement", current.id, current.project_id,
        "updated" if not status_only else "retired" if retired else "restored", actor,
        old_values={field: before[field] for field in changed},
        new_values={field: wanted[field] for field in changed}, details=what,
    )
    await db.refresh(current)
    return current


async def remove(db: AsyncSession, row: Requirement, actor: User) -> None:
    """Delete a requirement no test case links; 409 with the count otherwise."""
    current = (await db.execute(select(_R).where(_R.id == row.id).with_for_update())).scalar_one_or_none()
    if current is None:
        raise HTTPException(status_code=404, detail=vocab.NOT_FOUND)
    linked = select(func.count()).select_from(_L).where(
        _L.project_id == current.project_id, _L.requirement_key_norm == current.key_norm,
    )
    count = int((await db.execute(linked)).scalar() or 0)
    if count:
        raise HTTPException(
            status_code=409, detail=vocab.STILL_LINKED.format(count=vocab.cases_text(count), key=current.key),
        )
    await audit_event(
        db, "requirement", current.id, current.project_id, "deleted", actor,
        old_values={"key": current.key, "source": current.source, **_values(current)},
        details=f"Requirement {current.key} deleted",
    )
    await db.delete(current)
    await db.flush()


# ── the backfill (TM-9 B4) ───────────────────────────────────────────────────


async def links_without_record(db: AsyncSession) -> dict[str, int]:
    """How many links there are, and how many point to no record yet."""
    total, waiting = (
        await db.execute(select(func.count(), func.count().filter(_L.requirement_id.is_(None))).select_from(_L))
    ).one()
    return {"links": int(total), "without_record": int(waiting)}


async def backfill_batch(db: AsyncSession, *, batch_size: int = BACKFILL_BATCH) -> dict[str, int]:
    """Point up to ``batch_size`` links to their records, making the records that are missing.

    A record takes the key as the project's oldest link of it wrote it, and the
    first title any of them has. Links a request is changing at that moment are
    left for the next batch. Safe to run twice: a link with a record is never
    selected, and a record that exists is never changed.
    """
    waiting = (
        await db.execute(
            select(_L.id, _L.project_id, _L.requirement_key_norm).where(_L.requirement_id.is_(None))
            .order_by(_L.id).limit(batch_size).with_for_update(skip_locked=True)
        )
    ).all()
    made = 0
    projects: dict[uuid.UUID, set[str]] = {}
    for row in waiting:
        projects.setdefault(row.project_id, set()).add(row.requirement_key_norm)
    ids = [row.id for row in waiting]
    for project_id, keys in sorted(projects.items(), key=lambda one: str(one[0])):
        oldest = (_L.created_at.asc(), _L.id.asc())
        first = select(
            _L.requirement_key_norm.label("norm"),
            func.array_agg(aggregate_order_by(_L.requirement_key, *oldest))[1].label("key"),
            func.array_agg(aggregate_order_by(_L.requirement_title, *oldest))
            .filter(_L.requirement_title.isnot(None))[1].label("title"),
            func.array_agg(aggregate_order_by(_L.created_by_id, *oldest))[1].label("created_by_id"),
            func.min(_L.created_at).label("created_at"),
        ).where(_L.project_id == project_id, _L.requirement_key_norm.in_(keys)).group_by(_L.requirement_key_norm)
        found = (await db.execute(first)).all()
        # In key order, so two tasks never wait for each other in a circle.
        records = [
            {
                "id": uuid.uuid4(), "project_id": project_id, "key": row.key, "key_norm": row.norm,
                "title": row.title, "source": vocab.FROM_CASE, "created_by_id": row.created_by_id,
                "created_at": row.created_at,
            }
            for row in sorted(found, key=lambda one: one.norm)
        ]
        done = await db.execute(
            insert(_R).values(records).on_conflict_do_nothing(index_elements=["project_id", "key_norm"])
        )
        made += _rows(done)
        await db.execute(
            update(_L).where(_L.id.in_(ids), _L.project_id == project_id, _R.project_id == project_id,
                             _R.key_norm == _L.requirement_key_norm)
            .values(requirement_id=_R.id).execution_options(synchronize_session=False)
        )
    return {"links": len(ids), "requirements": made}
