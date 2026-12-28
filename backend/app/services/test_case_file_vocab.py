"""Files on test cases: their flag, limits and sentences (TM-6 L4). Pure.

The types, the size limit and the way a file is sent back are those of the
files on a result (``test_evidence_vocab``).
"""
from __future__ import annotations

from typing import Any, Iterable

from app.services import test_evidence_vocab

FLAG = "test_case_files"

#: The most files on one test case: as many as on one result.
FILES_MAX = test_evidence_vocab.FILES_MAX

#: Every file's key starts with this, then its project: ``test-case-files/<project>/<file>``.
PREFIX = "test-case-files/"

OFF = "Files on test cases are off for this project."
NEEDS_PROJECT = "Choose a project: a test case's files are kept per project."
NOT_FOUND = "This file is no longer kept."
UNKNOWN = "A file was not found in this project. Attach it again."
TOO_MANY = "A test case has at most {limit} files."


def project_prefix(project_id: object) -> str:
    return f"{PREFIX}{project_id}/"


def ids_of(value: Any) -> list[str]:
    """The ids a case or a version names, each once, in order."""
    return list(dict.fromkeys(str(item) for item in value)) if isinstance(value, list) else []


def ids_in(lists: Iterable[Any]) -> set[str]:
    return {file_id for value in lists for file_id in ids_of(value)}
