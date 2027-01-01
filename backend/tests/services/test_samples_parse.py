"""Issues 638, 639, 640: every report in ``samples/`` lands on its parser and holds what the README says.

A new sample needs a row here and one in ``samples/README.md``.
"""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import pytest

from app.routers.ingest import _detect_format
from app.worker.tasks import _parse_file_to_results

SAMPLES = Path(__file__).resolve().parents[3] / "samples"

#: path -> (format, results by status)
CASES = {
    "junit/auth-suite.xml": ("junit", {"PASSED": 3, "FAILED": 2, "SKIPPED": 1}),
    "junit/payment-suite.xml": ("junit", {"PASSED": 6, "FAILED": 1, "BROKEN": 1}),
    "allure/allure-results.json": ("allure", {"PASSED": 2, "FAILED": 1, "BROKEN": 1}),
    "cypress/cypress-results.json": ("cypress", {"PASSED": 3, "FAILED": 1, "SKIPPED": 1}),
    "playwright/playwright-results.json": ("playwright", {"PASSED": 3, "FAILED": 1}),
    "pytest/pytest-results.json": ("pytest", {"PASSED": 3, "FAILED": 1, "BROKEN": 1, "SKIPPED": 2}),
    "nunit/nunit3-results.xml": ("nunit", {"PASSED": 3, "FAILED": 1, "BROKEN": 1, "SKIPPED": 1}),
}


@pytest.mark.parametrize("path", CASES)
def test_a_sample_is_detected_and_parsed(path):
    fmt, statuses = CASES[path]
    content = (SAMPLES / path).read_bytes()
    assert _detect_format(Path(path).name, content) == fmt
    results = _parse_file_to_results(content.decode("utf-8"), fmt, Path(path).name, "run-1")
    assert Counter(r["status"].upper() for r in results) == statuses
    assert all(r["test_name"] for r in results)


@pytest.mark.parametrize("path", CASES)
def test_the_readme_row_gives_the_same_counts(path):
    """The "Failures" column starts with the failed tests and names the errors after a plus."""
    _fmt, statuses = CASES[path]
    readme = (SAMPLES / "README.md").read_text(encoding="utf-8")
    (row,) = re.findall(rf"^\| `{re.escape(path)}` \|[^|]+\| (\d+) \| ([^|]+) \|", readme, re.MULTILINE)
    assert int(row[0]) == sum(statuses.values())
    assert int(row[1].split()[0]) == statuses["FAILED"]
    named = dict((word, int(n)) for n, word in re.findall(r"(\d+) (broken|error|skipped|pending)", row[1]))
    assert named.get("broken", 0) + named.get("error", 0) == statuses.get("BROKEN", 0)
    assert named.get("skipped", 0) + named.get("pending", 0) == statuses.get("SKIPPED", 0)


def test_every_sample_report_has_a_case():
    shipped = {
        p.relative_to(SAMPLES).as_posix()
        for p in SAMPLES.rglob("*")
        if p.is_file() and p.parent != SAMPLES and "email-reports" not in p.parts
    }
    assert shipped == set(CASES)
