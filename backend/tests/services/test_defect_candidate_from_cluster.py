"""The defect proposed for a failure cluster, and what promoting it stores (``defect_promotion_service``).

A person opens "Promote" on a cluster, reads the proposed ticket and confirms it. The proposal has to describe the cluster
the run page shows, be usable without a model, and call it a duplicate only when an OPEN defect of the same project is
one: a duplicate is stored as rejected and never reaches Jira. The parsing of the model's answer and the title comparison
are in ``test_defect_candidates_are_saved.py`` and ``test_defect_promotion_service.py``.
"""
from __future__ import annotations

import json
import uuid
from collections import defaultdict
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.models.postgres import (
    AgentMemoryEntry, AgentPipelineRun, AIAnalysis, DeepFinding, Defect, DefectCandidate, FailureCluster, ProjectActivityEvent,
)
from app.models.postgres import TestCase as CaseRow
from app.services import agent_memory_service, chroma_collections, run_intelligence_service
from app.services import defect_promotion_service as svc
from tests.agents.agent_sqlite import accept_str_uuids
from tests.integration_world_fakes import T0, add_project, add_run, open_world
from tests.session_factory_fakes import use_sessions

RELEASE = uuid.UUID(int=77)


@pytest.fixture
async def world(monkeypatch):
    """Two failures of one run, both diagnosed as a product bug at 95 %, in the cluster ``cl_1``.

    No model, no vector index and no remembered owner unless a test says so.
    """
    accept_str_uuids(monkeypatch)

    async def unreachable(*_args, **_kwargs):
        raise ConnectionError("not running")

    async def nothing_indexed(*_args):
        return []

    async def threshold():
        return 80, "env_default"

    monkeypatch.setattr(svc, "get_llm", unreachable)
    monkeypatch.setattr(agent_memory_service, "_query_similar_vectors", nothing_indexed)
    monkeypatch.setattr("app.services.storage_config_service.get_effective_storage_config", unreachable)
    monkeypatch.setattr("app.services.confidence_gate.resolve_confidence_threshold", threshold)
    async with open_world() as maker:
        project = await add_project(maker)
        run = await add_run(maker, project, {"pay": ("FAILED", "x"), "cart": ("FAILED", "y")}, primary_release_id=RELEASE)
        async with maker() as db:
            tests = dict((await db.execute(select(CaseRow.test_fingerprint, CaseRow.id))).all())
            db.add_all(AIAnalysis(
                test_case_id=tests[name], failure_category="PRODUCT_BUG", confidence_score=95, is_flaky=False,
                root_cause_summary=f"{name}: the gateway drops the session",
                evidence_references=[{"source": "splunk", "excerpt": f"{name} 504"}]) for name in ("pay", "cart"))
            db.add(cluster(run, members=[tests["pay"], tests["cart"]]))
            db.add(DeepFinding(test_run_id=run, cluster_id="cl_1", created_at=T0,
                               evidence=[{"source": "ocp", "excerpt": "OOMKilled"}, {"source": "git"}]))
            await db.commit()
        yield SimpleNamespace(maker=maker, project=project, run=run, tests=tests)


def cluster(run: uuid.UUID, label="Checkout times out", members=(), **fields) -> FailureCluster:
    return FailureCluster(**{"test_run_id": run, "cluster_id": "cl_1", "label": label, "size": len(members), "created_at": T0,
                             "representative_error": "E" * 400, "member_test_ids": [str(m) for m in members], **fields})


async def save(world, *rows) -> None:
    async with world.maker() as db:
        db.add_all(rows)
        await db.commit()


async def propose(world, cluster_id="cl_1", run=None) -> dict:
    async with world.maker() as db:
        return await svc.get_defect_candidate(str(run or world.run), cluster_id, db)


async def promote(world, **request) -> dict:
    async with world.maker() as db:
        stored = await svc.promote_cluster(str(world.run), "cl_1", str(world.project), {
            "title": "Checkout times out", "description": "d", "severity": "LOW", "component": "cart", "owner_team": "Payments",
            "labels": ["x"], **request}, db)
        await db.commit()
    return stored


def model(monkeypatch, answer: dict) -> list[str]:
    asked: list[str] = []

    async def ainvoke(prompt):
        asked.append(prompt)
        return SimpleNamespace(content=f"Here it is:\n```json\n{json.dumps(answer)}\n```")

    async def get_llm(**_kwargs):
        return SimpleNamespace(ainvoke=ainvoke)

    monkeypatch.setattr(svc, "get_llm", get_llm)
    return asked


def defect(world, title: str, status="OPEN", minutes=0, **fields) -> Defect:
    return Defect(**{"id": uuid.uuid4(), "project_id": world.project, "title": title, "resolution_status": status,
                     "is_duplicate": False, "created_at": T0 + timedelta(minutes=minutes), **fields})


