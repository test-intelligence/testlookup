"""
Playwright JSON reporter parser — Tier 1 item 1.

Playwright's built-in ``--reporter=json`` (also the ``PLAYWRIGHT_JSON_OUTPUT_FILE``
output) produces a single JSON document roughly shaped like:

.. code-block:: json

    {
      "config": { "projects": [{ "name": "chromium" }, ...] },
      "suites": [
        {
          "title": "login.spec.ts",
          "file": "tests/login.spec.ts",
          "specs": [
            {
              "title": "redirects to dashboard",
              "file": "tests/login.spec.ts",
              "line": 12,
              "tests": [
                {
                  "projectName": "chromium",
                  "expectedStatus": "passed",
                  "status": "expected|unexpected|flaky|skipped",
                  "results": [
                    {
                      "status": "passed|failed|timedOut|skipped|interrupted",
                      "duration": 1234,
                      "retry": 0,
                      "error": {"message": "...", "stack": "..."},
                      "errors": [{"message": "...", "stack": "..."}]
                    }
                  ]
                }
              ]
            }
          ],
          "suites": [ ...nested... ]
        }
      ]
    }

Key nuances:

* Playwright's "test" is a (spec, browser project) pair. We emit one
  normalized case per combination so the same spec running on chromium
  and webkit show up as two cases — matching how users actually triage.
* Results contain retry attempts. We take the final attempt, respecting
  ``expectedStatus`` for test.fail(), and surface ``retry_count`` on the case.
* ``flaky`` in the test-level ``status`` means "failed then passed on
  retry" — Playwright still runs it as PASSED overall but we tag
  ``is_flaky`` so the downstream flaky detector can pick it up.
* Playwright uses ``timedOut`` for its own timeout exception. We map
  that to ``BROKEN`` (infra/test-setup problem) rather than ``FAILED``.

Timing (EXEC-01), all from the final attempt (the one ``duration_ms`` and the
status describe):

* ``results[].startTime`` → ``started_at``; ``finished_at`` = start +
  ``duration`` (the format states no end, so ``timing_source='derived'``).
* ``parallelIndex`` (the worker slot, stable across worker restarts; falls
  back to ``workerIndex``) → ``worker_id``.
* Top-level hook steps ("Before Hooks" / "After Hooks", or any top-level step
  with ``category == "hook"``) → ``setup_ms`` / ``teardown_ms``, and
  ``call_ms`` = duration − hooks. The stock JSON reporter keeps only
  ``test.step`` steps, so most reports carry no hooks and these keys stay
  absent; reports that serialize every step carry them.
* A step's ``startTime`` (when present) → its ``start_ms`` (epoch ms, as in
  the Allure parser).
* ``stats.startTime`` / ``stats.duration`` → the run timing returned by
  :func:`parse_playwright_json_with_timings`. The format has no suite timing.
"""
from __future__ import annotations

import logging
from typing import Any, Iterable, List, Optional, Tuple

from app.services.parser_timing import epoch_ms, set_case_timing
from app.services.report_timings import (
    TIMING_SOURCE_DERIVED,
    TIMING_SOURCE_REPORT,
    ReportTimings,
    empty_timings,
    finish_from_duration,
    non_negative_ms,
    to_utc,
)

logger = logging.getLogger(__name__)


# Playwright result.status → TestLookup status vocab (PASSED/FAILED/SKIPPED/
# BROKEN/UNKNOWN). The granular ``test_steps.status`` column is fronted by the
# strict ``TestStatus`` enum, so a value outside this vocab silently 422s the
# read endpoint — every emitted (case- and step-level) status MUST land here.
_STATUS_MAP = {
    "passed": "PASSED",
    "expected": "PASSED",     # top-level test status alias
    "failed": "FAILED",
    "unexpected": "FAILED",   # top-level test status alias
    "timedout": "BROKEN",
    "timed_out": "BROKEN",
    "interrupted": "BROKEN",
    "skipped": "SKIPPED",
    "flaky": "PASSED",        # overall flaky run ends PASSED after retry
}

