"""Requirements against test cases, with what the results say (TM-7 R2, R4).

Two measures, and both are always named:

* **links**: a live test case links the requirement as ``verifies`` or
  ``partially_verifies``. The measure since W13, and all there is with test
  plan runs off.
* **results**: what came of those test cases in CLOSED test plan runs. A case
  counts with its newest passed, failed or blocked result; a skipped one says
  nothing. For a release or a baseline that is the newest result in each
  environment, and the worst of them speaks. One failed or blocked case makes
  the requirement failed or blocked, whatever else passed. Otherwise a passed
  ``verifies`` case verifies it. Automated test runs are not counted.

With a baseline the links are those its cases had when it was made, and only
results recorded against the frozen version count.

Reads only: four bounded statements for the known keys, one for the numbers of
all of them, and one for the test cases of the page.
"""
from __future__ import annotations

import re
import uuid
from typing import Any, Optional, Sequence

from fastapi import HTTPException
from sqlalchemy import String, and_, case as sql_case, cast, column, func, literal, or_, select, true
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.test_library_vocab import (
    KNOWN_KEYS_CAP,
    REQUIREMENT_KEY_SOURCES,
    REQUIREMENTS_UNMEASURED_SENTENCE,
    RETIRED_STATES,
    normalize_requirement_key,
)
from app.models.postgres import (
    ManagedTestCase,
    Release,
    Requirement,
    TestBaseline,
    TestBaselineItem,
    TestCaseRequirementLink,
    TestCaseVersion,
    TestPlanRun,
    TestPlanRunItem,
)
from app.services import requirement_vocab as vocab
from app.services.requirement_service import shown_title, tracker_facts
from app.services.requirement_traceability_service import gap_reason, known_keys
from app.services.test_case_lifecycle_service import pr_review_satisfied

_COVERS = ("verifies", "partially_verifies")
_DIGITS = re.compile(r"(\d+)")


# ── what is asked for ────────────────────────────────────────────────────────


async def release_of(db: AsyncSession, project_id: uuid.UUID, release_id: uuid.UUID) -> Release:
    found = (
        await db.execute(select(Release).where(Release.id == release_id, Release.project_id == project_id))
    ).scalar_one_or_none()
    if found is None:
        raise HTTPException(status_code=404, detail=vocab.RELEASE_NOT_FOUND)
    return found


async def baseline_of(db: AsyncSession, project_id: uuid.UUID, baseline_id: uuid.UUID) -> TestBaseline:
    found = (
        await db.execute(
            select(TestBaseline).where(TestBaseline.id == baseline_id, TestBaseline.project_id == project_id)
        )
    ).scalar_one_or_none()
    if found is None:
        raise HTTPException(status_code=404, detail=vocab.BASELINE_NOT_FOUND)
    return found


# ── the statements ───────────────────────────────────────────────────────────


def _links(project_id: uuid.UUID, baseline_id: Optional[uuid.UUID], keys: Optional[Sequence[str]]) -> Any:
    """One row per requirement and test case: today's links of live cases, or those a baseline froze."""
    if baseline_id is None:
        link, one = TestCaseRequirementLink, ManagedTestCase
        statement = (
            select(
                link.requirement_key_norm.label("norm"), link.requirement_key.label("key"),
                link.requirement_title.label("title"), link.link_type.label("link_type"),
                one.id.label("case_id"), one.title.label("case_title"), cast(one.status, String).label("case_status"),
                one.version.label("case_version"),
            )
            .join(one, one.id == link.test_case_id)
            .where(link.project_id == project_id, one.project_id == project_id,
                   one.status.notin_(RETIRED_STATES), pr_review_satisfied())
        )
        return (statement.where(link.requirement_key_norm.in_(keys)) if keys is not None else statement).cte("links")
    item, version = TestBaselineItem, TestCaseVersion
    frozen = sql_case(
        (func.jsonb_typeof(item.requirement_links) == "array", item.requirement_links),
        (func.jsonb_typeof(version.requirement_links) == "array", version.requirement_links),
        else_=cast(literal("[]"), JSONB),
    )
    one_link = func.jsonb_array_elements(frozen).table_valued(column("value", JSONB)).render_derived("one_link")
    norm = one_link.c.value["requirement_key_norm"].astext
    statement = (
        select(
            norm.label("norm"), one_link.c.value["requirement_key"].astext.label("key"),
            one_link.c.value["requirement_title"].astext.label("title"),
            one_link.c.value["link_type"].astext.label("link_type"),
            item.test_case_id.label("case_id"), item.case_title.label("case_title"),
            item.case_status.label("case_status"), item.case_version.label("case_version"),
        )
        .select_from(item)
        .outerjoin(version, and_(version.test_case_id == item.test_case_id, version.version == item.case_version))
        .join(one_link, true())
        .where(item.baseline_id == baseline_id, func.coalesce(norm, "") != "")
    )
    return (statement.where(norm.in_(keys)) if keys is not None else statement).cte("links")


