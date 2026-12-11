"""Which rows may be used to train a shared model.

A project can set ``exclude_from_model_training``. Every reader that turns
stored failures into training data (the classifier's trainer, the flaky
model's trainer and the fine-tuning exporter) leaves that project out. The
trainer's two raw SQL queries carry the same condition as text.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import ColumnElement, exists, select
from sqlalchemy.orm import InstrumentedAttribute

from app.models.postgres import Project, TestCase, TestRun


def training_allows_case() -> ColumnElement[bool]:
    """True for a ``TestCase`` whose project has not opted out."""
    return ~exists(
        select(1)
        .select_from(TestRun)
        .join(Project, Project.id == TestRun.project_id)
        .where(TestRun.id == TestCase.test_run_id, Project.exclude_from_model_training.is_(True))
    )


def training_allows_project(project_id_column: InstrumentedAttribute[Any]) -> ColumnElement[bool]:
    """True where ``project_id_column`` names a project that has not opted out."""
    return project_id_column.notin_(
        select(Project.id).where(Project.exclude_from_model_training.is_(True))
    )
