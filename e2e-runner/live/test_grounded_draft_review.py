"""Generated Drafts are accepted or rejected, then reviewed and activated by other people."""

import base64
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import threading

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fakes_config import APP_SETTINGS  # the runner folder is not a package
from test_grounded_draft_inflight import CASES, FIXTURE_EMBEDDER, FLAG, call, use_embedder
from test_integrated_journeys import receiver  # noqa: F401 - receiver is a fixture

pytestmark = [pytest.mark.live, pytest.mark.ephemeral]

BATCHES = "test-management/batches"
# One synthetic requirement per knowledge source, so the fixture model returns
# one Draft per source and each Draft cites only its own source.
REQUIREMENTS = {
    "REQ-11": "The cart shows the order total before payment.",
    "REQ-12": "The cart shows the tax amount as its own line.",
    "REQ-13": "A delivery address without a postcode is refused.",
    "REQ-14": "A declined card leaves the order unpaid.",
    "REQ-15": "A paid order shows its receipt number.",
}
CORRECTED_STEPS = [
    {"step_number": 1, "action": "Add two priced items to the cart", "expected_result": "Both items are listed"},
    {"step_number": 2, "action": "Open the payment step", "expected_result": "The order total is shown first"},
]
REVISED_STEPS = [*CORRECTED_STEPS, {"step_number": 3, "action": "Go back to the cart", "expected_result": "The total is unchanged"}]


def move(client, case_id, action, version, code=200, **extra):
    return call(client, "POST", f"{CASES}/{case_id}/transition", code,
                json={"action": action, "expected_version": version, **extra})


def state(client, case_id):
    saved = call(client, "GET", f"{CASES}/{case_id}")
    return saved["status"], saved["version"]


def changes(client, case_id):
    """The case's versions, newest first: (version, change type, who saved it)."""
    return [
        (row["version"], row["change_type"], row["changed_by_id"])
        for row in call(client, "GET", f"{CASES}/{case_id}/history")
    ]


def refusal(answer):
    """The fields a program reads. ``message`` is the sentence for a person and may be reworded."""
    return {key: value for key, value in answer["detail"].items() if key != "message"}


