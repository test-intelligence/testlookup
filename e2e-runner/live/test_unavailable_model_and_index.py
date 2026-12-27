"""Generation refuses plainly when the model or the index cannot answer, and keeps what is stored."""

from pathlib import Path
import sys
import time
import uuid

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_typed_description_draft import DESCRIBE, queued_draft
from test_grounded_draft_inflight import CASES, call
from test_integrated_journeys import receiver, until  # noqa: F401 - receiver is a fixture
from test_uploaded_document_draft import GENERATE, RETRIEVE, SOURCES, add_requirement, documents_admitted, saved_counts

pytestmark = [pytest.mark.live, pytest.mark.ephemeral]

MODEL_FAULT = "/_release/model-fault"
INDEX_DELAY = "/_release/semantic-index-delay"
AI_SETTINGS = "settings/ai"
BATCHES = "test-management/batches"
REQUIREMENT = "REQ-61"
RULE = "An order is kept for ninety days after delivery."
QUESTION = "Verify the order retention requirements."
MODEL_UNAVAILABLE = "test case generation provider is unavailable"
MODEL_TIMED_OUT = "test case generation timed out"
NO_CASES = "provider returned no test cases"
INDEX_UNAVAILABLE = "Knowledge retrieval is temporarily unavailable"
INDEX_TIMED_OUT = "Knowledge retrieval timed out"
#: The smallest model timeout Settings > AI accepts, set for this journey only.
MODEL_BOUND = 5
#: How long the fixture holds an answer the product must give up on.
MODEL_STALL = 25
#: A slow answer inside the bound, which the product must wait for.
MODEL_SLOW = 2
#: A refusal that waited for no timeout is back well inside this.
PROMPT = 15
#: How long the log scan waits for the engine's log to hold the journey's last request.
LOG_WAIT = 180
#: ``KNOWLEDGE_RETRIEVAL_TIMEOUT_SECONDS`` as the product ships it.
INDEX_BOUND = 30
INDEX_STALL = 50


def model_fault(receiver, **fault):  # noqa: F811 - the fixture's value is passed in
    armed = receiver.post(MODEL_FAULT, json=fault)
    assert armed.status_code == 200, armed.status_code
    assert armed.json() == {"mode": fault["mode"], "hits": 0}


def model_hits(receiver):  # noqa: F811 - the fixture's value is passed in
    """Clear the model fault and say how many generation requests it answered."""
    cleared = receiver.delete(MODEL_FAULT)
    cleared.raise_for_status()
    assert cleared.json()["mode"] is None
    return cleared.json()["hits"]


