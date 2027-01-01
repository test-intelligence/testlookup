"""AI-S03: who the pilot's routes admit, recorded from the running app on PostgreSQL.

23 routes of the four pilot workflows (failure triage, Jenkins and results,
release evidence, generated Drafts) are each asked by 19 callers: seven people
on a session, nine API keys and three AI agents. The answers (status and
refusal text) are compared with ``golden/pilot_route_authorization_record.json``,
which also states the flags, every caller and every route. Write it again with
``PILOT_AUTHORIZATION_WRITE_GOLDEN=1``; without the file the test fails.

Real app over ASGI, real ``api_keys`` rows and session tokens, agents registered
and keyed through ``/api/v1/agent-principals``; nothing in ``core/deps.py``,
``core/permissions.py``, ``core/agent_principals.py`` or a guard is replaced.

Replaced, all behind authorization:

* ``feature_flags.is_enabled`` reads a dict (``agent_principals`` and
  ``knowledge_rag`` on, every other flag off); the paths here call it through
  the module or import it inside the function, so one patch reaches them.
* ``rag_retrieval_service._retrieve_vector_chunks`` (the vector store query)
  returns the one chunk seeded for P's shared source. A granted ``rag-retrieve``
  is 200 with that excerpt, after PostgreSQL has confirmed the chunk is active.
* ``test_case_ai_agent.ai_generate_test_cases`` (the model call) returns one
  fixed case. A granted ``ai-generate`` is 200 and saves nothing; a granted
  ``rag-generate`` is 200 and records a generation batch.
* ``analysis_router.classify_test`` is called with ``mode="rules"`` so that
  ``POST /analyze`` never reaches a model. A granted call is 200 with the rules
  engine's verdict.

Two requests stop short on purpose, so that no object store or queue is needed:

* ``POST /stream/ingest`` carries a ``run_id`` with a tab. A credential the
  streaming dependency admits passes both admission gates and is told
  422 "invalid run_id" by the service before a session exists. It proves the
  credential was admitted, not that a session could be created.
* ``POST /ingest/file`` carries an empty file. A caller who passes the role,
  scope, binding, membership and project-role checks is told
  400 "Uploaded file is empty"; nothing is stored or queued.

Every write has its own target per caller (a failed test, two analyses, a stale
case, a release, a knowledge source, a source address), so one caller's granted
write cannot change another caller's answer and each stored row has one author.
A corrected analysis belongs to a test with no error text, so the vector cache
has nothing to evict. ``key_of_removed_member`` is an active key whose owner has
no membership row: the removal route also revokes such a key, so this is the
check behind it. One test adds two keys that are not callers of the record
(``stream:write`` keys of a TESTER and of a non-member) to show what the
streaming route does not ask.

Requires ``TESTLOOKUP_POSTGRES_TEST_DSN`` (migrated to head) and ``REDIS_URL``.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, or_, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

pytest.importorskip("asyncpg")
pytest.importorskip("httpx")


def _role_refusal(floor: str, **where) -> str:
    """The API's sentence for a caller below ``floor`` (issue 983: the role by name, and who can change it)."""
    from app.core.refusal_wording import role_needed_detail
    from app.models.postgres import UserRole

    return role_needed_detail(UserRole(floor), **where)
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

GOLDEN = Path(__file__).parent / "golden" / "pilot_route_authorization_record.json"
WRITE = os.environ.get("PILOT_AUTHORIZATION_WRITE_GOLDEN") == "1"
FLAGS_ON = ("agent_principals", "knowledge_rag")
READ_WRITE = ["project:read", "project:write"]
COMMIT = "5e" * 20

#: Signed-in people: name -> (role on the instance, role in project P or None).
PEOPLE = {
    "lead": ("QA_LEAD", "QA_LEAD"),
    "engineer": ("QA_ENGINEER", "QA_ENGINEER"),
    "tester": ("TESTER", "TESTER"),
    "viewer": ("VIEWER", "VIEWER"),
    "engineer_viewer_here": ("QA_ENGINEER", "VIEWER"),
    "outsider": ("QA_ENGINEER", None),
    "admin": ("ADMIN", None),
}
#: Key owners who are not callers of the record. Same shape as PEOPLE.
OWNERS = {"member_of_both": ("QA_ENGINEER", "QA_ENGINEER"), "removed_member": ("QA_ENGINEER", None)}
IN_Q = ("outsider", "member_of_both")  # QA_ENGINEER members of the other project
#: API keys: name -> (owner, scopes, bound project, state).
KEYS = {
    "key_read": ("engineer", ["project:read"], "P", "active"),
    "key_write": ("engineer", ["project:write"], "P", "active"),
    "key_read_write": ("engineer", READ_WRITE, "P", "active"),
    "key_stream": ("engineer", ["stream:write"], "P", "active"),
    "key_legacy": ("engineer", [], "P", "active"),
    "key_bound_elsewhere": ("member_of_both", READ_WRITE, "Q", "active"),
    "key_revoked": ("engineer", READ_WRITE, "P", "revoked"),
    "key_expired": ("engineer", READ_WRITE, "P", "expired"),
    "key_of_removed_member": ("removed_member", READ_WRITE, "P", "active"),
}
#: AI agents sponsored by ``engineer`` in P: name -> (permission grants, key scopes).
AGENTS = {
    "agent_read": ([], ["project:read"]),
    "agent_write": ([], ["project:write"]),
    "agent_stream": (["run.ingest"], ["stream:write"]),
}
CALLERS = (*PEOPLE, *KEYS, *AGENTS)

