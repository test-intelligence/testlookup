"""What an assistant is told about each tool parameter: a description, and the allowed values.

An assistant fills a tool's arguments from the tool's input schema. This
server's schemas used to say only ``{"type": "string"}``: what a parameter
meant, and which values it took, was prose in the tool's description, in a
letter case that differs by area (``FAILED`` for runs, ``in_progress`` for test
plans). Two things are done here, in one place for every tool:

* **Descriptions.** The ``Args:`` section of a tool's docstring is read once,
  at registration (:func:`described`). Each line becomes the ``description`` of
  that parameter in the published schema, and the section leaves the tool's
  description, so nothing is said twice. A parameter with no line, or a line
  for a parameter the tool does not have, stops the server from starting.
* **Fixed sets.** A parameter that takes one of a fixed set of values is typed
  with :func:`choice` (or :func:`choices` for a list of them). The schema then
  lists the values as an ``enum``; a value in any letter case is accepted and
  reaches the tool in the API's own case; a value outside the set is refused
  before any request, and the refusal names the allowed values.

The values themselves are the API's. Each tuple below names where the API
defines it, and ``tests/test_mcp_parameter_schema.py`` reads those definitions
from the backend's source and fails when the two differ.
"""

from __future__ import annotations

import inspect
import re
from collections.abc import Callable, Mapping
from typing import Annotated, Any, Literal, Optional

from pydantic import BeforeValidator, Field

# ── Fixed sets, in the API's own letter case ─────────────────────────────────

#: ``LaunchStatus`` (backend/app/models/postgres.py): the status of a test run.
RUN_STATUSES = ("IN_PROGRESS", "PASSED", "FAILED", "STOPPED")
#: ``TestStatus``: the status of one test result.
TEST_STATUSES = ("PASSED", "FAILED", "SKIPPED", "BROKEN", "UNKNOWN")
#: ``FailureCategory``: what a failure was classified as.
FAILURE_CATEGORIES = ("PRODUCT_BUG", "INFRASTRUCTURE", "TEST_DATA", "AUTOMATION_DEFECT", "FLAKY", "UNKNOWN")
#: ``_DEFECT_STATUS_FILTERS`` (backend/app/routers/analytics.py) without ``CLOSED``, which only matches rows
#: from before the status was renamed. ``ACTIVE`` is OPEN and IN_PROGRESS together.
DEFECT_STATUSES = ("OPEN", "IN_PROGRESS", "RESOLVED", "INVALID", "ACTIVE")
#: ``FlakyQuarantineStatus``.
QUARANTINE_STATUSES = (
    "DETECTED", "PROPOSED", "APPROVED", "QUARANTINED", "RECHECK_SCHEDULED", "RE_QUARANTINED", "RELEASED",
    "REJECTED", "EXPIRED",
)
#: ``JiraDefectCreateRequest.target`` (backend/app/models/schemas.py): ``pattern="^(jira|webhook)$"``.
DEFECT_TARGETS = ("jira", "webhook")
#: The share route's ``layout`` (backend/app/routers/reports.py): ``pattern="^(executive|engineering)$"``.
SHARE_LAYOUTS = ("executive", "engineering")
#: ``SummaryMode`` (backend/app/routers/run_intelligence.py).
SUMMARY_MODES = ("executive", "developer", "manager")
#: The pipeline-status route's ``workflow_type`` (backend/app/routers/agents.py): ``pattern="^(offline|deep|live)$"``.
WORKFLOW_TYPES = ("offline", "deep", "live")
#: ``ALL_ENTITY_TYPES`` (backend/app/services/global_search_service.py).
SEARCH_ENTITY_TYPES = ("test_case", "test_run", "suite", "defect", "flaky_test", "release")
#: ``ACTIVITY_CATEGORIES`` (backend/app/services/activity/events.py).
ACTIVITY_CATEGORIES = (
    "runs", "analysis", "release", "quality", "configuration", "membership", "test_management", "integration",
    "agent", "system",
)
#: ``TestCaseLifecycleState`` (backend/app/models/postgres.py).
CASE_STATUSES = (
    "draft", "review_requested", "under_review", "approved", "active", "rejected", "needs_update", "deprecated",
    "archived",
)
#: ``CASE_PRIORITIES`` (backend/app/core/test_library_vocab.py).
CASE_PRIORITIES = ("critical", "high", "medium", "low")
#: ``PRIORITY_ALIASES`` in the same file: the API takes these for the four above, so this server does too.
CASE_PRIORITY_ALIASES = {"p0": "critical", "p1": "high", "p2": "medium", "p3": "low"}
#: ``CASE_AUTOMATION_FILTERS`` in the same file.
CASE_AUTOMATION = ("automated", "not_automated")
#: ``TestPlanUpdate.PLAN_STATUSES`` (backend/app/models/schemas.py).
PLAN_STATUSES = ("draft", "active", "in_progress", "completed", "archived")
#: ``RESULT_STATUSES`` (backend/app/services/test_plan_run_vocab.py): what a person can record.
PLAN_RESULTS = ("passed", "failed", "blocked", "skipped")
#: ``ITEM_STATUSES`` in the same file: what a case in a run can show, ``not_run`` included.
PLAN_ITEM_STATUSES = ("not_run", *PLAN_RESULTS)

