"""What a case file says besides a case's own text: its requirements and its owner (TM-2 E1, TM-1 I2).

The ``Requirements`` cell is ``REQ-1; REQ-2 (partially verifies); REQ-3 (related)``: the keys as
they were typed, and how a link relates when it is not the usual ``verifies``. A ``;`` inside a key
is written ``\\;``. Cells with literal backslashes use a marked v2 encoding;
unmarked cells retain the legacy reader's meaning.
"""
from __future__ import annotations

import re
import uuid
from types import SimpleNamespace
from typing import Any, Iterable, Mapping, Optional, Sequence

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.test_library_vocab import IMPORT_ROW_REQUIREMENTS, REQUIREMENT_LINK_TYPES
from app.models.postgres import ManagedTestCase, TestCaseRequirementLink, TestCaseVersion, User
from app.services.requirement_vocab import RETIRED_KEY

_DEFAULT_TYPE = REQUIREMENT_LINK_TYPES[0]
_TYPE = re.compile(r"\s*\((verifies|partially[ _]verifies|related)\)$", re.IGNORECASE)
_SEPARATOR = re.compile(r"(?<!\\);|\n")
_V2 = "testlookup-requirements-v2:"


def requirements_cell(links: Iterable[Mapping[str, Any]]) -> str:
    """A case's requirement links as one cell."""
    links = list(links)
    versioned = any("\\" in str(link["requirement_key"]) or str(link["requirement_key"]).startswith(_V2) for link in links)
    written = []
    for link in links:
        key, link_type = str(link["requirement_key"]), str(link["link_type"])
        said = link_type != _DEFAULT_TYPE or _TYPE.search(key) is not None
        if versioned:
            key = key.replace("\\", "\\\\")
        written.append(key.replace(";", "\\;") + (f" ({link_type.replace('_', ' ')})" if said else ""))
    return (_V2 if versioned else "") + "; ".join(written)


def _requirement_parts(text: str) -> list[str]:
    """Decode v2 escapes in one pass; old files keep literal backslashes unchanged."""
    if not text.startswith(_V2):
        return [part.replace("\\;", ";") for part in _SEPARATOR.split(text)]
    parts: list[str] = []
    current: list[str] = []
    escaped = False
    for char in text[len(_V2):]:
        if escaped:
            if char not in ("\\", ";"):
                raise ValueError("Requirements v2: escape only a backslash or semicolon; use \\\\ for a literal backslash.")
            current.append(char)
            escaped = False
        elif char == "\\":
            escaped = True
        elif char in (";", "\n"):
            parts.append("".join(current))
            current = []
        else:
            current.append(char)
    if escaped:
        raise ValueError("Requirements v2: incomplete escape at the end; use \\\\ for a literal backslash.")
    return [*parts, "".join(current)]


def parse_requirements(text: str) -> list[dict[str, Any]]:
    """The cell as links, each with its normalised key; the first of a repeated key wins. ``ValueError`` when it cannot be read."""
    from app.services.requirement_traceability_service import validated_key

    links: dict[str, dict[str, Any]] = {}
    for part in _requirement_parts(text.strip()):
        part = part.strip()
        if not part:
            continue
        said = _TYPE.search(part)
        try:
            key, normalized = validated_key(part[:said.start()] if said else part)
        except HTTPException:
            raise ValueError(IMPORT_ROW_REQUIREMENTS) from None
        links.setdefault(normalized, {
            "requirement_key": key, "requirement_key_norm": normalized,
            "link_type": said[1].lower().replace(" ", "_") if said else _DEFAULT_TYPE,
        })
    return list(links.values())


def same_links(one: Sequence[Mapping[str, Any]], other: Sequence[Mapping[str, Any]]) -> bool:
    return ({link["requirement_key_norm"]: link["link_type"] for link in one}
            == {link["requirement_key_norm"]: link["link_type"] for link in other})


def refused_links(
    wanted: Sequence[Mapping[str, Any]], has: Sequence[Mapping[str, Any]], retired: Mapping[str, Any],
) -> list[str]:
    """Why these links cannot be made: a retired requirement takes no new one (one the case has already is kept)."""
    kept = {(link["requirement_key_norm"], link["link_type"]) for link in has}
    return [
        RETIRED_KEY.format(key=link["requirement_key"]) for link in wanted
        if link["requirement_key_norm"] in retired and (link["requirement_key_norm"], link["link_type"]) not in kept
    ]


async def set_requirements(
    db: AsyncSession, case: ManagedTestCase, wanted: Sequence[Mapping[str, Any]], actor: User,
) -> None:
    """Give a locked case exactly these links, through the same calls as a person's click: each change is audited.

    The import has one row in the feed for the whole file, so the links write none of their own."""
    from app.services.requirement_traceability_service import add_link, remove_link

    link = TestCaseRequirementLink
    rows = await db.execute(select(link.id, link.requirement_key_norm, link.link_type).where(link.test_case_id == case.id))
    has = {row.requirement_key_norm: row for row in rows.all()}
    asked = {one["requirement_key_norm"]: one for one in wanted}
    for normalized, row in has.items():
        if normalized not in asked or asked[normalized]["link_type"] != row.link_type:
            await remove_link(db, case, row.id, actor, in_feed=False)
    for normalized, one in asked.items():
        if normalized not in has or has[normalized].link_type != one["link_type"]:
            await add_link(db, case, SimpleNamespace(
                requirement_key=one["requirement_key"], link_type=one["link_type"], requirement_title=None,
            ), actor, in_feed=False)


async def last_changed_by(db: AsyncSession, case_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, str]:
    """Case id -> who saved the version it is at. A version nobody is recorded for (or whose account is gone) is left out."""
    ids = list(case_ids)
    if not ids:
        return {}
    version, case = TestCaseVersion, ManagedTestCase
    rows = await db.execute(
        select(version.test_case_id, User.full_name, User.username)
        .join(case, (case.id == version.test_case_id) & (case.version == version.version))
        .join(User, User.id == version.changed_by_id)
        .where(version.test_case_id.in_(ids))
    )
    found: dict[uuid.UUID, Optional[str]] = {
        row.test_case_id: (row.full_name or "").strip() or row.username for row in rows.all()
    }
    return {case_id: name for case_id, name in found.items() if name}
