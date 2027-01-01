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

from policy import evaluate
from run import all_reported_as_passing, client_evidence, client_results, sync_evidence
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
    ("Jira is not configured: no domain (Admin → Integrations → Integrations)", "configuration"),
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
    ("ChromaDB: [Errno 111] Connection refused", "index_connection_refused"),
    ("ChromaDB: [Errno 101] Network is unreachable", "index_unreachable"),
    ("ChromaDB: [Errno 113] No route to host", "index_unreachable"),
    ("ChromaDB: [Errno -3] Temporary failure in name resolution", "index_name_resolution"),
    ("ChromaDB: Server disconnected without sending a response.", "index_connection_closed"),
    ("ChromaDB: timed out", "index_timeout"),
    ("ChromaDB: Collection [knowledge_chunks] does not exist", "index"),
    ("Document storage: An error occurred (AccessDenied) when calling the PutObject operation", "storage"),
    ("Embedding model: Connection error. in upsert.", "embedding"),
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


JOURNEY = "test_generated_drafts_are_disposed_reviewed_and_activated"
RETRIED = [(PROPERTY + "retried", "fetch_http_status")]


def junit_file(tmp_path, *journeys):
    """pytest's junit file for some journeys: ``(function, child tag or None, message, properties)``."""
    suite = ET.Element("testsuite")
    for name, tag, message, properties in journeys:
        case = ET.SubElement(suite, "testcase", name=name)
        holder = ET.SubElement(case, "properties")
        for prop, value in properties:
            ET.SubElement(holder, "property", name=prop, value=value)
        if tag:
            ET.SubElement(case, tag, message=message).text = message
    path = tmp_path / "clients.xml"
    ET.ElementTree(suite).write(path)
    return path


@pytest.mark.parametrize(("tag", "message", "properties", "status"), [
    (None, "", [], "PASSED"),
    # It passed, and a sync on the way needed the worker's retry. Until the
    # owner's decision this was PASSED with a note.
    (None, "", RETRIED, "FLAKY"),
    (None, "", RETRIED * 2, "FLAKY"),
    # Only the retried note does that: another recorded value leaves a pass a pass.
    (None, "", [("some-other-note", "fetch_http_status")], "PASSED"),
    (None, "", [("retried", "fetch_http_status")], "PASSED"),
    # Nor does a source a passing journey let fail: that is not a retry.
    (None, "", [(PROPERTY + "failed", "fetch_refused")], "PASSED"),
    # A journey that did not pass keeps its own status, retry or not.
    ("failure", "assert 1 == 2", RETRIED, "FAILED"),
    ("failure", "BLOCKED: the stack is not ready", RETRIED, "BLOCKED"),
    ("error", "fixture failed", RETRIED, "BLOCKED"),
    ("skipped", "not on this target", RETRIED, "SKIPPED"),
])
def test_a_journey_that_passed_after_a_sync_retry_is_flaky(tmp_path, tag, message, properties, status):
    xml = junit_file(tmp_path, (JOURNEY, tag, message, properties))

    result = client_results(xml, {JOURNEY: "TL-TCM-004"})["TL-TCM-004"]

    assert result["status"] == status
    if properties[:1] == RETRIED:
        # The note that says why stays on the evidence line whatever the status.
        assert "source sync retried after fetch_http_status" in result["evidence"]


@pytest.mark.parametrize(("priority", "reason"), [
    ("P0", "1 required P0 cases lack a first-attempt pass."),
    ("P1", "A P1 case is unmeasured or lacks an approved, unexpired waiver."),
])
def test_a_case_that_needed_a_sync_retry_no_longer_counts_as_a_pass(tmp_path, priority, reason):
    other = "test_managed_case_lifecycle"

    def verdict(properties):
        xml = junit_file(tmp_path, (JOURNEY, None, "", properties), (other, None, "", []))
        results = client_results(xml, {JOURNEY: "A", other: "B"})
        cases = [
            {"id": "A", "priority": priority, **results["A"]},
            {"id": "B", "priority": "P1" if priority == "P0" else "P0", **results["B"]},
        ]
        return evaluate(cases, [], "regression")

    assert verdict([])[0] == "GO"
    assert verdict(RETRIED) == ("NO_GO", reason)


def test_a_result_for_an_unlisted_or_repeated_journey_is_refused(tmp_path):
    with pytest.raises(ValueError, match="Unexpected or duplicate"):
        client_results(junit_file(tmp_path, (JOURNEY, None, "", [])), {})
    twice = junit_file(tmp_path, (JOURNEY, None, "", []), (JOURNEY, None, "", []))
    with pytest.raises(ValueError, match="Unexpected or duplicate"):
        client_results(twice, {JOURNEY: "TL-TCM-004"})


