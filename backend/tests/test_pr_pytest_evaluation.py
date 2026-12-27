"""Receipts stay bound to one run, eligible historical changes and measured checks."""

from uuid import uuid4

import pytest

from app.services.change_source import ChangedFile
from app.services.generated_test_files import CheckResults
from app.services.pytest_author_jobs import source_samples
from tests.pr_pytest_evaluation import Score, score
from tests.services.test_pr_draft_context import example

PLAN = {
    "prompt": "v1",
    "samples": [
        {"pr": 1, "head": "a", "python_changes": 1},
        {"pr": 2, "head": "b", "python_changes": 0},
    ],
}


def row(**change):
    return Score.model_validate(
        dict(
            run_id=uuid4(),
            case_id=uuid4(),
            pr=1,
            head="a",
            prompt="v1",
            outcome="proposed",
        )
        | change
    )


def test_measure_only_complete_cases():
    assert score(PLAN, [])["pass_rate_percent"] is None
    run = uuid4()
    checks = CheckResults(
        discovery="passed",
        stability="passed",
        mutation="passed",
        added_value="passed",
        caught=["M1"],
        additional=["M1"],
    )
    data = score(
        PLAN,
        [
            row(run_id=run, checks=checks),
            row(run_id=run, checks=checks.model_copy(update={"stability": "failed"})),
            row(run_id=run, checks=CheckResults()),
            row(run_id=run, outcome="abstained"),
            row(run_id=run, outcome="failed"),
        ],
    )
    assert data["fully_measured"] == 2 and data["pass_rate_percent"] == 50
    assert data["abstained"] == data["author_errors"] == data["incomplete_checks"] == 1
    assert data["eligible_prs"] == 1 and data["historical_prs"] == 2


@pytest.mark.parametrize(
    "fields",
    [
        {"pr": 2, "head": "b"},
        {"prompt": "old"},
        {"head": "x"},
        {"outcome": "abstained", "checks": CheckResults()},
    ],
)
def test_refuse_unrelated_evidence(fields):
    with pytest.raises(ValueError):
        score(PLAN, [row(**fields)])


def test_no_duplicates_or_mixed_runs():
    first = row()
    for second in (first, row()):
        with pytest.raises(ValueError):
            score(PLAN, [first, second])


def test_fixture_selection_excludes_omitted_or_oversized_text_and_test_only_changes():
    files = (
        ChangedFile(path="tests/conftest.py", content="def cart(): pass"),
        ChangedFile(path="backend/tests/test_total.py", patch="example"),
        ChangedFile(path="lib.py", patch="new behaviour"),
        ChangedFile(path="other.py", patch="x" * 8193),
        ChangedFile(path="exclude.py", omitted="limit", patch="hidden"),
    )
    changes, examples = source_samples(example(files=files))
    assert changes == [("lib.py", "new behaviour")] and len(examples) == 2
    assert not source_samples(example(files=files[:2]))[0]