CASES = "/api/v1/test-management/cases"
SOURCES = "/api/v1/knowledge-sources"
#: name -> (method, path, workflow).
ROUTES = {
    "triage_evidence": ("GET", "/api/v1/analyze/{test_case_id}/triage-evidence", "failure_triage"),
    "analyze": ("POST", "/api/v1/analyze", "failure_triage"),
    "feedback_rating": ("POST", "/api/v1/feedback/{analysis_id}", "failure_triage"),
    "feedback_correction": ("POST", "/api/v1/feedback/{analysis_id}", "failure_triage"),
    "run_tests": ("GET", "/api/v1/runs/{run_id}/tests", "jenkins_and_results"),
    "upload_status": ("GET", "/api/v1/ingest/uploads/{task_id}", "jenkins_and_results"),
    "stream_ingest": ("POST", "/api/v1/stream/ingest", "jenkins_and_results"),
    "ingest_file": ("POST", "/api/v1/ingest/file", "jenkins_and_results"),
    "compare_advisory": ("GET", "/api/v1/runs/compare/advisory", "release_evidence"),
    "gate": ("GET", "/api/v1/releases/{release_id}/gate", "release_evidence"),
    "gate_evidence": ("GET", "/api/v1/releases/{release_id}/gate/evidence", "release_evidence"),
    "gate_evaluate": ("POST", "/api/v1/releases/{release_id}/gate/evaluate", "release_evidence"),
    "rag_retrieve": ("POST", CASES + "/rag-retrieve", "generated_drafts"),
    "rag_generate": ("POST", CASES + "/rag-generate", "generated_drafts"),
    "ai_generate": ("POST", CASES + "/ai-generate", "generated_drafts"),
    "case_read": ("GET", CASES + "/{case_id}", "generated_drafts"),
    "case_citations": ("GET", CASES + "/{case_id}/citations", "generated_drafts"),
    "cases_stale": ("GET", CASES + "/stale", "generated_drafts"),
    "dismiss_stale": ("POST", CASES + "/{case_id}/dismiss-stale", "generated_drafts"),
    "source_create": ("POST", SOURCES, "generated_drafts"),
    "source_list": ("GET", SOURCES, "generated_drafts"),
    "source_read": ("GET", SOURCES + "/{source_id}", "generated_drafts"),
    "source_patch": ("PATCH", SOURCES + "/{source_id}", "generated_drafts"),
}
#: These three authenticate through their own dependencies, not ``get_current_active_user``.
OWN_KEY_RULES = ("upload_status", "stream_ingest", "ingest_file")

#: Who may store through each storing route, read off the guards. The record holds every caller.
WRITERS = {"lead", "engineer", "admin", "key_write", "key_read_write", "key_legacy"}
STORING = {
    "analyze": WRITERS, "rag_generate": WRITERS, "dismiss_stale": WRITERS,
    "source_create": WRITERS, "source_patch": WRITERS, "feedback_correction": WRITERS,
    "feedback_rating": WRITERS | {"tester", "viewer", "engineer_viewer_here", "agent_write"},
    "gate_evaluate": {"lead", "admin"},
}
#: What those routes can create or change, read for the two projects only.
_OF_RUN = (
    "JOIN test_cases c ON c.id = {0}.test_case_id JOIN test_runs r ON r.id = c.test_run_id "
    "WHERE r.project_id IN (:p, :q)"
)
STORED = {
    "analyses": "SELECT a.id::text, a.failure_category, a.root_cause_summary, a.requires_human_review "
                "FROM ai_analysis a " + _OF_RUN.format("a"),
    "feedback": "SELECT f.id::text FROM ai_feedback f " + _OF_RUN.format("f"),
    "analysis_versions": "SELECT id::text FROM ai_analysis_versions WHERE project_id IN (:p, :q)",
    "sources": "SELECT id::text, title, is_archived FROM knowledge_sources WHERE project_id IN (:p, :q)",
    "cases": "SELECT id::text, title, is_stale, stale_reason FROM managed_test_cases WHERE project_id IN (:p, :q)",
    "batches": "SELECT id::text FROM generation_batches WHERE project_id IN (:p, :q)",
    "decisions": "SELECT d.id::text FROM release_gate_decisions d JOIN releases r ON r.id = d.release_id "
                 "WHERE r.project_id IN (:p, :q)",
    "runs": "SELECT id::text FROM test_runs WHERE project_id IN (:p, :q)",
    "live_sessions": "SELECT id::text FROM live_sessions WHERE project_id IN (:p, :q)",
    "upload_receipts": "SELECT task_id::text, state FROM upload_dispatch_receipts WHERE project_id IN (:p, :q)",
}


def _env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        pytest.skip(f"{name} is not configured")
    return value