#: ``FIX_OUTCOMES`` (backend/app/services/feedback_service.py).
FIX_OUTCOMES = ("fixed", "not_fixed", "reverted")
#: ``QUEUE_VIEWS`` (backend/app/services/agent_action_types.py).
AGENT_ACTION_VIEWS = ("pending", "decided")
#: ``AgentInvokeRequest.mode`` (backend/app/routers/agent_invoke.py): ``Literal["async", "sync"]``.
AGENT_MODES = ("async", "sync")
#: ``TRANSITION_EVENT_VALUES`` (backend/app/models/schemas.py).
TRANSITION_EVENTS = (
    "test.newly_failing", "test.recovered", "test.newly_flaky", "test.quarantined", "test.unquarantined",
    "test.quarantine_stale", "test.ready_to_unquarantine",
)
#: ``SAVED_VIEW_PAGES`` (backend/app/models/schemas.py).
SAVED_VIEW_PAGES = (
    "dashboard", "trends", "coverage", "defects", "failures", "summary_report", "explore", "search",
    "test_management",
)

# The chart vocabularies (``CHART_METRICS``, ``CHART_DIMENSIONS``, ``CHART_FACETS``) stay in tools/analytics.py:
# the backend's wire-contract test reads them from that file.
#
# Not fixed, and therefore not listed: a release's status (``StatusWord``, any word of the team's), an authored
# case's ``test_type`` and ``severity`` (free lower-case text beyond the built-in words), a Jira issue type.


# ── A parameter that takes one of a fixed set ────────────────────────────────


def canonical(value: Any, values: tuple[str, ...], aliases: Optional[Mapping[str, str]] = None) -> Any:
    """``value`` in the API's own letter case when it is one of ``values`` in any case; otherwise unchanged.

    Spaces around it are dropped, and an alias is replaced by what it stands
    for. A list is treated item by item. Anything that is not a value of the
    set is returned as it came, so the schema's own check refuses it and names
    the allowed values.
    """
    if isinstance(value, (list, tuple)):
        return [canonical(item, values, aliases) for item in value]
    if not isinstance(value, str):
        return value
    folded = value.strip().casefold()
    folded = (aliases or {}).get(folded, folded)
    for allowed in values:
        if allowed.casefold() == folded:
            return allowed
    return value


def choice(*values: str, aliases: Optional[Mapping[str, str]] = None) -> Any:
    """The type of a parameter that takes exactly one of ``values``.

    Published as an ``enum``. :func:`canonical` runs before the check, so
    ``failed`` is accepted where the API wants ``FAILED``.
    """
    return Annotated[Literal[values], BeforeValidator(lambda value: canonical(value, values, aliases))]  # type: ignore[valid-type]


def as_list(value: Any) -> Any:
    """One value, or several separated by commas, as a list; a list stays a list."""
    if isinstance(value, str):
        return [part.strip() for part in value.split(",") if part.strip()]
    return value


def choices(*values: str, aliases: Optional[Mapping[str, str]] = None) -> Any:
    """The type of a parameter that takes a list of ``values``; one value or ``a,b`` in one string is read as a list."""
    return Annotated[list[choice(*values, aliases=aliases)], BeforeValidator(as_list)]  # type: ignore[misc]


