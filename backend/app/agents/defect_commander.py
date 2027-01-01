"""
Defect Commander Agent.

Takes a high-confidence failure cluster and produces a promoted defect with:
  - 7-dimension criticality score (same dimensions as ReleaseRiskAgent)
  - Severity recommendation (CRITICAL / HIGH / MEDIUM / LOW)
  - Component / affected service
  - Probable owner team
  - Jira-ready title, description, and evidence bundle
  - Duplicate detection (checks for open defects with similar root cause)

Exposes:
  POST /api/v1/agents/defect-command
    Body: { cluster_id, test_run_id, project_id, project_key (jira) }
    Returns: promoted defect with Jira ticket reference (if Jira enabled)
"""
import structlog
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.base import BaseAgent
from app.core.config import settings
from app.db.postgres import AsyncSessionLocal
from app.services.action_policy import (
    ActionStatus,
    check_jira_ticket_creation_policy,
)
from app.models.postgres import (
    AIAnalysis, Defect, FailureCluster, TestCase,
)
from app.services.criticality_service import (
    compute_composite,
    diagnosis_confidence,
    get_scoring_model_info,
    score_cluster,
)
from app.services.pipeline_lease import LeaseLost
from app.services.tool_call_idempotency import JIRA_TICKET_TOOL, ToolCallFailed, run_once
from app.services.defect_promotion_service import (
    DEFECT_TITLE_MAX,
    _build_evidence_bundle,
    _composite_to_severity,
    _create_jira_ticket,
    _dim_scores_from_analyses,
    _find_duplicate_semantic,
    _generate_jira_content,
)
from app.services.cluster_snapshot import is_current_snapshot
from app.services.defect_status import ACTIVE_STATUSES

logger = structlog.get_logger("agents.defect_commander")


