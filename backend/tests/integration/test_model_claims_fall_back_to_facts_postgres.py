"""AI-S06: a model's claim is a suggestion, and an outage leaves the facts (real PostgreSQL, a real model socket).

``POST /api/v1/analyze`` is the route a person uses to ask for an analysis of one failed test. This file
drives it through the product's own model client against a stand-in model that listens on a real socket,
in these states:

* the model answers with a category, a confidence of 97, a flaky flag and evidence it made up;
* the model refuses every request (503) with a marker in the body;
* nothing listens at the model's address;
* the model holds every request for longer than the timeout an administrator set;
* the provider policy refuses the address before anything is sent.

What it pins:

* a category only the model vouches for is stored for review and is not copied onto the test: the test
  reads as unclassified, the analysis asks for a person, and no reference the model wrote is kept;
* in every fault the caller gets 200 with the rules engine's answer, the answer and the stored row say it
  is a fallback from the model with a short reason code, and neither holds the model's error body, its
  address or a credential from its URL;
* the caller is answered while a stalled model still holds the request;
* a model that answers, but never in the form it was asked for, is not counted as an outage: its answer is
  not used, the analysis reads as not completed, and the parser's complaints about its text are not listed
  as tools that ran or as evidence;
* during each fault the stored analysis and the stored evidence panel of an earlier analysis read exactly
  as before, the reads send nothing to the model, and a person outside the project still reads neither.

Two things were wrong before this file. A rules answer given because the model refused was stored and
shown as the model's own (``mode_used: "llm"``, no fallback). And when the agent's time ran out on a
stalled, unreachable or policy-refused model, the caller got a canned "could not parse structured output"
analysis in place of the rules engine's. A third fault is pinned by the last test: a model that never
answered in the asked form was stored with the parser's six complaints as "evidence references", and a
confidence bonus for having several.

Nothing here replaces the model client, the triage agent, the confidence rules or the release-trust rules.
The world replaces only where the configuration is read from (which model address, which timeout, which
mode), because the stored configuration is one row for the whole installation and CI runs every
``*_postgres.py`` module in one database.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import socket
import sys
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

MODEL = "stand-in-triage"
MARKER = "MODELBODY7f3a91"          # only ever in a refusing model's response body
INVENTED = "INVENTEDREF5c20d4"      # only ever in a reference the model made up
USERINFO_MARK = "USERINFOMARK9be417"  # only ever in the userinfo of a refused model URL
ASSERTION = "AssertionError: expected total 100 but was 97"
REFUSED = "ConnectionRefusedError: [Errno 111] Connection refused (10.0.0.5:5432)"


def _env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        pytest.skip(f"{name} is not configured")
    return value


class Model:
    """A stand-in that speaks the Ollama chat API on a real socket. One instance, one behaviour."""

    def __init__(self, *, classifier=None, final=None, status=None, stall=0.0):
        self.classifier, self.final, self.status, self.stall = classifier, final, status, stall
        self.prompts: list[str] = []
        self.stalls_finished = 0
        self._released = threading.Event()
        model = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args):  # noqa: D401 - silence the default stderr log
                return

            def _send(self, status, body, kind="application/json"):
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", kind)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except OSError:
                    pass  # the caller gave up, which is what a stall is for

            def do_GET(self):
                if self.path == "/api/tags":
                    return self._send(200, {"models": [{"name": MODEL, "model": MODEL}]})
                if self.path == "/api/version":
                    return self._send(200, {"version": "0.13.0"})
                return self._send(404, {"error": "unknown route"})

            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                if self.path == "/api/show":
                    return self._send(200, {"model_info": {}, "capabilities": ["completion", "tools"]})
                if self.path != "/api/chat":
                    return self._send(404, {"error": "unknown route"})
                prompt = "\n".join(str(m.get("content", "")) for m in payload.get("messages", []))
                model.prompts.append(prompt)
                if model.status is not None:
                    return self._send(model.status, {"error": f"{MARKER} upstream refused the request"})
                if model.stall:
                    model._released.wait(model.stall)
                    model.stalls_finished += 1
                agent = "Investigate why test" in prompt
                content = model.final if agent else model.classifier
                if content is None:
                    content = "I cannot answer that."
                elif not isinstance(content, str):
                    content = json.dumps(content)
                if agent and isinstance(model.final, dict):
                    content = "Thought: I now know the final answer\nFinal Answer: " + content
                event = {
                    "model": payload.get("model", MODEL), "created_at": "2026-01-01T00:00:00Z",
                    "message": {"role": "assistant", "content": content},
                    "done": True, "done_reason": "stop", "prompt_eval_count": 12, "eval_count": 8,
                }
                if payload.get("stream", True):
                    return self._send(200, (json.dumps(event) + "\n").encode(), "application/x-ndjson")
                return self._send(200, event)

        class Server(ThreadingHTTPServer):
            daemon_threads = True

            def handle_error(self, request, client_address):  # a caller that hung up is expected here
                return

        self._server = Server(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def close(self):
        self._released.set()
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)


def _closed_address() -> str:
    """An address nothing listens at: a port the system just handed out and took back."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{probe.getsockname()[1]}"


