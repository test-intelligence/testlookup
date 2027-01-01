"""
Defect Promotion Service.

Assembles a defect candidate from a failure cluster and its deep-investigation
findings, detects duplicates via ChromaDB semantic search, and persists the
promoted defect record.

Separates the stateless candidate assembly (used by GET) from the side-effectful
persist+Jira step (used by POST).
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid as _uuid
from typing import Any, Optional, cast

from sqlalchemy import ColumnElement, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.postgres import (
    AIAnalysis,
    Defect,
    DeepFinding,
    FailureCategory,
    FailureCluster,
    TestCase,
    TestRun,
)
from app.core.config import settings
from app.core.metrics import defect_promotions_total
from app.services.action_policy import (
    ActionStatus,
    check_defect_promotion_policy,
)
from app.services.criticality_service import diagnosis_confidence, get_scoring_model_info, score_cluster
from app.services.defect_status import ACTIVE_STATUSES
from app.services.prompt_registry import get_prompt_text
from app.services.cluster_snapshot import is_current_snapshot

logger = logging.getLogger("services.defect_promotion")

#: ``defects.title`` is VARCHAR(255); a drafted title may be longer.
DEFECT_TITLE_MAX = 255

# Prompt text lives in the prompt registry (AI-F2) — edit there, with a
# manifest bump + eval-gate attestation.
_DEFECT_PROMPT = get_prompt_text("defect_promotion_ticket")


async def get_llm(*args, **kwargs):
    """Lazy LLM factory import so pure defect helpers work without LangChain."""
    from app.services.llm_factory import get_llm as _factory_get_llm

    return await _factory_get_llm(*args, **kwargs)


def defect_from_run(run_id: _uuid.UUID) -> ColumnElement[bool]:
    """SQL condition: the defect was promoted from this run.

    Needed wherever a defect is looked up by ``cluster_id``: that id is an
    ordinal of its run ("cl_001" exists in every one), so matching it across a
    project finds defects of unrelated failures.
    """
    return or_(
        Defect.policy_evaluation["source_run_id"].as_string() == str(run_id),
        Defect.test_case_id.in_(select(TestCase.id).where(TestCase.test_run_id == run_id)),
    )


class DefectAlreadyOpen(Exception):
    """The cluster's test case already has an open defect; the database allows one."""


def _failure_category_value(category: Any) -> str:
    """Normalize FailureCategory values from either enum-backed or raw-string rows."""
    if not category:
        return "UNKNOWN"
    return str(getattr(category, "value", category))


async def _release_connection_for_llm(db: AsyncSession) -> None:
    """Hand the session's pooled connection back before an LLM call.

    The defect-draft request held its own across the call while the call's
    cost-cap check took a second, so a few drafts at once starved the pool
    the way the run-intelligence GET did (#247). See
    ``app.db.postgres.release_read_connection``.
    """
    from app.db.postgres import release_read_connection

    await release_read_connection(db)


