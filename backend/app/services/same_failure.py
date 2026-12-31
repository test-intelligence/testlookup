"""Which failures of one run are the same failure, so a model is asked once (issue 1010).

A run in which one endpoint is down fails every test that calls it, with one
message. Triage asked the model about each of them: about seven calls a test,
so four such failures used up the run's call budget and the summary, which
comes later, was refused its own.

Two failures are the same failure here when nothing but run-specific values
(counts, ids, timestamps) differs between their WHOLE messages. That is
stricter than the failure group a page shows, which compares 80 characters of
the first line: the group is a way to browse, this decides what a person is
told about a test. The rules engine's own reading is part of the comparison, so
a test with a flaky history is not answered for by one that has just broken.

Pure: no database, no model.
"""
from __future__ import annotations

import copy
import re
from typing import Any, Mapping, Optional

from app.services.classifier_evidence import CLASSIFIER_EVIDENCE_KIND
from app.services.flaky_signals import without_run_values

#: How much of a message is compared. A longer one is compared by its start.
_MESSAGE_CHARS = 4000
_EXCERPT_CHARS = 300
#: "got 503" and "got 404" are different failures although only a number differs.
_HTTP_ERROR = re.compile(r"(?<!\d)[45]\d\d(?!\d)")
#: Per-test fields of an answer: each test gets its own.
_NOT_SHARED = ("_audit", "_artifact_uri", "_classifier_outcome", "_confidence_adjustments",
               "confidence_validated", "flakiness_data", "test_name", "suite_name")


def same_failure_key(meta: Mapping[str, Any]) -> Optional[tuple[str, ...]]:
    """What two failures must share to be answered together; None for one that stands alone."""
    message = str(meta.get("error_message") or "").strip()[:_MESSAGE_CHARS]
    text = without_run_values(message)
    if len(text.split()) < 2:
        # Nothing, or an exception's name: it says how the test ended and not why.
        return None
    from app.services.rules_engine import RulesEngine

    reading = RulesEngine.classify_test(error_message=message, history=dict(meta.get("flakiness_data") or {}))
    return (
        text,
        " ".join(_HTTP_ERROR.findall(message)),
        str(meta.get("status") or ""),
        str(reading.get("failure_category") or ""),
        str(reading.get("confidence_rule_id") or ""),
    )


def is_shareable(answer: Mapping[str, Any]) -> bool:
    """Whether a model really answered: a timeout, an error or a rules fallback is not passed on."""
    routing = answer.get("_routing") or {}
    return (
        routing.get("mode_used", "llm") == "llm"
        and answer.get("schema_validated") is not False
        and not any(answer.get(key) for key in ("error", "timed_out", "budget_exhausted", "fallback_tier"))
    )


def answer_for_same_failure(
    answer: Mapping[str, Any], *, lead_id: str, lead_name: str | None, meta: Mapping[str, Any]
) -> dict[str, Any]:
    """The answer to one failure, for another test that failed the same way.

    The cause, the category and the advice are the same. The evidence is not:
    what a tool observed is attested for the test it was read for, so this test
    cites its own message and names the test that was investigated.
    """
    from app.services.evidence_sanitizer import sanitize_reference_text

    shared = {key: copy.deepcopy(value) for key, value in answer.items() if key not in _NOT_SHARED}
    name = str(lead_name or "another test")[:200]
    own, _, _ = sanitize_reference_text(str(meta.get("error_message") or ""), limit=_EXCERPT_CHARS)
    shared["evidence_references"] = [{
        "source": "same_failure",
        "kind": CLASSIFIER_EVIDENCE_KIND,
        "excerpt": own,
        "test_name": str(meta.get("test_name") or "")[:200] or None,
        "basis": f"Same error as {name}, which was analysed for both.",
    }]
    shared["_routing"] = {
        **(shared.get("_routing") or {}),
        "same_failure_as": {"test_case_id": str(lead_id), "test_name": name},
    }
    return shared