# Hard caps on the granular step tree. Customer-supplied reporter JSON is
# untrusted input at the upload/webhook boundary; Playwright's ``results[].steps``
# nests arbitrarily (each ``expect``/fixture/hook is a node with sub-steps).
# Mirrors allure_parser's caps so a pathological tree cannot (a) blow Python's
# recursion limit mid-ingest, nor (b) materialise an unbounded number of
# ``test_steps`` rows. The shared ``ingestion._insert_step`` re-applies the same
# caps defensively; this keeps the PARSER output bounded at the source too.
_MAX_STEP_DEPTH = 20
_MAX_STEP_NODES = 2000


def _map_step_status(raw: Optional[str], *, has_error: bool = False) -> str:
    """Map a Playwright step/result outcome to the TestLookup status vocab.

    Steps in the JSON reporter carry no explicit ``status`` — a step is failed
    iff it has an ``error``. When ``has_error`` is set and no explicit status is
    given we resolve to FAILED; otherwise fall back to the status map (PASSED
    default for an error-free step)."""
    s = str(raw or "").lower().replace("-", "_")
    if s:
        mapped = _STATUS_MAP.get(s)
        if mapped:
            return mapped
    if has_error:
        return "FAILED"
    return "PASSED" if not s else "UNKNOWN"


def _parse_pw_error(err: Any) -> dict:
    """Normalise one Playwright error object into the common assertion fields.

    Playwright errors carry ``message``, ``stack`` and (for assertion failures)
    a ``snippet`` of the offending source. We surface ``snippet`` as ``expected``
    context when present so the UI's expected/actual column isn't empty.
    """
    if not isinstance(err, dict):
        return {}
    msg = err.get("message")
    stack = err.get("stack")
    snippet = err.get("snippet")
    return {
        "assertion_message": (str(msg)[:2000] if msg else None),
        "assertion_trace": (str(stack)[:10000] if stack else None),
        "expected": (str(snippet)[:2000] if snippet else None),
    }


def _result_errors(result: dict) -> list:
    """Return ALL error objects for a result attempt, preferring the ``errors``
    array (newer Playwright, may hold multiple assertion failures) and falling
    back to the single ``error`` object."""
    errors = result.get("errors")
    if isinstance(errors, list) and errors:
        return [e for e in errors if isinstance(e, dict)]
    single = result.get("error")
    if isinstance(single, dict):
        return [single]
    return []


def _parse_pw_steps(
    raw_steps: Any,
    depth: int = 0,
    counter: Optional[dict] = None,
) -> List[dict]:
    """Recursively normalise Playwright ``results[].steps`` into the common
    step dict shape.

    Each native step node carries ``title``, ``category`` (e.g. ``test.step`` /
    ``expect`` / ``hook`` / ``pw:api``), ``duration`` (ms), optional ``error``
    and nested ``steps``. A step is FAILED iff it has an ``error`` (the reporter
    does not emit a per-step status field), so we derive status from error
    presence. Bounded by ``_MAX_STEP_DEPTH`` / shared ``_MAX_STEP_NODES`` so a
    hostile tree cannot recurse/expand without bound — mirrors allure_parser.
    """
    out: List[dict] = []
    if not isinstance(raw_steps, list):
        return out
    if depth > _MAX_STEP_DEPTH:
        return out  # truncate subtrees deeper than the cap
    if counter is None:
        counter = {"nodes": 0}
    for node in raw_steps:
        if not isinstance(node, dict):
            continue
        if counter["nodes"] >= _MAX_STEP_NODES:
            break  # global node budget exhausted — drop the remainder
        counter["nodes"] += 1
        err = node.get("error")
        err_fields = _parse_pw_error(err)
        dur = node.get("duration")
        out.append({
            "name": str(node.get("title") or "step"),
            "keyword": (str(node["category"]) if node.get("category") else None),
            "status": _map_step_status(None, has_error=bool(err_fields)),
            "start_ms": epoch_ms(node.get("startTime")),
            "duration_ms": int(dur) if isinstance(dur, (int, float)) else None,
            "assertion_message": err_fields.get("assertion_message"),
            "assertion_trace": err_fields.get("assertion_trace"),
            "expected": err_fields.get("expected"),
            "actual": None,
            "parameters": [],
            "attachments": [],
            "steps": _parse_pw_steps(node.get("steps") or [], depth + 1, counter),
        })
    return out