@pytest.fixture
async def world(monkeypatch):
    redis_asyncio = pytest.importorskip("redis.asyncio")
    from httpx import ASGITransport, AsyncClient

    from app.core.security import create_access_token
    from app.db import mongo as app_mongo
    from app.db import postgres as app_postgres
    from app.db.postgres import get_db
    from app.main import app
    from app.models import postgres as m
    from app.services import analysis_router, feature_flags
    from app.services.rag_retrieval_service import RetrievedChunk

    await app_postgres.dispose_engine_for_loop()
    app_mongo.reset_mongo_client()  # POST /analyze builds a Motor handle; it must not outlive this loop
    engine = create_async_engine(_env("TESTLOOKUP_POSTGRES_TEST_DSN"), pool_size=4, max_overflow=0)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    redis = redis_asyncio.Redis.from_url(_env("REDIS_URL"), decode_responses=True)

    async def _get_db():
        async with sessions() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    tag, now = uuid.uuid4().hex[:10], datetime.now(timezone.utc)
    P, Q = uuid.uuid4(), uuid.uuid4()
    users = {name: uuid.uuid4() for name in (*PEOPLE, *OWNERS)}
    run, baseline, release, case, batch, source, failed_test, upload = (uuid.uuid4() for _ in range(8))
    vector_id = f"s03-{tag}-chunk"
    targets = ("analyze_test", "rated_test", "rated", "corrected_test", "corrected", "stale_case", "release", "source")
    own = {who: SimpleNamespace(**{name: uuid.uuid4() for name in targets}) for who in (*CALLERS, *OWNERS)}
    flags, asked = dict.fromkeys(FLAGS_ON, True), set()

    async def is_enabled(key, **_scope):
        asked.add(key)
        return flags.get(key, False)

    async def stored_chunks(project_id, query_text, source_ids, top_k):
        # The store holds one chunk; like the real one it answers by project and by source.
        if project_id != P or (source_ids and source not in source_ids):
            return []
        return [RetrievedChunk(
            vector_id=vector_id, source_id=source, source_title="", section_heading="Payments",
            chunk_text="An expired card is declined with the message 'Card expired'.",
            relevance_score=0.9, requirement_id="REQ-1",
        )]

    async def one_generated_case(requirements, *, project_id=None):
        return {"test_cases": [{
            "title": "Checkout declines an expired card", "objective": "The decline message is shown",
            "steps": [{"step_number": 1, "action": "Pay with an expired card", "expected_result": "Card expired"}],
            "test_type": "functional", "priority": "high", "severity": "major", "evidence_ids": ["EVIDENCE-1"],
        }], "coverage_summary": "1 case", "gaps_noted": []}

    classify = analysis_router.classify_test

    async def rules_only(test_case, history=None, run_context=None, mode=None):
        return await classify(test_case, history, run_context, mode="rules")

    app.dependency_overrides[get_db] = _get_db
    monkeypatch.setattr("app.db.redis_client.get_redis", lambda: redis)
    monkeypatch.setattr("app.db.postgres.AsyncSessionLocal", sessions, raising=False)
    monkeypatch.setattr(feature_flags, "is_enabled", is_enabled)
    monkeypatch.setattr("app.services.rag_retrieval_service._retrieve_vector_chunks", stored_chunks)
    monkeypatch.setattr("app.services.test_case_ai_agent.ai_generate_test_cases", one_generated_case)
    monkeypatch.setattr(analysis_router, "classify_test", rules_only)

    def failed(test_id, name, message="AssertionError: expected total 100 but was 97", **other):
        return m.TestCase(**{
            "id": test_id, "test_run_id": run, "test_name": name, "suite_name": "checkout",
            "test_fingerprint": hashlib.sha256(f"{tag}:{name}".encode()).hexdigest()[:32],
            "status": m.TestStatus.FAILED, "error_message": message, **other,
        })

    def analysed(analysis_id, test_id):
        return m.AIAnalysis(
            id=analysis_id, test_case_id=test_id, root_cause_summary="The total is three short.",
            failure_category="PRODUCT_BUG", confidence_score=60, requires_human_review=True,
            recommended_actions=[], evidence_references=[], tools_used=[], role_actions={},
            llm_provider="rules", llm_model="rules", routing_metadata={"analysis_mode": "rules"},
        )

    def key_row(owner, scopes, bound="P", state="active"):
        value = f"qai_{secrets.token_urlsafe(32)}"
        return {"X-API-Key": value}, m.ApiKey(
            id=uuid.uuid4(), user_id=users[owner], name=f"s03 key of {owner}", scopes=scopes,
            key_hash=hashlib.sha256(value.encode()).hexdigest(), key_hint=value[:8] + "...",
            project_id=P if bound == "P" else Q, is_active=state != "revoked",
            expires_at=now - timedelta(days=1) if state == "expired" else None,
        )

    async def another_key(owner, scopes):
        sent, row = key_row(owner, scopes)
        async with sessions.begin() as db:
            db.add(row)
        return sent

    def document(source_id, title, name):
        return m.KnowledgeSource(
            id=source_id, project_id=P, source_type="uploaded_document", title=title,
            canonical_url=f"{P}/docs/{name}.pdf", owner_id=users["lead"], sync_status="synced",
        )

    client = AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver")
    headers = {name: {"Authorization": f"Bearer {create_access_token(str(uid))}"} for name, uid in users.items()}
    try:
        async with sessions() as db:
            for project, label in ((P, "p"), (Q, "q")):
                db.add(m.Project(id=project, name=f"s03-{label}-{tag}", slug=f"s03-{label}-{tag}", is_active=True))
            for name, uid in users.items():
                db.add(m.User(
                    id=uid, email=f"s03-{name}-{tag}@example.com", username=f"s03_{name}_{tag}",
                    full_name=f"S03 {name}", hashed_password="!unusable", role={**PEOPLE, **OWNERS}[name][0],
                ))
            await db.flush()
            for name, (_, here) in {**PEOPLE, **OWNERS}.items():
                if here:
                    db.add(m.ProjectMember(project_id=P, user_id=users[name], role=here))
                if name in IN_Q:
                    db.add(m.ProjectMember(project_id=Q, user_id=users[name], role="QA_ENGINEER"))
            for name, key in KEYS.items():
                headers[name], row = key_row(*key)
                db.add(row)
            db.add(m.Release(id=release, project_id=P, name=f"s03-{tag}", status="in_progress"))
            for who, mine in own.items():
                db.add(m.Release(id=mine.release, project_id=P, name=f"s03-{who}-{tag}", status="in_progress"))
                db.add(document(mine.source, f"Checkout notes ({who})", f"{who}-notes"))
            db.add(document(source, "Payment requirements", "requirements"))
            db.add(m.GenerationBatch(
                id=batch, project_id=P, created_by_id=users["lead"], generation_mode="grounded",
                status="complete", cases_generated=1,
            ))
            await db.flush()
            # Two builds of the shared release: test_total passed in the first and fails in the second,
            # which also holds every caller's own failed tests.
            for run_id, status, hours, tests in (
                (baseline, m.LaunchStatus.PASSED, 3, 1), (run, m.LaunchStatus.FAILED, 2, 1 + 3 * len(own)),
            ):
                at, bad = now - timedelta(hours=hours), 0 if run_id == baseline else tests
                db.add(m.TestRun(
                    id=run_id, project_id=P, build_number=f"s03-{tag}-{hours}", status=status,
                    ingestion_source="unknown", total_tests=tests, passed_tests=tests - bad, failed_tests=bad,
                    primary_release_id=release, commit_hash=COMMIT, environment="ci",
                    start_time=at, created_at=at, updated_at=at,
                ))
            await db.flush()
            db.add(failed(failed_test, "test_total"))
            db.add(failed(uuid.uuid4(), "test_total", None, test_run_id=baseline, status=m.TestStatus.PASSED))
            db.add(m.ManagedTestCase(
                id=case, project_id=P, title="Checkout declines an expired card", status="draft", version=1,
                ai_generated=True, author_id=users["lead"], generation_batch_id=batch,
            ))
            db.add(m.KnowledgeChunk(
                source_id=source, project_id=P, vector_id=vector_id, chunk_index=0,
                section_heading="Payments", requirement_id="REQ-1", is_active=True,
            ))
            for who, mine in own.items():
                db.add(failed(mine.analyze_test, f"test_total_{who}"))
                db.add(failed(mine.rated_test, f"test_tax_{who}"))
                db.add(failed(mine.corrected_test, f"test_rounding_{who}", None))  # no text: nothing cached to evict
                db.add(m.ManagedTestCase(
                    id=mine.stale_case, project_id=P, title=f"Stale draft ({who})", status="draft", version=1,
                    is_stale=True, stale_reason="Source archived since generation",
                ))
            await db.flush()
            for mine in own.values():
                db.add(analysed(mine.rated, mine.rated_test))
                db.add(analysed(mine.corrected, mine.corrected_test))
            db.add(m.GenerationCaseSource(batch_id=batch, case_id=case, source_id=source, chunk_vector_id=vector_id))
            db.add(m.UploadDispatchReceipt(
                task_id=upload, run_id=run, project_id=P, actor_digest="0" * 64, kind="file",
                request_digest="1" * 64, payload_sha256="2" * 64, storage_key=f"s03-{tag}/results.xml",
                task_kwargs={}, state="succeeded", status_payload={},
                # Finished and its payload gone: no cleanup job has anything to do with it.
                payload_ready_at=now, completed_at=now, payload_deleted_at=now,
            ))
            await db.commit()

        for name, (grants, scopes) in AGENTS.items():
            made = await client.post("/api/v1/agent-principals", headers=headers["admin"], json={
                "name": f"s03 {name} {tag}", "purpose": "Characterise the pilot routes",
                "sponsor_user_id": str(users["engineer"]), "project_ids": [str(P)], "permissions": grants,
            })
            assert made.status_code == 201, made.text
            users[name] = uuid.UUID(made.json()["id"])
            key = await client.post(
                f"/api/v1/agent-principals/{users[name]}/keys", headers=headers["admin"],
                json={"project_id": str(P), "scopes": scopes},
            )
            assert key.status_code == 201, key.text
            headers[name] = {"X-API-Key": key.json()["raw_key"]}
        # The shared release has a stored verdict, so a granted read of its gate is a 200.
        evaluated = await client.post(f"/api/v1/releases/{release}/gate/evaluate", headers=headers["lead"])
        assert evaluated.status_code == 200, evaluated.text

        yield SimpleNamespace(
            client=client, engine=engine, redis=redis, flags=flags, asked=asked, headers=headers, users=users,
            own=own, P=P, Q=Q, run=run, baseline=baseline, release=release, case=case, source=source,
            failed_test=failed_test, upload=upload, another_key=another_key,
        )
    finally:
        await client.aclose()
        app.dependency_overrides.pop(get_db, None)
        people, projects, left = [users[name] for name in (*PEOPLE, *OWNERS)], [P, Q], []
        for statement in (
            delete(m.UploadDispatchReceipt).where(m.UploadDispatchReceipt.project_id.in_(projects)),  # no FK
            delete(m.IdentityEvent).where(or_(
                m.IdentityEvent.actor_id.in_(people), m.IdentityEvent.user_id.in_(list(users.values())),
            )),
            delete(m.AccessAuditLog).where(or_(
                m.AccessAuditLog.actor_user_id.in_(people), m.AccessAuditLog.project_id.in_(projects),
            )),
            delete(m.ApiKey).where(m.ApiKey.user_id.in_(people)),
            delete(m.ProjectActivityEvent).where(m.ProjectActivityEvent.project_id.in_(projects)),
            # Runs, tests, analyses, feedback, releases, verdicts, cases, batches, sources, memberships
            # and agent grants go with the project.
            delete(m.Project).where(m.Project.id.in_(projects)),
            delete(m.User).where(m.User.sponsor_user_id.in_(people)),  # agents before their sponsor
            delete(m.User).where(m.User.id.in_(people)),
        ):
            try:
                async with sessions.begin() as db:
                    await db.execute(statement)
            except Exception as exc:  # noqa: BLE001 -- report, keep cleaning
                left.append(f"{type(exc).__name__}: {str(exc)[:160]}")
        try:
            await redis.delete(*(f"ai:generations:{uid}" for uid in users.values()))
            for project in projects:  # the analytics counter and the ingest rate bucket of each project
                async for key in redis.scan_iter(match=f"*{project}*", count=1000):
                    await redis.delete(key)
        except Exception as exc:  # noqa: BLE001
            left.append(f"cache: {type(exc).__name__}: {str(exc)[:160]}")
        await redis.aclose()
        await engine.dispose()
        await app_postgres.dispose_engine_for_loop()
        app_mongo.reset_mongo_client()
        assert not left, f"s03 teardown could not delete everything it created: {left}"


