"""Named toolsets: which tools this server offers, chosen by one setting.

Every session used to be given every tool before the first question: 91 tool
descriptions, of which a person asking "why did last night's run fail" needs
perhaps eight. ``TESTLOOKUP_MCP_TOOLSETS`` names the sets to offer, separated
by commas; ``all`` offers everything. Left unset, the server offers ``core``:
the reads that answer questions about projects, runs, failures, flaky tests,
trends and release readiness. ``core`` is always offered; naming another set
adds it.

Every tool is in exactly one set (``tests/test_mcp_toolsets.py`` holds that, and
that ``core`` stays at 25 tools or fewer). A tool outside the offered sets is
not registered, so it is not listed and costs the assistant nothing. It is not
a dead end either: a call to it is answered with the set it is in and the
setting that offers it (:class:`WayOut`), the server's instructions list the
sets, and ``whoami`` lists the ones that are off.

Three settings decide what a session can do, and they are independent:

* ``TESTLOOKUP_MCP_TOOLSETS``: which tools are offered at all.
* ``TESTLOOKUP_MCP_DISABLED_TOOLS``: single tools taken out of the offered sets.
* ``TESTLOOKUP_MCP_READ_ONLY``: offered tools stay listed, and every request
  that would change something is refused before it is sent.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any, Optional

SETTING = "TESTLOOKUP_MCP_TOOLSETS"
DISABLED_SETTING = "TESTLOOKUP_MCP_DISABLED_TOOLS"

CORE = "core"
TRIAGE = "triage"
TEST_MANAGEMENT = "test-management"
ADMIN = "admin"
#: Not a set of its own: every set.
ALL = "all"
DEFAULT = CORE
#: The most tools ``core`` may hold (issue 989's acceptance check).
CORE_LIMIT = 25

#: What each set is for, in the words the instructions and ``whoami`` use.
SUMMARIES: dict[str, str] = {
    CORE: "read projects, releases, runs, test results, failures, flaky tests, trends, search and release readiness",
    TRIAGE: (
        "deeper reads of a run and work on failures: timing, execution metrics, coverage, AI analysis and its "
        "history, investigations, defect previews, quarantine, assignment, classification feedback, "
        "notification policy, share links"
    ),
    TEST_MANAGEMENT: "authored test cases, test plans and their runs, and test drafts for pull requests",
    ADMIN: (
        "sign-in, project creation, release gates and other governance, LLM cost, compliance packs, agents "
        "and the activity log"
    ),
}

TOOLSETS: dict[str, tuple[str, ...]] = {
    CORE: (
        "whoami",
        "health_check",
        "list_projects",
        "get_project",
        "list_releases",
        "list_test_runs",
        "get_run_details",
        "list_test_cases",
        "get_test_case",
        "get_run_intelligence",
        "get_failure_clusters",
        "get_failure_categories",
        "get_top_failing_tests",
        "get_flaky_tests",
        "get_test_trends",
        "get_dashboard_metrics",
        "get_chart_data",
        "get_defects",
        "search_tests",
        "global_search",
        "search",
        "fetch",
        "check_release_readiness",
        "check_run_release_readiness",
    ),
    TRIAGE: (
        # More about one run or one test
        "get_run_timing",
        "get_run_summary",
        "get_test_step_flips",
        "get_execution_metrics",
        "get_coverage_report",
        "search_test_cases",
        # AI analysis of a run
        "get_ai_analysis_summary",
        "get_ai_history",
        "diff_ai_versions",
        "compare_ai_with_previous",
        "get_decision_trail",
        "get_pipeline_status",
        "get_deep_findings",
        "trigger_ai_analysis",
        "trigger_deep_analysis",
        "refresh_intelligence",
        "start_investigation",
        "get_investigation",
        "list_investigations",
        "list_pending_reviews",
        "list_agent_actions",
        # Defects
        "list_defects",
        "preview_defect",
        # Quarantine
        "list_quarantine_requests",
        "get_quarantine_stats",
        "propose_quarantine",
        "approve_quarantine",
        "reject_quarantine",
        "release_quarantine",
        "promote_ready_quarantines",
        # Feedback, assignment, notifications, sharing
        "correct_classification",
        "record_fix_outcome",
        "get_assignment_options",
        "assign_failure",
        "get_transition_policy",
        "set_transition_policy",
        "create_share_link",
    ),
    TEST_MANAGEMENT: (
        "list_managed_test_cases",
        "get_managed_test_case",
        "list_test_plans",
        "get_test_plan_run",
        "create_draft_test_case",
        "propose_test_case_edit",
        "record_test_result",
        "list_pull_requests",
        "get_pr_draft_status",
        "request_pr_drafts",
    ),
    ADMIN: (
        "login",
        "create_project",
        "get_release_gate",
        "list_release_gate_policies",
        "list_saved_views",
        "list_digest_subscriptions",
        "list_ownership_rules",
        "list_feature_flags",
        "check_feature_flag",
        "get_billing_overview",
        "get_project_llm_usage",
        "get_project_llm_quota",
        "list_compliance_packs",
        "generate_compliance_pack",
        "verify_compliance_pack",
        "list_agents",
        "get_agent",
        "invoke_agent",
        "get_agent_invocation",
        "list_project_activity",
        "get_activity_event",
    ),
}

#: A name this server used to list, and the tool that took its place. Not listed; a call is answered with the new name.
RENAMED: dict[str, str] = {"create_defect": "preview_defect"}
#: What to say about each rename beyond the new name.
RENAME_NOTES: dict[str, str] = {
    "create_defect": (
        "It never filed a defect, so it is now named for what it does. Call `preview_defect` with the same "
        "arguments, without `dry_run`: it returns the preview and the address of the page where a person files "
        "the defect."
    ),
}


class NoToolset(LookupError):
    """A tool is in no toolset, or in more than one."""


def check(tools: Iterable[str]) -> None:
    """Raise :class:`NoToolset` unless every one of ``tools`` is in exactly one set and every set's tool exists."""
    tools = set(tools)
    placed = [tool for names in TOOLSETS.values() for tool in names]
    twice = sorted({tool for tool in placed if placed.count(tool) > 1})
    unplaced = sorted(tools - set(placed))
    gone = sorted(set(placed) - tools)
    if twice or unplaced or gone:
        raise NoToolset(
            "mcp/toolsets.py TOOLSETS and the registered tools differ. "
            f"In no set (add each to one): {unplaced or 'none'}. In more than one set: {twice or 'none'}. "
            f"In a set but not a tool of this server (remove it): {gone or 'none'}."
        )
    if len(TOOLSETS[CORE]) > CORE_LIMIT:
        raise NoToolset(
            f"The `core` toolset holds {len(TOOLSETS[CORE])} tools; it is the default and holds at most {CORE_LIMIT}."
        )