async def get_defect_candidate(
    run_id: str,
    cluster_id: str,
    db: AsyncSession,
) -> dict:
    """
    Assemble a pre-filled defect candidate for a cluster.
    No side effects — used by GET endpoint to pre-populate the promotion modal.
    """
    # Load cluster. A run analysed twice keeps both pipelines' clusters (the
    # unique key is per pipeline run), so the same cluster id can repeat:
    # the newest is the one the run page shows.
    cluster_result = await db.execute(
        select(FailureCluster)
        .where(
            FailureCluster.test_run_id == _uuid.UUID(run_id),
            FailureCluster.cluster_id == cluster_id,
            is_current_snapshot(),
        )
        .order_by(FailureCluster.created_at.desc())
        .limit(1)
    )
    cluster = cluster_result.scalars().first()
    if not cluster:
        raise ValueError(f"Cluster {cluster_id} not found for run {run_id}")

    # Load run (for project_id)
    run_result = await db.execute(select(TestRun).where(TestRun.id == _uuid.UUID(run_id)))
    run = run_result.scalar_one_or_none()
    if not run:
        raise ValueError(f"TestRun {run_id} not found")

    member_ids = cluster.member_test_ids or []

    # Load analyses
    analyses: list[AIAnalysis] = []
    if member_ids:
        analyses_result = await db.execute(
            select(AIAnalysis)
            .join(TestCase, AIAnalysis.test_case_id == TestCase.id)
            .where(TestCase.id.in_(member_ids))
            .limit(10)
        )
        analyses = list(analyses_result.scalars().all())

    # Load deep finding for this cluster (newest, for the same reason).
    finding_result = await db.execute(
        select(DeepFinding)
        .where(
            DeepFinding.test_run_id == _uuid.UUID(run_id),
            DeepFinding.cluster_id == cluster_id,
        )
        .order_by(DeepFinding.created_at.desc())
        .limit(1)
    )
    finding = finding_result.scalars().first()

    # Compute dimension scores using criticality_service
    model_info = get_scoring_model_info()
    total_run_analyses = max(len(member_ids), 1)
    all_dim_scores = _dim_scores_from_analyses(analyses)
    dim_scores = score_cluster(
        cluster={"member_test_ids": member_ids},
        all_dim_scores=all_dim_scores,
        total_analyses=total_run_analyses,
        member_count=len(member_ids),
    )
    composite = sum(
        dim_scores.get(d["name"], 0) * d["weight"]
        for d in model_info["dimensions"]
    )
    composite = round(composite, 1)
    severity = _composite_to_severity(composite)

    # Build evidence bundle
    evidence_bundle = _build_evidence_bundle(analyses, finding)

    # LLM-generated Jira content (with fallback)
    from app.services.llm_cost_reservation import cost_budget_scope

    # The reads are done: give the connection back for the seconds the LLM
    # takes (its cost-cap check needs one of its own).
    await _release_connection_for_llm(db)
    # Re-audit R-B45-1: the ticket text is charged to the run's project.
    with cost_budget_scope(run.project_id):
        jira_content = await _generate_jira_content(cluster, analyses)
    memory_ownership = await _resolve_defect_owner_from_memory(
        db,
        project_id=str(run.project_id),
        cluster_id=cluster_id,
        component=jira_content.get("component"),
        member_test_ids=[str(member_id) for member_id in member_ids],
    )
    if memory_ownership and jira_content.get("owner_team") in {None, "", "Unknown"}:
        jira_content["owner_team"] = memory_ownership.get("team_name") or "Unknown"
    if memory_ownership and jira_content.get("component") in {None, "", "Unknown"}:
        jira_content["component"] = memory_ownership.get("service_name") or "Unknown"

    # Semantic duplicate detection
    duplicate_id, duplicate_detected = await _find_duplicate_semantic(
        project_id=str(run.project_id),
        duplicate_hint=jira_content.get("duplicate_hint", cluster.label),
        db=db,
    )

    return {
        "cluster_id": cluster_id,
        "run_id": run_id,
        "title": jira_content.get("title", cluster.label[:80]),
        "description": jira_content.get(
            "description",
            f"Cluster '{cluster.label}' with {cluster.size} failures.",
        ),
        "severity": jira_content.get("severity", severity),
        "component": jira_content.get("component", "Unknown"),
        "owner_team": jira_content.get("owner_team", "Unknown"),
        "labels": jira_content.get("labels", ["automated-test", "cluster-promoted"]),
        "duplicate_hint": jira_content.get("duplicate_hint", cluster.label[:100]),
        "duplicate_detected": duplicate_detected,
        "duplicate_defect_id": duplicate_id,
        "criticality_scores": dim_scores,
        "composite_score": composite,
        "evidence_bundle": evidence_bundle,
        "failure_category": (
            _failure_category_value(analyses[0].failure_category)
            if analyses
            else "UNKNOWN"
        ),
        "member_count": cluster.size or len(member_ids),
    }