@pytest.fixture
async def world(monkeypatch):
    pytest.importorskip("redis.asyncio")
    from httpx import ASGITransport, AsyncClient

    from app.core.security import create_access_token
    from app.db import mongo as app_mongo
    from app.db import postgres as app_postgres
    from app.db import redis_client as app_redis
    from app.db.postgres import get_db
    from app.main import app
    from app.models import postgres as m
    from app.services import ai_config_resolver, analysis_router

    await app_postgres.dispose_engine_for_loop()
    app_mongo.reset_mongo_client()
    # The app's pooled client belongs to the loop that first used it, so each test starts without one. And
    # every app module gets the real accessor: a module first imported while another test had swapped
    # ``get_redis`` for its own client keeps that client after the test that owned it has closed it. Left
    # so, the model registry failed on a dead connection and the classifier never reached the model.
    app_redis._client = app_redis._pool = None
    for name, module in list(sys.modules.items()):
        if name.startswith("app.") and getattr(module, "get_redis", app_redis.get_redis) is not app_redis.get_redis:
            monkeypatch.setattr(module, "get_redis", app_redis.get_redis)
    engine = create_async_engine(_env("TESTLOOKUP_POSTGRES_TEST_DSN"), pool_size=4, max_overflow=0)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def _get_db():
        async with sessions() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    tag, now = uuid.uuid4().hex[:10], datetime.now(timezone.utc)
    P = uuid.uuid4()
    people = {"lead": ("QA_LEAD", "QA_LEAD"), "engineer": ("QA_ENGINEER", "QA_ENGINEER"),
              "viewer": ("VIEWER", "VIEWER"), "outsider": ("QA_ENGINEER", None)}
    users = {name: uuid.uuid4() for name in people}
    run = uuid.uuid4()
    earlier = [uuid.uuid4() for _ in range(3)]
    tests = {name: uuid.uuid4() for name in (
        "claimed", "claimed_flaky", "agent_claimed", "refused", "unreachable", "stalled", "denied", "unreadable",
        "stored",
    )}
    config = {
        "provider": "ollama", "model": MODEL, "base_url": None, "temperature": 0.0, "max_tokens": 256,
        "offline_mode": True, "timeout_seconds": 30, "timeout_seconds_source": "ai_config",
    }
    models: list[Model] = []

    async def effective(*_args, **_kwargs):
        return dict(config)

    async def llm_mode(*_args, **_kwargs):
        return "llm", "this test asks for the model", None

    def serve(**behaviour) -> Model:
        model = Model(**behaviour)
        models.append(model)
        config["base_url"] = model.url
        return model

    app.dependency_overrides[get_db] = _get_db
    monkeypatch.setattr("app.db.postgres.AsyncSessionLocal", sessions, raising=False)
    monkeypatch.setattr(ai_config_resolver, "get_effective_ai_config", effective)
    monkeypatch.setattr(analysis_router, "resolve_effective_analysis_mode", llm_mode)

    def fingerprint(name: str) -> str:
        return hashlib.sha256(f"{tag}:{name}".encode()).hexdigest()[:32]

    def failed(test_id, name, message, run_id=run):
        return m.TestCase(
            id=test_id, test_run_id=run_id, test_name=f"test_{name}", suite_name="checkout",
            test_fingerprint=fingerprint(name), status=m.TestStatus.FAILED, error_message=message,
        )

    client = AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver")
    headers = {name: {"Authorization": f"Bearer {create_access_token(str(uid))}"} for name, uid in users.items()}
    try:
        async with sessions() as db:
            db.add(m.Project(id=P, name=f"s06-{tag}", slug=f"s06-{tag}", is_active=True))
            for name, uid in users.items():
                db.add(m.User(
                    id=uid, email=f"s06-{name}-{tag}@example.com", username=f"s06_{name}_{tag}",
                    full_name=f"S06 {name}", hashed_password="!unusable", role=people[name][0],
                ))
            await db.flush()
            for name, (_, here) in people.items():
                if here:
                    db.add(m.ProjectMember(project_id=P, user_id=users[name], role=here))
            # Three earlier builds in which the "flaky" claim's test failed every time, then this build.
            for hours, run_id in ((5, earlier[0]), (4, earlier[1]), (3, earlier[2]), (1, run)):
                at, count = now - timedelta(hours=hours), len(tests) if run_id == run else 1
                db.add(m.TestRun(
                    id=run_id, project_id=P, build_number=f"s06-{tag}-{hours}", status=m.LaunchStatus.FAILED,
                    ingestion_source="unknown", total_tests=count, passed_tests=0, failed_tests=count,
                    environment="ci", start_time=at, created_at=at, updated_at=at,
                ))
            await db.flush()
            for run_id in earlier:
                db.add(failed(uuid.uuid4(), "claimed_flaky", ASSERTION, run_id))
            for name, test_id in tests.items():
                db.add(failed(test_id, name, REFUSED if name == "agent_claimed" else ASSERTION))
            await db.commit()
        yield SimpleNamespace(
            client=client, headers=headers, sessions=sessions, P=P, run=run, tests=tests, config=config,
            serve=serve, users=users,
        )
    finally:
        await client.aclose()
        app.dependency_overrides.pop(get_db, None)
        for model in models:
            model.close()
        async with sessions() as db:
            for statement in (
                "DELETE FROM ai_analysis_versions WHERE project_id = :p",
                "DELETE FROM ai_analysis WHERE test_case_id IN (SELECT tc.id FROM test_cases tc "
                "JOIN test_runs tr ON tr.id = tc.test_run_id WHERE tr.project_id = :p)",
                "DELETE FROM test_cases WHERE test_run_id IN (SELECT id FROM test_runs WHERE project_id = :p)",
                "DELETE FROM test_runs WHERE project_id = :p",
                "DELETE FROM project_members WHERE project_id = :p",
                "DELETE FROM project_activity_events WHERE project_id = :p",
                "DELETE FROM projects WHERE id = :p",
            ):
                await db.execute(text(statement), {"p": P})
            await db.execute(text("DELETE FROM users WHERE id = ANY(:ids)"), {"ids": list(users.values())})
            await db.commit()
        await app_redis.close_redis()
        await engine.dispose()
        await app_postgres.dispose_engine_for_loop()
        app_mongo.reset_mongo_client()