def toolset_of(tool: str) -> Optional[str]:
    """The set ``tool`` is in, or ``None`` for a name no set holds."""
    for name, tools in TOOLSETS.items():
        if tool in tools:
            return name
    return None


def read(raw: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """``(sets to offer, names that are no set)`` for a ``TESTLOOKUP_MCP_TOOLSETS`` value.

    Any letter case, spaces and ``_`` for ``-`` are accepted. An empty value is
    the default. ``all`` anywhere in the list offers every set. ``core`` is
    always offered, named or not: the other sets act on ids that only its
    tools return, and ``whoami`` and ``health_check``, which say what is wrong
    with a session, are in it. So ``triage`` alone means ``core,triage``.
    """
    wanted = [part.strip().lower().replace("_", "-") for part in (raw or "").split(",") if part.strip()]
    unknown = tuple(name for name in wanted if name != ALL and name not in TOOLSETS)
    if ALL in wanted:
        return tuple(TOOLSETS), unknown
    return tuple(name for name in TOOLSETS if name == CORE or name in wanted), unknown


def offered(sets: Iterable[str]) -> frozenset[str]:
    """Every tool of ``sets``."""
    return frozenset(tool for name in sets for tool in TOOLSETS.get(name, ()))


def setting_for(loaded: Iterable[str], wanted: str) -> str:
    """The ``TESTLOOKUP_MCP_TOOLSETS`` value that adds ``wanted`` to what is loaded now."""
    names = [name for name in TOOLSETS if name in set(loaded) | {wanted}]
    return f"{SETTING}={','.join(names)}"


def way_out(tool: str, loaded: Iterable[str], disabled: Iterable[str] = ()) -> Optional[str]:
    """What to tell a caller who asked for ``tool`` when this server does not offer it.

    ``None`` when ``tool`` is offered, or is no tool of this server at all (the
    SDK's own "Unknown tool" answer is right for that).
    """
    loaded = tuple(loaded)
    if tool in RENAMED:
        new = RENAMED[tool]
        text = f"`{tool}` was renamed `{new}`. {RENAME_NOTES.get(tool, f'Call `{new}`.')}"
        return text if way_out(new, loaded, disabled) is None else f"{text} {way_out(new, loaded, disabled)}"
    home = toolset_of(tool)
    if home is None:
        return None
    if home not in loaded:
        also = (
            f" It is also named in {DISABLED_SETTING}, so it has to be removed from that list as well."
            if tool in set(disabled) else ""
        )
        return (
            f"`{tool}` exists, but it is in the `{home}` toolset ({SUMMARIES[home]}), which this server was not "
            f"started with. Loaded now: {', '.join(loaded)}. To use it, the person who runs this MCP server sets "
            f"{setting_for(loaded, home)} (or {SETTING}={ALL} for every tool) in its configuration and restarts "
            f"it.{also} Nothing was sent to TestLookup. `whoami` lists every toolset and whether it is loaded."
        )
    if tool in set(disabled):
        return (
            f"`{tool}` is switched off on this server: {DISABLED_SETTING} names it. To use it, the person who runs "
            "this MCP server removes it from that list and restarts the server. Nothing was sent to TestLookup."
        )
    return None


def describe(loaded: Iterable[str]) -> str:
    """The paragraph of the server's instructions that lists the sets and how to load another."""
    loaded = tuple(loaded)
    lines = [
        "Toolsets: this server offers its tools in named sets, and only the loaded sets are listed "
        f"(`{CORE}` always is). Loaded now: {', '.join(loaded)}."
    ]
    for name, tools in TOOLSETS.items():
        state = "loaded" if name in loaded else "not loaded"
        lines.append(f"- `{name}` ({state}, {len(tools)} tools): {SUMMARIES[name]}.")
    missing = [name for name in TOOLSETS if name not in loaded]
    if missing:
        lines.append(
            "A tool of a set that is not loaded cannot be called: say so, and tell the person that whoever runs "
            f"this MCP server can set {setting_for(loaded, missing[0])} (any of the names above, separated by "
            f"commas) or {SETTING}={ALL} in its configuration and restart it. `whoami` shows what is loaded and "
            "what is switched off."
        )
    return "\n".join(lines)


class WayOut:
    """Server middleware: answer a call to a tool this server does not offer with how to get it.

    The SDK answers any name it has not registered with "Unknown tool: <name>".
    For a tool of a set that is not loaded, a tool an operator switched off, or
    a name that was renamed, that sentence is a dead end: the assistant
    concludes the capability does not exist. This answers those three with the
    way out and leaves every other call, a truly unknown name included, alone.
    """

    def __init__(self, loaded: Iterable[str], disabled: Iterable[str] = (), registered: Iterable[str] = ()) -> None:
        self.loaded = tuple(loaded)
        self.disabled = frozenset(disabled)
        #: What really is registered: a registered tool is never answered here, whatever the tables say.
        self.registered = registered

    async def __call__(self, ctx: Any, call_next: Any) -> Any:
        if getattr(ctx, "method", None) != "tools/call":
            return await call_next(ctx)
        params = getattr(ctx, "params", None)
        name = params.get("name") if isinstance(params, Mapping) else getattr(params, "name", None)
        if not isinstance(name, str) or name in self.registered:
            return await call_next(ctx)
        text = way_out(name, self.loaded, self.disabled)
        if text is None:
            return await call_next(ctx)
        from mcp.types import CallToolResult, TextContent

        return CallToolResult(content=[TextContent(type="text", text=text)], is_error=True)