def _result_step_tree(final_result: Optional[dict]) -> List[dict]:
    """Build the common step tree for the final attempt: the native nested
    ``steps`` plus a synthetic top-level step per ``errors[]`` entry that the
    step tree didn't already surface, so EVERY assertion failure is captured
    (not just the first)."""
    if not isinstance(final_result, dict):
        return []
    counter = {"nodes": 0}
    steps = _parse_pw_steps(final_result.get("steps") or [], 0, counter)

    # Keep ALL result-level errors as top-level assertion entries. The native
    # step tree often carries only the first failure (or none, when the failure
    # is a hook/timeout outside test.step), so append a synthetic step per error
    # that the tree didn't represent. Dedup on assertion_message to avoid
    # double-listing an error that the step tree already attached.
    seen_msgs = set()

    def _collect(nodes: list) -> None:
        for n in nodes:
            if n.get("assertion_message"):
                seen_msgs.add(n["assertion_message"])
            _collect(n.get("steps") or [])

    _collect(steps)

    for err in _result_errors(final_result):
        if counter["nodes"] >= _MAX_STEP_NODES:
            break
        fields = _parse_pw_error(err)
        msg = fields.get("assertion_message")
        if msg and msg in seen_msgs:
            continue
        counter["nodes"] += 1
        if msg:
            seen_msgs.add(msg)
        steps.append({
            "name": "error",
            "keyword": "error",
            "status": "FAILED",
            "start_ms": None,
            "duration_ms": None,
            "assertion_message": fields.get("assertion_message"),
            "assertion_trace": fields.get("assertion_trace"),
            "expected": fields.get("expected"),
            "actual": None,
            "parameters": [],
            "attachments": [],
            "steps": [],
        })
    return steps


def parse_playwright_json(content: str, test_run_id: str) -> List[dict]:
    """Parse Playwright ``--reporter=json`` output into normalized cases.

    Args:
        content: Raw JSON string emitted by the Playwright JSON reporter.
        test_run_id: The TestRun UUID to stamp on each normalized row.

    Returns:
        List of dicts matching the TestLookup ingestion contract. Empty
        list on malformed input — never raises. One entry per (spec,
        projectName) pair.
    """
    return _parse(content, test_run_id)[0]


def parse_playwright_json_with_timings(content: str, test_run_id: str) -> Tuple[List[dict], ReportTimings]:
    """The cases of :func:`parse_playwright_json` plus the run timing in ``stats``."""
    return _parse(content, test_run_id)


def _run_timings(payload: dict) -> ReportTimings:
    raw_stats = payload.get("stats")
    stats: dict = raw_stats if isinstance(raw_stats, dict) else {}
    started = to_utc(stats.get("startTime"))
    wall_ms = non_negative_ms(stats.get("duration"))
    timings = empty_timings()
    timings["run_started_at"] = started
    timings["run_finished_at"] = finish_from_duration(started, wall_ms)
    timings["run_wall_ms"] = wall_ms
    return timings


