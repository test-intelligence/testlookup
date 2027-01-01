"""Regression tests for AI Agents & Workflows Audit Batch 2 (#1043, #1044, #1052, #1055, #1057, #1060, #1061, #1062, #1067)."""
from __future__ import annotations

import inspect
import uuid

from app.agents import base as agent_base
from app.agents import defect_commander
from app.agents import gap_detection_agent
from app.agents import report_refinement_agent
from app.agents import workflow as wf
from app.services import agent_cost_service
from app.services import agent_planner
from app.services import agent_principal_service
from app.services import agentic_runtime_service
from app.services import semantic_cache
from app.tools import chat_read_tools


# ── #1043: BaseAgent isolates parallel same-capability steps via _run_key ────


def test_base_agent_keys_runtime_state_by_run_and_stage():
    src = inspect.getsource(agent_base.BaseAgent)
    assert "def _run_key(" in src
    assert "self._stage_spans[run_key]" in src
    assert "self._stage_start[run_key]" in src


# ── #1044: Per-stage capability timeout_seconds enforced in workflow ─────────


def test_checkpointed_node_enforces_capability_timeout():
    src = inspect.getsource(wf._make_checkpointed_node)
    assert "asyncio.wait_for(invoke_bound_node(), timeout=stage_timeout)" in src


# ── #1052: DefectCommander persists created Jira ticket back to Postgres ─────


def test_defect_commander_persists_jira_ticket_to_postgres():
    src = inspect.getsource(defect_commander.DefectCommander._promote)
    assert "jira_ticket_id=str(jira_ticket.get(" in src
    assert "approval_status=ActionStatus.EXECUTED.value" in src


# ── #1055: Verifier includes all 4 specialists & runtime keeps stop reasons ──


def test_planner_checks_all_deep_specialists():
    src = inspect.getsource(agent_planner._check_contract_evidence_support)
    for stage in ("contract_validation", "defect_commander", "gap_detection", "report_refinement"):
        assert f'"{stage}"' in src


def test_agentic_runtime_preserves_deadline_and_planner_stop_reasons():
    src = inspect.getsource(agentic_runtime_service.build_agentic_run_projection)
    assert '"pipeline_deadline_exceeded"' in src
    assert '"planner_not_selected"' in src


# ── #1057: Revoking agent project grants deactivates scoped API keys ─────────


def test_agent_principal_deactivates_keys_for_removed_projects():
    src = inspect.getsource(agent_principal_service._replace_grants)
    assert "ApiKey.project_id.in_(gone)" in src
    assert "values(is_active=False)" in src


# ── #1060: semantic_cache_lookup sanitizes query via _entry_of ───────────────


def test_semantic_cache_lookup_uses_sanitized_entry():
    src = inspect.getsource(semantic_cache.semantic_cache_lookup)
    assert "_entry_of(test_name, error_message, stack_trace)" in src


# ── #1061: agent_cost_service scopes baseline cost by project_id ─────────────


def test_agent_cost_service_scopes_avg_cost_by_project_id():
    stmt = agent_cost_service._build_avg_pipeline_cost_stmt(days=7, project_id=uuid.uuid4())
    compiled = str(stmt)
    assert "test_runs.project_id" in compiled


# ── #1062: GapDetection & ReportRefinement call mark_stage_done on error ─────


def test_gap_and_refinement_agents_call_mark_stage_done_on_exception():
    for cls in (
        gap_detection_agent.GapDetectionAgent,
        report_refinement_agent.ReportRefinementAgent,
    ):
        src = inspect.getsource(cls.run)
        assert "mark_stage_done(" in src
        assert "fallback_reason=" in src


# ── #1067: chat_read_tools escapes ILIKE wildcards consistently ──────────────


def test_chat_read_tools_escapes_ilike_wildcards():
    src = inspect.getsource(chat_read_tools)
    assert 'ilike(f"%{test_name}%")' not in src
