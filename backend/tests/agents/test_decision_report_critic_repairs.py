"""The last check of a decision report: what the critic puts right, what it refuses, and what stays stored for the reader.

Real: the critic, the report builder, the publication service and the summary document. Replaced: MongoDB (in memory, with
``$set``), the run rows (SQLite), and the two hand-offs after a publication. ``test_decision_report_critic_agent.py``
covers tampered metrics, release decisions and contracts.
"""
from __future__ import annotations

import uuid
from copy import deepcopy
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import delete

from app.agents import decision_report_critic_agent as module
from app.agents.decision_report_agent import (
    DECISION_REPORT_SCHEMA_VERSION,
    build_decision_intelligence,
    compute_decision_evidence_hash,
)
from app.agents.decision_report_critic_agent import evaluate_decision_report, review_and_repair_decision_report
from app.db.mongo import Collections
from app.models import postgres as m
from app.services.run_evidence_bundle import build_run_evidence_bundle
from app.services.run_verdict import ai_recommendation_of
from tests.agents.agent_sqlite import accept_str_uuids, sqlite_sessions
from tests.fakes.fake_ai_history_store import FakeCollection, FakeMongo, MongoDown
from tests.session_factory_fakes import use_sessions
from tests.test_decision_report_critic_agent import _state

RUN, FIRST, SECOND, PROJECT = (str(uuid.UUID(int=n)) for n in (0x71, 0x72, 0x73, 0x74))


