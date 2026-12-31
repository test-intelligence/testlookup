"""
TestLookup — MCP Server
==========================

Exposes tools, resources, and prompt templates to MCP clients
(AI Desktop Clients, IDEs, CI pipelines).

The tools are offered in four named sets (toolsets.py). TESTLOOKUP_MCP_TOOLSETS
chooses which are loaded; unset, only `core` (24 read-only tools).

Tool Domains:
  - Auth & Health (login, health_check, whoami)
  - Projects (list, get, create, metrics)
  - Runs & Test Cases (list, get, filter)
  - Run Intelligence (show, refresh, summary)
  - Deep Investigation (trigger, status, clusters, findings)
  - Global Search (keyword + entity-type filtering)
  - Reports (release readiness, share links)
  - Metrics & Analytics (dashboard, trends, flaky, categories, chart data)
  - AI Analysis (trigger root-cause analysis)
  # Tier 2 item 7 additions — enterprise surface parity
  - Decision Trail (explain why the AI made every stage + per-test decision)
  - Compliance Packs (signed audit ZIPs for regulated releases)
  - Flaky Quarantine (review queue, approve, reject — QA Lead workflow)
  - LLM Cost Budget (workspace overview, per-project usage + quota)
  - Defects (list by project with severity + Jira link)
  - Governance (release gate policies, saved views, digest subs,
                ownership rules, feature flags + status check)
  # PMF US-14.1 — write path (agents close the triage loop)
  - Quarantine writes (propose, release, bulk-promote ready tests)
  - Defect preview (what a Jira issue / webhook request would say; a person files it in the browser)
  - Classification corrections (feedback → training signal)
  - Failure assignment (reassign + valid-assignee lookup)
  - Notification policy (transition-policy get/set)
  # MCP-first agent workflows
  - Investigator agent (start/poll/list shadow-mode investigations)
  - Fix-outcome learning loop (record merged/reverted fix outcomes)
  # Architecture E8.4 — human review gate
  - Review queue (list AI reports awaiting review; read-only, no accept/reject)
  # W34 STRAT-11
  - Test management (authored test cases: list, get with steps + history; read-only)

Transport: stdio (default), Streamable HTTP, or SSE
Auth:      stdio uses configured credentials; a network transport requires each caller's bearer credential

Usage:
    python server.py                    # stdio (Desktop Client)
    python server.py --transport http   # Streamable HTTP at /mcp (and SSE at /sse) on port 8002
    python server.py --transport sse    # SSE only, on port 8002

MCP Client config:
    {
      "mcpServers": {
        "testlookup": {
          "command": "python",
          "args": ["/path/to/mcp/server.py"],
          "env": {
            "TESTLOOKUP_API_URL": "http://localhost:8000",
            "TESTLOOKUP_USERNAME": "your-user",
            "TESTLOOKUP_PASSWORD": "your-pass"
          }
        }
      }
    }
"""

from __future__ import annotations

import logging
import sys
import os
from importlib.metadata import version as package_version
from urllib.parse import urlsplit

# Ensure mcp/ directory is on the path when run directly
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from mcp.server.mcpserver import MCPServer  # mcp 2 (W46): FastMCP was renamed MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import JSONResponse

import client as api
from config import disabled_tools, resource_url, settings, web_address
from token_verifier import TestLookupTokenVerifier, build_auth_settings
from untrusted import MarkedTools
from untrusted import SERVER_INSTRUCTIONS as UNTRUSTED_CONTENT_INSTRUCTIONS
from parameters import described as describe_parameters
from release_resolver import name_arguments
from result_size import limiter as result_limiter
from tool_annotations import registration as tool_registration
from tool_telemetry import ToolTelemetry
import toolsets
from toolsets import WayOut

from tools import auth, projects, runs, metrics, analytics, analysis, release
from tools import intelligence, deep, search, search_fetch, reports
# Tier 2 item 7 — enterprise surface parity.
from tools import decision_trail, compliance_pack, quarantine, billing, defects, governance
# PMF US-14.1 — write-path tools so agents can close the triage loop.
from tools import assignments, feedback, notifications
# Investigator over MCP.
from tools import investigations
from tools import reviews
from tools import agent_actions
from tools import agents
from tools import activity
from tools import pr_drafts
from tools import test_management
from tools import test_management_writes
from tools import test_plan_runs
from resources import registry
from prompts import templates