def _request(w, route: str, who: str):
    """What ``who`` sends to ``route``: the path values, then the body or query a real client sends."""
    p, mine = str(w.P), w.own[who]
    return {
        "triage_evidence": ({"test_case_id": w.failed_test}, {}),
        "analyze": ({}, {"json": {"test_case_id": str(mine.analyze_test)}}),
        "feedback_rating": ({"analysis_id": mine.rated}, {"json": {"rating": "correct", "comment": f"Agreed ({who})"}}),
        "feedback_correction": ({"analysis_id": mine.corrected}, {"json": {
            "rating": "incorrect", "corrected_category": "TEST_DATA",
            "corrected_root_cause": f"The fixture was stale ({who})",
        }}),
        "run_tests": ({"run_id": w.run}, {}),
        "upload_status": ({"task_id": w.upload}, {}),
        "stream_ingest": ({}, {"json": {
            "run_id": "nightly\t42",  # refused by the service's first line, after authorization
            "events": [{"event_type": "test_result", "test_name": "test_total", "status": "PASSED"}],
        }}),
        "ingest_file": ({}, {
            "data": {"project_id": p, "build_number": "42", "format": "junit"},
            "files": {"file": ("results.xml", b"", "application/xml")},
        }),
        "compare_advisory": ({}, {"params": {"left": str(w.baseline), "right": str(w.run)}}),
        "gate": ({"release_id": w.release}, {}),
        "gate_evidence": ({"release_id": w.release}, {"params": {
            "project_id": p, "commit": COMMIT, "environment": "ci", "suite": "checkout", "max_age_hours": 24,
        }}),
        "gate_evaluate": ({"release_id": mine.release}, {}),
        "rag_retrieve": ({}, {"json": {"project_id": p, "query_text": "expired card", "source_ids": [str(w.source)]}}),
        "rag_generate": ({}, {"json": {
            "project_id": p, "prompt_text": f"Cases for an expired card, asked by {who}", "source_ids": [str(w.source)],
        }}),
        "ai_generate": ({}, {"json": {"project_id": p, "requirements": "An expired card is declined at checkout."}}),
        "case_read": ({"case_id": w.case}, {}),
        "case_citations": ({"case_id": w.case}, {}),
        "cases_stale": ({}, {"params": {"project_id": p}}),
        "dismiss_stale": ({"case_id": mine.stale_case}, {}),
        "source_create": ({}, {"params": {"project_id": p}, "json": {
            "source_type": "uploaded_document", "title": f"Returns policy ({who})",
            "canonical_url": f"{p}/docs/{who}-returns.pdf",
        }}),
        "source_list": ({}, {"params": {"project_id": p}}),
        "source_read": ({"source_id": w.source}, {}),
        "source_patch": ({"source_id": mine.source}, {"json": {"title": f"Checkout notes, revised by {who}"}}),
    }[route]


