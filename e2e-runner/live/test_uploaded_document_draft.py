"""A selected stored document grounds a Draft, and a selection that cannot be used is refused."""

import base64
from contextlib import contextmanager
from pathlib import Path
import sys
import uuid

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fakes_config import APP_SETTINGS  # the runner folder is not a package
from test_grounded_draft_inflight import CASES, FIXTURE_EMBEDDER, FLAG, call, use_embedder
from test_grounded_source_retry import attempts
from test_integrated_journeys import receiver, until  # noqa: F401 - receiver is a fixture

pytestmark = [pytest.mark.live, pytest.mark.ephemeral]

SOURCES = "knowledge-sources"
RETRIEVE = CASES + "/rag-retrieve"
GENERATE = CASES + "/rag-generate"
STATUS = "test-management/rag/status"
REQUIREMENT = "REQ-41"
RULE = "A saved delivery address is offered first at checkout."
QUESTION = "Verify the delivery address requirements."
NOT_SELECTABLE = "One or more selected knowledge sources are not available in this project"
NO_EVIDENCE = "No usable evidence was retrieved from the selected sources"
CHANGED = "Source content changed since generation"
REVISED = "REQ-42"
FIRST_LIMIT = "A delivery note holds up to 200 characters."
SECOND_LIMIT = "A delivery note holds up to 500 characters."


@contextmanager
def documents_admitted(admin, receiver, projects, reason, roles=("QA_ENGINEER",)):  # noqa: F811 - passed in
    """Arm the fixture's index and admit document-grounded generation for ``projects`` and ``roles`` only.

    Both are put back afterwards. The stack keeps the fixture embedder: its
    built-in one has no model file there, so switching back could not finish.

    A person may start sixty AI generations an hour, and a refused one counts.
    The journeys of this folder share five people, so the ones that generate
    most do it as different people.
    """
    flag = call(admin, "GET", FLAG)
    before = {
        key: flag[key]
        for key in ("enabled_global", "enabled_projects", "enabled_roles", "rollout_percent")
    }
    assert before["enabled_global"] is False
    try:
        receiver.post("/_release/semantic-index").raise_for_status()
        use_embedder(admin, FIXTURE_EMBEDDER)
        call(admin, "PATCH", FLAG, json={
            "enabled_global": True,
            "enabled_projects": list(projects),
            "enabled_roles": list(roles),
            "rollout_percent": 100,
            "reason": reason,
        })
        yield
    finally:
        call(admin, "PATCH", FLAG, json={**before, "reason": "Restore scoped generation pause"})
        receiver.delete("/_release/semantic-index")


def jira_login():
    credentials = f"{APP_SETTINGS['JIRA_EMAIL']}:{APP_SETTINGS['JIRA_API_TOKEN']}"
    return {"Authorization": "Basic " + base64.b64encode(credentials.encode()).decode()}


def jira_text(text):
    return {"type": "doc", "version": 1, "content": [
        {"type": "paragraph", "content": [{"type": "text", "text": text}]},
    ]}


def edit_requirement(receiver, issue_key, text):  # noqa: F811 - the fixture's value is passed in
    """Change the issue's text on the private Jira fixture, as its author would in Jira."""
    edited = receiver.put(
        f"/rest/api/3/issue/{issue_key}", headers=jira_login(), json={"fields": {"description": jira_text(text)}},
    )
    assert edited.status_code == 204, edited.status_code


def add_requirement(receiver, author, project_id, title, text):  # noqa: F811 - the fixture's value is passed in
    """One issue on the private Jira fixture, added to the project as a knowledge source and queued to sync."""
    issue = receiver.post(
        "/rest/api/3/issue",
        headers=jira_login(),
        json={"fields": {
            "project": {"key": APP_SETTINGS["JIRA_DEFAULT_PROJECT_KEY"]},
            "issuetype": {"name": "Story"},
            "summary": title,
            "description": jira_text(text),
        }},
    )
    assert issue.status_code == 201, issue.status_code
    issue_key = issue.json()["key"]
    source = call(
        author, "POST", SOURCES, 201, params={"project_id": project_id},
        json={
            "source_type": "jira_issue",
            "title": title,
            "canonical_url": f"https://{APP_SETTINGS['JIRA_DOMAIN']}/browse/{issue_key}",
            "external_id": issue_key,
        },
    )
    call(author, "POST", f"{SOURCES}/{source['id']}/sync")
    return source["id"]