# mcp 2 (W46) takes a network transport's security settings per run / per app, not at construction, and a call that
# omits them gets NO DNS-rebinding protection and no host / origin allowlist. Every network path in this server goes
# through ``sse_app()``, ``http_app()``, ``run_sse()`` or ``run_http()`` below, which always pass TRANSPORT_SECURITY.
SSE_HOST = "0.0.0.0"
#: Where the Streamable HTTP endpoint answers. Assistant connectors are given this URL.
HTTP_PATH = "/mcp"
#: The older SSE transport's two paths, still served by ``--transport http`` for the clients that use them.
SSE_PATH = "/sse"
SSE_MESSAGE_PATH = "/messages/"
#: Where a client that signs in through OAuth finds out how (RFC 9728): this path plus the server's own path.
RESOURCE_METADATA_PATH = "/.well-known/oauth-protected-resource"
TRANSPORT_SECURITY = TransportSecuritySettings(
    enable_dns_rebinding_protection=True,
    allowed_hosts=[
        value.strip()
        for value in settings.mcp_allowed_hosts.split(",")
        if value.strip()
    ],
    allowed_origins=[
        value.strip()
        for value in settings.mcp_allowed_origins.split(",")
        if value.strip()
    ],
)

# ── What this server offers, and what it tells the assistant about it ────────────────────────────────────────────
#: The toolsets TESTLOOKUP_MCP_TOOLSETS names (toolsets.py); unset, ``core``. Read before the server is built: the
#: instructions describe what is loaded, and only those tools are registered below.
LOADED_TOOLSETS, _UNKNOWN_TOOLSETS = toolsets.read(settings.mcp_toolsets)