async def ask(w, route: str, who: str, credential: dict | None = None) -> tuple[int, str | None]:
    """One request as one caller: the status, and the refusal text when it is not a success."""
    method, template, _ = ROUTES[route]
    path, sent = _request(w, route, who)
    response = await w.client.request(method, template.format(**path), headers=credential or w.headers[who], **sent)
    if response.status_code < 400:
        return response.status_code, None
    try:
        detail = response.json().get("detail")
    except ValueError:
        detail = response.text[:200]
    return response.status_code, detail if isinstance(detail, str) else json.dumps(detail, sort_keys=True)


async def _rows(w, sql: str, **named) -> list[tuple]:
    async with w.engine.connect() as conn:
        return [tuple(row) for row in await conn.execute(text(sql), named)]


async def _stored(w) -> dict[str, list[tuple]]:
    return {name: sorted(await _rows(w, sql, p=w.P, q=w.Q), key=repr) for name, sql in STORED.items()}


FLAG_OFF_CELLS = (
    ("agent_read", "run_tests"), ("agent_read", "gate"), ("agent_read", "case_read"),
    ("agent_read", "upload_status"), ("agent_stream", "stream_ingest"),
)


async def _with_the_agent_flag_off(w, cells=FLAG_OFF_CELLS) -> list[dict]:
    w.flags["agent_principals"] = False
    try:
        return [
            dict(zip(("caller", "route", "status", "detail"), (who, route, *await ask(w, route, who))))
            for who, route in cells
        ]
    finally:
        w.flags["agent_principals"] = True


# ── the record ──────────────────────────────────────────────────────────────


def _callers() -> dict:
    described = {}
    for name, (role, here) in PEOPLE.items():
        described[name] = {
            "principal": "human", "credential": "session", "instance_role": role, "role_in_p": here or "none",
            "role_in_q": "QA_ENGINEER" if name in IN_Q else "none",
            "scopes": None, "bound_project": "none", "key_state": None,
        }
    for name, (owner, scopes, bound, state) in KEYS.items():
        role, here = {**PEOPLE, **OWNERS}[owner]
        described[name] = {
            "principal": "human", "credential": "api_key", "owner": owner, "instance_role": role,
            "role_in_p": here or "none", "role_in_q": "QA_ENGINEER" if owner in IN_Q else "none",
            "scopes": scopes, "bound_project": bound, "key_state": state,
        }
    for name, (grants, scopes) in AGENTS.items():
        described[name] = {
            "principal": "agent", "credential": "api_key", "sponsor": "engineer", "grants": grants,
            "instance_role": "AGENT", "role_in_p": "AGENT", "role_in_q": "none",
            "scopes": scopes, "bound_project": "P", "key_state": "active",
        }
    return described


def _grouped(answers: dict) -> list[dict]:
    """One route's answers as groups of callers who got the same one, by status then text."""
    groups: dict = {}
    for who, answer in answers.items():
        groups.setdefault(answer, []).append(who)
    ordered = sorted(groups.items(), key=lambda group: (group[0][0], group[0][1] or ""))
    return [{"status": status, "detail": detail, "callers": names} for (status, detail), names in ordered]


def _cells(outcomes: dict) -> dict:
    return {
        (route, who): (group["status"], group["detail"])
        for route, groups in outcomes.items() for group in groups for who in group["callers"]
    }


def _differences(stored: dict, record: dict) -> list[str]:
    was, now = _cells(stored.get("outcomes", {})), _cells(record["outcomes"])
    lines = [
        f"{route} as {who}: stored {was.get((route, who))}, got {now.get((route, who))}"
        for route, who in sorted(set(was) | set(now)) if was.get((route, who)) != now.get((route, who))
    ]
    for part in ("flags", "callers", "routes", "agent_flag_off"):
        if stored.get(part) != record[part]:
            lines.append(f"{part}: stored {stored.get(part)!r}, got {record[part]!r}")
    return lines