async def promote_cluster(
    run_id: str,
    cluster_id: str,
    project_id: str,
    request: dict,
    db: AsyncSession,
    *,
    actor: Any = None,
) -> dict:
    """
    Persist a promoted defect from a cluster.
    Called by POST /runs/{run_id}/clusters/{cluster_id}/promote.

    The Jira project key and the source run are kept on ``policy_evaluation``
    (``jira_project_key`` / ``source_run_id``) so approving the defect later
    can file the ticket and the approval queue can link the run (DEF-06). A
    promotion that takes effect at once (``approved`` / ``executed``) stages
    the ``defect.promoted`` ledger row on this session (DEF-07); the router
    sends the webhook after its commit.

    Raises :class:`DefectAlreadyOpen` when the cluster's test case already has
    an open defect.

    A Jira project key in the request is checked first, before anything is
    read or staged: it must be one ``actor`` may use from this project
    (``defect_jira_service.resolve_jira_project_key``; no ``actor``: the
    project's key or the instance default), else 422.
    """
    requested_key = request.get("project_key")
    if requested_key is not None and str(requested_key).strip():
        from app.services.defect_jira_service import resolve_jira_project_key

        request = {
            **request,
            "project_key": await resolve_jira_project_key(db, project_id, actor, requested_key),
        }

    # Load cluster for evidence bundle
    cluster_result = await db.execute(
        select(FailureCluster).where(
            FailureCluster.test_run_id == _uuid.UUID(run_id),
            FailureCluster.cluster_id == cluster_id,
            is_current_snapshot(),
        )
    )
    cluster = cluster_result.scalar_one_or_none()
    if not cluster:
        raise ValueError(f"Cluster {cluster_id} not found for run {run_id}")

    # Keep the promoted defect on the same release axis as the evidence that
    # produced it. Release gates look at Defect.release_id (or an explicit
    # affects_releases assertion); leaving this NULL made a promoted HIGH or
    # CRITICAL defect disappear from the gate even though the run itself was
    # part of the release rollup.
    run_release_result = await db.execute(
        select(TestRun.primary_release_id).where(
            TestRun.id == _uuid.UUID(run_id),
            TestRun.project_id == _uuid.UUID(project_id),
        )
    )
    run_release_id = run_release_result.scalar_one_or_none()

    member_ids = cluster.member_test_ids or []

    # Load analyses for evidence bundle
    analyses: list[AIAnalysis] = []
    if member_ids:
        analyses_result = await db.execute(
            select(AIAnalysis)
            .join(TestCase, AIAnalysis.test_case_id == TestCase.id)
            .where(TestCase.id.in_(member_ids))
            .limit(10)
        )
        analyses = list(analyses_result.scalars().all())

    # Load deep finding
    finding_result = await db.execute(
        select(DeepFinding).where(
            DeepFinding.test_run_id == _uuid.UUID(run_id),
            DeepFinding.cluster_id == cluster_id,
        )
    )
    finding = finding_result.scalar_one_or_none()

    # Build evidence bundle
    evidence_bundle = _build_evidence_bundle(analyses, finding)

    # Compute criticality scores
    all_dim_scores = _dim_scores_from_analyses(analyses)
    dim_scores = score_cluster(
        cluster={"member_test_ids": member_ids},
        all_dim_scores=all_dim_scores,
        total_analyses=max(len(member_ids), 1),
        member_count=len(member_ids),
    )

    memory_ownership = await _resolve_defect_owner_from_memory(
        db,
        project_id=project_id,
        cluster_id=cluster_id,
        component=request.get("component"),
        member_test_ids=[str(member_id) for member_id in member_ids],
    )
    if memory_ownership and request.get("owner_team") in {None, "", "Unknown"}:
        request["owner_team"] = memory_ownership.get("team_name") or "Unknown"
    if memory_ownership and request.get("component") in {None, "", "Unknown"}:
        request["component"] = memory_ownership.get("service_name") or "Unknown"

    # Check for duplicate
    duplicate_id, duplicate_detected = await _find_duplicate_semantic(
        project_id=project_id,
        duplicate_hint=request.get("title", cluster.label),
        db=db,
    )

    # Resolve test_case_id (optional — use first member if it exists)
    tc_id: Optional[_uuid.UUID] = None
    if member_ids:
        try:
            tc_result = await db.execute(
                select(TestCase.id).where(TestCase.id == _uuid.UUID(str(member_ids[0])))
            )
            tc_id = tc_result.scalar_one_or_none()
        except Exception:
            pass

    severity = request.get("severity", "HIGH")
    failure_cat = None
    if analyses and analyses[0].failure_category:
        failure_cat = analyses[0].failure_category

    project_key = request.get("project_key")

    # Phase 4: Policy check — determine if human approval is required
    confidence = diagnosis_confidence(dim_scores)
    policy_result = await check_defect_promotion_policy(
        db,
        project_id=project_id,
        severity=severity,
        has_jira_key=bool(project_key),
        confidence_score=confidence,
        is_duplicate=duplicate_detected,
    )

    # NOT str(): ActionStatus subclasses str, but Enum.__str__ renders
    # "ActionStatus.APPROVED" — 21 characters, never equal to the member, and
    # too long for the String(20) approval_status column. That silently made
    # every comparison below False (so an approved promotion could never file
    # its Jira ticket and the pending_review metric never fired) and overflowed
    # the column on write. Normalising through the enum yields "approved".
    initial_status = ActionStatus(policy_result["initial_status"]).value

    defect = Defect(
        test_case_id=tc_id,
        project_id=_uuid.UUID(project_id),
        cluster_id=cluster_id,
        title=request.get("title", cluster.label[:80])[:DEFECT_TITLE_MAX],
        description=request.get("description", ""),
        severity=severity,
        component=request.get("component", "Unknown"),
        owner_team=request.get("owner_team", "Unknown"),
        labels=request.get("labels", []),
        criticality_scores=dim_scores,
        evidence_bundle=evidence_bundle,
        ai_confidence_score=confidence,
        failure_category=failure_cat,
        release_id=run_release_id,
        resolution_status="OPEN",
        is_duplicate=duplicate_detected,
        duplicate_of=_uuid.UUID(duplicate_id) if duplicate_id else None,
        approval_status=initial_status,
        policy_evaluation={
            **policy_result,
            "jira_project_key": (project_key or "").strip() or None,
            "source_run_id": run_id,
            "proposed_by_user_id": str(actor.id) if getattr(actor, "id", None) else None,
        },
    )
    db.add(defect)
    try:
        await db.flush()  # materialize defect.id so jira ticket writes can reference it
    except IntegrityError as exc:
        if "ix_defects_test_case_open_unique" not in str(getattr(exc, "orig", exc)):
            raise
        raise DefectAlreadyOpen("An open defect already covers this cluster.") from exc

    # Only create Jira ticket if approved (not pending review).
    # Jira is an *external* side effect, so we commit the defect record
    # first (outside this service) before calling out. The handler is
    # responsible for the atomic write; Jira creation then happens on a
    # best-effort basis and gets its own follow-up flush if it updates
    # the defect row.
    jira_ticket: Optional[dict] = None
    jira_url: Optional[str] = None
    # AI_OFFLINE_MODE is a hard kill-switch above any integration flag: it must
    # block every outbound call (Jira included), so short-circuit before the
    # POST regardless of JIRA_ENABLED. (jira_client only checks JIRA_ENABLED.)
    offline = settings.AI_OFFLINE_MODE
    if (
        project_key
        and not duplicate_detected
        and initial_status == ActionStatus.APPROVED
        and not offline
    ):
        jira_ticket, jira_url = await _create_jira_ticket(
            project_key=project_key,
            title=request.get("title", cluster.label),
            description=request.get("description", ""),
            severity=severity,
            labels=request.get("labels", []),
        )
        if jira_ticket:
            defect.jira_ticket_id = jira_ticket.get("key")
            defect.jira_ticket_url = jira_url
            defect.approval_status = ActionStatus.EXECUTED

    # Track promotion metrics
    if duplicate_detected:
        defect_promotions_total.labels(result="duplicate_detected").inc()
    elif initial_status == ActionStatus.PENDING_REVIEW:
        defect_promotions_total.labels(result="pending_review").inc()
    elif jira_ticket:
        defect_promotions_total.labels(result="jira_created").inc()
    elif project_key and not offline and not jira_ticket:
        # A Jira create was actually attempted (online + approved) but failed.
        defect_promotions_total.labels(result="jira_failed").inc()
    else:
        # No project_key, offline mode, or otherwise persisted locally only.
        defect_promotions_total.labels(result="local_only").inc()

    # DEF-07: a promotion that is effective at once is in the activity feed.
    # Pending, rejected (duplicate) and suggested promotions record nothing:
    # they reach the feed (and the webhook) when a QA lead approves them.
    effective_status = str(getattr(defect.approval_status, "value", defect.approval_status) or "")
    if effective_status in (ActionStatus.APPROVED.value, ActionStatus.EXECUTED.value):
        from app.services.activity.service import ActorRef, record as record_activity

        await record_activity(
            db,
            project_id=defect.project_id,
            event_type="defect.promoted",
            actor=ActorRef.from_user(actor) if actor is not None else ActorRef.system("defect_promotion"),
            entity_id=defect.id,
            entity_label=(defect.jira_ticket_id or (defect.title or "")[:120] or str(defect.id)[:8]),
            entity_type="defect",
            release_id=run_release_id,
            context={"cluster_id": cluster_id, "severity": severity},
        )

    return {
        "defect_id": str(defect.id),
        "cluster_id": cluster_id,
        "severity": severity,
        "title": defect.title,
        "owner_team": defect.owner_team,
        "component": defect.component,
        "duplicate_detected": duplicate_detected,
        "duplicate_defect_id": duplicate_id,
        "jira_ticket": jira_ticket,
        "jira_url": jira_url,
        "approval_status": initial_status,
        "requires_approval": policy_result["requires_approval"],
        "policy_reasons": policy_result["policy_reasons"],
    }


