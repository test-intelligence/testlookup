"""TM-4 A3: every write to the test catalogue reaches the sealed audit trail, or says why it does not.

``test_case_audit_logs`` is the trail an auditor exports and the hourly
checkpoints seal. A write route that never stages a row there leaves a change
nobody can attribute later. Before this test, six kinds of change wrote none:
linking and unlinking a requirement, dismissing a duplicate pair (and merging
one without deprecating the loser), creating / editing / deleting a suite or
making it the default, assigning a suite's owner, a suite's review verdict on
a run, and clearing a case's stale mark.

How the test decides (it reads the code that runs, not a list of names):

* The write routes are taken from the application's own route table: every
  POST / PUT / PATCH / DELETE under ``/api/v1/test-management`` and every
  write route of the suite and duplicate routers.
* A route is covered when its handler REACHES the audit writer
  (``audit_event``, or a ``TestCaseAuditLog`` built directly): the handler's
  source is parsed, each call is resolved to the real function object through
  the handler's own globals and local imports, and the walk follows calls into
  ``app.*`` functions.
* A route that is not covered must be listed in ``NOT_IN_THE_HANDLER`` with
  either the worker task that writes the row (which must itself reach the
  writer) or a reason. A listed route that does reach the writer, and a listed
  route that no longer exists, both fail: the list cannot go stale.

Reaching the writer is necessary, not sufficient. What each row holds is
proven against PostgreSQL in
``tests/integration/test_test_management_audit_coverage_postgres.py``.
"""
from __future__ import annotations

import ast
import importlib
import inspect
import operator
import re
import textwrap
import types
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

import pytest

from app.models.postgres import TestCaseAuditLog
from app.services.test_management_audit_service import audit_event

WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
PREFIX = "/api/v1/test-management"
#: Routers outside the prefix whose writes change the catalogue too.
CATALOGUE_ROUTER_MODULES = frozenset({"app.routers.suites", "app.routers.duplicates"})
SINKS = frozenset({audit_event, TestCaseAuditLog})
MAX_DEPTH = 8


@dataclass(frozen=True)
class Via:
    """The row is written by a worker task the route queues: ``module:attribute`` (``Class.method`` too)."""

    task: str


@dataclass(frozen=True)
class Exempt:
    reason: str


#: Write routes whose handler does not stage an audit row itself.
NOT_IN_THE_HANDLER: dict[str, Any] = {
    f"POST {PREFIX}/cases/ai-missing/async": Via("app.worker.tasks:check_missing_cases_task"),
    f"POST {PREFIX}/cases/ai-generate/async": Via("app.worker.tasks:generate_ai_test_cases_task"),
    f"POST {PREFIX}/plans/ai-create/async": Via("app.worker.tasks:create_ai_test_plan_task"),
    f"POST {PREFIX}/strategies/ai-generate/async": Via("app.worker.tasks:generate_ai_strategy_task"),
    f"POST {PREFIX}/cases/ai-coverage": Exempt("writes nothing: a model call that returns an analysis"),
    f"POST {PREFIX}/baselines/preview": Exempt("writes nothing: counts the test cases a baseline would hold"),
    f"POST {PREFIX}/cases/rag-retrieve": Exempt("writes nothing: returns the retrieved sources"),
    f"POST {PREFIX}/cases/ai-requirements/async": Exempt(
        "writes nothing: queues a model call that previews the requirements found in a description; the "
        "generation that follows it is audited by its own task"
    ),
    f"POST {PREFIX}/cases/{{case_id}}/comments": Exempt(
        "a comment is discussion about a case, not a change to it; comments are append-only (no edit or "
        "delete route) and the activity feed records each one"
    ),
    f"POST {PREFIX}/case-exports/cases": Exempt(
        "starts a background export and changes no case; the download is recorded in the settings audit log, "
        "never in the trail an audit export reads"
    ),
    f"POST {PREFIX}/case-exports/history": Exempt(
        "starts a background export of the version history and changes no case; the download is recorded in "
        "the settings audit log"
    ),
    f"POST {PREFIX}/case-exports/audit": Exempt(
        "starts a background export of the audit trail and changes nothing in it; the download is recorded in "
        "the settings audit log, never in the trail it reads"
    ),
    f"POST {PREFIX}/case-exports/{{job_id}}/download-ticket": Exempt(
        "issues a 60-second, single-use download credential; the download it opens is recorded in the "
        "settings audit log"
    ),
    f"POST {PREFIX}/case-imports": Exempt(
        "stores a file and queues its check, which writes no test case; the import it becomes is audited case by case"
    ),
    f"POST {PREFIX}/case-imports/{{import_id}}/apply": Via("app.worker.test_case_import_runner:_Turn.apply"),
    f"POST {PREFIX}/case-imports/{{import_id}}/undo": Via("app.worker.test_case_import_runner:_Turn.undo"),
    f"POST {PREFIX}/case-imports/{{import_id}}/cancel": Exempt(
        "stops the worker; each test case it had changed by then has its own row, written with the change"
    ),
    f"POST {PREFIX}/traceability/look-up": Exempt(
        "reads the project's tracker again in the background; the title and status it brings are the tracker's, not "
        "a change to a requirement. Choosing the tracker is audited"
    ),
    f"POST {PREFIX}/case-files": Exempt(
        "stores a file that no test case has yet; the test case that is saved with it is audited, and a file no "
        "test case took is removed after a day"
    ),
    "POST /api/v1/projects/{project_id}/duplicate-candidates/detect": Exempt(
        "fills the review queue with candidate pairs and changes no case; resolving a pair (merge, dismiss) is audited"
    ),
}


