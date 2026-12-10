"""Commit authors stored under a per-project pseudonym.

A commit's author is a person's name, often someone with no account here. A
project can choose to keep the attribution ("the same author changed three of
the failing files") without the name: ``projects.pseudonymise_commit_authors``.

The pseudonym is ``Author`` plus eight hex characters of a keyed hash of the
project id and the name. Keyed with ``APP_SECRET_KEY``, so it cannot be
reversed by hashing a list of names without the key; scoped to the project, so
the same person has different pseudonyms in two projects and cannot be
followed across them; and stable within a project, so the ranking that counts
an author's overlapping commits still works.
"""
from __future__ import annotations

import hashlib
import hmac
import uuid
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

PREFIX = "Author "


def pseudonym(project_id: uuid.UUID | str, author: str) -> str:
    """The stored stand-in for ``author`` in ``project_id``. A value that is already one is returned as it is."""
    from app.core.config import settings

    name = str(author).strip()
    if is_pseudonym(name):
        return name
    key = hashlib.sha256(("commit-author-pseudonym:" + settings.APP_SECRET_KEY).encode("utf-8")).digest()
    digest = hmac.new(key, f"{project_id}:{name.casefold()}".encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{PREFIX}{digest[:8]}"


def is_pseudonym(value: Optional[str]) -> bool:
    if not value or not value.startswith(PREFIX):
        return False
    tail = value[len(PREFIX):]
    return len(tail) == 8 and all(c in "0123456789abcdef" for c in tail)


def apply(project_id: uuid.UUID | str, commits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A copy of ``commits`` with every author replaced by its pseudonym; a commit without one is unchanged."""
    return [
        {**commit, "author": pseudonym(project_id, commit["author"])} if commit.get("author") else dict(commit)
        for commit in commits
    ]


async def enabled_for(db: AsyncSession, project_id: Optional[uuid.UUID]) -> bool:
    """Whether the project stores commit authors under a pseudonym."""
    from app.models.postgres import Project

    if project_id is None:
        return False
    value = (
        await db.execute(select(Project.pseudonymise_commit_authors).where(Project.id == project_id))
    ).scalar_one_or_none()
    return value is True