def test_generated_drafts_are_disposed_reviewed_and_activated(project, role_client, receiver, source_synced):  # noqa: F811
    reviewer, project_id, name = project
    author, author_user = role_client("QA_ENGINEER")
    admin, admin_user = role_client("ADMIN")
    reviewer_user = call(reviewer, "GET", "auth/me")
    author_id, reviewer_id = author_user["id"], reviewer_user["id"]
    assert len({author_id, reviewer_id, admin_user["id"]}) == 3
    call(reviewer, "POST", f"projects/{project_id}/members", 201,
         json={"user_id": author_id, "role": "QA_ENGINEER"})
    call(reviewer, "PUT", f"projects/{project_id}", json={"require_case_review": True})

    flag = call(admin, "GET", FLAG)
    flag_before = {
        key: flag[key]
        for key in ("enabled_global", "enabled_projects", "enabled_roles", "rollout_percent")
    }
    assert flag_before["enabled_global"] is False
    sources = {}
    try:
        # Indexed evidence: one issue on the private Jira fixture per requirement,
        # each synced as its own knowledge source through the fixture embedder.
        receiver.post("/_release/semantic-index").raise_for_status()
        use_embedder(admin, FIXTURE_EMBEDDER)
        credentials = f"{APP_SETTINGS['JIRA_EMAIL']}:{APP_SETTINGS['JIRA_API_TOKEN']}"
        call(admin, "PATCH", FLAG, json={
            "enabled_global": True,
            "enabled_projects": [project_id],
            "enabled_roles": ["QA_ENGINEER"],
            "rollout_percent": 100,
            "reason": "Admit scoped grounded generations for review",
        })
        for requirement, text in REQUIREMENTS.items():
            issue = receiver.post(
                "/rest/api/3/issue",
                headers={"Authorization": "Basic " + base64.b64encode(credentials.encode()).decode()},
                json={"fields": {
                    "project": {"key": APP_SETTINGS["JIRA_DEFAULT_PROJECT_KEY"]},
                    "issuetype": {"name": "Story"},
                    "summary": f"Checkout rule {len(sources) + 1} {name}",
                    "description": {"type": "doc", "version": 1, "content": [
                        {"type": "paragraph", "content": [{"type": "text", "text": f"{requirement}: {text}"}]},
                    ]},
                }},
            )
            assert issue.status_code == 201, issue.status_code
            issue_key = issue.json()["key"]
            source = call(
                author, "POST", "knowledge-sources", 201, params={"project_id": project_id},
                json={
                    "source_type": "jira_issue",
                    "title": f"{requirement} {name}",
                    "canonical_url": f"https://{APP_SETTINGS['JIRA_DOMAIN']}/browse/{issue_key}",
                    "external_id": issue_key,
                },
            )
            sources[requirement] = source["id"]
            call(author, "POST", f"knowledge-sources/{source['id']}/sync")
        for requirement, source_id in sources.items():
            source_synced(
                lambda source_id=source_id: call(author, "GET", f"knowledge-sources/{source_id}"),
                f"the {requirement} source",
            )
        source_ids = list(sources.values())
        found = call(author, "POST", CASES + "/rag-retrieve", json={
            "project_id": project_id, "query_text": "Verify the checkout requirements.",
            "source_ids": source_ids, "top_k": 20,
        })
        assert {row["source_id"] for row in found["chunks"]} == set(source_ids)
        assert {row["requirement_id"] for row in found["chunks"]} - {None} == set(REQUIREMENTS)

        # A request without ``persist`` proposes the cases and saves none.
        payload = {
            "project_id": project_id,
            "prompt_text": "Verify the checkout requirements.",
            "source_ids": source_ids,
        }
        preview = call(author, "POST", CASES + "/rag-generate", json=payload)
        assert (len(preview["test_cases"]), preview["created_ids"]) == (len(REQUIREMENTS), [])
        assert call(author, "GET", CASES, params={"project_id": project_id})["total"] == 0
        proposed = call(author, "GET", f"{BATCHES}/{preview['batch_id']}/coverage")
        assert {(row["requirement_id"], row["coverage_status"]) for row in proposed} == {
            (requirement, "proposed") for requirement in REQUIREMENTS
        }

        # The same request with ``persist`` saves one cited Draft per requirement.
        generated = call(author, "POST", CASES + "/rag-generate", json={**payload, "persist": True})
    finally:
        call(admin, "PATCH", FLAG, json={**flag_before, "reason": "Restore scoped generation pause"})
        # The disposable stack keeps the fixture embedder: its built-in one has
        # no model file there, so switching back could not finish.
        receiver.delete("/_release/semantic-index")

    batch_path = f"{BATCHES}/{generated['batch_id']}"
    assert generated["generation_mode"] == "grounded"
    assert len(generated["created_ids"]) == len(generated["test_cases"]) == len(REQUIREMENTS)
    drafts = {}
    for index, (candidate, case_id) in enumerate(zip(generated["test_cases"], generated["created_ids"])):
        requirement = candidate["title"].removeprefix("Verify ")
        drafts[requirement] = case_id
        cited = [row["source_id"] for row in generated["citations"] if row["case_index"] == index]
        assert cited == [sources[requirement]], (requirement, cited)
        saved = call(reviewer, "GET", f"{CASES}/{case_id}")
        assert (saved["status"], saved["version"], saved["author_id"], saved["title"]) == (
            "draft", 1, author_id, candidate["title"],
        )
    assert set(drafts) == set(REQUIREMENTS)
    coverage = call(reviewer, "GET", batch_path + "/coverage")
    assert {
        (row["requirement_id"], row["coverage_status"], tuple(row["covered_by_case_ids"])) for row in coverage
    } == {(requirement, "covered", (case_id,)) for requirement, case_id in drafts.items()}

    def counts():
        batch = call(reviewer, "GET", batch_path)
        return batch["cases_generated"], batch["cases_accepted"], batch["cases_rejected"]

    assert counts() == (5, 0, 0)
    total, tax, address, declined, receipt = (drafts[requirement] for requirement in REQUIREMENTS)
    total_path = f"{CASES}/{total}"
    corrected = f"Order total is shown before payment {name}"

    # Accepting with a correction is a disposition, not an activation: the case
    # gets a new version and stays a Draft that review-on policy will not activate.
    accepted = call(author, "POST", f"{batch_path}/cases/{total}/accept",
                    json={"edits": {"title": corrected, "steps": CORRECTED_STEPS}})
    assert accepted == {"id": total, "title": corrected, "status": "draft"}
    assert (state(author, total), counts()) == (("draft", 2), (5, 1, 0))
    history = call(author, "GET", total_path + "/history")
    assert [(row["version"], row["change_type"], row["source"] == "ai", row["title"]) for row in history] == [
        (2, "updated", False, corrected),
        (1, "created", True, "Verify REQ-11"),
    ]
    assert history[0]["changed_fields"] == ["steps", "title"] and history[0]["changed_by_id"] == author_id
    refused = move(author, total, "activate", 2, 409)["detail"]
    assert (refused["current_state"], refused["attempted_action"]) == ("draft", "activate")
    assert "activate" not in refused["allowed_actions"]
    for actor, action, body in ((author, "accept", {}), (reviewer, "reject", {"reason": name})):
        repeat = call(actor, "POST", f"{batch_path}/cases/{total}/{action}", 409, json=body)
        assert refusal(repeat) == {
            "error": "generation_case_already_disposed", "requested_action": action, "disposition": "accepted",
        }

    # A second person rejects another Draft. The reason is kept on the case and
    # the rejection is recorded as that person's own review.
    call(reviewer, "POST", f"{batch_path}/cases/{tax}/reject", 204, json={"reason": name})
    rejected = call(author, "GET", f"{CASES}/{tax}")
    assert (rejected["status"], rejected["version"]) == ("rejected", 4)
    assert rejected["description"].startswith(f"[Rejected: {name}]")
    assert changes(author, tax)[:3] == [
        (4, "reject", reviewer_id), (3, "claim_review", reviewer_id), (2, "request_review", reviewer_id),
    ]
    assert [
        (row["status"], row["reviewer_id"], row["requested_by_id"], row["human_notes"])
        for row in call(author, "GET", f"{CASES}/{tax}/reviews")
    ] == [("rejected", reviewer_id, reviewer_id, name)]
    late = call(author, "POST", f"{batch_path}/cases/{tax}/accept", 409, json={})
    assert refusal(late) == {
        "error": "generation_case_already_disposed", "requested_action": "accept", "disposition": "rejected",
    }
    assert counts() == (5, 1, 1)

    # A Draft that entered review without a disposition can no longer get one.
    assert move(author, receipt, "request_review", 1)["status"] == "review_requested"
    closed = call(author, "POST", f"{batch_path}/cases/{receipt}/accept", 409, json={})
    assert refusal(closed) == {
        "error": "generation_case_not_initial_draft", "requested_action": "accept",
        "current_state": "review_requested", "prior_action": "request_review",
    }

    # A batch accept is all or nothing: one already-disposed case refuses the
    # whole request, and the next request accepts both remaining Drafts.
    mixed = call(reviewer, "POST", batch_path + "/accept", 409, json={"case_ids": [address, total]})
    assert mixed["detail"]["error"] == "generation_case_already_disposed"
    assert (state(author, address), counts()) == (("draft", 1), (5, 1, 1))
    relabelled = f"Declined card leaves the order unpaid {name}"
    both = call(reviewer, "POST", batch_path + "/accept", json={
        "case_ids": [address, declined], "edits": {declined: {"title": relabelled}},
    })
    assert both == [
        {"id": address, "title": "Verify REQ-13", "status": "draft"},
        {"id": declined, "title": relabelled, "status": "draft"},
    ]
    assert (state(author, address), state(author, declined), counts()) == (("draft", 1), ("draft", 2), (5, 3, 1))

    # The separate review of the corrected Draft. A stale version is refused and
    # changes nothing; of two reviewers who claim at once exactly one gets it.
    assert move(author, total, "request_review", 2, notes=name)["version"] == 3
    before = changes(author, total)
    stale = move(reviewer, total, "claim_review", 2, 409)["detail"]
    assert (stale["current_version"], stale["expected_version"]) == (3, 2)
    assert changes(author, total) == before
    barrier = threading.Barrier(2)

    def claim(client):
        barrier.wait(timeout=30)
        return client.post(total_path + "/transition",
                           json={"action": "claim_review", "expected_version": 3, "notes": name})

    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts = [pool.submit(claim, client) for client in (reviewer, admin)]
        codes = [attempt.result(timeout=60).status_code for attempt in attempts]
    assert sorted(codes) == [200, 409], codes
    winner, winner_id, loser = (
        (reviewer, reviewer_id, admin) if codes[0] == 200 else (admin, admin_user["id"], reviewer)
    )
    assert state(author, total) == ("under_review", 4)
    assert changes(author, total)[0] == (4, "claim_review", winner_id)
    assert [
        (row["status"], row["reviewer_id"], row["requested_by_id"])
        for row in call(author, "GET", total_path + "/reviews")
    ] == [("in_progress", winner_id, author_id)]

    # Neither the author nor the reviewer who lost the claim can approve.
    own = move(author, total, "approve", 4, 403, notes=name)
    assert own["detail"] == "A test case author cannot approve their own case"
    other = move(loser, total, "approve", 4, 403, notes=name)
    assert other["detail"] == "Only the current claimant may decide"
    assert state(author, total) == ("under_review", 4)
    assert move(winner, total, "approve", 4, notes=name)["status"] == "approved"
    assert move(author, total, "activate", 5)["status"] == "active"
    assert changes(author, total) == [
        (6, "activate", author_id), (5, "approve", winner_id), (4, "claim_review", winner_id),
        (3, "request_review", author_id), (2, "updated", author_id), (1, "created", author_id),
    ]
    review = call(author, "GET", total_path + "/reviews")
    assert [(row["status"], row["reviewer_id"], row["requested_by_id"], row["human_notes"]) for row in review] == [
        ("approved", winner_id, author_id, name),
    ]
    assert review[0]["reviewed_at"]
    # The citation saved at generation survives the correction and the review.
    citations = call(reviewer, "GET", total_path + "/citations")
    assert [(row["source_id"], bool(row["is_stale"])) for row in citations] == [(sources["REQ-11"], False)]

    # Edit after review. An active case cannot go back to review until its
    # definition changes; a stale edit is refused; the edited case is reviewed again.
    untouched = move(author, total, "request_review", 6, 409)["detail"]
    assert (untouched["current_state"], untouched["attempted_action"]) == ("active", "request_review")
    edited = call(author, "PATCH", total_path, json={"expected_version": 6, "steps": REVISED_STEPS})
    assert (edited["status"], edited["version"], edited["edited_after_approval"]) == ("active", 7, True)
    lost = call(author, "PATCH", total_path, 409, json={"expected_version": 6, "steps": CORRECTED_STEPS})["detail"]
    assert (lost["current_version"], lost["expected_version"]) == (7, 6)
    for version, (actor, action, status) in enumerate(
        (
            (author, "request_review", "review_requested"),
            (reviewer, "claim_review", "under_review"),
            (reviewer, "approve", "approved"),
        ),
        7,
    ):
        moved = move(actor, total, action, version, notes=name)
        assert (moved["status"], moved["version"], moved["edited_after_approval"]) == (status, version + 1, False)
    assert [
        (row["status"], row["reviewer_id"], row["requested_by_id"])
        for row in call(author, "GET", total_path + "/reviews")
    ] == [("approved", reviewer_id, author_id), ("approved", winner_id, author_id)]
    assert [row[:2] for row in changes(author, total)[:4]] == [
        (10, "approve"), (9, "claim_review"), (8, "request_review"), (7, "updated"),
    ]

    # With review turned off for the project an accepted Draft is activated directly.
    call(reviewer, "PUT", f"projects/{project_id}", json={"require_case_review": False})
    assert move(author, declined, "activate", 2)["status"] == "active"
    assert changes(author, declined)[0] == (3, "activate", author_id)

    listed = call(reviewer, "GET", CASES, params={"project_id": project_id})
    assert {row["id"]: row["status"] for row in listed["items"]} == {
        total: "approved", tax: "rejected", address: "draft", declined: "active", receipt: "review_requested",
    }
    assert counts() == (5, 3, 1)
