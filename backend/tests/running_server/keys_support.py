"""People, keys and agents for tests about API keys, receipts and agents."""

import time
import uuid
from contextlib import ExitStack
from datetime import datetime

import httpx
import pytest
from api_client import Api, Wire, day_before, expect

RANKS = ("VIEWER", "TESTER", "QA_ENGINEER", "QA_LEAD", "ADMIN")
JOBS = ("RELEASE_MANAGER", "PROJECT_MANAGER", "PRODUCT_MANAGER", "DEVELOPER")
DEADLINE = 60


def label():
    return "server-test-" + uuid.uuid4().hex[:12]


def until(probe, seconds=DEADLINE, every=0.2):
    """Repeat ``probe`` until it answers something true; its last answer is returned."""
    end = time.monotonic() + seconds
    while True:
        answer = probe()
        if answer or time.monotonic() > end:
            return answer
        time.sleep(every)


class Person(Api):
    """Someone who signs in with their first request; many only own keys or agents."""

    def __init__(self, connect, made, temporary):
        self.connect, self.session, self.key_id = connect, None, None
        self.id, self.name, self.role = made["id"], made["username"], made["role"]
        self.secret = temporary

    @property
    def http(self):
        if self.session is None:
            self.session = self.connect({})
            sign_in(self)
            chosen = "Vx9!" + uuid.uuid4().hex
            expect(
                self.session.post("auth/first-time-reset", json={"new_password": chosen, "confirm_password": chosen}),
                204,
            )
            self.secret = chosen
            sign_in(self)
        return self.session


@pytest.fixture
def new_person(admin, connect):
    """Create people. ``projects`` are joined with the person's role.

    An account cannot be deleted, so every one is deactivated afterwards, which
    also ends its keys and any agent it sponsors.
    """
    with ExitStack() as stack:

        def create(role="QA_ENGINEER", projects=(), member_role=None):
            name = label()
            made = expect(
                admin.http.post(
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
            stack.callback(
                lambda: expect(admin.http.patch(f"users/{made['id']}/status", json={"is_active": False}), 200)
            )
            who = Person(connect, made, made["temp_password"])
            for project in projects:
                join(admin, project, who, member_role or role)
            return who

        yield create


@pytest.fixture
def someone(person, admin, new_person):
    """The instance's own account of a role, to save time where it is only refused or reads.

    A new person takes its place if there is none that can work: the quick sign-in
    may offer an account that still has a temporary password.
    """

    def find(role, projects=()):
        who = person(role.lower())
        me = expect(who.get("auth/me"), 200).json()
        if me["role"] != role or me["must_change_password"]:
            return new_person(role, projects)
        who.id, who.role = me["id"], role
        for project in projects:
            join(admin, project, who, role)
        return who

    return find


def sign_in(who):
    session = expect(who.http.post("auth/dev-login", params={"username": who.name}), 200).json()
    who.http.headers["Authorization"] = "Bearer " + session["access_token"]


def join(admin, project, who, role):
    expect(admin.http.post(f"projects/{project}/members", json={"user_id": who.id, "role": role}), 201)


@pytest.fixture
def as_key(admin):
    """Turn an answer that issued a key into a caller. Keys are revoked afterwards."""
    with ExitStack() as stack:

        def wrap(response):
            issued = expect(response, 201).json()
            stack.callback(lambda: admin.http.delete("keys/" + issued["id"]))
            http = stack.enter_context(
                httpx.Client(
                    base_url=admin.http.base_url,
                    headers={"X-API-Key": issued["raw_key"]},
                    timeout=30,
                    trust_env=False,
                    transport=Wire(),
                )
            )
            caller = Api(http, issued["id"])
            caller.issued = issued
            return caller

        yield wrap


@pytest.fixture
def issue(admin, as_key):
    """An administrator issues a key for a person, bound to a project if one is named."""

    def create(owner, project=None, scopes=(), **more):
        body = {"name": label(), "target_user_id": owner.id, "scopes": list(scopes), **more}
        if project:
            body["project_id"] = project
        return as_key(admin.http.post("keys", json=body))

    return create


@pytest.fixture
def register(admin):
    """Register agents. They are revoked afterwards."""
    with ExitStack() as stack:

        def create(sponsor, projects, permissions=(), **more):
            made = expect(
                admin.http.post(
                    "agent-principals",
                    json={
                        "name": label(),
                        "purpose": "Synthetic check",
                        "sponsor_user_id": sponsor.id,
                        "project_ids": list(projects),
                        "permissions": list(permissions),
                        **more,
                    },
                ),
                201,
            ).json()
            stack.callback(
                lambda: admin.http.post(f"agent-principals/{made['id']}/revoke", json={"reason": "Clean-up"})
            )
            return made

        yield create


@pytest.fixture
def agent_key(admin, as_key):
    def create(agent, project, scopes=("project:read",), by=None, **more):
        return as_key(
            (by or admin).http.post(
                f"agent-principals/{agent['id']}/keys", json={"project_id": project, "scopes": list(scopes), **more}
            )
        )

    return create


def statuses(answers):
    return {what: answer.status_code for what, answer in answers.items()}


def event(name="live"):
    return {
        "run_id": "live-" + uuid.uuid4().hex[:8],
        "events": [{"event_type": "test_result", "test_name": name, "status": "PASSED"}],
    }


def note():
    return {"starts_on": day_before(300), "text": "Synthetic " + uuid.uuid4().hex[:8]}


WINDOW = {"from": day_before(310), "to": day_before(290)}


def notes(caller, project):
    """How many of the notes made with ``note`` a project holds."""
    found = expect(caller.get(f"projects/{project}/timeline-notes", **WINDOW), 200).json()
    return len(found["items"])


def listed(caller, **params):
    """The active keys that a caller is shown, by ID."""
    answer = caller.get("keys", **params)
    assert answer.status_code == 200, f"The key list answered {answer.status_code}"
    return {row["id"]: row for row in answer.json()}


def acts_as(caller):
    """The ID and role that a credential acts as."""
    answer = caller.get("auth/me")
    assert answer.status_code == 200, f"A new credential answered {answer.status_code}"
    return answer.json().get("id"), answer.json().get("role")


def instant(text):
    assert text, "A key or an agent has no end where it must have one"
    return datetime.fromisoformat(text)