# ── the walk ─────────────────────────────────────────────────────────────────


def _function(obj: Any) -> Any:
    """The plain function behind a Celery task, a bound method or a decorated function."""
    obj = getattr(obj, "run", obj) if not isinstance(obj, types.FunctionType) else obj
    obj = getattr(obj, "__func__", obj)
    return inspect.unwrap(obj)


def _scope(func: Any, tree: ast.AST) -> dict[str, Any]:
    scope = dict(getattr(func, "__globals__", {}))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            try:
                module = importlib.import_module(node.module)
            except Exception:  # noqa: BLE001 - an optional dependency is not part of the walk
                continue
            for alias in node.names:
                found = getattr(module, alias.name, None)
                if found is None:
                    try:
                        found = importlib.import_module(f"{node.module}.{alias.name}")
                    except Exception:  # noqa: BLE001
                        found = None
                scope[alias.asname or alias.name] = found
        elif isinstance(node, ast.Import):
            for alias in node.names:
                try:
                    name = alias.name if alias.asname else alias.name.split(".")[0]
                    scope[alias.asname or name] = importlib.import_module(name)
                except Exception:  # noqa: BLE001
                    continue
    return scope


def _resolve(node: ast.AST, scope: dict[str, Any]) -> Any:
    if isinstance(node, ast.Name):
        return scope.get(node.id)
    if isinstance(node, ast.Attribute):
        base = _resolve(node.value, scope)
        if base is None:
            return None
        try:
            return getattr(base, node.attr, None)
        except Exception:  # noqa: BLE001 - a lazy attribute that needs configuration
            return None
    return None


def _calls(func: Any, sinks: frozenset[Any] = SINKS) -> set[Any]:
    """The sinks (the audit writer by default) and the ``app.*`` functions that ``func`` calls by name."""
    try:
        tree = ast.parse(textwrap.dedent(inspect.getsource(func)))
    except (OSError, TypeError, SyntaxError):
        return set()
    scope = _scope(func, tree)
    found: set[Any] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        target = _resolve(node.func, scope)
        if target in sinks:
            found.add(target)
            continue
        if isinstance(target, types.FunctionType) or hasattr(target, "__wrapped__"):
            target = inspect.unwrap(target)
            if getattr(target, "__module__", "").startswith("app."):
                found.add(target)
    return found


def reaches(func: Any, sinks: frozenset[Any], _seen: Optional[set[Any]] = None, _depth: int = 0) -> bool:
    """Does ``func`` call one of ``sinks``, itself or through the ``app.*`` functions it calls?

    The walk other guards reuse with their own sinks
    (``test_plan_changes_write_a_version.py``).
    """
    seen = set() if _seen is None else _seen
    func = _function(func)
    if func in seen or _depth > MAX_DEPTH:
        return False
    seen.add(func)
    for called in _calls(func, sinks):
        if called in sinks or reaches(called, sinks, seen, _depth + 1):
            return True
    return False