def saved_counts(client, project_id):
    """What a refusal must leave alone: the project's cases and the recorded generation batches."""
    return (
        call(client, "GET", CASES, params={"project_id": project_id})["total"],
        call(client, "GET", STATUS, params={"project_id": project_id})["total_batches"],
    )


def test_selected_document_grounds_a_draft_and_unusable_selections_are_refused(
    project, role_client, receiver, source_synced,  # noqa: F811
):
    owner, project_id, name = project
    author, author_user = role_client("QA_ENGINEER")
    admin, _ = role_client("ADMIN")
    member = {"user_id": author_user["id"], "role": "QA_ENGINEER"}
    call(owner, "POST", f"projects/{project_id}/members", 201, json=member)
    other_name = "e2e-" + uuid.uuid4().hex
    other = call(owner, "POST", "projects", 201, json={"name": other_name, "slug": other_name})["id"]

    def read(source_id):
        return call(author, "GET", f"{SOURCES}/{source_id}")

    def add_document(owning_project, storage_key, title, code=201):
        return call(
            author, "POST", SOURCES, code, params={"project_id": owning_project},
            json={"source_type": "uploaded_document", "title": f"{title} {name}", "canonical_url": storage_key},
        )

    def retrieve(selection, code=200, in_project=project_id):
        return call(author, "POST", RETRIEVE, code, json={
            "project_id": in_project, "query_text": QUESTION, "source_ids": selection, "top_k": 10,
        })

    def generate(selection, code=200, in_project=project_id):
        return call(author, "POST", GENERATE, code, json={
            "project_id": in_project, "prompt_text": QUESTION, "source_ids": selection, "persist": True,
        })

    def not_selectable(selection, in_project=project_id):
        """Neither the preview nor a generation takes the selection, and nothing is saved."""
        before = saved_counts(author, in_project)
        assert retrieve(selection, 404, in_project)["detail"] == NOT_SELECTABLE
        assert generate(selection, 404, in_project)["detail"] == NOT_SELECTABLE
        assert saved_counts(author, in_project) == before

    try:
        call(owner, "POST", f"projects/{other}/members", 201, json=member)
        with documents_admitted(admin, receiver, [project_id, other], "Admit a selected stored document"):
            # The product has no upload route. The stored text of a synced
            # requirement is a real object under this project's prefix of the
            # knowledge bucket, so its key stands in for an uploaded file.
            seed_id = add_requirement(receiver, author, project_id, f"{REQUIREMENT} {name}", f"{REQUIREMENT}: {RULE}")
            seed = source_synced(lambda: read(seed_id), "the seed requirement")
            key = seed["storage_path"]
            assert key == f"{project_id}/{seed_id}/{seed['content_hash']}.txt"

            # Valid: the document source reads that object through the store,
            # so it holds the same text and keeps its own stored copy.
            document = add_document(project_id, key, "Checkout notes")
            assert (document["source_type"], document["canonical_url"]) == ("uploaded_document", key)
            document_id = document["id"]
            call(author, "POST", f"{SOURCES}/{document_id}/sync")
            stored = source_synced(lambda: read(document_id), "the stored document")
            assert stored["content_hash"] == seed["content_hash"]
            assert stored["storage_path"] == f"{project_id}/{document_id}/{seed['content_hash']}.txt"

            # Selected retrieval returns the document's own chunks only, although
            # the seed holds the same text; selecting the seed returns the seed's.
            found = retrieve([document_id])
            assert found["total"] >= 1
            assert {row["source_id"] for row in found["chunks"]} == {document_id}
            assert {row["requirement_id"] for row in found["chunks"]} - {None, ""} == {REQUIREMENT}
            assert {row["canonical_url"] for row in found["chunks"]} == {key}
            assert any(RULE in row["chunk_text"] for row in found["chunks"])
            assert {row["source_id"] for row in retrieve([seed_id])["chunks"]} == {seed_id}

            # The Draft generated from the selection cites the document and nothing else.
            generated = generate([document_id])
            assert generated["generation_mode"] == "grounded"
            assert [case["title"] for case in generated["test_cases"]] == [f"Verify {REQUIREMENT}"]
            (draft,) = generated["created_ids"]
            assert [(row["case_index"], row["source_id"], row["canonical_url"]) for row in generated["citations"]] == [
                (0, document_id, key),
            ]
            saved = call(owner, "GET", f"{CASES}/{draft}")
            assert (saved["status"], saved["version"], saved["author_id"]) == ("draft", 1, author_user["id"])
            citations = f"{CASES}/{draft}/citations"
            assert [(row["source_id"], row["is_stale"]) for row in call(owner, "GET", citations)] == [
                (document_id, False),
            ]
            assert call(owner, "GET", CASES + "/stale", params={"project_id": project_id})["total"] == 0

            # Wrong project. This project's key is refused as another project's
            # document by rule, and so is a key that climbs out of its own
            # prefix. This project's source cannot be selected from there.
            for foreign_key in (key, f"{other}/../{key}"):
                refusal = add_document(other, foreign_key, "Borrowed notes", 422)
                assert f"'{other}/'" in refusal["detail"]
            assert call(author, "GET", SOURCES, params={"project_id": other})["total"] == 0
            not_selectable([document_id], in_project=other)

            # Unavailable: no object has this key. The first attempt does not
            # sync it, nothing is stored for it, and the source grounds nothing.
            # Whether that attempt is the last one is a regression test's
            # subject: this journey runs on the build main last published.
            absent_id = add_document(project_id, f"{project_id}/{uuid.uuid4().hex}/absent.txt", "Lost notes")["id"]
            call(author, "POST", f"{SOURCES}/{absent_id}/sync")
            ended = until(
                lambda: read(absent_id), lambda row: row["sync_error"],
                "the first attempt at the absent document to end",
            )
            assert (ended["storage_path"], ended["content_hash"]) == (None, None)
            tried = until(lambda: attempts(author, absent_id), bool, "the record of that attempt")
            assert all(row["status"] in ("failed", "retrying") and not row["chunk_count"] for row in tried)
            before = saved_counts(author, project_id)
            assert retrieve([absent_id])["total"] == 0
            assert generate([absent_id], 409)["detail"] == NO_EVIDENCE
            # One unusable source refuses a selection that also holds a usable one.
            not_selectable([document_id, str(uuid.uuid4())])
            assert saved_counts(author, project_id) == before

            # Stale: a requirement changes after a Draft was generated from it.
            # Its next sync marks that Draft and no other, and a new selection
            # of the source reads the new text.
            revised_id = add_requirement(
                receiver, author, project_id, f"{REVISED} {name}", f"{REVISED}: {FIRST_LIMIT}",
            )
            first = source_synced(lambda: read(revised_id), "the requirement that will change")
            (earlier,) = generate([revised_id])["created_ids"]
            earlier_citations = f"{CASES}/{earlier}/citations"
            assert [row["is_stale"] for row in call(owner, "GET", earlier_citations)] == [False]
            edit_requirement(receiver, first["external_id"], f"{REVISED}: {SECOND_LIMIT}")
            call(author, "POST", f"{SOURCES}/{revised_id}/sync")
            second = source_synced(lambda: read(revised_id), "the changed requirement")
            assert second["content_hash"] != first["content_hash"]
            assert [(row["source_id"], row["is_stale"]) for row in call(owner, "GET", earlier_citations)] == [
                (revised_id, True),
            ]

            def marked():
                listed = call(owner, "GET", CASES + "/stale", params={"project_id": project_id})
                assert listed["total"] == len(listed["items"])
                return {row["id"]: row["stale_reason"] for row in listed["items"]}

            assert marked() == {earlier: CHANGED}
            assert [row["is_stale"] for row in call(owner, "GET", citations)] == [False]
            now = retrieve([revised_id])["chunks"]
            assert any(SECOND_LIMIT in row["chunk_text"] for row in now)
            assert not any(FIRST_LIMIT in row["chunk_text"] for row in now)

            # A person who rechecked the Draft clears its mark. The citation
            # keeps the record that its source changed.
            call(author, "POST", f"{CASES}/{earlier}/dismiss-stale", 204)
            assert marked() == {}
            assert [row["is_stale"] for row in call(owner, "GET", earlier_citations)] == [True]

            # Withdrawn: archived, the document can no longer be selected. The
            # Draft it grounded, its citation and the separate seed source stay.
            # The mark an archive leaves on that Draft is a regression test's
            # subject, for the reason given above.
            archived = call(author, "PATCH", f"{SOURCES}/{document_id}", json={"is_archived": True})
            assert archived["is_archived"] is True
            not_selectable([document_id])
            assert [row["source_id"] for row in call(owner, "GET", citations)] == [document_id]
            kept = call(owner, "GET", f"{CASES}/{draft}")
            assert (kept["status"], kept["version"], kept["title"]) == ("draft", 1, saved["title"])
            assert {row["source_id"] for row in retrieve([seed_id])["chunks"]} == {seed_id}
    finally:
        removed = owner.delete(f"projects/{other}")
    assert removed.status_code == 204, f"Cleanup {removed.status_code}"
