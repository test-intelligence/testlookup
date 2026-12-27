"""Test file contracts do not execute untrusted Python."""

import pytest
from pydantic import ValidationError

from app.services.generated_test_files import CheckResults, Review, validate_source

PATH = "tests/unit/test_tax.py"
SRC = "def test_tax():\n    assert tax(10) == 1\n"


@pytest.mark.parametrize(
    "path",
    [
        "test_x.py",
        "tests/../test_x.py",
        "tests//test_x.py",
        "tests/test_x.py/extra",
        "tests/conftest.py",
        "tests/.hidden/test_x.py",
        "/tests/test_tax.py",
        "tests\\test_tax.py",
        "tests/test_x.py\x00",
    ],
)
def test_reject_unsafe_targets(path):
    with pytest.raises(ValueError):
        validate_source(path, SRC)


@pytest.mark.parametrize(
    "src", ["  ", "x\x00", "é" * 32769, "#\u202e", "fixture@example.invalid"]
)
def test_reject_sensitive_or_oversize_source(src):
    with pytest.raises(ValueError):
        validate_source(PATH, src)


def test_identity_binds_exact_path_and_bytes():
    assert (
        len(
            {
                validate_source(PATH, SRC),
                validate_source(PATH, SRC + "\n"),
                validate_source("tests/test_tax.py", SRC),
            }
        )
        == 3
    )
    assert not CheckResults().passed()


@pytest.mark.parametrize(
    "extra",
    [{"checks": {}}, {"content": SRC}, {"digest": "0" * 64}, {"revision": True}],
)
def test_cannot_supply_code_or_a_verdict_on_accept(extra):
    with pytest.raises(ValidationError):
        Review.model_validate({"revision": 2, "action": "accept"} | extra)


@pytest.mark.parametrize(
    "extra",
    [
        {"mutation": "passed"},
        {"added_value": "passed"},
        {"additional": ["M1"]},
        {"caught": ["M2"], "missed": ["M2"]},
        {"missed": ["raw output"]},
    ],
)
def test_refuse_inconsistent_or_unbounded_findings(extra):
    with pytest.raises(ValidationError):
        CheckResults.model_validate(extra)


@pytest.mark.parametrize(
    "action", ["confirm_bug", "confirm_with_defect", "dismiss_bug"]
)
def test_decisions_cannot_inject_a_citation_verdict_or_defect(action):
    for field in ("citation", "defect_id", "base_result", "content", "decision"):
        with pytest.raises(ValidationError):
            Review.model_validate({"action": action, "revision": 2, field: "untrusted"})


def test_possible_bug_cannot_become_passing_evidence():
    from uuid import uuid4
    from app.services.pytest_bug_reports import Report

    report = Report(citation=uuid4(), base_result="passed")
    failure = CheckResults(discovery="passed", stability="failed", bug=report)
    encoded = failure.model_dump(mode="json")
    assert not CheckResults.model_validate(encoded).passed()
    for field in ("discovery", "stability", "mutation", "added_value"):
        with pytest.raises(ValidationError):
            CheckResults.model_validate(
                encoded | {field: "not_checked" if field == "discovery" else "passed"}
            )