def _parse(content: str, test_run_id: str) -> Tuple[List[dict], ReportTimings]:
    import json
    try:
        payload = json.loads(content)
    except (ValueError, TypeError) as exc:
        logger.warning("Failed to parse Playwright JSON — invalid JSON: %s", exc)
        return [], empty_timings()

    if not isinstance(payload, dict):
        logger.warning("Playwright JSON root must be an object, got %s", type(payload).__name__)
        return [], empty_timings()

    top_suites = payload.get("suites") or []
    if not isinstance(top_suites, list):
        logger.warning("Playwright JSON 'suites' is not a list — skipping")
        return [], empty_timings()

    config = payload.get("config") if isinstance(payload.get("config"), dict) else {}
    parser_version = config.get("version") or payload.get("version")
    normalized: List[dict] = []
    for suite in _walk_suites(top_suites, parents=()):
        suite_title_path = suite["parents"] + (suite["title"],)
        suite_file = suite.get("file") or ""
        for spec in suite.get("specs") or []:
            if not isinstance(spec, dict):
                continue
            spec_title = str(spec.get("title") or "")
            spec_file = str(spec.get("file") or suite_file)
            spec_line = spec.get("line")
            suite_name = _build_suite_name(spec_file, suite_title_path)
            for test in spec.get("tests") or []:
                case = _normalize_test(
                    test,
                    spec_title=spec_title,
                    spec_file=spec_file,
                    spec_line=spec_line,
                    suite_name=suite_name,
                    test_run_id=test_run_id,
                    parser_version=(str(parser_version)[:100] if parser_version is not None else None),
                )
                if case is not None:
                    normalized.append(case)
    return normalized, _run_timings(payload)


def _walk_suites(suites: list, parents: tuple[str, ...]) -> Iterable[dict]:
    """Depth-first flatten. Yields every suite (not just leaves) so
    top-level specs are visited alongside nested ones."""
    for suite in suites:
        if not isinstance(suite, dict):
            continue
        title = str(suite.get("title") or suite.get("file") or "")
        file_ = str(suite.get("file") or "")
        yield {
            "title": title,
            "file": file_,
            "parents": parents,
            "specs": suite.get("specs") or [],
        }
        child = suite.get("suites")
        if isinstance(child, list) and child:
            yield from _walk_suites(child, parents + (title,))


def _build_suite_name(spec_file: str, title_path: tuple[str, ...]) -> str:
    joined = " > ".join(t for t in title_path if t)
    if spec_file and joined:
        return f"{spec_file} :: {joined}"
    return spec_file or joined or "Unknown"