async def test_the_record_of_who_each_route_admits_matches_the_stored_one(world):
    w = world
    w.asked.clear()
    answers = {route: {who: await ask(w, route, who) for who in CALLERS} for route in ROUTES}
    record = {
        "flags": {"on": sorted(FLAGS_ON), "asked_and_answered_off": sorted(w.asked - set(FLAGS_ON))},
        "callers": _callers(),
        "routes": {name: dict(zip(("method", "path", "workflow"), route)) for name, route in ROUTES.items()},
        "outcomes": {route: _grouped(answers[route]) for route in ROUTES},
        "agent_flag_off": await _with_the_agent_flag_off(w),
    }
    assert set(FLAGS_ON) <= w.asked, "both flags were read through the replaced lookup"
    cells = _cells(record["outcomes"])
    broken = {cell: answer for cell, answer in cells.items() if answer[0] == 429 or answer[0] >= 500}
    assert not broken, f"a rate limit or a server error is not an authorization answer: {broken}"
    # A refusal text that names a row of this run would differ on the next one.
    an_id = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-")
    named = {cell: told for cell, (_, told) in cells.items() if told and an_id.search(told)}
    assert not named, f"a refusal text carries an id: {named}"

    written = json.dumps(record, indent=2, sort_keys=True) + "\n"
    if WRITE:
        GOLDEN.write_text(written, encoding="utf-8", newline="\n")
    assert GOLDEN.exists(), "the stored record is missing: run with PILOT_AUTHORIZATION_WRITE_GOLDEN=1"
    stored, record = json.loads(GOLDEN.read_text(encoding="utf-8")), json.loads(written)
    differences = _differences(stored, record)
    assert not differences, "the routes answer differently from the stored record:\n" + "\n".join(differences)
    # Also the grouping and order: every caller once per route, as this test writes it.
    assert stored == record, "the stored record is not in the form this test writes"


# ── the rules, in words ─────────────────────────────────────────────────────


async def test_a_non_member_gets_404_for_a_run_and_403_for_the_rest(world):
    w = world
    assert await ask(w, "run_tests", "outsider") == (404, "Test run not found")
    for route, refusal in (
        ("triage_evidence", "You do not have access to this test case's project"),
        ("gate", "You do not have access to this release"),
        ("gate_evidence", "You do not have access to this release"),
        ("case_read", "You do not have access to this project"),
    ):
        assert await ask(w, route, "outsider") == (403, refusal), route


async def test_a_read_and_a_write_both_take_the_lower_of_the_two_roles(world):
    w = world
    assert await ask(w, "triage_evidence", "tester") == (403, "This needs the QA Engineer role or higher. Ask an administrator to change your role.")
    # A QA engineer on the instance who is a VIEWER in P reads and writes there as a viewer.
    for route, floor in (
        ("triage_evidence", "QA_ENGINEER"), ("analyze", "QA_ENGINEER"), ("dismiss_stale", "QA_ENGINEER"),
        ("ai_generate", "TESTER"),
    ):
        assert await ask(w, route, "engineer_viewer_here") == (403, _role_refusal(floor, in_project=True)), route
        assert (await ask(w, route, "engineer"))[0] < 300, route


async def test_a_correction_needs_the_role_in_the_project_on_a_new_one_and_on_an_edit(world):
    """The correction check read the instance role only, so this caller rewrote P's analyses."""
    from app.services.feedback_service import CORRECTION_PROJECT_ROLE_DETAIL, CORRECTION_ROLE_DETAIL

    w, who = world, "engineer_viewer_here"
    mine = w.own[who]
    untouched = [("PRODUCT_BUG", "The total is three short.", True)]

    async def analysis(analysis_id):
        return await _rows(
            w, "SELECT failure_category, root_cause_summary, requires_human_review FROM ai_analysis WHERE id = :id",
            id=analysis_id,
        )

    assert await ask(w, "feedback_correction", who) == (403, CORRECTION_PROJECT_ROLE_DETAIL)
    assert await analysis(mine.corrected) == untouched
    assert await _rows(w, "SELECT 1 FROM ai_feedback WHERE analysis_id = :id", id=mine.corrected) == []

    # A rating is open to every member. Turning that rating into a correction is the same write.
    assert await ask(w, "feedback_rating", who) == (201, None)
    _, correction = _request(w, "feedback_correction", who)
    edited = await w.client.put(f"/api/v1/feedback/{mine.rated}", headers=w.headers[who], **correction)
    assert (edited.status_code, edited.json()["detail"]) == (403, CORRECTION_PROJECT_ROLE_DETAIL)
    assert await analysis(mine.rated) == untouched
    assert await _rows(
        w, "SELECT user_id, rating, corrected_category FROM ai_feedback WHERE analysis_id = :id", id=mine.rated,
    ) == [(w.users[who], "correct", None)]

    # Too low on the instance is still told so in the earlier words, and a QA engineer of P may edit.
    assert await ask(w, "feedback_correction", "viewer") == (
        403, CORRECTION_ROLE_DETAIL,
    )
    path, correction = _request(w, "feedback_correction", "engineer")
    target = f"/api/v1/feedback/{path['analysis_id']}"  # its test has no error text: nothing cached to evict
    rated = await w.client.post(target, headers=w.headers["engineer"], json={"rating": "correct"})
    assert rated.status_code == 201, rated.text
    edited = await w.client.put(target, headers=w.headers["engineer"], **correction)
    assert edited.status_code == 200, edited.text
    assert await analysis(path["analysis_id"]) == [("TEST_DATA", "The fixture was stale (engineer)", False)]

    # A job role that holds the correction permission in the project admits its holder: the same
    # viewer, once also a developer there, corrects, as the permission table says.
    async with w.engine.begin() as conn:
        await conn.execute(
            text("UPDATE project_members SET additional_roles = CAST(:roles AS jsonb) WHERE user_id = :u AND project_id = :p"),
            {"roles": '["DEVELOPER"]', "u": w.users[who], "p": w.P},
        )
    assert await ask(w, "feedback_correction", who) == (201, None)
    assert await analysis(mine.corrected) == [("TEST_DATA", f"The fixture was stale ({who})", False)]


async def test_a_scoped_key_reads_with_project_read_and_writes_with_project_write(world):
    from app.core.deps import PROJECT_READ_SCOPE_DETAIL, PROJECT_WRITE_SCOPE_DETAIL

    w = world
    for route, (method, _, _) in ROUTES.items():
        if route in OWN_KEY_RULES:
            continue
        refusal, without, holding = (
            (PROJECT_READ_SCOPE_DETAIL, "key_write", "key_read") if method == "GET"
            else (PROJECT_WRITE_SCOPE_DETAIL, "key_read", "key_write")
        )
        assert await ask(w, route, without) == (403, refusal), route
        # With the scope the key does what its owner, a QA engineer of P, may do.
        expected = (403, "This needs the QA Lead role or higher. Ask an administrator to change your role.") if route == "gate_evaluate" else None
        answer = await ask(w, route, holding)
        assert (answer == expected) if expected else (answer[0] < 300), (route, answer)
    # A search that saves nothing is still a POST: it needs the write scope.
    assert ROUTES["rag_retrieve"][0] == "POST"
    assert (await ask(w, "rag_retrieve", "key_read_write"))[0] == 200