# ── Helpers ───────────────────────────────────────────────────────────────────

def _dim_scores_from_analyses(analyses: list[AIAnalysis]) -> dict[str, float]:
    """Compute approximate dimension scores from a cluster's analyses."""
    total = max(len(analyses), 1)
    product_bugs = sum(
        1 for a in analyses
        if a.failure_category == FailureCategory.PRODUCT_BUG and not a.is_flaky
    )
    infra = sum(
        1 for a in analyses if a.failure_category == FailureCategory.INFRASTRUCTURE
    )
    flaky = sum(1 for a in analyses if a.is_flaky)
    non_flaky_frac = (total - flaky) / total
    avg_conf = sum(a.confidence_score or 0 for a in analyses) / total
    cluster_size = len(analyses)  # 0 when empty — avoids false positive scores

    return {
        "user_impact":       min(100.0, (product_bugs / total) * 80 + cluster_size * 3),
        "env_sensitivity":   min(100.0, (infra / total) * 80),
        "reproducibility":   min(100.0, non_flaky_frac * 80),
        "regression_likely": min(100.0, 50.0 if product_bugs > 0 else 20.0),
        "hist_recurrence":   min(100.0, (1 - (avg_conf / 100)) * 60),
        "blast_radius":      min(100.0, cluster_size * 8),
        "diagnosis_conf":    max(0.0, 100.0 - avg_conf),
    }