def reaches_the_audit_writer(func: Any) -> bool:
    return reaches(func, SINKS)


def catalogue_write_routes() -> dict[str, Callable[..., Any]]:
    from app.main import app

    routes: dict[str, Callable[..., Any]] = {}
    for route in app.routes:
        path = getattr(route, "path", "")
        endpoint = getattr(route, "endpoint", None)
        methods: Iterable[str] = getattr(route, "methods", None) or ()
        if endpoint is None:
            continue
        if not (path.startswith(PREFIX) or endpoint.__module__ in CATALOGUE_ROUTER_MODULES):
            continue
        for method in sorted(WRITE_METHODS.intersection(methods)):
            routes[f"{method} {path}"] = endpoint
    return routes


def _task(reference: str) -> Any:
    module, attribute = reference.split(":")
    return operator.attrgetter(attribute)(importlib.import_module(module))


# ── the tests ────────────────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def routes() -> dict[str, Callable[..., Any]]:
    return catalogue_write_routes()


def test_the_route_table_is_the_real_one(routes):
    """A walk over an empty or partial table would pass everything."""
    assert len(routes) >= 45
    for known in (
        f"POST {PREFIX}/cases", f"PATCH {PREFIX}/cases/{{case_id}}", f"POST {PREFIX}/cases/import",
        f"POST {PREFIX}/plans/{{plan_id}}/items", "POST /api/v1/suites",
        "POST /api/v1/projects/{project_id}/duplicate-candidates/{candidate_id}/merge",
    ):
        assert known in routes, known


def test_the_walk_tells_a_writer_from_a_reader():
    """The walk itself: it must see the writer through a local import, and must not invent one."""
    from app.routers.test_management_audit import get_audit_log
    from app.routers.test_management_cases import update_test_case
    from app.services.requirement_traceability_service import add_link, list_links

    assert reaches_the_audit_writer(update_test_case), "through update_managed_test_case, two calls down"
    assert reaches_the_audit_writer(add_link)
    assert not reaches_the_audit_writer(list_links), "a read"
    assert not reaches_the_audit_writer(get_audit_log), "reading the trail is not writing it"


def test_every_catalogue_write_route_reaches_the_audit_writer(routes):
    unaudited = sorted(
        key for key, endpoint in routes.items()
        if key not in NOT_IN_THE_HANDLER and not reaches_the_audit_writer(endpoint)
    )
    assert unaudited == [], (
        "These write routes stage no test_case_audit_logs row. Call audit_event on the request's session, "
        f"or list the route in NOT_IN_THE_HANDLER with the task that does or the reason: {unaudited}"
    )


def test_the_exceptions_are_real_and_current(routes):
    stale = sorted(key for key in NOT_IN_THE_HANDLER if key not in routes)
    assert stale == [], f"listed routes that no longer exist: {stale}"
    for key, entry in NOT_IN_THE_HANDLER.items():
        assert not reaches_the_audit_writer(routes[key]), (
            f"{key} now stages an audit row itself: remove it from NOT_IN_THE_HANDLER"
        )
        if isinstance(entry, Via):
            assert reaches_the_audit_writer(_task(entry.task)), f"{entry.task} (for {key}) stages no audit row"
        else:
            assert isinstance(entry, Exempt) and len(entry.reason) > 20, key


@pytest.mark.parametrize("key", [
    f"POST {PREFIX}/cases/{{case_id}}/requirements",
    f"DELETE {PREFIX}/cases/{{case_id}}/requirements/{{requirement_link_id}}",
    f"POST {PREFIX}/cases/{{case_id}}/dismiss-stale",
    f"PUT {PREFIX}/suite-owners/{{suite_name}}",
    f"PUT {PREFIX}/suite-reviews/by-run/{{test_run_id}}/{{suite_name}}",
    "POST /api/v1/suites",
    "PATCH /api/v1/suites/{suite_id}",
    "DELETE /api/v1/suites/{suite_id}",
    "POST /api/v1/suites/{suite_id}/set-default",
    "POST /api/v1/projects/{project_id}/duplicate-candidates/{candidate_id}/dismiss",
    "POST /api/v1/projects/{project_id}/duplicate-candidates/{candidate_id}/merge",
])
def test_the_routes_this_story_closed_stay_closed(routes, key):
    """Named one by one, so removing a call fails here with the route's name and not only in the sweep."""
    assert reaches_the_audit_writer(routes[key]), key