def _speaking_results(
    links: Any, project_id: uuid.UUID, release_id: Optional[uuid.UUID], baseline_id: Optional[uuid.UUID],
) -> Any:
    """One row per test case of ``links``: the result that speaks for it."""
    item, run = TestPlanRunItem, TestPlanRun
    fixed = release_id is not None or baseline_id is not None
    # For a release or a baseline every environment counts; otherwise only the newest result does.
    place = func.coalesce(func.lower(run.environment_name), "") if fixed else literal("")
    statement = (
        select(
            item.test_case_id.label("case_id"), item.status.label("status"), item.executed_at.label("executed_at"),
            run.id.label("run_id"), run.plan_id.label("plan_id"), run.name.label("run_name"),
            run.number.label("run_number"), run.environment_name.label("environment"),
            run.release_name.label("release_name"),
            func.row_number().over(
                partition_by=(item.test_case_id, place),
                order_by=(item.executed_at.desc().nulls_last(), run.closed_at.desc(), run.number.desc(), item.id),
            ).label("age"),
        )
        .join(run, run.id == item.run_id)
        .where(run.project_id == project_id, run.state == "closed", item.status.in_(vocab.COUNTED_RESULTS),
               item.test_case_id.in_(select(links.c.case_id)))
    )
    if release_id is not None:
        statement = statement.where(run.release_id == release_id)
    if baseline_id is not None:
        frozen = TestBaselineItem
        statement = statement.join(frozen, and_(
            frozen.baseline_id == baseline_id, frozen.test_case_id == item.test_case_id,
            frozen.case_version == item.case_version,
        ))
    newest = statement.cte("newest")
    worst_first = sql_case({"failed": 0, "blocked": 1}, value=newest.c.status, else_=2)
    ranked = (
        select(
            newest,
            func.count().over(partition_by=newest.c.case_id).label("environments"),
            func.row_number().over(
                partition_by=newest.c.case_id, order_by=(worst_first, newest.c.executed_at.desc().nulls_last()),
            ).label("place"),
        ).where(newest.c.age == 1).subquery("ranked")
    )
    return select(ranked).where(ranked.c.place == 1).cte("speaking")


def coverage_statement(
    project_id: uuid.UUID, *, release_id: Optional[uuid.UUID], baseline_id: Optional[uuid.UUID], with_results: bool,
) -> Any:
    """The numbers of every requirement that a test case links, one row each."""
    links = _links(project_id, baseline_id, None)
    covers = links.c.link_type.in_(_COVERS)
    columns = [
        links.c.norm, func.min(links.c.key).label("key"), func.min(links.c.title).label("title"),
        func.count().label("linked"), func.count().filter(covers).label("covering"),
        func.bool_or(links.c.link_type == "verifies").label("verifies"),
        func.bool_or(links.c.link_type == "partially_verifies").label("partly"),
    ]
    if with_results:
        speaking = _speaking_results(links, project_id, release_id, baseline_id)
        source = links.outerjoin(speaking, speaking.c.case_id == links.c.case_id)
        columns += [
            *(func.count().filter(and_(covers, speaking.c.status == status)).label(status)
              for status in vocab.COUNTED_RESULTS),
            func.bool_or(and_(links.c.link_type == "verifies", speaking.c.status == "passed")).label("verified_by_result"),
        ]
    else:
        source = links
    return select(*columns).select_from(source).group_by(links.c.norm).order_by(links.c.norm).limit(KNOWN_KEYS_CAP + 1)


def cases_statement(
    project_id: uuid.UUID, keys: Optional[Sequence[str]], *, release_id: Optional[uuid.UUID], baseline_id: Optional[uuid.UUID],
    with_results: bool, limit: Optional[int],
) -> Any:
    """The test cases of these requirements (None: of all), the failed ones first, at most ``limit`` for each."""
    links = _links(project_id, baseline_id, keys)
    kind = sql_case({"verifies": 0, "partially_verifies": 1}, value=links.c.link_type, else_=2)
    columns: list[Any] = [links]
    order: list[Any] = [kind, func.lower(links.c.case_title), links.c.case_id]
    source: Any = links
    if with_results:
        speaking = _speaking_results(links, project_id, release_id, baseline_id)
        source = links.outerjoin(speaking, speaking.c.case_id == links.c.case_id)
        columns += [speaking.c[name] for name in (
            "status", "executed_at", "run_id", "plan_id", "run_name", "run_number", "environment", "release_name",
            "environments",
        )]
        attention = sql_case({"failed": 0, "blocked": 1}, value=speaking.c.status, else_=2)
        order = [attention, *order]
    ranked = select(
        *columns, func.row_number().over(partition_by=links.c.norm, order_by=tuple(order)).label("place"),
    ).select_from(source).subquery("cells")
    statement = select(ranked).order_by(ranked.c.norm, ranked.c.place)
    return statement if limit is None else statement.where(ranked.c.place <= limit)