def _composite_to_severity(composite: float) -> str:
    if composite >= 70:
        return "CRITICAL"
    if composite >= 50:
        return "HIGH"
    if composite >= 30:
        return "MEDIUM"
    return "LOW"


def _build_evidence_bundle(analyses: list[AIAnalysis], finding: Any) -> dict:
    stack_traces: list[str] = []
    log_anomalies: list[str] = []
    data_sources: set[str] = set()

    for a in analyses[:5]:
        for ev in (a.evidence_references or [])[:2]:
            src = str(ev.get("source", ""))
            excerpt = str(ev.get("excerpt", ""))[:300]
            if src:
                data_sources.add(src)
            if excerpt:
                stack_traces.append(f"[{src}] {excerpt}")

    if finding and finding.evidence:
        for ev in finding.evidence[:3]:
            src = str(ev.get("source", ""))
            excerpt = str(ev.get("excerpt", ""))[:300]
            if src:
                data_sources.add(src)
            log_anomalies.append(f"[{src}] {excerpt}" if excerpt else src)

    return {
        "stack_traces": stack_traces[:5],
        "log_anomalies": log_anomalies[:5],
        "data_sources": sorted(data_sources),
    }


async def _resolve_defect_owner_from_memory(
    db: AsyncSession,
    *,
    project_id: str,
    cluster_id: str,
    component: str | None,
    member_test_ids: list[str],
) -> dict[str, Any] | None:
    """Resolve candidate owner through canonical memory, if available."""
    try:
        from app.services.agent_memory_service import resolve_ownership_from_memory

        context = await resolve_ownership_from_memory(
            db,
            _uuid.UUID(str(project_id)),
            cluster_id=cluster_id,
            component=component,
            member_test_ids=member_test_ids,
        )
    except Exception as exc:
        logger.debug("Defect owner memory lookup skipped: %s", exc)
        return None
    if not context:
        return None
    ownership = context.get("ownership") or {}
    if not isinstance(ownership, dict):
        return None
    return ownership