_INTRODUCTION = (
    "You are connected to TestLookup, which stores test runs and their results and analyses the failures. "
    "Start with `whoami` (the account this connection signs in as, what it may do, which toolsets are loaded) "
    "or `health_check` (whether the TestLookup API answers), then `list_projects`."
)
_NAMES = (
    "Projects and releases: every `project_id` / `project` argument takes the project's id or its exact name, "
    "and every `release_id` / `release` argument the release's id, exact name or exact version "
    "(`list_projects`, `list_releases`). A name that matches nothing, or that two share, is answered with the "
    "candidates and their ids: pick one or ask the person, never guess. Every parameter's description says where "
    "its value comes from; a parameter with a fixed set of values lists them and accepts any letter case."
)
_LARGE_RESULTS = (
    "Large results: a result over this server's size limit is cut and says so (\"Cut to fit\" in text, "
    "`cut_to_fit` in JSON), with what is missing and how to ask for less. Never present a cut result as "
    "complete, and use the totals it states, not a count of the rows it shows."
)
#: Said once here. Each write tool's own description says what it changes.
_WRITES = (
    "Writes: every tool that changes something runs under this connection's own TestLookup permissions and is "
    "audit-logged with that identity. Sensitive writes return a TestLookup browser review URL "
    "before doing anything: that first result has `outcome: needs_approval` and is not "
    "a failure. Give the person the review URL; only repeat the exact call with its "
    "approval_id after a person who is signed in to TestLookup in a browser (their own "
    "sign-in, not the credential this connection uses) approves the displayed action "
    "with a fresh MFA code. The review lasts about 5 minutes from the first call, and "
    "the repeated call must be made within it. A JWT, confirm flag, header, or client "
    "elicitation is never approval. Prefer dry_run variants first."
)
#: One paragraph per toolset, included only while that set is loaded. A paragraph names tools of its own set and of
#: ``core`` only (tests/test_mcp_toolsets.py), so the instructions never point at a tool that is not listed.
_TOOLSET_INSTRUCTIONS = {
    toolsets.CORE: (
        "Reading results (toolset `core`): `list_test_runs` and `get_run_details` read runs; `list_test_cases` and "
        "`get_test_case` read one run's test results, and print each test's fingerprint; "
        "`get_run_intelligence` is the AI summary of a run and `get_failure_clusters` its grouped failures; "
        "`get_flaky_tests`, `get_top_failing_tests`, `get_failure_categories`, `get_test_trends` and "
        "`get_dashboard_metrics` describe a project over time; `get_defects` lists the defects linked to failures; "
        "`check_release_readiness` and `check_run_release_readiness` give the release verdicts; `global_search` "
        "finds tests, runs, suites, defects and releases by text.\n\n"
        "Analytics scope: `get_flaky_tests`, `get_failure_categories` and `get_top_failing_tests` answer for the "
        "whole project over the time window. The web UI can narrow the same data to a single release; these tools "
        "cannot, so a number from one of them and a number on a release-filtered dashboard answer different "
        "questions and will legitimately differ. For a release- or suite-scoped number use `get_chart_data` "
        "(VIZ-211): it takes `release_id` and `suite_name` and returns a metric over one or two dimensions "
        "exactly as the REST API and the UI's charts draw it, `meta` included. For a long window group by `week` "
        "or pass `top_n`.\n\n"
        "Human review (E8.4): AI reports are drafts until a person accepts them. "
        "Report tools end with `review_state` and the AI disclaimer; pass both on to "
        "the user and never present a `pending_review` or `unknown` report as settled. "
        "Accepting or rejecting a review is deliberately not available through MCP."
    ),
    toolsets.TRIAGE: (
        "Working on failures (toolset `triage`): the tools that act on a test "
        "(`propose_quarantine`, `correct_classification`, `record_fix_outcome`, `preview_defect`) take its "
        "fingerprint, which `get_test_case`, `get_top_failing_tests` and `get_flaky_tests` print. "
        "`trigger_deep_analysis` starts the deep investigation of a run, `get_pipeline_status` polls it and "
        "`get_deep_findings` reads its root causes. "
        "`get_decision_trail` explains *why* the AI made every pipeline decision for a run. "
        "`get_coverage_report` is project-wide, like the leaderboards under \"Analytics scope\". "
        "`list_quarantine_requests`, `approve_quarantine`, and `reject_quarantine` drive the flaky-test review "
        "queue; `propose_quarantine` files a proposal for QA Lead review (never a direct "
        "quarantine), `release_quarantine` ends one early, and "
        "`promote_ready_quarantines` (dry_run first!) bulk-releases tests that hit "
        "their pass streak. `list_defects` lists a project's defects. `preview_defect` shows what a defect for a "
        "failing test or a failure "
        "cluster would say and returns `file_defect_url`, the TestLookup page where a signed-in "
        "person files it. It files nothing: never say a defect was filed, give the person the "
        "preview and the link. `correct_classification` fixes a wrong AI verdict and feeds "
        "the training loop. `assign_failure` (+ `get_assignment_options`) re-routes a "
        "failure to the right engineer. `get_transition_policy` / "
        "`set_transition_policy` manage per-project notification events. "
        "`list_pending_reviews` shows a project's open review queue.\n\n"
        "Investigator agent (AI-5): `start_investigation` launches the shadow-mode "
        "hypothesis-loop Investigator for a run (it diagnoses, never acts — 403/409/429 "
        "come back as structured, actionable results), `get_investigation` polls the "
        "detail (hypothesis boards + verdict), `list_investigations` shows a project's "
        "recent ones, and the `testlookup://runs/{run_id}/investigation` resource "
        "carries the latest investigation for a run. Close the learning loop with "
        "`record_fix_outcome` once a fix informed by a diagnosis merges (or is "
        "reverted) — it lands as a human-indirect training signal for the classifier. "
        "The `fix_this_flaky_test` prompt packages the whole flaky-fix workflow.\n\n"
        "Agent actions (W15): `list_agent_actions` lists the typed proposals AI agents filed "
        "(`view` pending or decided) with each one's status and outcome. A QA lead approves, "
        "rejects or undoes each action in TestLookup; deciding an agent action is deliberately "
        "not available through MCP."
    ),
    toolsets.TEST_MANAGEMENT: (
        "Test management (toolset `test-management`): `list_managed_test_cases` lists a project's "
        "authored test cases (status, type, priority, suite, owner, automation and "
        "requirement filters; paged) and `get_managed_test_case` returns one with its "
        "steps and, on request, its version history. `list_test_cases` is different: "
        "it reads one run's executed results. `list_test_plans` and `get_test_plan_run` read "
        "the test plans and the cases in a run of one. `create_draft_test_case`, "
        "`propose_test_case_edit` and `record_test_result` save nothing until a person approves "
        "the exact values in the browser; a new case is always a draft, and only a person "
        "reviews, approves or deletes test cases. "
        "Use `list_pull_requests` and `get_pr_draft_status` for the progress of test drafts for a pull request. "
        "`request_pr_drafts` requires browser approval and may consume project budget. Only a person can review "
        "and activate tests."
    ),
    toolsets.ADMIN: (
        "Administration (toolset `admin`): "
        "`list_compliance_packs` and `generate_compliance_pack` manage audit ZIPs for "
        "regulated releases. `get_billing_overview` shows LLM spend against quotas. "
        "`get_release_gate`, `list_release_gate_policies` and `list_ownership_rules` expose the governance "
        "surface. `check_feature_flag` resolves a flag for the current caller. "
        "`list_project_activity` is the project's activity log.\n\n"
        "Agents (E1.5): `list_agents` and `get_agent` show the agent catalog; "
        "`invoke_agent` runs one invocable agent on a stored test run (a SIDE EFFECT that "
        "spends the project AI budget and therefore uses the browser approval handoff; "
        "reuse the returned idempotency_key and approval_id to retry safely) and "
        "`get_agent_invocation` polls it."
    ),
}


