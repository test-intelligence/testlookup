"""What a retention purge and a person's erasure remove outside the run tables, and what they must leave.

A purge takes the deleted runs out of the search index and the caches, and keeps the evidence that a published
report cites. An erasure removes every stored export that carries the person. The purge runs on the retention
tests' recording session with small stores behind it; the erasure runs on real job rows.
"""
from __future__ import annotations

import fnmatch
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app.agents.decision_report_agent import build_decision_intelligence
from app.models.postgres import ProjectDataJob, SubjectRightsJob
from app.services import chroma_collections, retention_service, semantic_cache, semantic_search
from app.services.retention_service import run_purge
from app.services.subject_erasure_service import run_object_phase
from app.services.subject_export_service import ExportObjectsRemaining
from tests.agents.agent_sqlite import sqlite_sessions
from tests.regression.test_search_index_purge_runs import _Collection as SearchIndex
from tests.test_retention_purge import NOW, PROJECT_ID, _FakeCollection, _purge_fixture
from tests.test_subject_erasure_project_exports import _members_export, _Store

DAY = timedelta(days=1)
OTHER_PROJECT = uuid.uuid4()

# ── the search index and the caches of a purged project ──────────────────────


class AnalysisCache:
    """A project's cached analyses by similarity: entry id -> when it was cached."""

    def __init__(self, **entries):
        self.entries = entries

    def get(self, include=None):
        return {"ids": list(self.entries), "metadatas": [{"cached_at": at.isoformat()} for at in self.entries.values()]}

    def delete(self, ids):
        for entry in ids:
            del self.entries[entry]


class Keys:
    """The Redis side of the analysis cache."""

    def __init__(self, *keys):
        self.keys = set(keys)

    async def scan_iter(self, match):
        for key in fnmatch.filter(sorted(self.keys), match):
            yield key

    async def delete(self, *keys):
        self.keys -= set(keys)


@pytest.fixture
def stores(monkeypatch):
    """A project with a run that is purged and one that only loses its raw events, and another project beside it."""
    db, mongo, storage, events = _purge_fixture(run_ages_days=(3000, 100))
    db.project = True  # the project's is_active, as the purge reads it back
    old, kept = (str(run_id) for run_id, _prefix, _created in db.run_rows)
    index = SearchIndex({
        "old-1": {"project_id": str(PROJECT_ID), "test_run_id": old},
        "old-2": {"project_id": str(PROJECT_ID), "test_run_id": old},
        "kept": {"project_id": str(PROJECT_ID), "test_run_id": kept},
        "foreign": {"project_id": str(OTHER_PROJECT), "test_run_id": old},
    })
    # Raw events are kept for 90 days and artifacts for 180: a cached analysis goes with the raw events.
    cache = AnalysisCache(stale=NOW - 91 * DAY, fresh=NOW - 89 * DAY)
    keys = Keys(f"analysis:a:proj:{PROJECT_ID}", f"analysis:b:proj:{OTHER_PROJECT}")
    monkeypatch.setattr(retention_service, "get_mongo_db", lambda: mongo)
    monkeypatch.setattr(retention_service, "get_storage_provider", lambda: storage)
    monkeypatch.setattr(semantic_search, "_get_or_create_collection", AsyncMock(return_value=index))
    monkeypatch.setattr(semantic_cache, "_get_or_create_collection", AsyncMock(return_value=cache))
    monkeypatch.setattr("app.db.redis_client.get_redis", lambda: keys)
    monkeypatch.setattr(chroma_collections, "current_generations", AsyncMock(
        return_value=chroma_collections.Generations(chroma_collections.LEGACY_GENERATION, None, ())))
    return SimpleNamespace(db=db, mongo=mongo, events=events, index=index, cache=cache, keys=keys)


async def _purge(stores, mode):
    return await run_purge(stores.db, project_id=PROJECT_ID, mode=mode, now=NOW)


@pytest.mark.parametrize(
    ("active", "left"),
    [(True, {"kept", "foreign"}), (False, {"foreign"})],
    ids=["an active project loses its purged runs", "a deleted project loses everything"],
)
async def test_the_search_index_forgets_what_the_purge_deletes(stores, active, left):
    stores.db.project = active
    going = len(stores.index.ids() - left)

    preview = await _purge(stores, "preview")
    assert preview["candidates"]["search_index_documents"] == going
    assert stores.index.ids() == {"old-1", "old-2", "kept", "foreign"}

    done = await _purge(stores, "execute")
    assert done["counts"]["search_index"] == {"documents_deleted": going}
    assert stores.index.ids() == left


async def test_cached_analyses_leave_with_the_raw_events_they_were_made_from(stores):
    preview = await _purge(stores, "preview")
    assert preview["candidates"]["analysis_cache_entries"] == 2
    assert (set(stores.cache.entries), len(stores.keys.keys)) == ({"stale", "fresh"}, 2)

    done = await _purge(stores, "execute")
    assert done["counts"]["analysis_cache"] == {"redis": 1, "semantic": 1}
    assert set(stores.cache.entries) == {"fresh"}
    assert stores.keys.keys == {f"analysis:b:proj:{OTHER_PROJECT}"}