# -- The proposal -------------------------------------------------------------------


async def test_without_a_model_the_proposal_still_describes_the_cluster_and_its_evidence(world):
    proposal = await propose(world)

    assert (proposal["title"], proposal["owner_team"], proposal["component"]) == ("Checkout times out", "Unknown", "Unknown")
    assert proposal["description"] == "Failure cluster 'Checkout times out' with 2 failures."
    assert (proposal["failure_category"], proposal["member_count"], proposal["duplicate_detected"]) == ("PRODUCT_BUG", 2, False)
    evidence = proposal["evidence_bundle"]
    assert sorted(evidence["stack_traces"]) == ["[splunk] cart 504", "[splunk] pay 504"]
    assert (evidence["log_anomalies"], evidence["data_sources"]) == (["[ocp] OOMKilled", "git"], ["git", "ocp", "splunk"])
    assert proposal["composite_score"] == pytest.approx(46.45, abs=0.06), "0 to 100, from the weights of the scoring model"
    assert proposal["criticality_scores"]["user_impact"] == 86


async def test_the_model_reads_this_clusters_findings_and_its_words_are_proposed(world, monkeypatch):
    asked = model(monkeypatch, {"title": "Gateway drops the session", "severity": "CRITICAL", "component": "gateway", "labels": ["pay"]})

    proposal = await propose(world)

    assert (proposal["title"], proposal["severity"], proposal["component"], proposal["labels"]) == (
        "Gateway drops the session", "CRITICAL", "gateway", ["pay"])
    (prompt,) = asked
    assert all(part in prompt for part in ("Checkout times out", "pay: the gateway drops the session", "PRODUCT_BUG", "cart 504"))
    assert "E" * 300 in prompt and "E" * 301 not in prompt


async def test_a_cluster_nobody_analysed_is_proposed_without_a_category(world):
    await save(world, cluster(world.run, "Login is blank", cluster_id="cl_2"))
    proposal = await propose(world, "cl_2")
    assert (proposal["title"], proposal["failure_category"], proposal["composite_score"], proposal["member_count"]) == (
        "Login is blank", "UNKNOWN", 0, 0)
    assert proposal["evidence_bundle"] == {"stack_traces": [], "log_anomalies": [], "data_sources": []}


async def test_after_a_second_analysis_the_proposal_is_about_the_newest_clusters(world):
    again, other = uuid.uuid4(), await add_run(world.maker, world.project, minutes=30)
    await save(world, AgentPipelineRun(id=again, test_run_id=world.run, workflow_type="deep"),
               cluster(world.run, "Session is lost", pipeline_run_id=again, created_at=T0 + timedelta(minutes=5)),
               cluster(other, "Another run", created_at=T0 + timedelta(minutes=30)),
               DeepFinding(test_run_id=world.run, cluster_id="cl_1", evidence=[{"source": "k8s"}], created_at=T0 + timedelta(minutes=5)))
    proposal = await propose(world)
    assert (proposal["title"], proposal["evidence_bundle"]["log_anomalies"]) == ("Session is lost", ["k8s"])


async def test_a_cluster_or_run_that_does_not_exist_is_refused_by_name(world):
    for cluster_id, run in (("cl_9", world.run), ("cl_1", uuid.uuid4())):
        with pytest.raises(ValueError, match=f"Cluster {cluster_id} not found"):
            await propose(world, cluster_id, run)


# -- Who should get it ----------------------------------------------------------------


def remembered(world, team="Payments", service="checkout-api", **fields) -> AgentMemoryEntry:
    return AgentMemoryEntry(**{"project_id": world.project, "run_id": world.run, "entity_type": "ownership", "entity_id": "cl_1",
                               "payload": {"ownership": {"team_name": team, "service_name": service}}, "created_at": T0, **fields})


async def test_the_remembered_owner_fills_only_what_the_model_left_open(world, monkeypatch):
    stranger = await add_project(world.maker, "Theirs")
    await save(world, remembered(world, "Rivals", "rivals-api", project_id=stranger))
    assert (await propose(world))["owner_team"] == "Unknown", "another project's memory"

    await save(world, remembered(world))
    proposal = await propose(world)
    assert (proposal["owner_team"], proposal["component"]) == ("Payments", "checkout-api")
    model(monkeypatch, {"component": "gateway", "owner_team": "Unknown"})
    proposal = await propose(world)
    assert (proposal["owner_team"], proposal["component"]) == ("Payments", "gateway")
    model(monkeypatch, {"component": "", "owner_team": "Platform"})
    proposal = await propose(world)
    assert (proposal["owner_team"], proposal["component"]) == ("Platform", "checkout-api")