async def test_a_key_of_another_project_a_dead_key_and_a_removed_members_key_get_nothing(world):
    from app.core.refusal_wording import API_KEY_EXPIRED_DETAIL, API_KEY_INACTIVE_DETAIL

    w = world
    for route in ROUTES:
        assert await ask(w, route, "key_revoked") == (401, API_KEY_INACTIVE_DETAIL), route
        assert await ask(w, route, "key_expired") == (401, API_KEY_EXPIRED_DETAIL), route
        # Refused everywhere, though not always for the binding or the membership: evaluating a gate
        # needs a QA lead first, and stream/ingest takes its project from the key and wants stream:write.
        for who in ("key_bound_elsewhere", "key_of_removed_member"):
            answer = await ask(w, route, who)
            assert answer[0] == (404 if route == "run_tests" else 403), (route, who, answer)
    # It is the binding that refuses: signed in, the owner of the key bound to Q reads P.
    assert await ask(w, "run_tests", "member_of_both") == (200, None)
    assert await ask(w, "case_read", "member_of_both") == (200, None)


async def test_an_agent_key_ranks_as_a_viewer_whatever_scope_it_holds(world):
    w = world
    for route in ("run_tests", "gate", "gate_evidence", "case_read"):
        assert await ask(w, route, "agent_read") == (200, None), route
    assert await ask(w, "triage_evidence", "agent_read") == (403, "This needs the QA Engineer role or higher. Ask an administrator to change your role.")
    for route, floor in (
        ("analyze", "QA_ENGINEER"), ("rag_retrieve", "QA_ENGINEER"), ("rag_generate", "QA_ENGINEER"),
        ("ai_generate", "TESTER"), ("dismiss_stale", "QA_ENGINEER"),
    ):
        assert (await ask(w, route, "agent_read"))[0] == 403, route  # no write scope
        # Holding the write scope changes the reason, not the answer: the role refuses.
        assert await ask(w, route, "agent_write") == (403, _role_refusal(floor)), route


async def test_an_ingest_agent_streams_but_cannot_upload_and_an_agent_rates_but_cannot_correct(world):
    from app.services.feedback_service import CORRECTION_ROLE_DETAIL

    w = world
    role_refusal = (403, "This needs the QA Engineer role or higher to submit test results. Ask an administrator to change your role.")
    assert await ask(w, "stream_ingest", "agent_stream") == (422, "invalid run_id")  # admitted: the service answered
    assert await ask(w, "ingest_file", "agent_stream") == role_refusal
    # The other way to start a live run, opening a session, asks for the role too: the grant opens one route.
    opened = await w.client.post(
        "/api/v1/stream/sessions", headers=w.headers["agent_stream"],
        json={"project_id": str(w.P), "client_name": "s03 agent", "build_number": "42"},
    )
    assert (opened.status_code, opened.json()["detail"]) == role_refusal
    for who in ("agent_read", "agent_write"):
        assert await ask(w, "stream_ingest", who) == (403, "API key lacks the 'stream:write' scope"), who
    assert await ask(w, "feedback_rating", "agent_write") == (201, None)
    assert await ask(w, "feedback_correction", "agent_write") == (
        403, CORRECTION_ROLE_DETAIL,
    )


async def test_the_ingest_grant_is_asked_when_a_key_is_made_and_again_on_every_stream(world):
    w = world
    agent = f"/api/v1/agent-principals/{w.users['agent_stream']}"
    grant = "The stream:write scope requires run.ingest in this project"
    # No grant, no streaming key: an agent that only reads cannot be given the scope.
    refused = await w.client.post(
        f"/api/v1/agent-principals/{w.users['agent_read']}/keys", headers=w.headers["admin"],
        json={"project_id": str(w.P), "scopes": ["stream:write"]},
    )
    assert (refused.status_code, refused.json()["detail"]) == (422, grant)
    # The key the ingest agent already holds stops streaming once the grant is taken, and reads on.
    assert await ask(w, "stream_ingest", "agent_stream") == (422, "invalid run_id")
    taken = await w.client.patch(agent, headers=w.headers["admin"], json={"permissions": []})
    assert taken.status_code == 200, taken.text
    try:
        assert await ask(w, "stream_ingest", "agent_stream") == (
            403, (
                "This needs the 'run.ingest' permission in this project (ingest, upload or stream test results), "
                "which your role does not include. Roles that include it: QA Engineer, QA Lead, Admin, Developer."
            ),
        )
        assert await ask(w, "upload_status", "agent_stream") == (200, None)
    finally:
        given = await w.client.patch(agent, headers=w.headers["admin"], json={"permissions": ["run.ingest"]})
        assert given.status_code == 200, given.text
    assert await ask(w, "stream_ingest", "agent_stream") == (422, "invalid run_id")


async def test_the_streaming_route_asks_about_the_keys_owner_as_the_upload_route_does(world):
    w = world
    below = "This needs the QA Engineer role or higher to submit test results. Ask an administrator to change your role."
    for owner, upload_refusal, stream_refusal in (
        ("tester", below, below),  # a TESTER in P
        ("removed_member", "You do not have access to this project",  # not a member of P
         "This needs the QA Engineer role or higher in this project to submit test results. Your role in this project is lower; ask a project QA lead or an administrator to raise it."),
    ):
        key = await w.another_key(owner, ["stream:write"])  # bound to P
        assert await ask(w, "ingest_file", owner, key) == (403, upload_refusal), owner
        assert await ask(w, "stream_ingest", owner, key) == (403, stream_refusal), owner


async def test_with_the_agent_flag_off_an_agent_key_is_401(world):
    w = world
    for cell in await _with_the_agent_flag_off(w):
        assert (cell["status"], cell["detail"]) == (401, "Agent credential is not valid"), cell
    # The flag is about agents only, and the same keys work again once it is on.
    assert (await _with_the_agent_flag_off(w, (("key_read", "run_tests"),)))[0]["status"] == 200
    assert await ask(w, "run_tests", "agent_read") == (200, None)
    assert await ask(w, "stream_ingest", "agent_stream") == (422, "invalid run_id")


