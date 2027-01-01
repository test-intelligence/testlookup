"""TM-1 I3, I7: the vocabulary of imports, the tables' CHECK constraints and migrations 0318, 0320 and 0322 say the same.

A kind, status or outcome added to ``test_case_import_job_vocab`` and not to the constraints is refused by
PostgreSQL at the first insert, in production; these tests refuse it here.
"""
from __future__ import annotations

import re
import string
from pathlib import Path

import pytest

from app.core import test_library_vocab as library
from app.models.postgres import TestCaseImport as Import, TestCaseImportRow as Row
from app.services import test_case_import_file as reader
from app.services import test_case_import_job_vocab as vocab
from app.services.test_case_lifecycle_service import RETIRED_STATES
from app.worker import test_case_import_runner as runner

VERSIONS = Path(__file__).resolve().parents[1] / "migrations" / "versions"
MIGRATION = VERSIONS / "0318_test_case_imports.py"
#: Each replaces the CHECK of ``format``: ``gherkin`` and then ``xml`` came after the table.
FORMATS_MIGRATIONS = (VERSIONS / "0320_test_case_import_gherkin.py", VERSIONS / "0322_test_case_import_xml.py")
_REPLACES = r'create_check_constraint\("(ck_\w+)", TABLE, "([^"]*)"\)'
EXPECTED = {
    "ck_tci_kind": ("kind", vocab.KINDS),
    "ck_tci_status": ("status", vocab.STATUSES),
    "ck_tci_format": ("format", vocab.FORMATS),
    "ck_tci_mode": ("mode", vocab.MODES),
    "ck_tcir_outcome": ("outcome", vocab.ROW_OUTCOMES),
    "ck_tcir_undo_outcome": ("undo_outcome", vocab.UNDO_OUTCOMES),
}


def _model_checks() -> dict[str, str]:
    return {
        c.name: str(c.sqltext) for table in (Import.__table__, Row.__table__) for c in table.constraints
        if (c.name or "").startswith("ck_")
    }


def _migration_checks() -> dict[str, str]:
    source = MIGRATION.read_text(encoding="utf-8")
    found = re.findall(r'CheckConstraint\(\s*((?:"[^"]*"\s*)+),\s*name="(ck_\w+)"', source)
    checks = {name: "".join(re.findall(r'"([^"]*)"', sql)) for sql, name in found}
    for migration in FORMATS_MIGRATIONS:                   # in the order they are applied: the last one stands
        upgrade, downgrade = migration.read_text(encoding="utf-8").split("def downgrade")
        [(name, sql)] = re.findall(_REPLACES, upgrade)
        [(back_name, back)] = re.findall(_REPLACES, downgrade)
        assert name == back_name == "ck_tci_format"
        # Taking a migration back leaves the list it found.
        assert _values(back) == _values(checks[name]), migration.name
        assert set(_values(sql)) - set(_values(back)) and set(_values(back)) < set(_values(sql)), migration.name
        checks[name] = sql
    return checks


def _values(sql: str) -> list[str]:
    return sorted(re.findall(r"'([^']+)'", sql))


@pytest.mark.parametrize("checks", [_model_checks, _migration_checks], ids=["model", "migration"])
def test_the_check_constraints_list_exactly_the_vocabulary(checks) -> None:
    found = checks()
    undoes = found.pop("ck_tci_undoes")
    assert undoes == "(kind = 'undo') = (undoes_id IS NOT NULL)"
    assert set(found) == set(EXPECTED)
    for name, (column, values) in EXPECTED.items():
        listed = re.fullmatch(r"\s*(\w+) IN \((.*)\)\s*", found[name], re.S)
        assert listed is not None, name
        assert (listed.group(1), sorted(re.findall(r"'([^']+)'", listed.group(2)))) == (column, sorted(values)), name


def test_one_job_at_a_time_covers_exactly_the_live_statuses() -> None:
    index = next(i for i in Import.__table__.indexes if i.name == "uq_tci_one_live")
    where = str(index.dialect_options["postgresql"]["where"])
    assert index.unique and [c.name for c in index.columns] == ["project_id"]
    assert sorted(re.findall(r"'([^']+)'", where)) == sorted(vocab.LIVE_STATUSES)
    [migrated] = re.findall(r'"uq_tci_one_live".*?text\("([^"]+)"\)', MIGRATION.read_text(encoding="utf-8"), re.S)
    assert migrated == where