def instructions_for(loaded: tuple[str, ...]) -> str:
    """The server instructions for a server that offers the toolsets ``loaded``."""
    parts = [_INTRODUCTION, toolsets.describe(loaded), _NAMES, UNTRUSTED_CONTENT_INSTRUCTIONS, _LARGE_RESULTS]
    if set(loaded) - {toolsets.CORE}:
        parts.append(_WRITES)
    parts += [_TOOLSET_INSTRUCTIONS[name] for name in toolsets.TOOLSETS if name in loaded]
    return "\n\n".join(parts)


mcp = MCPServer(
    name="TestLookup",
    # The initialize reply's serverInfo.version is required by the protocol. mcp 1 filled it with the SDK's version
    # when none was given; mcp 2 sends "" instead, so pass the same value explicitly (W46).
    version=package_version("mcp"),
    token_verifier=TestLookupTokenVerifier(),
    auth=build_auth_settings(),
    instructions=instructions_for(LOADED_TOOLSETS),
)


@mcp.custom_route("/health/live", methods=["GET"])
async def live(_request):  # noqa: ANN001
    """Process liveness; intentionally does not contact a dependency."""
    return JSONResponse({"status": "alive"})


@mcp.custom_route("/health/ready", methods=["GET"])
async def ready(_request):  # noqa: ANN001
    """Readiness follows the backend auth authority used by every handshake."""
    if await api.backend_ready():
        return JSONResponse({"status": "ready"})
    return JSONResponse({"status": "unready"}, status_code=503)