def _normalize_test(
    test: Any,
    *,
    spec_title: str,
    spec_file: str,
    spec_line: Any,
    suite_name: str,
    test_run_id: str,
    parser_version: Optional[str],
) -> Optional[dict]:
    if not isinstance(test, dict):
        return None
    project_name = str(test.get("projectName") or "").strip()
    raw_status = str(test.get("status") or "").lower().replace("-", "_")
    results = test.get("results") or []
    if not isinstance(results, list):
        results = []

    # Pick the final attempt — that's what determines the end-state status.
    final_result = results[-1] if results else None
    attempt_count = len(results)
    retry_count = max(0, attempt_count - 1)

    # Resolve the status. Prefer the per-result status (more granular —
    # distinguishes ``timedOut`` from plain ``failed``) and fall back to
    # the top-level test status when results are absent.
    if final_result and isinstance(final_result, dict):
        result_status = str(final_result.get("status") or "").lower().replace("-", "_")
    else:
        result_status = raw_status

    status = _STATUS_MAP.get(result_status) or _STATUS_MAP.get(raw_status) or "BROKEN"
    # test.fail() expects an assertion failure. Timeouts, interruptions and
    # skips keep their own meaning. Without an attempt, use the reported outcome.
    expects_failure = str(test.get("expectedStatus") or "").lower() == "failed"
    if expects_failure and result_status in ("passed", "failed"):
        status = "PASSED" if result_status == "failed" else "FAILED"

    # Flaky == the test had BOTH a failed and a passed attempt (Playwright's own
    # ``flaky`` top-level status means exactly this: failed then passed on retry).
    # Derive structurally from the per-attempt statuses so we still catch flakes
    # when the reporter omits the top-level ``flaky`` label.
    attempt_statuses = [
        _STATUS_MAP.get(str(r.get("status") or "").lower().replace("-", "_"))
        for r in results
        if isinstance(r, dict)
    ]
    had_pass = any(s == "PASSED" for s in attempt_statuses)
    had_fail = any(s in ("FAILED", "BROKEN") for s in attempt_statuses)
    is_flaky = raw_status == "flaky" or (had_pass and had_fail)

    duration_ms: Optional[int] = None
    error_message: Optional[str] = None
    stack_trace: Optional[str] = None
    if isinstance(final_result, dict):
        d = final_result.get("duration")
        if isinstance(d, (int, float)):
            duration_ms = int(d)

        # Case-level error_message/stack_trace come from the FIRST error of the
        # final attempt (the headline failure). ALL errors are preserved in the
        # granular step tree below — stack_trace was previously DROPPED when the
        # error carried only ``snippet``; now it is persisted via assertion_trace
        # on the step entries and the headline error here.
        first_errs = _result_errors(final_result)
        if expects_failure and result_status == "passed":
            error_message = "Expected the test to fail, but it passed."
        elif first_errs and not (expects_failure and result_status == "failed"):
            head = _parse_pw_error(first_errs[0])
            error_message = head.get("assertion_message")
            stack_trace = head.get("assertion_trace") or head.get("expected")

    test_name = spec_title
    if project_name:
        test_name = f"{spec_title} [{project_name}]"

    full_name = f"{spec_file}:{spec_line}" if spec_file and spec_line else spec_title

    steps = _result_step_tree(final_result if isinstance(final_result, dict) else None)
    case = {
        "test_run_id": test_run_id,
        "test_name": test_name,
        "full_name": full_name,
        "suite_name": suite_name,
        "class_name": spec_file or None,
        "package_name": None,
        "status": status,
        "duration_ms": duration_ms,
        "error_message": error_message,
        "stack_trace": stack_trace,
        "retry_count": retry_count,
        "is_flaky": is_flaky,
        "tags": [project_name] if project_name else [],
        "attachments": [],
        # Native nested step tree of the final attempt in the common step dict
        # shape (+ a synthetic top-level step per remaining errors[] entry).
        "steps": steps,
        "steps_present": bool(steps),
        "framework": "playwright",
        "parser_format": "playwright",
        "parser_version": parser_version,
    }
    if isinstance(final_result, dict):
        _attach_attempt_timing(case, final_result, duration_ms)
    return case


def _worker_slot(result: dict) -> Optional[int]:
    """The worker slot of an attempt: ``parallelIndex`` (stable across worker restarts), else ``workerIndex``."""
    for key in ("parallelIndex", "workerIndex"):
        value = result.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            return value
    return None


def _hook_split(result: dict) -> Tuple[Optional[int], Optional[int]]:
    """(setup_ms, teardown_ms) from the attempt's top-level hook steps; (None, None) when it carries none."""
    steps = result.get("steps")
    if not isinstance(steps, list):
        return None, None
    setup: Optional[int] = None
    teardown: Optional[int] = None
    for node in steps:
        if not isinstance(node, dict):
            continue
        title = str(node.get("title") or "")
        if node.get("category") != "hook" and title not in ("Before Hooks", "After Hooks"):
            continue
        ms = non_negative_ms(node.get("duration"))
        if ms is None:
            continue
        lowered = title.lower()
        if lowered.startswith("before"):
            setup = (setup or 0) + ms
        elif lowered.startswith("after"):
            teardown = (teardown or 0) + ms
    return setup, teardown


def _attach_attempt_timing(case: dict, result: dict, duration_ms: Optional[int]) -> None:
    started = to_utc(result.get("startTime"))
    setup, teardown = _hook_split(result)
    call: Optional[int] = None
    if setup is not None or teardown is not None:
        setup, teardown = setup or 0, teardown or 0
        if duration_ms is not None:
            call = max(0, duration_ms - setup - teardown)
    derived = started is not None or setup is not None
    set_case_timing(
        case,
        started_at=started,
        finished_at=finish_from_duration(started, duration_ms),
        setup_ms=setup,
        call_ms=call,
        teardown_ms=teardown,
        worker_id=_worker_slot(result),
        source=TIMING_SOURCE_DERIVED if derived else TIMING_SOURCE_REPORT,
    )