async def test_a_vector_store_outage_reads_as_not_measured_and_does_not_stop_the_purge(stores, monkeypatch):
    down = AsyncMock(side_effect=ConnectionError("the vector store is down"))
    monkeypatch.setattr(semantic_search, "_get_or_create_collection", down)
    monkeypatch.setattr(semantic_cache, "_get_or_create_collection", down)

    preview = await _purge(stores, "preview")
    # Zero would tell the administrator that there is nothing to delete there.
    assert preview["unmeasured"] == ["analysis_cache_entries", "search_index_documents"]
    assert preview["candidates"]["search_index_documents"] is None
    assert preview["candidates"]["analysis_cache_entries"] is None

    done = await _purge(stores, "execute")
    assert done["counts"]["search_index"] == {"documents_deleted": None}
    assert done["counts"]["analysis_cache"] == {"redis": 1, "semantic": None}
    assert ("pg_delete", "test_runs") in stores.events


@pytest.mark.parametrize("mode", ["Execute", "dry-run", ""])
async def test_a_mode_the_purge_does_not_know_is_refused_before_anything_is_deleted(stores, mode):
    with pytest.raises(ValueError, match="Unknown purge mode"):
        await _purge(stores, mode)

    assert stores.events == []
    assert stores.index.ids() == {"old-1", "old-2", "kept", "foreign"}


# ── evidence that a published report cites ───────────────────────────────────


class Reports(_FakeCollection):
    """The decision reports, found by the equality filters that the purge uses."""

    def __init__(self, stores, *bodies):
        super().__init__("decision_reports", stores.events)
        self.documents = [
            {"project_id": str(PROJECT_ID), "status": "published", "decision_intelligence": body, "verification": {}}
            for body in bodies
        ]

    def find(self, query, projection=None):
        found = [doc for doc in self.documents if all(doc.get(key) == value for key, value in query.items())]

        async def to_list(length=None):
            return found[:length]

        return SimpleNamespace(to_list=to_list)


async def _evidence_deleted(stores, artifacts, *reports) -> set:
    """The evidence rows a purge deletes when all of ``artifacts`` are past their window."""
    stores.db.evidence_rows = list(artifacts)
    stores.mongo.collections["decision_reports"] = Reports(stores, *reports)
    await _purge(stores, "execute")
    return {
        row_id
        for statement in stores.db.delete_stmts if statement.table.name == "evidence_artifacts"
        for row_id in statement.compile().params["id_1"]
    }


def _pipeline_report(artifact) -> dict:
    """The report that the decision pipeline itself writes about a run with one captured observation."""
    run, pipeline = str(uuid.uuid4()), str(uuid.uuid4())
    captured = {
        "schema_version": 2, "artifact_id": str(artifact), "evidence_id": "e" * 64, "kind": "tool_observation",
        "source": "fetch_logs", "excerpt": "connection refused", "checksum_sha256": "c" * 64, "freshness": "current_run",
        "sensitivity": "restricted", "uri_or_ref": None, "producer_pipeline_run_id": pipeline,
        "authorization_status": "tenant_run_pipeline_verified",
        "scope": {"project_id": str(PROJECT_ID), "test_run_id": run, "test_case_id": str(uuid.uuid4())},
    }
    return build_decision_intelligence({
        "project_id": str(PROJECT_ID), "test_run_id": run, "pipeline_run_id": pipeline,
        "total_tests": 3, "passed_tests": 2, "failed_tests": 1, "authorized_evidence_artifacts": [captured],
    })


async def test_evidence_that_a_report_names_outlives_its_window_and_the_rest_goes(stores):
    named, listed, loose = (uuid.uuid4() for _ in range(3))
    reports = [{"evidence": [{"artifact_id": str(named)}]}, {"claims": [{"evidence_ids": [str(listed)]}]}]

    assert await _evidence_deleted(stores, [named, listed, loose], *reports) == {loose}

    preview = await _purge(stores, "preview")
    assert preview["candidates"]["evidence_artifact_rows"] == 1


def test_the_pipelines_report_cites_captured_evidence_by_its_type_and_id():
    artifact = uuid.uuid4()

    cited = [ref for claim in _pipeline_report(artifact)["claims"] for ref in claim["evidence"] if ref["type"] == "artifact"]

    assert [(ref["id"], ref["evidence_id"]) for ref in cited] == [(str(artifact), "e" * 64)]


@pytest.mark.xfail(strict=True, reason=(
    "BUG retention_service.py:1029 - a pipeline report cites evidence as {'type': 'artifact', 'id': ...}; the purge "
    "looks for artifact_id, evidence_id (a hash there) and evidence_ids only, so it deletes what the report cites"))
async def test_evidence_that_the_pipelines_own_report_cites_outlives_its_window(stores):
    artifact = uuid.uuid4()

    assert await _evidence_deleted(stores, [artifact], _pipeline_report(artifact)) == set()


@pytest.mark.xfail(strict=True, reason=(
    "BUG retention_service.py:1022-1026 - the scan stops at 500 cited artifacts or 100 000 report nodes and the "
    "purge then deletes the cited evidence that it did not get to"))
