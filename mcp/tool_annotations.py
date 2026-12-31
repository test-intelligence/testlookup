"""A title and behaviour hints for every MCP tool.

Assistant clients read these when they list the server's tools. Claude and
ChatGPT show the title, sort tools into "reads" and "writes", and decide from
the hints whether to ask the person before a call. The MCP defaults for a
tool that says nothing are the alarming ones (not read-only, destructive, open
world), so a server without hints has every read prompt like a delete, and
Anthropic's connector directory refuses a tool that has no title or no
read-only / destructive hint.

One table for the whole catalogue, applied where every tool is registered
(``untrusted.MarkedTools``), so a tool module cannot forget it: a tool with no
row here fails at start-up, and ``tests/test_mcp_tool_annotations.py`` checks
each ``read_only`` against what the tool's code can actually send.

What the hints mean here:

* ``read_only``: the tool sends nothing that changes TestLookup. A tool that
  *can* change something, even only with an optional argument or only after a
  browser approval, is not read-only.
* ``destructive``: the change replaces or ends something that exists (a policy,
  an assignee, a quarantine, an AI verdict), as opposed to only adding a record.
* ``idempotent``: repeating the same call leaves the same state.
* ``open_world``: the effect reaches outside TestLookup and the systems an
  administrator connected to it. Only the public share link does.

Hints are advice to the client, not access control. What a caller may do is
decided by the TestLookup API from their role and credential, by the browser
approval handoff (``write_approval``), and by ``TESTLOOKUP_MCP_READ_ONLY``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from mcp.types import ToolAnnotations

#: The longest tool name Anthropic's connector directory accepts.
MAX_TOOL_NAME_LENGTH = 64


@dataclass(frozen=True)
class ToolHints:
    """One tool's title and hints, in this server's own terms."""

    title: str
    read_only: bool = True
    destructive: bool = False
    idempotent: bool = True
    open_world: bool = False

    def annotations(self) -> ToolAnnotations:
        """The wire form. Every hint is stated, so no client falls back to a default."""
        return ToolAnnotations(
            title=self.title,
            readOnlyHint=self.read_only,
            destructiveHint=self.destructive,
            idempotentHint=self.idempotent,
            openWorldHint=self.open_world,
        )


def _read(title: str) -> ToolHints:
    return ToolHints(title=title)


def _write(
    title: str, *, destructive: bool = False, idempotent: bool = False, open_world: bool = False
) -> ToolHints:
    return ToolHints(
        title=title, read_only=False, destructive=destructive, idempotent=idempotent, open_world=open_world
    )


TOOL_HINTS: dict[str, ToolHints] = {
    # ── Sign-in and health ────────────────────────────────────────────────────
    # ``login`` stores a token in the stdio process and changes nothing in TestLookup; it is
    # not read-only because it changes which identity later calls use. It refuses on a network session.
    "login": _write("Sign in (local stdio only)", idempotent=True),
    "health_check": _read("Check TestLookup health"),
    "whoami": _read("Who am I, and what may I do"),
    # ── Projects ──────────────────────────────────────────────────────────────
    "list_projects": _read("List projects"),
    "get_project": _read("Get project"),
    "create_project": _write("Create project"),
    # ── Runs and test results ─────────────────────────────────────────────────
    "list_test_runs": _read("List test runs"),
    "get_run_details": _read("Get run details"),
    "get_run_timing": _read("Get run timing"),
    "list_test_cases": _read("List test results in a run"),
    "get_test_case": _read("Get test result"),
    "get_test_step_flips": _read("Get step-level flakiness"),
    # ── Metrics and analytics ─────────────────────────────────────────────────
    "get_dashboard_metrics": _read("Get dashboard metrics"),
    "get_test_trends": _read("Get test trends"),
    "get_flaky_tests": _read("List flaky tests"),
    "get_failure_categories": _read("Get failure categories"),
    "get_top_failing_tests": _read("List top failing tests"),
    "get_coverage_report": _read("Get suite coverage report"),
    "get_defects": _read("List defects (paged)"),
    "get_ai_analysis_summary": _read("Get AI analysis summary"),
    "get_chart_data": _read("Get chart data"),
    "get_execution_metrics": _read("Get execution time metrics"),
    # ── Search ────────────────────────────────────────────────────────────────
    "search_tests": _read("Search test results"),
    "search_test_cases": _read("Search test cases (legacy)"),
    "global_search": _read("Search everything"),
    # The names and shapes ChatGPT's deep research and company knowledge look for.
    "search": _read("Search tests, runs and releases"),
    "fetch": _read("Read a search result"),
    # ── AI analysis of a run ──────────────────────────────────────────────────
    "get_run_intelligence": _read("Get run intelligence"),
    "get_run_summary": _read("Get run summary"),
    "get_ai_history": _read("List AI analysis versions"),
    "diff_ai_versions": _read("Compare AI analysis versions"),
    "compare_ai_with_previous": _read("Compare AI analysis with the previous run"),
    "get_decision_trail": _read("Get AI decision trail"),
    "get_pipeline_status": _read("Get pipeline status"),
    "get_failure_clusters": _read("Get failure clusters"),
    "get_deep_findings": _read("Get deep investigation findings"),
    # Each of these starts work that stores a new analysis and can spend the project's AI budget.
    "trigger_ai_analysis": _write("Run AI root-cause analysis"),
    "trigger_deep_analysis": _write("Start deep investigation"),
    "refresh_intelligence": _write("Refresh run intelligence", idempotent=True),
    # ── Investigator agent and agent catalogue ────────────────────────────────
    "start_investigation": _write("Start investigation"),
    "get_investigation": _read("Get investigation"),
    "list_investigations": _read("List investigations"),
    "list_agents": _read("List agents"),
    "get_agent": _read("Get agent"),
    # A mutating agent can act on what it finds, so the cautious hint applies to the tool as a whole.
    "invoke_agent": _write("Run agent", destructive=True),
    "get_agent_invocation": _read("Get agent invocation"),
    "list_agent_actions": _read("List agent actions"),
    # ── Release readiness and reports ─────────────────────────────────────────
    "list_releases": _read("List releases"),
    "check_release_readiness": _read("Check release readiness"),
    "check_run_release_readiness": _read("Check run release readiness"),
    # Reads the stored verdict; with ``evaluate=true`` it records a fresh evaluation.
    "get_release_gate": _write("Get release gate verdict"),
    # The one tool whose effect leaves TestLookup: anyone holding the link can read the report.
    "create_share_link": _write("Create public share link", open_world=True),
    # ── Compliance packs ──────────────────────────────────────────────────────
    "list_compliance_packs": _read("List compliance packs"),
    "generate_compliance_pack": _write("Generate compliance pack"),
    # A POST that checks a signature and stores nothing (``client.READ_ONLY_POSTS``).
    "verify_compliance_pack": _read("Verify compliance pack"),
    # ── Flaky-test quarantine ─────────────────────────────────────────────────
    "list_quarantine_requests": _read("List quarantine requests"),
    "get_quarantine_stats": _read("Get quarantine statistics"),
    # The tool says so itself: a live request for the same test is added to, never duplicated.
    "propose_quarantine": _write("Propose quarantine", idempotent=True),
    "approve_quarantine": _write("Approve quarantine", destructive=True),
    "reject_quarantine": _write("Reject quarantine", destructive=True),
    "release_quarantine": _write("Release quarantine", destructive=True),
    "promote_ready_quarantines": _write("Release recovered quarantines", destructive=True),
    # ── Defects ───────────────────────────────────────────────────────────────
    "list_defects": _read("List defects"),
    # Shows what a defect would say and where a person files it; it files nothing (``create_defect`` until
    # issue 989: a tool that never creates must not be named as if it did).
    "preview_defect": _read("Preview a defect (files nothing)"),
    # ── LLM cost ──────────────────────────────────────────────────────────────
    "get_billing_overview": _read("Get LLM cost overview"),
    "get_project_llm_usage": _read("Get project LLM usage"),
    "get_project_llm_quota": _read("Get project LLM budget"),
    # ── Governance ────────────────────────────────────────────────────────────
    "list_release_gate_policies": _read("List release gate policies"),
    "list_saved_views": _read("List saved views"),
    "list_digest_subscriptions": _read("List digest subscriptions"),
    "list_ownership_rules": _read("List ownership rules"),
    "list_feature_flags": _read("List feature flags"),
    "check_feature_flag": _read("Check feature flag"),
    "list_pending_reviews": _read("List pending AI reviews"),
    "list_project_activity": _read("List project activity"),
    "get_activity_event": _read("Get activity event"),
    # ── Triage writes ─────────────────────────────────────────────────────────
    "correct_classification": _write("Correct AI classification", destructive=True),
    "record_fix_outcome": _write("Record fix outcome"),
    "get_assignment_options": _read("List assignment options"),
    "assign_failure": _write("Reassign failure", destructive=True, idempotent=True),
    "get_transition_policy": _read("Get notification policy"),
    "set_transition_policy": _write("Replace notification policy", destructive=True, idempotent=True),
    # ── Test management ───────────────────────────────────────────────────────
    "list_pull_requests": _read("List tracked pull requests"),
    "get_pr_draft_status": _read("Get PR draft status"),
    "request_pr_drafts": _write("Request PR drafts"),
    "list_managed_test_cases": _read("List authored test cases"),
    "get_managed_test_case": _read("Get authored test case"),
    "list_test_plans": _read("List test plans"),
    "get_test_plan_run": _read("Get test plan run"),
    "create_draft_test_case": _write("Create draft test case"),
    # The version before the edit stays in the case's history, but the case itself reads differently.
    "propose_test_case_edit": _write("Edit test case", destructive=True, idempotent=True),
    "record_test_result": _write("Record test plan result"),
}


class MissingToolHints(LookupError):
    """A tool was registered that has no row in :data:`TOOL_HINTS`."""


def registration(name: str) -> dict[str, Any]:
    """The ``title`` and ``annotations`` to register ``name`` with.

    Raises :class:`MissingToolHints` for a tool that has no row, so a new tool
    cannot be published with the protocol's defaults.
    """
    hints = TOOL_HINTS.get(name)
    if hints is None:
        raise MissingToolHints(
            f"MCP tool {name!r} has no entry in mcp/tool_annotations.py TOOL_HINTS. Add one: a title, and "
            "_read(...) if the tool can send nothing that changes TestLookup, otherwise _write(...)."
        )
    if len(name) > MAX_TOOL_NAME_LENGTH:
        raise ValueError(
            f"MCP tool name {name!r} is {len(name)} characters; assistant directories accept at most "
            f"{MAX_TOOL_NAME_LENGTH}."
        )
    return {"title": hints.title, "annotations": hints.annotations()}