def _deterministic_jira_content(cluster: FailureCluster) -> dict[str, Any]:
    """Build Jira-ready content without constructing an LLM client."""
    return {
        "title": cluster.label[:80],
        "description": f"Failure cluster '{cluster.label}' with {cluster.size} failures.",
        "severity": "HIGH",
        "component": "Unknown",
        "owner_team": "Unknown",
        "labels": ["automated-test", "cluster-promoted"],
        "duplicate_hint": cluster.label[:100],
    }


async def _generate_jira_content(
    cluster: FailureCluster,
    analyses: list[AIAnalysis],
    *,
    deterministic_only: bool = False,
) -> dict:
    if deterministic_only:
        return _deterministic_jira_content(cluster)

    analyses_json = json.dumps(
        [
            {
                "failure_category": _failure_category_value(a.failure_category),
                "root_cause_summary": a.root_cause_summary,
                "confidence_score": a.confidence_score,
            }
            for a in analyses[:5]
        ],
        indent=2,
    )

    evidence_json = json.dumps(
        [
            ev
            for a in analyses[:3]
            for ev in (a.evidence_references or [])[:2]
        ],
        indent=2,
    )

    prompt = _DEFECT_PROMPT.format(
        cluster_json=json.dumps(
            {
                "label": cluster.label,
                "size": cluster.size,
                "representative_error": (cluster.representative_error or "")[:300],
            }
        ),
        analyses_json=analyses_json,
        evidence_json=evidence_json or "No evidence collected",
    )

    try:
        llm = await get_llm(temperature=0.1)
        response = await llm.ainvoke(prompt)
        raw = response.content if hasattr(response, "content") else str(response)
        content = str(raw).strip()
        content = re.sub(r"^```(?:json)?\s*", "", content, flags=re.MULTILINE)
        content = re.sub(r"\s*```$", "", content, flags=re.MULTILINE)
        match = re.search(r"\{.*\}", content, re.DOTALL)
        if match:
            return _normalize_jira_content(json.loads(match.group()), cluster)
    except Exception as exc:
        logger.warning("LLM defect content generation failed: %s", exc)

    return _deterministic_jira_content(cluster)


# The ticket fields the candidate row stores, with the row's column limits.
_TICKET_TEXT_FIELDS: dict[str, Optional[int]] = {
    "title": 500,
    "description": None,
    "severity": 20,
    "component": 255,
    "owner_team": 255,
    "duplicate_hint": None,
}


def _ticket_text(value: Any) -> Optional[str]:
    """One ticket field as plain text, whatever JSON shape the model chose."""
    if value is None:
        return None
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, dict):
        lines = []
        for key, item in value.items():
            text = _ticket_text(item)
            if text:
                lines.append(f"{str(key).replace('_', ' ').capitalize()}: {text}")
        return "\n".join(lines) or None
    if isinstance(value, (list, tuple)):
        lines = [f"- {text}" for text in (_ticket_text(item) for item in value) if text]
        return "\n".join(lines) or None
    return str(value)