# ── what they mean ───────────────────────────────────────────────────────────


def result_state(row: Optional[Any]) -> str:
    """What the results say about a requirement with this row of ``coverage_statement`` (None: nothing links it)."""
    if row is None or not row.covering:
        return vocab.NOT_COVERED
    if row.failed:
        return vocab.FAILED
    if row.blocked:
        return vocab.BLOCKED
    if row.verified_by_result:
        return vocab.VERIFIED
    return vocab.PARTLY if row.passed else vocab.NOT_RUN


def _natural(key: str) -> list[tuple[int, int, str]]:
    """REQ-2 before REQ-10."""
    return [(0, int(part), "") if part.isdigit() else (1, 0, part) for part in _DIGITS.split(key) if part]


def _requirement(norm: str, known: dict[str, Any], row: Optional[Any], baseline: bool, with_results: bool) -> dict:
    record = known.get("record")
    counts = {"linked_cases": int(row.linked) if row else 0, "covering_cases": int(row.covering) if row else 0}
    if baseline:
        links = {"verified": bool(row and row.verifies), "partly": bool(row and row.partly), **counts}
    else:
        links = known
    item = {
        "requirement_id": record.id if record else None, "key": known["key"], "normalized_key": norm,
        "title": (shown_title(record) if record else None) or (row.title if row else None),
        "source": record.source if record else None,
        "sources": [one for one in REQUIREMENT_KEY_SOURCES if one in known["sources"]],
        "external_url": record.external_url if record else None, "tracker": tracker_facts(record) if record else None,
        "coverage": gap_reason(links) or "verified", **counts, "result": None, "result_counts": None,
    }
    if with_results:
        counted = {status: int(getattr(row, status)) if row else 0 for status in vocab.COUNTED_RESULTS}
        item["result"] = result_state(row)
        item["result_counts"] = {**counted, "not_run": counts["covering_cases"] - sum(counted.values())}
    return item


async def requirements_with_coverage(
    db: AsyncSession, project_id: uuid.UUID, *, release_id: Optional[uuid.UUID], baseline_id: Optional[uuid.UUID],
    with_results: bool,
) -> tuple[list[dict], bool]:
    """Every requirement of the project in key order with its coverage, and whether a cap cut the list.

    With a baseline the requirements are those of today and those its cases
    were linked to when it was made, without the ones retired since.
    """
    known, truncated = await known_keys(db, project_id)
    rows = (
        await db.execute(coverage_statement(
            project_id, release_id=release_id, baseline_id=baseline_id, with_results=with_results,
        ))
    ).all()
    truncated = truncated or len(rows) > KNOWN_KEYS_CAP
    by_key = {row.norm: row for row in rows[:KNOWN_KEYS_CAP]}
    if baseline_id is not None:
        extra = [norm for norm in by_key if norm not in known]
        retired = await _retired(db, project_id, extra)
        for norm in extra:
            if norm not in retired:
                known[norm] = {"key": by_key[norm].key, "sources": {"link"}, "record": None}
    items = [
        _requirement(norm, facts, by_key.get(norm), baseline_id is not None, with_results)
        for norm, facts in known.items()
    ]
    items.sort(key=lambda one: _natural(one["normalized_key"]))
    return items, truncated


async def _retired(db: AsyncSession, project_id: uuid.UUID, keys: Sequence[str]) -> set[str]:
    if not keys:
        return set()
    statement = select(Requirement.key_norm).where(
        Requirement.project_id == project_id, Requirement.key_norm.in_(keys), Requirement.status == vocab.RETIRED,
    )
    return set((await db.execute(statement)).scalars().all())


def _cell(row: Any, with_results: bool) -> dict[str, Any]:
    result = getattr(row, "status", None) if with_results else None
    return {
        "test_case_id": row.case_id, "title": row.case_title, "status": row.case_status, "version": row.case_version,
        "link_type": row.link_type, "result": result,
        "run": {
            "id": row.run_id, "plan_id": row.plan_id, "name": row.run_name, "number": row.run_number,
            "environment": row.environment, "release_name": row.release_name, "executed_at": row.executed_at,
            "environments": row.environments,
        } if result else None,
    }