async def test_the_owner_a_person_confirmed_is_not_replaced_by_the_remembered_one(world):
    await save(world, remembered(world))
    answer = await promote(world, owner_team="Platform", component="gateway")
    assert (answer["owner_team"], answer["component"]) == ("Platform", "gateway")


@pytest.mark.parametrize("answer", [None, {"ownership": ["Payments"]}, ConnectionError("memory is down")], ids=["none", "unreadable", "down"])
async def test_a_memory_that_does_not_help_leaves_the_owner_unknown(world, monkeypatch, answer):
    async def recall(*_args, **_kwargs):
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(agent_memory_service, "resolve_ownership_from_memory", recall)
    assert (await propose(world))["owner_team"] == "Unknown"
    assert (await promote(world, owner_team="Unknown"))["owner_team"] == "Unknown"


# -- Is it filed already? ----------------------------------------------------------------


async def test_only_an_open_defect_of_this_project_with_a_similar_title_is_the_duplicate(world):
    stranger = await add_project(world.maker, "Theirs")
    title = "Checkout times out"
    await save(world, defect(world, title, project_id=stranger), defect(world, title, "RESOLVED"), defect(world, title, "INVALID"),
               defect(world, title, is_duplicate=True), defect(world, "Login page is blank"))
    assert (await propose(world))["duplicate_defect_id"] is None

    old, new = defect(world, title + "!", "IN_PROGRESS", minutes=1), defect(world, title + "?", minutes=2)
    await save(world, old, new)
    proposal = await propose(world)
    assert (proposal["duplicate_detected"], proposal["duplicate_defect_id"]) == (True, str(new.id))


class VectorIndex:
    """One collection per name. Like the real one it keeps what it was given until somebody deletes it."""

    def __init__(self) -> None:
        self.collections: dict[str, dict[str, str]] = defaultdict(dict)
        self.distance = {}

    def get_or_create_collection(self, name, **_options):
        stored = self.collections[name]

        def query(*, query_texts, n_results=1, **_options):
            ranked = sorted((0.0 if text == query_texts[0] else self.distance.get(text, 1.0), key) for key, text in stored.items())
            return {"ids": [[key for _, key in ranked[:n_results]]], "distances": [[far for far, _ in ranked[:n_results]]]}

        return SimpleNamespace(
            query=query, upsert=lambda ids, documents: stored.update(zip(ids, documents)),
            get=lambda **_: {"ids": list(stored), "documents": list(stored.values())},
            delete=lambda ids, **_: [stored.pop(key, None) for key in ids])


@pytest.fixture
def index(monkeypatch):
    pytest.importorskip("chromadb")
    found = VectorIndex()

    async def config():
        return {"chroma_host": "vectors", "chroma_port": 8000}

    async def collection(family, project_id=None):
        return SimpleNamespace(name=f"{family}_{project_id}", create_kwargs=dict)

    monkeypatch.setattr("app.services.storage_config_service.get_effective_storage_config", config)
    monkeypatch.setattr(chroma_collections, "resolve", collection)
    monkeypatch.setattr("app.db.chroma.get_chroma_client", lambda **_server: found)
    return found


@pytest.mark.parametrize(("distance", "is_one"), [(0.39, True), (0.4, False)])
async def test_the_index_recognises_a_defect_in_other_words_only_when_it_is_close(world, index, distance, is_one):
    same = defect(world, "Payment gateway loses the session")
    await save(world, same, defect(world, "Login page is blank", minutes=1), defect(world, None, minutes=2))
    index.distance["Payment gateway loses the session"] = distance
    proposal = await propose(world)
    assert (proposal["duplicate_detected"], proposal["duplicate_defect_id"]) == (is_one, str(same.id) if is_one else None)
    assert len(index.collections[f"open_defects_{world.project}"]) == 2, "a defect without a title has nothing to index"


async def test_a_failure_that_comes_back_is_not_a_duplicate_of_its_fixed_defect(world, index):
    """The search keeps every defect it ever saw."""
    fixed = defect(world, "Checkout times out")
    await save(world, fixed, defect(world, "Login page is blank"))
    assert (await propose(world))["duplicate_defect_id"] == str(fixed.id)
    async with world.maker() as db:
        (await db.get(Defect, fixed.id)).resolution_status = "RESOLVED"
        await db.commit()

    proposal = await propose(world)

    assert (proposal["duplicate_detected"], proposal["duplicate_defect_id"]) == (False, None)


async def test_an_open_defect_is_found_behind_the_fixed_ones(world, index):
    """Only the nearest entry was looked at, and every fixed defect with that title stayed nearer than the open one."""
    still_open = defect(world, "Payment gateway loses the session")
    fixed = [defect(world, f"Checkout times out, take {n}", "RESOLVED") for n in range(12)]
    await save(world, still_open, *fixed)
    stored = index.collections[f"open_defects_{world.project}"]
    stored.update({str(row.id): row.title for row in fixed})
    index.distance.update({**{row.title: 0.1 for row in fixed}, still_open.title: 0.2})

    proposal = await propose(world)

    assert (proposal["duplicate_detected"], proposal["duplicate_defect_id"]) == (True, str(still_open.id))
    assert len(stored) == 3, "ten of the twelve fixed ones left the index on the way"