async def analyze(w, test: str, who: str = "engineer"):
    return await w.client.post(
        "/api/v1/analyze", json={"test_case_id": str(w.tests[test])}, headers=w.headers[who],
    )


async def stored(w, test: str) -> SimpleNamespace:
    """What PostgreSQL holds for one test: its own category and the analysis row."""
    async with w.sessions() as db:
        case = (await db.execute(text(
            "SELECT failure_category, failure_category_source FROM test_cases WHERE id = :id"
        ), {"id": w.tests[test]})).one()
        row = (await db.execute(text(
            "SELECT failure_category, confidence_score, is_flaky, requires_human_review, llm_provider, "
            "root_cause_summary, evidence_references::text, routing_metadata::text "
            "FROM ai_analysis WHERE test_case_id = :id"
        ), {"id": w.tests[test]})).one_or_none()
        versions = (await db.execute(text(
            "SELECT count(*) FROM ai_analysis_versions WHERE test_case_id = :id"
        ), {"id": w.tests[test]})).scalar_one()
    return SimpleNamespace(
        case_category=case[0], case_source=case[1], row=row, versions=versions,
        routing=json.loads(row[7]) if row and row[7] else {}, everything=json.dumps([list(case), list(row or [])], default=str),
    )


async def everything_stored(w) -> str:
    """Every analysis row and version of the project as one string, for "this text is nowhere" checks."""
    async with w.sessions() as db:
        rows = (await db.execute(text(
            "SELECT a::text FROM ai_analysis a JOIN test_cases tc ON tc.id = a.test_case_id "
            "JOIN test_runs tr ON tr.id = tc.test_run_id WHERE tr.project_id = :p"
        ), {"p": w.P})).scalars().all()
        versions = (await db.execute(text(
            "SELECT v::text FROM ai_analysis_versions v WHERE v.project_id = :p"
        ), {"p": w.P})).scalars().all()
    return "\n".join([*rows, *versions])