RunStatus = choice(*RUN_STATUSES)
TestStatus = choice(*TEST_STATUSES)
FailureCategory = choice(*FAILURE_CATEGORIES)
DefectStatus = choice(*DEFECT_STATUSES)
QuarantineStatus = choice(*QUARANTINE_STATUSES)
DefectTarget = choice(*DEFECT_TARGETS)
ShareLayout = choice(*SHARE_LAYOUTS)
SummaryMode = choice(*SUMMARY_MODES)
WorkflowType = choice(*WORKFLOW_TYPES)
SearchEntityTypes = choices(*SEARCH_ENTITY_TYPES)
ActivityCategories = choices(*ACTIVITY_CATEGORIES)
CaseStatuses = choices(*CASE_STATUSES)
CasePriority = choice(*CASE_PRIORITIES, aliases=CASE_PRIORITY_ALIASES)
CasePriorities = choices(*CASE_PRIORITIES, aliases=CASE_PRIORITY_ALIASES)
CaseAutomation = choice(*CASE_AUTOMATION)
PlanStatus = choice(*PLAN_STATUSES)
PlanResult = choice(*PLAN_RESULTS)
PlanItemStatus = choice(*PLAN_ITEM_STATUSES)
FixOutcome = choice(*FIX_OUTCOMES)
AgentActionView = choice(*AGENT_ACTION_VIEWS)
AgentMode = choice(*AGENT_MODES)
TransitionEvents = choices(*TRANSITION_EVENTS)
SavedViewPage = choice(*SAVED_VIEW_PAGES)


# ── Descriptions, from the docstring's ``Args:`` section ─────────────────────

_SECTION = re.compile(r"^(Args|Arguments|Parameters):\s*$")
_ITEM = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.*)$")


class UndescribedParameter(LookupError):
    """A tool's docstring and its signature disagree about the tool's parameters."""


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def read_docstring(doc: Optional[str]) -> tuple[str, dict[str, str]]:
    """``(the text without its Args section, {parameter: its line})`` for a tool's docstring.

    The section starts at a line that is only ``Args:`` and ends before the
    first later line indented no deeper than it. Inside, a line at the
    section's first indentation that reads ``name: text`` starts a parameter;
    deeper lines continue it. Each parameter's text is joined into one line.
    """
    lines = inspect.cleandoc(doc or "").split("\n")
    start = next((number for number, line in enumerate(lines) if _SECTION.match(line.strip())), None)
    if start is None:
        return "\n".join(lines).strip(), {}
    outer = _indent(lines[start])
    end = start + 1
    while end < len(lines) and (not lines[end].strip() or _indent(lines[end]) > outer):
        end += 1
    body = [line for line in lines[start + 1:end] if line.strip()]
    found: dict[str, str] = {}
    current: Optional[str] = None
    inner = _indent(body[0]) if body else 0
    for line in body:
        item = _ITEM.match(line.strip()) if _indent(line) == inner else None
        if item:
            current = item.group(1)
            found[current] = item.group(2).strip()
        elif current is not None:
            found[current] = f"{found[current]} {line.strip()}".strip()
    before = "\n".join(lines[:start]).rstrip()
    after = "\n".join(lines[end:]).strip()
    return (f"{before}\n\n{after}" if before and after else before or after), found


def described(function: Callable[..., Any]) -> tuple[str, inspect.Signature]:
    """A tool's description without its ``Args:`` section, and its signature with each line as a description.

    Raises :class:`UndescribedParameter` when a parameter has no line, or a
    line names no parameter: both mean the docstring was not kept up with the
    signature, and an assistant would be told nothing, or something untrue.
    """
    description, lines = read_docstring(function.__doc__)
    signature = inspect.signature(function, eval_str=True)
    name = getattr(function, "__name__", "tool")
    missing = [parameter for parameter in signature.parameters if not lines.get(parameter)]
    if missing:
        raise UndescribedParameter(
            f"MCP tool {name!r}: no description for {', '.join(missing)}. Add a line for each to the `Args:` "
            "section of its docstring (`name: what it is, where the value comes from, the allowed range`)."
        )
    unknown = [parameter for parameter in lines if parameter not in signature.parameters]
    if unknown:
        raise UndescribedParameter(
            f"MCP tool {name!r}: its docstring describes {', '.join(unknown)}, which it does not take. Remove "
            "the line, or indent it under the parameter it belongs to."
        )
    parameters = [
        parameter.replace(annotation=Annotated[
            Any if parameter.annotation is inspect.Parameter.empty else parameter.annotation,
            Field(description=lines[parameter.name]),
        ])
        for parameter in signature.parameters.values()
    ]
    return description, signature.replace(parameters=parameters)