def failed(checks: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {check["name"]: check["detail"] for check in checks if check["status"] == "fail"}


# ── what is put right ────────────────────────────────────────────────────────


def test_a_draft_that_hid_a_failed_specialist_is_put_right_and_says_so():
    state = _state(stage_errors={"log_intelligence": "boom"})
    draft = build_decision_intelligence(state)
    assert draft["status"] == "degraded"
    draft.update(schema_version=99, status="complete")
    draft["quality_review"]["missing_or_failed_specialists"] = []
    given = deepcopy(draft)
    final = review_and_repair_decision_report(state, draft)
    assert (final["schema_version"], final["status"]) == (DECISION_REPORT_SCHEMA_VERSION, "degraded")
    assert final["quality_review"]["missing_or_failed_specialists"] == ["log_intelligence"]
    assert {"reset_schema_version", "restore_specialist_gap_disclosure", "restore_evidence_status"} <= set(
        final["verification"]["repairs"])
    assert final["verification"]["status"] == "passed" and final["quality_review"]["requires_human_review"] is True
    assert draft == given, "the draft itself is evidence"


def test_a_finding_about_a_group_the_report_does_not_have_is_named():
    state = _state()
    draft = build_decision_intelligence(state)
    draft["deep_findings"]["c7"] = {"root_cause": "made up"}
    assert failed(evaluate_decision_report(state, draft))["referential_integrity"] == {
        "invalid_references": {"deep_findings": ["c7"]}}


def test_a_run_without_failures_may_still_name_its_flaky_tests():
    state = _state(failed_test_ids=[], analyses={}, failure_clusters=[],
                   test_run_data={"total_tests": 3, "passed_tests": 3, "failed_tests": 0, "pass_rate": 100.0},
                   release_decision={"recommendation": "GO", "risk_score": 5}, structured_summary={})
    assert failed(evaluate_decision_report(state, state["decision_intelligence"])) == {}
    final = review_and_repair_decision_report(state, state["decision_intelligence"])
    assert (final["verification"]["repairs"], final["flaky_findings"]) == ([], [{"test_case_id": "a"}])


# ── what is refused ──────────────────────────────────────────────────────────


def test_frozen_evidence_about_tests_the_run_does_not_have_is_cut_and_never_passes():
    state = _state(
        failure_clusters=[{"cluster_id": "c1", "member_test_ids": ["a", "b"]}, {"cluster_id": "c2", "member_test_ids": ["a", "zz"]},
                          {"cluster_id": "c9", "member_test_ids": ["x", "y"]}],
        deep_findings={"c1": {"root_cause": "real"}, "c9": {"root_cause": "of nobody"}},
        contract_findings={"status": "completed", "violations": [{"test_case_id": "a"}, {"test_case_id": "x"}, {"rule": "general"}]},
        flaky_findings=[{"test_case_id": "a"}, {"test_case_id": "x"}],
    )
    final = review_and_repair_decision_report(state, build_decision_intelligence(state))
    assert [(group["cluster_id"], group["member_test_ids"]) for group in final["failure_clusters"]] == [
        ("c1", ["a", "b"]), ("c2", ["a"])]
    assert set(final["deep_findings"]) == {"c1"} and final["flaky_findings"] == [{"test_case_id": "a"}]
    assert final["contract_findings"]["violations"] == [{"test_case_id": "a"}, {"rule": "general"}]
    assert (final["verification"]["status"], final["status"]) == ("failed", "degraded")
    assert final["quality_review"]["requires_human_review"] is True
    assert final["evidence_bundle_sha256"] == compute_decision_evidence_hash(final)


def test_a_finished_step_that_left_no_record_is_missing_and_not_malformed():
    state = _state()
    state["agent_contracts"]["release_risk"] = {}
    final = review_and_repair_decision_report(state, state["decision_intelligence"])
    assert final["verification"]["unresolved_failures"] == ["completed_agent_contracts_present"]
    state["skipped_stages"] = ["release_risk"]
    assert review_and_repair_decision_report(state, state["decision_intelligence"])["verification"]["status"] == "passed"


@pytest.mark.parametrize(("cited", "verdict"), [("obs-1", "passed"), ("log-9", "passed"), ("obs-404", "failed")])
def test_a_claim_must_rest_on_evidence_that_was_authorized_for_the_run(cited, verdict):
    state = _state()
    decision = build_decision_intelligence(state)
    draft = {**decision, "claims": [{"claim_id": "fact.log", "kind": "fact", "evidence": [{"type": "artifact", "id": cited}]}]}
    evidence = [{"artifact_id": "obs-1"}, {"evidence_id": "log-9"}]
    final = module._attach_durable_verification(
        draft, authority_state=state, authoritative_decision=decision, snapshot_metadata={"content_sha256": "s" * 64},
        snapshot={"schema_version": 3, "content_sha256": "s" * 64,
                  "run_evidence_bundle": {**build_run_evidence_bundle(state), "evidence_refs": evidence}},
        policy_replay={"status": "passed"}, release_record={"status": "passed"})
    refused = failed(final["verification"]["checks"])
    assert final["verification"]["status"] == verdict and set(refused) == (
        {"report_level_quality_evaluation"} if verdict == "failed" else set())


# ── what is stored ───────────────────────────────────────────────────────────


class Shelf(FakeCollection):
    """Applies ``$set``, and takes no write while its name is in the store's ``refusing``."""

    async def insert_one(self, doc: dict[str, Any]) -> None:
        self._allow()
        await super().insert_one(doc)

    async def update_one(self, where: dict[str, Any], change: dict[str, Any], upsert: bool = False) -> None:
        self._allow()
        found = [doc for doc in self.docs if all(doc.get(key) == value for key, value in where.items())]
        if not found and upsert:
            self.docs.append(dict(where))
            found = self.docs[-1:]
        for doc in found:
            doc.update(change["$set"])

    def _allow(self) -> None:
        if self.name in self._store.refusing:
            raise MongoDown("not writable")


class Store(FakeMongo):
    def __init__(self) -> None:
        super().__init__()
        self.refusing: set[str] = set()

    def __getitem__(self, name: str) -> Shelf:
        return self._collections.setdefault(name, Shelf(self, name))


@pytest.fixture
async def desk(monkeypatch):
    accept_str_uuids(monkeypatch)
    box = SimpleNamespace(store=Store(), agent=module.DecisionReportCriticAgent(), handed=[], broken=set(), ended=[])

    async def webhook(run: Any, **about: Any) -> None:
        if "webhook" in box.broken:
            raise RuntimeError("endpoint gone")
        box.handed.append(("webhook", str(run), str(about["pipeline_run_id"])))

    def queue(args: list[Any], queue: str) -> None:
        if "queue" in box.broken:
            raise ConnectionError("broker gone")
        box.handed.append(("queue", args[0], args[1]))

    async def quiet(*_a: Any, **_kw: Any) -> None:
        return None

    async def ended(_pipeline: str, result_data: Any = None, error: str | None = None, **_kw: Any) -> None:
        box.ended.append(error)

    async def unreadable(**_kw: Any) -> None:
        raise ValueError("the stored evidence does not match its signature")

    from app.worker.tasks import notify_release_decision_no_go

    monkeypatch.setattr(module, "get_mongo_db", lambda: box.store)
    monkeypatch.setattr("app.services.release_decision_webhook.emit_release_decided", webhook)
    monkeypatch.setattr(notify_release_decision_no_go, "apply_async", queue)
    monkeypatch.setattr(module, "load_decision_evidence_snapshot", unreadable)
    monkeypatch.setattr(box.agent, "mark_stage_done", ended)
    for name in ("mark_stage_running", "broadcast_progress", "log_decision"):
        monkeypatch.setattr(box.agent, name, quiet)
    async with sqlite_sessions(m.TestRun) as sessions:
        use_sessions(monkeypatch, sessions)
        async with sessions() as db:
            db.add(m.TestRun(id=uuid.UUID(RUN), project_id=uuid.UUID(PROJECT), build_number="b-7", jenkins_job="nightly"))
            await db.commit()
        box.sessions = sessions
        box.docs = lambda name: box.store[name].docs
        yield box


def run_state(pipeline: str = FIRST) -> dict[str, Any]:
    return _state(test_run_id=RUN, project_id=PROJECT, pipeline_run_id=pipeline, build_number="b-7")


async def publish(desk: Any) -> None:
    state = run_state()
    await desk.agent._persist(state, review_and_repair_decision_report(state, state["decision_intelligence"]), "# Final")


def verdict_on_the_page(desk: Any) -> str | None:
    [summary] = desk.docs(Collections.RUN_SUMMARIES)
    return ai_recommendation_of({"structured_summary": summary})


async def test_a_verified_report_is_published_shown_and_handed_on(desk):
    await publish(desk)
    [report] = desk.docs(Collections.DECISION_REPORTS)
    assert (report["status"], report["report_version"], report["markdown_report"]) == ("published", 1, "# Final")
    assert verdict_on_the_page(desk) == "NO_GO"
    assert desk.handed == [("webhook", RUN, FIRST), ("queue", RUN, FIRST)]


@pytest.mark.parametrize("trouble", ["summary", "webhook", "queue"])
async def test_trouble_after_the_publication_costs_only_the_step_that_had_it(trouble, desk):
    desk.broken = {trouble}
    if trouble == "summary":
        desk.store.refusing = {Collections.RUN_SUMMARIES}
    await publish(desk)
    assert [report["status"] for report in desk.docs(Collections.DECISION_REPORTS)] == ["published"]
    done = {name for name, *_ in desk.handed} | ({"summary"} if desk.docs(Collections.RUN_SUMMARIES) else set())
    assert done == {"summary", "webhook", "queue"} - {trouble}


async def test_a_check_that_cannot_run_keeps_the_published_report_and_records_the_attempt(desk):
    await publish(desk)
    answer = await desk.agent.run(run_state(SECOND))
    assert answer["decision_report_verification"]["unresolved_failures"] == ["critic_exception"]
    assert desk.ended == ["Decision report critic error: the stored evidence does not match its signature"]
    [report], [attempt] = desk.docs(Collections.DECISION_REPORTS), desk.docs(Collections.DECISION_REPORT_ATTEMPTS)
    assert (attempt["pipeline_run_id"], attempt["supersedes_report_id"]) == (SECOND, report["report_id"])
    assert "does not match its signature" in attempt["reason"]
    assert verdict_on_the_page(desk) == "NO_GO", "the reader keeps the last verified verdict"


async def test_a_first_report_that_could_not_be_checked_shows_no_verdict_at_all(desk):
    await desk.agent.run(run_state())
    assert desk.docs(Collections.DECISION_REPORTS) == [] and verdict_on_the_page(desk) is None
    [summary] = desk.docs(Collections.RUN_SUMMARIES)
    assert summary["latest_decision_attempt"]["status"] == "rejected" and "decision_intelligence" not in summary


async def get_in_the_way(desk: Any, trouble: str | None) -> None:
    if trouble == "the run was deleted":
        async with desk.sessions() as db:
            await db.execute(delete(m.TestRun))
            await db.commit()
    desk.store.refusing = {"the summary is not writable": {Collections.RUN_SUMMARIES}, "nothing is writable": {
        Collections.RUN_SUMMARIES, Collections.DECISION_REPORT_ATTEMPTS}}.get(trouble, set())


@pytest.mark.parametrize("trouble", ["the summary is not writable", "nothing is writable", "the run was deleted"])
async def test_a_failed_check_ends_the_step_as_failed_whatever_can_be_stored(trouble, desk):
    await get_in_the_way(desk, trouble)
    answer = await desk.agent.run(run_state())
    assert answer["decision_report_verification"]["status"] == "failed" and len(answer["errors"]) == 1
    assert desk.ended == answer["errors"]
    assert len(desk.docs(Collections.DECISION_REPORT_ATTEMPTS)) == (trouble == "the summary is not writable")
    assert desk.docs(Collections.RUN_SUMMARIES) == [], "a deleted run gets no new document"


@pytest.mark.parametrize("trouble", [None, "the summary is not writable", "the run was deleted"])
async def test_a_refused_report_names_what_it_failed_whatever_can_be_stored(trouble, desk, monkeypatch):
    def answers(value: Any) -> Any:
        async def answer(*_a: Any, **_kw: Any) -> Any:
            return value

        return answer

    state = {**run_state(), "decision_evidence_snapshot": {"content_sha256": "s" * 64},
             "authorized_evidence_artifacts": [], "evidence_authorization_errors": []}
    context = {"known_test_ids": ["a", "b"], **{key: state[key] for key in ("completed_stages", "agent_contracts")}}
    monkeypatch.setattr(module, "load_decision_evidence_snapshot", answers({
        "schema_version": 3, "content_sha256": "s" * 64, "canonical_decision": build_decision_intelligence(state),
        "run_evidence_bundle": build_run_evidence_bundle(state), "verification_context": context}))
    monkeypatch.setattr(module, "replay_frozen_release_policy", answers({"status": "failed"}))
    monkeypatch.setattr(module, "compare_persisted_release_record", answers({"status": "passed"}))
    await get_in_the_way(desk, trouble)
    answer = await desk.agent.run(state)
    assert answer["decision_report_verification"]["unresolved_failures"] == ["release_policy_replay"]
    assert answer["errors"] == ["terminal decision verification failed closed"] == desk.ended
    assert len(desk.docs(Collections.DECISION_REPORT_ATTEMPTS)) == (trouble != "the run was deleted")
    assert desk.docs(Collections.DECISION_REPORTS) == [] and desk.handed == []
    assert len(desk.docs(Collections.RUN_SUMMARIES)) == (trouble is None)