def _is_fallback(body: dict, reason: str | None = None) -> None:
    """The answer is the rules engine's and says so; ``reason`` is the exact code when one is expected."""
    provenance = body["provenance"]
    assert provenance["mode_used"] == "rules", provenance
    assert provenance["fallback_from"] == "llm", provenance
    assert provenance["fallback_occurred"] is True, provenance
    # A short code and a type name, never the error's text.
    assert re.fullmatch(r"llm_error: [A-Za-z_]+", provenance["fallback_reason"] or ""), provenance
    if reason:
        assert provenance["fallback_reason"] == reason, provenance
    # The rules engine reads the assertion as a product fault; that is a fact about the text, not a claim.
    assert body["failure_category"] == "PRODUCT_BUG", body
    assert [(ref["source"], ref["excerpt"]) for ref in body["evidence_references"]] == [
        ("rules_engine", ASSERTION),
    ], body["evidence_references"]


def _is_the_models_answer(body: dict) -> None:
    """An answer the model gave is not relabelled: no fallback, and no reason for one."""
    provenance = body["provenance"]
    assert provenance["mode_used"] == "llm", provenance
    assert (provenance["fallback_from"], provenance["fallback_reason"]) == (None, None), provenance
    assert provenance["fallback_occurred"] is False, provenance


def _is_stored_as_a_fallback(kept: SimpleNamespace) -> None:
    assert (kept.routing["mode_used"], kept.routing["fallback_from"]) == ("rules", "llm"), kept.routing
    assert kept.routing["analysis_mode"] == "rules", kept.routing
    # A rules answer is a fact about the text, so it does go onto the test.
    assert kept.case_category == "PRODUCT_BUG", kept.case_category
    assert kept.routing["release_category_status"] == "trusted", kept.routing


# ── The model answers ────────────────────────────────────────────────────────


async def test_a_category_only_the_model_vouches_for_is_kept_for_review_and_not_put_on_the_test(world):
    w = world
    model = w.serve(classifier={
        "category": "INFRASTRUCTURE", "confidence": 97,
        "reasoning": f"The database was down, see splunk:{INVENTED} for the outage window and the pod restart.",
    })

    answer = await analyze(w, "claimed")

    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert len(model.prompts) == 1, "one request reached the model"
    _is_the_models_answer(body)
    # The suggestion is shown as the model's, and a person is asked for.
    assert body["failure_category"] == "INFRASTRUCTURE"
    assert body["requires_human_review"] is True
    # The only evidence listed is the test's own error text: nothing the model wrote is a reference.
    assert [(ref["source"], ref["excerpt"]) for ref in body["evidence_references"]] == [
        ("fast_classifier", ASSERTION),
    ]
    assert INVENTED not in json.dumps(body["evidence_references"]), body["evidence_references"]
    kept = await stored(w, "claimed")
    assert kept.routing["release_category_status"] == "withheld_pending_corroboration", kept.routing
    assert kept.row[3] is True, "the stored analysis asks for a person"
    assert INVENTED not in (kept.row[6] or ""), "no reference the model wrote is stored as evidence"
    # The test itself stays unclassified: nothing but the model vouches for the category.
    assert kept.case_category in (None, "UNKNOWN"), kept.case_category
    panel = await w.client.get(
        f"/api/v1/analyze/{w.tests['claimed']}/triage-evidence", headers=w.headers["engineer"],
    )
    assert panel.status_code == 200, panel.text
    assert panel.json()["current_category"] is None, panel.json()
    assert panel.json()["classification_source"] is None, panel.json()


