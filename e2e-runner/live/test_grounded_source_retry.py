"""A failed knowledge-source sync waits for the worker's retry, and a final failure ends it."""

import base64
from datetime import datetime
from pathlib import Path
import sys
import time

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fakes_config import APP_SETTINGS  # the runner folder is not a package
from source_sync import RETRY_DELAYS, issue_reads, refuse_once, settle
from test_grounded_draft_inflight import CASES, FIXTURE_EMBEDDER, FLAG, call, use_embedder
from test_integrated_journeys import receiver, until  # noqa: F401 - receiver is a fixture

pytestmark = [pytest.mark.live, pytest.mark.ephemeral]

# What the private Jira fixture answers once, before it serves the issue. The
# worker runs a sync again after either answer.
REFUSED_ONCE = {"REQ-21": 503, "REQ-22": 429}
STATEMENT = "A saved basket keeps its items after sign-out."


def attempts(client, source_id):
    """The attempts of the sync a person asked for, oldest first."""
    rows = call(client, "GET", f"knowledge-sources/{source_id}/sync-history")
    return sorted(
        (row for row in rows if row["trigger"] == "manual"),
        key=lambda row: datetime.fromisoformat(row["created_at"]),
    )


def outcomes(rows):
    return [(row["status"], row["error_message"]) for row in rows]


def test_failed_source_sync_waits_for_its_retry(project, role_client, receiver):  # noqa: F811
    reviewer, project_id, name = project
    author, author_user = role_client("QA_ENGINEER")
    admin, _ = role_client("ADMIN")
    call(reviewer, "POST", f"projects/{project_id}/members", 201,
         json={"user_id": author_user["id"], "role": "QA_ENGINEER"})
    jira_project = APP_SETTINGS["JIRA_DEFAULT_PROJECT_KEY"]
    credentials = f"{APP_SETTINGS['JIRA_EMAIL']}:{APP_SETTINGS['JIRA_API_TOKEN']}"

    def read(source_id):
        return call(author, "GET", f"knowledge-sources/{source_id}")

    def reads(issue_key):
        ledger = receiver.get("/_fake/requests")
        ledger.raise_for_status()
        return issue_reads(ledger.json(), issue_key)

    def start_sync(issue_key, title):
        source = call(
            author, "POST", "knowledge-sources", 201, params={"project_id": project_id},
            json={
                "source_type": "jira_issue",
                "title": f"{title} {name}",
                "canonical_url": f"https://{APP_SETTINGS['JIRA_DOMAIN']}/browse/{issue_key}",
                "external_id": issue_key,
            },
        )
        call(author, "POST", f"knowledge-sources/{source['id']}/sync")
        return source["id"]

    def refused_once_then_synced(requirement, status):
        text = f"{requirement}: {STATEMENT}"
        issue = receiver.post(
            "/rest/api/3/issue",
            headers={"Authorization": "Basic " + base64.b64encode(credentials.encode()).decode()},
            json={"fields": {
                "project": {"key": jira_project},
                "issuetype": {"name": "Story"},
                "summary": f"Basket rule {requirement} {name}",
                "description": {"type": "doc", "version": 1, "content": [
                    {"type": "paragraph", "content": [{"type": "text", "text": text}]},
                ]},
            }},
        )
        assert issue.status_code == 201, issue.status_code
        issue_key = issue.json()["key"]
        receiver.post("/_fake/faults", json=refuse_once(issue_key, status)).raise_for_status()
        source_id = start_sync(issue_key, requirement)
        reason = f"Jira API error: HTTP {status}"

        # The first attempt failed and a retry is queued: the source is not
        # failed, and it says why it is waiting.
        waiting = until(
            lambda: read(source_id),
            lambda row: row["sync_error"] or row["sync_status"] in ("synced", "failed"),
            f"the first attempt at the {requirement} source to end",
        )
        assert (waiting["sync_status"], waiting["sync_error"]) == ("syncing", reason)
        assert outcomes(attempts(author, source_id)) == [("retrying", reason)]
        assert reads(issue_key) == 1

        # The worker's own retry syncs it. The wait every journey uses sees
        # the retry and names the first failure by its category.
        said = []
        synced = settle(
            lambda: read(source_id), f"the {requirement} source",
            note=lambda kind, word: said.append((kind, word)),
        )
        assert (synced["sync_status"], synced["sync_error"]) == ("synced", None)
        assert said == [("retried", "fetch_http_status")]
        history = attempts(author, source_id)
        assert outcomes(history) == [("retrying", reason), ("synced", None)]
        assert history[1]["chunk_count"] >= 1
        waited = datetime.fromisoformat(history[1]["created_at"]) - datetime.fromisoformat(history[0]["created_at"])
        assert waited.total_seconds() >= RETRY_DELAYS[0] - 2, waited
        assert reads(issue_key) == 2
        found = call(author, "POST", CASES + "/rag-retrieve", json={
            "project_id": project_id, "query_text": text, "source_ids": [source_id],
        })
        assert found["total"] >= 1 and {row["source_id"] for row in found["chunks"]} == {source_id}

    flag = call(admin, "GET", FLAG)
    flag_before = {
        key: flag[key]
        for key in ("enabled_global", "enabled_projects", "enabled_roles", "rollout_percent")
    }
    assert flag_before["enabled_global"] is False
    try:
        receiver.post("/_release/semantic-index").raise_for_status()
        use_embedder(admin, FIXTURE_EMBEDDER)
        call(admin, "PATCH", FLAG, json={
            "enabled_global": True,
            "enabled_projects": [project_id],
            "enabled_roles": ["QA_ENGINEER"],
            "rollout_percent": 100,
            "reason": "Admit knowledge sources for the sync retry check",
        })

        # A failure the worker does not run again: the issue does not exist.
        # The source reads failed at once, and a journey's wait stops on it.
        missing_key = f"{jira_project}-{9_000_000_000 + int(name[-8:], 16)}"
        not_found = f"Jira issue {missing_key} not found"
        missing = start_sync(missing_key, "Missing requirement")
        said = []
        with pytest.raises(AssertionError, match=r"did not sync \(fetch_refused\)"):
            settle(
                lambda: read(missing), "the missing-issue source",
                note=lambda kind, word: said.append((kind, word)),
            )
        gave_up = time.monotonic()
        final = read(missing)
        assert (final["sync_status"], final["sync_error"]) == ("failed", not_found)
        assert outcomes(attempts(author, missing)) == [("failed", not_found)]
        assert said == [("failed", "fetch_refused")]
        assert reads(missing_key) == 1

        for requirement, status in REFUSED_ONCE.items():
            refused_once_then_synced(requirement, status)

        # Longer than a first retry takes, nothing has run the final failure again.
        assert time.monotonic() - gave_up >= RETRY_DELAYS[0]
        assert read(missing)["sync_status"] == "failed"
        assert outcomes(attempts(author, missing)) == [("failed", not_found)]
        assert reads(missing_key) == 1
    finally:
        call(admin, "PATCH", FLAG, json={**flag_before, "reason": "Restore scoped generation pause"})
        # The disposable stack keeps the fixture embedder: its built-in one has
        # no model file there, so switching back could not finish.
        receiver.delete("/_release/semantic-index")