async def every_cell(
    db: AsyncSession, project_id: uuid.UUID, *, release_id: Optional[uuid.UUID], baseline_id: Optional[uuid.UUID],
    with_results: bool, limit: int,
) -> list[tuple[str, dict[str, Any]]]:
    """``(normalised key, cell)`` for the export: every linked test case of every requirement, ``limit`` rows at most."""
    found = await db.execute(cases_statement(
        project_id, None, release_id=release_id, baseline_id=baseline_id, with_results=with_results, limit=None,
    ).limit(limit))
    return [(row.norm, _cell(row, with_results)) for row in found.all()]


async def _scope_facts(
    db: AsyncSession, project_id: uuid.UUID, release: Optional[Release], baseline: Optional[TestBaseline],
    with_results: bool,
) -> dict[str, Any]:
    closed_runs = None
    if with_results:
        runs = select(func.count()).select_from(TestPlanRun).where(
            TestPlanRun.project_id == project_id, TestPlanRun.state == "closed",
        )
        closed_runs = int(await db.scalar(runs.where(TestPlanRun.release_id == release.id) if release else runs) or 0)
    unrecorded = 0
    if baseline is not None:
        item, version = TestBaselineItem, TestCaseVersion
        unrecorded = int(await db.scalar(
            select(func.count()).select_from(item)
            .outerjoin(version, and_(version.test_case_id == item.test_case_id, version.version == item.case_version))
            .where(item.baseline_id == baseline.id, item.requirement_links.is_(None),
                   or_(version.id.is_(None), version.requirement_links.is_(None)))
        ) or 0)
    return {
        "release": {"id": release.id, "name": release.name} if release else None,
        "baseline": {"id": baseline.id, "name": baseline.name} if baseline else None,
        "results": {"measured": with_results, "reason": None if with_results else vocab.RUNS_OFF,
                    "closed_runs": closed_runs},
        # Frozen versions saved before versions kept their links: the requirements of those cases are not known.
        "cases_without_recorded_links": unrecorded,
    }


def _matches(item: dict, needle: str, needle_key: str) -> bool:
    return bool(needle_key and needle_key in item["normalized_key"]) or needle in (item["title"] or "").casefold()


async def matrix(
    db: AsyncSession, project_id: uuid.UUID, *, release_id: Optional[uuid.UUID] = None,
    baseline_id: Optional[uuid.UUID] = None, key: Optional[str] = None, q: Optional[str] = None,
    coverage: Optional[str] = None, result: Optional[str] = None, page: int = 1, size: int = 25, with_results: bool = True,
) -> dict[str, Any]:
    """A ``RequirementMatrixResponse`` body: a page of requirements with their test cases, and the totals of all."""
    if coverage is not None and coverage not in vocab.LINK_STATES:
        raise HTTPException(status_code=422, detail=vocab.LINK_STATE_INVALID)
    if result is not None and result not in vocab.RESULT_STATES:
        raise HTTPException(status_code=422, detail=vocab.RESULT_STATE_INVALID)
    release = await release_of(db, project_id, release_id) if release_id else None
    baseline = await baseline_of(db, project_id, baseline_id) if baseline_id else None
    items, truncated = await requirements_with_coverage(
        db, project_id, release_id=release_id, baseline_id=baseline_id, with_results=with_results,
    )
    summary = {
        "requirements": len(items),
        "coverage": {state: sum(1 for one in items if one["coverage"] == state) for state in vocab.LINK_STATES},
        "result": {
            state: sum(1 for one in items if one["result"] == state) for state in vocab.RESULT_STATES
        } if with_results else None,
    }
    needle = (q or "").strip()
    only = None if key is None else normalize_requirement_key(key)
    shown = [
        one for one in items
        if (only is None or one["normalized_key"] == only) and (coverage is None or one["coverage"] == coverage) and (result is None or one["result"] == result)
        and (not needle or _matches(one, needle.casefold(), normalize_requirement_key(needle)))
    ]
    start = (page - 1) * size
    chosen = shown[start:start + size]
    cells: dict[str, list[dict]] = {one["normalized_key"]: [] for one in chosen}
    keys = [one["normalized_key"] for one in chosen if one["linked_cases"]]
    if keys:
        found = await db.execute(cases_statement(
            project_id, keys, release_id=release_id, baseline_id=baseline_id, with_results=with_results,
            limit=vocab.CASES_PER_REQUIREMENT,
        ))
        for row in found.all():
            cells[row.norm].append(_cell(row, with_results))
    return {
        "project_id": project_id,
        **await _scope_facts(db, project_id, release, baseline, with_results),
        "summary": summary, "truncated": truncated,
        "reason": None if items else REQUIREMENTS_UNMEASURED_SENTENCE,
        "items": [{**one, "cases": cells[one["normalized_key"]]} for one in chosen],
        "total": len(shown), "page": page, "size": size, "pages": max(1, -(-len(shown) // size)),
    }