# ── Register Tools ────────────────────────────────────────────────────────────
# Tool modules register through ``MarkedTools``: every tool result then carries the
# untrusted-content statement even when the tool itself marks nothing (untrusted.finalize).
marked_tools = MarkedTools(mcp, disabled=disabled_tools())
# Only the tools of the loaded toolsets are registered (TESTLOOKUP_MCP_TOOLSETS; unset, `core`). The rest cost the
# assistant nothing, and a call to one is answered with the setting that loads it (WayOut, below).
marked_tools.offer_only(toolsets.offered(LOADED_TOOLSETS))
# Every tool is listed with a title and read-only / destructive hints from one table (tool_annotations.py):
# assistant clients sort tools into reads and writes by them, and a tool with no row fails here, at start-up.
marked_tools.describe_with(tool_registration)
# Every result is kept within TESTLOOKUP_MCP_MAX_RESULT_CHARS, and says so when that left something out.
marked_tools.limit_with(result_limiter)
# Every project and release argument takes a name as well as an id; a name that matches nothing is answered
# with the candidates (release_resolver.py). An id passes through with no extra request.
marked_tools.resolve_names_with(name_arguments)
# Every parameter is published with a description: the `Args:` line of the tool's docstring (parameters.py).
# A parameter without one fails here, at start-up.
marked_tools.describe_parameters_with(describe_parameters)
auth.register(marked_tools)
projects.register(marked_tools)
runs.register(marked_tools)
metrics.register(marked_tools)
analytics.register(marked_tools)
analysis.register(marked_tools)
release.register(marked_tools)
# New domains
intelligence.register(marked_tools)
deep.register(marked_tools)
search.register(marked_tools)
search_fetch.register(marked_tools)     # ChatGPT's deep research and company knowledge: search + fetch
reports.register(marked_tools)
# Tier 2 item 7 — enterprise surface parity with the web UI.
decision_trail.register(marked_tools)   # Tier 0B — explain why the AI did X
compliance_pack.register(marked_tools)  # Tier 1-4 — audit ZIP lifecycle
quarantine.register(marked_tools)       # Tier 1-3 — flaky review queue
billing.register(marked_tools)          # Tier 1-2 — LLM cost budget
defects.register(marked_tools)          # defect list reads + one-click Jira create (US-14.1)
governance.register(marked_tools)       # policies, saved views, digests, ownership, flags
# PMF US-14.1 — write-path tools (agents close the triage loop).
feedback.register(marked_tools)         # correct_classification + record_fix_outcome → training signals
assignments.register(marked_tools)      # failure reassignment (my-failures inbox)
notifications.register(marked_tools)    # transition-notification policy get/set
# Investigator agent over MCP (shadow mode).
investigations.register(marked_tools)   # start/poll/list investigations
reviews.register(marked_tools)          # E8.4 review queue (read-only)
agent_actions.register(marked_tools)    # W15 agent-action queue (read-only)
agents.register(marked_tools)           # E1.5 agent catalog + single-agent invocations
activity.register(marked_tools)         # W18 DEV-04 project activity ledger (read-only)
pr_drafts.register(marked_tools)
test_management.register(marked_tools)  # W34 STRAT-11 authored test cases (read-only)
test_plan_runs.register(marked_tools)  # TM-8 W2 test plans and their runs (read-only)
test_management_writes.register(marked_tools)  # TM-8 W2 draft, edit and result, each approved in the browser

# Every tool is in exactly one toolset: one that is in none could never be loaded, or would be loaded always.
toolsets.check([*marked_tools.registered, *marked_tools.skipped, *marked_tools.not_offered])
if _UNKNOWN_TOOLSETS:
    logging.getLogger("testlookup.mcp").warning(
        "TESTLOOKUP_MCP_TOOLSETS names no such toolset: %s. The toolsets are %s, or all. Loaded: %s",
        ", ".join(_UNKNOWN_TOOLSETS), ", ".join(toolsets.TOOLSETS), ", ".join(LOADED_TOOLSETS),
    )

# A name in TESTLOOKUP_MCP_DISABLED_TOOLS that matches no tool switches nothing off:
# say so, or a misspelt name leaves the tool on with nobody the wiser.
_UNKNOWN_DISABLED = sorted(disabled_tools() - set(marked_tools.skipped))
if _UNKNOWN_DISABLED:
    # A warning goes to stderr, never to stdout: stdout carries the stdio protocol.
    logging.getLogger("testlookup.mcp").warning(
        "TESTLOOKUP_MCP_DISABLED_TOOLS names no such tool: %s", ", ".join(_UNKNOWN_DISABLED),
    )

if settings.web_url.strip() and not web_address():
    # The value is not repeated: an address with a user name in it can hold a password.
    logging.getLogger("testlookup.mcp").warning(
        "TESTLOOKUP_WEB_URL is not one http or https address, so search and fetch results carry no links",
    )

# ── Register Resources ────────────────────────────────────────────────────────
registry.register(mcp)

# ── Register Prompts ──────────────────────────────────────────────────────────
templates.register(mcp)

# The pinned SDK exposes one public middleware chain for every transport.
# Keep request-state/auth semantics and replace its raw diagnostic projection.
tool_observability = ToolTelemetry(settings, http_path=HTTP_PATH)
tool_observability.install(mcp)
# A call to a tool this server does not offer (a set that is not loaded, a tool switched off, a name that was
# renamed) is answered with how to get it, not with "Unknown tool". Innermost, so telemetry still counts the call.
mcp.middleware.append(WayOut(LOADED_TOOLSETS, disabled=disabled_tools(), registered=marked_tools.registered))


def _observed(app):  # noqa: ANN001, ANN202
    """A network app with this server's operational logs (when configured) and telemetry lifecycle."""
    if settings.otlp_logs_endpoint:
        from operational_logs import add_operational_logs

        app = add_operational_logs(app, settings.otlp_logs_endpoint, settings.telemetry_environment,
                                   own_provider=tool_observability.own_provider)
    return tool_observability.wrap_lifecycle(app)