async def test_a_flaky_claim_is_not_believed_for_a_test_that_failed_every_time(world):
    w = world
    w.serve(classifier={
        "category": "FLAKY", "confidence": 96,
        "reasoning": "This test passes and fails at random, it is a timing problem in the test itself.",
    })

    answer = await analyze(w, "claimed_flaky")

    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["provenance"]["mode_used"] == "llm", body["provenance"]
    assert body["is_flaky"] is False, "four failures and no pass: the history says it is not flaky"
    assert body["requires_human_review"] is True
    kept = await stored(w, "claimed_flaky")
    assert kept.row[2] is False
    assert kept.case_category in (None, "UNKNOWN"), kept.case_category
    assert kept.routing["release_flakiness_status"] == "history_derived", kept.routing


async def test_references_the_agent_writes_are_dropped_and_its_category_still_waits_for_a_person(world):
    w = world
    model = w.serve(
        classifier={"category": "UNKNOWN", "confidence": 10, "reasoning": "Not enough to say from the text alone."},
        final={
            "root_cause_summary": f"The payments database refused connections during the run (splunk:{INVENTED}).",
            "failure_category": "INFRASTRUCTURE", "confidence_score": 99, "is_flaky": True,
            "backend_error_found": True, "pod_issue_found": True,
            "recommended_actions": ["Restart the payments database"],
            "evidence_references": [{"source": "splunk", "reference": INVENTED, "description": "outage window"}],
        },
    )

    answer = await analyze(w, "agent_claimed")

    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert any("Investigate why test" in prompt for prompt in model.prompts), "the agent asked the model"
    _is_the_models_answer(body)
    assert INVENTED not in json.dumps(body["evidence_references"]), body["evidence_references"]
    assert body["is_flaky"] is False
    assert body["requires_human_review"] is True
    kept = await stored(w, "agent_claimed")
    assert INVENTED not in (kept.row[6] or "")
    assert kept.case_category in (None, "UNKNOWN"), kept.case_category


# ── The model does not answer ────────────────────────────────────────────────


async def test_a_refusing_model_leaves_the_rules_answer_and_none_of_its_error_body(world):
    w = world
    model = w.serve(status=503)

    answer = await analyze(w, "refused")

    assert answer.status_code == 200, answer.text
    _is_fallback(answer.json())
    assert model.prompts, "the request did reach the model"
    assert MARKER not in answer.text
    assert MARKER not in await everything_stored(w)
    assert model.url not in answer.text and model.url.split("//")[1] not in await everything_stored(w)
    _is_stored_as_a_fallback(await stored(w, "refused"))


async def test_an_address_nothing_listens_at_leaves_the_rules_answer(world):
    w = world
    w.config["timeout_seconds"] = 2
    w.config["base_url"] = _closed_address()

    answer = await analyze(w, "unreachable")

    assert answer.status_code == 200, answer.text
    _is_fallback(answer.json())
    assert w.config["base_url"].split("//")[1] not in answer.text
    assert w.config["base_url"].split("//")[1] not in await everything_stored(w)
    _is_stored_as_a_fallback(await stored(w, "unreachable"))


async def test_a_stalled_model_is_given_up_on_while_it_still_holds_the_request(world):
    w = world
    w.config["timeout_seconds"] = 2
    model = w.serve(stall=120.0, classifier={"category": "PRODUCT_BUG", "confidence": 95, "reasoning": "x" * 40})

    began = time.monotonic()
    answer = await analyze(w, "stalled")
    took = time.monotonic() - began

    assert answer.status_code == 200, answer.text
    # The agent's own time ran out: that is a model failure, and the rules engine answers it.
    _is_fallback(answer.json(), "llm_error: TimeoutError")
    assert model.prompts, "the request did reach the model"
    assert model.stalls_finished == 0, "the caller was answered while the model still held every request"
    assert took < 60, f"answered in {took:.1f}s against a model that holds for 120s"
    _is_stored_as_a_fallback(await stored(w, "stalled"))