def test_a_stored_value_fits_its_column() -> None:
    imports, rows = Import.__table__.columns, Row.__table__.columns
    for column, values in (
        (imports["kind"], vocab.KINDS), (imports["status"], vocab.STATUSES), (imports["format"], vocab.FORMATS),
        (imports["mode"], vocab.MODES), (imports["error_code"], vocab.SENTENCES), (rows["outcome"], vocab.ROW_OUTCOMES),
        (rows["undo_outcome"], vocab.UNDO_OUTCOMES),
    ):
        assert max(map(len, values)) <= column.type.length, column.name


def test_the_limits_are_the_documented_ones_and_above_the_direct_import() -> None:
    mib = 1024 * 1024
    assert (vocab.JOB_MAX_ROWS, vocab.JOB_MAX_BYTES, vocab.JOB_MAX_XLSX_UNCOMPRESSED) == (50_000, 50 * mib, 200 * mib)
    assert vocab.JOB_MAX_ROWS > library.IMPORT_MAX_ROWS and vocab.JOB_MAX_BYTES > library.IMPORT_MAX_BYTES
    assert (runner.LIMITS.rows, runner.LIMITS.expanded) == (vocab.JOB_MAX_ROWS, vocab.JOB_MAX_XLSX_UNCOMPRESSED)
    assert (reader.DIRECT.rows, reader.DIRECT.expanded) == (library.IMPORT_MAX_ROWS, library.IMPORT_MAX_XLSX_UNCOMPRESSED)
    assert (runner.LIMITS.feature_bytes, runner.LIMITS.feature_text) == (5 * mib, vocab.JOB_MAX_BYTES)
    assert (reader.DIRECT.feature_bytes, reader.DIRECT.feature_text) == (mib, library.IMPORT_MAX_BYTES)
    said = {"file_too_large": "50 MB", "too_many_rows": "50,000 rows", "workbook_too_large": "200 MB",
            "feature_too_large": "5 MB", "feature_too_much_text": "50 MB"}
    assert all(limit in vocab.SENTENCES[code] for code, limit in said.items())


def test_a_job_ends_its_turn_before_the_janitor_or_the_worker_would_end_it() -> None:
    from app.worker.celery_app import celery_app

    assert vocab.TURN_SECONDS < celery_app.conf.task_soft_time_limit <= celery_app.conf.task_time_limit
    assert vocab.STALE_MINUTES * 60 >= vocab.TURN_SECONDS       # a live worker reports after each batch
    # A worker killed by the hard limit must not find its message delivered again while the job runs elsewhere.
    assert celery_app.conf.task_time_limit < celery_app.conf.broker_transport_options["visibility_timeout"]


def test_the_direct_limits_name_the_way_out() -> None:
    for text in (library.IMPORT_TOO_LARGE, library.IMPORT_TOO_MANY_ROWS, library.IMPORT_XLSX_TOO_BIG,
                 library.IMPORT_FEATURE_TOO_LARGE, library.IMPORT_FEATURE_TOO_MUCH_TEXT):
        assert reader.too_large(text) == {"code": "import_too_large", "message": text}
        assert "Import it in the background" in text and "cases import --background" in text


def test_every_sentence_is_one_and_fills_in() -> None:
    values = {"detail": "The file has no Title column.", "error_type": "TimeoutError"}
    for code, text in vocab.SENTENCES.items():
        fields = {name for _, name, _, _ in string.Formatter().parse(text) if name}
        assert fields <= set(values), code
        said = vocab.sentence(code, **{name: values[name] for name in fields})
        assert (said[0].isupper() or code == "outcome_invalid") and said.endswith("."), code
        assert vocab.error_detail(code, **{name: values[name] for name in fields}) == {"code": code, "message": said}
    assert set(vocab.ROW_NOT_REACHED) == {vocab.CANCELLED, vocab.FAILED}
    assert set(vocab.FINAL_STATUSES) | set(vocab.LIVE_STATUSES) | {vocab.CHECKED} == set(vocab.STATUSES)
    assert "deprecated" in RETIRED_STATES


@pytest.mark.parametrize(("count", "said"), [(1, "1 test case"), (2, "2 test cases"), (12_345, "12,345 test cases")])
def test_a_count_of_cases_in_words(count: int, said: str) -> None:
    assert vocab.cases_text(count) == said


def test_the_message_is_what_the_task_takes() -> None:
    """Celery checks a task's arguments inside ``apply_async``: bind what is sent to the real task here."""
    import inspect
    import uuid

    from app.worker.tasks import import_test_cases_job, sweep_test_case_import_jobs

    job_id = uuid.uuid4()
    bound = inspect.signature(import_test_cases_job.run).bind(**runner.task_payload(job_id))
    assert bound.arguments == {"job_id": str(job_id)}
    inspect.signature(sweep_test_case_import_jobs.run).bind()
