"""Manual, one-time gap review of a confirmed description batch."""

from __future__ import annotations

import time
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.agent_principals import is_agent
from app.core.deps import holds_role_for_project_write
from app.core.test_library_vocab import RETIRED_STATES
from app.db import postgres
from app.models.postgres import (
    FeatureFlag,
    GenerationBatch,
    ManagedTestCase as Case,
    Project,
    ProjectMember,
    User,
    UserRole,
)
from app.models.schemas import CaseGapReviewRequest
from app.services import case_generation as cases, feature_flags
from app.services.case_gap_model import CHALLENGE, SETTLE, additions, ask, proposals
from app.services.pr_draft_duplicates import find_matches
from app.services.prompt_registry import prompt_versions_used
from app.services.rag_redaction_service import redact_prompt

FLAG = "case_gap_review"


async def enabled(db: AsyncSession, project_id: UUID, actor: User) -> bool:
    return not is_agent(actor) and await feature_flags.is_enabled(
        FLAG, db=db, project_id=project_id, user=actor, fresh=True
    )


async def _batch(db, batch_id, pid, actor, *, lock=False, token=None):
    active = select(Project.id).filter_by(id=pid, is_active=True)
    if not actor or not actor.is_active:
        raise cases.AICasesNotBuilt(cases.SAVE)
    if not await db.scalar(active.with_for_update(read=True) if lock else active):
        raise cases.AICasesNotBuilt(cases.SAVE)
    if lock:
        # Hold permissions through the snapshot or append, never during inference.
        # Locking the batch alone would let an archive or revocation slip in.
        await db.scalar(
            select(ProjectMember.id)
            .filter_by(project_id=pid, user_id=actor.id)
            .with_for_update(read=True)
        )
        await db.scalar(
            select(FeatureFlag.key).filter_by(key=FLAG).with_for_update(read=True)
        )
    if not await enabled(db, pid, actor) or not await holds_role_for_project_write(
        db, actor, pid, UserRole.TESTER
    ):
        raise cases.AICasesNotBuilt(cases.SAVE)
    query = select(GenerationBatch).where(
        GenerationBatch.id == batch_id,
        GenerationBatch.project_id == pid,
        GenerationBatch.created_by_id == actor.id,
        GenerationBatch.generation_mode == "raw",
        GenerationBatch.status == "complete",
    )
    batch = await db.scalar(query.with_for_update() if lock else query)
    config = (batch.generation_config or {}) if batch else {}
    if not config.get("confirmed") or not config.get("case_requirements"):
        raise cases.AICasesNotBuilt(cases.SAVE)
    claim = config.get("gap_claim", {})
    if "gap_review" in config or (
        claim.get("until", 0) > time.time() and claim.get("token") != token
    ):
        raise cases.AICasesNotBuilt(cases.ALREADY_CHECKED)
    return batch


async def enqueue(db: AsyncSession, payload: CaseGapReviewRequest, actor: User) -> dict:
    from app.services.test_management_ai_service import record_ai_task_owner
    from app.worker.tasks import check_missing_cases_task

    try:
        await _batch(db, payload.batch_id, payload.project_id, actor)
    except cases.AICasesNotBuilt as exc:
        if str(exc) == cases.ALREADY_CHECKED:
            raise HTTPException(409, cases.ALREADY_CHECKED) from None
        raise HTTPException(404, "Batch unavailable for review.") from None
    try:
        task_id = str(uuid4())
        await record_ai_task_owner(
            task_id, user_id=actor.id, project_id=payload.project_id
        )
        check_missing_cases_task.apply_async(
            args=(str(payload.batch_id), str(payload.project_id), str(actor.id)),
            task_id=task_id,
        )
        return {"task_id": task_id, "status": "queued"}
    except Exception:
        raise HTTPException(503, "AI task queue unavailable.") from None


async def _snapshot(db, batch):
    """Compare saved inputs as well as versions at both model boundaries."""
    config = batch.generation_config
    links = config["case_requirements"]
    rows = list(
        await db.scalars(
            select(Case)
            .where(
                Case.project_id == batch.project_id,
                Case.generation_batch_id == batch.id,
                Case.hidden_from_agents.is_(False),
            )
            .order_by(Case.id)
            .limit(31)
            .with_for_update()
        )
    )
    if len(rows) > 30 or {str(row.id) for row in rows} != set(links):
        raise cases.AICasesNotBuilt(cases.CHANGED)
    drafts = [
        {
            **{
                k: getattr(row, k)
                for k in (
                    "title",
                    "description",
                    "objective",
                    "preconditions",
                    "steps",
                    "expected_result",
                    "test_data",
                    "status",
                )
            },
            "requirement_refs": links[str(row.id)],
        }
        for row in rows
        if row.status not in (*RETIRED_STATES, "rejected")
    ]
    if not drafts:
        raise cases.AICasesNotBuilt(cases.CHANGED)
    titles = list(
        await db.scalars(
            select(Case.title)
            .where(
                Case.project_id == batch.project_id,
                Case.generation_batch_id.is_distinct_from(batch.id),
                Case.hidden_from_agents.is_(False),
                Case.status.notin_((*RETIRED_STATES, "rejected")),
            )
            .order_by(Case.created_at.desc(), Case.id)
            .limit(40)
        )
    )
    payload = {
        "confirmed": config["confirmed"],
        "drafts": drafts,
        "existing_titles": titles,
        "excluded_titles": [
            row.title for row in rows if row.status in (*RETIRED_STATES, "rejected")
        ],
    }
    return payload, [(row.id, row.version) for row in rows]