@pytest.mark.parametrize("remembered_as", ["open", "fixed since", "a proposal that never became a defect"])
async def test_a_remembered_defect_is_the_duplicate_only_while_it_is_open(world, monkeypatch, remembered_as):
    """A memory keeps the status it had when it was written; when it no longer helps, the open defects are compared."""
    known = defect(world, "Gateway drops the session", "OPEN" if remembered_as == "open" else "RESOLVED")
    similar = defect(world, "Checkout times out!", minutes=1)
    await save(world, known, similar)

    async def recall(*_args, **_kwargs):
        return {"found": True, "duplicate_defect_id": "cl_7" if remembered_as.startswith("a proposal") else str(known.id)}

    monkeypatch.setattr(agent_memory_service, "find_duplicate_defect_memory", recall)
    expected = known if remembered_as == "open" else similar
    assert (await propose(world))["duplicate_defect_id"] == str(expected.id)


# -- Promoting it --------------------------------------------------------------------------


async def test_a_promotion_keeps_what_was_confirmed_and_where_it_came_from(world):
    await save(world, remembered(world))
    answer = await promote(world, title="Gateway drops the session", severity="HIGH", owner_team="", component=None)

    async with world.maker() as db:
        (row,) = (await db.execute(select(Defect))).scalars().all()
        events = (await db.execute(select(ProjectActivityEvent))).scalars().all()
    assert (answer["defect_id"], answer["owner_team"], answer["component"]) == (str(row.id), "Payments", "checkout-api")
    assert (row.title, row.severity, row.owner_team, row.component) == ("Gateway drops the session", "HIGH", "Payments", "checkout-api")
    assert (row.test_case_id, row.release_id, row.failure_category) == (world.tests["pay"], RELEASE, "PRODUCT_BUG")
    assert row.evidence_bundle["data_sources"] == ["git", "ocp", "splunk"]
    assert (row.approval_status, answer["requires_approval"]) == ("pending_review", True)
    assert (row.policy_evaluation["source_run_id"], row.policy_evaluation["jira_project_key"]) == (str(world.run), None)
    assert events == [], "a promotion that waits for approval has not happened yet"


async def test_a_member_that_was_deleted_since_does_not_stop_the_promotion(world):
    async with world.maker() as db:
        (await db.execute(select(FailureCluster))).scalars().one().member_test_ids = [str(uuid.uuid4())]
        await db.commit()
    await promote(world)
    async with world.maker() as db:
        (row,) = (await db.execute(select(Defect))).scalars().all()
    assert (row.test_case_id, row.failure_category) == (None, None)


async def test_a_duplicate_is_stored_as_rejected_with_the_open_defect_it_repeats(world):
    first = defect(world, "Checkout times out")
    await save(world, first)
    answer = await promote(world)
    async with world.maker() as db:
        row = await db.get(Defect, uuid.UUID(answer["defect_id"]))
    assert (row.approval_status, row.is_duplicate, row.duplicate_of) == ("rejected", True, first.id)
    assert answer["policy_reasons"] == ["Duplicate defect detected — promotion blocked"]


@pytest.mark.parametrize(("sure", "status"), [(95, "approved"), (79, "pending_review")])
async def test_a_sure_diagnosis_is_not_held_back_for_low_confidence(world, sure, status):
    """The risk of a defect was read as how sure the AI is of it."""
    async with world.maker() as db:
        for analysis in (await db.execute(select(AIAnalysis))).scalars():
            analysis.confidence_score = sure
        await db.commit()

    answer = await promote(world, severity="LOW")

    async with world.maker() as db:
        row = await db.get(Defect, uuid.UUID(answer["defect_id"]))
    assert (row.ai_confidence_score, row.approval_status, bool(answer["policy_reasons"])) == (sure, status, sure == 79)


async def test_the_runs_report_shows_a_proposal_with_a_confidence_of_at_most_100(world, monkeypatch):
    """A score from 0 to 100 was multiplied by 100."""
    use_sessions(monkeypatch, world.maker)
    (saved,) = await run_intelligence_service._build_and_persist_defect_candidates(world.run, [{"cluster_id": "cl_1", "label": "x"}])
    async with world.maker() as db:
        (row,) = (await db.execute(select(DefectCandidate))).scalars().all()
    read_again = run_intelligence_service._serialize_persisted_candidate(row)
    assert [(shown["label"], shown["confidence"]) for shown in (saved, read_again)] == [("Checkout times out", 95)] * 2