def test_generation_refuses_plainly_and_keeps_stored_drafts_through_model_and_index_faults(
    project, role_client, receiver, source_synced,  # noqa: F811
):
    owner, project_id, name = project
    admin, _ = role_client("ADMIN")
    outsider, _ = role_client("QA_ENGINEER")
    request = {"project_id": project_id, "prompt_text": QUESTION}
    timeout_before = call(admin, "GET", AI_SETTINGS)["ai_timeout_seconds"]
    assert timeout_before > MODEL_STALL

    def generate(code=200, persist=False):
        started = time.monotonic()
        answer = call(owner, "POST", GENERATE, code, json={**request, "persist": persist}, timeout=120)
        return answer, time.monotonic() - started

    try:
        with documents_admitted(admin, receiver, [project_id], "Admit generations for the failure checks",
                                roles=["QA_LEAD"]):
            source_id = add_requirement(receiver, owner, project_id, f"{REQUIREMENT} {name}", f"{REQUIREMENT}: {RULE}")
            source_synced(lambda: call(owner, "GET", f"{SOURCES}/{source_id}"), "the retention requirement")
            request["source_ids"] = [source_id]

            # Before any fault: the same request saves one cited Draft.
            first, _ = generate(persist=True)
            (draft,) = first["created_ids"]
            assert [case["title"] for case in first["test_cases"]] == [f"Verify {REQUIREMENT}"]

            def stored(reader):
                """Everything this journey saved, as one person reads it."""
                return (
                    call(reader, "GET", f"{CASES}/{draft}"),
                    call(reader, "GET", f"{CASES}/{draft}/history"),
                    call(reader, "GET", f"{CASES}/{draft}/citations"),
                    call(reader, "GET", f"{BATCHES}/{first['batch_id']}"),
                    call(reader, "GET", f"{BATCHES}/{first['batch_id']}/coverage"),
                )

            kept = stored(owner)
            assert kept[0]["status"] == "draft" and [row["is_stale"] for row in kept[2]] == [False]
            counts = saved_counts(owner, project_id)
            assert counts[0] == 1

            def unchanged():
                """Nothing was saved, and a fresh sign-in reads what was stored. An outsider still reads nothing."""
                assert saved_counts(owner, project_id) == counts
                again, _ = role_client("QA_LEAD")
                assert stored(again) == kept
                call(outsider, "GET", f"{CASES}/{draft}", 403)
                call(outsider, "GET", f"{BATCHES}/{first['batch_id']}", 403)

            # The model refuses, is rate limited, or answers with no case list.
            # Each request reaches it once, is refused with its own reason, and saves nothing.
            # The product stops asking a model after five failures in a row. This
            # journey never makes more than two, so the stack's model stays in use.
            for fault, reason in (
                ({"mode": "status", "status": 503}, MODEL_UNAVAILABLE),
                ({"mode": "status", "status": 429}, MODEL_UNAVAILABLE),
                ({"mode": "malformed"}, NO_CASES),
            ):
                model_fault(receiver, **fault)
                refused, took = generate(503, persist=True)
                assert refused["detail"] == reason, fault
                assert took < PROMPT, (fault, took)
                assert model_hits(receiver) == 1, fault
                unchanged()

            # The model stalls. With the timeout an admin set, the request is
            # given up on at that bound, long before the model would answer.
            call(admin, "PUT", AI_SETTINGS, json={"ai_timeout_seconds": MODEL_BOUND})
            model_fault(receiver, mode="stall", seconds=MODEL_STALL)
            refused, took = generate(503, persist=True)
            assert refused["detail"] == MODEL_TIMED_OUT
            assert MODEL_BOUND <= took < MODEL_STALL, took
            assert model_hits(receiver) == 1
            unchanged()

            # A slow answer inside the bound is waited for, not refused.
            model_fault(receiver, mode="stall", seconds=MODEL_SLOW)
            slow, took = generate()
            assert [case["title"] for case in slow["test_cases"]] == [f"Verify {REQUIREMENT}"]
            assert slow["created_ids"] == [] and took >= MODEL_SLOW, took
            assert model_hits(receiver) == 1
            call(admin, "PUT", AI_SETTINGS, json={"ai_timeout_seconds": timeout_before})
            # A preview records its batch and saves no case.
            counts = (counts[0], counts[1] + 1)
            unchanged()

            # The index answers late. Retrieval is given up on at its own bound
            # and the model is never asked.
            delayed = receiver.post(INDEX_DELAY, json={"seconds": INDEX_STALL})
            assert delayed.status_code == 200, delayed.status_code
            model_fault(receiver, mode="status", status=503)
            refused, took = generate(503, persist=True)
            assert refused["detail"] == INDEX_TIMED_OUT
            assert INDEX_BOUND <= took < INDEX_STALL, took
            cleared = receiver.delete(INDEX_DELAY)
            cleared.raise_for_status()
            assert cleared.json()["hits"] >= 1
            assert model_hits(receiver) == 0
            unchanged()

            # With every fault cleared the same request is answered again.
            recovered, _ = generate()
            assert [case["title"] for case in recovered["test_cases"]] == [f"Verify {REQUIREMENT}"]
            counts = (counts[0], counts[1] + 1)
            unchanged()

            # The index is gone. The preview and the generation both say so at once.
            receiver.delete("/_release/semantic-index").raise_for_status()
            model_fault(receiver, mode="status", status=503)
            started = time.monotonic()
            preview = call(owner, "POST", RETRIEVE, 503, json={
                "project_id": project_id, "query_text": QUESTION, "source_ids": [source_id],
            })
            refused, _ = generate(503, persist=True)
            assert (preview["detail"], refused["detail"]) == (INDEX_UNAVAILABLE, INDEX_UNAVAILABLE)
            assert time.monotonic() - started < PROMPT
            assert model_hits(receiver) == 0
            unchanged()
    finally:
        receiver.delete(MODEL_FAULT)
        receiver.delete(INDEX_DELAY)
        call(admin, "PUT", AI_SETTINGS, json={"ai_timeout_seconds": timeout_before})


def letters():
    """A token of plain letters: nothing a redaction rule would take for a secret."""
    return "canary" + "".join(chr(97 + int(digit, 16)) for digit in uuid.uuid4().hex[:18])


