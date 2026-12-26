"""
Release lifecycle service — CRUD for releases, phases, and test-run links.

Transaction model (item #2: one commit per request):
  * Commands stage changes via ``db.add`` / ``db.delete`` / mutation and
    call ``db.flush()`` only when they need a generated ID before
    continuing. They never call ``db.commit()``.
  * The ``releases`` router owns ``db.commit()`` — one commit per request.
  * Read commands (``list_releases``, ``get_release_details``) are pure
    queries and never touch the transaction.
"""
from __future__ import annotations

import copy
import uuid
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from typing import Optional

import structlog
from fastapi import HTTPException
from sqlalchemy import case, func, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.release_planning import (
    NO_SHIFT_ANCHOR,
    PHASE_NAME_REPEATED,
    PHASE_TYPE_SENTENCE,
    PHASE_TYPES,
    PHASE_WINDOW_SENTENCE,
    SOURCE_HAS_NO_PHASES,
    TARGET_HAS_PHASES,
)
from app.models.schemas import ReleasePhaseBulkItem
from app.models.postgres import (
    LinkSource,
    AccessAuditLog,
    Project,
    Release,
    ReleaseGateDecision,
    ReleaseOutcome,
    ReleasePhase,
    ReleaseTestRunLink,
    TestRun,
)
from app.models.serializers import serialize_model  # noqa: F401
from app.services import release_gate_service, release_lifecycle_service
from app.services import release_owner_service
from app.services.activity.service import ActorRef, record as record_activity
from app.services.release_linker import sync_primary_release
from app.services.release_sort_key import compute_sort_key

logger = structlog.get_logger(__name__)


def uuid_or_404(raw: str, detail: str) -> uuid.UUID:
    """``raw`` as a UUID. An id that is not one names nothing: the 404 of an unknown id."""
    try:
        return uuid.UUID(raw)
    except ValueError:
        raise HTTPException(status_code=404, detail=detail) from None


async def get_release_or_404(db: AsyncSession, release_id: str) -> Release:
    release = (
        await db.execute(select(Release).where(Release.id == uuid.UUID(release_id)))
    ).scalar_one_or_none()
    if not release:
        raise HTTPException(status_code=404, detail="Release not found")
    return release


async def get_phase_or_404(db: AsyncSession, release_id: str, phase_id: str) -> ReleasePhase:
    not_found = "Phase not found"
    phase = (
        await db.execute(
            select(ReleasePhase).where(
                ReleasePhase.id == uuid_or_404(phase_id, not_found),
                ReleasePhase.release_id == uuid_or_404(release_id, not_found),
            )
        )
    ).scalar_one_or_none()
    if not phase:
        raise HTTPException(status_code=404, detail=not_found)
    return phase


async def list_releases(
    db: AsyncSession,
    project_id: Optional[str],
    status: Optional[str] = None,
    accessible_project_ids: Optional[set] = None,
) -> dict:
    stmt = (
        select(Release)
        .options(selectinload(Release.phases))
        .order_by(Release.created_at.desc())
    )
    # Soft-deleted projects are excluded unconditionally; the pin below is
    # added on top. Without this the unscoped list returned every release ever
    # created — measured live, **36 of 38 rows belonged to 36 deleted
    # projects**, so the Releases page was almost entirely entries the user
    # cannot open, filter by, or navigate to.
    #
    # Seventh surface in this family (#535 runs, #538 dashboard, #539
    # analytics, #541 ROI, #547 trends, #549 defect KPI). Found by sweeping for
    # the *class* — a project filter conditional on ``project_id`` — rather
    # than waiting for the next one to be reported.
    stmt = stmt.where(
        Release.project_id.in_(select(Project.id).where(Project.is_active.is_(True)))
    )
    if project_id:
        stmt = stmt.where(Release.project_id == uuid.UUID(project_id))
    if accessible_project_ids is not None:
        # Tenant isolation (defence-in-depth): confine non-admin callers to
        # their memberships even when an explicit project_id is supplied, so a
        # provided project_id can't bypass scoping at the service layer if a
        # future caller forgets the router check. ``None`` = admin (no filter).
        stmt = stmt.where(Release.project_id.in_(list(accessible_project_ids)))
    if status:
        stmt = stmt.where(Release.status == status)
    rows = (await db.execute(stmt)).scalars().all()

    # Build project_name lookup when returning all-projects (no project filter)
    project_name_map: dict[str, str] = {}
    if not project_id and rows:
        project_ids = list({str(r.project_id) for r in rows})
        proj_result = await db.execute(
            select(Project).where(Project.id.in_([uuid.UUID(pid) for pid in project_ids]))
        )
        project_name_map = {str(p.id): p.name for p in proj_result.scalars().all()}

    items = []
    for release in rows:
        item = serialize_model(release)
        item["phases"] = [serialize_model(phase) for phase in release.phases]
        item["test_run_count"] = 0
        item["project_name"] = project_name_map.get(item["project_id"])
        # REL-01 / REL-02. Present on every item, filled by the batch below:
        # ``None`` means "never evaluated" / "No owner", never a default.
        item["gate"] = None
        item["owner"] = None
        items.append(item)

    if items:
        ids = [release.id for release in rows]
        count_query = text(
            """
            SELECT release_id::text, COUNT(*) AS cnt
            FROM release_test_run_links
            WHERE release_id = ANY(:ids)
            GROUP BY release_id
            """
        )
        count_rows = (await db.execute(count_query, {"ids": ids})).fetchall()
        count_map = {row[0]: row[1] for row in count_rows}

        # REL-01: the CURRENT recorded release-level verdict of every release
        # on the page, in a constant number of statements however many cards
        # there are (the list polls every 30 s). Read from the stored snapshot,
        # never recomputed: a card shows what was decided, not what today's
        # runs would say. A release with no decision is absent -> ``None``.
        gates = await release_gate_service.current_gate_summaries(db, ids)
        # REL-02: ONE statement for every owner on the page.
        owners = await release_owner_service.owners_by_id(
            db, [getattr(release, "owner_user_id", None) for release in rows]
        )
        for release, item in zip(rows, items):
            item["test_run_count"] = count_map.get(item["id"], 0)
            item["gate"] = gates.get(item["id"])
            owner_id = getattr(release, "owner_user_id", None)
            item["owner"] = owners.get(owner_id) if owner_id is not None else None

    return {"items": items, "total": len(items)}


def _check_cutoff_window(start, end) -> None:
    """A window that ends before it starts matches no run at all.

    Rung 4 selects the OPEN release whose cutoff window contains the run's
    execution time and tie-breaks on narrowness, so an inverted window is not
    merely odd — it silently removes the release from that rung while still
    looking configured on the release page.
    """
    if start and end and end < start:
        raise HTTPException(
            status_code=400,
            detail="cutoff_end_at is before cutoff_start_at — that window matches no run.",
        )