def sse_app():
    """The SSE ASGI app WITH this server's transport security (the tests and any embedding use this)."""
    return _observed(mcp.sse_app(transport_security=TRANSPORT_SECURITY, host=SSE_HOST))


def http_app():
    """The network ASGI app: Streamable HTTP at ``/mcp``, and the SSE transport where it always was.

    Streamable HTTP is what current assistant clients connect with (Claude's custom connectors, ChatGPT,
    Codex, the Claude and OpenAI APIs); several of them no longer speak SSE at all. It runs stateless and
    answers in plain JSON: every request carries its own credential and is checked against the API by
    itself, there is no session for a second caller to take over, and any replica can answer any request.
    No tool here sends progress or asks the client anything mid-call, so nothing is lost by it.

    ``/sse`` and ``/messages/`` go to the same SSE app ``--transport sse`` serves, so moving a deployment
    to ``--transport http`` disconnects nobody. Both halves take the same transport security, the same
    token verifier and the same health routes.
    """
    streamable = mcp.streamable_http_app(
        streamable_http_path=HTTP_PATH,
        stateless_http=True,
        json_response=True,
        transport_security=TRANSPORT_SECURITY,
        host=SSE_HOST,
    )
    legacy = mcp.sse_app(
        sse_path=SSE_PATH, message_path=SSE_MESSAGE_PATH, transport_security=TRANSPORT_SECURITY, host=SSE_HOST,
    )

    async def by_path(scope, receive, send):  # noqa: ANN001, ANN202
        # Only the Streamable HTTP app has a lifespan (its session manager); the SSE app has none to run.
        path = scope.get("path", "") if scope["type"] != "lifespan" else ""
        if settings.mcp_oauth and path == RESOURCE_METADATA_PATH:
            # Some clients ask at the root instead of the address the 401 names. Same document, same route.
            full = RESOURCE_METADATA_PATH + urlsplit(resource_url(settings)).path
            scope = {**scope, "path": full, "raw_path": full.encode("ascii")}
        is_sse = path == SSE_PATH or path.startswith(SSE_MESSAGE_PATH) or path == SSE_MESSAGE_PATH.rstrip("/")
        await (legacy if is_sse else streamable)(scope, receive, send)

    return _observed(by_path)


def run_sse(port: int) -> None:
    """Serve SSE on ``SSE_HOST:port`` WITH this server's transport security (the image's CMD)."""
    from diagnostics import configure_diagnostic_logging

    configure_diagnostic_logging()
    if settings.otlp_logs_endpoint or settings.otlp_traces_endpoint or settings.otlp_metrics_endpoint:
        import uvicorn

        try:
            uvicorn.run(sse_app(), host=SSE_HOST, port=port, access_log=False, log_config=None)
        finally:
            tool_observability.shutdown()
    else:
        try:
            mcp.run(transport="sse", host=SSE_HOST, port=port, transport_security=TRANSPORT_SECURITY)
        finally:
            tool_observability.shutdown()


def run_http(port: int) -> None:
    """Serve Streamable HTTP (and SSE) on ``SSE_HOST:port`` WITH this server's transport security."""
    import uvicorn

    from diagnostics import configure_diagnostic_logging

    configure_diagnostic_logging()
    try:
        uvicorn.run(http_app(), host=SSE_HOST, port=port, access_log=False, log_config=None)
    finally:
        tool_observability.shutdown()


def run_stdio() -> None:
    from diagnostics import configure_diagnostic_logging

    configure_diagnostic_logging()
    try:
        mcp.run(transport="stdio")
    finally:
        tool_observability.shutdown()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="TestLookup MCP Server")
    parser.add_argument(
        "--transport",
        choices=["stdio", "http", "sse"],
        default="stdio",
        help=(
            "MCP transport (default: stdio). 'http' serves Streamable HTTP at /mcp and keeps the SSE "
            "endpoints at /sse; 'sse' serves SSE only."
        ),
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8002,
        help="Port for the http and sse transports (default: 8002)",
    )
    args = parser.parse_args()

    if args.transport == "http":
        run_http(args.port)
    elif args.transport == "sse":
        run_sse(args.port)
    else:
        run_stdio()
