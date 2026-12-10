"""Bounded re-scrub of test names stored before names were scrubbed at ingest.

Test names are now stored without the credentials a parametrised test can put
in them (:func:`ingestion_sanitization.display_names`). Rows written earlier
kept whatever was uploaded. These helpers apply the same rule to those rows,
one keyset page at a time, so an operator can run it over a large table
without one long transaction; ``backend/scripts/scrub_stored_names.py`` drives
them.

Only the display fields are rewritten. ``test_fingerprint`` is left as it is:
it is the hash of the name as uploaded and is what history, flaky detection
and re-upload matching use. The rule is deterministic and idempotent, so the
job can be interrupted and run again.

Run labels (build number, branch, job) are not touched here: a stored build
number is part of the key a re-upload matches on, and rewriting it in place
could collide with another run of the project.
"""
from __future__ import annotations

import uuid
from typing import Any, Optional

from sqlalchemy import select

from app.models.postgres import CanonicalTestCase, TestCase
from app.services.ingestion_sanitization import DISPLAY_NAME_FIELDS, scrub_label_text

#: The name fields a canonical (cross-run) test case row carries.
CANONICAL_NAME_FIELDS: tuple[str, ...] = ("test_name", "class_name")


def _scrub_row(row: Any, fields: tuple[str, ...]) -> bool:
    """Rewrite the row's name fields that hold a credential shape. True when anything changed."""
    changed = False
    for field in fields:
        value = getattr(row, field, None)
        if not isinstance(value, str) or not value:
            continue
        clean = scrub_label_text(value, emails=False)
        if clean != value:
            setattr(row, field, clean)
            changed = True
    return changed


async def _scrub_batch(
    db: Any, model: Any, fields: tuple[str, ...], *, after_id: Optional[uuid.UUID], batch_size: int,
) -> tuple[int, Optional[uuid.UUID], int]:
    statement = select(model).order_by(model.id).limit(max(1, batch_size))
    if after_id is not None:
        statement = statement.where(model.id > after_id)
    rows = list((await db.execute(statement)).scalars().all())
    changed = sum(1 for row in rows if _scrub_row(row, fields))
    return len(rows), (rows[-1].id if rows else after_id), changed


async def scrub_test_case_names_batch(
    db: Any, *, after_id: Optional[uuid.UUID] = None, batch_size: int = 500,
) -> tuple[int, Optional[uuid.UUID], int]:
    """One keyset page of ``test_cases``: ``(rows read, last id, rows changed)``. Stages; the caller commits."""
    return await _scrub_batch(db, TestCase, DISPLAY_NAME_FIELDS, after_id=after_id, batch_size=batch_size)


async def scrub_canonical_names_batch(
    db: Any, *, after_id: Optional[uuid.UUID] = None, batch_size: int = 500,
) -> tuple[int, Optional[uuid.UUID], int]:
    """One keyset page of ``canonical_test_cases``: ``(rows read, last id, rows changed)``. Stages; the caller commits."""
    return await _scrub_batch(
        db, CanonicalTestCase, CANONICAL_NAME_FIELDS, after_id=after_id, batch_size=batch_size,
    )