def _normalize_jira_content(parsed: Any, cluster: FailureCluster) -> dict[str, Any]:
    """The model's ticket JSON in the shape the candidate row can store.

    The model sometimes answers a field with an object or a list -- e.g.
    ``"description": {"what": ..., "why": ...}`` -- and asyncpg then refuses
    the whole INSERT ("expected str, got dict"), which lost every candidate of
    the run (reference K3s install, 2026-10-14). Each text field is rendered as text and
    clipped to its column; a missing or empty one takes the deterministic text.
    """
    fallback = _deterministic_jira_content(cluster)
    if not isinstance(parsed, dict):
        return fallback
    content: dict[str, Any] = dict(parsed)
    for field, limit in _TICKET_TEXT_FIELDS.items():
        text = _ticket_text(parsed.get(field)) or fallback[field]
        content[field] = text[:limit] if limit else text
    labels = parsed.get("labels")
    content["labels"] = (
        [text for text in (_ticket_text(label) for label in labels) if text]
        if isinstance(labels, list) else fallback["labels"]
    ) or fallback["labels"]
    return content


async def _still_open(db: AsyncSession, project_id: Any, defect_ids: list[str]) -> set[str]:
    """Which of ``defect_ids`` are open defects of the project, and no duplicates themselves.

    The memory and the vector collection keep what they were given. A defect
    they name can have been fixed since, or be a proposal that never became one.
    """
    wanted: list[_uuid.UUID] = []
    for value in defect_ids:
        try:
            wanted.append(_uuid.UUID(str(value)))
        except ValueError:
            continue
    if not wanted:
        return set()
    rows = await db.scalars(
        select(Defect.id).where(
            Defect.id.in_(wanted),
            Defect.project_id == _uuid.UUID(str(project_id)),
            Defect.resolution_status.in_(ACTIVE_STATUSES),
            Defect.is_duplicate.is_(False),
        )
    )
    return {str(row) for row in rows}


#: How many of the closest entries one search looks at, and how many searches
#: follow each other while everything close is a defect that is no longer open.
_NEAREST_DEFECTS = 10
_DEFECT_SEARCHES = 5


async def _find_duplicate_semantic(
    project_id: str,
    duplicate_hint: str,
    db: AsyncSession,
) -> tuple[Optional[str], bool]:
    """
    Find semantically similar open defects using ChromaDB.
    Falls back to difflib title similarity when ChromaDB is unavailable.
    Returns (duplicate_defect_id, found_bool).
    """
    try:
        from app.services.agent_memory_service import find_duplicate_defect_memory

        memory_match = await find_duplicate_defect_memory(
            db,
            _uuid.UUID(str(project_id)),
            duplicate_hint,
        )
        if memory_match.get("found"):
            remembered = str(memory_match.get("duplicate_defect_id"))
            if remembered in await _still_open(db, project_id, [remembered]):
                return remembered, True
        elif (memory_match.get("retrieval_audit") or {}).get("memory_entry_count"):
            return None, False
    except Exception as exc:
        logger.debug("Canonical memory duplicate check skipped: %s", exc)

    # Get open defects for this project
    try:
        result = await db.execute(
            select(Defect)
            .where(
                Defect.project_id == _uuid.UUID(project_id),
                Defect.resolution_status.in_(ACTIVE_STATUSES),
                Defect.is_duplicate.is_(False),
            )
            .order_by(Defect.created_at.desc())
            .limit(100)
        )
        open_defects = list(result.scalars().all())
    except Exception as exc:
        logger.debug("Could not load open defects for duplicate check: %s", exc)
        return None, False

    if not open_defects:
        return None, False

    # Try ChromaDB semantic similarity
    try:
        from app.services.storage_config_service import get_effective_storage_config

        from app.services import chroma_collections

        chroma_config = await get_effective_storage_config()
        # Per-PROJECT collection: a single shared "open_defects" collection
        # persists across calls and accumulates every project's defects, so a
        # nearest-neighbour query would return another tenant's defect —
        # leaking a foreign duplicate_of FK and suppressing a legitimate Jira
        # ticket. Namespacing by project keeps the dedup tenant-isolated, like
        # the PG and memory layers.
        #
        # W12: the ACTIVE generation's name (``open_defects_<project_id>`` on
        # the legacy generation, exactly as before) and embedding function,
        # resolved BEFORE the thread (the local bundled one on the legacy generation).
        target = await chroma_collections.resolve("open_defects", project_id=str(project_id))

        def _index_open_defects() -> Any:
            from app.db.chroma import get_chroma_client
            client = get_chroma_client(
                host=str(chroma_config["chroma_host"]),
                port=int(chroma_config["chroma_port"]),
            )
            coll = client.get_or_create_collection(target.name, **target.create_kwargs())
            # Upsert current open defects
            ids = [str(d.id) for d in open_defects if d.title]
            docs = [d.title or d.cluster_id or "" for d in open_defects if d.title]
            if ids and docs:
                coll.upsert(ids=ids, documents=docs)
            return coll

        def _close_ones(coll: Any) -> list[str]:
            results = coll.query(query_texts=[duplicate_hint[:200]], n_results=_NEAREST_DEFECTS)
            ids_list = cast(list[list[str]], results.get("ids") or [[]])[0]
            distances = cast(list[list[float]], results.get("distances") or [[]])[0]
            return [found for found, distance in zip(ids_list, distances) if distance < 0.4]

        collection = await asyncio.to_thread(_index_open_defects)
        for _search in range(_DEFECT_SEARCHES):
            close = await asyncio.to_thread(_close_ones, collection)
            if not close:
                break
            still_open = await _still_open(db, project_id, close)
            match_id = next((found for found in close if found in still_open), None)
            if match_id:
                return match_id, True
            # All fixed, deleted or marked duplicate since. They leave the
            # collection here, or they would hide the open one behind them.
            await asyncio.to_thread(collection.delete, ids=close)
    except Exception as exc:
        logger.debug(
            "ChromaDB duplicate check failed, falling back to difflib: %s", exc
        )

    # Fallback: difflib title similarity (the pure decision core, W16).
    for d in open_defects:
        candidate_title = d.title or d.cluster_id or ""
        if title_duplicate_ratio(duplicate_hint, candidate_title) > DUPLICATE_TITLE_RATIO:
            return str(d.id), True

    return None, False


