"""Grouping failed tests by cause: every failed test ends up in exactly one group, whatever the grouping tool returns.

Real: the agent on real test rows (SQLite). Replaced: the embedding tool (its answer is scripted) and the step's
bookkeeping (recorded). The fall-back to one group per test is pinned in ``test_agents_record_their_decisions.py``.
"""
from __future__ import annotations

import json
import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from app.agents import cluster_agent as module
from app.models import postgres as m
from tests.agents.agent_sqlite import accept_str_uuids, sqlite_sessions

RUN = uuid.UUID(int=0x91)
PAYS, SHIPS, SIGNS_IN, FOREIGN = (str(uuid.UUID(int=n)) for n in (0x92, 0x93, 0x94, 0x95))


@pytest.fixture
async def stage(monkeypatch):
    accept_str_uuids(monkeypatch)
    box = SimpleNamespace(agent=module.ClusterAgent(), asked=None, groups=[], trail=[], ended=[])

    async def ainvoke(given: dict[str, str]) -> str:
        box.asked = json.loads(given["error_messages_json"])
        return json.dumps({"clusters": box.groups})

    async def quiet(*_a: Any, **_kw: Any) -> None:
        return None

    async def ended(_pipeline: str, result_data: Any = None, **_kw: Any) -> None:
        box.ended.append(result_data)

    async def decide(_pipeline: str, *, decision_point: str, chosen: str, **details: Any) -> None:
        box.trail.append((decision_point, chosen, details.get("context")))

    monkeypatch.setattr("app.tools.embed_and_cluster.embed_and_cluster", SimpleNamespace(ainvoke=ainvoke))
    for name, fake in (("mark_stage_running", quiet), ("broadcast_progress", quiet), ("mark_stage_done", ended),
                       ("log_decision", decide)):
        monkeypatch.setattr(box.agent, name, fake)
    async with sqlite_sessions(m.TestCase) as sessions:
        monkeypatch.setattr(module, "AsyncSessionLocal", sessions)
        async with sessions() as db:
            for case, name, message in ((PAYS, "pays", "NullPointerException at Cart"), (SIGNS_IN, "signs_in", None),
                                        (SHIPS, "ships", "NullPointerException at Order")):
                db.add(m.TestCase(id=uuid.UUID(case), test_run_id=RUN, test_name=name, test_fingerprint=name,
                                  status="FAILED", error_message=message))
            await db.commit()
        yield box


def state(*failed: str) -> dict[str, Any]:
    return {"pipeline_run_id": "pipeline-1", "project_id": "project-1", "failed_test_ids": list(failed)}


async def test_a_failed_test_the_tool_left_out_gets_a_group_of_its_own(stage):
    stage.groups = [{"cluster_id": "cl_001", "label": "Null pointer", "member_test_ids": [PAYS, FOREIGN, SHIPS, PAYS],
                     "representative_error": "NullPointerException at Cart", "size": 4}]
    answer = await stage.agent.run(state(PAYS, SHIPS, SIGNS_IN))
    assert dict(zip(stage.asked["test_ids"], stage.asked["error_messages"])) == {
        PAYS: "NullPointerException at Cart", SHIPS: "NullPointerException at Order",
        SIGNS_IN: "Test 'signs_in' failed with no error message"}
    groups = [(group["cluster_id"], group["label"], group["member_test_ids"], group["size"]) for group in answer["failure_clusters"]]
    assert groups == [("cl_001", "Null pointer", [PAYS, SHIPS], 2),
                      ("cl_orphan_001", "Test 'signs_in' failed with no error message", [SIGNS_IN], 1)]
    assert answer["cluster_map"] == {PAYS: "cl_001", SHIPS: "cl_001", SIGNS_IN: "cl_orphan_001"}
    assert stage.trail == [("clustering_strategy", "semantic", {"tests": 3, "clusters": 1}),
                           ("orphan_recovery", "own_cluster", {"orphaned": 1})]
    assert stage.ended == [{"cluster_count": 2, "failure_count": 3}]


async def test_an_answer_without_any_group_still_covers_every_failed_test(stage):
    answer = await stage.agent.run(state(SHIPS, PAYS))
    assert answer["cluster_map"] == {PAYS: "cl_orphan_001", SHIPS: "cl_orphan_002"}


async def test_a_run_without_failures_is_not_sent_to_the_tool(stage):
    answer = await stage.agent.run(state())
    assert (answer["failure_clusters"], stage.asked, stage.ended) == ([], None, [{"clusters": 0}])
    assert [(point, chosen) for point, chosen, _ in stage.trail] == [("clustering_scope", "skip_no_failures")]
