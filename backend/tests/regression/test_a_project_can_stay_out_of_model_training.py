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


# ── the other readers: the fine-tuning exporter and the flaky model ──────────

import uuid  # noqa: E402

import pytest  # noqa: E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.dialects.postgresql import JSONB  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402
from sqlalchemy.ext.compiler import compiles  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402
from sqlalchemy.schema import CreateTable  # noqa: E402

from app.models.postgres import TestCase, TestRun  # noqa: E402
from app.services.ml import flaky_confidence, training_scope  # noqa: E402
from app.services.training import exporter  # noqa: E402


@compiles(JSONB, "sqlite")
def _jsonb_on_sqlite(_type, _compiler, **_kw):
    return "JSON"


@pytest.fixture
async def two_projects():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:", poolclass=StaticPool, connect_args={"check_same_thread": False},
    )
    tables = [Project.__table__, TestRun.__table__, TestCase.__table__]
    async with engine.begin() as conn:
        for table in tables:  # the tables alone: one index uses NULLS LAST, which SQLite refuses
            await conn.execute(CreateTable(table))
    async with async_sessionmaker(engine, expire_on_commit=False)() as db:
        shared = Project(id=uuid.uuid4(), name="shared", slug="shared")
        private = Project(id=uuid.uuid4(), name="private", slug="private", exclude_from_model_training=True)
        db.add_all([shared, private])
        await db.flush()
        cases = {}
        for project in (shared, private):
            run = TestRun(id=uuid.uuid4(), project_id=project.id, build_number="1")
            db.add(run)
            await db.flush()
            case = TestCase(id=uuid.uuid4(), test_run_id=run.id, test_name=f"{project.slug}-test",
                            test_fingerprint=project.slug, status="FAILED", error_message="boom")
            db.add(case)
            cases[project.slug] = case
        await db.commit()
        yield db, shared, private, cases
    await engine.dispose()


async def test_only_the_cases_of_projects_that_did_not_opt_out_may_train(two_projects):
    db, shared, private, cases = two_projects
    allowed = (await db.execute(select(TestCase.test_name).where(training_scope.training_allows_case()))).scalars().all()
    assert allowed == ["shared-test"]

    private.exclude_from_model_training = False
    await db.commit()
    allowed = (await db.execute(select(TestCase.test_name).where(training_scope.training_allows_case()))).scalars().all()
    assert sorted(allowed) == ["private-test", "shared-test"]


async def test_a_project_column_is_filtered_the_same_way(two_projects):
    db, shared, private, _ = two_projects
    allowed = (await db.execute(
        select(Project.slug).where(training_scope.training_allows_project(Project.id))
    )).scalars().all()
    assert allowed == ["shared"]


def test_every_export_query_that_reads_failure_text_is_scoped():
    source = inspect.getsource(exporter.TrainingDataExporter)
    assert source.count("TestCase.error_message.isnot(None),") == 4
    assert source.count("TestCase.error_message.isnot(None),\n                        training_allows_case(),") == 4
    reasoning = inspect.getsource(exporter.TrainingDataExporter._export_reasoning)
    assert '.where(Defect.resolution_status == "RESOLVED", training_allows_case())' in reasoning


def test_the_flaky_model_reads_no_decision_from_an_excluded_project():
    source = inspect.getsource(flaky_confidence._gather_flaky_training_data)
    assert "training_allows_project(FlakyQuarantineRequest.project_id)" in source


# ── the metadata names the projects a model's samples came from ──────────────

import json  # noqa: E402
from datetime import datetime, timezone  # noqa: E402
from types import SimpleNamespace  # noqa: E402


class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return self._rows


class _GatherSession:
    """Answers the human-label, pseudo-label and history queries, in that order."""

    def __init__(self, human, pseudo):
        self._answers = [_Rows(human), _Rows(pseudo), _Rows([])]
        self.statements: list[str] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False

    async def execute(self, statement, *_args, **_kwargs):
        self.statements.append(str(statement))
        return self._answers.pop(0)


def _sample_row(project, **extra):
    return SimpleNamespace(
        tc_id=uuid.uuid4(), error_message="TimeoutError: waited 30s", duration_ms=1200, severity="normal",
        failure_category="INFRASTRUCTURE", run_pass_rate=90.0, total_tests=10, run_failed_tests=1,
        run_started_at=datetime(2026, 12, 1, tzinfo=timezone.utc), project_id=project, **extra,
    )


async def test_the_gather_counts_samples_per_project(monkeypatch):
    alpha, beta = uuid.uuid4(), uuid.uuid4()
    human = [_sample_row(alpha, rating="correct", corrected_category=None, feedback_source="manual"),
             _sample_row(alpha, rating="correct", corrected_category=None, feedback_source="manual")]
    pseudo = [_sample_row(beta, confidence_score=95)]
    session = _GatherSession(human, pseudo)
    monkeypatch.setattr("app.db.postgres.AsyncSessionLocal", lambda: session)
    trainer._LAST_GATHER_BY_PROJECT["stale"] = 7

    samples, labels, _provenances = await trainer._gather_training_data()

    assert len(samples) == 3 and labels == ["INFRASTRUCTURE"] * 3
    assert dict(trainer._LAST_GATHER_BY_PROJECT) == {str(alpha): 2, str(beta): 1}
    assert all("tr.project_id AS project_id" in statement for statement in session.statements[:2])


async def test_the_model_metadata_lists_the_contributing_projects(monkeypatch, tmp_path):
    pytest.importorskip("sklearn")
    pytest.importorskip("joblib")
    from app.core.config import settings
    from tests.test_ml_label_integrity import _separable_pool

    samples, labels, provenances = _separable_pool(n_human=300, n_pseudo=0)

    async def gather():
        trainer._LAST_GATHER_BY_PROJECT.clear()
        trainer._LAST_GATHER_BY_PROJECT.update({"project-b": 100, "project-a": 200})
        return samples, labels, provenances

    monkeypatch.setattr(trainer, "_gather_training_data", gather)
    monkeypatch.setattr(settings, "ML_MODEL_DIR", str(tmp_path))

    result = await trainer.train_classifier()

    assert result["status"] == "trained", result
    meta = json.loads((tmp_path / "training_metadata.json").read_text())
    assert meta["contributing_projects"] == {"project-a": 200, "project-b": 100}