async def resolve_baseline(
    db: AsyncSession,
    project_id: uuid.UUID,
    supplied: Optional[str],
    *,
    sort_key: Optional[str],
    self_id: Optional[uuid.UUID] = None,
) -> Optional[uuid.UUID]:
    """The release this one is compared against.

    The model has documented this column as "defaults to the previous sort_key
    but is overridable" since migration 0151, and nothing implemented either
    half: no request could set it and nothing derived it, so
    ``compare_to_baseline`` answered ``comparable: false, "this release has no
    baseline"`` on every release ever created. A stated default that no code
    applies is worse than no default, because the docstring is what the next
    reader trusts.

    A SUPPLIED id is validated against this project rather than trusted.
    Releases belong to exactly one project, and a baseline from another one
    would silently compare a release against a different team's numbers —
    nothing at the database level prevents it, and a comparison is exactly the
    wrong place to find out.

    Returns None when there is no predecessor. The first release of a project
    genuinely has none, and saying so is more useful than a zero delta that
    implies one.
    """
    if supplied:
        try:
            wanted = uuid.UUID(supplied)
        except (ValueError, TypeError) as exc:
            raise HTTPException(
                status_code=400, detail="baseline_release_id is not a valid id"
            ) from exc
        found = (
            await db.execute(
                select(Release).where(
                    Release.id == wanted, Release.project_id == project_id
                )
            )
        ).scalar_one_or_none()
        if found is None:
            raise HTTPException(
                status_code=400,
                detail="baseline_release_id names a release in a different project",
            )
        if self_id is not None and found.id == self_id:
            # A release compared against itself reports a zero delta on every
            # metric, which reads as "nothing changed" rather than as the
            # nonsense it is.
            raise HTTPException(
                status_code=400,
                detail="A release cannot be its own baseline.",
            )
        return found.id

    if not sort_key:
        # Nothing to be "previous" to: sort_key encodes the version, and a
        # release with neither version nor a parseable name has no position in
        # the order to look backwards from.
        return None

    previous = (
        await db.execute(
            select(Release)
            .where(
                Release.project_id == project_id,
                Release.sort_key.isnot(None),
                Release.sort_key < sort_key,
            )
            .order_by(Release.sort_key.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    return previous.id if previous is not None else None


async def create_release(db: AsyncSession, body, *, actor=None) -> Release:
    """Stage a new release (and its initial phases). Handler commits + serializes.

    ``actor`` is the caller (the router passes ``current_user``). It is written
    to ``created_by_id`` -- a column every creation path left empty, so "who
    made this release" had no answer -- and it is the default owner when it is
    an interactive human (REL-02, ``release_owner_service.default_owner_for``).
    """
    # Project-existence guard. Without it, a stale ``activeProjectId`` on
    # the FE (or a hand-rolled API call against a deleted project) hits
    # the asyncpg ForeignKeyViolationError as an opaque 500. The 404 here
    # is the same shape ``test_management_service.create_managed_test_case``
    # uses so the FE error-toast pipeline can format it identically.
    project_uuid = uuid.UUID(body.project_id)
    project = await db.get(Project, project_uuid)
    if project is None:
        raise HTTPException(
            status_code=404,
            detail=f"Project {body.project_id} not found — refresh the page or pick a different project.",
        )
    logger.info("creating_release", project_id=body.project_id, name=body.name)
    _check_cutoff_window(
        getattr(body, "cutoff_start_at", None), getattr(body, "cutoff_end_at", None)
    )
    owner_user_id = await _owner_for_create(db, project_uuid, body, actor)
    sort_key = compute_sort_key(body.version, body.name)
    release = Release(
        project_id=project_uuid,
        name=body.name,
        # REL-02. The creator is recorded whoever they are (a CI key included);
        # the OWNER is a person, so it is only defaulted for one.
        created_by_id=getattr(actor, "id", None),
        owner_user_id=owner_user_id,
        version=body.version,
        description=body.description,
        status=body.status,
        planned_date=body.planned_date,
        # Computed on write so ordering is an index scan rather than a Python
        # sort over every release in the project (migration 0151).
        sort_key=sort_key,
        # S1 identity. These shipped with migration 0151 and had no writer:
        # the cutoff window is the attribution ladder's rung-4 input, so that
        # rung could never fire on any deployment.
        release_type=getattr(body, "release_type", None),
        target_environment=getattr(body, "target_environment", None),
        cutoff_start_at=getattr(body, "cutoff_start_at", None),
        cutoff_end_at=getattr(body, "cutoff_end_at", None),
        baseline_release_id=await resolve_baseline(
            db,
            project_uuid,
            getattr(body, "baseline_release_id", None),
            sort_key=sort_key,
        ),
    )
    db.add(release)
    await db.flush()  # need release.id for child phases

    for idx, phase_in in enumerate(body.phases):
        db.add(
            ReleasePhase(
                release_id=release.id,
                name=phase_in.name,
                phase_type=phase_in.phase_type,
                status=phase_in.status,
                description=phase_in.description,
                order_index=phase_in.order_index if phase_in.order_index else idx,
                planned_start=phase_in.planned_start,
                planned_end=phase_in.planned_end,
                exit_criteria=phase_in.exit_criteria,
                notes=phase_in.notes,
            )
        )

    # Take over as the active release only when the incumbent is an
    # auto-created placeholder (migration 0150). That covers onboarding — the
    # project has an ``Unreleased`` row, a user creates "2.4.0" and reasonably
    # expects runs to land there — without ever displacing a release somebody
    # deliberately activated. Pre-planning 2.6.0 while shipping 2.5.0 must not
    # hijack attribution.
    # A release created directly in a terminal status must never take the
    # active flag: nothing would ever rotate it out, because rotation only
    # fires on a transition INTO a terminal status and it is already there.
    # The project would be permanently attributing new runs to something
    # already shipped.
    if (
        body.status not in release_lifecycle_service.TERMINAL_STATUSES
        and await release_lifecycle_service.should_activate_on_create(db, project_uuid)
    ):
        await release_lifecycle_service.activate_release(
            db, release, reason="explicit_create_over_auto_named"
        )
    return release


def _fields_set(body) -> set:
    """``model_fields_set`` of a request body, tolerating plain test doubles."""
    return set(getattr(body, "model_fields_set", None) or ())


async def _owner_for_create(db: AsyncSession, project_id: uuid.UUID, body, actor):
    """The owner a new release starts with (REL-02).

    * a non-empty ``owner_user_id`` is validated against the project (a body id
      is ownership-checked like a path id: 422 ``OWNER_INELIGIBLE``);
    * an explicit ``null`` / ``""`` is the caller choosing "No owner";
    * an absent field defaults to the creating human (never a key or robot).
    """
    supplied = getattr(body, "owner_user_id", None)
    if supplied not in (None, ""):
        return await release_owner_service.validate_owner(db, project_id, supplied)
    if "owner_user_id" in _fields_set(body):
        return None
    return release_owner_service.default_owner_for(actor)


async def serialize_created_release(db: AsyncSession, release: Release) -> dict:
    """Serialize a freshly-committed release into the response shape."""
    stmt = select(Release).where(Release.id == release.id).options(selectinload(Release.phases))
    release = (await db.execute(stmt)).scalar_one()
    data = serialize_model(release)
    data["phases"] = [serialize_model(phase) for phase in release.phases]
    # REL-01: a release created a moment ago has no recorded verdict, so no
    # query is spent proving it. REL-02: the owner the create resolved.
    data["gate"] = None
    data["owner"] = await release_owner_service.owner_for(
        db, getattr(release, "owner_user_id", None)
    )
    outcomes = (
        await db.execute(
            select(ReleaseOutcome)
            .where(
                ReleaseOutcome.release_id == release.id,
                ReleaseOutcome.project_id == release.project_id,
            )
            .order_by(ReleaseOutcome.marked_at.desc(), ReleaseOutcome.id.desc())
            .limit(50)
        )
    ).scalars().all()
    data["outcomes"] = [serialize_model(outcome) for outcome in outcomes]
    return data


async def get_release_details(db: AsyncSession, release_id: str) -> dict:
    logger.debug("fetching_release_details", release_id=release_id)
    stmt = (
        select(Release)
        .where(Release.id == uuid.UUID(release_id))
        .options(selectinload(Release.phases), selectinload(Release.test_run_links))
    )
    release = (await db.execute(stmt)).scalar_one_or_none()
    if not release:
        raise HTTPException(status_code=404, detail="Release not found")

    data = serialize_model(release)
    data["phases"] = [serialize_model(phase) for phase in release.phases]
    outcomes = (
        await db.execute(
            select(ReleaseOutcome)
            .where(
                ReleaseOutcome.release_id == release.id,
                ReleaseOutcome.project_id == release.project_id,
            )
            .order_by(ReleaseOutcome.marked_at.desc(), ReleaseOutcome.id.desc())
            .limit(50)
        )
    ).scalars().all()
    data["outcomes"] = [serialize_model(outcome) for outcome in outcomes]

    if release.test_run_links:
        # ``tr.project_id = :proj_id`` is not redundant with the release
        # filter. Nothing at the database level stops a link joining a run and
        # a release in different projects — the service layer rejects new ones
        # and 0151 reports existing ones, but historical rows can violate it.
        # Without this predicate a single bad link would surface another
        # tenant's run in this release's detail view, and from there in the
        # signed compliance pack.
        runs_query = text(
            """
            SELECT
                tr.id::text, tr.build_number, tr.status,
                tr.total_tests, tr.passed_tests, tr.failed_tests,
                tr.broken_tests, tr.skipped_tests, tr.pass_rate,
                tr.created_at,
                tr.primary_suite_name, tr.suite_names,
                rtr.phase_id::text AS phase_id
            FROM test_runs tr
            JOIN release_test_run_links rtr ON rtr.test_run_id = tr.id
            WHERE rtr.release_id = :rel_id
              AND tr.project_id = :proj_id
            ORDER BY tr.created_at DESC
            """
        )
        runs_rows = (
            await db.execute(
                runs_query, {"rel_id": release_id, "proj_id": release.project_id}
            )
        ).fetchall()
        data["linked_runs"] = [dict(row._mapping) for row in runs_rows]
    else:
        data["linked_runs"] = []

    agg_query = text(
        """
        SELECT
            COUNT(tr.id) AS total_runs,
            SUM(tr.total_tests) AS total_tests,
            SUM(tr.passed_tests) AS total_passed,
            -- A failure is FAILED *or* BROKEN. This summed failed_tests
            -- alone, so a release's headline "Failed" count excluded every
            -- infrastructure error while avg_pass_rate -- an average of
            -- per-run pass_rate, which DOES treat BROKEN as a non-pass --
            -- sat beside it counting them. Measured on a ground-truth
            -- release of 3 runs: total_failed read 9 against a truth of 12,
            -- and total(30) - passed(15) - failed(9) left 6 unaccounted for
            -- where only 3 tests were skipped.
            SUM(tr.failed_tests) + SUM(tr.broken_tests) AS total_failed,
            ROUND(AVG(tr.pass_rate)::numeric, 1) AS avg_pass_rate
        FROM test_runs tr
        JOIN release_test_run_links rtr ON rtr.test_run_id = tr.id
        WHERE rtr.release_id = :rel_id
          AND tr.project_id = :proj_id
        """
    )
    agg = (
        await db.execute(
            agg_query, {"rel_id": release_id, "proj_id": release.project_id}
        )
    ).one()
    metrics = dict(agg._mapping)
    for key, value in metrics.items():
        if hasattr(value, "__float__") and not isinstance(value, (int, float, bool)):
            metrics[key] = float(value)
    data["metrics"] = metrics

    # REL-01 / REL-02: the same embed the list carries, for one id. Last, so
    # the statements above keep their order. ``/releases/:id`` renders from this
    # payload alone, so it must carry the verdict and the owner itself.
    gates = await release_gate_service.current_gate_summaries(db, [release.id])
    data["gate"] = gates.get(str(release.id))
    data["owner"] = await release_owner_service.owner_for(
        db, getattr(release, "owner_user_id", None)
    )
    return data


async def update_release(db: AsyncSession, release_id: str, body) -> Release:
    """Stage updates to a release. Handler commits; returns the mutated row."""
    release = await get_release_or_404(db, release_id)
    updates = body.model_dump(exclude_none=True)
    new_status = updates.get("status")

    # REL-02. The owner is not a blanket ``setattr``: ``exclude_none`` above can
    # never carry a ``null`` (so "clear the owner" would be unreachable), and the
    # value is a caller-supplied user id that must be scoped to this release's
    # project. Detected by ``model_fields_set``: sent at all, ``null`` / ``""``
    # clears, anything else is validated (422 ``OWNER_INELIGIBLE``) -- before
    # any field below is touched.
    updates.pop("owner_user_id", None)
    owner_sent = "owner_user_id" in _fields_set(body)
    new_owner = None
    if owner_sent:
        supplied_owner = getattr(body, "owner_user_id", None)
        if supplied_owner not in (None, ""):
            new_owner = await release_owner_service.validate_owner(
                db, release.project_id, supplied_owner
            )

    # If transitioning to "released", validate all phases are completed or skipped
    if new_status == "released" and release.status != "released":
        phases = (
            await db.execute(
                select(ReleasePhase).where(ReleasePhase.release_id == release.id)
            )
        ).scalars().all()

        if phases:
            incomplete = [
                p.name for p in phases
                if p.status not in ("completed", "skipped")
            ]
            if incomplete:
                raise HTTPException(
                    status_code=400,
                    detail=f"Cannot mark as released — {len(incomplete)} phase(s) not completed: {', '.join(incomplete[:5])}",
                )

        # Auto-set released_at if not explicitly provided
        if "released_at" not in updates or not updates["released_at"]:
            updates["released_at"] = datetime.now(timezone.utc)

    if "name" in updates and getattr(release, "source_system", None):
        # The external system owns the name. Both syncs write `existing.name`
        # from the milestone / fix-version title on every run, so accepting a
        # rename here stores an edit that vanishes at the next sync with no
        # error and no trace — the failure migration 0155's own docstring
        # predicted and nothing prevented.
        #
        # Narrowly the NAME, deliberately. Neither sync writes version, dates
        # or status, and status is TestLookup's by design, so refusing those
        # too would block edits nothing would ever overwrite.
        if (updates["name"] or "").strip() != (release.name or "").strip():
            raise HTTPException(
                status_code=409,
                detail=(
                    f"This release's name is managed by {release.source_system} "
                    "and would be overwritten by the next sync. Rename it there "
                    "instead."
                ),
            )

    if "baseline_release_id" in updates:
        # Resolved, not setattr'd: the field arrives as a STRING and the column
        # is a UUID, and it is a caller-supplied id like any other — so it is
        # scoped to this release's project and refused if it names the release
        # itself.
        updates["baseline_release_id"] = await resolve_baseline(
            db,
            release.project_id,
            updates["baseline_release_id"],
            sort_key=release.sort_key,
            self_id=release.id,
        )

    if "cutoff_start_at" in updates or "cutoff_end_at" in updates:
        # Only when this request touches the window. A stored window was
        # already validated when it was written, so re-checking it on every
        # unrelated edit adds nothing and forces every caller to carry the
        # fields — which is what broke two existing tests whose fake release
        # models only the columns they exercise.
        _check_cutoff_window(
            updates.get("cutoff_start_at", getattr(release, "cutoff_start_at", None)),
            updates.get("cutoff_end_at", getattr(release, "cutoff_end_at", None)),
        )

    for field, value in updates.items():
        setattr(release, field, value)
    if owner_sent:
        release.owner_user_id = new_owner

    # Renaming a release, or giving it a version for the first time, changes
    # where it sorts. Recompute unconditionally rather than guarding on which
    # fields changed — the guard is the part that rots.
    release.sort_key = compute_sort_key(release.version, release.name)

    # A release that just finished must not keep the active flag, or the next
    # unlabelled run lands in something already shipped. Hand it on rather than
    # blocking the transition: an invariant that makes shipping harder gets
    # routed around, and teams would simply leave releases ``in_progress``.
    if (
        new_status in release_lifecycle_service.TERMINAL_STATUSES
        and release.is_active
    ):
        await release_lifecycle_service.rotate_on_close(
            db, release, reason=new_status
        )
    return release


async def delete_release(db: AsyncSession, release_id: str) -> None:
    """Stage deletion of a release. Handler commits.

    Deleting the active release would leave the project with none, so the flag
    is handed to a successor first. This is the enforcement point the active
    invariant would otherwise lose to a plain DELETE.
    """
    release = await get_release_or_404(db, release_id)

    # A release that has been judged keeps its judgements.
    #
    # ``release_gate_decisions.release_id`` is ``ondelete=CASCADE``, so deleting
    # a release silently erases every GO / NO_GO ever recorded for it — from an
    # append-only table whose whole purpose is that history. The epic's rule was
    # "archive a decided release rather than delete it", and nothing enforced
    # the first half or offered the second.
    #
    # Refused HERE rather than by changing the FK to RESTRICT, which the audit
    # suggested: ``releases.project_id`` is itself CASCADE, so a RESTRICT here
    # would make any future project purge fail with an opaque IntegrityError at
    # a layer with no useful error to give. This is the same place the active-
    # release invariant is enforced, and it can explain itself.
    decided = (
        await db.execute(
            select(func.count(ReleaseGateDecision.id)).where(
                ReleaseGateDecision.release_id == release.id
            )
        )
    ).scalar() or 0
    if decided:
        raise HTTPException(
            status_code=409,
            detail=(
                f"This release has {decided} recorded gate decision(s). "
                "Deleting it would erase that history — set its status to "
                "'archived' instead."
            ),
        )

    outcomes = (
        await db.execute(
            select(func.count(ReleaseOutcome.id)).where(
                ReleaseOutcome.release_id == release.id
            )
        )
    ).scalar() or 0
    if outcomes:
        raise HTTPException(
            status_code=409,
            detail=(
                f"This release has {outcomes} recorded production outcome(s). "
                "Deleting it would erase incident or rollback history — set "
                "its status to 'archived' instead."
            ),
        )

    if release.is_active:
        await release_lifecycle_service.rotate_on_close(
            db, release, reason="deleted"
        )
        # Land the demotion before the row is marked deleted. SQLAlchemy drops
        # pending UPDATEs for deleted objects, so without this the successor's
        # promotion reaches Postgres while this row still holds the flag.
        await db.flush()

    # The release's links CASCADE away with it. Any run whose PRIMARY link was
    # one of them is left attributed to several releases and flagged for none,
    # so every is_primary-scoped read drops it silently — it just stops
    # appearing. Collect those runs first, then repair them after the delete.
    orphaned_runs = (
        await db.execute(
            select(ReleaseTestRunLink.test_run_id).where(
                ReleaseTestRunLink.release_id == release.id,
                ReleaseTestRunLink.is_primary.is_(True),
            )
        )
    ).scalars().all()

    await db.delete(release)
    await db.flush()

    for run_id in orphaned_runs:
        survivor = (
            await db.execute(
                select(ReleaseTestRunLink)
                .where(ReleaseTestRunLink.test_run_id == run_id)
                .order_by(
                    case(
                        (ReleaseTestRunLink.link_source == LinkSource.EXPLICIT_CLIENT.value, 0),
                        (ReleaseTestRunLink.link_source == LinkSource.MANUAL_UI.value, 0),
                        # Rank 0 with the other assertions: GitHub itself
                        # maintains the milestone-to-PR link, so this was read
                        # from a system of record, not derived. Omitting it
                        # would drop it to the ELSE branch and let a pattern
                        # match outrank it when promoting a survivor.
                        (ReleaseTestRunLink.link_source == LinkSource.EXTERNAL_MATCH.value, 0),
                        (ReleaseTestRunLink.link_source == LinkSource.RULE_MATCH.value, 1),
                        (ReleaseTestRunLink.link_source == LinkSource.CUTOFF_WINDOW.value, 1),
                        (ReleaseTestRunLink.link_source == LinkSource.ACTIVE_RELEASE.value, 2),
                        else_=3,
                    ),
                    ReleaseTestRunLink.linked_at.asc(),
                    ReleaseTestRunLink.id.asc(),
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if survivor is not None:
            survivor.is_primary = True
        await db.flush()
        await sync_primary_release(db, run_id)


async def add_phase(db: AsyncSession, release_id: str, body, actor=None) -> ReleasePhase:
    """Stage a new phase under an existing release. Handler commits."""
    release = await get_release_or_404(db, release_id)

    # Check for duplicate phase name within the same release
    existing_phases = (
        await db.execute(
            select(ReleasePhase).where(ReleasePhase.release_id == release.id)
        )
    ).scalars().all()

    duplicate = next(
        (p for p in existing_phases if p.name.strip().lower() == body.name.strip().lower()),
        None,
    )
    if duplicate:
        raise HTTPException(
            status_code=409,
            detail=f"Phase '{body.name.strip()}' already exists in this release",
        )

    # Auto-assign order_index if not specified (append at end)
    order = body.order_index if body.order_index else len(existing_phases)

    phase = ReleasePhase(
        release_id=release.id,
        name=body.name.strip(),
        phase_type=body.phase_type,
        status=body.status,
        description=body.description,
        order_index=order,
        planned_start=body.planned_start,
        planned_end=body.planned_end,
        actual_start=body.actual_start,
        actual_end=body.actual_end,
        exit_criteria=body.exit_criteria,
        notes=body.notes,
    )
    db.add(phase)
    await db.flush()  # materialize phase.id for any follow-up queries
    # W21 ACT-01: outcome mode, so it commits with the phase or not at all.
    await _record_phase_crud(db, actor, release_id, "release.phase_added", {"phase": phase.name})
    return phase


# ── W11 REL-05 / REL-07: a release's FIRST schedule, in one request ──────────


def _as_utc(value: Optional[datetime]) -> Optional[datetime]:
    """A naive datetime read as UTC (a bare date parses naive), an aware one as is."""
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


async def create_phases_bulk(
    db: AsyncSession, release: Release, items: Sequence[ReleasePhaseBulkItem],
) -> list[ReleasePhase]:
    """Stage a release's first schedule: every phase in ONE flush. Handler commits.

    Clone (REL-05) and the PRD draft's Create (REL-07) build a FIRST schedule
    only: a release that already has a phase grows one phase at a time
    through ``add_phase``, whose duplicate check and ordering rules this does
    not have to restate against a half-built list.

    The target row is locked first (``FOR UPDATE``), so two concurrent bulk or
    clone requests for the same release serialise on it: the second one reads
    the first one's phases once it commits and is refused, instead of both
    seeing an empty release and writing two schedules.
    """
    await db.execute(select(Release.id).where(Release.id == release.id).with_for_update())
    existing = (
        await db.execute(
            select(ReleasePhase.id).where(ReleasePhase.release_id == release.id).limit(1)
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(status_code=409, detail=TARGET_HAS_PHASES)

    seen: set[str] = set()
    rows: list[ReleasePhase] = []
    for index, item in enumerate(items):
        name = (item.name or "").strip()
        if not name:
            raise HTTPException(status_code=422, detail="A phase needs a name.")
        key = name.lower()
        if key in seen:
            raise HTTPException(status_code=409, detail=PHASE_NAME_REPEATED.format(name=name))
        seen.add(key)
        if item.phase_type not in PHASE_TYPES:
            raise HTTPException(status_code=422, detail=PHASE_TYPE_SENTENCE)
        start, end = _as_utc(item.planned_start), _as_utc(item.planned_end)
        if start is not None and end is not None and end < start:
            raise HTTPException(status_code=422, detail=PHASE_WINDOW_SENTENCE)
        rows.append(
            ReleasePhase(
                release_id=release.id,
                name=name,
                phase_type=item.phase_type,
                status="pending",
                description=item.description,
                order_index=index,
                planned_start=start,
                planned_end=end,
                actual_start=None,
                actual_end=None,
                exit_criteria=item.exit_criteria,
                notes=item.notes,
            )
        )
    db.add_all(rows)
    await db.flush()
    return rows


async def clone_phases(
    db: AsyncSession, target: Release, source: Release, shift_to: Optional[datetime],
) -> tuple[list[ReleasePhase], Optional[int]]:
    """Copy ``source``'s phases into ``target`` (REL-05), dates moved, all Pending.

    The anchor is the earliest dated source phase; it moves to ``shift_to``,
    else the target's cutoff start, and every planned date moves by the same
    delta (an undated phase stays undated). Never an unshifted copy of the
    source's old dates: with no anchor and a dated source phase this is a 422
    asking for one. ``exit_criteria`` is copied VERBATIM (a deep copy, so the
    two releases' phase gates never share one mutable document).

    Returns the staged rows and the shift in whole days (``None`` when no
    source phase had a date).
    """
    source_phases = list(
        (
            await db.execute(
                select(ReleasePhase)
                .where(ReleasePhase.release_id == source.id)
                .order_by(ReleasePhase.order_index, ReleasePhase.created_at, ReleasePhase.id)
            )
        ).scalars().all()
    )
    if not source_phases:
        raise HTTPException(status_code=422, detail=SOURCE_HAS_NO_PHASES)

    dated: list[datetime] = [
        moment
        for phase in source_phases
        for moment in (_as_utc(phase.planned_start), _as_utc(phase.planned_end))
        if moment is not None
    ]
    starts: list[datetime] = [
        moment for moment in (_as_utc(p.planned_start) for p in source_phases) if moment is not None
    ]
    # The anchor is the earliest planned START; a source dated by its ends
    # only is anchored on its earliest end, so it still moves rather than
    # being copied unshifted.
    anchor = min(starts) if starts else (min(dated) if dated else None)
    delta: Optional[timedelta] = None
    if anchor is not None:
        new_start = _as_utc(shift_to) or _as_utc(target.cutoff_start_at)
        if new_start is None:
            raise HTTPException(status_code=422, detail=NO_SHIFT_ANCHOR)
        delta = new_start - anchor

    def _moved(value: Optional[datetime]) -> Optional[datetime]:
        value = _as_utc(value)
        return value + delta if value is not None and delta is not None else value

    items = [
        # ``model_construct``: the source rows were validated when they were
        # written; a legacy description longer than the request limit must
        # not turn a copy into a 500.
        ReleasePhaseBulkItem.model_construct(
            name=phase.name,
            phase_type=phase.phase_type,
            description=phase.description,
            planned_start=_moved(phase.planned_start),
            planned_end=_moved(phase.planned_end),
            exit_criteria=copy.deepcopy(phase.exit_criteria),
            notes=phase.notes,
        )
        for phase in source_phases
    ]
    rows = await create_phases_bulk(db, target, items)
    shifted = round(delta.total_seconds() / 86400) if delta is not None else None
    return rows, shifted


#: Statuses that end a phase without the gate having approved it.
#:
#: ``skipped`` is the second, quieter route past a phase gate: it counts as
#: "done" in the all-phases aggregate exactly like ``completed``, so a release
#: could reach "all phases done" having gated none of them. Enforcement makes
#: it require a reason rather than forbidding it — a skip is a legitimate
#: decision not to test something, and blocking it would push people to lie
#: about status instead, which is strictly worse than an honest recorded skip.
GATE_BYPASSING_STATUSES = ("completed", "skipped")


async def _enforcement_enabled(
    *, project_id=None, user=None, any_scope: bool = False,
) -> bool:
    """Whether phase-gate enforcement is on for this release's project.

    Asked twice by ``_enforce_phase_gate``. First with ``any_scope=True`` --
    "is it on for anyone?" -- BEFORE the release lookup, so a deployment that
    has not opted in pays no query at all: the ``all_done`` performance pin
    (``db.execute.await_count == 1``) caught two earlier versions that resolved
    the project first. Then, only when it may be on, with the release's project
    (which the enforcement path looks up anyway) and the person completing the
    phase.

    It used to be asked once, WITHOUT a project, as a deployment-wide switch.
    The flag store takes project and role allow-lists, and rolling a breaking
    change (an endpoint that starts refusing) out one team at a time is exactly
    what an allow-list is for -- but asked without a project, an allow-listed
    flag read as off for every project, so enforcement could only ever be all
    or nothing, and the flag's status for the allow-listed project said on.

    Defaults to OFF and fails to OFF. An enforcement gate that starts refusing
    because Redis blinked would block releases for a reason nobody can see, and
    this endpoint worked without it for the product's whole life.
    """
    try:
        from app.services.feature_flags import is_enabled

        # No session passed on purpose. `is_enabled` checks Redis FIRST and
        # only opens a short-lived session on a cache miss, so the common path
        # touches no database at all — and the flag lookup stays outside the
        # caller's unit of work, which it is not part of.
        return await is_enabled(
            "release_phase_gate_enforcement",
            project_id=project_id, user=user, any_scope=any_scope,
        )
    except Exception as exc:  # pragma: no cover - flag store optional in tests
        logger.debug("phase_gate_flag_check_failed", error=str(exc))
        return False


async def _enforce_phase_gate(
    db: AsyncSession,
    release_id: str,
    phase: ReleasePhase,
    updates: dict,
    actor=None,
) -> bool:
    """Refuse to end a phase the gate has not approved, or record why not.

    The gate has been ANSWERABLE since W4 (`GET /releases/{id}/phases/gate`) and
    obliged nobody: ``update_phase`` would mark a phase completed without ever
    consulting it. This is the other half.

    Three outcomes, and the third is the one that makes this survivable:

    * gate says GO -> completion proceeds silently.
    * gate does not say GO and no override -> 409 carrying the gate's own
      blocking reasons, so the caller is told what to fix rather than that they
      may not proceed.
    * an override reason is supplied -> completion proceeds and the override is
      AUDITED. A gate with no override is one people route around.

    Returns True when it recorded a phase event of its own (a skip or an
    override), so ``update_phase`` does not also write a generic
    ``release.phase_updated`` row for the same act (D-112).
    """
    new_status = updates.get("status")
    if new_status not in GATE_BYPASSING_STATUSES:
        return False
    if new_status == phase.status:
        return False  # not a transition; re-submitting the same status is not an act

    if not await _enforcement_enabled(any_scope=True):
        # The default path. No project lookup, no gate evaluation, no extra
        # query at all — a deployment that has not opted in pays nothing.
        return False

    project_id = await _project_of_release(db, release_id)
    if not await _enforcement_enabled(project_id=project_id, user=actor):
        # On for other projects (or roles), not this release's.
        return False

    if new_status == "skipped":
        if not (updates.get("skip_reason") or "").strip():
            raise HTTPException(
                status_code=409,
                detail=(
                    "Skipping a phase needs a reason — it counts as done in the "
                    "release's all-phases check, so an unexplained skip is "
                    "indistinguishable from work that passed."
                ),
            )
        _audit_phase(db, actor, project_id, "release.phase_skipped", phase, {
            "reason": updates["skip_reason"],
        })
        await _record_phase_event(
            db, actor, release_id, project_id, phase, "release.phase_skipped",
            {"phase": phase.name, "reason": updates["skip_reason"].strip()},
        )
        return True

    # completed
    from app.services import release_phase_gate_service

    result = await release_phase_gate_service.evaluate_phase(
        db, release_id, phase.id, record=False
    )
    if result.get("verdict") == "GO":
        return False

    override = (updates.get("gate_override_reason") or "").strip()
    if not override:
        reasons = result.get("blocking_reasons") or []
        detail = "; ".join(str(r) for r in reasons[:5]) or (
            "the gate could not evaluate this phase"
        )
        raise HTTPException(
            status_code=409,
            detail=(
                f"This phase's gate says {result.get('verdict')}: {detail}. "
                "Fix it, or complete it anyway with a reason."
            ),
        )

    _refuse_override_without_a_person()
    _audit_phase(db, actor, project_id, "release.phase_gate_overridden", phase, {
        "verdict": result.get("verdict"),
        "blocking_reasons": result.get("blocking_reasons"),
        "reason": override,
    })
    await _record_phase_event(
        db, actor, release_id, project_id, phase, "release.phase_gate_overridden",
        {"phase": phase.name, "reason": override, "verdict": result.get("verdict")},
    )
    return True


def _refuse_override_without_a_person() -> None:
    """403 when the deployment asks for a person and this request is not a signed-in session.

    Completing a phase whose gate does not say GO is the same decision as
    overriding a release verdict: it lets something through that the gate
    held. The release-verdict override, the quarantine approval and the
    gate-policy routes already honour ``GOVERNANCE_REQUIRES_INTERACTIVE_SESSION``;
    this override travels inside an ordinary phase update, so it is checked
    here, where the override is taken, and only then. A request whose
    credential is unknown is refused, as on those routes.
    """
    from app.core import credential_context
    from app.core.config import settings
    from app.core.deps import GOVERNANCE_NEEDS_A_PERSON_DETAIL

    if not settings.GOVERNANCE_REQUIRES_INTERACTIVE_SESSION:
        return
    bound = credential_context.current()
    if bound is None or bound[0] != credential_context.KIND_SESSION:
        raise HTTPException(status_code=403, detail=GOVERNANCE_NEEDS_A_PERSON_DETAIL)


async def _record_phase_event(
    db: AsyncSession,
    actor,
    release_id: str,
    project_id,
    phase: ReleasePhase,
    event_type: str,
    context: dict,
) -> None:
    """Put a phase override / skip in the activity ledger, with its reason (REL-10).

    ``_audit_phase`` writes ``access_audit_logs``, which no feed reads: the
    override was recorded and still invisible on ``/activity``. Both events are
    ``outcome`` mode, so the row is staged on THIS session and commits (or rolls
    back) with the phase change itself: a refused or failed update leaves no
    "overridden" row behind, and no second database session is opened inside
    the request.

    Only reached once the gate decided to let the change through, so the
    flag-off and GO paths spend nothing here. No actor (an internal caller)
    means nobody to attribute it to, and an anonymous row would be worse than
    the access-audit entry that already exists.
    """
    if actor is None or project_id is None:
        return
    release = await db.get(Release, uuid.UUID(str(release_id)))
    await record_activity(
        db,
        project_id=project_id,
        event_type=event_type,
        actor=ActorRef.from_user(actor),
        entity_id=str(release_id),
        entity_label=getattr(release, "name", None),
        release_id=uuid.UUID(str(release_id)),
        context=context,
    )


def _audit_phase(db, actor, project_id, action: str, phase, after: dict) -> None:
    """Append-only record of a gate being bypassed.

    An override nobody can find later is the same as no gate: the point is not
    to prevent shipping, it is to make the decision visible afterwards.
    """
    db.add(
        AccessAuditLog(
            actor_user_id=getattr(actor, "id", None),
            actor_name=getattr(actor, "username", None) or "system",
            project_id=project_id,
            action=action,
            before_value={"phase_id": str(phase.id), "status": phase.status},
            after_value=after,
        )
    )


async def _record_phase_crud(db: AsyncSession, actor, release_id: str, event_type: str, context: dict, **extra) -> None:
    """W21 ACT-01: a phase CRUD row on the request session (outcome mode).

    One ``db.get(Release)`` gives both the project and the label, and it is an
    identity-map hit whenever the request already loaded the release -- the
    phase-gate path counts its statements, and this adds no query of its own.
    No actor (an internal caller) records nothing, like ``_record_phase_event``.
    """
    if actor is None:
        return
    release = await db.get(Release, uuid.UUID(str(release_id)))
    if release is None:
        return
    await record_activity(
        db,
        project_id=release.project_id,
        event_type=event_type,
        actor=ActorRef.from_user(actor),
        entity_id=str(release.id),
        entity_label=release.name,
        release_id=release.id,
        context=context,
        **extra,
    )


async def _project_of_release(db: AsyncSession, release_id: str):
    return (
        await db.execute(
            select(Release.project_id).where(Release.id == uuid.UUID(release_id))
        )
    ).scalar_one_or_none()


#: The phase fields in the order an activity row names them, with the label
#: each takes in "Phase {phase} on release {release} changed: {changed}"
#: (D-112: the row used to print raw column names, "actual_end, status").
_PHASE_FIELD_LABELS: tuple[tuple[str, str], ...] = (
    ("name", "name"),
    ("phase_type", "type"),
    ("status", "status"),
    ("description", "description"),
    ("order_index", "order"),
    ("planned_start", "planned start"),
    ("planned_end", "planned end"),
    ("actual_start", "actual start"),
    ("actual_end", "actual end"),
    ("exit_criteria", "exit criteria"),
    ("notes", "notes"),
)
_PHASE_FIELD_LABEL = dict(_PHASE_FIELD_LABELS)
_PHASE_FIELD_ORDER = {field: i for i, (field, _) in enumerate(_PHASE_FIELD_LABELS)}

#: Fields a status transition sets by itself: the status and the timestamp
#: stamped with it. A skip / override / advance row already covers them.
_STATUS_ACT_FIELDS = frozenset({"status", "actual_start", "actual_end"})


def _phase_field_labels(fields: list[str]) -> str:
    """``["actual_end", "status"]`` -> ``"status, actual end"``."""
    ordered = sorted(
        fields, key=lambda f: (_PHASE_FIELD_ORDER.get(f, len(_PHASE_FIELD_ORDER)), f)
    )
    return ", ".join(_PHASE_FIELD_LABEL.get(f, f.replace("_", " ")) for f in ordered)


async def update_phase(
    db: AsyncSession, release_id: str, phase_id: str, body, actor=None
) -> tuple[ReleasePhase, bool]:
    """Stage updates to a phase. Returns (phase, all_phases_completed).

    The "all phases completed" flag is computed before commit so the handler
    can surface it alongside the response without a second round-trip.
    """
    updates = body.model_dump(exclude_none=True)

    # Checked BEFORE the phase is loaded: an incoherent payload cannot succeed
    # whatever the phase turns out to be, so it needs no database round-trip.
    #
    # Changing what a phase must satisfy and declaring it done are two acts,
    # and doing both in one request makes the second unanswerable: the gate
    # would be evaluated against criteria that were never in force while the
    # work happened. Refused rather than ordered, because there is no ordering
    # of the two that is honest.
    #
    # This is the half of S6b that needs no feature flag. ENFORCEMENT — refusing
    # to complete a phase whose gate does not say GO — is a breaking change to
    # a live endpoint and is deliberately NOT here; `GET
    # /releases/{id}/phases/gate` answers, and nothing yet obliges a caller to
    # ask.
    if "status" in updates and "exit_criteria" in updates:
        raise HTTPException(
            status_code=400,
            detail=(
                "Change a phase's exit criteria and its status in separate "
                "requests — otherwise the status is decided against criteria "
                "that were not in force."
            ),
        )

    phase = await get_phase_or_404(db, release_id, phase_id)

    # The gate, when enforcement is on. Placed after the phase is loaded (it
    # needs the current status to tell a transition from a re-submission) and
    # before any mutation, so a refusal leaves the row untouched.
    gate_recorded = await _enforce_phase_gate(db, release_id, phase, updates, actor=actor)

    # Check for duplicate name if renaming
    if "name" in updates:
        updates["name"] = updates["name"].strip()
        if updates["name"].lower() != phase.name.strip().lower():
            siblings = (
                await db.execute(
                    select(ReleasePhase).where(
                        ReleasePhase.release_id == uuid.UUID(release_id),
                        ReleasePhase.id != uuid.UUID(phase_id),
                    )
                )
            ).scalars().all()
            dup = next((s for s in siblings if s.name.strip().lower() == updates["name"].lower()), None)
            if dup:
                raise HTTPException(status_code=409, detail=f"Phase '{updates['name']}' already exists in this release")

    # Auto-set actual_start when transitioning to in_progress
    if updates.get("status") == "in_progress" and phase.status == "pending":
        if "actual_start" not in updates:
            updates["actual_start"] = datetime.now(timezone.utc)

    # Auto-set actual_end when transitioning to completed
    if updates.get("status") == "completed" and phase.status != "completed":
        if "actual_end" not in updates:
            updates["actual_end"] = datetime.now(timezone.utc)

    # Control fields, not columns: they drive the gate above and are recorded
    # in the audit trail, never written onto the phase row.
    updates.pop("gate_override_reason", None)
    updates.pop("skip_reason", None)

    before = {field: getattr(phase, field, None) for field in updates}
    for field, value in updates.items():
        setattr(phase, field, value)

    # W21 ACT-01: only fields that actually DIFFER (a re-sent value is not a
    # change), staged on this session with the update itself.
    changed = sorted(f for f, v in updates.items() if before[f] != v)
    if changed:
        status_diff = (
            {"before": {"status": before["status"]}, "after": {"status": updates["status"]}}
            if "status" in changed
            else {}
        )
        advanced = "status" in changed and updates["status"] == "in_progress"
        # D-112: a skip, an override or an advance already has its own row
        # saying what happened; the status flip and the timestamp stamped with
        # it are that same act, so the generic row names only what is left.
        generic = (
            [f for f in changed if f not in _STATUS_ACT_FIELDS]
            if (gate_recorded or advanced)
            else changed
        )
        if generic:
            await _record_phase_crud(
                db, actor, release_id, "release.phase_updated",
                {"phase": phase.name, "changed": _phase_field_labels(generic)},
                changed_fields=generic,
                **(status_diff if "status" in generic else {}),
            )
        if advanced:
            # The release moved INTO this phase: the lifecycle step the feed's
            # "advanced to" filter is for. It carries the status diff the
            # generic row no longer repeats.
            await _record_phase_crud(
                db, actor, release_id, "release.phase_advanced", {"phase": phase.name},
                changed_fields=[f for f in changed if f in _STATUS_ACT_FIELDS],
                **status_diff,
            )

    # Check if all phases of this release are now completed/skipped. Count the
    # NOT-done phases instead of fetching every row and scanning in Python
    # (one aggregate vs an O(N) row fetch). A phase is "done" iff its status is
    # in ("completed", "skipped"); NULL status counts as NOT done, matching the
    # Python ``all(p.status in (...))`` semantics (status is nullable). Zero
    # phases → 0 incomplete → all_done True (``all([]) is True``).
    incomplete = (
        await db.execute(
            select(func.count(ReleasePhase.id)).where(
                ReleasePhase.release_id == uuid.UUID(release_id),
                or_(
                    ReleasePhase.status.notin_(("completed", "skipped")),
                    ReleasePhase.status.is_(None),
                ),
            )
        )
    ).scalar() or 0
    all_done = incomplete == 0
    return phase, all_done


async def delete_phase(db: AsyncSession, release_id: str, phase_id: str, actor=None) -> None:
    """Stage deletion of a phase. Handler commits."""
    phase = await get_phase_or_404(db, release_id, phase_id)
    # W21 ACT-01: the phase name is read before the delete -- afterwards the
    # row could only say that "a phase" went. Outcome mode, same commit.
    await _record_phase_crud(db, actor, release_id, "release.phase_deleted", {"phase": phase.name})
    await db.delete(phase)


async def link_test_run(
    db: AsyncSession,
    release_id: str,
    body,
    linked_by_id: uuid.UUID | None = None,
    actor=None,
) -> tuple[ReleaseTestRunLink, bool]:
    """Stage a release↔run link. Returns (link, is_new).

    If a matching link already exists we return it with ``is_new=False`` and
    the handler just re-serializes without committing.
    """
    release = await get_release_or_404(db, release_id)
    run_uuid = uuid_or_404(body.test_run_id, "Test run not found")
    run = (await db.execute(select(TestRun).where(TestRun.id == run_uuid))).scalar_one_or_none()
    if not run:
        raise HTTPException(status_code=404, detail="Test run not found")

    # A link may only join a run and a release in the SAME project. Nothing
    # enforced this before, so a caller who is QA_LEAD on project A and knows a
    # run UUID from project B could pull B's results into A's release — and
    # from there into A's release scorecard and its signed compliance pack.
    # 404 rather than 403: a caller with no access to that run should not learn
    # whether the id exists.
    if run.project_id != release.project_id:
        raise HTTPException(status_code=404, detail="Test run not found")

    # A phase named in the body must be a phase of THIS release. The access
    # guard covers the release only, so without this a caller could store the
    # id of a phase from a project they cannot read on a link in their own.
    # 404 for a foreign and an unknown id alike.
    phase_uuid = None
    if body.phase_id:
        phase_uuid = (await get_phase_or_404(db, release_id, body.phase_id)).id

    existing = (
        await db.execute(
            select(ReleaseTestRunLink).where(
                ReleaseTestRunLink.release_id == uuid.UUID(release_id),
                ReleaseTestRunLink.test_run_id == run_uuid,
            )
        )
    ).scalar_one_or_none()
    if existing:
        return existing, False

    # A human deliberately choosing a release outranks anything the system
    # inferred, so this link takes over as primary — demoting the automatic one
    # rather than sitting beside it non-deterministically, which is what made
    # the run list's release badge unstable before migration 0151.
    await db.execute(
        update(ReleaseTestRunLink)
        .where(
            ReleaseTestRunLink.test_run_id == run_uuid,
            ReleaseTestRunLink.is_primary.is_(True),
        )
        .values(is_primary=False)
    )

    link = ReleaseTestRunLink(
        release_id=uuid.UUID(release_id),
        test_run_id=run_uuid,
        phase_id=phase_uuid,
        # A human chose this. It is the strongest provenance there is, and the
        # scorecard counts it as asserted rather than inferred.
        link_source=LinkSource.MANUAL_UI.value,
        is_primary=True,
        project_id=release.project_id,
        linked_by_id=linked_by_id,
    )
    db.add(link)
    await db.flush()
    # Third of the four paths that change which link is primary — see
    # release_linker.sync_primary_release for why there is no single writer.
    await sync_primary_release(db, run_uuid)
    # W21 ACT-01: one act, seen from both ends -- the release's timeline and
    # the run's. Outcome mode, committed with the link.
    if actor is not None:
        run_label = f"Build {run.build_number or str(run.id)[:8]}"
        await record_activity(
            db,
            project_id=release.project_id,
            event_type="release.linked_run",
            actor=ActorRef.from_user(actor),
            entity_id=release.id,
            entity_label=release.name,
            release_id=release.id,
            target_type="run",
            target_id=str(run.id),
            context={"run": run_label},
        )
        await record_activity(
            db,
            project_id=release.project_id,
            event_type="run.release_attached",
            actor=ActorRef.from_user(actor),
            entity_id=run.id,
            entity_label=run_label,
            release_id=release.id,
            context={"release_name": release.name},
        )
    return link, True


async def unlink_test_run(db: AsyncSession, release_id: str, run_id: str, actor=None) -> None:
    """Stage deletion of a release↔run link. Handler commits."""
    link = (
        await db.execute(
            select(ReleaseTestRunLink).where(
                ReleaseTestRunLink.release_id == uuid.UUID(release_id),
                ReleaseTestRunLink.test_run_id == uuid_or_404(run_id, "Link not found"),
            )
        )
    ).scalar_one_or_none()
    if not link:
        raise HTTPException(status_code=404, detail="Link not found")

    # Removing the primary link would leave the run attributed to several
    # releases but flagged for none, so every analytics read scoped by
    # ``is_primary`` would drop it silently — it would simply stop appearing,
    # with no error anywhere. Promote a survivor first, by the same evidence
    # ranking migration 0151's backfill uses.
    survivor = None
    if link.is_primary:
        survivor = (
            await db.execute(
                select(ReleaseTestRunLink)
                .where(
                    ReleaseTestRunLink.test_run_id == link.test_run_id,
                    ReleaseTestRunLink.id != link.id,
                )
                .order_by(
                    case(
                        (ReleaseTestRunLink.link_source == LinkSource.EXPLICIT_CLIENT.value, 0),
                        (ReleaseTestRunLink.link_source == LinkSource.MANUAL_UI.value, 0),
                        # Rank 0 with the other assertions: GitHub itself
                        # maintains the milestone-to-PR link, so this was read
                        # from a system of record, not derived. Omitting it
                        # would drop it to the ELSE branch and let a pattern
                        # match outrank it when promoting a survivor.
                        (ReleaseTestRunLink.link_source == LinkSource.EXTERNAL_MATCH.value, 0),
                        (ReleaseTestRunLink.link_source == LinkSource.RULE_MATCH.value, 1),
                        (ReleaseTestRunLink.link_source == LinkSource.CUTOFF_WINDOW.value, 1),
                        (ReleaseTestRunLink.link_source == LinkSource.ACTIVE_RELEASE.value, 2),
                        else_=3,
                    ),
                    ReleaseTestRunLink.linked_at.asc(),
                    ReleaseTestRunLink.id.asc(),
                )
                .limit(1)
            )
        ).scalar_one_or_none()
    run_id_for_sync = link.test_run_id
    was_primary = link.is_primary

    # Delete FIRST, then flush, then promote. Assigning ``is_primary = False``
    # to a row that is about to be deleted does nothing: SQLAlchemy never
    # emits an UPDATE for an object in the deleted set, and within one mapper
    # it runs every save/update before every delete. So the promote statement
    # would reach Postgres while the outgoing row still held the flag, and
    # ``ix_rtr_links_primary`` would reject it — deterministically, every time
    # the primary link of a multi-linked run is removed. The endpoint 500s,
    # the DELETE never runs, and the run keeps both the link and the flag.
    # W21 ACT-01: before the delete, while the run's label is still readable.
    if actor is not None:
        release = await get_release_or_404(db, release_id)
        build_number = await db.scalar(
            select(TestRun.build_number).where(TestRun.id == link.test_run_id)
        )
        await record_activity(
            db,
            project_id=release.project_id,
            event_type="release.unlinked_run",
            actor=ActorRef.from_user(actor),
            entity_id=release.id,
            entity_label=release.name,
            release_id=release.id,
            target_type="run",
            target_id=str(link.test_run_id),
            context={"run": f"Build {build_number or str(link.test_run_id)[:8]}"},
        )
    await db.delete(link)
    await db.flush()

    if was_primary and survivor is not None:
        survivor.is_primary = True
        await db.flush()
    # The promoted survivor (or None, if that was the run's last link) has to
    # reach the denormalized column, or analytics keeps answering from a
    # release the run is no longer linked to.
    await sync_primary_release(db, run_id_for_sync)
