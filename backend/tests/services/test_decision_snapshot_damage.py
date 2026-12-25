"""Each way a stored decision snapshot can be wrong has its own name (``decision_evidence_snapshot``).

The snapshot is the signed evidence behind a release decision. Whoever checks it later has only the list of failures to
tell a damaged document from an old one, and a decision must never rest on evidence that was cut to fit.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from app.core.config import settings
from app.models.postgres import AgentPipelineRun
from app.services import decision_evidence_snapshot as svc
from tests.integration_world_fakes import add_project, add_run, open_world
from tests.services.test_decision_evidence_snapshot import _state

VOLATILE = {"_id", "content_sha256", "signature_version", "signature_key_id", "signature_hmac_sha256", "created_at"}


def resigned(snapshot: dict, **changes) -> dict:
    """The snapshot with ``changes``, hashed and signed again, so only the change itself can be wrong with it."""
    changed = {key: value for key, value in {**snapshot, **changes}.items() if value is not ...}
    digest = svc.stable_json_sha256({key: value for key, value in changed.items() if key not in VOLATILE})
    return {**changed, "content_sha256": digest, **svc._signature_fields(digest)}


@pytest.fixture
def snapshot() -> dict:
    built = svc.build_decision_evidence_snapshot(_state(), {"status": "complete"})
    assert svc.validate_decision_evidence_snapshot(resigned(built)) == [], "the helper itself damages the snapshot"
    return built


@pytest.mark.parametrize(("changes", "failure"), [
    ({"schema_version": 1}, "snapshot_schema_unsupported"),
    ({"schema_version": 4}, "snapshot_schema_unsupported"),
    ({"canonical_decision": ...}, "snapshot_canonical_decision_missing"),
    ({"canonical_decision": ["GO"]}, "snapshot_canonical_decision_missing"),
    ({"canonical_decision": {"password": "hunter2"}}, "snapshot_canonical_decision_not_sanitized"),
    ({"verification_context": None}, "snapshot_verification_context_missing"),
    ({"run_evidence_bundle": "lost"}, "snapshot_run_evidence_bundle_missing"),
], ids=["too old", "from a newer release", "no decision", "decision is a list", "unredacted", "no context", "no bundle"])
def test_one_damaged_part_is_the_one_failure_reported(snapshot, changes, failure):
    assert svc.validate_decision_evidence_snapshot(resigned(snapshot, **changes)) == [failure]


def test_an_unknown_signature_format_is_named_even_when_the_signature_matches(snapshot):
    assert svc.validate_decision_evidence_snapshot({**snapshot, "signature_version": 2}) == ["snapshot_signature_unsupported"]


def test_a_value_that_json_cannot_hold_is_a_failure_and_not_a_crash(snapshot):
    failures = svc.validate_decision_evidence_snapshot({**snapshot, "release_policy_inputs": {"risk_score": float("nan")}})
    assert failures == ["snapshot_body_not_canonical"]


def test_nothing_is_signed_without_a_key(monkeypatch):
    monkeypatch.setattr(settings, "APP_SECRET_KEY", "")
    with pytest.raises(RuntimeError, match="APP_SECRET_KEY is required to sign"):
        svc.build_decision_evidence_snapshot(_state(), {"status": "complete"})


@pytest.mark.parametrize(("part", "says"), [
    ("agent_contracts", "agent contracts exceed snapshot persistence bounds"),
    ("input_snapshot", "release policy inputs exceed snapshot persistence bounds"),
])
def test_evidence_that_does_not_fit_is_refused_and_never_cut(part, says):
    state, too_many = _state(), {"rows": list(range(20_001))}
    (state if part == "agent_contracts" else state["release_decision"])[part] = too_many
    with pytest.raises(ValueError, match=says):
        svc.build_decision_evidence_snapshot(state, {"status": "complete"})


# -- The stored copy --------------------------------------------------------------


@pytest.fixture
async def store(monkeypatch):
    """The evidence collection as one document, and the database rows that own it."""
    document = SimpleNamespace(value=None, damage={})

    class Collection:
        async def insert_one(self, value):
            document.value = {**value, **document.damage}

        async def find_one(self, query):
            stored = document.value
            return stored if stored and all(stored.get(key) == value for key, value in query.items()) else None

    monkeypatch.setattr(svc, "get_mongo_db", lambda: {svc.Collections.DECISION_EVIDENCE_SNAPSHOTS: Collection()})
    async with open_world() as maker:
        monkeypatch.setattr(svc, "AsyncSessionLocal", maker)
        project = await add_project(maker)
        run = await add_run(maker, project)
        pipeline = uuid.uuid4()
        async with maker() as db:
            db.add(AgentPipelineRun(id=pipeline, test_run_id=run, workflow_type="deep", status="completed"))
            await db.commit()
        document.state = {**_state(), "project_id": str(project), "test_run_id": str(run), "pipeline_run_id": str(pipeline)}
        document.ids = {key: document.state[key] for key in ("project_id", "test_run_id", "pipeline_run_id")}
        yield document


async def test_a_copy_that_was_damaged_while_it_was_stored_is_not_reported_as_kept(store):
    store.damage = {"signature_hmac_sha256": "0" * 64}
    with pytest.raises(svc.EvidenceSnapshotConflict, match="failed validation: snapshot_signature_mismatch"):
        await svc.persist_decision_evidence_snapshot(store.state, {"status": "complete"})


async def test_a_decision_without_evidence_is_not_found_and_a_stored_one_is_returned_as_it_was(store):
    with pytest.raises(LookupError, match="decision evidence snapshot not found"):
        await svc.load_decision_evidence_snapshot(**store.ids)

    kept = await svc.persist_decision_evidence_snapshot(store.state, {"status": "complete"})

    loaded = await svc.load_decision_evidence_snapshot(**store.ids)
    assert loaded["canonical_decision"] == {"status": "complete"}
    assert (kept["content_sha256"], kept["status"]) == (loaded["content_sha256"], "persisted")


@pytest.mark.parametrize("field", ["project_id", "test_run_id", "pipeline_run_id"])
@pytest.mark.parametrize("value", ["not-an-id", str(uuid.UUID(int=9))], ids=["unreadable", "somebody else's"])
async def test_evidence_is_only_read_through_the_run_that_owns_it(store, field, value):
    await svc.persist_decision_evidence_snapshot(store.state, {"status": "complete"})
    with pytest.raises(LookupError, match="snapshot identity"):
        await svc.load_decision_evidence_snapshot(**{**store.ids, field: value})


async def test_a_document_filed_under_another_project_is_not_returned(store):
    await svc.persist_decision_evidence_snapshot(store.state, {"status": "complete"})
    store.value = resigned(store.value, project_id=str(uuid.UUID(int=9)))
    with pytest.raises(LookupError, match="decision evidence snapshot not found"):
        await svc.load_decision_evidence_snapshot(**store.ids)
