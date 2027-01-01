"""People, keys, agents and projects of their own for the forms of key, agent and receipt promises."""

import copy
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import httpx
import pytest
from api_client import SERVER, Api, SetupFailed, Wire, day_before, dev_session, expect
from keys_support import DEADLINE, WINDOW, Person, sign_in
from receipts_support import persistent
from reports import report
from roles_support import mark

FINE = (200, 201, 202, 204)
ENDED = (401,)
REFUSED = (401, 403, 404)


def many(jobs, threads=6):
    """Run callables at once and give their answers in order."""
    with ThreadPoolExecutor(threads) as pool:
        return [job.result() for job in [pool.submit(job) for job in jobs]]


def conclude(problems, about):
    """Fail with every problem in one message."""
    assert not problems, f"{about}, {len(problems)} in all: " + "; ".join(problems[:10])


def event(name="live", status="PASSED"):
    return {"event_type": "test_result", "test_name": name, "status": status}


class Human(Person):
    """A person whose first request may come from several threads at once."""

    def __init__(self, *arguments):
        super().__init__(*arguments)
        self.lock = threading.RLock()

    @property
    def http(self):
        with self.lock:
            return Person.http.fget(self)


class Crew:
    """Makes everything in threads, and switches it off again in threads."""

    def __init__(self):
        self.wire = Wire()
        self.made, self.projects, self.sessions = [], [], []
        self.nobody = self.open({})
        session = dev_session(self.nobody, "admin")
        self.admin = Api(self.open({"Authorization": "Bearer " + session["access_token"]}))
        self.admin.id = expect(self.admin.get("auth/me"), 200).json()["id"]

    def open(self, headers):
        return httpx.Client(
            base_url=SERVER + "/api/v1/", headers=headers, timeout=30, trust_env=False, transport=self.wire
        )

    def person(self, role="QA_ENGINEER"):
        """An account that signs in with its first request."""
        name = "forms-" + mark()
        made = expect(
            self.admin.http.post(
                "users",
                json={
                    "username": name,
                    "email": name + "@testlookup.dev",
                    "full_name": "Person " + name[-6:],
                    "role": role,
                },
            ),
            201,
        ).json()
        self.made.append(made["id"])
        return Human(self.open, made, made["temp_password"])

    def session_of(self, who):
        """One more sign-in of a person, apart from the one they use."""
        who.http  # noqa: B018
        other = copy.copy(who)
        other.session = self.open({})
        sign_in(other)
        return Api(other.session)

    def people(self, *roles):
        return many([lambda role=role: self.person(role) for role in roles])

    def project(self, owner=None):
        name = "forms-" + mark()
        made = expect((owner or self.admin).http.post("projects", json={"name": name, "slug": name}), 201).json()["id"]
        self.projects.append(made)
        return made

    def join(self, project, who, role=None):
        expect(
            self.admin.http.post(f"projects/{project}/members", json={"user_id": who.id, "role": role or who.role}), 201
        )

    def role(self, who, role, project=None):
        """Change the instance role, or the role in a project."""
        path = f"projects/{project}/members/{who.id}" if project else f"users/{who.id}/role"
        expect(self.admin.http.patch(path, json={"role": role}), 200)

    @contextmanager
    def changed(self, who, role, project=None):
        """Another role for a moment, for somebody whom other tests use too."""
        self.role(who, role, project)
        try:
            yield
        finally:
            self.role(who, who.role, project)

    def key(self, owner, project=None, scopes=(), by=None, **more):
        body = {"name": "forms " + mark(), "scopes": list(scopes), **more}
        if by is None:
            body["target_user_id"] = owner.id
        if project:
            body["project_id"] = project
        return self.holder((by or self.admin).http.post("keys", json=body))

    def holder(self, answer):
        """Turn the answer that issued a key into a caller."""
        issued = expect(answer, 201).json()
        caller = Api(self.open({"X-API-Key": issued["raw_key"]}), issued["id"])
        caller.issued = issued
        return caller

    def agent(self, sponsor, projects, permissions=("run.ingest",), **more):
        return expect(
            self.admin.http.post(
                "agent-principals",
                json={
                    "name": "forms " + mark(),
                    "purpose": "Synthetic check",
                    "sponsor_user_id": sponsor.id,
                    "project_ids": list(projects),
                    "permissions": list(permissions),
                    **more,
                },
            ),
            201,
        ).json()

    def agent_key(self, agent, project, scopes=("project:read", "project:write", "stream:write"), by=None, **more):
        return self.holder(
            (by or self.admin).http.post(
                f"agent-principals/{agent['id']}/keys", json={"project_id": project, "scopes": list(scopes), **more}
            )
        )

    def patch(self, agent, **changes):
        """Change an agent; the answer is its new record."""
        return expect(self.admin.http.patch("agent-principals/" + agent["id"], json=changes), 200).json()

    def session(self, opener, project):
        opened = expect(
            opener.http.post(
                "stream/sessions",
                json={"project_id": project, "client_name": "forms", "build_number": "live " + mark()},
            ),
            201,
        ).json()
        self.sessions.append(opened["session_id"])
        expect(self.feed(opened, "first"), 202)
        return opened

    def feed(self, opened, name):
        """Events under the token of a session, sent by nobody in particular."""
        return self.nobody.post(
            "stream/events/batch",
            headers={"X-Session-Token": opened["session_token"]},
            json={"session_id": opened["session_id"], "run_id": opened["run_id"], "events": [event(name)]},
        )

    def finish(self):
        """Close sessions, archive projects and switch off accounts, whatever state they are in."""
        send = self.admin.http
        many([lambda one=one: send.delete("stream/sessions/" + one) for one in self.sessions])
        for ones, end in (
            (self.projects, lambda one: send.delete("projects/" + one)),
            (self.made, lambda one: send.patch(f"users/{one}/status", json={"is_active": False})),
        ):
            for _ in range(3):
                answers = many([lambda one=one: end(one) for one in ones])  # noqa: B023
                ones = [one for one, answer in zip(ones, answers, strict=True) if answer.status_code >= 500]
        self.wire.close()


