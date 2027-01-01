"""Issue 1075: a sentence a person reads names a role as the web app does, everywhere in the API.

Issue 983 fixed the shared role check ("Requires at least QA_LEAD role" became
"This needs the QA Lead role or higher ...") and held the modules most requests
pass through to it. Fourteen refusals in other routes and services still
printed the stored value: "Deprecating a duplicate merge loser requires
QA_LEAD or ADMIN", "Only an administrator can give the RELEASE_MANAGER role",
"Requires QA_LEAD or ADMIN" in the tooltip of a switched-off action.

The scan here reads every module under ``app`` and fails on any text that
names a stored role in a sentence. What it does not read is not written for the
person who is refused: docstrings, log lines, the descriptions of the OpenAPI
document, and the errors a programmer gets for calling a function wrongly.
The few texts left are listed with the reason each stays.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from app.core import refusal_wording as wording
from app.models.postgres import UserRole

BACKEND = Path(__file__).resolve().parents[1]
APP = BACKEND / "app"

_STORED_ROLE = re.compile(r"\b(?:" + "|".join(role.value for role in UserRole) + r")\b")
_LOG_METHODS = frozenset({"debug", "info", "warning", "warn", "error", "exception", "critical", "log", "bind"})
#: Keyword arguments whose text goes to the OpenAPI document, not into an answer.
_DOCUMENT_ARGUMENTS = frozenset({"description", "summary", "title", "examples", "example", "openapi_examples"})
#: Raised at a programmer who called a function wrongly; no request reaches them.
_PROGRAMMER_ERRORS = frozenset({"ValueError", "TypeError", "RuntimeError", "AssertionError", "NotImplementedError"})

#: (module, how the text begins) -> why it may name a stored role.
LEFT_AS_STORED = {
    ("app/core/deps.py", "Write below the QA_LEAD role"):
        "the note beside a scope in API_KEY_SCOPES; only the scope names are sent to a client",
    ("app/services/notification/manager.py", "workspace-wide digest requires ADMIN"):
        "the reason stored on a skipped digest delivery, which operators filter by",
}


def _skipped(tree: ast.AST) -> set[int]:
    """The ``id`` of every string node that is not written for the person refused."""
    skipped: set[int] = set()

    def skip(node: ast.AST) -> None:
        skipped.update(id(inner) for inner in ast.walk(node))

    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            first = node.body[0] if node.body else None
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                skip(first.value)
        elif isinstance(node, ast.Call):
            called = node.func
            name = called.attr if isinstance(called, ast.Attribute) else getattr(called, "id", "")
            if name in _LOG_METHODS and isinstance(called, ast.Attribute):
                skip(node)
            if name in _PROGRAMMER_ERRORS:
                skip(node)
            if name in {"CheckConstraint", "text", "Index"}:
                skip(node)  # SQL, where a role is a stored value by definition
            for keyword in node.keywords:
                if keyword.arg in _DOCUMENT_ARGUMENTS:
                    skip(keyword.value)
    return skipped


def stored_roles_in(source: str) -> list[tuple[int, str]]:
    """``(line, text)`` for every text of ``source`` that names a stored role in a sentence."""
    tree = ast.parse(source)
    skipped = _skipped(tree)
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Constant) or not isinstance(node.value, str) or id(node) in skipped:
            continue
        text = node.value.strip()
        # One word is a value ("QA_LEAD" in a set, a column default), not a sentence.
        if " " in text and _STORED_ROLE.search(text):
            found.append((node.lineno, text))
    return found


def test_the_scan_finds_a_stored_role_wherever_a_person_reads_it():
    """Not trusted until it has caught each way the fourteen were written, and passed what it must."""
    caught = [
        'raise HTTPException(status_code=403, detail="Duplicate review requires QA_ENGINEER or higher")',
        'RETIRE_REFUSAL = "This action requires QA_LEAD or ADMIN"',
        'raise ReassignmentError(403, "Reassignment requires QA_LEAD or ADMIN on this project")',
        'blocked_reason = "Requires QA_LEAD or ADMIN"',
        'detail = f"User must have role QA_LEAD on project {project_id} to be a suite owner"',
    ]
    for line in caught:
        assert [found_line for found_line, _ in stored_roles_in(line)] == [1], line

    passed = [
        'LEAD_ROLES = {"QA_LEAD", "ADMIN"}',
        'def f():\n    """Requires QA_LEAD or ADMIN."""',
        'logger.warning("role is not a rank, provisioning VIEWER", role=role)',
        'project_id: str = Query(None, description="Filter by project (ADMIN only)")',
        'raise ValueError("allow_project_key applies only to QA_LEAD and ADMIN")',
        'raise HTTPException(403, detail=role_needed_detail(UserRole.QA_LEAD, to="start a reindex"))',
        'detail = f"Only an administrator can give the {role_label(role)} role"',
    ]
    for line in passed:
        assert stored_roles_in(line) == [], line


def _modules() -> list[Path]:
    return sorted(path for path in APP.rglob("*.py") if "alembic" not in path.parts and "migrations" not in path.parts)


def test_no_sentence_of_the_api_names_a_role_as_it_is_stored():
    modules = _modules()
    assert len(modules) > 400, "the scan is reading the wrong folder"

    problems, used = [], set()
    for path in modules:
        module = path.relative_to(BACKEND).as_posix()
        for line, text in stored_roles_in(path.read_text(encoding="utf-8")):
            allowed = next((key for key in LEFT_AS_STORED if key[0] == module and text.startswith(key[1])), None)
            if allowed:
                used.add(allowed)
            else:
                problems.append(f"{module}:{line}: {text[:110]!r}")

    assert problems == [], (
        "these texts name a role as it is stored; use role_label / role_labels / role_needed_detail from "
        "app.core.refusal_wording:\n" + "\n".join(problems)
    )
    assert used == set(LEFT_AS_STORED), "an entry of LEFT_AS_STORED no longer matches anything: remove it"


def test_roles_are_listed_as_a_person_says_them():
    assert wording.role_labels([UserRole.QA_LEAD]) == "QA Lead"
    assert wording.role_labels([UserRole.QA_LEAD, UserRole.ADMIN]) == "QA Lead or Admin"
    assert wording.role_labels(["RELEASE_MANAGER", "PRODUCT_MANAGER"], last="and") == "Release Manager and Product Manager"
    assert wording.role_labels(
        [UserRole.VIEWER, UserRole.TESTER, UserRole.QA_ENGINEER, UserRole.QA_LEAD, UserRole.ADMIN]
    ) == "Viewer, Tester, QA Engineer, QA Lead or Admin"
    assert wording.role_labels([]) == ""


# ── The sentences themselves, where no other test reads them ────────────────


@pytest.mark.parametrize(
    ("sentence", "says"),
    [
        ("DUPLICATE_REVIEW_ROLE_DETAIL", "This needs the QA Engineer role or higher to review duplicate test cases. "
                                         "Ask an administrator to change your role."),
        ("DEPRECATE_LOSER_ROLE_DETAIL", "This needs the QA Lead role or higher to deprecate the test case that a "
                                        "merge of duplicates leaves out. Ask an administrator to change your role."),
    ],
)
def test_the_duplicate_review_refusals(sentence, says):
    from app.services import duplicate_detection_service

    assert getattr(duplicate_detection_service, sentence) == says


def test_the_feedback_reassignment_and_lifecycle_refusals_name_the_role_and_who_raises_it():
    from app.services import failed_test_reassignment_service, feedback_service, test_case_lifecycle_service

    in_project = "Your role in this project is lower; ask a project QA lead or an administrator to raise it."
    assert feedback_service.CORRECTION_ROLE_DETAIL == (
        "This needs the QA Engineer role or higher to correct an AI analysis. Ask an administrator to change your role."
    )
    assert feedback_service.CORRECTION_PROJECT_ROLE_DETAIL == (
        f"This needs the QA Engineer role or higher in this project to correct an AI analysis. {in_project}"
    )
    assert failed_test_reassignment_service.REASSIGN_ROLE_DETAIL == (
        f"This needs the QA Lead role or higher in this project to reassign a failed test. {in_project}"
    )
    assert test_case_lifecycle_service.RETIRE_REFUSAL == f"This needs the QA Lead role or higher in this project. {in_project}"
    assert test_case_lifecycle_service.REVIEW_REFUSAL == (
        f"This needs the QA Engineer role or higher in this project to review test cases. {in_project}"
    )
    assert test_case_lifecycle_service.RETIRE_BLOCKED_REASON == "Needs the QA Lead role or higher in this project"
    for sentence in (
        feedback_service.CORRECTION_ROLE_DETAIL, feedback_service.CORRECTION_PROJECT_ROLE_DETAIL,
        failed_test_reassignment_service.REASSIGN_ROLE_DETAIL, test_case_lifecycle_service.RETIRE_REFUSAL,
        test_case_lifecycle_service.REVIEW_REFUSAL,
    ):
        assert wording.is_role_refusal(sentence)