# ── the words the trail is written in ────────────────────────────────────────

BACKEND = Path(__file__).resolve().parents[2]
AUDIT_TAB_MODEL = BACKEND.parent / "frontend" / "src" / "pages" / "test-management" / "auditTabModel.ts"
#: Calls whose entity type or action is not written as a literal: where the words come from instead.
_PASSED_THROUGH = "app/services/test_management_audit_service.py"   # audit_event's own TestCaseAuditLog(...)
_LIFECYCLE = "app/services/test_case_lifecycle_service.py"          # name: a LifecycleAction, or an imported status
_SIGNATURES = "app/services/test_signature_service.py"              # entity_type: every kind of item that is signed


def _words(node: ast.AST, module: Any) -> Optional[set[str]]:
    """The strings an argument can be: a literal, a module constant, or either side of a conditional."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, ast.Name) and isinstance(getattr(module, node.id, None), str):
        return {getattr(module, node.id)}
    if isinstance(node, ast.IfExp):
        left, right = _words(node.body, module), _words(node.orelse, module)
        return None if left is None or right is None else left | right
    return None


def written_vocabulary() -> tuple[set[str], set[str], list[str]]:
    """(entity types, actions, calls this could not read) over every audit write in ``app/``."""
    from app.services.test_case_lifecycle_service import STATUS_IMPORTED, LifecycleAction
    from app.services.test_signature_vocab import ENTITY_TYPES

    entities: set[str] = set()
    actions: set[str] = set()
    unread: list[str] = []
    for path in sorted((BACKEND / "app").rglob("*.py")):
        relative = path.relative_to(BACKEND).as_posix()
        source = path.read_text(encoding="utf-8")
        if "audit_event" not in source and "TestCaseAuditLog(" not in source:
            continue
        module = importlib.import_module(relative[:-3].replace("/", "."))
        for node in ast.walk(ast.parse(source)):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            if name == "audit_event" and len(node.args) >= 5:
                pair = (node.args[1], node.args[4])
            elif name == "TestCaseAuditLog":
                keywords = {k.arg: k.value for k in node.keywords}
                if "entity_type" not in keywords or "action" not in keywords:
                    continue
                pair = (keywords["entity_type"], keywords["action"])
            else:
                continue
            for argument, bag in zip(pair, (entities, actions)):
                words = _words(argument, module)
                if words is not None:
                    bag.update(words)
                elif relative == _LIFECYCLE and ast.unparse(argument) == "name":
                    bag.update({action.value for action in LifecycleAction} | {STATUS_IMPORTED})
                elif relative == _SIGNATURES and ast.unparse(argument) == "entity_type":
                    bag.update(ENTITY_TYPES)
                elif relative != _PASSED_THROUGH:
                    unread.append(f"{relative}:{node.lineno} {ast.unparse(argument)}")
    return entities, actions, unread


def _audit_tab_list(name: str) -> set[str]:
    text = AUDIT_TAB_MODEL.read_text(encoding="utf-8")
    start = text.index(f"export const {name} = [")
    return set(re.findall(r"'([a-z_]+)'", text[start:text.index("] as const", start)]))


def test_every_audit_write_states_its_words_readably():
    """A new call that builds its entity type or action at run time must be taught to this test."""
    entities, actions, unread = written_vocabulary()
    assert unread == [], f"cannot read the entity type or action of: {unread}"
    assert {"test_case", "test_plan", "test_suite", "duplicate_candidate"} <= entities
    assert {"created", "approve", "requirement_linked", "assigned", "cleared", "generation_accepted"} <= actions


def test_the_audit_tab_can_filter_by_every_word_the_product_writes():
    """The Audit tab's two filter lists are hand-written; a word missing there is a change nobody can filter to."""
    entities, actions, _ = written_vocabulary()
    assert sorted(entities - _audit_tab_list("AUDIT_ENTITY_TYPES")) == []
    assert sorted(actions - _audit_tab_list("AUDIT_ACTIONS")) == []
    # ...and the lists offer nothing the product never writes (a filter that can only come back empty).
    assert sorted(_audit_tab_list("AUDIT_ENTITY_TYPES") - entities) == []
    assert sorted(_audit_tab_list("AUDIT_ACTIONS") - actions) == []
