"""Validate, optionally score, and atomically save one pull request attempt."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.postgres import (
    ChangeRequest,
    ChangeSnapshot,
    GenerationBatch,
    GenerationChangeEvidence,
    ManagedTestCase,
)
from app.services import case_generation, change_snapshots, pr_draft_author, pr_draft_replacement
from app.services.change_source import FetchedChange
from app.services import pr_draft_generation as generation
from app.services import pr_draft_comment_queue, pr_draft_notifications
from app.services import rag_faithfulness_service as faithfulness
from app.services.pr_draft_context import DraftContext, INTENT
from app.services.pr_draft_duplicates import find_matches
from app.services.prompt_registry import get_prompt
from app.services.untrusted_input import neutralise, scrub

OBSERVATION = "Describes current behaviour"


@dataclass(frozen=True)
class SavedDrafts:
    batch_id: UUID
    case_ids: tuple[UUID, ...]


def manifest_digest(snapshot: ChangeSnapshot) -> str:
    return hashlib.sha256(
        json.dumps(
            [snapshot.base_sha, snapshot.files, snapshot.omitted_files], sort_keys=True
        ).encode()
    ).hexdigest()


def branch_digest(request: ChangeRequest) -> str:
    return hashlib.sha256(request.base_branch.encode()).hexdigest()


def file_gaps(snapshot: ChangeSnapshot, context: DraftContext) -> list[tuple[int, str]]:
    """Keep only positions and fixed reasons. Paths expire with the snapshot."""
    paths = {neutralise(scrub(f["path"])): i for i, f in enumerate(snapshot.files)}
    return [
        (paths[gap.source], gap.reason)
        for gap in context.omitted
        if gap.source in paths
        and gap.reason
        in {
            "context limit",
            "change limit",
            "function limit",
            "no numbered changes",
            "empty or redacted",
        }
    ]


def _citation(
    context: DraftContext,
    snapshot: ChangeSnapshot,
    case_id: UUID,
    scope: str,
    ref: generation.Citation,
) -> GenerationChangeEvidence:
    excerpt = ref.excerpt(context)
    item = context.items[ref.id]
    return GenerationChangeEvidence(
        case_id=case_id,
        snapshot_id=snapshot.id,
        scope=scope,
        evidence_id=ref.id,
        kind=item.kind,
        source=item.source,
        first_line=ref.first,
        last_line=ref.last,
        side=item.side,
        commit_sha=snapshot.base_sha if item.side == "base" else snapshot.head_sha,
        excerpt=excerpt,
        excerpt_hash=hashlib.sha256(excerpt.encode()).hexdigest(),
    )


async def save_drafts(
    sessions: async_sessionmaker[AsyncSession],
    project_id: UUID,
    snapshot_id: UUID,
    revision: int,
    context: DraftContext,
    answer: generation.DraftAnswer,
    *,
    model: str,
    call: generation.CallModel,
    fetched: FetchedChange | None = None,
    on_saved: Callable[[AsyncSession, ChangeSnapshot], Awaitable[None]] | None = None,
) -> SavedDrafts:
    """The job supplies its priced provider for optional change-evidence scoring.

    Copy the in-memory input before any await. Validate the complete answer
    again so a mutated object cannot introduce unverified cases. Every model
    call is outside the database, and the final lock covers all staged writes.
    """
    context = replace(context, items=dict(context.items))
    answer = generation.parse_answer(answer.model_dump_json(), context, 8)
    behaviours = {item.id: item for item in answer.behaviours}
    fields = [
        case_generation.content(
            {
                **item.model_dump(),
                "description": behaviours[item.behaviour_id].description,
            },
            project_id,
        )
        for item in answer.cases
    ]
    args = project_id, snapshot_id, revision, context
    evaluations = {}
    for i, item in enumerate(answer.cases):
        async with sessions.begin() as db:
            author, _, limit = await generation.require_generation(db, *args)
            answer.check(context, limit)
            if not await faithfulness.change_evaluation_enabled(db, project_id, author):
                break
        evaluations[i] = await faithfulness.evaluate_change(
            json.dumps(fields[i], ensure_ascii=False),
            [ref.excerpt(context) for ref in item.evidence],
            call,
        )

    async with sessions.begin() as db:
        author, snapshot, limit = await generation.require_generation(db, *args)
        answer.check(context, limit)
        if len(evaluations) != len(
            fields
        ) and await faithfulness.change_evaluation_enabled(db, project_id, author):
            raise change_snapshots.StaleSnapshot
        proposed = [
            ManagedTestCase(id=uuid4(), project_id=project_id, status="draft", **data)
            for data in fields
        ]
        request = await db.get(ChangeRequest, snapshot.change_request_id)
        if request is None:
            raise change_snapshots.StaleSnapshot
        replacing = await pr_draft_replacement.reconcile(
            db, snapshot, author, context, fetched, replacing=True
        )
        matches = await find_matches(db, project_id, proposed, replacing=replacing)
        count = len(fields) - sum(match.exact for match in matches.values())
        reason = answer.reason
        if proposed and not count:
            reason = "All proposed cases already exist."
        batch = GenerationBatch(
            id=uuid4(),
            project_id=project_id,
            created_by_id=author.id,
            generation_mode=pr_draft_author.MODE,
            change_snapshot_id=snapshot.id,
            change_attempt=snapshot.attempt,
            cases_generated=count,
            llm_model_used=model,
            status="complete",
            completed_at=datetime.now(timezone.utc),
        )
        db.add(batch)
        await db.flush()
        created: dict[UUID, UUID] = {}
        omitted: list[str] = []
        similar: dict[str, str] = {}
        details = {}
        for i, item in enumerate(answer.cases):
            draft_id = proposed[i].id
            match = matches.get(draft_id)
            if match and match.exact:
                omitted.append(str(created.get(match.target, match.target)))
                continue
            case = await case_generation.stage_generated_case(
                db, batch, author, fields[i]
            )
            if match:
                similar[str(case.id)] = str(created.get(match.target, match.target))
            if i in evaluations:
                faithfulness.apply_evaluation(case, evaluations[i])
            behaviour = behaviours[item.behaviour_id]
            for scope, refs in (
                ("behaviour", behaviour.evidence),
                ("case", item.evidence),
            ):
                db.add_all(
                    [_citation(context, snapshot, case.id, scope, ref) for ref in refs]
                )
            # A behaviour's citation cannot lend intent to a code-only case.
            intent = any(context.items[ref.id].kind in INTENT for ref in item.evidence)
            details[str(case.id)] = {
                "behaviour_id": behaviour.id,
                "change_type": behaviour.change_type,
                "confidence_note": item.confidence_note,
                "label": None if intent else OBSERVATION,
            }
            created[draft_id] = case.id

        batch.generation_config = {
            "prompt": generation.PROMPT,
            "version": get_prompt(generation.PROMPT).version_tag,
            "context_hash": context.digest,
            "manifest": manifest_digest(snapshot),
            "base_branch_hash": branch_digest(request),
            "file_gaps": file_gaps(snapshot, context),
            "cases": details,
            "reason": reason,
            "duplicates": omitted,
            "similar": similar,
        }
        await change_snapshots.advance(
            db,
            project_id,
            snapshot_id,
            revision,
            "drafted" if created else "no_tests",
            reason=reason,
        )
        await pr_draft_replacement.retire(db, project_id, replacing, closed=False)
        await pr_draft_comment_queue.schedule(db, snapshot, project_id)
        await pr_draft_notifications.stage(db, batch)
        if on_saved:
            await on_saved(db, snapshot)
        return SavedDrafts(batch.id, tuple(created.values()))
