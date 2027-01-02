"""Live sessions, events and readers for the streaming tests."""

import time
import uuid

import pytest
from api_client import SERVER, expect
from roles_support import mark, soon

COUNTS = ("total", "passed", "failed", "broken", "skipped")


def now_ms():
    return int(time.time() * 1000)


def result(name, status="PASSED", **more):
    return {
        "event_type": "test_result",
        "test_name": name,
        "status": status,
        "class_name": "Live",
        "suite_name": "live suite",
        "duration_ms": 12,
        **more,
    }


def tally(results):
    """Counts of a list of results, in the order of COUNTS."""
    states = [event["status"] for event in results]
    return (len(states), *(states.count(name.upper()) for name in COUNTS[1:]))


def as_sent(results):
    return {event["test_name"]: event["status"] for event in results}


class Session:
    """One live session and the way to send to it."""

    def __init__(self, team, opener, project, more):
        self.team, self.opener = team, opener
        self.build = more["build_number"]
        body = {"project_id": project, "client_name": "test", **more}
        self.answer = expect(opener.http.post("stream/sessions", json=body), 201).json()
        self.id, self.run = self.answer["session_id"], self.answer["run_id"]
        self.token = self.answer["session_token"]
        self.sent = []
        self.open = True
        team.sessions.append(self)

    def post(self, events, batch=None, token="own", session=None, run=None):
        """The raw answer to one batch. ``token`` None sends no token."""
        body = {"session_id": session or self.id, "run_id": run or self.run, "events": events}
        if batch:
            body["batch_id"] = batch
        token = self.token if token == "own" else token
        return self.team.nobody.post(
            "stream/events/batch", json=body, headers={} if token is None else {"X-Session-Token": token}
        )

    def send(self, *events):
        expect(self.post(list(events), uuid.uuid4().hex), 202)
        self.sent += [event for event in events if event["event_type"] == "test_result"]

    def close(self):
        self.open = False
        return self.opener.http.delete("stream/sessions/" + self.id)

    def complete(self):
        self.open = False
        return self.post([{"event_type": "run_complete"}], uuid.uuid4().hex)


class Team:
    """A project with a lead, an engineer and a viewer, and one more project nobody shares."""

    def __init__(self, cast):
        self.cast, self.sessions = cast, []
        self.nobody = cast.client()
        self.lead, self.engineer, self.viewer, self.outsider = cast.crowd(
            "QA_LEAD", "QA_ENGINEER", "VIEWER", "QA_ENGINEER"
        )
        self.name = "Live " + mark()
        self.project = cast.project(self.lead, self.name)
        self.other = cast.project(self.lead)
        cast.join(self.project, self.engineer)
        cast.join(self.project, self.viewer)
        cast.join(self.other, self.outsider)

    def session(self, opener=None, project=None, **more):
        more.setdefault("build_number", "live-" + mark())
        return Session(self, opener or self.engineer, project or self.project, more)

    def key(self, project, scope="stream:write"):
        """A client that holds only a key of the lead, for one project or for none."""
        issued = expect(
            self.cast.admin.send(
                "POST",
                "keys",
                {
                    "name": "live-" + mark(),
                    "project_id": project,
                    "target_user_id": self.lead.id,
                    "expires_days": 1,
                    "scopes": [scope],
                },
            ),
            201,
        ).json()
        self.cast.stack.callback(self.cast.admin.send, "DELETE", "keys/" + issued["id"])
        http = self.cast.client()
        http.headers["X-API-Key"] = issued["raw_key"]
        return http

    def finish(self):
        for session in self.sessions:
            if session.open:
                session.close()


@pytest.fixture(scope="module")
def team(cast):
    made = Team(cast)
    yield made
    made.finish()


def active(reader, project, **params):
    """The live list by run ID."""
    body = expect(reader.get("stream/active", project_id=project, **params), 200).json()
    return {row["test_run_id"] or row["run_id"]: row for row in body["sessions"]}


def live_counts(reader, project, run):
    row = active(reader, project).get(run)
    return row and tuple(row[name] for name in COUNTS)


def run_page(reader, run):
    answer = reader.get("runs/" + run)
    return answer.json() if answer.status_code == 200 else {"status": f"HTTP {answer.status_code}"}


def run_counts(reader, run):
    page = run_page(reader, run)
    return tuple(page.get(name + "_tests") for name in COUNTS)


def run_rows(reader, run, **params):
    """Every row of a run's test list, all pages, and the total it states."""
    rows, page = [], 1
    while True:
        body = expect(reader.get(f"runs/{run}/tests", size=200, page=page, **params), 200).json()
        rows += body["items"]
        if page >= body["pages"]:
            return rows, body["total"]
        page += 1


def listed(reader, run, **params):
    rows, total = run_rows(reader, run, **params)
    return sorted((row["test_name"], row["status"]) for row in rows), total


def finished(reader, run, results):
    """Wait until the run has ended and holds these results, then give (status, counts, list, total)."""
    wanted = (tally(results), sorted(as_sent(results).items()), len(results))

    def read():
        return (run_page(reader, run)["status"], run_counts(reader, run), *listed(reader, run))

    return soon(read, lambda seen: seen[0] != "IN_PROGRESS" and seen[1:] == wanted)


def stored_ids(reader, run):
    """The tests of an ended run by name, once they are stored. Until then the list gives IDs that cannot be opened."""
    soon(
        lambda: run_page(reader, run).get("result_projection", {"complete": True}),
        lambda told: told and told["complete"],
    )
    return {row["test_name"]: row["id"] for row in run_rows(reader, run)[0]}


def check_finished(reader, run, results, status, what):
    got, counts, rows, total = finished(reader, run, results)
    assert got != "IN_PROGRESS", f"{what} still reads as in progress"
    assert got == status, f"{what} ended {got} instead of {status}"
    assert counts == tally(results), f"{what} counts {counts} instead of {tally(results)}"
    names = [name for name, _ in rows]
    assert sorted(set(names)) == sorted(names), f"{what} lists a test twice"
    assert len(rows) == total, f"{what} states another total than it lists"
    assert set(names) == set(as_sent(results)), f"{what} does not list exactly the tests sent"
    assert dict(rows) == as_sent(results), f"{what} lists other outcomes than were sent"


def single(http, run, body):
    """Send one event the way a runner without a session does."""
    return http.post(SERVER + "/ws/events/" + run, json=body)
