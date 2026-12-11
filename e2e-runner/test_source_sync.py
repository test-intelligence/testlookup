"""A failed sync attempt the worker retries is not the end of a journey's wait.

Release journey TL-TCM-004 failed once on the hosted disposable stack because
one of its five knowledge sources read ``failed``. The journey stopped at the
first ``synced`` or ``failed``. The worker writes ``failed`` after every failed
attempt and retries most of them 30 seconds later, so that read was not final.
"""

from pathlib import Path
import re
import xml.etree.ElementTree as ET

import pytest

from run import client_evidence, sync_evidence
from source_sync import CATEGORIES, KINDS, PROPERTY, RETRY_SECONDS, RETRY_WAIT, category, settle

LIVE = Path(__file__).resolve().parent / "live"


class Reads:
    """A source read once a second: each entry is the status for that second."""

    def __init__(self, statuses, error="Failed to fetch Jira issue QA-7: target DNS resolution failed (gaierror)"):
        self.statuses, self.error, self.second, self.notes = list(statuses), error, 0, []

    def clock(self):
        return self.second

    def sleep(self, seconds):
        self.second += seconds

    def read(self):
        status = self.statuses[min(self.second, len(self.statuses) - 1)]
        return {"sync_status": status, "sync_error": self.error if status == "failed" else None}

    def settle(self, **limits):
        return settle(
            self.read, "the REQ-11 source", note=lambda kind, word: self.notes.append((kind, word)),
            clock=self.clock, sleep=self.sleep, **limits,
        )


def test_a_source_the_worker_retries_is_synced_and_recorded_as_retried():
    # Failed after two seconds; the worker's retry starts RETRY_SECONDS later.
    source = Reads(["syncing"] * 2 + ["failed"] * RETRY_SECONDS + ["syncing"] * 2 + ["synced"])
    assert source.settle()["sync_status"] == "synced"
    assert source.notes == [("retried", "fetch_name_resolution")]
    assert source.second == 2 + RETRY_SECONDS + 2


def test_a_source_that_synced_first_time_records_nothing():
    source = Reads(["pending", "syncing", "synced"])
    assert source.settle()["sync_status"] == "synced"
    assert source.notes == []


def test_a_source_still_failed_after_the_retry_wait_fails_with_its_category():
    source = Reads(["syncing", "failed"], error="Jira API error: HTTP 503")
    with pytest.raises(AssertionError, match=r"the REQ-11 source did not sync: still failed 45 seconds") as failure:
        source.settle()
    assert source.notes == [("failed", "fetch_http_status")]
    assert source.second == 1 + RETRY_WAIT
    # The text is in the failure for the private diagnostics; the report never reads it.
    assert "Jira API error: HTTP 503" in str(failure.value)


def test_a_retry_that_fails_too_reports_the_later_failure():
    source = Reads(["failed"] * 31 + ["syncing"] + ["failed"])
    source.read = lambda: {
        "sync_status": source.statuses[min(source.second, len(source.statuses) - 1)],
        "sync_error": "Timeout fetching Jira issue QA-7" if source.second > 31 else source.error,
    }
    with pytest.raises(AssertionError, match="did not sync"):
        source.settle()
    assert source.notes == [("failed", "fetch_timeout")]


def test_a_source_that_never_leaves_syncing_times_out():
    for statuses, seconds in ((["syncing"], 90), (["failed"] * 30 + ["syncing"], RETRY_WAIT + 90)):
        source = Reads(statuses)
        with pytest.raises(AssertionError, match="Timed out waiting for the REQ-11 source to sync"):
            source.settle()
        assert (source.second, source.notes) == (seconds, [])