class DefectCommander(BaseAgent):
    stage_name = "defect_commander"

    @staticmethod
    async def _jira_content_for_state(
        state: dict,
        cluster: FailureCluster,
        analyses: list[AIAnalysis],
    ) -> dict:
        """Honor the pipeline-wide cost decision for Jira enrichment."""
        deterministic_only = bool(state.get("_cost_budget_block")) or state.get(
            "_cost_budget_mode_override"
        ) in {"ml", "rules"}
        return await _generate_jira_content(
            cluster,
            analyses,
            deterministic_only=deterministic_only,
        )

    @staticmethod
    def select_cluster_id(state: dict) -> Optional[str]:
        """Pick the one cluster to promote, deterministically.

        ``_promote`` acts on a single cluster, but the deep pipeline carries a
        LIST. Largest cluster first — it represents the most failing tests, so
        it is the defect worth filing — with the cluster id as tie-break so two
        equal-sized clusters always resolve the same way. A non-deterministic
        choice here would file a different defect on each re-run of the same
        evidence, which is the sort of thing nobody notices until it has been
        happening for months.

        An explicit ``cluster_id`` in state always wins: that is how the
        standalone endpoint drives this agent, and it must keep working.
        """
        explicit = state.get("cluster_id")
        if explicit:
            return str(explicit)
        clusters = state.get("failure_clusters") or []
        if not isinstance(clusters, list):
            return None
        candidates = [c for c in clusters if isinstance(c, dict) and c.get("cluster_id")]
        if not candidates:
            return None
        best = sorted(
            candidates,
            key=lambda c: (
                -int(c.get("size") or len(c.get("member_test_ids") or [])),
                str(c.get("cluster_id")),
            ),
        )[0]
        return str(best["cluster_id"])

    def disabled_delta(self) -> dict:
        """Delta for the flag-disabled branch — a skip, not a run.

        No lifecycle call: the stage genuinely did not execute, so it must not
        appear in the timeline as if it had. This agent MUTATES (it writes a
        Defect row and, when Jira is configured, files a ticket), so the
        difference between "skipped" and "ran and found nothing" is the
        difference between two very different answers to "why is there no
        defect for this run?".
        """
        return {
            "defect_promotion": None,
            "skipped_stages": [self.stage_name],
            "completed_stages": [self.stage_name],
            "current_stage": "gap_detection",
            "errors": [],
        }

    async def run(self, state: dict) -> dict:
        pipeline_run_id = state["pipeline_run_id"]
        project_id = state["project_id"]

        await self.mark_stage_running(pipeline_run_id)
        await self.broadcast_progress(
            project_id,
            {"status": "running", "message": "Promoting failure cluster to defect…"},
        )

        cluster_id = self.select_cluster_id(state)
        if not cluster_id:
            # Ran, looked, found no cluster to promote. That is a result, and a
            # mutating stage that produced no mutation has to say so rather
            # than leave an absence for someone to interpret.
            await self.log_decision(
                pipeline_run_id,
                decision_point="defect_promotion",
                chosen="no_cluster",
                rationale="the run carried no failure cluster to promote",
                alternatives=["promoted"],
            )
            await self.mark_stage_done(
                pipeline_run_id,
                result_data={"defect_id": None, "clusters_available": 0},
                fallback_reason="no_failure_cluster",
            )
            return {
                "defect_promotion": None,
                "completed_stages": [self.stage_name],
                "current_stage": "gap_detection",
                "errors": [],
            }

        try:
            result = await self._promote({**state, "cluster_id": cluster_id})
        except LeaseLost:
            # The ticket guard fences its claim; a reclaimed attempt stops here
            # instead of being recorded as an ordinary promotion failure.
            raise
        except Exception as exc:
            # A timeout often has no text of its own.
            message = str(exc) or type(exc).__name__
            logger.error(
                "defect_commander_failed", error=message, exc_info=True,
            )
            await self.log_decision(
                pipeline_run_id,
                decision_point="defect_promotion",
                chosen="not_promoted",
                rationale="promotion failed; no defect was created for this cluster",
                alternatives=["promoted"],
                context={"error_type": type(exc).__name__},
            )
            await self.mark_stage_done(pipeline_run_id, error=message)
            return {
                "defect_promotion": None,
                "completed_stages": ["defect_commander"],
                "current_stage": "gap_detection",
                "errors": [message],
            }

        # Promotion creates a tracked defect and assigns a severity -- a
        # mutating, externally-visible outcome, which is exactly the kind the
        # trail exists to explain.
        already_open = result.get("duplicate_defect_id") == result.get("defect_id")
        await self.log_decision(
            pipeline_run_id,
            decision_point="defect_promotion",
            chosen="already_open" if already_open else str(result.get("severity") or "promoted"),
            rationale=(
                f"cluster already has open defect {result.get('defect_id')}; no second one was created"
                if already_open
                else f"cluster promoted to defect {result.get('defect_id')}"
            ),
            context={
                "defect_id": str(result.get("defect_id") or ""),
                "severity": result.get("severity"),
            },
        )
        await self.mark_stage_done(
            pipeline_run_id,
            result_data={"defect_id": result.get("defect_id"), "severity": result.get("severity")},
        )
        await self.broadcast_progress(project_id, {
            "status": "completed",
            "defect_severity": result.get("severity"),
        })

        return {
            "defect_promotion": result,
            "completed_stages": ["defect_commander"],
            "current_stage": "gap_detection",
            "errors": [],
        }

    # ── Promotion logic ───────────────────────────────────────────────────────

    async def _promote(self, state: dict) -> dict:
        cluster_id: str = state["cluster_id"]
        test_run_id: str = state["test_run_id"]
        project_id: str = state["project_id"]
        project_key: Optional[str] = state.get("project_key")
        key_refused: Optional[str] = None

        async with AsyncSessionLocal() as db:
            # Load cluster
            cluster_result = await db.execute(
                select(FailureCluster).where(
                    FailureCluster.cluster_id == cluster_id,
                    FailureCluster.test_run_id == test_run_id,
                    is_current_snapshot(),
                )
            )
            cluster = cluster_result.scalar_one_or_none()
            if not cluster:
                raise ValueError(f"Cluster {cluster_id} not found for run {test_run_id}")

            member_ids = cluster.member_test_ids or []

            # The database allows one open defect per test case. Running this
            # again for the same run (a retry, the command endpoint) names the
            # defect the first run made, before any model call is paid for.
            existing = await self._active_defect_of(db, project_id, member_ids)
            if existing is not None:
                return self._already_open(existing, cluster_id)

            # Load analyses for cluster members
            analyses_result = await db.execute(
                select(AIAnalysis)
                .join(TestCase, AIAnalysis.test_case_id == TestCase.id)
                .where(TestCase.id.in_(member_ids))
                .limit(10)
            )
            analyses = list(analyses_result.scalars().all())

            # Check for duplicate open defects via semantic similarity
            duplicate_id, duplicate_detected = await _find_duplicate_semantic(
                project_id=project_id,
                duplicate_hint=cluster.label,
                db=db,
            )

            # The Jira account is shared by every project. Whatever handed this
            # agent a key, it files only under one the project may use: the
            # route's signed-in person decides for the standalone run, and a
            # pipeline run (nobody signed in) is held to the project's key or
            # the instance default.
            project_key, key_refused = await project_key_for_filing(
                db, project_id, project_key, state.get("jira_key_actor"),
            )

        # Compute 7-dimension criticality score via criticality_service
        model_info = get_scoring_model_info()
        all_dim_scores = _dim_scores_from_analyses(analyses)
        dim_scores = score_cluster(
            cluster={"member_test_ids": member_ids},
            all_dim_scores=all_dim_scores,
            total_analyses=max(len(member_ids), 1),
            member_count=len(member_ids),
        )
        composite = sum(
            dim_scores.get(d["name"], 0) * d["weight"]
            for d in model_info["dimensions"]
        )
        composite = round(composite, 1)
        severity = _composite_to_severity(composite)

        # A pipeline-wide cost downgrade applies to every descendant,
        # including this optional deep specialist.
        jira_content = await self._jira_content_for_state(state, cluster, analyses)

        # A Jira ticket is an external, human-visible mutation whose title,
        # description and owner_team come from LLM output generated over raw
        # ingested failure text. This agent used to file it immediately, in the
        # same call stack, with no approval step and no offline check — the one
        # mutating agent that skipped the pattern the rest of the codebase uses
        # (re-audit finding C4).
        #
        # It now runs the SAME gate as the service promotion path:
        # check_jira_ticket_creation_policy always requires human approval for
        # ActionType.JIRA_TICKET_CREATION, and AI_OFFLINE_MODE is a hard kill
        # switch above any integration flag. The agent proposes; the defect row
        # carries PENDING_REVIEW and a reviewer approves it through the existing
        # defect endpoints.
        policy_result = await check_jira_ticket_creation_policy(
            project_id=project_id,
            confidence_score=diagnosis_confidence(dim_scores),
            failure_category=(analyses[0].failure_category if analyses else None),
            source="defect_commander",
        )
        # .value, not str() — see defect_promotion_service for why.
        initial_status = ActionStatus(policy_result["initial_status"]).value
        offline = settings.AI_OFFLINE_MODE
        # DEF-06: the approval queue links the run and, on approve, files the
        # ticket in the project key the commander was given. Its defects are
        # always pending_review (the Jira policy), so they reach the ledger
        # and the defect.promoted webhook through review-approve, not here.
        policy_result = {
            **policy_result,
            "source_run_id": str(test_run_id) if test_run_id else None,
            "jira_project_key": (project_key or "").strip() or None,
        }

        # Persist as Defect record
        defect_id = await self._persist_defect(
            test_run_id=test_run_id,
            project_id=project_id,
            cluster=cluster,
            analyses=analyses,
            dim_scores=dim_scores,
            severity=severity,
            jira_content=jira_content,
            duplicate_id=duplicate_id,
            duplicate_detected=duplicate_detected,
            approval_status=initial_status,
            policy_evaluation=policy_result,
        )

        jira_ticket: Optional[dict] = None
        if duplicate_detected:
            jira_blocked_reason: Optional[str] = "duplicate_detected"
        elif key_refused:
            jira_blocked_reason = key_refused
        elif not project_key:
            jira_blocked_reason = "no_jira_project_key"
        elif offline:
            jira_blocked_reason = "offline_mode"
        elif initial_status != ActionStatus.APPROVED:
            jira_blocked_reason = "pending_review"
        else:
            jira_blocked_reason = None

            async def _file_ticket() -> dict:
                ticket, _url = await _create_jira_ticket(
                    project_key=project_key,
                    title=jira_content.get("title", cluster.label),
                    description=jira_content.get("description", ""),
                    severity=severity,
                    labels=jira_content.get("labels", []),
                )
                if not ticket:
                    # _create_jira_ticket swallows its own errors. Without this
                    # the ledger would record "executed" for a ticket that was
                    # never filed, and a retry would replay nothing forever.
                    raise ToolCallFailed("jira_ticket_not_created")
                return dict(ticket)

            # E7.6: at most one ticket per (cluster, test run), however many
            # times this stage is re-run after a crash.
            try:
                outcome = await run_once(
                    project_id=project_id,
                    tool=JIRA_TICKET_TOOL,
                    scope_id=test_run_id,
                    subject_id=cluster_id,
                    target_type="failure_cluster",
                    request_payload={
                        "project_key": project_key,
                        "cluster_id": cluster_id,
                        "severity": severity,
                    },
                    call=_file_ticket,
                    pipeline_run_id=state.get("pipeline_run_id"),
                    test_run_id=test_run_id,
                    fencing_token=state.get("_fencing_token"),
                )
            except ToolCallFailed:
                outcome = None
                jira_blocked_reason = "jira_create_failed"
            if outcome is not None and outcome.status == "outcome_unknown":
                jira_blocked_reason = "tool_call_outcome_unknown"
            elif outcome is not None:
                jira_ticket = outcome.result
                if isinstance(jira_ticket, dict) and jira_ticket.get("key"):
                    from sqlalchemy import update as sa_update  # noqa: PLC0415

                    async with AsyncSessionLocal() as db:
                        if hasattr(db, "commit"):
                            await db.execute(
                                sa_update(Defect)
                                .where(Defect.id == defect_id)
                                .values(
                                    jira_ticket_id=str(jira_ticket.get("key")),
                                    jira_ticket_url=(
                                        str(jira_ticket.get("url"))
                                        if jira_ticket.get("url")
                                        else None
                                    ),
                                    approval_status=ActionStatus.EXECUTED.value,
                                )
                            )
                            await db.commit()
                    initial_status = ActionStatus.EXECUTED.value

        return {
            "defect_id": str(defect_id),
            "cluster_id": cluster_id,
            "severity": severity,
            "criticality_scores": dim_scores,
            "composite_score": composite,
            "title": jira_content.get("title", cluster.label),
            "owner_team": jira_content.get("owner_team"),
            "component": jira_content.get("component"),
            "duplicate_detected": duplicate_detected,
            "duplicate_defect_id": duplicate_id,
            "jira_ticket": jira_ticket,
            "approval_status": initial_status,
            "requires_approval": policy_result["requires_approval"],
            "policy_reasons": policy_result["policy_reasons"],
            "jira_blocked_reason": jira_blocked_reason,
        }

    @staticmethod
    async def _active_defect_of(db: AsyncSession, project_id: str, member_ids: list) -> Optional[Defect]:
        """The open defect on the test case a promotion would link, if there is one."""
        import uuid as _uuid

        try:
            test_case_id = _uuid.UUID(str(member_ids[0]))
        except (IndexError, ValueError):
            return None
        return (
            await db.execute(
                select(Defect)
                .where(
                    Defect.project_id == project_id,
                    Defect.test_case_id == test_case_id,
                    Defect.resolution_status.in_(ACTIVE_STATUSES),
                )
                .order_by(Defect.created_at.asc(), Defect.id.asc())
                .limit(1)
            )
        ).scalar_one_or_none()

    @staticmethod
    def _already_open(defect: Defect, cluster_id: str) -> dict:
        """``_promote``'s answer when the defect exists: it, named as the duplicate."""
        return {
            "defect_id": str(defect.id),
            "cluster_id": cluster_id,
            "severity": defect.severity,
            "criticality_scores": defect.criticality_scores or {},
            "composite_score": compute_composite(defect.criticality_scores or {}),
            "title": defect.title,
            "owner_team": defect.owner_team,
            "component": defect.component,
            "duplicate_detected": True,
            "duplicate_defect_id": str(defect.id),
            "jira_ticket": None,
            "approval_status": defect.approval_status,
            "requires_approval": defect.approval_status == ActionStatus.PENDING_REVIEW.value,
            "policy_reasons": [],
            "jira_blocked_reason": "duplicate_detected",
        }

    # ── Persistence ───────────────────────────────────────────────────────────

    async def _persist_defect(
        self,
        test_run_id: str,
        project_id: str,
        cluster: FailureCluster,
        analyses: list,
        dim_scores: dict,
        severity: str,
        jira_content: dict,
        duplicate_id: Optional[str] = None,
        duplicate_detected: bool = False,
        approval_status: Optional[str] = None,
        policy_evaluation: Optional[dict] = None,
    ):
        import uuid as _uuid

        first_test_id = (cluster.member_test_ids or [None])[0]
        evidence_bundle = _build_evidence_bundle(analyses, None)

        async with AsyncSessionLocal() as db:
            # Find a valid test_case_id from the cluster
            tc_id = None
            if first_test_id:
                try:
                    tc_result = await db.execute(
                        select(TestCase.id).where(
                            TestCase.id == _uuid.UUID(str(first_test_id))
                        )
                    )
                    tc_id = tc_result.scalar_one_or_none()
                except Exception:
                    pass

            defect = Defect(
                test_case_id=tc_id,
                project_id=project_id,
                cluster_id=cluster.cluster_id,
                title=jira_content.get("title", cluster.label[:80])[:DEFECT_TITLE_MAX],
                description=jira_content.get("description", ""),
                severity=severity,
                component=jira_content.get("component", "Unknown"),
                owner_team=jira_content.get("owner_team", "Unknown"),
                labels=jira_content.get("labels", []),
                criticality_scores=dim_scores,
                evidence_bundle=evidence_bundle,
                ai_confidence_score=diagnosis_confidence(dim_scores),
                failure_category=analyses[0].failure_category if analyses else None,
                resolution_status="OPEN",
                is_duplicate=duplicate_detected,
                duplicate_of=_uuid.UUID(duplicate_id) if duplicate_id else None,
                approval_status=approval_status or ActionStatus.PENDING_REVIEW.value,
                policy_evaluation=policy_evaluation,
            )
            db.add(defect)
            await db.commit()
            await db.refresh(defect)
            # VIZ-212: a new OPEN defect changes the cached dashboard's counts.
            from app.services.cache_service import bump_analytics_epoch

            await bump_analytics_epoch(project_id)
            return defect.id