def test_a_nonzero_pytest_exit_beside_a_flaky_case_is_still_unexplained():
    """pytest passed a FLAKY journey, so its exit code cannot be blamed on it."""
    cases = {"A": {"status": "PASSED"}, "B": {"status": "FLAKY"}, "C": {"status": "FAILED"}}
    assert all_reported_as_passing(cases, ["A", "B"]) is True
    assert all_reported_as_passing(cases, ["A", "B", "C"]) is False
    assert all_reported_as_passing({"A": {"status": "BLOCKED"}}, ["A"]) is False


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


def test_generation_evidence_correlates_http_without_exposing_private_fields(tmp_path):
    import httpx
    import json
    from generation_evidence import CASES, PROPERTY as GENERATION, record

    properties = []
    identifier = "efafe6e3-6fa1-424b-ad36-8ffb6374aaa3"
    private = "sensitive-canary"
    for path, code, data in (
        (CASES + "rag-generate", 503, {
            "detail": "Knowledge RAG feature is not enabled. Enable it from Admin → AI → AI configuration.",
        }),
        (CASES + "rag-generate", 503, {
            "detail": "Knowledge RAG feature is not enabled. Enable it from Settings > AI Configuration.",
        }),
        (CASES + "rag-generate", 503, {"detail": "Knowledge RAG feature is not enabled. " + private}),
        (CASES + "rag-generate", 503, {"detail": "provider returned no test cases"}),
        (CASES + "rag-generate", 200, {"test_cases": [private], "citations": [private], "created_ids": []}),
        (CASES + "ai-task/" + private, 200, {"status": "pending"}),
        (CASES + "ai-task/" + private, 200, {"status": "success", "result": {"created_ids": [private]}}),
        ("/api/v1/feature-flags/knowledge_rag/status", 200, {"enabled": False}),
        ("/api/v1/other", 500, {"detail": private}),
    ):
        method = "POST" if path.endswith("rag-generate") else "GET"
        request = httpx.Request(method, "http://fixture" + path, params={"query": private})
        response = httpx.Response(code, request=request, headers={"x-request-id": identifier, "other": private},
                                  json={**data, "extra": private})
        record(response, properties)
    assert private not in str(properties)
    properties.extend([
        (GENERATION, private), (GENERATION, json.dumps({"op": private, "http": 200, "state": "success"})),
        (GENERATION, json.dumps({"op": "typed", "http": 422, "state": "other", "extra": private,
                                 "request_id": private, "test_cases": private})),
    ])
    xml = junit_file(tmp_path, (JOURNEY, "failure", private, properties))
    row = client_results(xml, {JOURNEY: "TL-TCM-004"})["TL-TCM-004"]
    assert row["status"] == "FAILED" and private not in json.dumps(row)
    assert row["generation_events"] == [
        {"op": "grounded", "http": 503, "state": "paused", "request_id": identifier},
        {"op": "grounded", "http": 503, "state": "paused", "request_id": identifier},
        {"op": "grounded", "http": 503, "state": "other", "request_id": identifier},
        {"op": "grounded", "http": 503, "state": "empty", "request_id": identifier},
        {"op": "grounded", "http": 200, "state": "other", "request_id": identifier,
         "test_cases": 1, "citations": 1, "created_ids": 0},
        {"op": "worker", "http": 200, "state": "success", "request_id": identifier, "created_ids": 1},
        {"op": "flag", "http": 200, "state": "disabled", "request_id": identifier},
        {"op": "typed", "http": 422, "state": "other"},
    ]


def test_generation_request_can_match_a_later_access_log_line(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace
    import evidence

    identifier = "efafe6e3-6fa1-424b-ad36-8ffb6374aaa3"
    case = {"generation_events": [{"request_id": identifier}, {"op": "worker"}]}
    (tmp_path / "results.json").write_text(json.dumps({"start": "now", "cases": [case]}))
    captured = {}
    monkeypatch.setattr(evidence, "render", lambda directory, report: captured.update(report))
    lines = (
        f"worker-1 | {identifier} private\n"
        f'backend-1 | {{"request_id":"{identifier}","status_code":503,"detail":"private"}}\n'
    )
    evidence.attach_logs(tmp_path, lambda *args, **kwargs: SimpleNamespace(stdout=lines))
    assert captured["log_evidence"] == {
        "matched": {identifier: {"service": "backend-1", "request_id": identifier, "logged_status": 503}},
        "unmatched": [],
    }
