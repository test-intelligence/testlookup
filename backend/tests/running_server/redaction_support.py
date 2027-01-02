"""Secrets to send, and the views in which none of them may show."""

import json
import secrets
import string
import time
import uuid

from api_client import expect
from reports_support import (
    COUNTS,
    listed_tests,
    mark,
    read,
    run_of,
    until,
)

LETTERS = string.ascii_letters + string.digits


def chars(amount, alphabet=LETTERS):
    """Random text that always holds a digit, a capital and a small letter."""
    return (
        "a7K" + "".join(secrets.choice(alphabet) for _ in range(amount - 3))
        if alphabet is LETTERS
        else "".join(secrets.choice(alphabet) for _ in range(amount))
    )


def provider_tokens():
    """One new token of each provider form that the guide lists."""
    return {
        "a GitHub token": "ghp_" + chars(36),
        "a fine-grained GitHub token": f"github_pat_{chars(22)}_{chars(59)}",
        "a GitLab token": "glpat-" + chars(20),
        "a Slack token": f"xoxb-{chars(12, string.digits)}-{chars(12, string.digits)}-{chars(24)}",
        "an sk- key": "sk-" + chars(32),
        "an AWS key": "AKIA" + chars(16, string.ascii_uppercase + string.digits),
    }


def free_text_secrets():
    """{kind: (text to write, the part that must not be stored)} for failure text and captured bodies."""

    def one(kind, before, value):
        return {kind: (before + value, value)}

    found = {kind: (value, value) for kind, value in provider_tokens().items()}
    return (
        found
        | one("a bearer token", "Bearer ", chars(24))
        | one("a password", "password=", "pw" + chars(8))
        | one("an e-mail address", "", f"jane.{mark()}@corp.example.com")
    )


def personal_data():
    return {
        "a phone number": "+1 415-555-0" + str(100 + secrets.randbelow(99)),
        "a social security number": "219-09-" + str(1000 + secrets.randbelow(8999)),
        "a card number": "4111 1111 1111 1111",
        "an IP address": f"10.20.{secrets.randbelow(200) + 20}.{secrets.randbelow(200) + 20}",
    }


def leaks(text, values):
    """The kinds of secret found in a text."""
    return sorted(kind for kind, value in values.items() if value in text)


def raw(caller, path, **params):
    """The text of an answer, whatever its status: an error may leak too."""
    return caller.get(path, **params).content.decode("utf-8", "replace")


def exchanges_of(caller, run, test):
    return read(caller, f"runs/{run}/tests/{test}/http-exchanges", "The captured exchanges")


def ids(caller, run):
    return {row["test_name"]: row["id"] for row in listed_tests(caller, run)[0]}


class Live:
    """One live session, closed by ``finish``."""

    def __init__(self, caller, project, **about):
        self.caller = caller
        opened = expect(
            caller.http.post(
                "stream/sessions",
                json={
                    "project_id": project,
                    "client_name": "server-tests",
                    "build_number": "live-" + mark(),
                    "framework": "pytest",
                    **about,
                },
            ),
            201,
        ).json()
        self.session, self.run, self.token = opened["session_id"], opened["run_id"], opened["session_token"]

    def send(self, *results):
        now = int(time.time() * 1000)
        events = [
            {
                "event_type": "test_result",
                "timestamp_ms": now,
                "suite_name": "suite",
                "class_name": "Checks",
                "duration_ms": 5,
                **one,
            }
            for one in results
        ]
        body = {"session_id": self.session, "run_id": self.run, "batch_id": uuid.uuid4().hex, "events": events}
        expect(self.caller.http.post("stream/events/batch", json=body, headers={"X-Session-Token": self.token}), 202)

    def exchanges(self, name, exchanges):
        body = {
            "session_id": self.session,
            "run_id": self.run,
            "test_name": name,
            "class_name": "Checks",
            "exchanges": exchanges,
        }
        expect(self.caller.http.post("stream/http-exchanges", json=body), 202)

    def finish(self):
        expect(self.caller.http.delete("stream/sessions/" + self.session), 204)
        until(
            lambda: self.caller.get("runs/" + self.run),
            lambda answer: answer.status_code == 200 and answer.json()["status"] != "IN_PROGRESS",
            "The end of a live run",
        )
        until(
            lambda: run_of(self.caller, self.run).get("result_projection"),
            lambda shown: shown and shown["complete"],
            "The complete results of a live run",
        )
        return self.run


def as_json(value):
    return json.dumps(value, ensure_ascii=False)


def count_of(**amounts):
    """Run totals with the given amounts and nothing else."""
    return {"total": sum(amounts.values()), **{name: amounts.get(name, 0) for name in COUNTS[1:]}}