@pytest.fixture(scope="module")
def crew():
    made = Crew()
    try:
        yield made
    finally:
        made.finish()


def file_of(project, raw, delivery=None, **fields):
    """The arguments of one file upload."""
    data = {"project_id": project, "build_number": "file " + mark(), "format": "junit", "run_ai": "false", **fields}
    return {
        "url": "ingest/file",
        "data": {name: value for name, value in data.items() if value is not None},
        "files": {"file": ("report.xml", raw, "application/xml")},
        "headers": {"Idempotency-Key": delivery or uuid.uuid4().hex},
    }


def batch_of(project, results, delivery=None, **fields):
    """The arguments of one JSON batch."""
    body = {"project_id": project, "build_number": "batch " + mark(), "run_ai": False, "results": results, **fields}
    return {
        "url": "ingest",
        "json": {name: value for name, value in body.items() if value is not None},
        "headers": {"Idempotency-Key": delivery or uuid.uuid4().hex},
    }


def post(caller, request):
    """Send one upload, again while the server asks for that with a 503."""
    return persistent(lambda: caller.http.post(**request))


def results_of(*states):
    return [{"test_name": f"case {number}", "status": state} for number, state in enumerate(states or ("PASSED",))]


def ended(reader, answers):
    """The final receipts of accepted uploads; one that is not accepted or never ends is set-up trouble."""
    waiting = {expect(answer, 202).json()["task_id"]: None for answer in answers}
    end = time.monotonic() + DEADLINE
    while not all(waiting.values()):
        if time.monotonic() > end:
            raise SetupFailed("an upload never ended")
        time.sleep(0.4)
        for task in [task for task, receipt in waiting.items() if receipt is None]:
            receipt = expect(reader.get("ingest/uploads/" + task), 200).json()
            if receipt["state"] in ("succeeded", "failed"):
                waiting[task] = receipt
    return list(waiting.values())


def stored(reader, answers):
    """The receipts of uploads that must all succeed."""
    receipts = ended(reader, answers)
    if any(receipt["state"] != "succeeded" for receipt in receipts):
        raise SetupFailed("a valid upload failed")
    return receipts


def builds(reader, project):
    """The build numbers of a project's runs."""
    body = expect(reader.get("runs", project_id=project, size=500), 200).json()
    return sorted(row["build_number"] for row in body["items"])


def raw_report():
    return report(passed=1, failure=1)[0]