def test_generation_logs_hold_no_pasted_text_prompt_or_evidence(project, role_client, receiver, source_synced):  # noqa: F811
    from worker_barrier import WorkerBarrier

    barrier = WorkerBarrier.from_environment()
    if barrier is None:
        pytest.fail("BLOCKED: the orchestrator's log scan is unavailable", pytrace=False)
    owner, project_id, name = project
    admin, _ = role_client("ADMIN")
    tester, tester_user = role_client("TESTER")
    call(owner, "POST", f"projects/{project_id}/members", 201, json={"user_id": tester_user["id"], "role": "TESTER"})
    pasted, queued_text, prompt, refused_prompt, evidence = (letters() for _ in range(5))
    assert len({pasted, queued_text, prompt, refused_prompt, evidence}) == 5

    # Pasted text, answered in the request and through the worker.
    described = {"project_id": project_id, "persist": True}
    made = call(tester, "POST", DESCRIBE, json={**described, "requirements": f"REQ-71: Orders show {pasted}."})
    assert len(made["created_ids"]) == 1
    queued = call(tester, "POST", DESCRIBE + "/async", json={
        **described, "requirements": f"REQ-72: Orders show {queued_text}.",
    })
    done = until(
        lambda: call(tester, "GET", f"{CASES}/ai-task/{queued['task_id']}"),
        lambda row: row["status"] != "pending", "the queued generation",
    )
    reported = queued_draft(done, queued["task_id"], "REQ-72")

    try:
        with documents_admitted(admin, receiver, [project_id], "Admit generations for the log check",
                                roles=["QA_LEAD"]):
            # Evidence and a prompt, in a generation that is saved and in one the model refuses.
            source_id = add_requirement(
                receiver, owner, project_id, f"REQ-73 {name}", f"REQ-73: An order shows {evidence} on its receipt.",
            )
            source_synced(lambda: call(owner, "GET", f"{SOURCES}/{source_id}"), "the receipt requirement")
            grounded = {"project_id": project_id, "source_ids": [source_id], "persist": True}
            saved = call(owner, "POST", GENERATE, json={**grounded, "prompt_text": f"Verify {prompt}."})
            assert len(saved["created_ids"]) == 1
            chunks = call(owner, "POST", RETRIEVE, json={
                "project_id": project_id, "query_text": "receipt", "source_ids": [source_id],
            })["chunks"]
            assert any(evidence in row["chunk_text"] for row in chunks)
            model_fault(receiver, mode="status", status=503)
            refusal = owner.post(GENERATE, json={**grounded, "prompt_text": f"Verify {refused_prompt}."})
            assert refusal.status_code == 503, refusal.status_code
            assert model_hits(receiver) == 1
    finally:
        receiver.delete(MODEL_FAULT)

    # The stored cases keep the text they came from. This is the journey's last
    # request to the product.
    listed = owner.get(CASES, params={"project_id": project_id})
    assert listed.status_code == 200, listed.status_code
    assert listed.json()["total"] == 3
    assert {row["id"] for row in listed.json()["items"]} == {
        made["created_ids"][0], reported, saved["created_ids"][0],
    }
    last_request = listed.headers.get("x-request-id")
    assert last_request, "The last request carried no request id"
    request_id = refusal.headers.get("x-request-id")
    assert request_id, "The refused request carried no request id"
    assert request_id != last_request

    # The orchestrator answers which services logged each token, by name only.
    # This stack runs the product's development profile, in which the database
    # driver echoes every statement and its values into the service log. That
    # echo is read apart from every other line.
    tokens = [pasted, queued_text, prompt, refused_prompt, evidence]
    # A line reaches the engine's log a moment after its service wrote it, so
    # the scan is repeated until it holds the last request's own line. It has
    # then read the backend's log past every request above.
    found = barrier.services_logging_after(last_request, [request_id, *tokens], lines="other", seconds=LOG_WAIT)
    if not found[last_request]:
        # The report names only the line that failed, so each way of missing
        # the last request fails on a line of its own.
        anywhere = barrier.services_logging([last_request, request_id], lines="all")
        assert not anywhere[last_request], "The last request is logged only in lines read as the statement echo"
        assert not anywhere[request_id], "The log holds the refused request and not the later one"
        raise AssertionError("The log scan found neither request's id in any line")
    # The refusal left its request id in a line of its own. One assertion a
    # token: the report names the line that failed.
    assert found[request_id], "The refused request left no line outside the statement echo"
    assert found[pasted] == [], "A service logged the pasted text"
    assert found[queued_text] == [], "A service logged the pasted text the worker answered"
    assert found[prompt] == [], "A service logged the prompt"
    assert found[refused_prompt] == [], "A service logged the refused prompt"
    assert found[evidence] == [], "A service logged the evidence"
    # The echo holds the text the backend stored, which shows that the scan
    # finds a token that is there. A production install writes no such echo.
    echoed = barrier.services_logging([pasted], lines="statement_echo")
    assert echoed[pasted], "The scan did not find the stored text in the statement echo"
