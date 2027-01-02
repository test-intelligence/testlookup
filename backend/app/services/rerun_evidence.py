"""Bounded, per-execution retry evidence shared by report and live ingestion."""
from __future__ import annotations

from collections.abc import Mapping

# A reserved extension distinguishes an observed change from a framework's
# retry counter (which by itself says nothing about the earlier outcome).
PREVIOUS_STATUS = "testlookup_previous_status"
_LAST_EXECUTED = "testlookup_last_executed"
FAILURES = ("FAILED", "BROKEN")
_EXECUTED = (*FAILURES, "PASSED")


def previous_status(extensions: object) -> str | None:
    value = extensions.get(PREVIOUS_STATUS) if isinstance(extensions, dict) else None
    return value if value in _EXECUTED else None


def rerun_fields(
    previous: Mapping | None,
    status: str,
    *,
    retry_count: int | None = None,
    is_flaky: bool | None = None,
    extensions: dict | None = None,
) -> dict:
    """Keep the most recent contrary outcome, never old errors or traces.

    A redelivery after commit must not count the same attempts twice. The
    producer can report an exact count. Across writes we only know a lower
    bound, one retry when we actually saw both a pass and a failure.
    """
    if isinstance(extensions, dict):
        extensions = {k: v for k, v in extensions.items() if k not in (PREVIOUS_STATUS, _LAST_EXECUTED)}
    if previous:
        prior_extensions = previous.get("source_extensions")
        earlier = previous_status(prior_extensions)
        old = previous.get("status")
        # A skipped or unknown result can replace the verdict but cannot
        # prove stability or erase a previous execution.
        if old not in _EXECUTED and isinstance(prior_extensions, dict):
            old = prior_extensions.get(_LAST_EXECUTED)
        if old in _EXECUTED and status not in _EXECUTED:
            metadata = extensions if isinstance(extensions, dict) else {}
            extensions = {**metadata, _LAST_EXECUTED: old}
        if (old in FAILURES and status == "PASSED") or (old == "PASSED" and status in FAILURES):
            earlier = old
        if previous.get("retry_count"):
            retry_count = max(previous["retry_count"], retry_count or 0)
        if previous.get("is_flaky_run"):
            is_flaky = True
        if earlier:
            metadata = extensions if isinstance(extensions, dict) else {}
            extensions = {**metadata, PREVIOUS_STATUS: earlier}
            retry_count = max(1, retry_count or 0)
            is_flaky = True
    return {"retry_count": retry_count, "is_flaky_run": is_flaky, "source_extensions": extensions}
