"""TM-2 E4, TM-4 A2: the background export's vocabulary, the table's CHECK constraints and its migrations say the same.

A kind, format or status added to ``test_case_export_job_vocab`` and not to the constraints is refused by
PostgreSQL at the first insert, in production; these tests refuse it here.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.core.test_library_vocab import EXPORT_V2_FORMATS
from app.models.postgres import TestCaseExportJob
from app.services import test_case_export_job_vocab as vocab
from app.services import test_management_audit_export as audit_export
from app.services.test_management_data_export import DATA_EXPORT_FORMATS, DATA_EXPORT_MAX_ROWS

VERSIONS = Path(__file__).resolve().parents[1] / "migrations" / "versions"
MIGRATION = VERSIONS / "0283_test_case_export_jobs.py"
#: Replaces the kind constraint: the audit trail became a kind of export.
AUDIT_MIGRATION = VERSIONS / "0316_audit_trail_export_jobs.py"
EXPECTED = {
    "ck_tcej_kind": ("kind", vocab.JOB_KINDS),
    "ck_tcej_format": ("format", vocab.ALL_FORMATS),
    "ck_tcej_status": ("status", vocab.JOB_STATUSES),
}


def _listed(sql: str) -> tuple[str, list[str]]:
    column, values = re.fullmatch(r"\s*(\w+) IN \((.*)\)\s*", sql, re.S).groups()
    return column, re.findall(r"'([^']+)'", values)


def _model_checks() -> dict[str, str]:
    return {c.name: str(c.sqltext) for c in TestCaseExportJob.__table__.constraints if (c.name or "").startswith("ck_")}


def _migration_checks() -> dict[str, str]:
    source = MIGRATION.read_text(encoding="utf-8")
    found = {name: sql for sql, name in re.findall(r'CheckConstraint\(\s*"([^"]+)",\s*name="(ck_tcej_\w+)"', source)}
    upgraded = AUDIT_MIGRATION.read_text(encoding="utf-8").split("def downgrade")[0]
    (kinds,) = re.findall(r'create_check_constraint\("ck_tcej_kind", TABLE, "([^"]+)"\)', upgraded)
    assert "ck_tcej_kind" in found
    return {**found, "ck_tcej_kind": kinds}


@pytest.mark.parametrize("checks", [_model_checks, _migration_checks], ids=["model", "migration"])
def test_the_check_constraints_list_exactly_the_vocabulary(checks) -> None:
    found = checks()
    assert set(found) == set(EXPECTED)
    for name, (column, values) in EXPECTED.items():
        assert _listed(found[name]) == (column, list(values)), name


def test_the_one_live_job_index_covers_exactly_the_live_statuses() -> None:
    index = next(i for i in TestCaseExportJob.__table__.indexes if i.name == "uq_tcej_one_live")
    where = str(index.dialect_options["postgresql"]["where"])
    assert index.unique and [c.name for c in index.columns] == ["requested_by_id", "project_id"]
    assert sorted(re.findall(r"'([^']+)'", where)) == sorted(vocab.LIVE_STATUSES)
    assert "uq_tcej_one_live" in MIGRATION.read_text(encoding="utf-8")


def test_every_format_has_a_media_type_an_extension_and_a_kind_that_writes_it() -> None:
    assert vocab.JOB_FORMATS == {
        "cases": tuple(EXPORT_V2_FORMATS), "history": tuple(DATA_EXPORT_FORMATS),
        "audit": tuple(audit_export.AUDIT_EXPORT_FORMATS),
    }
    assert set(audit_export.MEDIA_TYPES) == set(vocab.AUDIT_FORMATS)
    assert set(vocab.MEDIA_TYPES) == set(vocab.EXTENSIONS) == set(vocab.ALL_FORMATS)
    assert set(vocab.FILE_STEMS) == set(vocab.ROW_NOUNS) == set(vocab.DIRECT_MAX_ROWS) == set(vocab.JOB_KINDS)
    # A stored value fits its column.
    columns = TestCaseExportJob.__table__.columns
    assert max(map(len, vocab.JOB_KINDS)) <= columns["kind"].type.length
    assert max(map(len, vocab.ALL_FORMATS)) <= columns["format"].type.length
    assert max(map(len, vocab.JOB_STATUSES)) <= columns["status"].type.length
    assert max(map(len, vocab.ERROR_SENTENCES)) <= columns["error_code"].type.length


def test_a_job_holds_more_than_a_direct_export_and_the_limits_are_the_documented_ones() -> None:
    assert DATA_EXPORT_MAX_ROWS == 50_000
    assert vocab.DIRECT_MAX_ROWS == {"cases": 10_000, "history": 50_000, "audit": 50_000}
    assert audit_export.AUDIT_EXPORT_MAX_ROWS == 50_000
    assert vocab.JOB_MAX_ROWS == 100_000 > max(vocab.DIRECT_MAX_ROWS.values())
    assert (vocab.EXPORT_TTL_HOURS, vocab.DOWNLOAD_TICKET_SECONDS, vocab.REDISPATCH_MAX) == (24, 60, 3)


def test_a_refusal_carries_a_code_a_sentence_and_the_numbers_a_client_acts_on() -> None:
    counted = vocab.too_large("export_too_large", "history", 61_234, 50_000)
    assert counted == {
        "code": "export_too_large", "rows": 61_234, "limit": 50_000,
        "message": (
            "61,234 versions match: a direct export holds at most 50,000. Export them in the background "
            "(Export on the Test cases page, or testlookup cases export --background), or narrow the filters."
        ),
    }
    audit = vocab.too_large("export_too_large", "audit", 61_234, 50_000)
    assert audit["message"] == (
        "61,234 audit entries match: a direct export holds at most 50,000. Export them in the background from the "
        "Audit tab, or narrow the dates or the filters."
    ), "neither the Test cases page nor the cases command starts it"
    uncounted = vocab.too_large("export_too_large", "cases", None, 10_000)
    assert "rows" not in uncounted and uncounted["limit"] == 10_000
    assert uncounted["message"].startswith("More than 10,000 cases match: a direct export holds at most 10,000.")
    assert vocab.error_detail("format_invalid", noun="cases", formats="xlsx-v2, csv, json") == {
        "code": "format_invalid", "message": "An export of cases is written as one of: xlsx-v2, csv, json."}
    # Every sentence is filled by the values its callers pass: none is left with a brace.
    for code, template in vocab.ERROR_SENTENCES.items():
        fields = set(re.findall(r"{(\w+)}", template))
        assert fields <= {"count", "noun", "limit", "kind", "formats", "error_type"}, code
