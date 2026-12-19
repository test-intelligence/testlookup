"""A journey waits through the worker's retries, and takes ``failed`` as final.

Release journey TL-TCM-004 failed once on the hosted disposable stack because
one of its five knowledge sources read ``failed`` while the worker's retry of it
was queued. A source now reads ``syncing`` until its last retry, with the reason
of the failed attempt in ``sync_error``.
"""

import base64
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET

import pytest
from starlette.testclient import TestClient

from run import client_evidence, sync_evidence
from source_sync import (
    CATEGORIES, ISSUE_PATH, KINDS, PROPERTY, RETRY_DELAYS, category, issue_reads, refuse_once, settle,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend/tests/fakes"))
import fake_integrations  # noqa: E402 - the private Jira fixture the disposable stack runs

LIVE = Path(__file__).resolve().parent / "live"
#: The one journey whose subject is the sync states themselves (TL-TCM-005).
SYNC_STATE_JOURNEY = "test_grounded_source_retry.py"


NAME_SERVICE = "Failed to fetch Jira issue QA-7: target DNS resolution failed (gaierror)"
TIMEOUT = "Timeout fetching Jira issue QA-7"


class Reads:
    """A source read once a second: each entry is ``(sync_status, sync_error)`` for that second."""

    def __init__(self, reads):
        self.reads, self.second, self.notes = list(reads), 0, []

    def clock(self):
        return self.second

    def sleep(self, seconds):
        self.second += seconds

    def read(self):
        status, error = self.reads[min(self.second, len(self.reads) - 1)]
        return {"sync_status": status, "sync_error": error}

    def settle(self):
        return settle(
            self.read, "the REQ-11 source", note=lambda kind, word: self.notes.append((kind, word)),
            clock=self.clock, sleep=self.sleep,
        )


RUNNING, SYNCED = ("syncing", None), ("synced", None)


def test_a_source_the_worker_retries_is_synced_and_recorded_as_retried():
    source = Reads([RUNNING] * 2 + [("syncing", NAME_SERVICE)] * RETRY_DELAYS[0] + [RUNNING] * 2 + [SYNCED])
    assert source.settle()["sync_status"] == "synced"
    assert source.notes == [("retried", "fetch_name_resolution")]
    assert source.second == 2 + RETRY_DELAYS[0] + 2


def test_a_source_that_synced_first_time_records_nothing():
    source = Reads([("pending", None), RUNNING, SYNCED])
    assert source.settle()["sync_status"] == "synced"
    assert source.notes == []


def test_a_journey_waits_through_all_five_retries():
    reads = [RUNNING] * 60
    for delay in RETRY_DELAYS:
        reads += [("syncing", TIMEOUT)] * delay + [RUNNING] * 15
    source = Reads(reads + [SYNCED])
    assert source.settle()["sync_status"] == "synced"
    assert source.notes == [("retried", "fetch_timeout")]
    assert source.second == len(reads) == 60 + sum(RETRY_DELAYS) + 5 * 15


def test_a_failed_source_ends_the_wait_at_once():
    source = Reads([RUNNING, ("failed", "Jira authentication failed - check credentials")])
    with pytest.raises(AssertionError, match=r"the REQ-11 source did not sync \(fetch_refused\)") as failure:
        source.settle()
    assert source.notes == [("failed", "fetch_refused")]
    assert source.second == 1
    # The text is in the failure for the private diagnostics; the report never reads it.
    assert "check credentials" in str(failure.value)


def test_a_source_that_fails_after_its_retries_reports_the_last_failure():
    source = Reads([("syncing", NAME_SERVICE)] * 30 + [RUNNING] + [("failed", TIMEOUT)])
    with pytest.raises(AssertionError, match="did not sync"):
        source.settle()
    assert source.notes == [("failed", "fetch_timeout")]


def test_a_source_that_never_leaves_syncing_times_out():
    for reads, seconds in (([RUNNING], 90), ([("syncing", TIMEOUT)], 180 + sum(RETRY_DELAYS))):
        source = Reads(reads)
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
        "E   AssertionError: the REQ-13 source did not sync (fetch_http_status): Jira API error: HTTP 503 from https://release-fixture:8443/rest/api/3/issue/QA-7"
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


def test_every_journey_that_starts_a_sync_waits_through_the_retries():
    """No journey decides for itself when a sync is over."""
    started = [path for path in sorted(LIVE.glob("test_*.py")) if '/sync")' in path.read_text(encoding="utf-8")]
    assert {path.name for path in started} >= {
        "test_grounded_draft_inflight.py", "test_grounded_draft_review.py", SYNC_STATE_JOURNEY,
    }
    for path in started:
        text = path.read_text(encoding="utf-8")
        if path.name == SYNC_STATE_JOURNEY:
            # It checks what a source reads between a failed attempt and its
            # retry, so it reads the status. It still ends on the shared wait.
            assert text.count("settle(") == 2, f"{path.name} does not end its syncs on the shared wait"
            continue
        assert "source_synced(" in text, f"{path.name} starts a sync and does not wait with source_synced"
        assert '"sync_status"' not in text, f"{path.name} reads sync_status itself"


def test_the_fixture_refuses_one_read_of_one_issue_and_counts_every_read():
    """What TL-TCM-005 asks of the private Jira fixture, checked against the fixture itself."""
    application = fake_integrations.create_app()
    account = application.state.fake
    basic = {
        "Authorization": "Basic "
        + base64.b64encode(f"{account.jira_email}:{account.jira_token}".encode()).decode()
    }
    with TestClient(application) as fixture:
        keys = []
        for number in range(10):
            created = fixture.post("/rest/api/3/issue", headers=basic, json={"fields": {
                "project": {"key": "QA"}, "issuetype": {"name": "Story"}, "summary": f"Rule {number}",
            }})
            assert created.status_code == 201
            keys.append(created.json()["key"])
        refused, neighbour, absent = keys[0], keys[9], "QA-987654321"
        # The neighbour's key starts with the refused one: the fault must not reach it.
        assert neighbour.startswith(refused) and neighbour != refused
        assert fixture.post("/_fake/faults", json=refuse_once(refused, 503)).status_code == 200

        def read(key):
            return fixture.get(ISSUE_PATH + key, headers=basic, params={"fields": "summary"}).status_code

        assert [read(neighbour), read(refused), read(refused), read(refused)] == [200, 503, 200, 200]
        assert read(absent) == 404
        # A request to an issue's path that is not a read is not counted as one.
        fixture.put(ISSUE_PATH + keys[1], headers=basic, json={})
        ledger = fixture.get("/_fake/requests").json()
        assert [issue_reads(ledger, key) for key in (refused, neighbour, absent, keys[1])] == [3, 1, 1, 0]
