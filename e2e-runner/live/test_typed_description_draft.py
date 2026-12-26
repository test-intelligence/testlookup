"""A description a tester typed or pasted becomes a Draft without the documents feature."""

import pytest

from test_grounded_draft_inflight import CASES, FLAG, call
from test_integrated_journeys import until

pytestmark = [pytest.mark.live, pytest.mark.ephemeral]

DESCRIBE = CASES + "/ai-generate"
REQUIREMENT = "REQ-51"
RULE = "A guest can check out without an account."
DOCUMENTS_OFF = "Knowledge RAG feature is not enabled"


def queued_draft(done, task_id, requirement):
    """Check the worker's batch receipt and return the ID to compare with independent readback."""
    assert (done["task_id"], done["status"], done["error"]) == (task_id, "success", None)
    result = done["result"]
    assert result["batch_id"] and result["generation_mode"] == "raw"
    assert result["saved"] == 1 and result["citations"] == []
    (draft_id,) = result["created_ids"]
    (proposal,) = result["test_cases"]
    assert draft_id and proposal["title"] == f"Verify {requirement}"
    return draft_id


def test_description_becomes_a_draft_without_the_documents_feature(project, role_client):
    owner, project_id, name = project
    tester, tester_user = role_client("TESTER")
    viewer, viewer_user = role_client("VIEWER")
    outsider, outsider_user = role_client("QA_ENGINEER")
    for person, role in ((tester_user, "TESTER"), (viewer_user, "VIEWER")):
        call(owner, "POST", f"projects/{project_id}/members", 201, json={"user_id": person["id"], "role": role})
    assert len({tester_user["id"], viewer_user["id"], outsider_user["id"]}) == 3
    description = f"{REQUIREMENT}: {RULE}\nPasted for {name}."
    request = {"project_id": project_id, "requirements": description}

    def cases():
        listed = call(owner, "GET", CASES, params={"project_id": project_id})
        return {row["id"]: row["title"] for row in listed["items"]}

    # Generation from documents is off for this project and refuses a request.
    # The description path below does not depend on it.
    assert call(tester, "GET", FLAG + "/status", params={"project_id": project_id})["enabled"] is False
    off = call(owner, "POST", CASES + "/rag-generate", 503, json={"project_id": project_id, "prompt_text": description})
    assert DOCUMENTS_OFF in off["detail"]

    # Without ``persist`` the cases are proposed and none is saved.
    proposed = call(tester, "POST", DESCRIBE, json=request)
    assert [case["title"] for case in proposed["test_cases"]] == [f"Verify {REQUIREMENT}"]
    assert proposed["created_ids"] == [] and cases() == {}

    # With it the tester's Draft is saved with the text it came from, and it
    # claims no source: it has no citation and is not waiting on a document.
    created = call(tester, "POST", DESCRIBE, json={**request, "persist": True})
    (draft,) = created["created_ids"]
    saved = call(owner, "GET", f"{CASES}/{draft}")
    assert (saved["status"], saved["version"], saved["author_id"], saved["ai_generated"], saved["title"]) == (
        "draft", 1, tester_user["id"], True, f"Verify {REQUIREMENT}",
    )
    history = call(owner, "GET", f"{CASES}/{draft}/history")
    assert [(row["version"], row["change_type"], row["changed_by_id"], row["source"]) for row in history] == [
        (1, "created", tester_user["id"], "ai"),
    ]
    assert call(owner, "GET", f"{CASES}/{draft}/citations") == []
    assert call(owner, "GET", CASES + "/stale", params={"project_id": project_id})["total"] == 0

    # The dialog queues the same work. The task belongs to the person who
    # queued it and to members of its project; anyone else is told nothing.
    queued = call(tester, "POST", DESCRIBE + "/async", json={**request, "persist": True})
    assert queued["status"] == "queued"
    task = f"{CASES}/ai-task/{queued['task_id']}"
    done = until(lambda: call(tester, "GET", task), lambda row: row["status"] != "pending", "the queued generation")
    reported = queued_draft(done, queued["task_id"], REQUIREMENT)
    assert call(viewer, "GET", task)["status"] == "success"
    call(outsider, "GET", task, 404)
    after = cases()
    assert len(after) == 2 and after[draft] == f"Verify {REQUIREMENT}"
    assert set(after) - {draft} == {reported}
    second = call(owner, "GET", f"{CASES}/{reported}")
    assert (second["status"], second["author_id"], second["ai_generated"], second["title"]) == (
        "draft", tester_user["id"], True, f"Verify {REQUIREMENT}",
    )

    # A viewer of the project, a person outside it and a text too short to
    # describe anything are refused, and nothing is saved for them.
    for route in (DESCRIBE, DESCRIBE + "/async"):
        call(viewer, "POST", route, 403, json={**request, "persist": True})
        call(outsider, "POST", route, 403, json={**request, "persist": True})
        call(tester, "POST", route, 422, json={"project_id": project_id, "requirements": "ab", "persist": True})
    assert cases() == after