# ── Standalone runner ─────────────────────────────────────────────────────────

async def project_key_for_filing(
    db: Any, project_id: str, project_key: Optional[str], actor: Any,
) -> tuple[Optional[str], Optional[str]]:
    """``(key to file under, why it was dropped)`` for a Jira project key handed to the agent.

    No key: ``(None, None)``, nothing is filed (as before). A key the project
    may not use for ``actor`` (``None``: nobody signed in) is dropped with the
    blocked reason ``jira_key_not_allowed``: the defect is still saved locally.
    """
    if not project_key or not str(project_key).strip():
        return None, None
    from fastapi import HTTPException

    from app.services.defect_jira_service import JIRA_KEY_NOT_ALLOWED, resolve_jira_project_key

    try:
        return await resolve_jira_project_key(db, project_id, actor, project_key), None
    except HTTPException:
        logger.warning("Defect commander dropped a Jira project key the project may not use")
        return None, JIRA_KEY_NOT_ALLOWED


async def run_defect_commander(
    cluster_id: str,
    test_run_id: str,
    project_id: str,
    project_key: Optional[str] = None,
    *,
    actor: Any = None,
) -> dict:
    """Standalone entry point for POST /api/v1/agents/defect-command.

    ``actor`` is the signed-in person of that route: their role in the project
    decides which Jira project key the run may file under.
    """
    import uuid

    fake_pipeline_id = str(uuid.uuid4())
    state = {
        "pipeline_run_id": fake_pipeline_id,
        "cluster_id": cluster_id,
        "test_run_id": test_run_id,
        "project_id": project_id,
        "project_key": project_key,
        # Never serialised: this state lives for one in-process call.
        "jira_key_actor": actor,
    }

    from app.services.llm_cost_reservation import cost_budget_scope

    agent = _StandaloneCommander()
    # R-B45-R2-2 (the Regression Watchman's class): the Jira content is a
    # priced LLM call, and outside the pipeline graph nothing else opens a
    # cost scope. The route has already checked the run belongs to project_id.
    with cost_budget_scope(project_id):
        return await agent._promote(state)


class _StandaloneCommander(DefectCommander):
    """Variant that skips DB stage tracking."""

    async def mark_stage_running(self, pipeline_run_id: str, **kwargs: Any) -> None:
        pass

    async def mark_stage_done(
        self,
        pipeline_run_id: str,
        result_data: dict[Any, Any] | None = None,
        error: str | None = None,
        **kwargs: Any,
    ) -> None:
        pass

    async def broadcast_progress(self, project_id: str, payload: dict) -> None:
        pass
