"""A project can keep its failures out of the shared model's training data.

The failure-classification model is one model for the whole instance, trained
on error messages from every project. A project whose failure text must not
inform a model other teams use had no way to say so.
"""
from __future__ import annotations

import inspect
import re

from app.models.postgres import Project
from app.models.schemas import ProjectResponse, ProjectUpdate
from app.services import project_export_entities
from app.services.ml import trainer

EXCLUSION = re.compile(
    r"AND NOT EXISTS \(\s*SELECT 1 FROM projects p\s*"
    r"WHERE p\.id = tr\.project_id AND p\.exclude_from_model_training\s*\)"
)


def _training_queries() -> list[str]:
    source = inspect.getsource(trainer._gather_training_data)
    return [q for q in re.findall(r'text\("""(.*?)"""\)', source, flags=re.S) if "error_message" in q]


def test_both_queries_that_read_failure_text_leave_an_excluded_project_out():
    queries = _training_queries()
    assert len(queries) == 2, "the human-label and the pseudo-label query"
    for query in queries:
        assert "JOIN test_runs tr ON tr.id = tc.test_run_id" in query
        assert EXCLUSION.search(query), query[:200]


def test_the_exclusion_applies_to_every_human_label_not_only_the_corrections():
    """`a OR b AND c` would have excluded only corrections: the two ratings are bracketed."""
    human = next(q for q in _training_queries() if "FROM ai_feedback fb" in q)
    where = human[human.index("WHERE"):human.index("ORDER BY")]
    assert re.search(r"WHERE \(fb\.rating = 'correct'\s+OR \(fb\.rating = 'incorrect' AND "
                     r"fb\.corrected_category IS NOT NULL\)\)\s+AND NOT EXISTS", where), where


def test_the_setting_defaults_to_off_and_can_be_set_and_cleared_through_the_api():
    column = Project.__table__.c.exclude_from_model_training
    assert column.nullable is False and str(column.server_default.arg) == "false"
    assert ProjectUpdate().model_dump(exclude_none=True) == {}
    assert ProjectUpdate(exclude_from_model_training=True).model_dump(exclude_none=True) == {
        "exclude_from_model_training": True,
    }
    assert ProjectUpdate(exclude_from_model_training=False).model_dump(exclude_none=True) == {
        "exclude_from_model_training": False,
    }
    assert "exclude_from_model_training" in ProjectResponse.model_fields
    assert ProjectResponse.model_fields["exclude_from_model_training"].default is False


def test_an_exported_project_keeps_the_choice():
    assert "exclude_from_model_training" in project_export_entities.PROJECT_ROW_COLUMNS