async def test_an_address_the_policy_refuses_is_never_called_and_its_credentials_are_not_repeated(world):
    w = world
    w.config["timeout_seconds"] = 2
    model = w.serve(classifier={"category": "PRODUCT_BUG", "confidence": 95, "reasoning": "x" * 40})
    # Offline mode allows only a loopback or private address. 203.0.113.0/24 is reserved for documentation.
    w.config["base_url"] = f"http://operator:{USERINFO_MARK}@203.0.113.10:11434"

    answer = await analyze(w, "denied")

    assert answer.status_code == 200, answer.text
    _is_fallback(answer.json())
    assert model.prompts == [], "nothing was sent anywhere"
    assert USERINFO_MARK not in answer.text
    assert USERINFO_MARK not in await everything_stored(w)
    assert "203.0.113.10" not in answer.text and "203.0.113.10" not in await everything_stored(w)
    _is_stored_as_a_fallback(await stored(w, "denied"))


async def test_a_model_that_never_answers_in_the_asked_form_is_not_an_outage_and_its_answer_is_not_used(world):
    """The agent used every step it has: that is the model's doing, and no rules answer stands in for it."""
    w = world
    model = w.serve(classifier="I would rather not say.", final=None)

    answer = await analyze(w, "unreadable")

    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert len(model.prompts) >= 7, "the classifier was asked once and the agent used all six steps"
    assert (body["failure_category"], body["confidence_score"]) == ("UNKNOWN", 0), body
    assert body["requires_human_review"] is True
    # The six steps were the parser's complaints about the model's text. They looked nothing up: they are
    # not tools that were used, not evidence, and earn no confidence.
    assert body["evidence_references"] == []
    assert body["tools_used"] == []
    assert "Invalid Format" not in answer.text
    assert body["provenance"]["mode_used"] == "llm" and body["provenance"]["fallback_occurred"] is False
    assert "I would rather not say" not in answer.text and "I cannot answer that" not in answer.text
    kept = await stored(w, "unreadable")
    assert kept.case_category in (None, "UNKNOWN"), kept.case_category


# ── What was stored before stays readable ────────────────────────────────────


async def test_the_stored_analysis_and_panel_read_the_same_through_every_fault(world):
    w = world
    working = w.serve(classifier={
        "category": "PRODUCT_BUG", "confidence": 95,
        "reasoning": "The total is three short, the rounding step drops the remainder of each line.",
    })
    assert (await analyze(w, "stored")).status_code == 200
    asked_before = len(working.prompts)
    reads = {
        "analysis": f"/api/v1/analyze/{w.tests['stored']}",
        "panel": f"/api/v1/analyze/{w.tests['stored']}/triage-evidence",
    }

    async def read(who: str) -> dict:
        answers = {name: await w.client.get(path, headers=w.headers[who]) for name, path in reads.items()}
        return {name: (answer.status_code, answer.json()) for name, answer in answers.items()}

    before = await read("engineer")
    assert [status for status, _ in before.values()] == [200, 200], before
    outsider_before = await read("outsider")
    assert all(status in (403, 404) for status, _ in outsider_before.values()), outsider_before

    faults = {
        "refusing": lambda: w.serve(status=503),
        "unreachable": lambda: w.config.__setitem__("base_url", _closed_address()),
        "stalled": lambda: w.serve(stall=120.0),
        "denied": lambda: w.config.__setitem__("base_url", "http://203.0.113.10:11434"),
    }
    for name, switch in faults.items():
        fault = switch()
        assert await read("engineer") == before, f"the stored reads changed while the model was {name}"
        assert await read("lead") == before, f"the lead's reads differ while the model was {name}"
        assert await read("outsider") == outsider_before, name
        if isinstance(fault, Model):
            assert fault.prompts == [], f"a stored read asked the {name} model something"
    assert len(working.prompts) == asked_before, "a stored read asked the working model something"