class Place:
    """A project with a stored run and an open session of its lead."""

    def __init__(self, crew, lead, project):
        self.crew, self.lead, self.id = crew, lead, project
        self.kept = {"kept"}
        request = batch_of(project, results_of("PASSED", "FAILED"), build_number="kept")
        first, self.session = many([lambda: post(lead, request), lambda: crew.session(lead, project)])
        self.first = request, stored(lead, [first])[0]
        self.run = self.first[1]["run_id"]

    def request(self):
        """A batch that is meant to be accepted."""
        request = batch_of(self.id, results_of("PASSED"))
        self.kept.add(request["json"]["build_number"])
        return request

    def uploads(self, *senders):
        """An upload of each sender's own, to ask for and to repeat later: (request, receipt)."""
        requests = [self.request() for _ in senders]
        answers = many(
            [
                lambda sender=sender, request=request: post(sender, request)
                for sender, request in zip(senders, requests, strict=True)
            ]
        )
        return list(zip(requests, stored(self.lead, answers), strict=True))

    def writes(self, caller, own):
        """Every way of sending results and of working on uploads, by name."""
        request, receipt = own
        path, session = "ingest/uploads/" + receipt["task_id"], self.session
        return {
            "a file": lambda: post(caller, file_of(self.id, raw_report())),
            "a batch": lambda: post(caller, batch_of(self.id, results_of())),
            "their own upload again": lambda: post(caller, request),
            "opening a session": lambda: caller.http.post(
                "stream/sessions", json={"project_id": self.id, "client_name": "forms"}
            ),
            "captured exchanges": lambda: caller.http.post(
                "stream/http-exchanges",
                json={
                    "session_id": session["session_id"],
                    "run_id": session["run_id"],
                    "test_name": "first",
                    "exchanges": [{"method": "GET", "url": "https://shop.example.com/x", "status": 500}],
                },
            ),
            "closing a session": lambda: caller.http.delete("stream/sessions/" + session["session_id"]),
            "resuming an upload": lambda: persistent(lambda: caller.http.post(path + "/retry")),
            "cleaning an upload up": lambda: caller.http.post(path + "/cleanup"),
            "a note": lambda: caller.http.post(
                f"projects/{self.id}/timeline-notes", json={"starts_on": day_before(300), "text": "Synthetic"}
            ),
        }

    def reads(self, caller, own):
        return {
            "the receipt of their own upload": lambda: caller.get("ingest/uploads/" + own[1]["task_id"]),
            "a run": lambda: caller.get("runs/" + self.run),
            "the tests of a run": lambda: caller.get(f"runs/{self.run}/tests"),
            "the run list": lambda: caller.get("runs", project_id=self.id),
            "the state of a session": lambda: caller.get("stream/sessions/" + self.session["session_id"]),
        }

    def everything(self, caller, own):
        """What a credential that has ended is refused altogether."""
        return {
            **self.writes(caller, own),
            **self.reads(caller, own),
            **further_key(caller),
            "who they are": lambda: caller.get("auth/me"),
            "the list of keys": lambda: caller.get("keys"),
            "live events": lambda: caller.http.post(
                "stream/ingest", json={"run_id": "live-" + mark(), "events": [event()]}
            ),
        }

    def left(self):
        """What refused callers have changed here."""
        stray = {name for name in builds(self.lead, self.id) if name.startswith(("file ", "batch "))} - self.kept
        found = ["a refused upload left a run"] * bool(stray)
        now = expect(self.lead.get("stream/sessions/" + self.session["session_id"]), 200).json()
        if (now["events_received"], now["completed_at"]) != (1, None):
            found.append("a refused caller changed or ended a live session")
        notes = expect(self.lead.get(f"projects/{self.id}/timeline-notes", **WINDOW), 200).json()["items"]
        return found + ["a refused note is there"] * bool(notes)

    def live(self):
        return expect(self.lead.get("stream/active", project_id=self.id), 200).json()["sessions"]


def further_key(caller):
    return {"a further key": lambda: caller.http.post("keys", json={"name": "further"})}


class Questions:
    """Calls with the answers they may give; all that were added are made at once."""

    def __init__(self):
        self.waiting, self.problems = [], []

    def add(self, who, calls, codes, hidden=()):
        self.waiting += [(f"{who}, {what}", call, codes, hidden) for what, call in calls.items()]

    def turn(self, who, callers, maker, number, codes, hidden=()):
        """Each call by one of the callers, by another one in each turn."""
        names = list(callers)
        for place, what in enumerate(maker(callers[names[0]])):
            name = names[(place + number) % len(names)]
            self.add(f"{who}, {name}", {what: maker(callers[name])[what]}, codes, hidden)

    def ask(self, threads=6):
        waiting, self.waiting = self.waiting, []
        answers = many([call for _, call, _, _ in waiting], threads)
        for (what, _, codes, hidden), answer in zip(waiting, answers, strict=True):
            if answer.status_code not in codes:
                self.problems.append(f"{what}: {answer.status_code}")
            elif any(word in answer.text for word in hidden):
                self.problems.append(f"{what}: the answer names what it refuses")
        return answers

    def expect(self, true, what):
        if not true:
            self.problems.append(what)
