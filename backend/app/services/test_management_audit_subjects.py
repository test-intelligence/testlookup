"""What each row of the test-management audit trail is about: its name, and where the page can open it.

An audit row keeps the id of what changed. The Audit tab shows a page of rows, so the names are read here in one
statement per kind of thing. A row about something that is gone has no subject: the row's own old values say what
it was, and there is nothing to open.

``link_kind`` is what the page opens: ``case`` / ``plan`` / ``run`` / ``requirement`` / ``shared_steps`` /
``baseline`` / ``folder`` / ``suite`` / ``strategy``. ``link_id`` is the id (or, for a suite and a requirement, the
name or key) that the page's address takes. Neither is set for something the page has no place for.

The cases are read through the session of the request, so an agent account never reads the title of a case that is
hidden from it.
"""
from __future__ import annotations

import uuid
from collections import defaultdict
from typing import Any, Iterable, NamedTuple, Optional

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.postgres import (
    ManagedTestCase,
    Requirement,
    SharedStepBlock,
    TestBaseline,
    TestCaseFieldDefinition,
    TestCaseFolder,
    TestCaseTemplate,
    TestEnvironment,
    TestPlan,
    TestPlanItem,
    TestPlanRun,
    TestPlanRunItem,
    TestStrategy,
    TestSuite,
)


class Subject(NamedTuple):
    """The three fields ``AuditLogResponse`` answers beside the stored row."""

    subject_name: Optional[str] = None
    link_kind: Optional[str] = None
    link_id: Optional[str] = None


NO_SUBJECT = Subject()


def _named(model: Any, name: Any = None, target: Any = None) -> Select:
    return select(model.id, model.name if name is None else name, model.id if target is None else target)


def _with_case(item: Any, parent: Any) -> Select:
    """An item of a plan or a run: named by its case, opened through the plan or the run."""
    return select(item.id, ManagedTestCase.title, parent).outerjoin(
        ManagedTestCase, ManagedTestCase.id == item.test_case_id,
    )


#: ``entity_type`` -> (the kind of link, the model whose id the row keeps, its id / name / link target)
_READS: dict[str, tuple[Optional[str], Any, Select]] = {
    "test_case": ("case", ManagedTestCase, _named(ManagedTestCase, ManagedTestCase.title)),
    "test_plan": ("plan", TestPlan, _named(TestPlan)),
    "test_plan_item": ("plan", TestPlanItem, _with_case(TestPlanItem, TestPlanItem.plan_id)),
    "test_plan_run": ("run", TestPlanRun, _named(TestPlanRun)),
    "test_plan_run_item": ("run", TestPlanRunItem, _with_case(TestPlanRunItem, TestPlanRunItem.run_id)),
    "test_strategy": ("strategy", TestStrategy, _named(TestStrategy)),
    "test_baseline": ("baseline", TestBaseline, _named(TestBaseline)),
    "requirement": (
        "requirement", Requirement,
        _named(Requirement, func.concat_ws(" ", Requirement.key, Requirement.title), Requirement.key_norm),
    ),
    "test_case_folder": ("folder", TestCaseFolder, _named(TestCaseFolder, TestCaseFolder.path)),
    "shared_steps": ("shared_steps", SharedStepBlock, _named(SharedStepBlock)),
    "test_suite": ("suite", TestSuite, _named(TestSuite, target=TestSuite.name)),
    "test_environment": (None, TestEnvironment, _named(TestEnvironment)),
    "test_case_field": (None, TestCaseFieldDefinition, _named(TestCaseFieldDefinition)),
    "test_case_template": (None, TestCaseTemplate, _named(TestCaseTemplate)),
}


async def subjects_of(db: AsyncSession, rows: Iterable[Any]) -> dict[tuple[str, uuid.UUID], Subject]:
    """The subject of each ``(entity_type, entity_id)`` in ``rows`` that still exists: at most one read per type."""
    wanted: dict[str, set[uuid.UUID]] = defaultdict(set)
    for row in rows:
        if row.entity_type in _READS:
            wanted[row.entity_type].add(row.entity_id)
    found: dict[tuple[str, uuid.UUID], Subject] = {}
    for entity_type, ids in wanted.items():
        kind, model, statement = _READS[entity_type]
        for entity_id, name, target in (await db.execute(statement.where(model.id.in_(ids)))).all():
            found[(entity_type, entity_id)] = Subject(
                subject_name=name, link_kind=kind, link_id=str(target) if kind and target is not None else None,
            )
    return found