def _title_key(title: str) -> str:
    # Compare the title the model sees, including redacted personal data.
    return " ".join(redact_prompt(title)[0].split()).casefold()


async def _append(db, actor, batch, result, excluded_titles: list[str]) -> dict:
    """Filter exact matches in the whole project and among the proposed additions."""
    candidates = [
        Case(
            id=uuid4(),
            project_id=batch.project_id,
            **{k: row[k] for k in cases.FIELDS | {"title"} if k in row},
        )
        for row in result["test_cases"]
    ]
    matches = await find_matches(db, batch.project_id, candidates)
    config = dict(batch.generation_config)
    config.pop("gap_claim")
    links = dict(config["case_requirements"])
    reasons: dict[str, str] = {}
    saved = []
    excluded = {_title_key(title) for title in excluded_titles}
    for row, candidate in zip(result["test_cases"], candidates, strict=True):
        match = matches.get(candidate.id)
        if _title_key(row["title"]) in excluded:
            result["rejected"].append(
                {
                    "title": row["title"],
                    "reason": "Previously rejected or retired in this batch.",
                }
            )
            continue
        if match and match.exact:
            result["rejected"].append(
                {
                    "title": row["title"],
                    "reason": "An identical test case already exists.",
                }
            )
            continue
        fields = {k: row[k] for k in cases.FIELDS | {"title"} if k in row}
        new = await cases.stage_generated_case(db, batch, actor, fields)
        links[str(new.id)] = row["requirement_refs"]
        reasons[str(new.id)] = row["review_reason"]
        saved.append(row)
    batch.cases_generated += len(saved)
    prompts = [CHALLENGE, SETTLE] if saved or result["rejected"] else [CHALLENGE]
    batch.generation_config = {
        **config,
        "case_requirements": links,
        "gap_review": {
            "added": reasons,
            "rejected": result["rejected"],
            "open_questions": result["open_questions"],
            "prompts": prompt_versions_used(*prompts),
        },
    }
    return {
        **result,
        "batch_id": str(batch.id),
        "created_ids": list(reasons),
        "test_cases": saved,
    }


async def _release(batch_id, project_id, token):
    async with postgres.AsyncSessionLocal() as db, db.begin():
        batch = await db.scalar(
            select(GenerationBatch)
            .where(
                GenerationBatch.id == batch_id, GenerationBatch.project_id == project_id
            )
            .with_for_update()
        )
        config = dict(batch.generation_config or {}) if batch else {}
        if config.get("gap_claim", {}).get("token") == token:
            config.pop("gap_claim")
            batch.generation_config = config


async def run(batch_id: UUID, project_id: UUID, author_id: UUID) -> dict:
    """Keep database sessions short. A killed task's lease outlives its 300s hard limit."""
    token = str(uuid4())
    async with postgres.AsyncSessionLocal() as db, db.begin():
        actor = await db.get(User, author_id, with_for_update={"read": True})
        batch = await _batch(db, batch_id, project_id, actor, lock=True)
        config = batch.generation_config
        snapshot = await _snapshot(db, batch)
        batch.generation_config = {
            **config,
            "gap_claim": {"token": token, "until": time.time() + 360},
        }

    async def current(session):
        user = await session.get(User, author_id, with_for_update={"read": True})
        row = await _batch(session, batch_id, project_id, user, lock=True, token=token)
        claim = row.generation_config.get("gap_claim", {})
        if (
            claim.get("token") != token
            or claim.get("until", 0) <= time.time()
            or await _snapshot(session, row) != snapshot
        ):
            raise cases.AICasesNotBuilt(cases.CHANGED)
        return user, row

    payload, _ = snapshot
    try:
        first = await ask(project_id, CHALLENGE, payload)
        gaps = proposals(first, len(payload["drafts"]))
        if gaps:
            async with postgres.AsyncSessionLocal() as db, db.begin():
                await current(db)
            second = await ask(project_id, SETTLE, {**payload, "gaps": gaps})
            result = additions(second, gaps, payload["confirmed"], project_id)
        else:
            result = {"test_cases": [], "rejected": [], "open_questions": []}
        async with postgres.AsyncSessionLocal() as db, db.begin():
            actor, batch = await current(db)
            response = await _append(
                db, actor, batch, result, payload["excluded_titles"]
            )
    except Exception:
        await _release(batch_id, project_id, token)
        raise
    return response
