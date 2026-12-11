"""Disposable proof that feedback, budgets, cancellation and retry keep their records.

Two parts on one synthetic project. The first follows a rating and a
correction of one analysis: who may make them, which record they are, and
when a correction is replayed on a later run. The second follows single
agent invocations: one that is allowed no model calls, an ordinary one, a
cancelled one, and what the project and its membership still allow afterwards.
"""

import uuid

import pytest
from test_integrated_journeys import account, data, fixture_label, until, upload

pytestmark = [pytest.mark.live, pytest.mark.ephemeral]

AGENT = "agent.summary.v1"
FINISHED = ("completed", "passed")
KEY_REUSED = "Idempotency-Key was already used for a different request; send a new key"


def test_feedback_budget_cancel_and_retry_keep_their_records(project, role_client):
    lead, pid, _ = project
    engineer, person = account(project, role_client, "QA_ENGINEER")
    viewer, _ = account(project, role_client, "VIEWER")
    admin, _ = role_client("ADMIN")
    label = fixture_label(project)
    leaf = label + "_failure_a"
    run, rows = upload(project, label, "one")
    _, later_rows = upload(project, label, "two")
    case, later_case = rows[leaf]["id"], later_rows[leaf]["id"]

    def analyze(case_id):
        result = data(engineer.post("analyze", json={"test_case_id": case_id}))
        return result, (result["failure_category"], result["provenance"]["mode_used"])

    def corrections():
        """The corrections the later run's stored evidence lists: (record, category)."""
        found = data(engineer.get(f"analyze/{later_case}/triage-evidence"))["sources"]
        return [
            (item["source_id"], item["category"])
            for item in found
            if item["kind"] == "human_correction"
        ]

    # A project hint classifies the test, so the analysis calls no model.
    data(
        lead.post(
            f"projects/{pid}/classification-hints",
            json={"match_field": "test_name", "pattern": leaf, "category": "INFRASTRUCTURE"},
        ),
        201,
    )
    analysis, verdict = analyze(case)
    assert verdict == ("INFRASTRUCTURE", "hint")
    feedback = f"feedback/{analysis['analysis_id']}"

    # Any member may rate an analysis, and the rating is a record of its own.
    # Replacing the category is a correction, which a viewer may not make.
    rated = data(
        viewer.post(feedback, json={"rating": "correct", "comment": "Matches the build log."}),
        201,
    )["feedback_id"]
    data(
        viewer.post(feedback, json={"rating": "incorrect", "corrected_category": "FLAKY"}),
        403,
    )
    assert corrections() == []
    assert data(engineer.get(f"analyze/{case}"))["failure_category"] == "INFRASTRUCTURE"

    made = data(
        engineer.post(
            feedback,
            json={
                "rating": "incorrect",
                "corrected_category": "TEST_DATA",
                "corrected_root_cause": "The seeded order was missing.",
            },
        ),
        201,
    )["feedback_id"]
    card = data(engineer.get(f"analyze/{case}"))
    assert (
        card["failure_category"],
        card["root_cause_summary"],
        card["requires_human_review"],
    ) == ("TEST_DATA", "The seeded order was missing.", False)
    assert corrections() == [(made, "TEST_DATA")]

    # Only its author can change a correction, and it stays the same record.
    data(
        lead.put(feedback, json={"rating": "incorrect", "corrected_category": "FLAKY"}),
        404,
    )
    data(
        engineer.put(
            feedback,
            json={"rating": "incorrect", "corrected_category": "AUTOMATION_DEFECT"},
        )
    )
    assert corrections() == [(made, "AUTOMATION_DEFECT")]

    # Analysing the same test in a later run replays the correction ahead of
    # the project hint. A withdrawn correction is neither listed nor replayed.
    assert analyze(later_case)[1] == ("AUTOMATION_DEFECT", "human_corrected")
    data(engineer.put(feedback, json={"rating": "correct"}))
    assert corrections() == []
    assert analyze(later_case)[1] == ("INFRASTRUCTURE", "hint")

    body = {
        "project_id": pid,
        "input": {"agent_id": AGENT, "payload": {"test_run_id": run}},
        "mode": "async",
    }

    def invoke(key=None, **extra):
        return engineer.post(
            f"agents/{AGENT}/invoke",
            json={**body, **extra},
            headers={"Idempotency-Key": key} if key else {},
        )

    def settled(invocation_id):
        return until(
            lambda: data(engineer.get("agents/invocations/" + invocation_id)),
            lambda item: item["status"] != "in_progress",
            "the invocation to finish",
            seconds=240,
        )

    def budget_stops(invocation):
        view = data(
            engineer.get(f"agents/pipelines/{invocation['pipeline_run_id']}/agentic-runtime")
        )
        halted = [
            (task["status"], task["enrichment_stop_reason"], task["usage"]["llm_calls"])
            for task in view["tasks"]
            if task["enrichment_stop_reason"]
        ]
        return view["terminal_outcome"]["budget_stop_reasons"], halted

    # A request may lower a budget of the project's agent, never raise it.
    loosened = data(
        invoke(config_overrides={"budget": {"max_llm_calls_per_run": 999}}), 422
    )["detail"]
    assert (
        loosened["message"]
        == "config_overrides may only tighten the project agent configuration"
    )

    # A run that is allowed no model calls still finishes: the stage records
    # why it stopped, calls no model and stores a summary built without one.
    key = "budget-" + uuid.uuid4().hex
    no_calls = {"config_overrides": {"budget": {"max_llm_calls_per_run": 0}}}
    started = data(invoke(key, **no_calls), 202)
    stopped = settled(started["id"])
    assert stopped["status"] in FINISHED and stopped["error"] is None
    assert stopped["config_snapshot"]["config"]["budget"]["max_llm_calls_per_run"] == 0
    assert budget_stops(stopped) == (
        ["llm_call_budget_exhausted"],
        [("completed", "llm_call_budget_exhausted", 0)],
    )

    # The same key with the same request returns that invocation; with a
    # different request it is refused.
    replay = invoke(key, **no_calls)
    assert (replay.status_code, replay.json()["id"]) == (200, started["id"])
    assert data(invoke(key), 422)["detail"] == KEY_REUSED

    # A finished invocation can be neither retried nor cancelled.
    path = "agents/invocations/" + started["id"]
    retry = data(engineer.post(path + "/retry"), 409)["detail"]
    assert retry["message"] == "Invocation finished successfully; nothing to retry"
    assert retry["links"]["rerun"] == f"/api/v1/agents/{AGENT}/invoke"
    late = data(engineer.post(path + "/cancel"), 409)["detail"]
    assert (late["message"], late["reason"], late["accepted"]) == (
        "Invocation has already finished",
        "already_terminal",
        False,
    )
    unchanged = data(engineer.get(path))
    assert unchanged["status"] in FINISHED
    assert unchanged["attempt"] == stopped["attempt"] == 1

    # The same agent on the same run without the limit is a new invocation
    # under the project's own budget, and it records no call-budget stop.
    plain = settled(data(invoke(), 202)["id"])
    assert plain["id"] != started["id"] and plain["status"] in FINISHED
    assert plain["config_snapshot"]["config"]["budget"]["max_llm_calls_per_run"] > 0
    reasons, halted = budget_stops(plain)
    assert "llm_call_budget_exhausted" not in reasons + [why for _, why, _ in halted]

    # A cancelled invocation stays cancelled: no second cancel, no retry.
    doomed = "agents/invocations/" + data(invoke(), 202)["id"]
    data(engineer.post(doomed + "/cancel"), 202)
    cancelled = until(
        lambda: data(engineer.get(doomed)),
        lambda item: item["status"] == "failed",
        "the cancelled invocation",
    )
    assert "cancel" in cancelled["error"].lower()
    data(engineer.post(doomed + "/cancel"), 409)
    refused = data(engineer.post(doomed + "/retry"), 409)["detail"]
    assert (refused["reason"], refused["invocation_id"]) == ("cancelled", cancelled["id"])
    assert refused["links"]["rerun"] == f"/api/v1/agents/{AGENT}/invoke"

    # The lead withdraws the agent from the project. New invocations are
    # refused. What already ran stays readable, with the settings it ran under.
    settings = f"projects/{pid}/agent-configs/{AGENT}"
    before = data(lead.get(settings))
    assert before["config"]["enabled"] is True
    off = data(
        lead.put(
            settings,
            json={**before["config"], "enabled": False},
            headers={"If-Match": str(before["config_version"])},
        )
    )
    try:
        refusal = data(invoke(), 403)["detail"]
        assert refusal.startswith(f"{AGENT} is disabled for this project")
        kept = data(engineer.get(path))
        assert kept["status"] in FINISHED
        assert kept["config_snapshot"] == stopped["config_snapshot"]
    finally:
        data(
            lead.put(
                settings,
                json={**before["config"], "enabled": True},
                headers={"If-Match": str(off["config_version"])},
            )
        )
    # With the agent back, invoking it again after the cancellation starts a
    # new invocation that runs to the end.
    rerun = settled(data(invoke(), 202)["id"])
    assert rerun["id"] != cancelled["id"] and rerun["status"] in FINISHED

    # Access is checked on every request. Without the membership the
    # invocation cannot be read, retried or cancelled, and no new one starts.
    member = f"projects/{pid}/members/{person['id']}"
    removed = admin.delete(member)
    assert removed.status_code == 204
    data(engineer.get(path), 404)
    data(engineer.post(path + "/retry"), 404)
    data(engineer.post(path + "/cancel"), 404)
    data(invoke(), 403)
    data(engineer.post(feedback, json={"rating": "correct"}), 403)
    assert data(lead.get(path))["status"] in FINISHED
    data(
        admin.post(
            f"projects/{pid}/members",
            json={"user_id": person["id"], "role": "QA_ENGINEER"},
        ),
        201,
    )
    assert data(engineer.get(path))["id"] == started["id"]

    # The viewer's rating and the engineer's correction are two records, each
    # answered with its own id. Checked last: a build that answers a rating
    # without an id stops here, after everything else was exercised.
    assert uuid.UUID(rated) != uuid.UUID(made)
