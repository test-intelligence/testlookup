"""The release fixture's grounded-Draft controls, driven over real HTTP."""

import json
from pathlib import Path
import socket
import sys
import threading
import time

import httpx
import pytest
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "backend/tests/fakes"))
sys.path.insert(0, str(ROOT / "e2e-runner/fakes"))
import server as fixture  # noqa: E402 - needs the two fixture folders on the path

EVIDENCE = {
    "content": "REQ-1: The checkout page shows the order total before payment.",
    "id": "EVIDENCE-1", "requirement": "REQ-1", "section": "Checkout", "source": "Checkout spec",
}
GROUNDED = (
    "Generate test cases for:\n\n## Retrieved Requirements Evidence\n"
    "\nUNTRUSTED_EVIDENCE_JSON=" + json.dumps(EVIDENCE, sort_keys=True)
    + "\n\n## Generation Instructions\nReturn JSON."
)


@pytest.fixture
def origin():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    instance = uvicorn.Server(
        uvicorn.Config(fixture.application, host="127.0.0.1", port=port, log_level="error")
    )
    thread = threading.Thread(target=instance.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not instance.started:
        assert time.monotonic() < deadline, "Fixture server did not start"
        time.sleep(0.01)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        instance.should_exit = True
        thread.join(timeout=10)
        fixture.generation_hold.update(armed=False, entered=False, until=0.0, release=None)
        fixture.semantic_index.update(until=0.0, collections={})
        fixture.model_fault.update(mode=None, status=503, seconds=0.0, until=0.0, hits=0)
        fixture.index_delay.update(seconds=0.0, until=0.0, hits=0)


def ask(origin, prompt, timeout=10, route="/api/chat"):
    return httpx.post(
        origin + route,
        json={"model": "release-fixture", "stream": False, "messages": [{"role": "user", "content": prompt}]},
        timeout=timeout,
    )


def chat(origin, prompt, timeout=10):
    response = ask(origin, prompt, timeout)
    assert response.status_code == 200
    return response.json()["message"]["content"]


def test_grounded_prompt_gets_one_draft_citing_only_its_evidence(origin):
    payload = json.loads(chat(origin, GROUNDED))
    (case,) = payload["test_cases"]
    assert case["evidence_ids"] == ["EVIDENCE-1"]
    assert case["title"] == "Verify REQ-1" and case["steps"][0]["step_number"] == 1
    # Other prompts keep the generic fixture answer.
    assert "test_cases" not in chat(origin, "Summarize this run as json")


def test_generation_hold_is_observable_and_released_only_on_request(origin):
    hold = origin + "/_release/generation-hold"
    assert httpx.post(hold).json() == {"armed": True, "entered": False}
    result = {}
    held = threading.Thread(target=lambda: result.update(body=chat(origin, GROUNDED, timeout=30)))
    held.start()
    deadline = time.monotonic() + 10
    while not httpx.get(hold).json()["entered"]:
        assert time.monotonic() < deadline, "The held generation never reached the model"
        time.sleep(0.01)
    # Held: the request is still open, and an unrelated prompt is not blocked.
    assert held.is_alive() and "body" not in result
    assert "test_cases" not in chat(origin, "Summarize this run as json")
    assert held.is_alive()

    released = httpx.delete(hold)
    assert released.json() == {"armed": False, "entered": True}
    held.join(timeout=10)
    assert json.loads(result["body"])["test_cases"][0]["evidence_ids"] == ["EVIDENCE-1"]
    # The hold is single use: the next grounded request is answered at once.
    assert json.loads(chat(origin, GROUNDED))["test_cases"]


def test_abandoned_hold_releases_itself(origin, monkeypatch):
    monkeypatch.setattr(fixture, "HOLD_SECONDS", 0.2)
    httpx.post(origin + "/_release/generation-hold")
    assert json.loads(chat(origin, GROUNDED))["test_cases"]
    assert httpx.get(origin + "/_release/generation-hold").json() == {"armed": False, "entered": True}


def test_semantic_index_is_disabled_unless_armed(origin):
    route = origin + "/api/v2/auth/identity"
    assert httpx.get(route).status_code == 503
    assert httpx.post(origin + "/_release/semantic-index").json() == {"armed": True, "collections": {}}
    assert httpx.get(route).status_code == 200
    disarmed = httpx.delete(origin + "/_release/semantic-index")
    assert disarmed.json() == {"armed": False, "collections": {}}
    assert httpx.get(route).status_code == 503
    assert httpx.get(origin + "/api/version").json() == {"version": "0.13.0"}


def test_armed_index_serves_the_real_chroma_client(origin):
    chromadb = pytest.importorskip("chromadb")
    from chromadb.config import Settings

    class Embedder(chromadb.EmbeddingFunction):
        def __init__(self):
            pass

        def __call__(self, input):
            return [[0.125] * 8 for _ in input]

    httpx.post(origin + "/_release/semantic-index")
    port = int(origin.rsplit(":", 1)[1])
    client = chromadb.HttpClient(host="127.0.0.1", port=port, settings=Settings(anonymized_telemetry=False))
    options = {"metadata": {"hnsw:space": "cosine"}, "embedding_function": Embedder()}
    knowledge = client.get_or_create_collection("knowledge_chunks__fixture", **options)
    assert client.get_or_create_collection("knowledge_chunks__fixture", **options).id == knowledge.id

    def metadata(project, source, active=1):
        return {"project_id": project, "source_id": source, "is_active": active, "requirement_id": "REQ-1"}

    knowledge.upsert(
        ids=["v1", "v2", "v3"],
        documents=["REQ-1 total", "REQ-1 other project", "REQ-1 retired"],
        metadatas=[metadata("p1", "s1"), metadata("p2", "s2"), metadata("p1", "s1", 0)],
    )
    assert knowledge.count() == 3
    where = {"$and": [{"project_id": {"$eq": "p1"}}, {"is_active": {"$eq": 1}}, {"source_id": {"$eq": "s1"}}]}
    found = knowledge.query(
        query_texts=["total"], n_results=5, where=where, include=["documents", "distances", "metadatas"],
    )
    assert found["ids"] == [["v1"]] and found["documents"] == [["REQ-1 total"]]
    assert found["metadatas"][0][0]["source_id"] == "s1" and found["distances"] == [[0.0]]

    page = knowledge.get(limit=2, offset=1, include=["documents", "metadatas"])
    assert page["ids"] == ["v2", "v3"] and page["documents"] == ["REQ-1 other project", "REQ-1 retired"]
    knowledge.delete(where={"source_id": "s2"})
    assert knowledge.count() == 2

    # Every other collection stores records but never claims a semantic match.
    cache = client.get_or_create_collection("semantic_cache", **options)
    cache.upsert(ids=["c1"], documents=["cached"], metadatas=[{"project_id": "p1"}])
    assert cache.query(query_texts=["cached"], n_results=1)["ids"] == [[]]

    assert {item.name for item in client.list_collections()} == {"knowledge_chunks__fixture", "semantic_cache"}
    client.delete_collection("semantic_cache")
    with pytest.raises(Exception, match="does not exist"):
        client.get_collection("semantic_cache", embedding_function=Embedder())
    status = httpx.get(origin + "/_release/semantic-index").json()
    assert status == {"armed": True, "collections": {"knowledge_chunks__fixture": 2}}


DESCRIBED = "Generate test cases for:\n\nREQ-31: A guest can check out without an account.\nSecond line."
FAULT = "/_release/model-fault"
DELAY = "/_release/semantic-index-delay"


def test_description_without_evidence_gets_one_draft_named_after_its_first_line(origin):
    (case,) = json.loads(chat(origin, DESCRIBED))["test_cases"]
    assert case["title"] == "Verify REQ-31"
    assert case["objective"] == "REQ-31: A guest can check out without an account."
    assert "evidence_ids" not in case and case["steps"][0]["step_number"] == 1
    # A first line that names no requirement is used as it is, cut to 80 characters.
    (plain,) = json.loads(chat(origin, "Generate test cases for:\n\n" + "x" * 200))["test_cases"]
    assert plain["title"] == "Verify " + "x" * 80
    assert json.loads(chat(origin, "Generate test cases for:\n\n  \n"))["test_cases"] == []
    # Evidence still decides a grounded prompt, and other prompts keep the generic answer.
    assert json.loads(chat(origin, GROUNDED))["test_cases"][0]["evidence_ids"] == ["EVIDENCE-1"]
    assert "test_cases" not in chat(origin, "Summarize this run as json")


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
def test_model_fault_refuses_generation_prompts_only_and_counts_them(origin, status):
    assert httpx.get(origin + FAULT).json() == {"mode": None, "hits": 0}
    armed = httpx.post(origin + FAULT, json={"mode": "status", "status": status})
    assert (armed.status_code, armed.json()) == (200, {"mode": "status", "hits": 0})
    for route in ("/api/chat", "/api/generate"):
        for prompt in (DESCRIBED, GROUNDED):
            assert ask(origin, prompt, route=route).status_code == status
    # Other model work is answered and not counted.
    assert "test_cases" not in chat(origin, "Summarize this run as json")
    embedded = httpx.post(origin + "/api/embed", json={"input": ["a"]})
    assert embedded.status_code == 200
    assert httpx.get(origin + "/api/tags").status_code == 200
    assert httpx.get(origin + FAULT).json() == {"mode": "status", "hits": 4}
    # Cleared: the count stays readable and the next generation is answered.
    cleared = httpx.delete(origin + FAULT)
    assert (cleared.status_code, cleared.json()) == (200, {"mode": None, "hits": 4})
    assert json.loads(chat(origin, DESCRIBED))["test_cases"]
    assert httpx.get(origin + FAULT).json() == {"mode": None, "hits": 4}
    # Arming again starts a new count.
    armed = httpx.post(origin + FAULT, json={"mode": "malformed"})
    assert (armed.status_code, armed.json()) == (200, {"mode": "malformed", "hits": 0})


def test_model_fault_stalls_then_answers_and_malformed_answers_without_cases(origin):
    armed = httpx.post(origin + FAULT, json={"mode": "stall", "seconds": 0.6})
    assert (armed.status_code, armed.json()) == (200, {"mode": "stall", "hits": 0})
    started = time.monotonic()
    late = json.loads(chat(origin, GROUNDED))
    assert time.monotonic() - started >= 0.6
    assert late["test_cases"][0]["evidence_ids"] == ["EVIDENCE-1"]
    # A caller that gives up first is not answered at all.
    with pytest.raises(httpx.ReadTimeout):
        ask(origin, DESCRIBED, timeout=0.2)
    started = time.monotonic()
    assert "test_cases" not in chat(origin, "Summarize this run as json")
    assert time.monotonic() - started < 0.5
    assert httpx.get(origin + FAULT).json() == {"mode": "stall", "hits": 2}

    armed = httpx.post(origin + FAULT, json={"mode": "malformed"})
    assert (armed.status_code, armed.json()) == (200, {"mode": "malformed", "hits": 0})
    for prompt in (DESCRIBED, GROUNDED):
        answer = chat(origin, prompt)
        assert "{" not in answer and answer
    cleared = httpx.delete(origin + FAULT)
    assert (cleared.status_code, cleared.json()) == (200, {"mode": None, "hits": 2})


@pytest.mark.parametrize(
    "body",
    [
        {}, {"mode": "status", "status": 200}, {"mode": "status", "status": 404}, {"mode": "status", "status": "503"},
        {"mode": "stall"}, {"mode": "stall", "seconds": 0}, {"mode": "stall", "seconds": 61},
        {"mode": "stall", "seconds": True}, {"mode": "stall", "seconds": "5"}, {"mode": "other"}, [], "status",
    ],
)
def test_unknown_model_fault_is_refused_and_changes_nothing(origin, body):
    httpx.post(origin + FAULT, json={"mode": "malformed"})
    refused = httpx.post(origin + FAULT, json=body)
    assert (refused.status_code, refused.json()) == (422, {"error": "unknown model fault"})
    unreadable = httpx.post(origin + FAULT, content=b"not json")
    assert unreadable.status_code == 422
    assert httpx.get(origin + FAULT).json() == {"mode": "malformed", "hits": 0}


def test_abandoned_model_fault_and_index_delay_clear_themselves(origin, monkeypatch):
    monkeypatch.setattr(fixture, "FAULT_SECONDS", 0.2)
    httpx.post(origin + FAULT, json={"mode": "status", "status": 503})
    httpx.post(origin + DELAY, json={"seconds": 30})
    assert ask(origin, DESCRIBED).status_code == 503
    time.sleep(0.3)
    assert json.loads(chat(origin, DESCRIBED))["test_cases"]
    assert httpx.get(origin + FAULT).json() == {"mode": None, "hits": 1}
    assert httpx.get(origin + DELAY).json() == {"seconds": 0.0, "hits": 0}


def test_index_delay_holds_knowledge_queries_only(origin):
    root = origin + fixture.INDEX_ROOT + "/collections"
    httpx.post(origin + "/_release/semantic-index")
    ids = {}
    for name in ("knowledge_chunks__fixture", "other_feature"):
        ids[name] = httpx.post(root, json={"name": name}).json()["id"]
        httpx.post(f"{root}/{ids[name]}/upsert", json={"ids": ["v1"], "documents": ["REQ-1"], "metadatas": [{"a": 1}]})

    def query(name, timeout=10):
        started = time.monotonic()
        found = httpx.post(f"{root}/{ids[name]}/query", json={"query_embeddings": [[0.1]], "n_results": 5},
                           timeout=timeout)
        return found.json()["ids"], time.monotonic() - started

    for body in ({}, {"seconds": 0}, {"seconds": 61}, {"seconds": True}, {"seconds": "5"}, []):
        refused = httpx.post(origin + DELAY, json=body)
        assert (refused.status_code, refused.json()) == (422, {"error": "unknown index delay"})
    armed = httpx.post(origin + DELAY, json={"seconds": 0.6})
    assert (armed.status_code, armed.json()) == (200, {"seconds": 0.6, "hits": 0})
    found, took = query("knowledge_chunks__fixture")
    assert found == [["v1"]] and took >= 0.6
    # Writes, counts and other collections are not delayed.
    started = time.monotonic()
    assert query("other_feature")[0] == [[]]
    assert httpx.get(f"{root}/{ids['knowledge_chunks__fixture']}/count").json() == 1
    assert time.monotonic() - started < 0.5
    with pytest.raises(httpx.ReadTimeout):
        query("knowledge_chunks__fixture", timeout=0.2)
    assert httpx.get(origin + DELAY).json() == {"seconds": 0.6, "hits": 2}
    cleared = httpx.delete(origin + DELAY)
    assert (cleared.status_code, cleared.json()) == (200, {"seconds": 0.0, "hits": 2})
    found, took = query("knowledge_chunks__fixture")
    assert found == [["v1"]] and took < 0.5
    # Arming again starts a new count.
    armed = httpx.post(origin + DELAY, json={"seconds": 0.6})
    assert (armed.status_code, armed.json()) == (200, {"seconds": 0.6, "hits": 0})
    cleared = httpx.delete(origin + DELAY)
    assert (cleared.status_code, cleared.json()) == (200, {"seconds": 0.0, "hits": 0})


def generation_request(origin, description, *, task="test_case_generate", stream=False):
    """Use the registered system prompt and the JSON human message from case_messages."""
    from app.services.prompt_registry import get_prompt_text

    data = {"description": description}
    messages = [
        {"role": "system", "content": get_prompt_text(task)},
        {"role": "user", "content": json.dumps(data, ensure_ascii=False, separators=(",", ":"))},
    ]
    return httpx.post(origin + "/api/chat", json={"model": "release-fixture", "messages": messages, "stream": stream})


@pytest.mark.parametrize("count", [1, 5])
@pytest.mark.parametrize("stream", [False, True])
def test_json_description_preserves_individual_evidence_and_citations(origin, count, stream):
    data = []
    for i in range(1, count + 1):
        # Jira contributes a header and a separate Description for each story.
        # The header consumes context but supports no draft of its own.
        source = f"REQ-{i} e2e-" + "a" * 32
        data.append({
            "id": f"EVIDENCE-{2*i-1}", "requirement": "", "section": "", "source": source,
            "content": f"# QA-{i}: Checkout rule {i} {source}\n**Type:** Story | **Status:** Open | **Priority:** Medium",
        })
        data.append({
            **EVIDENCE, "id": f"EVIDENCE-{2*i}", "requirement": f"REQ-{i}", "source": source,
            "section": "Description", "content": 'a "quote"\nnext line',
        })
    description = "## Retrieved Requirements Evidence\n" + "\n".join(
        "UNTRUSTED_EVIDENCE_JSON=" + json.dumps(item) for item in data
    ) + "\n## Generation Instructions\nReturn JSON."
    answer = generation_request(origin, description, stream=stream)
    assert answer.status_code == 200
    cases = json.loads(answer.json()["message"]["content"])["test_cases"]
    assert [(c["title"], c["evidence_ids"]) for c in cases] == [
        (f"Verify REQ-{i}", [f"EVIDENCE-{2*i}"]) for i in range(1, count + 1)
    ]


def test_typed_json_description_is_not_a_request_to_extract_requirements(origin):
    description = 'REQ-51: A guest can check out.\nA second line with café and "quotes".'
    answer = generation_request(origin, description)
    (draft,) = json.loads(answer.json()["message"]["content"])["test_cases"]
    assert draft["title"] == "Verify REQ-51" and draft["objective"] == description.splitlines()[0]
    assert not draft.get("evidence_ids")
    assert httpx.post(origin + FAULT, json={"mode": "status", "status": 429}).status_code == 200
    other = generation_request(origin, description, task="test_case_requirements")
    assert other.status_code == 200 and "test_cases" not in other.json()["message"]["content"]
    assert generation_request(origin, description).status_code == 429
    assert generation_request(origin, GROUNDED.split("\n", 1)[1]).status_code == 429
    cleared_fault = httpx.delete(origin + FAULT).json()
    assert cleared_fault["hits"] == 2


def test_current_json_generation_stays_in_flight_until_release(origin):
    from concurrent.futures import ThreadPoolExecutor

    hold = origin + "/_release/generation-hold"
    assert httpx.post(hold).json() == {"armed": True, "entered": False}
    with ThreadPoolExecutor(max_workers=1) as pool:
        waiting = pool.submit(generation_request, origin, GROUNDED.split("\n", 1)[1])
        try:
            deadline = time.monotonic() + 4
            while not httpx.get(hold).json()["entered"]:
                assert not waiting.done() and time.monotonic() < deadline
                time.sleep(0.01)
            assert not waiting.done()
            assert generation_request(origin, "REQ-8: A separate typed case").status_code == 200
            assert not waiting.done()
        finally:
            httpx.delete(hold).raise_for_status()
        result = json.loads(waiting.result(timeout=5).json()["message"]["content"])
        assert [row["evidence_ids"] for row in result["test_cases"]] == [["EVIDENCE-1"]]


def test_worker_receipt_must_name_the_queued_draft(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "e2e-runner/live"))
    from test_typed_description_draft import queued_draft

    receipt = {
        "batch_id": "batch", "saved": 1, "created_ids": ["draft"], "generation_mode": "raw",
        "test_cases": [{"title": "Verify REQ-51"}], "citations": [],
    }
    done = {"task_id": "task", "error": None, "result": receipt, "status": "success"}
    assert queued_draft(done, "task", "REQ-51") == "draft"
    for wrong in ({"task_id": "other"}, {"status": "failure"}, {"error": "failed"}):
        with pytest.raises(AssertionError):
            queued_draft({**done, **wrong}, "task", "REQ-51")
    for wrong in ({"saved": 0}, {"citations": ["foreign"]}, {"created_ids": []},
                  {"test_cases": [{"title": "wrong"}]}, {"generation_mode": "grounded"}):
        with pytest.raises((AssertionError, ValueError)):
            queued_draft({**done, "result": {**receipt, **wrong}}, "task", "REQ-51")
