"""Compare a small PR answer against current authored cases without embeddings."""

from __future__ import annotations

from dataclasses import dataclass
from heapq import heappush, heappushpop
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from app.core.test_library_vocab import RETIRED_STATES
from app.models.postgres import ManagedTestCase as Case
from app.services.duplicate_detection_service import (
    compare_generated_case,
    draft_title_tokens,
)

# A title shortlist bounds structural comparisons. Equality is never sampled.
_SIMILAR_PER_DRAFT = 16


@dataclass(frozen=True)
class Match:
    target: UUID
    score: float

    @property
    def exact(self) -> bool:
        return self.score == 1.0


def _title(value: str) -> str:
    return " ".join(value.split()).casefold()


def _record(
    matches: dict[UUID, Match], draft: Case, candidate: Case, *, similar: bool
) -> None:
    previous = matches.get(draft.id)
    if previous and previous.exact:
        return
    score = compare_generated_case(draft, candidate, score_similarity=similar)
    if score is not None and (not previous or score > previous.score):
        matches[draft.id] = Match(candidate.id, score)


async def find_matches(
    db: AsyncSession, project_id: UUID, drafts: list[Case], *, replacing: tuple[UUID, ...] = ()
) -> dict[UUID, Match]:
    """Use fresh content even when an edit invalidated a cached fingerprint.

    Scan only titles and IDs first. Fetch complete test fields in small pages
    for every identical title and for the best token overlaps. Recheck project
    and state on the second read. Never compare against a suppressed draft.
    """
    if not drafts:
        return {}
    eligible = (
        Case.project_id == project_id,
        Case.status.notin_((*RETIRED_STATES, "rejected")),
        Case.id.notin_(replacing),
    )
    wanted = {_title(item.title) for item in drafts}
    same = set()
    tokens = {item.id: draft_title_tokens(item.title) for item in drafts}
    near: dict[UUID, list[tuple[float, UUID]]] = {item.id: [] for item in drafts}
    titles = await db.stream(
        select(Case.id, Case.title).where(*eligible).execution_options(yield_per=512)
    )
    async for cid, title in titles:
        if _title(title) in wanted:
            same.add(cid)
        words = draft_title_tokens(title)
        for key, target in tokens.items():
            overlap = len(words & target)
            if not overlap:
                continue
            score = overlap / len(words | target)
            heap = near[key]
            if len(heap) < _SIMILAR_PER_DRAFT:
                heappush(heap, (score, cid))
            else:
                heappushpop(heap, (score, cid))

    shortlist = {key: {cid for _, cid in heap} for key, heap in near.items()}
    ids = sorted(same.union(*shortlist.values()))
    matches: dict[UUID, Match] = {}
    for start in range(0, len(ids), 100):
        existing = await db.scalars(
            select(Case)
            .where(*eligible, Case.id.in_(ids[start : start + 100]))
            .options(
                load_only(
                    Case.id,
                    Case.title,
                    Case.description,
                    Case.preconditions,
                    Case.test_data,
                    Case.objective,
                    Case.test_type,
                    Case.steps,
                    Case.expected_result,
                    Case.suite_name,
                    Case.tags,
                    Case.status,
                    Case.dup_fingerprint,
                )
            )
            .order_by(Case.id)
        )
        for row in existing:
            for item in drafts:
                similar = row.id in shortlist[item.id]
                if similar or _title(item.title) == _title(row.title):
                    _record(matches, item, row, similar=similar)

    kept: list[Case] = []
    for item in drafts:
        for previous in kept:
            _record(matches, item, previous, similar=True)
        if item.id not in matches or not matches[item.id].exact:
            kept.append(item)
    return matches