# The sentences are the product's own: each was produced by driving
# ``knowledge_sync_service.run_sync`` through that failure
# (``backend/tests/regression/test_knowledge_sync_retry_is_visible_to_a_journey.py``
# keeps the product and this list in step).
@pytest.mark.parametrize(("sync_error", "word"), [
    ("Task queue unavailable", "queue"),
    ("sync did not finish within 45 minutes and the worker is no longer running it", "reaped"),
    ("Jira is not configured: no domain (Settings -> Integrations)", "configuration"),
    ("Failed to fetch Jira issue QA-7: target DNS resolution failed (gaierror)", "fetch_name_resolution"),
    ("Failed to fetch Jira issue QA-7: target resolves to a blocked address (127.0.0.1)", "fetch_egress_policy"),
    ("Failed to fetch Jira issue QA-7: connected peer did not match approved DNS answers (10.0.0.9)", "fetch_egress_policy"),
    ("Failed to fetch Jira issue QA-7: [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed", "fetch_tls"),
    ("Failed to fetch Jira issue QA-7: All connection attempts failed", "fetch_connection_not_opened"),
    ("Failed to fetch Jira issue QA-7: [Errno 111] Connection refused", "fetch_connection_not_opened"),
    ("Failed to fetch Jira issue QA-7: Server disconnected without sending a response.", "fetch_connection_closed"),
    ("Failed to fetch Jira issue QA-7: Connection error", "fetch_connection"),
    ("Failed to fetch Jira issue QA-7: something nobody listed", "fetch_other"),
    ("Timeout fetching Jira issue QA-7", "fetch_timeout"),
    ("Jira API error: HTTP 503", "fetch_http_status"),
    ("Jira authentication failed — check credentials", "fetch_refused"),
    ("Access denied to issue QA-7", "fetch_refused"),
    ("Jira issue QA-7 not found", "fetch_refused"),
    ("[Errno -3] Temporary failure in name resolution", "name_resolution"),
    ("QueuePool limit of size 1 overflow 1 reached, connection timed out, timeout 30.00", "database"),
    ("Could not connect to the endpoint URL of the bucket", "storage"),
    ("Collection knowledge_chunks does not exist", "index"),
    ("ollama embed request refused", "embedding"),
    ("The read operation timed out", "timeout"),
    ("Error 111 connecting to redis:6379. Connection refused.", "redis"),
    ("All connection attempts failed", "connection_not_opened"),
    ("[Errno 111] Connection refused", "connection_not_opened"),
    ("[Errno 101] Network is unreachable", "connection_not_opened"),
    ("Server disconnected without sending a response.", "connection_closed"),
    ("Connection reset by peer", "connection_closed"),
    ("[Errno 32] Broken pipe", "connection_closed"),
    ("Connection error.", "connection"),
    ("", "unclassified"),
    (None, "unclassified"),
    ("release-fixture said something new", "unclassified"),
])
def test_a_sync_error_is_named_by_one_listed_word(sync_error, word):
    assert category(sync_error) == word
    assert word in CATEGORIES


def test_the_report_shows_the_category_and_never_the_error_text():
    passed = [(PROPERTY + "retried", "fetch_name_resolution"), (PROPERTY + "retried", "fetch_name_resolution")]
    assert client_evidence("test_generated_drafts_are_disposed_reviewed_and_activated", None, passed) == (
        "clients.xml · test_generated_drafts_are_disposed_reviewed_and_activated"
        " · source sync retried after fetch_name_resolution x2"
    )
    failure = ET.Element("failure")
    failure.text = (
        "e2e-runner/live/test_grounded_draft_review.py:112: in test_generated_drafts_are_disposed_reviewed_and_activated\n"
        "e2e-runner/source_sync.py:140: in settle\n"
        "E   AssertionError: the REQ-13 source did not sync: still failed 45 seconds after it first failed"
        " (fetch_http_status): Jira API error: HTTP 503 from https://release-fixture:8443/rest/api/3/issue/QA-7"
    )
    failed = [(PROPERTY + "retried", "timeout"), (PROPERTY + "failed", "fetch_http_status")]
    assert client_evidence("test_generated_drafts_are_disposed_reviewed_and_activated", failure, failed) == (
        "clients.xml · test_generated_drafts_are_disposed_reviewed_and_activated"
        " · e2e-runner/live/test_grounded_draft_review.py:112"
        " · source sync retried after timeout · source sync failed: fetch_http_status"
    )


def test_a_recorded_value_outside_the_list_is_never_printed():
    leaked = "Jira API error at https://release-fixture:8443 for release-bot@example.test"
    shown = sync_evidence([(PROPERTY + "failed", leaked), (PROPERTY + "failed", None), ("other", "queue")])
    assert shown == " · source sync failed: unclassified x2"
    assert sync_evidence([("unrelated", "queue"), (PROPERTY + "skipped", "queue")]) == ""
    assert all(re.fullmatch(r"[a-z_]+", word) for word in (*CATEGORIES, *KINDS))


def test_every_journey_that_starts_a_sync_waits_through_the_retry():
    """No journey decides for itself that ``failed`` ends the wait."""
    started = [path for path in sorted(LIVE.glob("test_*.py")) if '/sync")' in path.read_text(encoding="utf-8")]
    assert {path.name for path in started} >= {"test_grounded_draft_inflight.py", "test_grounded_draft_review.py"}
    for path in started:
        text = path.read_text(encoding="utf-8")
        assert "source_synced(" in text, f"{path.name} starts a sync and does not wait with source_synced"
        assert '"sync_status"' not in text, f"{path.name} reads sync_status itself"