async def test_an_administrator_without_a_membership_is_admitted(world):
    w = world
    own_answer = {
        "stream_ingest": (401, "Streaming requires an X-API-Key header"),  # keys only, whoever signs in
        "ingest_file": (400, "Uploaded file is empty"),
    }
    for route in ROUTES:
        answer = await ask(w, route, "admin")
        admitted = answer == own_answer[route] if route in own_answer else answer[0] in (200, 201, 204)
        assert admitted, (route, answer)


# ── what is stored ──────────────────────────────────────────────────────────


async def test_a_refused_write_stores_nothing_and_a_granted_write_names_its_caller(world):
    w = world
    before = await _stored(w)
    for route, (method, _, _) in ROUTES.items():
        if method == "GET":
            continue
        for who in CALLERS:
            if who in STORING.get(route, ()):
                continue
            answer = await ask(w, route, who)
            # The four routes not in STORING save nothing for anyone, so every caller asks them here.
            assert route not in STORING or answer[0] in (401, 403, 404), (route, who, answer)
    assert await _stored(w) == before, "a refused call, or one that saves nothing, changed a stored row"

    # Each granted write once, as one named caller, then the row it left.
    engineer, mine = w.users["engineer"], w.own["engineer"]
    assert (await ask(w, "analyze", "engineer"))[0] == 200
    assert await _rows(w, "SELECT 1 FROM ai_analysis WHERE test_case_id = :id", id=mine.analyze_test) == [(1,)]
    assert await _rows(
        w, "SELECT trigger, actor_user_id FROM ai_analysis_versions WHERE test_case_id = :id", id=mine.analyze_test,
    ) == [("manual_analyze", engineer)]

    for who in ("tester", "agent_write"):  # the agent's rating is stored under the agent's own account
        assert await ask(w, "feedback_rating", who) == (201, None)
        assert await _rows(
            w, "SELECT user_id, rating, corrected_category FROM ai_feedback WHERE analysis_id = :id", id=w.own[who].rated,
        ) == [(w.users[who], "correct", None)]

    assert await ask(w, "feedback_correction", "engineer") == (201, None)
    assert await _rows(
        w, "SELECT user_id, rating, corrected_category FROM ai_feedback WHERE analysis_id = :id", id=mine.corrected,
    ) == [(engineer, "incorrect", "TEST_DATA")]
    assert await _rows(
        w, "SELECT failure_category, root_cause_summary, requires_human_review FROM ai_analysis WHERE id = :id",
        id=mine.corrected,
    ) == [("TEST_DATA", "The fixture was stale (engineer)", False)]
    assert await _rows(
        w, "SELECT trigger, actor_user_id FROM ai_analysis_versions WHERE test_case_id = :id", id=mine.corrected_test,
    ) == [("human_correction", engineer)]

    assert (await ask(w, "gate_evaluate", "lead"))[0] == 200
    assert await _rows(
        w, "SELECT created_by_id, is_current FROM release_gate_decisions WHERE release_id = :id", id=w.own["lead"].release,
    ) == [(w.users["lead"], True)]

    assert (await ask(w, "rag_generate", "engineer"))[0] == 200
    assert await _rows(
        w, "SELECT created_by_id, status, prompt_text FROM generation_batches WHERE project_id = :p AND id <> ALL(:old)",
        p=w.P, old=[uuid.UUID(row[0]) for row in before["batches"]],
    ) == [(engineer, "complete", "Cases for an expired card, asked by engineer")]

    assert (await ask(w, "dismiss_stale", "engineer"))[0] == 204
    assert await _rows(w, "SELECT is_stale, stale_reason FROM managed_test_cases WHERE id = :id", id=mine.stale_case) == [
        (False, None),
    ]

    for who in ("engineer", "key_write"):  # a key's write is stored under the key's owner
        assert (await ask(w, "source_create", who))[0] == 201
        assert await _rows(
            w, "SELECT owner_id, title FROM knowledge_sources WHERE project_id = :p AND canonical_url = :url",
            p=w.P, url=f"{w.P}/docs/{who}-returns.pdf",
        ) == [(engineer, f"Returns policy ({who})")]

    assert (await ask(w, "source_patch", "engineer"))[0] == 200
    assert await _rows(w, "SELECT title FROM knowledge_sources WHERE id = :id", id=mine.source) == [
        ("Checkout notes, revised by engineer",),
    ]

    # Nothing else appeared: one row per granted write, and no other caller's target moved.
    after = await _stored(w)
    assert {name: len(after[name]) - len(before[name]) for name in STORED} == {
        "analyses": 1, "feedback": 3, "analysis_versions": 2, "sources": 2, "cases": 0, "batches": 1,
        "decisions": 1, "runs": 0, "live_sessions": 0, "upload_receipts": 0,
    }
    changed = {name: len(set(before[name]) - set(after[name])) for name in STORED}
    assert changed == {**dict.fromkeys(STORED, 0), "analyses": 1, "sources": 1, "cases": 1}, changed


async def test_generation_counts_from_zero_for_this_run_and_stays_far_below_the_hourly_limit(world):
    from app.core.config import settings

    w = world
    counters = {who: f"ai:generations:{uid}" for who, uid in w.users.items()}
    assert [who for who, key in counters.items() if await w.redis.exists(key)] == [], "new users have no count yet"
    for route in ("rag_generate", "ai_generate"):
        for who in CALLERS:
            assert (await ask(w, route, who))[0] != 429, (route, who)
    limit = settings.AI_GENERATIONS_PER_USER_PER_HOUR
    if not limit:  # 0 switches the limit off, and then nothing is counted
        return
    counted = {who: int(await w.redis.get(key) or 0) for who, key in counters.items()}
    # A key counts against its owner: engineer's session and three of engineer's keys, on both routes.
    # A refused caller is not counted, and an agent would be counted as itself.
    assert {who: count for who, count in counted.items() if count} == {
        "lead": 2, "engineer": 8, "tester": 1, "admin": 2,
    }
    assert limit >= 4 * max(counted.values()), limit