#: A title pair whose ratio is ABOVE this is a duplicate (the fallback's rule).
DUPLICATE_TITLE_RATIO = 0.7


def title_duplicate_ratio(a: str, b: str) -> float:
    """``difflib`` similarity of two titles over their first 100 lower-cased chars.

    The decision core of ``_find_duplicate_semantic``'s fallback, extracted so
    the AI-eval replay (``ai_eval_runner``) can judge a golden title PAIR
    without touching a project's defects or its ChromaDB collection (the
    detector upserts every open defect before it queries). Side-effect free.
    """
    import difflib

    return difflib.SequenceMatcher(None, (a or "").lower()[:100], (b or "").lower()[:100]).ratio()


async def _create_jira_ticket(
    project_key: str,
    title: str,
    description: str,
    severity: str,
    labels: list[str],
) -> tuple[Optional[dict], Optional[str]]:
    """File a Jira ticket through the legacy client; ``(None, None)`` on any failure.

    W10 INT-01 (D-7): the Jira config saved in Admin → Integrations → Integrations is read
    on a short session of its own, CLOSED before the call (a failed read uses
    the environment); a refusal (offline, disabled, unconfigured, a blocked
    host) is swallowed like every other error here, logged with its reason.
    """
    try:
        from app.db.postgres import AsyncSessionLocal
        from app.services.defect_jira_service import resolve_jira_config
        from app.services.jira_client import JiraUnavailable, create_jira_issue, env_jira_config

        try:
            async with AsyncSessionLocal() as config_db:
                jira_cfg = await resolve_jira_config(config_db)
        except Exception as cfg_exc:  # noqa: BLE001 -- the environment is the documented fallback
            logger.warning("Jira config read failed (%s); using the environment", type(cfg_exc).__name__)
            jira_cfg = env_jira_config()

        try:
            ticket = await create_jira_issue(
                project_key=project_key,
                test_name=title[:255],
                run_id="defect-promotion",
                ai_summary=description[:1000],
                recommended_action=f"Severity: {severity}. Labels: {', '.join(labels) if labels else 'none'}",
                stack_trace="",
                dashboard_link="",
                cfg=jira_cfg,
            )
        except JiraUnavailable as unavailable:
            logger.warning("Jira ticket creation refused: %s", unavailable.reason)
            return None, None
        url = ticket.get("ticket_url") if ticket else None
        return ticket, url
    except Exception as exc:
        logger.warning("Jira ticket creation failed: %s", exc)
        return None, None
