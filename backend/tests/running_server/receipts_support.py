"""Send uploads in both forms, and read back everything they left."""

import json
import time
import uuid

from keys_support import DEADLINE

STATES = ("pending", "parsing", "ingesting", "succeeded", "failed")
FINAL = ("succeeded", "failed")


class Recorded:
    """An upload that was recorded although its queue could not be confirmed (503)."""

    status_code = 202

    def __init__(self, response):
        self.sent = {"task_id": response.headers["X-Upload-Task-ID"], "run_id": response.headers["X-Upload-Run-ID"]}

    def json(self):
        return self.sent


def persistent(send, repeatable=True):
    """Repeat a request while the answer is 503, as the guide asks.

    Without a delivery key a recorded upload must be followed, not sent again.
    """
    end = time.monotonic() + DEADLINE
    while True:
        response = send()
        if response.status_code != 503 or time.monotonic() > end:
            return response
        if not repeatable and "X-Upload-Task-ID" in response.headers:
            return Recorded(response)
        time.sleep(0.3)


def resume(caller, task):
    return persistent(lambda: caller.http.post(f"ingest/uploads/{task}/retry"))


def send_file(caller, project, raw, delivery=None, **fields):
    data = {"project_id": project, "build_number": "build", "format": "junit", "run_ai": "false", **fields}
    data = {
        name: value if isinstance(value, str) else json.dumps(value)
        for name, value in data.items()
        if value is not None
    }
    headers = {"Idempotency-Key": delivery} if delivery else {}

    def send():
        return caller.http.post(
            "ingest/file", data=data, headers=headers, files={"file": ("report.xml", raw, "application/xml")}
        )

    return persistent(send, bool(delivery))


def send_batch(caller, project, results, delivery=None, **fields):
    body = {"project_id": project, "build_number": "batch", "results": results, "run_ai": False, **fields}
    body = {name: value for name, value in body.items() if value is not None}
    headers = {"Idempotency-Key": delivery} if delivery else {}

    def send():
        return caller.http.post("ingest", json=body, headers=headers)

    return persistent(send, bool(delivery))


def batch(**amounts):
    """``batch(PASSED=2)`` gives (results, {name: outcome}) with new names."""
    mark = uuid.uuid4().hex[:8]
    expected = {
        f"Prüfung {mark} «{status}» {number} 測試": status
        for status, amount in amounts.items()
        for number in range(amount)
    }
    return [
        {"test_name": name, "status": status, "suite_name": "suite " + mark} for name, status in expected.items()
    ], expected


def accepted(response):
    assert response.status_code == 202, f"An upload answered {response.status_code}"
    return response.json()


def receipt(caller, task):
    response = caller.get("ingest/uploads/" + task)
    assert response.status_code == 200, f"A receipt answered {response.status_code}"
    return response.json()


def finished(caller, sent):
    """The final receipt. Every state on the way there must be a known one, in order."""
    end, last = time.monotonic() + DEADLINE, 0
    while True:
        now = receipt(caller, sent["task_id"])
        assert now["state"] in STATES, "A receipt has an unknown state"
        assert now["task_id"] == sent["task_id"], "A receipt names another task"
        assert now["run_id"] == sent["run_id"], "A receipt names another run than the upload"
        assert STATES.index(now["state"]) >= last, "A receipt went back to an earlier state"
        last = STATES.index(now["state"])
        if now["state"] in FINAL:
            return now
        assert time.monotonic() < end, f"An upload was unfinished after {DEADLINE} s"
        time.sleep(0.2)


def stored(caller, response):
    sent = accepted(response)
    state = finished(caller, sent)["state"]
    assert state == "succeeded", f"A valid upload ended {state}"
    return sent


def stored_all(caller, answers):
    """Wait for uploads that were all sent before the first wait."""
    return [stored(caller, answer) for answer in list(answers)]


def steady(done):
    """A finished receipt without the state of its queued copy, which is removed later."""
    return {name: value for name, value in done.items() if name != "payload_state"}


def outcomes(caller, run):
    """Outcome by test name, over all pages."""
    found, count, page = {}, 0, 1
    while True:
        response = caller.get(f"runs/{run}/tests", page=page, size=100)
        assert response.status_code == 200, f"The tests of a run answered {response.status_code}"
        body = response.json()
        found.update((row["test_name"], row["status"]) for row in body["items"])
        count += len(body["items"])
        if page >= body["pages"]:
            break
        page += 1
    assert count == len(found) == body["total"], "The rows of a run differ from their total"
    return found


def runs(caller, project):
    response = caller.get("runs", project_id=project, size=100)
    assert response.status_code == 200, f"The run list answered {response.status_code}"
    body = response.json()
    assert body["total"] == len(body["items"]), "The run list differs from its total"
    return sorted(row["id"] for row in body["items"])


TOTALS = ("total_tests", "passed_tests", "failed_tests", "broken_tests", "skipped_tests")


def summary(caller, run):
    response = caller.get("runs/" + run)
    assert response.status_code == 200, f"A stored run answered {response.status_code}"
    body = response.json()
    keep = (
        *TOTALS,
        "id",
        "build_number",
        "status",
        "branch",
        "commit_hash",
        "environment",
        "release_name",
        "ci_provider",
        "ci_repo",
        "pr_number",
        "ci_actor",
        "ci_run_url",
        "jenkins_job",
        "created_at",
    )
    return {name: body.get(name) for name in keep}


def totals(expected):
    values = list(expected.values())
    return {
        "total_tests": len(values),
        **{status.lower() + "_tests": values.count(status) for status in ("PASSED", "FAILED", "BROKEN", "SKIPPED")},
    }


def snapshot(caller, project, task, run):
    """All that a refused or repeated request must leave alone."""
    now = receipt(caller, task)
    return {
        "receipt": {name: now[name] for name in ("run_id", "state", "result", "completed_at")},
        "run": summary(caller, run),
        "tests": outcomes(caller, run),
        "runs": runs(caller, project),
    }


def unchanged(before, after, what):
    for part in before:
        assert after[part] == before[part], f"{what} changed the {part}"