@pytest.mark.parametrize("many", ["cited artifacts", "large newer reports"])
async def test_cited_evidence_is_kept_however_much_the_reports_hold(stores, many):
    if many == "cited artifacts":
        artifacts = [uuid.uuid4() for _ in range(501)]
        newer = []
    else:
        artifacts = [uuid.uuid4()]
        newer = [{"failure_clusters": [{"members": []} for _ in range(500)]} for _ in range(101)]
    cited = [{"evidence": [{"artifact_id": str(artifact)}]} for artifact in artifacts]

    assert await _evidence_deleted(stores, artifacts, *cited, *newer) == set()


# ── the stored exports of an erased person ───────────────────────────────────


class Archive(_Store):
    """Object storage that can refuse to delete one key."""

    refuses = None

    async def delete_object(self, key, bucket=None):
        if key == self.refuses:
            raise ConnectionError("the delete timed out")
        await super().delete_object(key, bucket)


@pytest.fixture
async def erasure():
    """A person with two exports of their own and a project export that lists them, beside a colleague's exports."""
    person, colleague = uuid.uuid4(), uuid.uuid4()
    archive = Archive({
        "subject-exports/person.zip": b"personal data", "subject-exports/half.zip": b"personal data",
        "subject-exports/colleague.zip": b"personal data",
        "project-exports/listed.zip": _members_export(person, colleague),
        "project-exports/unlisted.zip": _members_export(uuid.uuid4(), colleague),
    })
    at = datetime(2026, 8, 1, tzinfo=timezone.utc)
    async with sqlite_sessions(SubjectRightsJob, ProjectDataJob) as sessions:
        async with sessions() as db:
            job = SubjectRightsJob(kind="erasure", status="running", source="admin", subject_user_id=person, requested_at=at)
            exports = {
                name: SubjectRightsJob(kind="export", status=status, source="self", subject_user_id=owner,
                                       storage_key=f"subject-exports/{name}.zip", requested_at=at)
                # A failed export may have left its file behind.
                for name, status, owner in (("person", "succeeded", person), ("half", "failed", person),
                                            ("colleague", "succeeded", colleague))
            }
            exports |= {
                name: ProjectDataJob(kind="export", status="succeeded", requested_at=at,
                                     storage_key=f"project-exports/{name}.zip")
                for name in ("listed", "unlisted")
            }
            db.add_all([job, *exports.values()])
            await db.commit()
        yield SimpleNamespace(
            sessions=sessions, archive=archive, job=job.id, exports={name: (type(row), row.id) for name, row in exports.items()})


async def _erase(erasure, job_id=None):
    """The object phase as the worker runs it: committed when it returns, rolled back when it raises."""
    async with erasure.sessions() as db:
        counts = await run_object_phase(db, erasure.archive, job_id=job_id or erasure.job)
        await db.commit()
    return counts["objects:subject-exports/"], counts["objects:project-exports/"]


async def _exports(erasure) -> dict:
    """Every export's status and stored file, as the database has them."""
    async with erasure.sessions() as db:
        return {
            name: tuple((await db.execute(select(job.status, job.storage_key).where(job.id == job_id))).one())
            for name, (job, job_id) in erasure.exports.items()
        }


ERASED = {
    "person": ("expired", None), "half": ("failed", None), "listed": ("expired", None),
    "colleague": ("succeeded", "subject-exports/colleague.zip"),
    "unlisted": ("succeeded", "project-exports/unlisted.zip"),
}


async def test_an_erasure_removes_the_persons_exports_and_every_project_export_that_lists_them(erasure):
    assert await _erase(erasure) == (2, 1)

    assert await _exports(erasure) == ERASED
    assert set(erasure.archive.objects) == {"subject-exports/colleague.zip", "project-exports/unlisted.zip"}
    # The worker may run the phase again after a crash.
    assert await _erase(erasure) == (0, 0)
    assert await _exports(erasure) == ERASED


@pytest.mark.parametrize(
    ("name", "refused", "error"),
    [("person", "subject-exports/person.zip", ExportObjectsRemaining), ("listed", "project-exports/listed.zip", ConnectionError)],
)
async def test_an_export_that_storage_does_not_give_up_keeps_the_erasure_open(erasure, name, refused, error):
    erasure.archive.refuses = refused

    with pytest.raises(error):
        await _erase(erasure)
    # Its row still points at the file, so the next run finds it.
    assert refused in erasure.archive.objects
    assert (await _exports(erasure))[name] == ("succeeded", refused)

    erasure.archive.refuses = None
    await _erase(erasure)
    assert refused not in erasure.archive.objects
    assert await _exports(erasure) == ERASED


@pytest.mark.parametrize("which", ["unknown", "an export"])
async def test_only_an_erasure_job_removes_exports(erasure, which):
    with pytest.raises(LookupError):
        await _erase(erasure, uuid.uuid4() if which == "unknown" else erasure.exports["person"][1])

    assert len(erasure.archive.objects) == 5
    assert erasure.archive.deleted == []
